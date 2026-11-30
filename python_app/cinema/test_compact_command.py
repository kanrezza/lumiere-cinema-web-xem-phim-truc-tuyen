"""Compact trials must never interrupt an existing ready video."""

import io
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.core.files.storage import FileSystemStorage
from django.core.management import call_command
from django.test import TestCase, override_settings

from .models import Episode, Movie


class CompactTrialCommandTests(TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='lumiere-compact-command-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        override = override_settings(PRIVATE_MEDIA_ROOT=self.root)
        override.enable()
        self.addCleanup(override.disable)
        storage = patch.object(Episode._meta.get_field('source'), 'storage',
                               FileSystemStorage(location=self.root, base_url=None))
        storage.start()
        self.addCleanup(storage.stop)
        movie = Movie.objects.create(title='Compact trial fixture', slug='compact-trial-fixture')
        self.episode = Episode.objects.create(movie=movie, title='Full film', source='originals/source.mp4',
                                              status='ready', duration=70)
        self.source = self.root / self.episode.source.name
        self.source.parent.mkdir()
        self.source.write_bytes(b'unchanged original fixture')
        self.live = self.root / 'hls' / str(self.episode.asset_id)
        self.live.mkdir(parents=True)
        (self.live / 'index.m3u8').write_text('existing published stream')
        available = patch('cinema.management.commands.compact_video.shutil.which', return_value='/test/ffmpeg')
        available.start()
        self.addCleanup(available.stop)

    def run_trial(self):
        output = io.StringIO()
        call_command('compact_video', episode=self.episode.pk, stdout=output)
        return json.loads(output.getvalue().splitlines()[-1])

    def assert_live_unchanged(self):
        fresh = Episode.objects.get(pk=self.episode.pk)
        self.assertEqual(fresh.asset_id, self.episode.asset_id)
        self.assertEqual(fresh.status, 'ready')
        self.assertEqual(fresh.duration, 70)
        self.assertEqual(fresh.source.name, self.episode.source.name)
        self.assertEqual(self.source.read_bytes(), b'unchanged original fixture')
        self.assertEqual((self.live / 'index.m3u8').read_text(), 'existing published stream')

    def test_success_builds_a_separate_private_candidate_without_publishing(self):
        def encode(source, candidate):
            self.assertEqual(Path(source), self.source)
            (candidate / 'index.m3u8').write_text('new trial stream')
            return {'qualities': [480, 720, 1080]}
        with patch('cinema.management.commands.compact_video.encode_compact', side_effect=encode):
            report = self.run_trial()
        candidate = Path(report['candidate'])
        self.assertEqual(candidate.parent, self.live.parent)
        self.assertNotEqual(candidate, self.live)
        self.assertFalse(report['activated'])
        self.assertEqual(json.loads((candidate / 'compact-trial.json').read_text())['episode_id'], self.episode.pk)
        self.assert_live_unchanged()

    def test_failed_encode_removes_only_its_unpublished_candidate(self):
        def fail(_source, candidate):
            (candidate / 'partial.ts').write_bytes(b'partial')
            raise RuntimeError('encoder failed')
        with patch('cinema.management.commands.compact_video.encode_compact', side_effect=fail):
            with self.assertRaisesMessage(RuntimeError, 'encoder failed'):
                self.run_trial()
        self.assertEqual({p.name for p in self.live.parent.iterdir()}, {str(self.episode.asset_id), '.processing'})
        self.assert_live_unchanged()

    def test_changed_episode_during_build_discards_stale_candidate(self):
        def change(_source, candidate):
            (candidate / 'index.m3u8').write_text('stale trial')
            Episode.objects.filter(pk=self.episode.pk).update(status='pending')
            return {}
        with patch('cinema.management.commands.compact_video.encode_compact', side_effect=change):
            with self.assertRaisesMessage(ValueError, 'Nguồn đã thay đổi'):
                self.run_trial()
        self.assertEqual(Episode.objects.get(pk=self.episode.pk).status, 'pending')
        self.assertEqual({p.name for p in self.live.parent.iterdir()}, {str(self.episode.asset_id), '.processing'})
        self.assertEqual((self.live / 'index.m3u8').read_text(), 'existing published stream')
