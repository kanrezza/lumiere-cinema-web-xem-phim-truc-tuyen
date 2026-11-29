"""Prepare separately numbered Tom and Jerry collections and feature films."""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from cinema.catalog_preparation import CATALOG_ROOT, prepare_catalog, read_catalog


class Command(BaseCommand):
    help = 'Chuẩn bị danh mục nháp Tom and Jerry: phim ngắn, loạt truyền hình và phim dài; không tải video.'

    @transaction.atomic
    def handle(self, *args, **options):
        paths = sorted((CATALOG_ROOT / 'tom_and_jerry').rglob('*.json'))
        if not paths:
            raise CommandError('Chưa có danh mục Tom and Jerry được đóng gói.')
        catalogs = [read_catalog(path) for path in paths]
        slugs = [catalog['movie']['slug'] for catalog in catalogs]
        if len(slugs) != len(set(slugs)):
            raise CommandError('Các nhóm Tom and Jerry bị trùng đường dẫn.')
        results = [prepare_catalog(catalog) for catalog in catalogs]
        for result in results:
            self.stdout.write(f'{result["movie"].title}: thêm {result["added"]}, giữ nguyên {result["kept"]} mục.')
        added = sum(result['added'] for result in results)
        kept = sum(result['kept'] for result in results)
        self.stdout.write(self.style.SUCCESS(f'{len(results)} nhóm/phim nháp; thêm {added} mục, giữ nguyên {kept} mục.'))
        self.stdout.write('Tất cả mục mới đều chờ video. Không tải phim, tạo HLS hoặc tự công khai nội dung.')
        self.stdout.write('Đối chiếu phạm vi và thứ tự riêng của từng loạt trong cinema/catalog_data/tom_and_jerry/.')
