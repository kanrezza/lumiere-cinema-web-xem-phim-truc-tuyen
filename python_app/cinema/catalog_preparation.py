"""Prepare bundled reference catalogs without inventing playable media."""
import json
from pathlib import Path

from django.core.management.base import CommandError
from django.db import transaction

from .models import Actor, Category, Episode, Movie


CATALOG_ROOT = Path(__file__).resolve().parent / 'catalog_data'
MOVIE_FIELDS = ('slug', 'title', 'kind', 'year', 'country', 'description')
CATALOG_GROUPS = {
    'tom-jerry': 'tom_and_jerry',
    'phineas-ferb': 'phineas_and_ferb',
    'courage': 'courage_the_cowardly_dog',
    'lam-ching-ying': 'lam_ching_ying',
    'discovery': 'discovery',
}


def catalog_paths(group):
    groups = CATALOG_GROUPS if group == 'all' else {group: CATALOG_GROUPS[group]}
    paths = []
    for key, directory in groups.items():
        if key == 'phineas-ferb':
            paths.append(CATALOG_ROOT / 'phineas_and_ferb_season_1.json')
        paths.extend(sorted((CATALOG_ROOT / directory).rglob('*.json')))
    return paths


def read_catalog(path):
    try:
        catalog = json.loads(path.read_text(encoding='utf-8'))
        metadata = catalog['movie']
        rows = catalog['episodes']
        count = catalog['episode_count']
        valid = (
            isinstance(metadata, dict) and all(field in metadata for field in MOVIE_FIELDS)
            and isinstance(count, int) and not isinstance(count, bool) and count >= 0
            and isinstance(rows, list) and len(rows) == count
            and all(isinstance(row, dict) and type(row.get('number')) is int
                    and isinstance(row.get('title'), str) and row['title'].strip() for row in rows)
            and [row['number'] for row in rows] == list(range(1, count + 1))
        )
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise CommandError(f'Không đọc được danh mục {path.name}.') from error
    if not valid:
        raise CommandError(f'Danh mục {path.name} cần đủ thông tin phim và số tập liên tiếp, không trùng số.')
    return catalog


@transaction.atomic
def prepare_catalog(catalog):
    # Only descriptive fields are imported. Publication, access and video sources
    # always stay under administrator control, even if a manifest adds such keys.
    metadata = {field: catalog['movie'][field] for field in MOVIE_FIELDS}
    movie, created = Movie.objects.get_or_create(
        slug=metadata['slug'], defaults={**metadata, 'published': False},
    )
    movie = Movie.objects.select_for_update().get(pk=movie.pk)
    if movie.title != metadata['title'] or movie.kind != metadata['kind']:
        raise CommandError(f'Đường dẫn {movie.slug} đang được dùng bởi nội dung khác. Không thay đổi dữ liệu hiện có.')
    if movie.published:
        raise CommandError(f'{movie.title} đã được công khai. Lệnh chỉ bổ sung danh mục bản nháp.')
    if created:
        movie.full_clean()
    for category_data in catalog['categories']:
        category, _ = Category.objects.get_or_create(
            slug=category_data['slug'], defaults={'name': category_data['name']},
        )
        movie.categories.add(category)
    for actor_data in catalog.get('actors', []):
        actor, _ = Actor.objects.get_or_create(
            name=actor_data['name'], defaults={'bio': actor_data.get('bio', '')},
        )
        movie.actors.add(actor)

    added = 0
    for row in catalog['episodes']:
        episode, new = Episode.objects.get_or_create(
            movie=movie, number=row['number'],
            defaults={'title': row['title'], 'status': 'planned', 'source': ''},
        )
        if new:
            episode.full_clean()
            added += 1
    return {'movie': movie, 'added': added, 'kept': len(catalog['episodes']) - added}
