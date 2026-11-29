"""The franchise catalog is split by release and safe to prepare repeatedly."""
from io import StringIO

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from .catalog_preparation import CATALOG_ROOT, read_catalog
from .models import Episode, Movie


def catalogs():
    return [read_catalog(path) for path in sorted((CATALOG_ROOT / 'tom_and_jerry').rglob('*.json'))]


class TomJerryReferenceTests(SimpleTestCase):
    def test_reference_files_keep_distinct_releases_and_document_their_coverage(self):
        rows = catalogs()
        self.assertTrue(rows)
        slugs = [row['movie']['slug'] for row in rows]
        self.assertEqual(len(slugs), len(set(slugs)))
        classic = next(row for row in rows if row['movie']['slug'] == 'tom-and-jerry-classic-shorts')
        self.assertEqual(classic['episode_count'], 161)
        self.assertEqual(len({episode['title'].casefold() for episode in classic['episodes']}), 161)
        films = [row for row in rows if row['movie']['kind'] == 'movie']
        self.assertEqual(len(films), 18)
        self.assertTrue(all(row['episode_count'] == 1 for row in films))
        for row in rows:
            with self.subTest(title=row['movie']['title']):
                self.assertTrue(row['references'])
                self.assertTrue(all(url.startswith('https://') for url in row['references']))
                self.assertTrue(row['completeness']['coverage'])
                self.assertTrue(row['completeness']['limits'])
                self.assertTrue(row['numbering_note'])


class TomJerryImportTests(TestCase):
    def test_complete_batch_is_repeatable_and_preserves_uploaded_and_edited_rows(self):
        reference_rows = catalogs()
        expected_episodes = sum(row['episode_count'] for row in reference_rows)
        call_command('prepare_tom_jerry_catalog', stdout=StringIO())
        self.assertEqual(Movie.objects.count(), len(reference_rows))
        self.assertEqual(Episode.objects.count(), expected_episodes)
        self.assertFalse(Movie.objects.filter(published=True).exists())
        self.assertFalse(Episode.objects.exclude(status='planned', source='', duration=0).exists())
        ids_before = list(Episode.objects.order_by('pk').values_list('pk', 'asset_id'))

        first = Episode.objects.order_by('pk').first()
        first.title = 'Tên đã được quản trị đối chiếu'
        first.source = 'originals/provided-by-owner.mp4'
        first.status = 'pending'
        first.save(update_fields=['title', 'source', 'status'])
        movie = first.movie
        movie.description = 'Nội dung biên tập riêng.'
        movie.save(update_fields=['description'])

        call_command('prepare_tom_jerry_catalog', stdout=StringIO())
        self.assertEqual(Movie.objects.count(), len(reference_rows))
        self.assertEqual(Episode.objects.count(), expected_episodes)
        self.assertEqual(list(Episode.objects.order_by('pk').values_list('pk', 'asset_id')), ids_before)
        first.refresh_from_db()
        movie.refresh_from_db()
        self.assertEqual((first.title, first.source.name, first.status),
                         ('Tên đã được quản trị đối chiếu', 'originals/provided-by-owner.mp4', 'pending'))
        self.assertEqual(movie.description, 'Nội dung biên tập riêng.')
