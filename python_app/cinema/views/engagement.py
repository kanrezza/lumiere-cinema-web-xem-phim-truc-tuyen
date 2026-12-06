"""Manage per-account follows, screening reminders and read state."""

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from ..engagement import remaining_reminders, sync_notifications, visible_notifications
from ..engagement_models import MovieFollow, PremiereReminder
from ..models import Movie, Premiere, User
from ..premieres import can_view_premiere, premiere_phase


def _require_active(user):
    if not user.is_active or user.erased_at:
        raise PermissionDenied


@login_required
@require_GET
@never_cache
def notifications(request):
    user = request.user
    _require_active(user)
    sync_notifications(user)
    if request.GET.get('view') == 'following':
        return render(request, 'cinema/notifications.html', {
            'following_view': True,
            'follows': MovieFollow.objects.filter(
                user=user, movie__published=True, movie__kind='series',
            ).select_related('movie').order_by('-created_at', '-pk'),
            'reminders': remaining_reminders(user),
        })

    rows = visible_notifications(user).select_related('episode__movie', 'premiere__episode__movie')
    return render(request, 'cinema/notifications.html', {
        'notifications': Paginator(rows, 30).get_page(request.GET.get('page')),
        'has_unread': rows.filter(read_at__isnull=True).exists(),
    })


@login_required
@require_GET
@never_cache
def notification_summary(request):
    user = request.user
    _require_active(user)
    sync_notifications(user)
    return JsonResponse({
        'unread': visible_notifications(user).filter(read_at__isnull=True).count(),
    })


@login_required
@require_POST
@never_cache
def notification_read(request):
    _require_active(request.user)
    notifications = visible_notifications(request.user).filter(read_at__isnull=True)
    notification_id = request.POST.get('notification')
    if notification_id == 'all':
        notifications.update(read_at=timezone.now())
    elif notification_id and notification_id.isascii() and notification_id.isdecimal() and len(notification_id) <= 18:
        notifications.filter(pk=int(notification_id)).update(read_at=timezone.now())
    else:
        return HttpResponseBadRequest(gettext('Thao tác không hợp lệ.'))
    return redirect('notifications')


@login_required
@require_POST
@never_cache
@transaction.atomic
def movie_follow(request, slug):
    user = get_object_or_404(User.objects.select_for_update(), pk=request.user.pk)
    _require_active(user)
    movie = get_object_or_404(Movie, slug=slug, published=True, kind='series')
    action = request.POST.get('action')
    if action == 'follow':
        MovieFollow.objects.get_or_create(
            user=user, movie=movie,
            defaults={'initial_episode_ids': lambda: list(movie.episodes.filter(status='ready').values_list('pk', flat=True))},
        )
    elif action == 'unfollow':
        MovieFollow.objects.filter(user=user, movie=movie).delete()
    else:
        return HttpResponseBadRequest(gettext('Thao tác không hợp lệ.'))
    if request.POST.get('return_to') == 'following':
        return redirect(reverse('notifications') + '?view=following')
    return redirect('movie', slug=movie.slug)


@login_required
@require_POST
@never_cache
@transaction.atomic
def premiere_reminder(request, pk):
    user = get_object_or_404(User.objects.select_for_update(), pk=request.user.pk)
    _require_active(user)
    screening = get_object_or_404(
        Premiere.objects.select_related('episode__movie'), pk=pk, episode__movie__published=True,
    )
    action = request.POST.get('action')
    if action == 'remind':
        if not can_view_premiere(user, screening):
            raise PermissionDenied(gettext('Suất chiếu này cần quyền xem phù hợp.'))
        if premiere_phase(screening) == Premiere.Status.SCHEDULED:
            PremiereReminder.objects.get_or_create(user=user, premiere=screening)
    elif action == 'cancel':
        PremiereReminder.objects.filter(user=user, premiere=screening).delete()
    else:
        return HttpResponseBadRequest(gettext('Thao tác không hợp lệ.'))

    return_to = request.POST.get('return_to')
    if return_to == 'following':
        return redirect(reverse('notifications') + '?view=following')
    if return_to == 'premieres':
        return redirect('premieres')
    return redirect('premiere', pk=pk)
