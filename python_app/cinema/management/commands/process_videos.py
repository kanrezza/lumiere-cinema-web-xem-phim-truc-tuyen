import fcntl
import json
import os
import selectors
import shutil
import signal
import subprocess
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from tempfile import mkdtemp
from time import sleep

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import InterfaceError, OperationalError, close_old_connections, transaction
from django.utils.translation import gettext_noop

from cinema.models import Episode
from cinema.video_processing_progress import VideoProcessingProgress
from cinema.video_quality import encoding_renditions, master_playlist, probe_dimensions, write_quality_metadata


ENCODE_TIMEOUT = 6 * 3600
HOUSEKEEPING_PRUNE_SECONDS = 24 * 3600
_encoding_progress = ContextVar('video_encoding_progress', default=None)


def run_encoder(arguments, progress=None):
    """Read FFmpeg's machine-readable media time and enforce the wall-clock timeout."""
    if progress is None:
        subprocess.run(arguments, capture_output=True, check=True, timeout=ENCODE_TIMEOUT)
        return

    # Drain progress while the encoder runs. Its diagnostics are never sent to
    # Studio, as FFmpeg may print private source filenames.
    arguments = [*arguments[:1], '-progress', 'pipe:1', '-nostats', *arguments[1:]]
    deadline = time.monotonic() + ENCODE_TIMEOUT
    with subprocess.Popen(arguments, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        try:
            pending = b''
            latest_seconds = 0.0
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired('ffmpeg', ENCODE_TIMEOUT)
                    if not selector.select(timeout=min(remaining, 1)):
                        continue
                    chunk = os.read(process.stdout.fileno(), 32768)
                    if not chunk:
                        break
                    lines = (pending + chunk).split(b'\n')
                    pending = lines.pop()
                    for line in lines:
                        key, _, value = line.strip().partition(b'=')
                        if key in (b'out_time_us', b'out_time_ms'):
                            try:
                                seconds = int(value) / 1_000_000
                            except (ValueError, OverflowError):
                                continue
                            if seconds > latest_seconds:
                                latest_seconds = seconds
                                progress(seconds)
            if process.wait(timeout=max(0, deadline - time.monotonic())) != 0:
                raise subprocess.CalledProcessError(process.returncode, 'ffmpeg')
        except BaseException:
            if process.poll() is None:
                process.kill()
            process.wait()
            raise


@contextmanager
def episode_lock(path):
    # Keep the lock file in place so each worker locks the same inode.
    with path.open('ab') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


class Command(BaseCommand):
    help = 'Chuyển video đang chờ hoặc bị gián đoạn sang HLS trong worker riêng.'

    def add_arguments(self, parser):
        parser.add_argument('--episode', type=int)
        parser.add_argument('--retry-failed', action='store_true')
        parser.add_argument('--watch', action='store_true', help='Chờ và xử lý video mới liên tục.')
        parser.add_argument('--interval', type=int, default=5, help='Số giây giữa các lần kiểm tra hàng đợi (1–60).')
        parser.add_argument('--reencode', action='store_true', help='Tạo lại các mức chất lượng cho tập đã ready từ video gốc.')
        parser.add_argument('--no-housekeeping', action='store_true', help='Với --watch: không dọn thống kê cũ và không gợi ý mốc mở đầu.')

    def handle(self, *args, **options):
        if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
            raise CommandError('Cần cài FFmpeg và ffprobe.')

        if not options.get('watch'):
            self.process_pending(options)
            return
        if options['retry_failed'] or options.get('reencode') or options['episode'] is not None:
            raise CommandError('--watch không kết hợp với --episode, --retry-failed hoặc --reencode.')
        if not 1 <= options['interval'] <= 60:
            raise CommandError('--interval phải từ 1 đến 60 giây.')

        def stop(*_):
            # The launcher may signal both the worker and its process group.
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            raise KeyboardInterrupt

        previous_handler = signal.signal(signal.SIGTERM, stop)
        last_prune = None
        try:
            while True:
                close_old_connections()
                try:
                    self.process_pending(options)
                    if not options.get('no_housekeeping'):
                        last_prune = self.housekeeping(last_prune)
                except (OperationalError, InterfaceError) as exc:
                    self.stderr.write(f'Video queue temporarily unavailable: {type(exc).__name__}')
                finally:
                    close_old_connections()
                sleep(options['interval'])
        except KeyboardInterrupt:
            return
        finally:
            signal.signal(signal.SIGTERM, previous_handler)

    def housekeeping(self, last_prune):
        """Idle-time work: prune old playback stats daily, then analyse one season's intro."""
        from cinema.intro_detection import pending_movie_ids, suggest_for_movie
        from cinema.playback_retention import prune_playback_sessions

        now = time.monotonic()
        if last_prune is None or now - last_prune >= HOUSEKEEPING_PRUNE_SECONDS:
            try:
                removed = prune_playback_sessions()
                if removed:
                    self.stdout.write(f'Pruned {removed} playback session(s)')
            except (OperationalError, InterfaceError):
                raise
            except Exception as exc:
                self.stderr.write(f'Playback pruning failed: {type(exc).__name__}')
            last_prune = now
        if Episode.objects.filter(status__in=('pending', 'processing')).exclude(source='').exists():
            return last_prune
        try:
            for movie_id in pending_movie_ids(limit=1):
                count = suggest_for_movie(movie_id)
                self.stdout.write(f'Movie {movie_id}: {count} intro suggestion(s)')
        except (OperationalError, InterfaceError):
            raise
        except Exception as exc:
            self.stderr.write(f'Intro detection failed: {type(exc).__name__}')
        return last_prune

    def process_pending(self, options):
        hls_root = settings.PRIVATE_MEDIA_ROOT / 'hls'
        work_root = hls_root / '.processing'
        statuses = ['pending', 'processing']
        if options['retry_failed']:
            statuses.append('failed')
        if options.get('reencode'):
            statuses.append('ready')
        query = Episode.objects.filter(status__in=statuses).exclude(source='').order_by('pk')
        if options['episode'] is not None:
            query = query.filter(pk=options['episode'])

        for pk, asset_id in list(query.values_list('pk', 'asset_id')):
            work_root.mkdir(parents=True, exist_ok=True, mode=0o700)
            with episode_lock(work_root / f'{asset_id}.lock') as acquired:
                if not acquired:
                    continue
                # Reread after locking. Another worker may have finished this item.
                episode = query.filter(pk=pk, asset_id=asset_id).first()
                if episode is not None:
                    self.process(episode, work_root, hls_root / str(asset_id))

        if not options['retry_failed'] and not options.get('reencode'):
            self.process_versions(options['episode'])

    def process_versions(self, episode_id):
        from cinema.models import VideoVersion
        from cinema.video_versions import process_version

        pending = VideoVersion.objects.filter(
            status__in=(VideoVersion.Status.PENDING, VideoVersion.Status.PROCESSING),
            base_asset_id__isnull=False,
        ).order_by('created_at')
        if episode_id is not None:
            pending = pending.filter(episode_id=episode_id)
        for version_id, base_asset_id in list(pending.values_list('pk', 'base_asset_id')):
            process_version(self, version_id, base_asset_id)

    def process(self, episode, work_root, output):
        record = Episode.objects.filter(pk=episode.pk, asset_id=episode.asset_id, source=episode.source.name)
        if not record.filter(status=episode.status).update(status='processing', error=''):
            return
        claimed = record.filter(status='processing')
        workspace = work_root / str(episode.asset_id)
        reading_source = True
        try:
            if workspace.exists():
                shutil.rmtree(workspace)
            workspace.mkdir(mode=0o700)
            # A child encoder that survives a hard stop can only write to its old path.
            staging = Path(mkdtemp(dir=workspace))
            source = episode.source.path
            progress = VideoProcessingProgress(workspace, duration=0)
            progress.write('probing', force=True)
            duration = self.probe_duration(source)
            progress.duration = duration
            reading_source = False
            token = _encoding_progress.set(progress)
            try:
                self.encode(source, staging)
            finally:
                _encoding_progress.reset(token)
            with transaction.atomic():
                if claimed.select_for_update().first() is None:
                    return
                if output.exists():
                    shutil.rmtree(output)
                staging.rename(output)
                claimed.update(status='ready', duration=duration, error='')
        except KeyboardInterrupt:
            if claimed.update(status='pending', error=''):
                shutil.rmtree(output, ignore_errors=True)
            raise
        except Exception as exc:
            if isinstance(exc, subprocess.TimeoutExpired):
                error = gettext_noop('Xử lý video vượt quá thời gian cho phép.')
            elif isinstance(exc, OSError):
                error = gettext_noop('Không thể đọc hoặc ghi file trong kho video. Kiểm tra file và dung lượng ổ đĩa.')
            elif reading_source:
                error = gettext_noop('Không đọc được video gốc. Kiểm tra định dạng và thời lượng của file.')
            else:
                error = gettext_noop('Không tạo được bản phát HLS. Kiểm tra video gốc hoặc nhật ký xử lý.')
            changed = claimed.update(status='failed', error=error)
            if changed:
                shutil.rmtree(output, ignore_errors=True)
            self.stderr.write(f'Episode {episode.pk}: {type(exc).__name__}')
        else:
            self.stdout.write(self.style.SUCCESS(f'Episode {episode.pk}: ready'))
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    @staticmethod
    def probe_duration(source):
        probe = subprocess.run(
            ['ffprobe', '-v', 'error', '-protocol_whitelist', 'file,pipe',
             '-format_whitelist', 'mov,matroska,webm', '-show_format', '-show_streams',
             '-of', 'json', source],
            capture_output=True, text=True, check=True, timeout=60,
        )
        metadata = json.loads(probe.stdout)
        if not any(stream.get('codec_type') == 'video' for stream in metadata.get('streams', [])):
            raise ValueError('File không có luồng video.')
        duration = float(metadata['format']['duration'])
        if not 0 < duration <= 6 * 3600:
            raise ValueError('Thời lượng video không hợp lệ hoặc quá 6 giờ.')
        return duration

    @staticmethod
    def encode(source, output):
        renditions = encoding_renditions(*probe_dimensions(source))
        progress = _encoding_progress.get()
        qualities = tuple(rendition.height for rendition in renditions)
        for index, rendition in enumerate(renditions):
            if progress:
                progress.write('encoding', index=index, qualities=qualities, force=True)

                def update(seconds):
                    progress.write('encoding', index=index, qualities=qualities, seconds=seconds)

            run_encoder(
                ['ffmpeg', '-nostdin', '-y', '-v', 'error', '-protocol_whitelist', 'file,pipe',
                 '-format_whitelist', 'mov,matroska,webm', '-i', source, '-map', '0:v:0',
                 '-map', '0:a:0?', '-map_metadata', '-1',
                 '-vf', f'scale={rendition.width}:{rendition.video_height},setsar=1',
                 '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-threads', '2',
                 '-maxrate', str(rendition.bandwidth - 192000), '-bufsize', str(rendition.bandwidth * 2),
                 '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '128k',
                 '-force_key_frames', 'expr:gte(t,n_forced*6)',
                 '-f', 'hls', '-hls_time', '6', '-hls_playlist_type', 'vod',
                 '-hls_flags', 'independent_segments',
                 '-hls_segment_filename', str(output / f'q{rendition.height}_seg%05d.ts'),
                 str(output / rendition.playlist)],
                update if progress else None,
            )
        if progress:
            progress.write('finalizing', index=len(qualities), qualities=qualities, force=True)
        write_quality_metadata(output, renditions)
        (output / 'index.m3u8').write_text(master_playlist(renditions, lambda name: name), encoding='utf-8')
