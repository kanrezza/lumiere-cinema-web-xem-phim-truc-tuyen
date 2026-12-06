import shutil

from django.core.management.base import BaseCommand, CommandError

from cinema.intro_detection import pending_movie_ids, suggest_for_movie


class Command(BaseCommand):
    help = 'So âm thanh giữa các tập trong một mùa để gợi ý mốc mở đầu cho Studio duyệt.'

    def add_arguments(self, parser):
        parser.add_argument('--movie', type=int, help='Chỉ phân tích một phim bộ.')
        parser.add_argument('--limit', type=int, default=None, help='Số phim bộ tối đa trong lượt này.')

    def handle(self, *args, **options):
        if not shutil.which('ffmpeg'):
            raise CommandError('Cần cài FFmpeg.')
        movie_ids = [options['movie']] if options['movie'] else pending_movie_ids(options['limit'])
        total = 0
        for movie_id in movie_ids:
            count = suggest_for_movie(movie_id)
            total += count
            self.stdout.write(f'Movie {movie_id}: {count} suggestion(s)')
        self.stdout.write(self.style.SUCCESS(f'Đã cập nhật {total} gợi ý mốc mở đầu.'))
