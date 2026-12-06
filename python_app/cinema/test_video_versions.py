"""Safe Studio replacement leaves the public episode and existing tickets intact."""

import hashlib
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Episode, Movie, Premiere, User, VideoVersion
from .storage import PrivateVideoStorage
from .video_quality import Rendition, asset_renditions, write_quality_metadata
from .video_versions import asset_directory, lock_asset, source_path


class StudioVideoVersionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.editor = User.objects.create_user('video-versions-editor', 'versions@studio.test', is_staff=True)
        cls.editor.user_permissions.add(Permission.objects.get(
            content_type__app_label='cinema', codename='change_episode',
        ))
        cls.reader = User.objects.create_user('video-versions-reader', 'reader@studio.test', is_staff=True)
        cls.reader.user_permissions.add(Permission.objects.get(
            content_type__app_label='cinema', codename='view_episode',
        ))
        cls.viewer = User.objects.create_user('video-versions-viewer', 'viewer@studio.test')
        cls.episode = Episode.objects.create(
            movie=Movie.objects.create(title='Episode versions fixture', slug='safe-video', published=True),
            title='First version', status='ready', source='originals/demo.mp4', duration=18,
        )

    def setUp(self):
        temporary = TemporaryDirectory(prefix='lumiere-video-versions-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.enterContext(override_settings(PRIVATE_MEDIA_ROOT=self.root))
        self.enterContext(patch.object(Episode._meta.get_field('source'), 'storage', PrivateVideoStorage()))
        self.source = self.root / self.episode.source.name
        self.source.parent.mkdir()
        self.source.write_bytes(b'public-original')
        self.old_asset_id = self.episode.asset_id
        self.asset_fixture(self.old_asset_id, b'public-video', duration=self.episode.duration)
        self.url = reverse('admin:video_versions', args=[self.episode.pk])
        self.client.force_login(self.editor)

    @staticmethod
    def asset_fixture(asset_id, content, duration):
        directory = asset_directory(asset_id)
        directory.mkdir(parents=True)
        rendition = Rendition(720, 1280, 720, 'q720.m3u8', 1000000)
        (directory / rendition.playlist).write_text(
            f'#EXTM3U\n#EXTINF:{duration},\nq720_seg00000.ts\n#EXT-X-ENDLIST\n'
        )
        (directory / 'q720_seg00000.ts').write_bytes(content)
        write_quality_metadata(directory, [rendition])
        return directory

    def post(self, action, *, current=None, **data):
        return self.client.post(self.url, {'current': str(current or self.old_asset_id), 'action': action, **data})

    def preview(self, version_id, filename='index.m3u8'):
        return reverse('admin:video_version_stream', args=[self.episode.pk, version_id, filename])

    def generate_source(self, filename, height, width, *, compatible=False):
        source = self.root / filename
        # Match the independently verified 1080p copy profile used by Studio.
        subprocess.run([
            'ffmpeg', '-nostdin', '-y', '-v', 'error', '-f', 'lavfi',
            '-i', f'testsrc2=s={width}x{height}:r=6',
            *(['-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000'] if compatible else []),
            '-t', '3', '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '28',
            '-threads', '2', '-pix_fmt', 'yuv420p', '-bf', '2', '-g', '6', '-sc_threshold', '0',
            *(['-c:a', 'aac', '-b:a', '96k'] if compatible else []), str(source),
        ], capture_output=True, check=True, timeout=30)
        return source

    @skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
    def test_upload_worker_preview_switch_and_rollback_preserve_sources_and_old_ticket(self):
        sample = self.generate_source('replacement.mp4', 720, 1280)
        original_hash = hashlib.sha256(self.source.read_bytes()).digest()
        viewer = Client()
        viewer.force_login(self.viewer)
        ticket_url = reverse('ticket', args=[self.episode.pk])
        old_ticket = viewer.post(ticket_url).json()['url']
        segment = 'q720_seg00000.ts'

        self.assertEqual(self.post('upload', source=SimpleUploadedFile(sample.name, sample.read_bytes())).status_code, 302)
        candidate = self.episode.video_versions.get()
        self.assertNotEqual(candidate.source_name, self.episode.source.name)
        self.assertEqual(self.client.get(self.preview(candidate.pk)).status_code, 404)
        self.assertEqual(self.post('compact').status_code, 302)
        self.assertEqual(self.episode.video_versions.count(), 1)

        call_command('process_videos', '--episode', str(self.episode.pk))
        candidate.refresh_from_db()
        self.episode.refresh_from_db()
        self.assertEqual(candidate.status, VideoVersion.Status.READY)
        self.assertEqual(self.episode.asset_id, self.old_asset_id)
        self.assertEqual([item.height for item in asset_renditions(asset_directory(candidate.pk))], [360, 480, 720])
        response = self.client.get(self.url + f'?preview={candidate.pk}')
        self.assertContains(response, '480p')
        self.assertContains(response, '720p')
        self.assertContains(response, self.preview(candidate.pk))
        self.assertNotContains(response, str(self.root))
        self.assertContains(self.client.get(self.preview(candidate.pk)), 'q720.m3u8')
        self.assertContains(self.client.get(self.preview(candidate.pk, 'q720.m3u8')), segment)
        preview_segment = self.client.get(self.preview(candidate.pk, segment))
        replacement_bytes = b''.join(preview_segment.streaming_content)
        self.assertGreater(len(replacement_bytes), 188)
        self.assertIn('no-store', preview_segment['Cache-Control'])
        self.assertEqual(viewer.get(self.preview(candidate.pk, segment)).status_code, 302)

        self.assertEqual(self.post('activate', target=str(candidate.pk)).status_code, 302)
        self.episode.refresh_from_db()
        self.assertEqual((self.episode.asset_id, self.episode.source.name), (candidate.pk, candidate.source_name))
        prior = self.episode.video_versions.get(pk=self.old_asset_id)
        self.assertEqual(prior.source_name, 'originals/demo.mp4')
        self.assertEqual(prior.mode, VideoVersion.Mode.PREVIOUS)
        self.assertEqual(self.post('activate', target=str(self.old_asset_id)).status_code, 302)
        self.episode.refresh_from_db()
        self.assertEqual(self.episode.asset_id, candidate.pk)

        old_segment = viewer.get(old_ticket.replace('index.m3u8', segment))
        self.assertEqual(b''.join(old_segment.streaming_content), b'public-video')
        new_ticket = viewer.post(ticket_url).json()['url']
        new_segment = viewer.get(new_ticket.replace('index.m3u8', segment))
        self.assertEqual(b''.join(new_segment.streaming_content), replacement_bytes)

        self.assertEqual(self.post('activate', current=candidate.pk, target=str(prior.pk)).status_code, 302)
        self.episode.refresh_from_db()
        self.assertEqual((self.episode.asset_id, self.episode.source.name, self.episode.duration), (
            self.old_asset_id, prior.source_name, 18,
        ))
        self.assertTrue(asset_directory(candidate.pk).is_dir())
        self.assertTrue(asset_directory(self.old_asset_id).is_dir())
        self.assertEqual(source_path(candidate.source_name).read_bytes(), sample.read_bytes())
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).digest(), original_hash)

    @skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
    def test_compact_worker_creates_480_720_1080_with_same_source(self):
        self.generate_source(self.episode.source.name, 1080, 1920, compatible=True)
        original_hash = hashlib.sha256(self.source.read_bytes()).digest()
        self.assertEqual(self.post('compact').status_code, 302)
        call_command('process_videos', '--episode', str(self.episode.pk))
        candidate = self.episode.video_versions.get()
        self.assertEqual(candidate.status, VideoVersion.Status.READY, candidate.error)
        self.assertEqual(candidate.source_name, self.episode.source.name)
        self.assertEqual([tier.height for tier in asset_renditions(asset_directory(candidate.pk))], [480, 720, 1080])
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).digest(), original_hash)
        self.assertEqual(Episode.objects.get(pk=self.episode.pk).asset_id, self.old_asset_id)

    @skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
    def test_unreadable_source_fails_in_queue_without_touching_the_public_asset(self):
        self.assertEqual(self.post('upload', source=SimpleUploadedFile('broken.mp4', b'unreadable')).status_code, 302)
        call_command('process_videos', '--episode', str(self.episode.pk))
        candidate = self.episode.video_versions.get()
        self.assertEqual(candidate.status, VideoVersion.Status.FAILED)
        self.assertTrue(candidate.error)
        self.assertFalse(asset_directory(candidate.pk).exists())
        self.episode.refresh_from_db()
        self.assertEqual((self.episode.status, self.episode.asset_id), ('ready', self.old_asset_id))
        self.assertEqual((asset_directory(self.old_asset_id) / 'q720_seg00000.ts').read_bytes(), b'public-video')

    def test_activation_respects_worker_lock_premiere_and_output_validation(self):
        candidate = self.episode.video_versions.create(
            source_name=self.episode.source.name, base_asset_id=self.old_asset_id, duration=18,
            status=VideoVersion.Status.READY, mode=VideoVersion.Mode.COMPACT,
        )
        directory = self.asset_fixture(candidate.pk, b'replacement-media', duration=candidate.duration)
        live = Premiere.objects.create(title='Live video', episode=self.episode, scheduled_at=timezone.now())
        self.assertEqual(self.post('activate', target=str(candidate.pk)).status_code, 302)
        self.assertEqual(Episode.objects.get(pk=self.episode.pk).asset_id, self.old_asset_id)
        live.status = Premiere.Status.ENDED
        live.save(update_fields=['status'])
        with lock_asset(self.old_asset_id):
            self.assertEqual(self.post('activate', target=str(candidate.pk)).status_code, 302)
            self.assertEqual(Episode.objects.get(pk=self.episode.pk).asset_id, self.old_asset_id)

        (directory / 'q720_seg00000.ts').unlink()
        self.assertEqual(self.post('activate', target=str(candidate.pk)).status_code, 302)
        self.assertEqual(Episode.objects.get(pk=self.episode.pk).asset_id, self.old_asset_id)
        self.assertEqual(self.client.get(self.preview(candidate.pk, 'q720_seg00001.ts')).status_code, 404)
        self.assertEqual(self.client.get(self.preview(candidate.pk, 'quality.json')).status_code, 404)

    def test_versions_and_private_media_require_change_episode_and_post_requires_csrf(self):
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.get(self.preview(self.old_asset_id)).status_code, 403)
        self.assertEqual(self.post('compact').status_code, 403)

        client = Client(enforce_csrf_checks=True)
        client.force_login(self.editor)
        self.assertEqual(client.post(self.url, {'current': str(self.old_asset_id), 'action': 'compact'}).status_code, 403)
        self.assertEqual(self.episode.video_versions.count(), 0)
        self.assertEqual(self.post('upload', source=SimpleUploadedFile('bad.txt', b'bad')).status_code, 403)
