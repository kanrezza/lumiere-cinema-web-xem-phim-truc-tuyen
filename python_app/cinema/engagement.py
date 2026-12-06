"""Discover newly available episodes and due screening reminders on demand."""

from datetime import timedelta

from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone

from .engagement_models import MovieFollow, PremiereReminder, ViewerNotification
from .models import Episode, MovieRequest, Premiere, User
from .movie_request_models import linked_movie_ready
from .premieres import can_view_premiere, premiere_phase
from .series_follows import add_missing_follows, missing_season_follows

REMINDER_LEAD = timedelta(minutes=15)


def _has_vip_access(user):
    return user.is_staff or user.is_vip


def remaining_reminders(user, now=None):
    now = now if now is not None else timezone.now()
    reminders = PremiereReminder.objects.filter(
        user=user,
        premiere__status=Premiere.Status.SCHEDULED,
        premiere__started_at__isnull=True,
        premiere__scheduled_at__gt=now,
    ).select_related('premiere__episode__movie').order_by('premiere__scheduled_at')
    return [item for item in reminders if can_view_premiere(user, item.premiere)]


def _episode_events(user, now):
    follows = MovieFollow.objects.filter(user=user, movie__published=True, movie__kind='series')
    subscribed = dict(follows.values_list('movie_id', 'initial_episode_ids'))
    if not subscribed:
        return

    alerted = ViewerNotification.objects.filter(
        user=user, kind=ViewerNotification.Kind.EPISODE, episode_id=OuterRef('pk'),
    )
    candidates = Episode.objects.filter(movie_id__in=subscribed, status='ready').filter(~Exists(alerted))
    for episode_id, movie_id in candidates.values_list('pk', 'movie_id'):
        if episode_id not in subscribed[movie_id]:
            yield ViewerNotification(
                user=user, kind=ViewerNotification.Kind.EPISODE,
                event_key=f'episode:{episode_id}', episode_id=episode_id, created_at=now,
            )


def _premiere_events(user, now):
    started_alert = ViewerNotification.objects.filter(
        user=user, kind=ViewerNotification.Kind.PREMIERE_STARTED, premiere_id=OuterRef('premiere_id'),
    )
    reminders = PremiereReminder.objects.filter(user=user).filter(~Exists(started_alert)).filter(
        Q(premiere__scheduled_at__lte=now + REMINDER_LEAD) | Q(premiere__started_at__lte=now),
    ).exclude(premiere__status=Premiere.Status.CANCELLED).select_related('premiere__episode__movie')

    for reminder in reminders:
        premiere = reminder.premiere
        if not can_view_premiere(user, premiere):
            continue
        phase = premiere_phase(premiere, now)
        start = premiere.started_at or premiere.scheduled_at
        if phase == Premiere.Status.SCHEDULED and start - REMINDER_LEAD <= now < start:
            yield ViewerNotification(
                user=user, kind=ViewerNotification.Kind.PREMIERE_SOON,
                event_key=f'premiere-soon:{premiere.pk}:{start.isoformat()}',
                premiere=premiere, scheduled_for=start, created_at=max(reminder.created_at, start - REMINDER_LEAD),
            )
        elif phase in (Premiere.Status.LIVE, Premiere.Status.ENDED) and reminder.created_at <= start <= now:
            yield ViewerNotification(
                user=user, kind=ViewerNotification.Kind.PREMIERE_STARTED,
                event_key=f'premiere-started:{premiere.pk}', premiere=premiere,
                scheduled_for=start, created_at=start,
            )


def _movie_request_events(user, now):
    notified = ViewerNotification.objects.filter(user=user, movie_request_id=OuterRef('pk'))
    requests = MovieRequest.objects.filter(user=user, movie__isnull=False).filter(
        linked_movie_ready(OuterRef('movie_id')), ~Exists(notified),
    )
    for request_id in requests.values_list('pk', flat=True):
        yield ViewerNotification(
            user=user, kind=ViewerNotification.Kind.MOVIE_AVAILABLE,
            event_key=f'movie-request:{request_id}', movie_request_id=request_id, created_at=now,
        )


def _pending_events(user, now):
    events = [*_episode_events(user, now), *_premiere_events(user, now), *_movie_request_events(user, now)]
    if not events:
        return []
    existing = set(ViewerNotification.objects.filter(
        user=user, event_key__in=[event.event_key for event in events],
    ).values_list('event_key', flat=True))
    return [event for event in events if event.event_key not in existing]


def sync_notifications(user, now=None):
    # Observe the same readiness state as playback, including bulk updates
    # from the video worker. Most polling requests need no write transaction.
    now = now if now is not None else timezone.now()
    if not missing_season_follows(user) and not _pending_events(user, now):
        return
    with transaction.atomic():
        # Subscriptions and erasure take the same lock as delivery so a poll
        # cannot recreate data after an account or subscription is removed.
        active_user = User.objects.select_for_update().filter(
            pk=user.pk, is_active=True, erased_at__isnull=True,
        ).first()
        if active_user is not None:
            add_missing_follows(active_user, missing_season_follows(active_user))
            ViewerNotification.objects.bulk_create(
                _pending_events(active_user, now), batch_size=250,
            )


def visible_notifications(user):
    episodes = Q(episode__movie__published=True, episode__status='ready')
    screenings = Q(premiere__episode__movie__published=True, premiere__episode__status='ready')
    if not _has_vip_access(user):
        screenings &= Q(premiere__episode__movie__is_vip=False, premiere__audience=Premiere.Audience.FREE)
    screenings &= ~Q(premiere__status=Premiere.Status.CANCELLED)
    screenings &= (
        ~Q(kind=ViewerNotification.Kind.PREMIERE_SOON)
        | Q(scheduled_for=F('premiere__scheduled_at'))
    )
    requested_movies = Q(movie_request__user=user) & Q(linked_movie_ready(OuterRef('movie_request__movie_id')))
    return ViewerNotification.objects.filter(Q(user=user) & (episodes | screenings | requested_movies))
