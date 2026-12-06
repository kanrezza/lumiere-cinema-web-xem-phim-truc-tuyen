"""Measure published HLS output in private storage without reading video bytes."""
from pathlib import Path
from stat import S_ISREG

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, SuspiciousFileOperation

from .video_quality import Rendition, asset_renditions, media_segments


def _regular_size(path):
    entry = path.lstat()
    if not S_ISREG(entry.st_mode):
        raise ValueError('Expected a regular video file')
    return entry.st_size


def source_size(episode):
    if not episode.source:
        return None
    try:
        return _regular_size(Path(episode.source.path))
    except (OSError, ValueError, NotImplementedError, SuspiciousFileOperation):
        return None


def _rendition_size(directory, rendition):
    playlist = directory / rendition.playlist
    playlist_size = _regular_size(playlist)
    if playlist_size > 2 * 1024 * 1024:
        raise ValueError('Playlist exceeds the inventory size limit')
    _, segments = media_segments(playlist, rendition)
    segment_names = {name for name, _, _ in segments}
    return playlist_size + sum(_regular_size(directory / name) for name in segment_names)


def asset_sizes(asset_id):
    """Return per-rendition sizes and whether the inventory is incomplete."""
    directory = settings.PRIVATE_MEDIA_ROOT / 'hls' / str(asset_id)
    try:
        if directory.is_symlink() or not directory.is_dir():
            return [], True
        stat = directory.stat()
    except OSError:
        return [], True

    key = f'video-inventory:{asset_id}:{stat.st_ino}:{stat.st_mtime_ns}'
    cached = cache.get(key)
    if cached is not None:
        return cached

    try:
        metadata = directory / 'quality.json'
        if metadata.is_symlink():
            return [], True
        if metadata.exists():
            renditions = asset_renditions(directory)
        else:
            # Legacy media manifests are single-rendition. Measure the saved
            # files without running ffprobe on every older asset in the list.
            renditions = [Rendition(1, 2, 2, 'index.m3u8', 4000000)]
    except (OSError, PermissionDenied):
        return [], True

    outputs = []
    incomplete = False
    for rendition in renditions:
        try:
            size = _rendition_size(directory, rendition)
        except (OSError, ValueError):
            incomplete = True
            continue
        quality = None if rendition.playlist == 'index.m3u8' else rendition.height
        outputs.append((quality, size))

    result = outputs, incomplete
    cache.set(key, result, 60)
    return result
