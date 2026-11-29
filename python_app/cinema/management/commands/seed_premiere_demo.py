"""Create clearly labelled local screening examples using real encoded media."""
import math
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from cinema.models import Episode, Premiere, User
from cinema.premieres import can_manage_premieres, premiere_phase


LIVE_ID = uuid5(NAMESPACE_URL, 'lumiere.local.demo.premiere.live.v1')
HISTORY_ID = uuid5(NAMESPACE_URL, 'lumiere.local.demo.premiere.history.v1')


def available_source(episode):
    if not math.isfinite(episode.duration) or episode.duration < Premiere.MIN_DURATION:
        return False
    if not episode.source or not Path(episode.source.path).is_file():
        return False
    asset = Path(settings.PRIVATE_MEDIA_ROOT) / 'hls' / str(episode.asset_id)
    return (asset / 'index.m3u8').is_file() or any(asset.glob('q[0-9]*.m3u8'))


class Command(BaseCommand):
    help = 'Tạo 1 suất chiếu Demo và 1 buổi đã chiếu trên local; cần video thật đã xử lý và quản trị viên có quyền công chiếu.'

    def add_arguments(self, parser):
        parser.add_argument('--host', required=True, help='Tên đăng nhập quản trị viên có quyền tổ chức công chiếu.')
        parser.add_argument('--episode', type=int, help='Mã tập phim đã công khai và xử lý xong; mặc định ưu tiên phim miễn phí dài nhất.')
        parser.add_argument('--restart', action='store_true', help='Chủ động bắt đầu lại đúng suất Demo có sẵn; không tạo thêm bản sao.')

    def handle(self, *args, **options):
        if not settings.DEBUG or urlsplit(settings.PUBLIC_ORIGIN).hostname not in ('localhost', '127.0.0.1', '::1'):
            raise CommandError('Demo công chiếu chỉ được tạo ở môi trường DEBUG local.')
        host = User.objects.filter(username=options['host']).first()
        if host is None or not can_manage_premieres(host):
            raise CommandError('Chọn tài khoản quản trị đang hoạt động có quyền cinema.manage_premieres; lệnh không tự cấp quyền.')
        candidates = Episode.objects.filter(status='ready', movie__published=True, duration__gte=Premiere.MIN_DURATION).select_related('movie')
        if options['episode'] is not None:
            candidates = candidates.filter(pk=options['episode'])
        episode = next((item for item in candidates.order_by('movie__is_vip', '-duration', 'pk').iterator(chunk_size=20) if available_source(item)), None)
        if episode is None:
            raise CommandError('Chưa có tập công khai với video gốc và HLS đã xử lý. Tải video rồi chạy process_videos hoặc tạo make_demo_series trước.')
        now = timezone.now()
        start = now - timedelta(seconds=min(18, max(0, episode.duration - Premiere.MIN_DURATION)))
        previous = now - timedelta(days=1)
        audience = Premiere.Audience.VIP if episode.movie.is_vip else Premiere.Audience.FREE
        with transaction.atomic():
            live, created = Premiere.objects.get_or_create(pk=LIVE_ID, defaults={
                'title': 'Demo · Buổi công chiếu Lumière', 'episode': episode,
                'audience': audience, 'scheduled_at': start, 'started_at': start,
                'status': Premiere.Status.LIVE, 'created_by': host,
            })
            if options['restart'] and not created:
                live = Premiere.objects.select_for_update().get(pk=LIVE_ID)
                live.episode, live.audience = episode, audience
                live.scheduled_at = live.started_at = start
                live.ended_at = None
                live.status = Premiere.Status.LIVE
                live.state_version += 1
                live.save(update_fields=['episode', 'audience', 'scheduled_at', 'started_at', 'ended_at', 'status', 'state_version', 'updated_at'])
            history, _ = Premiere.objects.get_or_create(pk=HISTORY_ID, defaults={
                'title': 'Demo · Buổi chiếu đã kết thúc', 'episode': episode, 'audience': audience,
                'scheduled_at': previous, 'started_at': previous,
                'ended_at': previous + timedelta(seconds=episode.duration),
                'status': Premiere.Status.ENDED, 'created_by': host,
            })
        self.stdout.write(f'Suất Demo: {reverse("premiere", args=[live.pk])} · trạng thái {premiere_phase(live, now)}')
        self.stdout.write(f'Lịch sử: {reverse("premieres")}?view=history · {history.pk}')
        self.stdout.write(f'Nguồn: {live.episode.movie.title} · {live.episode.duration:g} giây. Tài khoản xem vẫn cần quyền phim tương ứng.')
        if not created and not options['restart']:
            self.stdout.write('Giữ nguyên suất Demo có sẵn. Dùng --restart nếu muốn chủ động bắt đầu lại.')
