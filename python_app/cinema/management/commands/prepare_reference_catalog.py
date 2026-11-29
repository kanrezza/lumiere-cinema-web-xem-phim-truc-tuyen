"""Install selected bundled catalogs and optionally their verified marketing art."""
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from cinema.catalog_artwork import import_marketing
from cinema.catalog_preparation import CATALOG_GROUPS, catalog_paths, prepare_catalog, read_catalog


class Command(BaseCommand):
    help = 'Chuẩn bị danh mục nháp theo bộ; tùy chọn nhập poster/trailer đã đối chiếu, không tải video phim.'

    def add_arguments(self, parser):
        parser.add_argument('--collection', choices=[*CATALOG_GROUPS, 'all'], required=True)
        parser.add_argument('--with-artwork', action='store_true', help='Tải poster từ nguồn ảnh đã đối chiếu và gắn liên kết trailer chính thức còn thiếu.')

    def handle(self, *args, **options):
        paths = catalog_paths(options['collection'])
        if not paths:
            raise CommandError('Chưa có dữ liệu cho bộ danh mục này.')
        catalogs = [read_catalog(path) for path in paths]
        slugs = [row['movie']['slug'] for row in catalogs]
        if len(slugs) != len(set(slugs)):
            raise CommandError('Danh mục bị trùng đường dẫn phim.')
        with transaction.atomic():
            results = [prepare_catalog(row) for row in catalogs]
        errors = 0
        poster_cache = {}
        for catalog, result in zip(catalogs, results):
            movie = result['movie']
            self.stdout.write(f'{movie.title}: thêm {result["added"]}, giữ nguyên {result["kept"]} mục.')
            if options['with_artwork']:
                try:
                    fields = import_marketing(movie, catalog, poster_cache=poster_cache)
                    if fields:
                        self.stdout.write(f'  Đã bổ sung: {", ".join(fields)}.')
                except (ValidationError, OSError, ValueError) as error:
                    errors += 1
                    self.stderr.write(f'  Chưa nhập được hình ảnh/trailer: {error}')
        self.stdout.write(self.style.SUCCESS(
            f'{len(results)} nhóm/phim nháp; {sum(row["added"] for row in results)} mục mới. Không tự công khai hoặc tải video phim.',
        ))
        if errors:
            raise CommandError(f'Đã giữ danh mục. Còn {errors} mục hình ảnh/trailer cần kiểm tra; có thể chạy lại để bổ sung phần thiếu.')
