from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.models import Permission
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Episode, Movie, User, VideoVersion
from .video_quality import Rendition, write_quality_metadata
from .video_storage import reclaim_version, storage_overview
from .video_versions import VersionError, lock_asset


class VideoStorageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user('storage-admin', 'admin@storage.test', is_superuser=True, is_staff=True)
        cls.reader = User.objects.create_user('storage-reader', 'reader@storage.test', is_staff=True)
        cls.reader.user_permissions.add(Permission.objects.get(content_type__app_label='cinema', codename='view_episode'))
        cls.movie = Movie.objects.create(title='Kho thử nghiệm', slug='test-video-storage')
        cls.episode = Episode.objects.create(
            movie=cls.movie, title='Tập một', source=f'originals/{uuid4().hex}.mp4',
            status='ready', duration=12,
        )

    def setUp(self):
        temp = TemporaryDirectory(prefix='lumiere-managed-video-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(override_settings(PRIVATE_MEDIA_ROOT=self.root))
        (self.root / 'originals').mkdir()
        (self.root / self.episode.source.name).write_bytes(b'original-current')
        self._hls(self.episode.asset_id)
        self.url = reverse('admin:video_storage')
        self.client.force_login(self.admin)

    def _hls(self, version_id):
        directory = self.root / 'hls' / str(version_id)
        directory.mkdir(parents=True)
        rendition = Rendition(720, 1280, 720, 'q720.m3u8', 1000000)
        (directory / rendition.playlist).write_text(
            '#EXTM3U\n#EXTINF:12,\nq720_seg00000.ts\n#EXT-X-ENDLIST\n', encoding='utf-8',
        )
        (directory / 'q720_seg00000.ts').write_bytes(b'fixture-stream')
        write_quality_metadata(directory, [rendition])
        return directory

    def _version(self, *, source=None, activate=None, hls=True, **kwargs):
        version = self.episode.video_versions.create(
            source_name=self.episode.source.name if source is None else source,
            base_asset_id=self.episode.asset_id, duration=12, activated_at=activate,
            mode=VideoVersion.Mode.COMPACT, status=kwargs.get('status', VideoVersion.Status.READY),
        )
        if hls:
            self._hls(version.pk)
        return version

    def _review(self, version):
        response = self.client.get(self.url, {'review': str(version.pk)})
        self.assertContains(response, 'Xác nhận dọn bản video')
        return response.context['plan']

    def test_overview_counts_shared_source_once_and_removes_only_confirmed_files(self):
        shared = self._version()
        exclusive = f'originals/{uuid4().hex}.mp4'
        (self.root / exclusive).write_bytes(b'original-candidate')
        candidate = self._version(source=exclusive)
        unknown = self._hls(uuid4())

        overview = storage_overview()
        self.assertEqual(overview.original_bytes, len(b'original-currentoriginal-candidate'))
        self.assertEqual(overview.inactive_bytes, 2 * overview.current_bytes)
        self.assertEqual(overview.untracked_bytes, overview.current_bytes)
        entries = {row.version.pk: row for row in overview.rows}
        self.assertIsNone(entries[shared.pk].original_bytes)
        self.assertEqual(entries[candidate.pk].original_bytes, len(b'original-candidate'))

        plan = self._review(candidate)
        self.client.post(self.url, {'plan': plan})
        self.assertTrue(VideoVersion.objects.filter(pk=candidate.pk).exists())
        response = self.client.post(self.url, {'confirm': 'yes', 'plan': plan}, follow=True)
        self.assertContains(response, 'Đã dọn bản video đã chọn.')
        self.assertFalse(VideoVersion.objects.filter(pk=candidate.pk).exists())
        self.assertFalse((self.root / exclusive).exists())
        self.assertFalse((self.root / 'hls' / str(candidate.pk)).exists())
        self.assertTrue((self.root / self.episode.source.name).is_file())
        self.assertTrue((self.root / 'hls' / str(self.episode.asset_id)).is_dir())
        self.assertTrue(unknown.is_dir())

    def test_view_permission_and_delete_permission_are_separate_and_post_needs_csrf(self):
        candidate = self._version()
        plan = self._review(candidate)
        self.client.force_login(self.reader)
        response = self.client.get(self.url)
        self.assertContains(response, 'Kho video')
        self.assertNotContains(response, 'Xem trước khi dọn')
        self.assertEqual(self.client.post(self.url, {'confirm': 'yes', 'plan': plan}).status_code, 403)
        protected_client = Client(enforce_csrf_checks=True)
        protected_client.force_login(self.admin)
        self.assertEqual(protected_client.post(self.url, {'confirm': 'yes', 'plan': plan}).status_code, 403)
        self.assertTrue(VideoVersion.objects.filter(pk=candidate.pk).exists())

    def test_previous_ticket_grace_and_one_working_rollback_are_preserved(self):
        now = timezone.now()
        earlier = now - timedelta(days=2)
        current = self._version(activate=now, hls=False)
        current_id = self.episode.asset_id
        VideoVersion.objects.filter(pk=current.pk).update(id=current_id)
        rollback = self._version(activate=now - timedelta(days=1))
        old = self._version(activate=earlier)
        with self.assertRaisesRegex(VersionError, 'vé xem'):
            reclaim_version(old.pk, current_id)
        VideoVersion.objects.filter(pk=current_id).update(activated_at=now - timedelta(seconds=settings.STREAM_TOKEN_AGE + 61))
        with self.assertRaisesRegex(VersionError, 'Giữ để khôi phục'):
            reclaim_version(rollback.pk, current_id)

        playlist = self.root / 'hls' / str(rollback.pk) / 'q720.m3u8'
        original = playlist.read_bytes()
        playlist.unlink()
        with self.assertRaisesRegex(VersionError, 'Cần một bản khôi phục'):
            reclaim_version(old.pk, current_id)
        playlist.write_bytes(original)
        reclaim_version(old.pk, current_id)
        self.assertFalse(VideoVersion.objects.filter(pk=old.pk).exists())
        self.assertTrue((self.root / 'hls' / str(rollback.pk)).is_dir())
        self.assertTrue((self.root / 'hls' / str(current_id)).is_dir())
        with self.assertRaises(VersionError):
            reclaim_version(current_id, current_id)

    def test_worker_lock_and_pending_state_block_cleanup(self):
        candidate = self._version(status=VideoVersion.Status.PROCESSING)
        with self.assertRaises(VersionError):
            reclaim_version(candidate.pk, self.episode.asset_id)
        VideoVersion.objects.filter(pk=candidate.pk).update(status=VideoVersion.Status.READY)
        with lock_asset(self.episode.asset_id), self.assertRaises(VersionError):
            reclaim_version(candidate.pk, self.episode.asset_id)
        self.assertTrue((self.root / 'hls' / str(candidate.pk)).is_dir())

    def test_failed_cleanup_stays_unavailable_and_can_be_retried(self):
        candidate = self._version()
        with patch('cinema.video_storage.shutil.rmtree', side_effect=OSError('fixture disk read-only')):
            with self.assertRaises(OSError):
                reclaim_version(candidate.pk, self.episode.asset_id)
        candidate.refresh_from_db()
        self.assertEqual(candidate.status, VideoVersion.Status.RECLAIMING)
        preview = reverse('admin:video_version_stream', args=[self.episode.pk, candidate.pk, 'index.m3u8'])
        self.assertEqual(self.client.get(preview).status_code, 404)
        reclaim_version(candidate.pk, self.episode.asset_id)
        self.assertFalse(VideoVersion.objects.filter(pk=candidate.pk).exists())

    def test_paths_outside_managed_files_and_alias_references_are_preserved(self):
        standalone = self.root / 'originals' / 'manual-import.mp4'
        standalone.write_bytes(b'manual original')
        reserved = self._version(source='originals/manual-import.mp4')
        reclaim_version(reserved.pk, self.episode.asset_id, include_original=True)
        self.assertTrue(standalone.is_file())
        exclusive = f'originals/{uuid4().hex}.mp4'
        (self.root / exclusive).write_bytes(b'shared via alias')
        (self.root / 'originals' / 'alias.mp4').symlink_to(self.root / exclusive)
        Episode.objects.create(movie=self.movie, number=2, title='Tập hai', source='originals/alias.mp4')
        candidate = self._version(source=exclusive)
        reclaim_version(candidate.pk, self.episode.asset_id, include_original=True)
        self.assertTrue((self.root / exclusive).is_file())

        unsafe = self._version(hls=False)
        target = self.root / 'hls' / str(unsafe.pk)
        target.symlink_to(standalone.parent, target_is_directory=True)
        with self.assertRaisesRegex(VersionError, 'Cần kiểm tra'):
            reclaim_version(unsafe.pk, self.episode.asset_id)
        self.assertTrue(standalone.is_file())
