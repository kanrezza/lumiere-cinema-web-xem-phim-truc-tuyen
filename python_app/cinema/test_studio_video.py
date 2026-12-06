from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth.models import Permission
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.defaultfilters import filesizeformat
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import Episode, Movie, User
from .video_processing_progress import VideoProcessingProgress
from .video_quality import Rendition, write_quality_metadata


class StudioVideoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.movie = Movie.objects.create(title='Example video', slug='example-video')
        cls.viewer = User.objects.create_user('nonstaff', 'nonstaff@example.test')
        cls.editor = User.objects.create_user('video-editor', 'editor@example.test', is_staff=True)
        cls.editor.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='cinema', codename__in=['view_episode', 'add_episode', 'change_episode'],
        ))

    def setUp(self):
        directory = TemporaryDirectory(prefix='lumiere-video-center-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.enterContext(override_settings(PRIVATE_MEDIA_ROOT=self.root))
        self.enterContext(patch.object(
            Episode._meta.get_field('source'), 'storage',
            FileSystemStorage(location=self.root),
        ))

    def test_processing_snapshot_and_finished_asset_sizes_require_episode_permission(self):
        source = self.root / 'originals' / 'demo.mp4'
        source.parent.mkdir()
        source.write_bytes(b'original')
        episode = Episode.objects.create(
            movie=self.movie, status='processing', source='originals/demo.mp4',
        )
        work = self.root / 'hls' / '.processing' / str(episode.asset_id)
        work.mkdir(parents=True)
        VideoProcessingProgress(work, duration=20).write(
            'encoding', index=1, qualities=(480, 720), seconds=10, force=True,
        )
        path = reverse('admin:video_center_status') + f'?ids={episode.pk}'
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(path).status_code, 302)
        self.client.force_login(self.editor)
        response = self.client.get(path)
        self.assertIn('no-store', response['Cache-Control'])
        row = response.json()['rows'][0]
        self.assertEqual(row['percent'], 75)
        self.assertEqual(row['source_size'], filesizeformat(8))
        self.assertEqual(row['renditions'], [{'label': '480p', 'size': '100%'}, {'label': '720p', 'size': '50%'}])

        output = self.root / 'hls' / str(episode.asset_id)
        output.mkdir()
        rendition = Rendition(720, 1280, 720, 'q720.m3u8', 1000000)
        playlist = '#EXTM3U\n#EXTINF:2,\nq720_seg00000.ts\n#EXT-X-ENDLIST\n'
        (output / rendition.playlist).write_text(playlist)
        (output / 'q720_seg00000.ts').write_bytes(b'x' * 2048)
        write_quality_metadata(output, [rendition])
        Episode.objects.filter(pk=episode.pk).update(status='ready')
        row = self.client.get(path).json()['rows'][0]
        self.assertEqual(row['status'], 'ready')
        self.assertEqual(row['renditions'], [{'label': '720p', 'size': filesizeformat(2048 + len(playlist))}])
        self.assertNotIn(str(self.root), str(row))
        self.assertContains(self.client.get(reverse('admin:video_center')), self.movie.title)

    def test_retry_needs_post_csrf_and_preserves_file_and_asset(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.editor)
        original = self.root / 'demo.mp4'
        original.write_bytes(b'demo')
        episode = Episode.objects.create(movie=self.movie, source=original.name, status='failed', error='Failure')
        retry = reverse('admin:video_center_retry', args=[episode.pk])
        self.assertEqual(client.get(retry).status_code, 405)
        self.assertEqual(client.post(retry).status_code, 403)
        client.get(reverse('admin:video_center'))
        token = client.cookies['csrftoken'].value
        response = client.post(retry, {'csrfmiddlewaretoken': token})
        self.assertEqual(response.status_code, 302)
        old_asset = episode.asset_id
        episode.refresh_from_db()
        self.assertEqual((episode.status, episode.error, episode.asset_id), ('pending', '', old_asset))
        self.assertEqual(original.read_bytes(), b'demo')

    def test_upload_json_reports_validation_and_opens_the_queued_episode(self):
        self.client.force_login(self.editor)
        url = reverse('admin:cinema_episode_add')
        fields = {'movie': self.movie.pk, 'number': 1, 'title': 'Video clip', '_save': 'Save'}
        response = self.client.post(url, {**fields, 'source': SimpleUploadedFile('invalid.txt', b'bad')},
                                    HTTP_X_LUMIERE_VIDEO_UPLOAD='1')
        self.assertEqual(response.status_code, 422)
        self.assertTrue(response.json()['errors'])
        self.assertFalse(Episode.objects.exists())

        response = self.client.post(url, {**fields, 'source': SimpleUploadedFile('video.mp4', b'demo')},
                                    HTTP_X_LUMIERE_VIDEO_UPLOAD='1')
        self.assertEqual(response.status_code, 200)
        episode = Episode.objects.get()
        self.assertEqual(episode.status, 'pending')
        self.assertEqual(response.json()['redirect'], reverse('admin:video_center') + f'?episode={episode.pk}')
