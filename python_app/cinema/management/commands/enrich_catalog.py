"""Install reviewed discovery films and fill explicitly verified IMDb identities."""
import json
import time
from urllib.error import HTTPError, URLError

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from cinema.catalog_artwork import import_marketing
from cinema.catalog_enrichment import attach_imdb, enrich_catalog, publish_if_ready, validate_enrichment
from cinema.catalog_preparation import CATALOG_GROUPS, CATALOG_ROOT, catalog_paths, read_catalog
from cinema.models import Movie


class Command(BaseCommand):
    help = 'Bổ sung phim/diễn viên/đạo diễn và mã IMDb đã đối chiếu; giữ nguyên video, metadata đã chỉnh và quyền VIP.'

    def add_arguments(self, parser):
        parser.add_argument('--group', choices=tuple(CATALOG_GROUPS), default='discovery')
        parser.add_argument('--slug', action='append', help='Chỉ bổ sung đường dẫn phim này trong nhóm đã chọn; có thể dùng nhiều lần.')
        parser.add_argument('--with-artwork', action='store_true')
        parser.add_argument('--publish', action='store_true', help='Chỉ hiển thị mục đã có mô tả và ảnh hợp lệ.')
        parser.add_argument('--map-existing-imdb', action='store_true')
        parser.add_argument('--only-imdb', action='store_true', help='Chỉ áp dụng bảng mã IMDb đã đối chiếu cho danh mục cũ.')
        parser.add_argument('--sync-imdb', action='store_true')
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        catalogs = [] if options['only_imdb'] else [read_catalog(path) for path in catalog_paths(options['group'])]
        if options['slug']:
            selected = set(options['slug'])
            catalogs = [row for row in catalogs if row['movie']['slug'] in selected]
            if selected != {row['movie']['slug'] for row in catalogs}:
                raise CommandError('Có đường dẫn phim không nằm trong nhóm danh mục đã chọn.')
        if not catalogs and not options['only_imdb']:
            raise CommandError('Danh mục khám phá đang trống.')
        slugs = [row['movie']['slug'] for row in catalogs]
        if len(slugs) != len(set(slugs)):
            raise CommandError('Danh mục khám phá trùng đường dẫn.')
        for row in catalogs:
            validate_enrichment(row)
        mappings = []
        if options['map_existing_imdb'] or options['only_imdb']:
            try:
                mappings = json.loads((CATALOG_ROOT / 'imdb_mappings.json').read_text())['mappings']
            except (OSError, KeyError, ValueError) as error:
                raise CommandError('Chưa đọc được bảng mã IMDb đã đối chiếu.') from error
        if options['dry_run']:
            self.stdout.write(f'{len(catalogs)} phim tham chiếu, {len(mappings)} mã IMDb cũ. Chưa ghi dữ liệu hoặc tải ảnh.')
            return
        errors = []
        counts = {'created': 0, 'kept': 0, 'actors_added': 0, 'directors_added': 0, 'mapped': 0, 'published': 0}
        cache = {}
        for row in catalogs:
            try:
                result = enrich_catalog(row)
                movie = result['movie']
                counts['created' if result['created'] else 'kept'] += 1
                counts['actors_added'] += result['actors_added']
                counts['directors_added'] += result['directors_added']
                counts['mapped'] += int(result['mapped'])
                if options['with_artwork']:
                    for attempt in range(3):
                        try:
                            import_marketing(movie, row, poster_cache=cache)
                            break
                        except HTTPError as error:
                            if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                                raise
                            time.sleep(2 ** (attempt + 1))
                        except URLError:
                            if attempt == 2:
                                raise
                            time.sleep(2 ** (attempt + 1))
                if options['publish']:
                    counts['published'] += publish_if_ready(movie)
                self.stdout.write(f'{movie.slug}: đã bổ sung metadata.')
            except (CommandError, ValidationError, OSError, ValueError) as error:
                errors.append(row['movie']['slug'])
                self.stderr.write(f'{row["movie"]["slug"]}: {error}')
        if mappings:
            # Compare the current target against bundled catalog identity, not
            # the source series' first year when this item represents a season.
            known = {row['movie']['slug']: row['movie'] for path in catalog_paths('all')
                     for row in [read_catalog(path)]}
            for row in mappings:
                movie = Movie.objects.filter(slug=row['slug']).first()
                target = known.get(row['slug'])
                if not movie or not target:
                    continue
                if (row.get('catalog_title') != target['title'] or row.get('catalog_year') != target['year']
                        or row.get('catalog_kind') != target['kind']
                        or any(getattr(movie, name) != target[name] for name in ('title', 'year', 'kind'))):
                    errors.append(movie.slug)
                    self.stderr.write(f'{movie.slug}: thông tin đã đổi, cần đối chiếu mã IMDb thủ công.')
                    continue
                try:
                    counts['mapped'] += int(attach_imdb(movie, {
                        'id': row['imdb_id'], 'scope': row['scope'], 'source': row['source']}))
                except CommandError as error:
                    errors.append(movie.slug)
                    self.stderr.write(str(error))
        self.stdout.write(json.dumps(counts, ensure_ascii=False))
        if options['sync_imdb']:
            call_command('sync_imdb_ratings', stdout=self.stdout, stderr=self.stderr)
        if errors:
            raise CommandError(f'Còn {len(errors)} mục cần kiểm tra; các mục đã hoàn tất được giữ để chạy lại.')
