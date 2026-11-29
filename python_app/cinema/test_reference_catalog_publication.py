"""Published catalog entries are searchable while planned episodes stay closed."""
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.core.management import call_command, CommandError
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from .catalog_preparation import CATALOG_ROOT
from .models import Episode, Movie, User


class ReferenceCatalogPublicationTests(TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        storage = FileSystemStorage(location=self.directory.name)
        mocked = patch.object(Movie._meta.get_field('poster'), 'storage', storage)
        mocked.start()
        self.addCleanup(mocked.stop)
        paths = patch('cinema.management.commands.publish_reference_catalog.catalog_paths',
                      return_value=[CATALOG_ROOT / 'phineas_and_ferb_season_1.json'])
        paths.start()
        self.addCleanup(paths.stop)
        call_command('prepare_phineas_ferb_catalog', stdout=io.StringIO())
        self.movie = Movie.objects.get(slug='phineas-and-ferb-season-1')
        image = io.BytesIO()
        Image.new('RGB', (2, 3), 'orange').save(image, format='PNG')
        self.movie.poster.save('reference.png', ContentFile(image.getvalue()))
        self.private = Movie.objects.create(title='An unrelated private film', slug='private-editorial-draft')

    def publish(self):
        output = io.StringIO()
        call_command('publish_reference_catalog', collection='phineas-ferb', stdout=output)
        return output.getvalue()

    def test_publication_makes_html_vue_search_and_details_show_the_preparing_catalog(self):
        self.assertEqual(self.client.get(reverse('catalog'), {'q': 'ferb'}).context['page'].paginator.count, 0)
        self.publish()
        response = self.client.get(reverse('catalog'), {'q': 'ferb'})
        self.assertContains(response, self.movie.title)
        self.assertContains(response, 'Đang chuẩn bị')
        self.assertEqual(response.context['page'].paginator.count, 1)
        self.assertNotContains(response, 'An unrelated private film')
        fragment = self.client.get(reverse('catalog'), {'q': 'ferb'}, HTTP_X_LUMIERE_CATALOG='vue').json()
        self.assertEqual(fragment['count'], 1)
        self.assertIn(self.movie.title, fragment['gridHtml'])
        self.assertIn('data-movie-play=""', fragment['gridHtml'])
        self.assertContains(self.client.get(reverse('movie', args=[self.movie.slug])), 'Phim đang được chuẩn bị')

    def test_publishing_is_repeatable_and_does_not_alter_episodes_or_other_drafts(self):
        before = list(self.movie.episodes.values_list('pk', 'asset_id', 'status', 'source', 'duration'))
        self.publish()
        self.assertIn('0 danh mục mới', self.publish())
        self.private.refresh_from_db()
        self.assertFalse(self.private.published)
        self.assertEqual(list(self.movie.episodes.values_list('pk', 'asset_id', 'status', 'source', 'duration')), before)

    def test_published_planned_episode_still_denies_watch_and_tickets(self):
        self.publish()
        self.client.force_login(User.objects.create_user('reference-viewer', 'reference-viewer@example.test'))
        episode = self.movie.episodes.first()
        self.assertEqual(self.client.get(reverse('watch', args=[episode.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse('ticket', args=[episode.pk])).status_code, 403)
        self.assertFalse(Episode.objects.exclude(status='planned', source='', duration=0).exists())

    def test_missing_prepared_movie_fails_without_publishing_other_drafts(self):
        self.movie.delete()
        with self.assertRaisesMessage(CommandError, 'Chưa chuẩn bị'):
            self.publish()
        self.private.refresh_from_db()
        self.assertFalse(self.private.published)

    def test_missing_image_file_fails_without_publishing_the_catalog(self):
        Path(self.movie.poster.path).unlink()
        with self.assertRaisesMessage(CommandError, 'thiếu giới thiệu hoặc ảnh'):
            self.publish()
        self.movie.refresh_from_db()
        self.assertFalse(self.movie.published)

    def test_published_catalog_can_expose_a_real_trailer_without_full_video_access(self):
        self.movie.trailer_url = 'https://www.youtube.com/watch?v=pj7aDHPfzZU'
        self.movie.save(update_fields=['trailer_url'])
        self.publish()
        self.assertContains(self.client.get(reverse('movie', args=[self.movie.slug])), 'Xem trailer')
        self.assertEqual(self.client.get(reverse('trailer', args=[self.movie.slug])).status_code, 200)
