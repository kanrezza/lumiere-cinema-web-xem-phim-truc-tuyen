from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from cinema.playback_retention import prune_playback_sessions


class Command(BaseCommand):
    help = 'Xóa phiên phát cũ hơn thời hạn lưu thống kê.'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=None, help='Số ngày giữ lại (mặc định theo PLAYBACK_SESSION_RETENTION_DAYS).')

    def handle(self, *args, **options):
        days = options['days'] if options['days'] is not None else settings.PLAYBACK_SESSION_RETENTION_DAYS
        if days < 1:
            raise CommandError('--days phải từ 1 trở lên.')
        count = prune_playback_sessions(days)
        self.stdout.write(self.style.SUCCESS(f'Đã xóa {count} phiên phát cũ hơn {days} ngày.'))
