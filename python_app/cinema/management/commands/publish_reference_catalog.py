"""Make prepared reference metadata discoverable while keeping episode state."""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from cinema.catalog_preparation import CATALOG_GROUPS, catalog_paths, read_catalog
from cinema.models import Movie


class Command(BaseCommand):
    help = 'Hiển thị danh mục tham chiếu đã chuẩn bị trên Khám phá/tìm kiếm; giữ nguyên trạng thái video.'

    def add_arguments(self, parser):
        parser.add_argument('--collection', choices=[*CATALOG_GROUPS, 'all'], required=True)

    @transaction.atomic
    def handle(self, *args, **options):
        catalogs = [read_catalog(path) for path in catalog_paths(options['collection'])]
        slugs = [row['movie']['slug'] for row in catalogs]
        if not slugs or len(slugs) != len(set(slugs)):
            raise CommandError('Danh mục trống hoặc bị trùng đường dẫn.')
        movies = {movie.slug: movie for movie in Movie.objects.select_for_update().filter(slug__in=slugs)}
        for catalog in catalogs:
            metadata = catalog['movie']
            movie = movies.get(metadata['slug'])
            if movie is None:
                raise CommandError(f'Chưa chuẩn bị {metadata["title"]}. Chạy prepare_reference_catalog trước.')
            if movie.title != metadata['title'] or movie.kind != metadata['kind']:
                raise CommandError(f'Đường dẫn {movie.slug} đang dùng cho nội dung khác; giữ nguyên dữ liệu.')
            artwork = movie.poster or movie.backdrop
            if not movie.description.strip() or not artwork or not artwork.storage.exists(artwork.name):
                raise CommandError(f'{movie.title} còn thiếu giới thiệu hoặc ảnh. Hoàn thiện trước khi hiển thị.')
        changed = Movie.objects.filter(slug__in=slugs, published=False).update(published=True)
        self.stdout.write(self.style.SUCCESS(
            f'Đã hiển thị {changed} danh mục mới; {len(slugs) - changed} mục đã hiển thị trước đó.',
        ))
        self.stdout.write('Các tập chưa có video vẫn ở trạng thái chuẩn bị. Poster, thông tin và trailer có thể được khám phá trên website.')
