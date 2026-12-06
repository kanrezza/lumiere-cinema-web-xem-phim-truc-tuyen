"""Public screening discovery, a moderated chat and permission-gated controls."""

from django.utils.translation import gettext
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, Value, When
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from ..engagement_models import PremiereReminder
from ..models import Premiere, PremiereMessage
from ..moderation import classify_comment_v1
from ..access import can_watch
from ..premiere_history import screening_scope, with_screening_clock
from ..premieres import can_manage_premieres, can_view_premiere, premiere_phase, premiere_state, premiere_times


def _screening_rows():
    return with_screening_clock(Premiere.objects.filter(
        episode__movie__published=True, episode__status='ready',
    ).select_related('episode__movie'))


def _visible_screening(request, pk):
    rows = Premiere.objects.select_related('episode__movie')
    if not can_manage_premieres(request.user):
        rows = rows.filter(episode__movie__published=True)
    return get_object_or_404(rows, pk=pk)


@require_GET
def premieres(request):
    now = timezone.now()
    view = request.GET.get('view', 'active')
    if view not in ('active', 'history', 'cancelled'):
        view = 'active'
    rows = _screening_rows()
    subsets = {key: screening_scope(rows, key, now) for key in ('active', 'history', 'cancelled')}
    counts = {key: queryset.count() for key, queryset in subsets.items()}
    if view == 'active':
        selected = subsets[view].alias(phase_order=Case(When(clock_start__lte=now, then=Value(0)), default=Value(1))).order_by('phase_order', 'clock_start', 'pk')
    else:
        selected = subsets[view].order_by('-clock_end', '-scheduled_at', '-pk')
    page = Paginator(selected, 18).get_page(request.GET.get('page'))
    screenings = [{'premiere': screening, 'state': premiere_state(screening, request.user, now, include_messages=False),
                   'times': premiere_times(screening)} for screening in page]
    if request.user.is_authenticated:
        reminders = set(PremiereReminder.objects.filter(
            user=request.user, premiere_id__in=[item['premiere'].pk for item in screenings],
        ).values_list('premiere_id', flat=True))
        for item in screenings:
            item['reminding'] = item['premiere'].pk in reminders
    return render(request, 'cinema/premieres.html', {
        'premieres': page, 'screenings': screenings,
        'can_manage_premiere': can_manage_premieres(request.user),
        'screening_view': view, 'screening_counts': counts,
        'screening_tabs': [
            {'key': key, 'label': label, 'count': counts[key], 'active': key == view, 'url': '?view=' + key}
            for key, label in (('active', gettext('Đang chiếu & sắp tới')), ('history', gettext('Lịch sử công chiếu')), ('cancelled', gettext('Đã hủy')))
        ],
        'previous_page_url': f'?view={view}&page={page.previous_page_number()}' if page.has_previous() else '',
        'next_page_url': f'?view={view}&page={page.next_page_number()}' if page.has_next() else '',
    })


@login_required
@require_GET
@never_cache
def premiere(request, pk):
    screening = _visible_screening(request, pk)
    state = premiere_state(screening, request.user)
    can_remind = state['can_watch'] and state['status'] == Premiere.Status.SCHEDULED
    return render(request, 'cinema/premiere.html', {
        'premiere': screening, 'episode': screening.episode, 'premiere_state': state,
        'can_manage_premiere': state['can_manage'], 'can_watch_premiere': state['can_watch'],
        'premiere_ticket_url': state['ticket_url'],
        'screening_times': premiere_times(screening),
        'can_remind': can_remind,
        'reminding': can_remind and PremiereReminder.objects.filter(user=request.user, premiere=screening).exists(),
        'screening_archive': state['status'] in (Premiere.Status.ENDED, Premiere.Status.CANCELLED),
        'vod_url': reverse('watch', args=[screening.episode_id]) if state['status'] == Premiere.Status.ENDED and can_watch(request.user, screening.episode) else '',
    })


@login_required
@require_http_methods(['GET', 'POST'])
@never_cache
def premiere_state_view(request, pk):
    screening = _visible_screening(request, pk)
    if request.method == 'POST':
        if not can_view_premiere(request.user, screening):
            raise PermissionDenied(gettext('Suất chiếu này cần quyền xem phù hợp.'))
        if request.POST.get('action') != 'chat':
            return JsonResponse({'error': gettext('Thao tác không hợp lệ.')}, status=400)
        if premiere_phase(screening) not in (Premiere.Status.SCHEDULED, Premiere.Status.LIVE):
            return JsonResponse({'error': gettext('Trò chuyện của buổi công chiếu đã đóng.')}, status=409)
        content = request.POST.get('content', '').strip()
        if not 1 <= len(content) <= 500:
            return JsonResponse({'error': gettext('Tin nhắn cần 1–500 ký tự.')}, status=400)
        if not cache.add(f'premiere-chat:{pk}:{request.user.pk}', 1, timeout=2):
            response = JsonResponse({'error': gettext('Bạn đang gửi quá nhanh. Vui lòng đợi 2 giây.')}, status=429)
            response['Retry-After'] = '2'
            return response
        matches = classify_comment_v1(content)
        PremiereMessage.objects.create(premiere=screening, user=request.user, content=content, hidden=bool(matches), moderation_matches=matches)
        state = premiere_state(screening, request.user)
        if matches:
            state['notice'] = gettext('Tin nhắn đang chờ quản trị viên kiểm duyệt.')
        return JsonResponse(state)
    return JsonResponse(premiere_state(screening, request.user))


@login_required
@require_POST
@never_cache
def premiere_control(request, pk):
    if not can_manage_premieres(request.user):
        raise PermissionDenied(gettext('Bạn chưa được cấp quyền tổ chức công chiếu.'))
    with transaction.atomic():
        screening = get_object_or_404(Premiere.objects.select_for_update().select_related('episode__movie'), pk=pk)
        if request.POST.get('state_version') != str(screening.state_version):
            return JsonResponse({**premiere_state(screening, request.user), 'error': gettext('Suất chiếu vừa thay đổi. Vui lòng kiểm tra lại.')}, status=409)
        action = request.POST.get('action')
        phase = premiere_phase(screening)
        now = timezone.now()
        if action == 'start' and phase == Premiere.Status.SCHEDULED:
            if not can_view_premiere(request.user, screening):
                raise PermissionDenied(gettext('Nguồn phim chưa sẵn sàng để công chiếu.'))
            screening.status = Premiere.Status.LIVE
            screening.started_at = now
        elif action == 'end' and phase == Premiere.Status.LIVE:
            screening.status = Premiere.Status.ENDED
            screening.ended_at = now
        elif action == 'cancel' and phase == Premiere.Status.SCHEDULED:
            screening.status = Premiere.Status.CANCELLED
            screening.ended_at = now
        else:
            return JsonResponse({'error': gettext('Không thể thực hiện thao tác ở trạng thái hiện tại.')}, status=400)
        screening.state_version += 1
        screening.save(update_fields=['status', 'started_at', 'ended_at', 'state_version', 'updated_at'])
        LogEntry.objects.log_actions(
            user_id=request.user.pk, queryset=Premiere.objects.filter(pk=screening.pk),
            action_flag=CHANGE, change_message=gettext('Công chiếu: %(action)s') % {'action': action}, single_object=True,
        )
        return JsonResponse(premiere_state(screening, request.user, now))
