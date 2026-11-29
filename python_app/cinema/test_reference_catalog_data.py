"""Bundled research data must fit the real models before any import starts."""
from django.test import SimpleTestCase

from .catalog_artwork import validate_poster_url
from .catalog_preparation import MOVIE_FIELDS, catalog_paths, read_catalog
from .models import Actor, Episode, Movie
from .trailers import validate_youtube_url


class ReferenceCatalogDataTests(SimpleTestCase):
    def test_all_bundled_titles_fit_models_and_use_documented_asset_sources(self):
        catalogs = [read_catalog(path) for path in catalog_paths('all')]
        self.assertTrue(catalogs)
        slugs = [catalog['movie']['slug'] for catalog in catalogs]
        self.assertEqual(len(slugs), len(set(slugs)))
        for catalog in catalogs:
            with self.subTest(title=catalog['movie']['title']):
                Movie(**{field: catalog['movie'][field] for field in MOVIE_FIELDS}).full_clean(
                    validate_unique=False, validate_constraints=False,
                )
                self.assertTrue(catalog['references'])
                self.assertTrue(catalog['completeness']['coverage'])
                self.assertTrue(catalog['completeness']['limits'])
                for episode in catalog['episodes']:
                    Episode._meta.get_field('title').clean(episode['title'], None)
                for actor in catalog.get('actors', []):
                    Actor(name=actor['name'], bio=actor.get('bio', '')).full_clean(
                        validate_unique=False, validate_constraints=False,
                    )
                for field in ('poster', 'backdrop'):
                    artwork = catalog.get('artwork', {})
                    if artwork.get(f'{field}_url'):
                        validate_poster_url(artwork[f'{field}_url'])
                        self.assertTrue(artwork[f'{field}_source'].startswith('https://'))
                if catalog.get('trailer', {}).get('url'):
                    validate_youtube_url(catalog['trailer']['url'])
                    self.assertTrue(catalog['trailer']['source'].startswith('https://'))
