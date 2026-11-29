"""Catalog preparation is repeatable and never implies playable content."""
from io import StringIO

from django.core.management import call_command, CommandError
from django.test import TestCase
from django.urls import reverse

from .models import Category, Episode, Movie
from .queries import catalog_movies


class PhineasCatalogTests(TestCase):
    slug = 'phineas-and-ferb-season-1'
    title = 'Phineas and Ferb — Mùa 1'

    def prepare(self):
        output = StringIO()
        call_command('prepare_phineas_ferb_catalog', stdout=output)
        return output.getvalue()

    def test_creates_complete_numbered_metadata_without_playable_episodes(self):
        self.prepare()
        movie = Movie.objects.get(slug=self.slug)
        self.assertEqual((movie.title, movie.kind, movie.year, movie.country), (self.title, 'series', 2007, 'Mỹ'))
        self.assertFalse(movie.published)
        episodes = list(movie.episodes.all())
        self.assertEqual([ep.number for ep in episodes], list(range(1, 27)))
        self.assertEqual(episodes[0].title, 'Rollercoaster / Candace Loses Her Head')
        self.assertEqual(episodes[-1].title, 'Out of Toon / Hail Doofania!')
        self.assertTrue(all(ep.status == 'planned' and not ep.source and ep.duration == 0 for ep in episodes))
        self.assertEqual(set(movie.categories.values_list('slug', flat=True)), {'hoat-hinh', 'phieu-luu', 'hai-huoc'})
        self.assertFalse(catalog_movies().filter(pk=movie.pk).exists())
        self.assertEqual(self.client.get(reverse('movie', args=[self.slug])).status_code, 404)

    def test_rerun_preserves_metadata_uploaded_sources_and_asset_identifiers(self):
        self.prepare()
        movie = Movie.objects.get(slug=self.slug)
        movie.description = 'Giới thiệu đã biên tập.'
        movie.is_vip = True
        movie.save(update_fields=['description', 'is_vip'])
        episode = movie.episodes.get(number=1)
        episode.title = 'Tên tập đã biên tập'
        episode.source = 'originals/user-supplied.mp4'
        episode.status, episode.duration = 'ready', 1400
        episode.save(update_fields=['title', 'source', 'status', 'duration'])
        asset_ids = list(movie.episodes.values_list('asset_id', flat=True))
        output = self.prepare()
        movie.refresh_from_db()
        episode.refresh_from_db()
        self.assertEqual(Movie.objects.count(), 1)
        self.assertEqual(Episode.objects.count(), 26)
        self.assertEqual(movie.description, 'Giới thiệu đã biên tập.')
        self.assertTrue(movie.is_vip)
        self.assertEqual((episode.title, episode.source.name, episode.status, episode.duration),
                         ('Tên tập đã biên tập', 'originals/user-supplied.mp4', 'ready', 1400))
        self.assertEqual(list(movie.episodes.values_list('asset_id', flat=True)), asset_ids)
        self.assertIn('thêm 0 mục tập', output)

    def test_completes_the_existing_empty_draft_without_creating_another_movie(self):
        movie = Movie.objects.create(title=self.title, slug=self.slug, kind='series', description='Custom introduction')
        self.prepare()
        self.assertEqual(Movie.objects.count(), 1)
        self.assertEqual(movie.episodes.count(), 26)
        movie.refresh_from_db()
        self.assertEqual(movie.description, 'Custom introduction')

    def test_refuses_slug_collision_without_creating_episodes_or_categories(self):
        Movie.objects.create(title='Another film', slug=self.slug, kind='movie')
        with self.assertRaisesMessage(CommandError, 'nội dung khác'):
            self.prepare()
        self.assertFalse(Episode.objects.exists())
        self.assertFalse(Category.objects.exists())

    def test_refuses_to_append_episodes_to_a_published_title(self):
        Movie.objects.create(title=self.title, slug=self.slug, kind='series', published=True)
        with self.assertRaisesMessage(CommandError, 'đã được công khai'):
            self.prepare()
        self.assertFalse(Episode.objects.exists())
        self.assertFalse(Category.objects.exists())

    def test_planned_episodes_cannot_receive_playback_tickets_even_if_movie_is_published(self):
        from .models import User

        self.prepare()
        movie = Movie.objects.get(slug=self.slug)
        movie.published = True
        movie.save(update_fields=['published'])
        viewer = User.objects.create_user('catalog-viewer', 'catalog-viewer@example.test')
        self.client.force_login(viewer)
        episode = movie.episodes.first()
        response = self.client.post(reverse('ticket', args=[episode.pk]))
        self.assertEqual(response.status_code, 403)
        detail = self.client.get(reverse('movie', args=[self.slug]))
        self.assertContains(detail, 'Đang chuẩn bị')
        self.assertNotContains(detail, reverse('watch', args=[episode.pk]))
