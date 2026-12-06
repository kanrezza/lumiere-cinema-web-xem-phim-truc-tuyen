"""Curated collections use the same titles as the reference catalog importer."""
from dataclasses import dataclass
from functools import lru_cache

from django.utils.translation import gettext_noop

from .catalog_preparation import catalog_paths, read_catalog


@dataclass(frozen=True)
class Collection:
    slug: str
    title: str
    description: str
    covers: tuple[str, ...]


COLLECTIONS = (
    Collection(
        'tom-jerry', 'Tom & Jerry',
        gettext_noop('Từ những cuộc rượt đuổi kinh điển đến các loạt truyền hình và phim dài.'),
        ('tom-and-jerry-classic-shorts', 'tom-and-jerry-blast-off-to-mars', 'tom-and-jerry-show-2014-season-1'),
    ),
    Collection(
        'phineas-ferb', 'Phineas and Ferb',
        gettext_noop('Những kỳ nghỉ hè của Phineas, Ferb và Perry, cùng các chuyến phiêu lưu trong phim dài.'),
        ('phineas-and-ferb-season-1', 'phineas-ferb-across-the-2nd-dimension', 'phineas-ferb-candace-against-the-universe'),
    ),
    Collection(
        'courage', gettext_noop('Chú chó nhút nhát'),
        gettext_noop('Các mùa, phim ngắn và chuyến phiêu lưu của Courage cùng Scooby-Doo.'),
        ('courage-the-cowardly-dog-season-1', 'straight-outta-nowhere-scooby-doo-courage', 'courage-the-cowardly-dog-the-fog-of-courage'),
    ),
    Collection(
        'lam-ching-ying', 'Lâm Chánh Anh',
        gettext_noop('Các vai diễn của Lâm Chánh Anh trong phim cương thi và loạt truyền hình.'),
        ('lam-ching-ying-mr-vampire', 'lam-ching-ying-magic-cop', 'lam-ching-ying-vampire-expert-1'),
    ),
)

SECTIONS = (
    ('shorts', gettext_noop('Phim ngắn')),
    ('seasons', gettext_noop('Các mùa và loạt phim')),
    ('features', gettext_noop('Phim dài')),
    ('specials', gettext_noop('Tập và phim đặc biệt')),
)


@dataclass(frozen=True)
class CollectionEntry:
    slug: str
    section: str
    year: int
    season: int


@lru_cache(maxsize=len(COLLECTIONS))
def collection_entries(collection_slug):
    entries = []
    for path in catalog_paths(collection_slug):
        document = read_catalog(path)
        movie = document['movie']
        slug = movie['slug']
        if slug in {'tom-and-jerry-classic-shorts', 'courage-chicken-from-outer-space-pilot'}:
            section = 'shorts'
        elif slug in {
            'tom-and-jerry-later-shorts-and-specials', 'tom-and-jerry-special-shorts-2021',
            'courage-the-cowardly-dog-the-fog-of-courage',
        }:
            section = 'specials'
        else:
            section = 'seasons' if movie['kind'] == 'series' else 'features'
        entries.append(CollectionEntry(slug, section, movie['year'], document.get('season') or 0))
    return tuple(sorted(entries, key=lambda entry: (entry.year, entry.season, entry.slug)))


@lru_cache(maxsize=1)
def collections_by_movie():
    return {
        entry.slug: collection
        for collection in COLLECTIONS
        for entry in collection_entries(collection.slug)
    }
