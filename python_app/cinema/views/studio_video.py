"""Staff-only view of the video queue, encode progress and disk usage."""
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Case, Count, Q, When
from django.http import HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.template.defaultfilters import filesizeformat
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe

from ..models import Episode
from ..studio import can_add, can_view
from ..validation import positive_id
from ..video_inventory import asset_sizes, source_size
from ..video_processing_progress import read_video_progress

PAGE_SIZE = 20
QUEUE_STATES = ('pending', 'processing', 'failed', 'ready')
STATUS_LABELS = dict(Episode._meta.get_field('status').choices)


def _check_access(user):
    if not can_view(user, 'episode'):
        raise PermissionDenied
    return user.has_perm('cinema.change_episode')


def _counts():
    counts = dict(Episode.objects.order_by().values('status').annotate(
        total=Count('pk'),
    ).values_list('status', 'total'))
    result = {key: counts.get(key, 0) for key in (*QUEUE_STATES, 'planned')}
    return {'': sum(result[key] for key in QUEUE_STATES), **result}


def _video_url(**filters):
    query = urlencode({key: value for key, value in filters.items() if value})
    return reverse('admin:video_center') + (f'?{query}' if query else '')


def _row(episode, can_change):
    size = source_size(episode)
    stage_label, note, percent = '', '', None
    renditions = []
    if episode.status == 'processing':
        progress = read_video_progress(episode.asset_id)
        if progress and not progress['stale']:
            stages = {
                'probing': _('Đang kiểm tra video gốc'),
                'encoding': _('Đang tạo bản phát'),
                'finalizing': _('Đang hoàn tất bản phát'),
            }
            stage_label = stages[progress['stage']]
            percent = progress['percent']
            renditions = [
                {'label': f"{entry['quality']}p", 'size': f"{entry['percent']}%"}
                for entry in progress['renditions']
            ]
        else:
            note = _('Chưa nhận được tiến độ mới từ bộ xử lý.')
    elif episode.status == 'ready':
        outputs, incomplete = asset_sizes(episode.asset_id)
        renditions = [
            {'label': f'{quality}p' if quality else _('Bản phát HLS'), 'size': filesizeformat(byte_count)}
            for quality, byte_count in outputs
        ]
        if incomplete:
            note = _('Không đọc được đầy đủ các bản phát trong kho video.')
    if episode.source and size is None:
        note = _('Không tìm thấy file gốc trong kho video.')
    return {
        'id': episode.pk,
        'movie_title': episode.movie.title,
        'episode_title': episode.title,
        'number': episode.number,
        'edit_url': reverse('admin:cinema_episode_change', args=[episode.pk]),
        'status': episode.status,
        'status_label': episode.get_status_display(),
        'source_size': filesizeformat(size) if size is not None else '—',
        'stage_label': stage_label,
        'percent': percent,
        'renditions': renditions,
        'error': _(episode.error) if episode.status == 'failed' and episode.error else '',
        'note': note,
        'versions_url': reverse('admin:video_versions', args=[episode.pk]) if can_change else '',
        'can_retry': can_change and episode.status == 'failed' and size is not None,
    }



def _pending_intro_count():
    from django.db.models import F

    from ..models import IntroSuggestion

    return IntroSuggestion.objects.filter(
        asset_id=F('episode__asset_id'), episode__intro_start_seconds__isnull=True, episode__status='ready',
        dismissed=False, start_seconds__isnull=False,
    ).count()

@require_safe
@never_cache
def video_center(request, site):
    allow_change = _check_access(request.user)
    query = request.GET.get('q', '').strip()[:150]
    status = request.GET.get('status', '')
    if status not in STATUS_LABELS:
        status = ''
    episode_focus = positive_id(request.GET.get('episode'))
    episodes = Episode.objects.select_related('movie').order_by('-pk')
    if episode_focus:
        episodes = episodes.filter(pk=episode_focus)
    elif status:
        episodes = episodes.filter(status=status)
    else:
        episodes = episodes.filter(status__in=QUEUE_STATES).order_by(
            Case(
                When(status='processing', then=0),
                When(status='pending', then=1),
                When(status='failed', then=2),
                default=3,
            ),
            '-pk',
        )
    if query:
        episodes = episodes.filter(Q(movie__title__icontains=query) | Q(title__icontains=query))

    count = _counts()
    page = Paginator(episodes, PAGE_SIZE).get_page(request.GET.get('page'))
    page_params = {'q': query, 'status': status, 'episode': episode_focus}
    request.current_app = site.name
    return TemplateResponse(request, 'studio/video_center.html', {
        **site.each_context(request),
        'title': _('Trung tâm xử lý video'),
        'intro_suggestion_count': _pending_intro_count(),
        'rows': [_row(episode, allow_change) for episode in page],
        'counts': [
            {'key': key, 'label': STATUS_LABELS[key] if key else _('Tất cả'),
             'count': count[key], 'url': _video_url(q=query, status=key)}
            for key in ('', *QUEUE_STATES)
        ],
        'status_choices': [('', _('Tất cả')), *STATUS_LABELS.items()],
        'status': status,
        'query': query,
        'episode_focus': episode_focus,
        'page_obj': page,
        'prev_url': _video_url(**page_params, page=page.previous_page_number()) if page.has_previous() else '',
        'next_url': _video_url(**page_params, page=page.next_page_number()) if page.has_next() else '',
        'can_add_episode': can_add(request.user, 'episode'),
        'can_change_episode': allow_change,
    })


@require_safe
@never_cache
def video_center_status(request):
    allow_change = _check_access(request.user)
    entries = request.GET.get('ids', '').split(',')
    if len(entries) > PAGE_SIZE:
        return HttpResponseBadRequest()
    ids = {pk for value in entries if (pk := positive_id(value))}
    episodes = Episode.objects.filter(pk__in=ids).select_related('movie')
    return JsonResponse({'rows': [_row(episode, allow_change) for episode in episodes], 'counts': _counts()})


@require_POST
def video_center_retry(request, pk):
    if not _check_access(request.user):
        raise PermissionDenied
    episode = get_object_or_404(Episode, pk=pk)
    if episode.status == 'failed' and source_size(episode) is not None:
        queued = Episode.objects.filter(
            pk=pk, asset_id=episode.asset_id, source=episode.source.name, status='failed',
        ).update(status='pending', error='')
    else:
        queued = 0
    if queued:
        messages.success(request, _('Đã đưa video vào hàng đợi xử lý lại.'))
    else:
        messages.warning(request, _('Video này hiện không thể xử lý lại.'))
    return redirect(_video_url(episode=pk))
