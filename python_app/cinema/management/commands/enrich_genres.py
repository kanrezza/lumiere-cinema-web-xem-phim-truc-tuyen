"""Install the reviewed additional genre labels for films already in the library."""
from django.core.management.base import BaseCommand

from cinema.catalog_genres import enrich_genres, read_genre_manifest


class Command(BaseCommand):
    help = 'Bổ sung thể loại cho phim đã có; giữ nguyên thể loại đã gắn, nội dung, quyền xem và video.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Xem số thay đổi, chưa ghi dữ liệu.')

    def handle(self, *args, **options):
        result = enrich_genres(read_genre_manifest(), dry_run=options['dry_run'])
        prefix = 'Dự kiến' if options['dry_run'] else 'Đã bổ sung'
        self.stdout.write(
            f'{prefix}: {result["categories_added"]} thể loại, '
            f'{result["relations_added"]} liên kết trên {result["movies_enriched"]} phim '
            f'({result["matched_movies"]} phim khớp danh tính).'
        )
        if result['missing_movies']:
            self.stdout.write(f'Bỏ qua {len(result["missing_movies"])} phim chưa có trong thư viện.')
        for slug in result['changed_movies']:
            self.stderr.write(f'{slug}: tên/năm/định dạng đã đổi; giữ nguyên phân loại của quản trị viên.')
        if options['dry_run']:
            self.stdout.write('Chưa ghi dữ liệu hoặc tải tệp.')
