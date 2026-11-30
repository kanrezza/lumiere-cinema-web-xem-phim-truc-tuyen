"""Build an isolated compact trial without interrupting the published asset."""

import hashlib
import json
import shutil
import uuid
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from cinema.models import Episode
from cinema.video_compaction import encode_compact
from .process_videos import episode_lock


def file_hash(path):
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


class Command(BaseCommand):
    help = ('Tạo bản thử HLS 480/720/1080p trong kho riêng; '
            'giữ nguyên nguồn đang phát và không tự kích hoạt bản thử.')

    def add_arguments(self, parser):
        parser.add_argument('--episode', type=int, required=True)

    def handle(self, *args, **options):
        if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
            raise CommandError('Cần cài FFmpeg và ffprobe.')
        try:
            episode = Episode.objects.get(pk=options['episode'], status='ready')
        except Episode.DoesNotExist as exc:
            raise CommandError('Chọn một tập phim đã sẵn sàng phát.') from exc

        root = settings.PRIVATE_MEDIA_ROOT.resolve()
        if not episode.source:
            raise CommandError('Tập phim không có file gốc để tạo bản thử.')
        source = Path(episode.source.path).resolve()
        if not source.is_relative_to(root / 'originals') or not source.is_file():
            raise CommandError('Không tìm thấy file gốc trong kho video riêng.')
        hls_root = root / 'hls'
        work_root = hls_root / '.processing'
        work_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with episode_lock(work_root / f'{episode.asset_id}.lock') as acquired:
            if not acquired:
                raise CommandError('Tập phim đang được một worker khác xử lý.')
            expected = {'pk': episode.pk, 'asset_id': episode.asset_id,
                        'source': episode.source.name, 'status': 'ready'}
            if not Episode.objects.filter(**expected).exists():
                raise CommandError('Tập phim đã thay đổi; chưa tạo bản thử.')
            source_hash = file_hash(source)
            candidate_id = uuid.uuid4()
            candidate = hls_root / str(candidate_id)
            candidate.mkdir(mode=0o700)
            self.stdout.write(f'Đang tạo bản thử {candidate_id}; nguồn đang phát được giữ nguyên.', ending='\n')
            self.stdout.flush()
            try:
                report = encode_compact(source, candidate)
                if file_hash(source) != source_hash or not Episode.objects.filter(**expected).exists():
                    raise ValueError('Nguồn đã thay đổi trong khi xử lý; không dùng bản thử.')
                report.update({
                    'episode_id': episode.pk, 'previous_asset_id': str(episode.asset_id),
                    'candidate_asset_id': str(candidate_id), 'source_name': episode.source.name,
                    'source_sha256': source_hash, 'activated': False,
                })
                (candidate / 'compact-trial.json').write_text(
                    json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8',
                )
            except BaseException:
                # Only this command's newly created, unpublished UUID is disposable.
                shutil.rmtree(candidate, ignore_errors=True)
                raise
            self.stdout.write(json.dumps({'candidate': str(candidate), **report}, ensure_ascii=False))
