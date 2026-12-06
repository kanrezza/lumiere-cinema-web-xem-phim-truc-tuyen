"""Account-owned subscriptions and the in-app inbox."""

from django.conf import settings
from django.db import models
from django.utils import timezone


class MovieFollow(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    movie = models.ForeignKey('cinema.Movie', on_delete=models.CASCADE)
    # Exclude episodes already available at the start of this subscription.
    initial_episode_ids = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'movie'], name='unique_movie_follow'),
        ]


class PremiereReminder(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    premiere = models.ForeignKey('cinema.Premiere', on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'premiere'], name='unique_premiere_reminder'),
        ]


class ViewerNotification(models.Model):
    class Kind(models.TextChoices):
        EPISODE = 'episode'
        PREMIERE_SOON = 'premiere_soon'
        PREMIERE_STARTED = 'premiere_started'
        MOVIE_AVAILABLE = 'movie_available'

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    event_key = models.CharField(max_length=100)
    episode = models.ForeignKey('cinema.Episode', on_delete=models.CASCADE, null=True, blank=True)
    premiere = models.ForeignKey('cinema.Premiere', on_delete=models.CASCADE, null=True, blank=True)
    movie_request = models.ForeignKey('cinema.MovieRequest', on_delete=models.CASCADE, null=True, blank=True)
    scheduled_for = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [
            models.UniqueConstraint(fields=['user', 'event_key'], name='unique_viewer_notification'),
        ]
        indexes = [
            models.Index(fields=['user', 'read_at', '-created_at'], name='viewer_inbox_recent_idx'),
        ]
