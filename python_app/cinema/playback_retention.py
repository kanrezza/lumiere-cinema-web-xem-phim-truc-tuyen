"""Keep playback statistics for a bounded period."""

from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .models import PlaybackSession

BATCH_SIZE = 5000


def prune_playback_sessions(days=None):
    """Delete sessions older than the retention window in small batches; return the count."""
    days = settings.PLAYBACK_SESSION_RETENTION_DAYS if days is None else days
    if days < 1:
        raise ValueError('Retention must be at least one day.')
    cutoff = timezone.now() - timedelta(days=days)
    removed = 0
    while True:
        batch = list(PlaybackSession.objects.filter(recorded_at__lt=cutoff).values_list('pk', flat=True)[:BATCH_SIZE])
        if not batch:
            return removed
        removed += PlaybackSession.objects.filter(pk__in=batch).delete()[0]
