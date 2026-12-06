"""Intro markers proposed from matching audio across a season, awaiting Studio review."""

from django.db import models
from django.utils import timezone


class IntroSuggestion(models.Model):
    episode = models.OneToOneField('cinema.Episode', on_delete=models.CASCADE, related_name='intro_suggestion')
    # The suggestion only describes the video that was analysed.
    asset_id = models.UUIDField()
    start_seconds = models.PositiveIntegerField(null=True, blank=True)
    end_seconds = models.PositiveIntegerField(null=True, blank=True)
    matched_episodes = models.PositiveSmallIntegerField(default=0)
    dismissed = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)

    @property
    def found(self):
        return self.start_seconds is not None and self.end_seconds is not None

    def __str__(self):
        return f'{self.episode} · {self.start_seconds}–{self.end_seconds}'
