"""Count the private video files and reclaim only selected, inactive versions."""

import re
import shutil
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from uuid import UUID

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from .models import Episode, VideoVersion
from .video_versions import VersionError, lock_asset, validate_output


_MANAGED_ORIGINAL = re.compile(r'originals/[a-f0-9]{32}\.(?:mp4|mkv|mov|webm)')
_FINISHED = {VideoVersion.Status.READY, VideoVersion.Status.FAILED}


@dataclass
class VersionStorage:
    version: VideoVersion
    hls_bytes: int
    original_bytes: int | None
    reclaimable: bool
    reason: str

    @property
    def reclaimable_bytes(self):
        return self.hls_bytes + (self.original_bytes or 0) if self.reclaimable else 0


@dataclass
class StorageOverview:
    original_bytes: int = 0
    current_bytes: int = 0
    inactive_bytes: int = 0
    untracked_bytes: int = 0
    incomplete: bool = False
    rows: list[VersionStorage] = field(default_factory=list)

    @property
    def total_bytes(self):
        return self.original_bytes + self.current_bytes + self.inactive_bytes + self.untracked_bytes

    @property
    def reclaimable_bytes(self):
        return sum(row.reclaimable_bytes for row in self.rows)


def _entries(directory):
    """Return entries, or flag a directory that could not be inspected safely."""
    try:
        if not S_ISDIR(directory.lstat().st_mode):
            return (), False
        return tuple(directory.iterdir()), True
    except FileNotFoundError:
        return (), True
    except OSError:
        return (), False


def _hls_size(directory):
    entries, safe = _entries(directory)
    total = 0
    for entry in entries:
        try:
            info = entry.lstat()
        except OSError:
            safe = False
            continue
        if S_ISREG(info.st_mode):
            total += info.st_size
        else:
            safe = False
    return total, safe


def _source_info(root, name):
    if not name:
        return None
    try:
        path = (root / name).resolve(strict=True)
        if path.is_relative_to(root):
            info = path.stat()
            if S_ISREG(info.st_mode):
                return info
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _source_key(info):
    return info.st_dev, info.st_ino


def _removable_original(root, name, sources):
    if not _MANAGED_ORIGINAL.fullmatch(name):
        return None
    path = root / name
    try:
        if not S_ISDIR(path.parent.lstat().st_mode):
            return None
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not S_ISREG(info.st_mode) or info.st_nlink != 1:
        return None
    if any(
        source is not None and _source_key(source) == _source_key(info)
        for source in sources
    ):
        return None
    return path


def _protected_reason(version, current, rollback_id, now):
    if version.status == VideoVersion.Status.RECLAIMING:
        return ''
    if version.status not in _FINISHED:
        return _('Đang chờ hoặc đang xử lý')
    if version.pk == rollback_id:
        return _('Giữ để khôi phục')
    if version.activated_at is not None:
        # All earlier generations stopped receiving new tickets no later
        # than the activation of the current one. Include a clock grace period.
        expiry = timedelta(seconds=settings.STREAM_TOKEN_AGE + 60)
        if not current or not current.activated_at or current.activated_at + expiry > now:
            return _('Đang giữ vé xem của bản trước')
    return ''


def _uuid_directory(path):
    try:
        identifier = UUID(path.name)
    except ValueError:
        return None
    return identifier if str(identifier) == path.name else None


