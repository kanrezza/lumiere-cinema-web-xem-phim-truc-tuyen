"""Prepare and switch private HLS assets while keeping the previous versions."""

import shutil
import subprocess
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from stat import S_ISREG
from tempfile import mkdtemp

from django.conf import settings
from django.core.exceptions import PermissionDenied, SuspiciousFileOperation
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_noop

from .management.commands.process_videos import _encoding_progress, episode_lock, run_encoder
from .models import Episode, Premiere, VideoVersion
from .premieres import premiere_phase
from .video_compaction import encode_compact
from .video_processing_progress import VideoProcessingProgress
from .video_quality import asset_renditions, media_segments


class VersionError(Exception):
    pass


def asset_directory(asset_id):
    return settings.PRIVATE_MEDIA_ROOT / 'hls' / str(asset_id)


def source_path(name):
    storage = Episode._meta.get_field('source').storage
    path = Path(storage.path(name))
    if not path.resolve().is_relative_to(Path(storage.location).resolve()) or not S_ISREG(path.lstat().st_mode):
        raise ValueError('Expected a regular file in private storage')
    return path


def source_bytes(name):
    try:
        return source_path(name).stat().st_size
    except (OSError, ValueError, SuspiciousFileOperation):
        return None


def require_file(path, max_bytes=None):
    info = path.lstat()
    if not S_ISREG(info.st_mode) or info.st_size <= 0 or (max_bytes and info.st_size > max_bytes):
        raise ValueError('Expected a regular, nonempty HLS file')
    return path


def read_renditions(directory):
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError('HLS directory is missing')
    metadata = directory / 'quality.json'
    if metadata.exists() or metadata.is_symlink():
        require_file(metadata, 32768)
    else:
        require_file(directory / 'index.m3u8', 2 * 1024**2)
    return asset_renditions(directory)


def validate_output(directory, source_duration):
    for rendition in read_renditions(directory):
        playlist = require_file(directory / rendition.playlist, 2 * 1024**2)
        _, segments = media_segments(playlist, rendition)
        if '#EXT-X-ENDLIST' not in playlist.read_text(encoding='utf-8').splitlines():
            raise ValueError('Incomplete HLS playlist')
        names = {name for name, _, _ in segments}
        if len(names) != len(segments):
            raise ValueError('Duplicate HLS segment')
        for name in names:
            require_file(directory / name)
        measured = segments[-1][1] + segments[-1][2]
        tolerance = max(.5, min(2, source_duration * .005))
        if source_duration > 0 and abs(measured - source_duration) > tolerance:
            raise ValueError('HLS duration differs from its source')


@contextmanager
def lock_asset(asset_id):
    work_root = asset_directory(asset_id).parent / '.processing'
    work_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with episode_lock(work_root / f'{asset_id}.lock') as locked:
        if not locked:
            raise VersionError(_('Video đang được xử lý. Hãy thử lại sau.'))
        yield work_root


def live_episode(pk, expected):
    episode = Episode.objects.select_for_update().filter(pk=pk, asset_id=expected, status='ready').first()
    if episode is None:
        raise VersionError(_('Bản đang phát đã thay đổi. Hãy tải lại trang.'))
    return episode


def queue_version(pk, expected, mode, upload=None):
    source_field = Episode._meta.get_field('source')
    saved_name = None
    try:
        with lock_asset(expected):
            # Copying between the upload spool and external private storage may
            # take time. Keep the database write transaction short.
            with transaction.atomic():
                episode = live_episode(pk, expected)
                working = VideoVersion.objects.filter(
                    episode_id=pk, status__in=(VideoVersion.Status.PENDING, VideoVersion.Status.PROCESSING),
                    base_asset_id=expected,
                )
                if working.exists():
                    raise VersionError(_('Đã có bản thử đang chờ hoặc đang xử lý.'))
            name = episode.source.name
            if mode == VideoVersion.Mode.REPLACEMENT:
                saved_name = source_field.storage.save(source_field.generate_filename(episode, upload.name), upload)
                name = saved_name
            elif source_bytes(name) is None:
                raise VersionError(_('Không tìm thấy file gốc trong kho video.'))
            with transaction.atomic():
                episode = live_episode(pk, expected)
                return VideoVersion.objects.create(
                    episode=episode, base_asset_id=episode.asset_id, mode=mode, source_name=name,
                )
    except Exception:
        if saved_name is not None and not VideoVersion.objects.filter(source_name=saved_name).exists():
            source_field.storage.delete(saved_name)
        raise


