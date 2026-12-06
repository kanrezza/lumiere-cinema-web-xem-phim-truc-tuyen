"""Warn Studio before the private media disk runs out of space."""

import shutil
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings


@dataclass(frozen=True)
class DiskAlert:
    level: str  # 'warning' or 'critical'
    free_bytes: int
    total_bytes: int

    @property
    def free_percent(self):
        return round(100 * self.free_bytes / self.total_bytes, 1)


def disk_alert():
    """Return a DiskAlert when free space is below the configured limits, else None."""
    root = Path(settings.PRIVATE_MEDIA_ROOT)
    try:
        usage = shutil.disk_usage(root if root.exists() else root.parent)
    except OSError:
        return None
    if usage.total <= 0:
        return None
    percent = 100 * usage.free / usage.total
    # One upload can need the source plus its HLS output, so keep room for a full-size file.
    reserve = settings.MAX_VIDEO_BYTES
    if percent < settings.STORAGE_CRITICAL_FREE_PERCENT or usage.free < reserve:
        return DiskAlert('critical', usage.free, usage.total)
    if percent < settings.STORAGE_WARNING_FREE_PERCENT:
        return DiskAlert('warning', usage.free, usage.total)
    return None
