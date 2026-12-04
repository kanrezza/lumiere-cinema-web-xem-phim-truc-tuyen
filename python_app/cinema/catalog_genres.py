"""Add reviewed genre labels to known films without replacing editorial data."""
import json
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.management.base import CommandError
from django.db import transaction

from .models import Category, Movie


GENRE_MANIFEST = Path(__file__).resolve().parent / 'catalog_data' / 'genre_enrichment.json'
IDENTITY_FIELDS = ('title', 'year', 'kind')


def read_genre_manifest(path=None):
    try:
        manifest = json.loads(Path(path or GENRE_MANIFEST).read_text(encoding='utf-8'))
    except (OSError, TypeError, ValueError) as error:
        raise CommandError('Không đọc được bảng phân loại phim đã đối chiếu.') from error
    validate_genre_manifest(manifest)
    return manifest


def validate_genre_manifest(manifest):
    """Validate the entire batch before creating a category or relation."""
    try:
        categories, movies = manifest['categories'], manifest['movies']
        if not isinstance(categories, list) or not categories or not isinstance(movies, list):
            raise ValueError
        slugs = set()
        names = set()
        for row in categories:
            slug, name = row['slug'], row['name']
            if not isinstance(slug, str) or not isinstance(name, str) or not name.strip():
                raise ValueError
            Category(slug=slug, name=name).full_clean(validate_unique=False, validate_constraints=False)
            if slug in slugs or name.casefold() in names:
                raise ValueError
            slugs.add(slug)
            names.add(name.casefold())
        film_slugs = set()
        used = set()
        for row in movies:
            if not isinstance(row['slug'], str) or row['slug'] in film_slugs:
                raise ValueError
            if (not isinstance(row['title'], str) or not row['title'].strip()
                    or type(row['year']) is not int or not 1888 <= row['year'] <= 2200
                    or row['kind'] not in ('movie', 'series')):
                raise ValueError
            Movie._meta.get_field('slug').clean(row['slug'], None)
            genres = row['categories']
            if (not isinstance(genres, list) or not genres or any(not isinstance(value, str) for value in genres)
                    or len(genres) != len(set(genres)) or not set(genres) <= slugs):
                raise ValueError
            sources = row['sources']
            if not isinstance(sources, list) or not sources:
                raise ValueError
            for source in sources:
                parsed = urlsplit(source)
                if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
                    raise ValueError
            film_slugs.add(row['slug'])
            used.update(genres)
        if used != slugs:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError, ValidationError) as error:
        raise CommandError('Bảng thể loại cần tên/slug riêng, danh tính phim và nguồn HTTPS hợp lệ.') from error


@transaction.atomic
def enrich_genres(manifest, *, dry_run=False):
    """Only add relations for matching identities; never create placeholder films."""
    validate_genre_manifest(manifest)
    rows = {row['slug']: row for row in manifest['movies']}
    movies = {movie.slug: movie for movie in Movie.objects.select_for_update().filter(slug__in=rows)}
    eligible = []
    missing, changed = [], []
    for slug, row in rows.items():
        movie = movies.get(slug)
        if movie is None:
            missing.append(slug)
        elif any(getattr(movie, field) != row[field] for field in IDENTITY_FIELDS):
            changed.append(slug)
        else:
            eligible.append((movie, row['categories']))

    needed = {slug for _, genres in eligible for slug in genres}
    definitions = {row['slug']: row['name'] for row in manifest['categories']}
    existing = list(Category.objects.all())
    by_slug = {category.slug: category for category in existing}
    by_name = {category.name.casefold(): category for category in existing}
    resolved = {}
    categories_added = 0
    for slug in sorted(needed):
        # An editor may have renamed a category or chosen a different slug.
        # Reuse that record rather than replacing it or making a duplicate name.
        category = by_slug.get(slug) or by_name.get(definitions[slug].casefold())
        if category is None:
            categories_added += 1
            if not dry_run:
                category, _ = Category.objects.get_or_create(slug=slug, defaults={'name': definitions[slug]})
        resolved[slug] = category

    relations_added = 0
    films_enriched = 0
    for movie, genres in eligible:
        attached = set(movie.categories.values_list('pk', flat=True))
        additions = [resolved[slug] for slug in genres if resolved[slug] is None or resolved[slug].pk not in attached]
        if additions:
            films_enriched += 1
            relations_added += len(additions)
            if not dry_run:
                movie.categories.add(*additions)
    return {
        'matched_movies': len(eligible), 'movies_enriched': films_enriched,
        'categories_added': categories_added, 'relations_added': relations_added,
        'missing_movies': missing, 'changed_movies': changed,
    }
