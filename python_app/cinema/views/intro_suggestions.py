"""Studio review of intro markers suggested by intro_detection."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import F
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.utils.translation import gettext as _, ngettext
from django.views.decorators.http import require_http_methods

from ..episode_markers import validate_episode_markers
from ..models import Episode, IntroSuggestion
from ..studio import can_view
from ..validation import positive_id

MAX_SECONDS = 6 * 3600


def _seconds(value):
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if 0 <= number <= MAX_SECONDS else None


def _open_suggestions():
    return IntroSuggestion.objects.filter(
        asset_id=F('episode__asset_id'), episode__intro_start_seconds__isnull=True,
        episode__status='ready', dismissed=False,
    )


def _apply(request, ids):
    applied = failed = 0
    for suggestion_id in ids:
        start = _seconds(request.POST.get(f'start_{suggestion_id}'))
        end = _seconds(request.POST.get(f'end_{suggestion_id}'))
        with transaction.atomic():
            suggestion = _open_suggestions().select_related('episode').filter(pk=suggestion_id, start_seconds__isnull=False).first()
            episode = suggestion and Episode.objects.select_for_update().filter(
                pk=suggestion.episode_id, asset_id=suggestion.asset_id, intro_start_seconds__isnull=True,
            ).first()
            if episode is None or start is None or end is None:
                failed += 1
                continue
            episode.intro_start_seconds, episode.intro_end_seconds = start, end
            try:
                validate_episode_markers(episode)
            except ValidationError:
                failed += 1
                continue
            episode.save(update_fields=['intro_start_seconds', 'intro_end_seconds'])
            suggestion.delete()
            applied += 1
    if applied:
        messages.success(request, ngettext('Đã áp dụng mốc mở đầu cho %(count)d tập.', 'Đã áp dụng mốc mở đầu cho %(count)d tập.', applied) % {'count': applied})
    if failed:
        messages.warning(request, ngettext(
            '%(count)d tập chưa áp dụng được: mốc không hợp lệ hoặc tập đã thay đổi.',
            '%(count)d tập chưa áp dụng được: mốc không hợp lệ hoặc tập đã thay đổi.', failed,
        ) % {'count': failed})


@require_http_methods(['GET', 'HEAD', 'POST'])
def intro_suggestions(request, site):
    if not can_view(request.user, 'episode'):
        raise PermissionDenied
    can_change = request.user.has_perm('cinema.change_episode')
    if request.method == 'POST':
        if not can_change:
            raise PermissionDenied
        action = request.POST.get('action')
        ids = [pk for pk in (positive_id(value) for value in request.POST.getlist('selected')[:200]) if pk]
        if action == 'apply':
            _apply(request, ids)
        elif action == 'dismiss':
            count = _open_suggestions().filter(pk__in=ids).update(dismissed=True)
            messages.success(request, ngettext('Đã ẩn %(count)d gợi ý.', 'Đã ẩn %(count)d gợi ý.', count) % {'count': count})
        elif action == 'reanalyse':
            movie_id = positive_id(request.POST.get('movie'))
            count = IntroSuggestion.objects.filter(
                episode__movie_id=movie_id, episode__intro_start_seconds__isnull=True,
            ).delete()[0] if movie_id else 0
            messages.success(request, _('Đã xếp lịch phân tích lại. Worker video sẽ cập nhật gợi ý khi rảnh.') if count else _('Không có gợi ý nào để phân tích lại.'))
        else:
            messages.error(request, _('Thao tác không hợp lệ.'))
        return redirect('admin:intro_suggestions')

    rows = _open_suggestions().filter(start_seconds__isnull=False).select_related('episode__movie').order_by(
        'episode__movie__title', 'episode__movie_id', 'episode__number')
    page = Paginator(rows, 50).get_page(request.GET.get('page'))
    unmatched = _open_suggestions().filter(start_seconds__isnull=True).values(
        'episode__movie_id', 'episode__movie__title').order_by('episode__movie__title').distinct()[:20]
    request.current_app = site.name
    return TemplateResponse(request, 'studio/intro_suggestions.html', {
        **site.each_context(request),
        'title': _('Gợi ý mốc mở đầu'),
        'page_obj': page,
        'unmatched': unmatched,
        'can_change': can_change,
    })
