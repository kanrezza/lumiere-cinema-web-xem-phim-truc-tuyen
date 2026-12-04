"""Reviewed catalog imports preserve media, editorial data and identities."""
import copy
import io
import json
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from .catalog_enrichment import attach_imdb, enrich_catalog, publish_if_ready
from .models import Actor, Director, Episode, Movie


class CatalogEnrichmentTests(TestCase):
    def setUp(self):
        self.row = {
            'movie': {'slug': 'reviewed-film', 'title': 'Reviewed film', 'kind': 'movie',
                      'year': 2008, 'country': 'Mỹ', 'description': 'Verified reference description.'},
            'episode_count': 1, 'episodes': [{'number': 1, 'title': 'Phim đầy đủ'}],
            'categories': [{'slug': 'hoat-hinh', 'name': 'Hoạt hình'}],
            'actors': [{'name': 'Test Performer', 'bio': 'Reviewed biography.'}],
            'directors': [{'name': 'Test Director', 'bio': 'Reviewed director biography.'}],
            'imdb': {'id': 'tt1254207', 'scope': 'title', 'source': 'https://www.imdb.com/title/tt1254207/'},
        }

    def test_import_and_rerun_preserve_editorial_work_live_media_and_access(self):
        result = enrich_catalog(self.row)
        movie = result['movie']
        episode = movie.episodes.get()
        self.assertTrue(result['created'])
        self.assertEqual(episode.status, 'planned')
        self.assertFalse(movie.published)
        self.assertTrue(Movie.objects.get(pk=movie.pk).imdb_sync_requested_at)
        old_asset = episode.asset_id
        Movie.objects.filter(pk=movie.pk).update(description='Edited manually', is_vip=True, published=True,
                                                 poster='posters/custom.webp', imdb_rating=Decimal('6.4'))
        Episode.objects.filter(pk=episode.pk).update(source='originals/existing.mp4', status='ready', duration=600)
        Actor.objects.update(bio='Edited biography')
        again = enrich_catalog(self.row)
        movie.refresh_from_db()
        episode.refresh_from_db()
        self.assertFalse(again['created'])
        self.assertEqual(Movie.objects.count(), 1)
        self.assertEqual(Actor.objects.count(), 1)
        self.assertEqual(Director.objects.count(), 1)
        self.assertEqual(movie.directors.get().name, 'Test Director')
        self.assertEqual(Episode.objects.count(), 1)
        self.assertEqual(movie.description, 'Edited manually')
        self.assertTrue(movie.is_vip)
        self.assertTrue(movie.published)
        self.assertEqual(movie.poster.name, 'posters/custom.webp')
        self.assertEqual(movie.imdb_rating, Decimal('6.4'))
        self.assertEqual(episode.source.name, 'originals/existing.mp4')
        self.assertEqual(episode.status, 'ready')
        self.assertEqual(episode.asset_id, old_asset)
        self.assertEqual(episode.duration, 600)
        self.assertEqual(movie.actors.get().bio, 'Edited biography')

    def test_rerun_adds_verified_directors_without_replacing_editor_credits(self):
        movie = enrich_catalog(self.row)['movie']
        imported = movie.directors.get()
        imported.bio = 'Edited director biography'
        imported.save(update_fields=['bio'])
        editor_credit = Director.objects.create(name='Additional credited director')
        movie.directors.add(editor_credit)
        again = enrich_catalog(self.row)
        self.assertEqual(again['directors_added'], 0)
        self.assertEqual(set(movie.directors.values_list('name', flat=True)),
                         {'Test Director', 'Additional credited director'})
        imported.refresh_from_db()
        self.assertEqual(imported.bio, 'Edited director biography')

    def test_original_voice_label_is_explicit_and_preserves_later_editor_choice(self):
        self.row['original_voice_cast'] = True
        movie = enrich_catalog(self.row)['movie']
        movie.refresh_from_db()
        self.assertTrue(movie.original_voice_cast)
        movie.original_voice_cast = False
        movie.save(update_fields=['original_voice_cast'])
        enrich_catalog(self.row)
        movie.refresh_from_db()
        self.assertFalse(movie.original_voice_cast)

    def test_slug_selection_refuses_unknown_titles_before_writing(self):
        with self.assertRaises(CommandError):
            call_command('enrich_catalog', group='tom-jerry', slug=['missing-title'], stdout=io.StringIO())
        self.assertFalse(Movie.objects.exists())

    def test_invalid_director_rejected_before_any_film_is_created(self):
        row = copy.deepcopy(self.row)
        row['directors'] = [{'name': 'D' * 151}]
        with self.assertRaises(CommandError):
            enrich_catalog(row)
        self.assertFalse(Movie.objects.exists())
        self.assertFalse(Director.objects.exists())

    def test_existing_mapping_conflict_rolls_back_instead_of_replacing_score(self):
        movie = Movie.objects.create(**self.row['movie'], imdb_id='tt1234567', imdb_rating=Decimal('7.8'))
        with self.assertRaises(CommandError):
            enrich_catalog(self.row)
        movie.refresh_from_db()
        self.assertEqual(movie.imdb_id, 'tt1234567')
        self.assertEqual(movie.imdb_rating, Decimal('7.8'))
        self.assertFalse(Actor.objects.exists())
        self.assertEqual(movie.categories.count(), 0)

    def test_concurrent_saved_identity_is_preserved(self):
        movie = Movie.objects.create(**self.row['movie'])
        Movie.objects.filter(pk=movie.pk).update(imdb_id='tt7654321')
        self.assertFalse(attach_imdb(movie, self.row['imdb']))
        movie.refresh_from_db()
        self.assertEqual(movie.imdb_id, 'tt7654321')
        self.assertIsNone(movie.imdb_sync_requested_at)

    def test_concurrent_title_year_or_kind_edit_prevents_stale_identity_attachment(self):
        for field, changed in (('title', 'Another work'), ('year', 2020), ('kind', 'series')):
            with self.subTest(field=field):
                movie = Movie.objects.create(**{**self.row['movie'], 'slug': f'changed-{field}'})
                Movie.objects.filter(pk=movie.pk).update(**{field: changed})
                self.assertFalse(attach_imdb(movie, self.row['imdb']))
                movie.refresh_from_db()
                self.assertEqual(getattr(movie, field), changed)
                self.assertEqual(movie.imdb_id, '')
                self.assertIsNone(movie.imdb_sync_requested_at)

    def run_existing_mapping(self, *, catalog=None, mapping_changes=None):
        """Run the real command against isolated reviewed reference manifests."""
        catalog = catalog or self.row
        mapping = {
            'slug': catalog['movie']['slug'],
            'catalog_title': catalog['movie']['title'],
            'catalog_year': catalog['movie']['year'],
            'catalog_kind': catalog['movie']['kind'],
            'title': 'Verified IMDb source title', 'year': 2007,
            'imdb_id': catalog['imdb']['id'], 'scope': catalog['imdb']['scope'],
            'source': catalog['imdb']['source'],
        }
        mapping.update(mapping_changes or {})
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'film.json'
            path.write_text(json.dumps(catalog))
            (root / 'imdb_mappings.json').write_text(json.dumps({'mappings': [mapping]}))
            with patch('cinema.management.commands.enrich_catalog.CATALOG_ROOT', root), patch(
                'cinema.management.commands.enrich_catalog.catalog_paths', return_value=[path],
            ), patch('cinema.management.commands.enrich_catalog.import_marketing') as download:
                call_command('enrich_catalog', only_imdb=True,
                             stdout=io.StringIO(), stderr=io.StringIO())
            download.assert_not_called()

    def test_existing_mapping_uses_season_identity_and_preserves_series_rating_scope(self):
        catalog = copy.deepcopy(self.row)
        catalog['movie'].update(title='Phineas and Ferb — Mùa 6', year=2026, kind='series')
        catalog['imdb'] = {
            'id': 'tt0852863', 'scope': 'series',
            'source': 'https://www.imdb.com/title/tt0852863/',
        }
        movie = Movie.objects.create(**catalog['movie'])
        self.run_existing_mapping(catalog=catalog)
        movie.refresh_from_db()
        self.assertEqual(movie.imdb_id, 'tt0852863')
        self.assertEqual(movie.imdb_rating_scope, 'series')
        self.assertEqual(movie.year, 2026)
        self.assertIsNotNone(movie.imdb_sync_requested_at)
        self.assertFalse(movie.published)
        self.assertFalse(Episode.objects.exists())

    def test_existing_mapping_refuses_reused_slug_with_outdated_verified_snapshot(self):
        movie = Movie.objects.create(**self.row['movie'])
        for field, previous in (('catalog_title', 'Previous work'), ('catalog_year', 1990),
                                ('catalog_kind', 'series')):
            with self.subTest(field=field):
                with self.assertRaises(CommandError):
                    self.run_existing_mapping(mapping_changes={field: previous})
                movie.refresh_from_db()
                self.assertEqual(movie.imdb_id, '')
                self.assertIsNone(movie.imdb_sync_requested_at)

    def test_existing_mapping_preserves_editor_changed_target_identity(self):
        for field, changed in (('title', 'Editor changed title'), ('year', 2020), ('kind', 'series')):
            with self.subTest(field=field):
                movie = Movie.objects.create(**{**self.row['movie'], field: changed})
                with self.assertRaises(CommandError):
                    self.run_existing_mapping()
                movie.refresh_from_db()
                self.assertEqual(getattr(movie, field), changed)
                self.assertEqual(movie.imdb_id, '')
                self.assertIsNone(movie.imdb_sync_requested_at)
                movie.delete()

    def test_existing_mapping_rejects_source_link_for_a_different_imdb_title(self):
        movie = Movie.objects.create(**self.row['movie'])
        with self.assertRaises(CommandError):
            self.run_existing_mapping(mapping_changes={
                'source': 'https://www.imdb.com/title/tt1234567/',
            })
        movie.refresh_from_db()
        self.assertEqual(movie.imdb_id, '')
        self.assertIsNone(movie.imdb_sync_requested_at)

    def test_invalid_or_mismatched_source_rejected_before_creation(self):
        for identity in (
            {'id': 'tt1254207', 'scope': 'title', 'source': 'https://example.invalid/title/tt1254207/'},
            {'id': 'tt1254207', 'scope': 'title', 'source': 'https://www.imdb.com/title/tt1234567/'},
            {'id': 'tt1254207', 'scope': 'season', 'source': 'https://www.imdb.com/title/tt1254207/'},
        ):
            with self.subTest(identity=identity):
                row = copy.deepcopy(self.row)
                row['imdb'] = identity
                with self.assertRaises(CommandError):
                    enrich_catalog(row)
        self.assertFalse(Movie.objects.exists())

    def test_slug_conflict_keeps_existing_work(self):
        movie = Movie.objects.create(**{**self.row['movie'], 'year': 2020})
        with self.assertRaises(CommandError):
            enrich_catalog(self.row)
        self.assertEqual(Movie.objects.get(pk=movie.pk).year, 2020)
        self.assertFalse(Actor.objects.exists())

    def test_publication_requires_existing_artwork_and_never_readies_video(self):
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            movie = enrich_catalog(self.row)['movie']
            with self.assertRaises(CommandError):
                publish_if_ready(movie)
            movie.poster.save('test.webp', ContentFile(b'test fixture'), save=True)
            self.assertEqual(publish_if_ready(movie), 1)
            self.assertEqual(publish_if_ready(movie), 0)
            self.assertEqual(movie.episodes.get().status, 'planned')
            self.assertFalse(movie.episodes.get().source)

    def test_dry_run_does_not_download_or_write_even_with_publish_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'film.json'
            path.write_text(json.dumps(self.row))
            with patch('cinema.management.commands.enrich_catalog.catalog_paths', return_value=[path]), patch(
                'cinema.management.commands.enrich_catalog.import_marketing',
            ) as download:
                call_command('enrich_catalog', dry_run=True, with_artwork=True, publish=True, stdout=io.StringIO())
            download.assert_not_called()
        self.assertFalse(Movie.objects.exists())
        self.assertFalse(Actor.objects.exists())

    def test_failed_artwork_keeps_retryable_draft_and_never_publishes_it(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'film.json'
            path.write_text(json.dumps(self.row))
            with patch('cinema.management.commands.enrich_catalog.catalog_paths', return_value=[path]), patch(
                'cinema.management.commands.enrich_catalog.import_marketing', side_effect=OSError('fixture unavailable'),
            ):
                with self.assertRaises(CommandError):
                    call_command('enrich_catalog', with_artwork=True, publish=True,
                                 stdout=io.StringIO(), stderr=io.StringIO())
        movie = Movie.objects.get()
        self.assertFalse(movie.published)
        self.assertEqual(movie.episodes.get().status, 'planned')
