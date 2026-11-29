"""Prepare factual season metadata without downloading or publishing media."""
from django.core.management.base import BaseCommand
from django.urls import reverse

from cinema.catalog_preparation import CATALOG_ROOT, prepare_catalog, read_catalog


CATALOG_FILE = CATALOG_ROOT / 'phineas_and_ferb_season_1.json'


class Command(BaseCommand):
    help = 'Chuẩn bị danh mục nháp Phineas and Ferb mùa 1, gồm 26 tập chờ video; không tải hoặc phát phim.'

    def handle(self, *args, **options):
        catalog = read_catalog(CATALOG_FILE)
        result = prepare_catalog(catalog)
        movie = result['movie']
        self.stdout.write(self.style.SUCCESS(
            f'{movie.title}: thêm {result["added"]} mục tập; giữ nguyên {result["kept"]} mục hiện có. Phim vẫn là bản nháp.',
        ))
        self.stdout.write(catalog['numbering_note'])
        self.stdout.write(f'Quản lý phim: {reverse("admin:cinema_movie_change", args=[movie.pk])}')
        self.stdout.write('Chưa tải video, tạo HLS hoặc công bố đủ mùa để xem. Thêm nguồn được phép sử dụng trong Tập phim và video.')
