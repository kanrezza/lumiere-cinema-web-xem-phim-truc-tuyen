"""Aggregate-friendly playback records without an account foreign key."""

from django.db import models
from django.utils import timezone


class PlaybackSession(models.Model):
    id = models.UUIDField(primary_key=True, editable=False)
    episode = models.ForeignKey('cinema.Episode', on_delete=models.CASCADE, related_name='playback_sessions')
    recorded_at = models.DateTimeField(default=timezone.now, db_index=True)
    started = models.BooleanField(default=False)
    finished = models.BooleanField(default=False)
    failed = models.BooleanField(default=False)
    stalled = models.BooleanField(default=False)