def activate_version(pk, expected, target_id):
    with lock_asset(expected):
        version = VideoVersion.objects.filter(episode_id=pk, pk=target_id).first()
        if not version or version.status != VideoVersion.Status.READY or version.pk == expected:
            raise VersionError(_('Bản video đã chọn hiện không thể kích hoạt.'))
        if version.activated_at is None and version.base_asset_id != expected:
            raise VersionError(_('Bản thử thuộc một phiên bản cũ. Hãy tạo bản thử mới.'))
        try:
            validate_output(asset_directory(version.pk), version.duration)
        except (OSError, PermissionDenied, ValueError):
            raise VersionError(_('Bản phát bị thiếu hoặc không hợp lệ. Video đang phát được giữ nguyên.')) from None
        with transaction.atomic():
            episode = live_episode(pk, expected)
            now = timezone.now()
            premieres = Premiere.objects.filter(
                Q(started_at__lte=now) | Q(started_at__isnull=True, scheduled_at__lte=now),
                episode=episode, status__in=(Premiere.Status.SCHEDULED, Premiere.Status.LIVE),
            ).select_related('episode')
            if any(premiere_phase(premiere, now) == Premiere.Status.LIVE for premiere in premieres):
                raise VersionError(_('Suất chiếu đang diễn ra. Hãy đổi bản video sau khi kết thúc.'))
            VideoVersion.objects.get_or_create(pk=episode.asset_id, defaults={
                'episode': episode, 'source_name': episode.source.name, 'duration': episode.duration,
                'mode': VideoVersion.Mode.PREVIOUS, 'status': VideoVersion.Status.READY,
                'activated_at': now,
            })
            version.activated_at = now
            version.save(update_fields=['activated_at'])
            episode.asset_id = version.pk
            episode.source = version.source_name
            episode.duration = version.duration
            episode.save(update_fields=['asset_id', 'source', 'duration'])


def process_version(encoder, version_id, base_asset_id):
    try:
        with lock_asset(base_asset_id) as work_root:
            version = VideoVersion.objects.filter(pk=version_id, status__in=(
                VideoVersion.Status.PENDING, VideoVersion.Status.PROCESSING,
            )).select_related('episode').first()
            if not version:
                return
            if version.episode.asset_id != base_asset_id or version.episode.status != 'ready':
                VideoVersion.objects.filter(pk=version.pk).update(
                    status=VideoVersion.Status.FAILED,
                    error=gettext_noop('Bản đang phát đã thay đổi. Hãy tạo bản thử mới.'),
                )
                return
            _encode_version(encoder, version, work_root)
    except VersionError:
        # The active asset has a separate worker or Studio operation in progress.
        return


def _encode_version(encoder, version, work_root):
    record = VideoVersion.objects.filter(pk=version.pk)
    record.update(status=VideoVersion.Status.PROCESSING, error='')
    workspace = work_root / str(version.pk)
    output = asset_directory(version.pk)
    error = gettext_noop('Không tạo được bản phát HLS. Kiểm tra video gốc hoặc nhật ký xử lý.')
    try:
        if workspace.exists():
            shutil.rmtree(workspace)
        workspace.mkdir(mode=0o700)
        staging = Path(mkdtemp(dir=workspace))
        progress = VideoProcessingProgress(workspace, duration=0)
        progress.write('probing', force=True)
        source = source_path(version.source_name)
        duration = encoder.probe_duration(source)
        progress.duration = duration
        if version.mode == VideoVersion.Mode.COMPACT:
            error = gettext_noop('Không tối ưu được nguồn. Cần H.264 1080p 8-bit progressive, SAR 1:1, không xoay và AAC-LC hoặc không tiếng.')
            encode_compact(source, staging, run_encode=partial(_run_compact, progress))
        else:
            token = _encoding_progress.set(progress)
            try:
                encoder.encode(source, staging)
            finally:
                _encoding_progress.reset(token)
        validate_output(staging, duration)
        if output.exists():
            # An interrupted worker may have completed the filesystem rename
            # before recording READY. This asset has never been activated.
            shutil.rmtree(output)
        staging.rename(output)
    except KeyboardInterrupt:
        record.update(status=VideoVersion.Status.PENDING, error='')
        raise
    except (OSError, PermissionDenied, SuspiciousFileOperation, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        if isinstance(exc, subprocess.TimeoutExpired):
            error = gettext_noop('Xử lý video vượt quá thời gian cho phép.')
        elif isinstance(exc, OSError):
            error = gettext_noop('Không thể đọc hoặc ghi file trong kho video. Kiểm tra file và dung lượng ổ đĩa.')
        record.update(status=VideoVersion.Status.FAILED, error=error)
        encoder.stderr.write(f'VideoVersion {version.pk}: {type(exc).__name__}')
    else:
        record.update(status=VideoVersion.Status.READY, duration=duration, error='')
        encoder.stdout.write(encoder.style.SUCCESS(f'VideoVersion {version.pk}: ready'))
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def _run_compact(progress, arguments, index, qualities):
    progress.write('encoding', index=index, qualities=qualities, force=True)

    def update(seconds):
        progress.write('encoding', index=index, qualities=qualities, seconds=seconds)

    run_encoder(arguments, progress=update)
    progress.write('finalizing' if index == len(qualities) - 1 else 'encoding',
                   index=index, qualities=qualities, seconds=progress.duration, force=True)
