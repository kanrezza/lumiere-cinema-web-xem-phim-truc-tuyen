"""Catalog episodes wait for an upload without entering the video queue."""
import io
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.files.uploadhandler import StopUpload
from django.core.management import call_command
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse

from .admin import EpisodeAdmin
from .models import Episode, Movie, User
from .uploads import BoundedUploadHandler


class EpisodePlanningTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(
            'planning-admin', 'planning-admin@example.test', 'Test-planning-password-26!',
        )
        cls.movie = Movie.objects.create(
            title='Catalog season', slug='catalog-season', description='Waiting for video', kind='series',
        )
        cls.episode = Episode.objects.create(
            movie=cls.movie, number=1, title='First planned episode', status='planned',
        )

    def setUp(self):
        cache.clear()
        self.directory = tempfile.TemporaryDirectory(prefix='lumiere-planning-test-')
        self.addCleanup(self.directory.cleanup)
        self.private_root = Path(self.directory.name) / 'private'
        settings_override = override_settings(PRIVATE_MEDIA_ROOT=self.private_root)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        storage_patch = patch.object(
            Episode._meta.get_field('source'), 'storage',
            FileSystemStorage(location=self.private_root, base_url=None),
        )
        storage_patch.start()
        self.addCleanup(storage_patch.stop)
        self.client.force_login(self.admin)
        self.change_url = reverse('admin:cinema_episode_change', args=[self.episode.pk])

    def metadata(self, **extra):
        return {
            'movie': self.movie.pk, 'number': 1, 'title': 'Updated planned title',
            '_save': 'Save', **extra,
        }

    def test_only_an_explicitly_planned_episode_validates_without_source(self):
        self.episode.full_clean()
        self.assertEqual(self.episode.get_status_display(), 'Chờ video')
        self.assertEqual(Episode().status, 'pending')
        for status in ('pending', 'processing', 'ready', 'failed'):
            with self.subTest(status=status):
                self.episode.status = status
                with self.assertRaises(ValidationError) as raised:
                    self.episode.full_clean()
                self.assertIn('source', raised.exception.message_dict)

    def test_planned_metadata_can_be_edited_without_uploading_or_enabling_playback(self):
        response = self.client.get(self.change_url)
        self.assertFalse(response.context['adminform'].form.fields['source'].required)
        self.assertNotIn('status', response.context['adminform'].form.fields)
        response = self.client.post(self.change_url, self.metadata(status='ready', duration=100))
        self.assertEqual(response.status_code, 302)
        self.episode.refresh_from_db()
        self.assertEqual(self.episode.title, 'Updated planned title')
        self.assertEqual((self.episode.status, self.episode.duration), ('planned', 0))
        self.assertFalse(self.episode.source)
        self.assertFalse(self.private_root.exists())

    def test_ordinary_add_form_still_requires_video(self):
        response = self.client.post(reverse('admin:cinema_episode_add'), self.metadata(number=2))
        self.assertEqual(response.status_code, 200)
        self.assertIn('source', response.context['adminform'].form.errors)
        self.assertEqual(self.movie.episodes.count(), 1)

    def test_upload_to_planned_episode_enters_the_existing_private_video_queue(self):
        self.episode.error = 'Old note'
        self.episode.save(update_fields=['error'])
        response = self.client.post(self.change_url, self.metadata(
            source=SimpleUploadedFile('episode.mp4', b'worker-validates-the-video', content_type='video/mp4'),
        ))
        self.assertEqual(response.status_code, 302)
        self.episode.refresh_from_db()
        self.assertEqual((self.episode.status, self.episode.error), ('pending', ''))
        self.assertTrue(Path(self.episode.source.path).is_relative_to(self.private_root))
        self.assertTrue(Path(self.episode.source.path).is_file())
        self.assertNotEqual(Path(self.episode.source.name).name, 'episode.mp4')

    def test_progress_upload_requires_csrf_then_saves_and_opens_video_center(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        form = client.get(self.change_url)
        self.assertContains(form, 'data-video-upload')
        self.assertContains(form, 'studio-video-upload.js')
        token = client.cookies['csrftoken'].value
        for csrf in ({}, {'csrfmiddlewaretoken': token}):
            with self.subTest(csrf=bool(csrf)):
                response = client.post(self.change_url, self.metadata(
                    source=SimpleUploadedFile('episode.mp4', b'worker-validates-video', content_type='video/mp4'),
                    **csrf,
                ), headers={'X-Lumiere-Video-Upload': '1'})
                if not csrf:
                    self.assertEqual(response.status_code, 403)
                    self.episode.refresh_from_db()
                    self.assertFalse(self.episode.source)
                else:
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json(), {
                        'redirect': reverse('admin:video_center') + f'?episode={self.episode.pk}',
                    })
                    self.episode.refresh_from_db()
                    self.assertEqual(self.episode.status, 'pending')
                    self.assertTrue(Path(self.episode.source.path).is_file())

    def test_progress_upload_returns_validation_errors_without_saving(self):
        response = self.client.post(self.change_url, self.metadata(
            source=SimpleUploadedFile('invalid.txt', b'not-video', content_type='text/plain'),
        ), headers={'X-Lumiere-Video-Upload': '1'})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()['errors'][0]['label'], 'File phim gốc')
        self.assertTrue(response.json()['errors'][0]['message'])
        self.episode.refresh_from_db()
        self.assertEqual((self.episode.status, self.episode.title), ('planned', 'First planned episode'))
        self.assertFalse(self.episode.source)

    def test_progress_upload_preserves_save_and_continue_navigation(self):
        response = self.client.post(self.change_url, self.metadata(
            _continue='Save and continue editing',
            source=SimpleUploadedFile('episode.mp4', b'worker-validates-video', content_type='video/mp4'),
        ), headers={'X-Lumiere-Video-Upload': '1'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'redirect': self.change_url})

    def test_progress_upload_does_not_send_add_only_staff_to_video_center(self):
        uploader = User.objects.create_user('upload-only', is_staff=True)
        uploader.user_permissions.add(Permission.objects.get(codename='add_episode'))
        self.client.force_login(uploader)
        response = self.client.post(reverse('admin:cinema_episode_add'), self.metadata(
            number=2,
            source=SimpleUploadedFile('episode.mp4', b'worker-validates-video', content_type='video/mp4'),
        ), headers={'X-Lumiere-Video-Upload': '1'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'redirect': reverse('admin:index')})
        self.assertTrue(self.movie.episodes.filter(number=2, status='pending').exists())

    def test_invalid_and_oversized_uploads_do_not_silently_save_planned_metadata(self):
        for filename, limit in (('invalid.php', 100), ('oversized.mp4', 1)):
            with self.subTest(filename=filename), override_settings(MAX_VIDEO_BYTES=limit):
                response = self.client.post(self.change_url, self.metadata(
                    source=SimpleUploadedFile(filename, b'example-video', content_type='video/mp4'),
                ))
                self.assertEqual(response.status_code, 200)
                self.assertIn('source', response.context['adminform'].form.errors)
                self.episode.refresh_from_db()
                self.assertEqual((self.episode.title, self.episode.status), ('First planned episode', 'planned'))
                self.assertFalse(self.episode.source)
                self.assertFalse(self.private_root.exists())

    @override_settings(MAX_VIDEO_BYTES=10)
    def test_upload_handler_reports_a_video_rejected_by_its_declared_size(self):
        request = RequestFactory().post(self.change_url)
        request.user = self.admin
        handler = BoundedUploadHandler(request)
        with self.assertRaises(StopUpload):
            handler.new_file('source', 'episode.mp4', 'video/mp4', 11)
        self.assertEqual(request._video_upload_error, 'Video vượt quá dung lượng cho phép.')

    def test_planned_metadata_save_preserves_a_concurrent_upload_and_worker_state(self):
        save_model = EpisodeAdmin.save_model

        def upload_before_save(model_admin, request, obj, form, change):
            Episode.objects.filter(pk=obj.pk).update(
                source='originals/concurrent-upload.mp4', status='processing', duration=12,
            )
            save_model(model_admin, request, obj, form, change)

        with patch.object(EpisodeAdmin, 'save_model', upload_before_save):
            response = self.client.post(self.change_url, self.metadata())
        self.assertEqual(response.status_code, 302)
        self.episode.refresh_from_db()
        self.assertEqual(self.episode.title, 'Updated planned title')
        self.assertEqual((self.episode.status, self.episode.duration), ('processing', 12))
        self.assertEqual(self.episode.source.name, 'originals/concurrent-upload.mp4')

    def test_worker_skips_planned_rows_even_when_retrying_or_reencoding(self):
        with patch('cinema.management.commands.process_videos.shutil.which', return_value='/test/ffmpeg'), patch(
            'cinema.management.commands.process_videos.Command.process',
        ) as process:
            call_command('process_videos', stdout=io.StringIO(), stderr=io.StringIO())
            call_command(
                'process_videos', episode=self.episode.pk, retry_failed=True, reencode=True,
                stdout=io.StringIO(), stderr=io.StringIO(),
            )
        process.assert_not_called()
        self.episode.refresh_from_db()
        self.assertEqual(self.episode.status, 'planned')
        self.assertFalse(self.private_root.exists())

    def test_planned_rows_stay_unplayable_if_their_catalog_movie_is_published(self):
        self.movie.published = True
        self.movie.save(update_fields=['published'])
        response = self.client.get(reverse('movie', args=[self.movie.slug]))
        self.assertContains(response, self.episode.title)
        self.assertContains(response, 'Đang chuẩn bị')
        self.assertNotContains(response, f'href="{reverse("watch", args=[self.episode.pk])}"')
        self.assertEqual(self.client.get(reverse('watch', args=[self.episode.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse('ticket', args=[self.episode.pk])).status_code, 403)
