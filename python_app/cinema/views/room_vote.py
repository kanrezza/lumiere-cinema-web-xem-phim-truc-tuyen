"""Shared ballots for choosing the next film in a watch room."""
from contextlib import nullcontext

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_http_methods

from ..access import can_watch, require_watch
from ..models import Episode
from ..room_vote_models import RoomFilmNomination, RoomFilmPoll, RoomFilmVote
from ..rooms.access import accessible_room, active_room_member
from ..rooms.playlist import append_playlist_item, playlist_episode_data, renumber_playlist
from ..validation import positive_id


MAX_NOMINATIONS = 12


def room_vote_round(room):
    return RoomFilmPoll.objects.filter(room=room).values_list('round_number', flat=True).first() or 1


def _standings(room, poll):
    if poll is None:
        return []
    active_voters = Q(votes__member__room=room, votes__member__active=True,
                      votes__member__banned=False, votes__member__user__is_active=True)
    eligible_voters = active_voters & (
        Q(episode__movie__is_vip=False) | Q(votes__member__user__is_staff=True)
        | Q(votes__member__user__vip_until__gt=timezone.now())
    )
    entries = poll.nominations.select_related('episode__movie').annotate(
        score=Count('votes', filter=eligible_voters),
    ).order_by('-score', 'pk')
    return [entry for entry in entries if entry.episode_id != room.episode_id and can_watch(room.host, entry.episode)]


def _snapshot(room, member, poll):
    entries = _standings(room, poll)
    top_score = entries[0].score if entries else 0
    selected = poll.selected_episode if poll else None
    if selected and not can_watch(room.host, selected):
        selected = None
    is_host = member.user_id == room.host_id
    return {
        'round_number': poll.round_number if poll else 1,
        'my_nomination': RoomFilmVote.objects.filter(member=member).values_list('nomination_id', flat=True).first(),
        'selected': playlist_episode_data(selected) if selected else None,
        'nominations': [
            {
                **playlist_episode_data(entry.episode),
                'id': entry.pk,
                'score': entry.score,
                'can_vote': can_watch(member.user, entry.episode),
                'can_select': is_host and entry.score == top_score and top_score > 0,
            }
            for entry in entries
        ],
    }


def _queue_next(room, episode):
    added = append_playlist_item(room, episode)
    items = list(room.playlist_items.values_list('pk', 'episode_id'))
    selected_id = next(pk for pk, episode_id in items if episode_id == episode.pk)
    original = [pk for pk, _ in items]
    remaining = [(pk, episode_id) for pk, episode_id in items if pk != selected_id]
    order = [pk for pk, _ in remaining]
    next_index = next((index + 1 for index, (_, episode_id) in enumerate(remaining)
                       if episode_id == room.episode_id), 0)
    order.insert(next_index, selected_id)
    if order != original:
        renumber_playlist(room, order)
    if added or order != original:
        room.playlist_version += 1
        room.save(update_fields=['playlist_version'])


@login_required
@require_http_methods(['GET', 'POST'])
@cache_control(private=True, no_store=True)
def room_vote(request, pk):
    is_post = request.method == 'POST'
    with transaction.atomic() if is_post else nullcontext():
        room = accessible_room(request, pk, lock=is_post)
        member = active_room_member(request, room)
        poll = RoomFilmPoll.objects.select_related('selected_episode__movie').filter(room=room).first()
        if not is_post:
            return JsonResponse(_snapshot(room, member, poll))
        action = request.POST.get('action')
        wants_json = request.headers.get('Accept') == 'application/json'

        def respond(message, status=200):
            if wants_json:
                key = 'message' if status == 200 else 'error'
                return JsonResponse({**_snapshot(room, member, poll), key: message}, status=status)
            if status == 200:
                messages.success(request, message)
            else:
                messages.error(request, message)
            return redirect(reverse('room', args=[pk]) + '#room-film-vote')

        if action == 'select' and room.host_id != request.user.pk:
            raise PermissionDenied
        if request.POST.get('round_number') != str(poll.round_number if poll else 1):
            return respond(_('Vòng bình chọn đã đổi. Vui lòng chọn lại.'), 409)
        if action == 'nominate':
            episode = get_object_or_404(Episode.objects.select_related('movie'),
                                        pk=positive_id(request.POST.get('episode')),
                                        status='ready', movie__published=True)
            require_watch(request.user, episode)
            if not can_watch(room.host, episode):
                return respond(_('Chủ phòng chưa có quyền xem phim này.'), 400)
            if episode.pk == room.episode_id:
                return respond(_('Phim này đang được chiếu trong phòng.'), 400)
            if poll is None:
                poll = RoomFilmPoll.objects.create(room=room)
            if poll.nominations.filter(episode=episode).exists():
                return respond(_('Phim này đã có trong vòng bình chọn.'))
            # Stale candidates should not use up the limit for a new nomination.
            valid_ids = [entry.pk for entry in _standings(room, poll)]
            if len(valid_ids) >= MAX_NOMINATIONS:
                return respond(_('Vòng bình chọn đã đủ 12 đề cử.'), 400)
            poll.nominations.exclude(pk__in=valid_ids).delete()
            RoomFilmNomination.objects.create(poll=poll, episode=episode, proposed_by=member)
            return respond(_('Đã thêm phim vào bình chọn.'))
        if action not in {'vote', 'select'}:
            return respond(_('Thao tác không hợp lệ.'), 400)

        nomination_id = positive_id(request.POST.get('nomination'))
        entries = _standings(room, poll)
        nomination = next((entry for entry in entries if entry.pk == nomination_id), None)
        if nomination is None:
            return respond(_('Đề cử này không còn khả dụng.'), 409)
        if action == 'vote':
            require_watch(request.user, nomination.episode)
            RoomFilmVote.objects.update_or_create(member=member, defaults={'nomination': nomination})
            return respond(_('Đã lưu phiếu bình chọn.'))

        if nomination.score == 0 or nomination.score != entries[0].score:
            return respond(_('Chọn phim đang có nhiều phiếu nhất.'), 409)
        try:
            _queue_next(room, nomination.episode)
        except ValueError as error:
            return respond(str(error), 400)
        poll.nominations.all().delete()
        poll.selected_episode = nomination.episode
        poll.round_number += 1
        poll.save(update_fields=['selected_episode', 'round_number'])
        return respond(_('Đã đưa phim thắng bình chọn lên lịch chiếu tiếp theo.'))
