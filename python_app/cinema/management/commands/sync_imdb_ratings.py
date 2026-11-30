"""Run IMDb requests outside the web server, once or as a small worker."""

import json
import signal
import threading

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import InterfaceError, OperationalError, close_old_connections

from cinema.imdb_sync import sync_imdb_ratings, watch_lock


class Command(BaseCommand):
    help = 'Đồng bộ điểm IMDb cho các mã đã xác nhận từ bộ dữ liệu phi thương mại chính thức.'

    def add_arguments(self, parser):
        parser.add_argument('--movie', type=int, action='append', dest='movie_ids', help='Giới hạn theo ID phim; có thể lặp lại.')
        parser.add_argument('--refresh-source', action='store_true', help='Tải lại nguồn và đồng bộ cả điểm đã kiểm tra hôm nay.')
        parser.add_argument('--dry-run', action='store_true', help='Tải/kiểm tra nguồn và báo số lượng; không ghi Movie.')
        parser.add_argument('--watch', action='store_true', help='Tiếp tục xử lý yêu cầu và điểm quá ngày.')
        parser.add_argument('--interval', type=int, default=None, help='Khoảng nghỉ worker, tối thiểu 5 giây.')

    def handle(self, *args, **options):
        interval = options['interval'] if options['interval'] is not None else getattr(settings, 'IMDB_SYNC_INTERVAL', 60)
        if interval < 5:
            raise CommandError('--interval phải từ 5 giây trở lên.')
        if options['watch'] and options['dry_run']:
            raise CommandError('Chỉ dùng --dry-run cho một lượt kiểm tra.')
        if options['movie_ids'] and any(identifier <= 0 for identifier in options['movie_ids']):
            raise CommandError('--movie cần ID phim là số nguyên dương.')
        if options['watch']:
            if not getattr(settings, 'IMDB_SYNC_ENABLED', False):
                self.stdout.write('Đồng bộ IMDb đang tắt; worker đã dừng.')
                return
            try:
                with watch_lock() as acquired:
                    if not acquired:
                        self.stdout.write('Một worker IMDb khác đang chạy; không mở thêm worker.')
                        return
                    self.run_loop(options, interval)
            except OSError as error:
                raise CommandError('Chưa thể mở kho dữ liệu riêng cho worker IMDb.') from error
        else:
            self.run_loop(options, interval)

    def run_loop(self, options, interval):
        stopped = threading.Event()
        previous_handler = None
        if options['watch']:
            try:
                previous_handler = signal.getsignal(signal.SIGTERM)
                signal.signal(signal.SIGTERM, lambda *_: stopped.set())
            except ValueError:
                # Tests or embedded callers can run outside Python's main thread.
                previous_handler = None
        refresh = options['refresh_source']
        try:
            while not stopped.is_set():
                try:
                    if options['watch']:
                        close_old_connections()
                    report = sync_imdb_ratings(options['movie_ids'], refresh=refresh, dry_run=options['dry_run'])
                except (OperationalError, InterfaceError) as error:
                    if not options['watch']:
                        raise CommandError('Chưa thể kết nối database để đồng bộ IMDb.') from error
                    self.stderr.write('Chưa thể kết nối database để đồng bộ IMDb; worker sẽ thử lại.')
                    report = None
                finally:
                    if options['watch']:
                        close_old_connections()
                if report is None:
                    stopped.wait(interval)
                    continue
                self.stdout.write(json.dumps(report, ensure_ascii=False))
                self.stdout.flush()
                if not options['watch']:
                    if report['errors']:
                        raise CommandError(report.get('error', 'Chưa thể đồng bộ điểm IMDb.'))
                    break
                if not report['enabled']:
                    self.stdout.write('Đồng bộ IMDb đang tắt; worker đã dừng.')
                    break
                refresh = False
                stopped.wait(interval)
        except KeyboardInterrupt:
            self.stdout.write('Đã dừng worker IMDb.')
        finally:
            if previous_handler is not None:
                signal.signal(signal.SIGTERM, previous_handler)
