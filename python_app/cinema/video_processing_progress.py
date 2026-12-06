"""Private progress snapshots shared by the video worker and Studio."""

import json
import math
import time
from pathlib import Path
from uuid import UUID

from django.conf import settings


PROGRESS_FILENAME = 'progress.json'
PROGRESS_STALE_SECONDS = 180
STAGES = {'probing', 'encoding', 'finalizing'}


class VideoProcessingProgress:
    def __init__(self, workspace: Path, duration: float):
        self.path = workspace / PROGRESS_FILENAME
        self.duration = duration
        self._last_written = 0.0

    def write(self, stage, *, index=0, qualities=(), seconds=0, force=False):
        now = time.monotonic()
        if not force and now - self._last_written < 1:
            return
        self._last_written = now
        fraction = max(0, min(1, seconds / self.duration)) if self.duration else 0
        percent = min(99, int(100 * (index + fraction) / len(qualities))) if qualities else 0
        rows = []
        for tier, quality in enumerate(qualities):
            if tier < index:
                completed = 100
            elif tier == index:
                completed = int(100 * fraction)
            else:
                completed = 0
            rows.append({'quality': quality, 'percent': completed})
        document = {
            'stage': stage,
            'percent': percent,
            'quality': qualities[index] if index < len(qualities) and stage == 'encoding' else None,
            'renditions': rows,
            'updated_at': time.time(),
        }
        temporary = self.path.with_suffix('.tmp')
        try:
            temporary.write_text(json.dumps(document), encoding='utf-8')
            temporary.replace(self.path)
        except OSError:
            # A missing progress meter must not abort an otherwise working encode.
            pass


def _valid_percentage(value, maximum=100):
    return type(value) is int and 0 <= value <= maximum


def _valid_quality(value):
    return type(value) is int and 2 <= value <= 1440


def read_video_progress(asset_id, *, private_root=None):
    """Return a normalized snapshot, or None for old, missing or invalid state."""
    try:
        asset = UUID(str(asset_id))
        root = Path(private_root if private_root is not None else settings.PRIVATE_MEDIA_ROOT)
        path = root / 'hls' / '.processing' / str(asset) / PROGRESS_FILENAME
        if path.stat().st_size > 8192:
            return None
        data = json.loads(path.read_text(encoding='utf-8'))
        stage = data['stage']
        percent = data['percent']
        quality = data['quality']
        renditions = data['renditions']
        updated_at = data['updated_at']
        if (
            stage not in STAGES or not _valid_percentage(percent, 99)
            or (quality is not None and not _valid_quality(quality))
            or not isinstance(renditions, list) or len(renditions) > 5
            or not all(_valid_quality(row['quality']) and _valid_percentage(row['percent']) for row in renditions)
            or type(updated_at) not in (float, int) or not math.isfinite(updated_at)
            or updated_at <= 0
        ):
            return None
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return None
    return {
        'stage': stage,
        'percent': percent,
        'quality': quality,
        'renditions': [{'quality': row['quality'], 'percent': row['percent']} for row in renditions],
        'updated_at': updated_at,
        'stale': time.time() - updated_at > PROGRESS_STALE_SECONDS,
    }
