"""Genre enrichment adds useful filters without changing a library's media."""
import copy
import io
from collections import Counter
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.urls import reverse

from .catalog_genres import enrich_genres, read_genre_manifest
from .catalog_preparation import catalog_paths, read_catalog
from .models import Category, Episode, Movie


class CatalogGenreTests(TestCase):
    def setUp(self):
        self.manifest = {
            'categories': [
                {'slug': 'gia-dinh', 'name': 'Gia đình'},
                {'slug': 'ky-ao', 'name': 'Kỳ ảo'},
            ],
            'movies': [
                {'slug': 'reviewed-film', 'title': 'Reviewed film', 'year': 2017, 'kind': 'movie',
                 'categories': ['gia-dinh', 'ky-ao'], 'sources': ['https://movies.disney.com/coco']},
                {'slug': 'missing-film', 'title': 'Missing film', 'year': 2010, 'kind': 'movie',
                 'categories': ['gia-dinh'], 'sources': ['https://example.com/film']},
            ],
        }
        self.movie = Movie.objects.create(slug='reviewed-film', title='Reviewed film', year=2017,
                                          kind='movie', description='Editorial description.',
                                          published=True, is_vip=True, poster='posters/custom.webp')

    def test_apply_and_rerun_preserve_manual_genres_metadata_and_live_video(self):
        manual = Category.objects.create(name='Thể loại tự chọn', slug='editor-choice')
        renamed = Category.objects.create(name='Kỳ ảo của tôi', slug='ky-ao')
        self.movie.categories.add(manual)
        episode = Episode.objects.create(movie=self.movie, number=1, title='Bản đã biên tập',
                                         source='originals/custom.mp4', status='ready', duration=800)
        expected = dict(Movie.objects.filter(pk=self.movie.pk).values().get())
        expected_episode = dict(Episode.objects.filter(pk=episode.pk).values().get())
        first = enrich_genres(self.manifest)
        self.assertEqual(first['categories_added'], 1)
        self.assertEqual(first['relations_added'], 2)
        self.assertEqual(first['missing_movies'], ['missing-film'])
        self.assertEqual(set(self.movie.categories.values_list('slug', flat=True)),
                         {'editor-choice', 'gia-dinh', 'ky-ao'})
        renamed.refresh_from_db()
        self.assertEqual(renamed.name, 'Kỳ ảo của tôi')
        self.assertEqual(Movie.objects.filter(pk=self.movie.pk).values().get(), expected)
        self.assertEqual(Episode.objects.filter(pk=episode.pk).values().get(), expected_episode)
        second = enrich_genres(self.manifest)
        self.assertEqual(second['categories_added'], 0)
        self.assertEqual(second['relations_added'], 0)
        self.assertEqual(second['movies_enriched'], 0)
        self.assertEqual(Movie.objects.count(), 1)

    def test_dry_run_reports_the_same_changes_without_writing(self):
        planned = enrich_genres(self.manifest, dry_run=True)
        self.assertEqual(planned['categories_added'], 2)
        self.assertEqual(planned['relations_added'], 2)
        self.assertFalse(Category.objects.exists())
        self.assertFalse(self.movie.categories.exists())
        applied = enrich_genres(self.manifest)
        self.assertEqual(applied, planned)

    def test_editor_category_with_same_name_is_reused_without_duplicate(self):
        family = Category.objects.create(name='Gia đình', slug='family-custom')
        enrich_genres(self.manifest)
        self.assertIn(family, self.movie.categories.all())
        self.assertFalse(Category.objects.filter(slug='gia-dinh').exists())
        self.assertEqual(Category.objects.filter(name='Gia đình').count(), 1)

    def test_changed_identity_is_skipped_and_does_not_leave_empty_genres(self):
        for field, value in (('title', 'Another work'), ('year', 2020), ('kind', 'series')):
            with self.subTest(field=field):
                self.movie.title, self.movie.year, self.movie.kind = 'Reviewed film', 2017, 'movie'
                setattr(self.movie, field, value)
                self.movie.save()
                result = enrich_genres(self.manifest)
                self.assertEqual(result['changed_movies'], ['reviewed-film'])
                self.assertEqual(result['matched_movies'], 0)
                self.assertFalse(Category.objects.exists())
                self.assertEqual(Movie.objects.count(), 1)

    def test_invalid_late_entry_is_rejected_before_any_write(self):
        for changes in ({'categories': ['unreviewed']}, {'sources': ['http://example.com/film']},
                        {'sources': ['https://user:password@example.com/film']}, {'year': True}):
            with self.subTest(changes=changes):
                manifest = copy.deepcopy(self.manifest)
                manifest['movies'][-1].update(changes)
                with self.assertRaises(CommandError):
                    enrich_genres(manifest)
                self.assertFalse(Category.objects.exists())
                self.assertFalse(self.movie.categories.exists())

    def test_command_dry_run_leaves_library_untouched(self):
        output = io.StringIO()
        with patch('cinema.management.commands.enrich_genres.read_genre_manifest', return_value=self.manifest):
            call_command('enrich_genres', dry_run=True, stdout=output)
        self.assertIn('Dự kiến: 2 thể loại, 2 liên kết', output.getvalue())
        self.assertIn('Chưa ghi dữ liệu', output.getvalue())
        self.assertFalse(Category.objects.exists())

    def test_new_genre_is_available_as_a_public_catalog_filter(self):
        enrich_genres(self.manifest)
        response = self.client.get(reverse('catalog'), {'category': 'gia-dinh'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['page']), [self.movie])
        self.assertContains(response, 'Gia đình')

    def test_bundled_genres_have_multiple_matching_catalog_titles_and_sources(self):
        manifest = read_genre_manifest()
        known = {row['movie']['slug']: row['movie'] for path in catalog_paths('all')
                 for row in [read_catalog(path)]}
        counts = Counter()
        for row in manifest['movies']:
            with self.subTest(slug=row['slug']):
                self.assertIn(row['slug'], known)
                self.assertEqual({field: row[field] for field in ('title', 'year', 'kind')},
                                 {field: known[row['slug']][field] for field in ('title', 'year', 'kind')})
                self.assertTrue(row['sources'])
                counts.update(row['categories'])
        self.assertGreaterEqual(len(manifest['categories']), 8)
        self.assertTrue(all(counts[genre['slug']] >= 3 for genre in manifest['categories']))
