"""Reference imports stay private, preserve edits and roll back as a batch."""
import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command, CommandError
from django.test import TestCase

from .catalog_preparation import prepare_catalog, read_catalog
from .models import Actor, Episode, Movie


class CatalogPreparationTests(TestCase):
    def catalog(self, slug='reference-series', title='Reference series'):
        return {
            'movie': {'slug': slug, 'title': title, 'kind': 'series', 'year': 1940,
                      'country': 'Mỹ', 'description': 'Reference metadata.'},
            'categories': [{'slug': 'hoat-hinh', 'name': 'Hoạt hình'}],
            'episode_count': 2,
            'episodes': [{'number': 1, 'title': 'First short'}, {'number': 2, 'title': 'Second short'}],
        }

    def test_manifest_cannot_publish_content_or_supply_a_playback_source(self):
        catalog = self.catalog()
        catalog['movie'].update(published=True, is_vip=True)
        catalog['episodes'][0].update(status='ready', source='https://example.test/movie.mp4', duration=999)
        result = prepare_catalog(catalog)
        movie = result['movie']
        self.assertFalse(movie.published)
        self.assertFalse(movie.is_vip)
        episode = movie.episodes.first()
        self.assertEqual((episode.status, episode.source.name, episode.duration), ('planned', '', 0))

    def test_missing_or_duplicate_episode_numbers_are_rejected_before_import(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'invalid.json'
            for numbers in ([1, 1], [1, 3], [True, 2]):
                with self.subTest(numbers=numbers):
                    catalog = self.catalog()
                    for row, number in zip(catalog['episodes'], numbers):
                        row['number'] = number
                    path.write_text(json.dumps(catalog), encoding='utf-8')
                    with self.assertRaises(CommandError):
                        read_catalog(path)
        self.assertFalse(Movie.objects.exists())

    def test_batch_collision_rolls_back_earlier_catalogs(self):
        original = Movie.objects.create(title='Unrelated film', slug='occupied', kind='movie')
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / 'tom_and_jerry'
            folder.mkdir()
            (folder / 'a.json').write_text(json.dumps(self.catalog()), encoding='utf-8')
            (folder / 'b.json').write_text(json.dumps(self.catalog('occupied', 'Another series')), encoding='utf-8')
            with patch('cinema.management.commands.prepare_tom_jerry_catalog.CATALOG_ROOT', root):
                with self.assertRaisesMessage(CommandError, 'nội dung khác'):
                    call_command('prepare_tom_jerry_catalog', stdout=StringIO())
        self.assertEqual(list(Movie.objects.values_list('pk', flat=True)), [original.pk])
        self.assertFalse(Episode.objects.exists())

    def test_zero_episode_overview_remains_a_draft_without_fake_numbered_rows(self):
        catalog = self.catalog()
        catalog.update(episode_count=0, episodes=[], completeness={'status': 'overview'})
        result = prepare_catalog(catalog)
        self.assertFalse(result['movie'].published)
        self.assertEqual(result['added'], 0)
        self.assertFalse(Episode.objects.exists())

    def test_verified_actor_links_are_reused_without_overwriting_an_edited_biography(self):
        actor = Actor.objects.create(name='Lâm Chánh Anh', bio='Tiểu sử đã biên tập.')
        catalog = self.catalog()
        catalog['actors'] = [{'name': actor.name, 'bio': 'Reference biography.'}]
        first = prepare_catalog(catalog)
        prepare_catalog(catalog)
        self.assertEqual(Actor.objects.count(), 1)
        self.assertEqual(list(first['movie'].actors.values_list('pk', flat=True)), [actor.pk])
        actor.refresh_from_db()
        self.assertEqual(actor.bio, 'Tiểu sử đã biên tập.')