def storage_overview():
    root = Path(settings.PRIVATE_MEDIA_ROOT).resolve()
    episodes = list(Episode.objects.values_list('pk', 'asset_id', 'source'))
    active = {asset_id for _, asset_id, _ in episodes}
    versions = list(VideoVersion.objects.select_related('episode__movie').order_by('-activated_at', '-created_at', '-id'))
    by_id = {version.pk: version for version in versions}
    refs = Counter(source for _, _, source in episodes if source)
    refs.update(version.source_name for version in versions if version.source_name)

    original_files = {}
    source_counts = Counter()
    for name, count in refs.items():
        info = _source_info(root, name)
        if info is not None:
            key = _source_key(info)
            original_files[key] = info.st_size
            source_counts[key] += count
    direct, originals_ok = _entries(root / 'originals')
    for file in direct:
        try:
            info = file.lstat()
        except OSError:
            originals_ok = False
            continue
        if S_ISREG(info.st_mode):
            original_files[_source_key(info)] = info.st_size
        else:
            originals_ok = False

    result = StorageOverview(original_bytes=sum(original_files.values()), incomplete=not originals_ok)
    directories, hls_ok = _entries(root / 'hls')
    result.incomplete |= not hls_ok
    measured = {}
    for directory in directories:
        if directory.name.startswith('.'):
            continue
        identifier = _uuid_directory(directory)
        size, safe = _hls_size(directory)
        result.incomplete |= not safe or identifier is None
        if identifier is not None:
            measured[identifier] = size, safe
        if identifier in active:
            result.current_bytes += size
        elif identifier in by_id:
            result.inactive_bytes += size
        else:
            result.untracked_bytes += size

    rollbacks = {}
    now = timezone.now()
    for version in versions:
        if version.pk in active:
            continue
        if version.status == VideoVersion.Status.READY and version.activated_at is not None:
            rollbacks.setdefault(version.episode_id, version.pk)
        hls_bytes, safe = measured.get(version.pk, (0, hls_ok))
        original_bytes = None
        if originals_ok and _MANAGED_ORIGINAL.fullmatch(version.source_name):
            path = root / version.source_name
            try:
                info = path.lstat()
            except OSError:
                pass
            else:
                if S_ISREG(info.st_mode) and info.st_nlink == 1 and source_counts[_source_key(info)] == 1:
                    original_bytes = info.st_size
        reason = _protected_reason(version, by_id.get(version.episode.asset_id), rollbacks.get(version.episode_id), now)
        if not safe:
            reason = _('Cần kiểm tra lại kho video')
        reclaimable = not reason and (
            hls_bytes > 0 or original_bytes is not None or version.status == VideoVersion.Status.RECLAIMING
        )
        result.rows.append(VersionStorage(version, hls_bytes, original_bytes, reclaimable, reason))
    return result


def _original_sources(root, version):
    episode_sources = Episode.objects.exclude(source='').values_list('source', flat=True)
    version_sources = VideoVersion.objects.exclude(pk=version.pk).exclude(source_name='').values_list('source_name', flat=True)
    names = set(episode_sources).union(version_sources)
    return (_source_info(root, name) for name in names)


def reclaim_version(version_id, expected, *, include_original=False):
    """Commit a non-playable state before removing files so retries are safe."""
    target = VideoVersion.objects.filter(pk=version_id).values_list('episode_id', 'base_asset_id').first()
    if target is None:
        raise VersionError(_('Bản video đã thay đổi. Hãy tải lại trang.'))
    episode_id, base = target
    root = Path(settings.PRIVATE_MEDIA_ROOT).resolve()
    hls_root = root / 'hls'
    if not _entries(hls_root)[1]:
        raise VersionError(_('Cần kiểm tra lại kho video'))
    directory = hls_root / str(version_id)

    with ExitStack() as locks:
        for lock_id in sorted({expected, base} - {None}):
            locks.enter_context(lock_asset(lock_id))
        with transaction.atomic(durable=True):
            episode = Episode.objects.select_for_update().filter(pk=episode_id, asset_id=expected).first()
            version = VideoVersion.objects.filter(pk=version_id, episode_id=episode_id).first()
            if episode is None or version is None or Episode.objects.filter(asset_id=version_id).exists():
                raise VersionError(_('Bản video đã thay đổi. Hãy tải lại trang.'))
            current = VideoVersion.objects.filter(pk=expected, episode_id=episode_id).first()
            rollback = episode.video_versions.filter(
                status=VideoVersion.Status.READY, activated_at__isnull=False,
            ).exclude(pk=expected).order_by('-activated_at', '-created_at', '-id').first()
            reason = _protected_reason(version, current, rollback.pk if rollback else None, timezone.now())
            if reason:
                raise VersionError(reason)
            if version.activated_at is not None and version.status != VideoVersion.Status.RECLAIMING:
                if rollback is None:
                    raise VersionError(_('Giữ để khôi phục'))
                try:
                    validate_output(hls_root / str(rollback.pk), rollback.duration)
                except (OSError, PermissionDenied, ValueError):
                    raise VersionError(_('Cần một bản khôi phục còn phát được trước khi dọn.')) from None
            if not _hls_size(directory)[1]:
                raise VersionError(_('Cần kiểm tra lại kho video'))
            version.status = VideoVersion.Status.RECLAIMING
            version.save(update_fields=['status'])

        if include_original:
            original = _removable_original(root, version.source_name, _original_sources(root, version))
        else:
            original = None
        if directory.exists():
            shutil.rmtree(directory)
        if original is not None:
            original.unlink(missing_ok=True)
        version.delete()
