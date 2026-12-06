"""Playback stat retention, low-disk warnings and season intro suggestions."""

import io
import random
import shutil
import subprocess
from collections import namedtuple
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import intro_detection
from .intro_detection import fingerprint, pending_movie_ids, shared_segment, suggest_for_movie
from .management.commands.process_videos import Command as VideoWorker
from .models import Episode, IntroSuggestion, Movie, PlaybackSession, User
from .playback_retention import prune_playback_sessions
from .storage_alert import disk_alert

Usage = namedtuple('Usage', 'total used free')
GB = 1024 ** 3


def _noise(rng, frames):
    return [[rng.uniform(-45, -15) for _ in range(4)] for _ in range(frames)]


def _episode_levels(intro, before, after, seed):
    """Band levels for an episode: unique audio, the shared intro, then more unique audio."""
    rng = random.Random(seed)
    return _noise(rng, before) + [list(frame) for frame in intro] + _noise(rng, after)


class PlaybackRetentionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        movie = Movie.objects.create(title='Thống kê cũ', slug='retention-movie', published=True)
        cls.episode = Episode.objects.create(movie=movie, title='Tập 1', status='ready', duration=60)

    def _session(self, days):
        return PlaybackSession.objects.create(
            pk=uuid4(), episode=self.episode, started=True, recorded_at=timezone.now() - timedelta(days=days),
        )

    @override_settings(PLAYBACK_SESSION_RETENTION_DAYS=180)
    def test_prune_removes_only_sessions_older_than_retention(self):
        old, edge, recent = self._session(400), self._session(181), self._session(10)
        self.assertEqual(prune_playback_sessions(), 2)
        self.assertEqual(list(PlaybackSession.objects.values_list('pk', flat=True)), [recent.pk])
        self.assertFalse(PlaybackSession.objects.filter(pk__in=[old.pk, edge.pk]).exists())

    def test_command_accepts_custom_window_and_rejects_zero(self):
        self._session(40)
        keep = self._session(5)
        out = io.StringIO()
        call_command('prune_playback_sessions', days=30, stdout=out)
        self.assertIn('1', out.getvalue())
        self.assertEqual(list(PlaybackSession.objects.values_list('pk', flat=True)), [keep.pk])
        with self.assertRaises(Exception):
            call_command('prune_playback_sessions', days=0, stdout=io.StringIO())

    def test_worker_housekeeping_prunes_once_per_day(self):
        worker = VideoWorker(stdout=io.StringIO(), stderr=io.StringIO())
        with patch('cinema.playback_retention.prune_playback_sessions', return_value=0) as prune, \
                patch('cinema.intro_detection.pending_movie_ids', return_value=[]):
            stamp = worker.housekeeping(None)
            worker.housekeeping(stamp)
        self.assertEqual(prune.call_count, 1)


@override_settings(STORAGE_WARNING_FREE_PERCENT=15, STORAGE_CRITICAL_FREE_PERCENT=5, MAX_VIDEO_BYTES=4 * GB)
class StorageAlertTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.editor = User.objects.create_user('disk-editor', 'disk-editor@example.test', is_staff=True)
        cls.editor.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='cinema', codename__in=('view_episode', 'change_episode'),
        ))
        cls.accountant = User.objects.create_user('disk-accountant', 'disk-accountant@example.test', is_staff=True)
        cls.accountant.user_permissions.add(Permission.objects.get(content_type__app_label='cinema', codename='view_order'))

    def _usage(self, free_gb, total_gb=1000):
        return patch('cinema.storage_alert.shutil.disk_usage', return_value=Usage(total_gb * GB, (total_gb - free_gb) * GB, free_gb * GB))

    def test_levels_follow_percent_and_one_upload_reserve(self):
        with self._usage(500):
            self.assertIsNone(disk_alert())
        with self._usage(100):
            alert = disk_alert()
            self.assertEqual((alert.level, alert.free_percent), ('warning', 10.0))
        with self._usage(30):
            self.assertEqual(disk_alert().level, 'critical')
        # Plenty of percent left on a small disk, but not enough room for one maximum upload.
        with self._usage(3, total_gb=10):
            self.assertEqual(disk_alert().level, 'critical')
        with patch('cinema.storage_alert.shutil.disk_usage', side_effect=OSError):
            self.assertIsNone(disk_alert())

    def test_banner_shows_on_video_pages_for_episode_staff_only(self):
        self.client.force_login(self.editor)
        with self._usage(30):
            for name in ('studio', 'admin:video_center', 'admin:video_storage', 'admin:video_batch_intake'):
                response = self.client.get(reverse(name))
                self.assertContains(response, 'sd-storage-alert-critical', msg_prefix=name)
                self.assertContains(response, reverse('admin:video_storage'), msg_prefix=name)
        with self._usage(500):
            self.assertNotContains(self.client.get(reverse('admin:video_center')), 'sd-storage-alert')
        self.client.force_login(self.accountant)
        with self._usage(30):
            self.assertNotContains(self.client.get(reverse('studio')), 'sd-storage-alert')


class IntroMatchingTests(TestCase):
    def setUp(self):
        self.intro = _noise(random.Random(99), 120)  # 30 seconds

    def test_finds_shared_intro_at_different_offsets(self):
        a = fingerprint(_episode_levels(self.intro, 40, 300, seed=1))
        b = fingerprint(_episode_levels(self.intro, 140, 200, seed=2))
        (a_start, a_end), (b_start, b_end) = shared_segment(a, b)
        self.assertAlmostEqual(a_start, 10, delta=1)
        self.assertAlmostEqual(a_end, 40, delta=1)
        self.assertAlmostEqual(b_start, 35, delta=1)
        self.assertAlmostEqual(b_end, 65, delta=1)

    def test_unrelated_audio_silence_and_short_matches_are_ignored(self):
        rng = random.Random(5)
        self.assertIsNone(shared_segment(fingerprint(_noise(rng, 600)), fingerprint(_noise(rng, 600))))
        silence = [[-90.0] * 4 for _ in range(400)]
        self.assertIsNone(shared_segment(fingerprint(silence), fingerprint(silence)))
        jingle = self.intro[:20]  # 5 seconds is too short to be an opening
        self.assertIsNone(shared_segment(
            fingerprint(_episode_levels(jingle, 40, 200, seed=3)), fingerprint(_episode_levels(jingle, 90, 200, seed=4)),
        ))

    def test_parse_levels_reads_ffmpeg_metadata(self):
        output = (
            'frame:0    pts:0       pts_time:0\nlavfi.astats.1.RMS_level=-20.5\nlavfi.astats.2.RMS_level=-inf\n'
            'lavfi.astats.3.RMS_level=-30\nlavfi.astats.4.RMS_level=-40\nframe:1    pts:2000    pts_time:0.25\n'
            'lavfi.astats.1.RMS_level=-21\nlavfi.astats.9.RMS_level=-1\n'
        )
        frames = intro_detection.parse_levels(output)
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[0][0], -20.5)
        self.assertLess(frames[0][1], intro_detection.SILENCE_DB)
        self.assertEqual(frames[1][0], -21)

    @skipUnless(shutil.which('ffmpeg'), 'FFmpeg is required')
    def test_real_ffmpeg_audio_finds_the_shared_opening(self):
        with TemporaryDirectory(prefix='lumiere-intro-') as folder:
            root = Path(folder)
            tone = ('0.6*sin(2*PI*(220+180*sin(t*1.3))*t)*abs(sin(t*2.1))'
                    '+0.4*sin(2*PI*(1500+700*sin(t*0.7))*t)*abs(sin(t*3.3+1))')

            def run(*arguments):
                subprocess.run(['ffmpeg', '-v', 'error', '-y', *arguments], check=True, timeout=60)

            run('-f', 'lavfi', '-i', f'aevalsrc=exprs={tone}:s=48000:d=25', str(root / 'intro.wav'))
            for name, before, after, seed in (('a', 6.3, 20, 1), ('b', 15.6, 12, 2)):
                for part, length in (('1', before), ('2', after)):
                    run('-f', 'lavfi', '-i', f'anoisesrc=d={length}:c=pink:seed={seed}{part}:a=0.4',
                        '-af', f'volume=0.3+0.7*abs(sin(t*{seed}.7)):eval=frame', str(root / f'{name}{part}.wav'))
                run('-i', str(root / f'{name}1.wav'), '-i', str(root / 'intro.wav'), '-i', str(root / f'{name}2.wav'),
                    '-f', 'lavfi', '-i', 'color=c=black:s=64x48:r=5', '-filter_complex',
                    '[0:a][1:a][2:a]concat=n=3:v=0:a=1[o]', '-map', '3:v', '-map', '[o]', '-shortest',
                    '-c:v', 'libx264', '-c:a', 'aac', str(root / f'{name}.mp4'))
            a = fingerprint(intro_detection.band_levels(root / 'a.mp4'))
            b = fingerprint(intro_detection.band_levels(root / 'b.mp4'))
        (a_start, a_end), (b_start, b_end) = shared_segment(a, b)
        self.assertAlmostEqual(a_start, 6.3, delta=1.25)
        self.assertAlmostEqual(a_end, 31.3, delta=1.25)
        self.assertAlmostEqual(b_start, 15.6, delta=1.25)
        self.assertAlmostEqual(b_end, 40.6, delta=1.25)


class IntroSuggestionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.editor = User.objects.create_user('intro-editor', 'intro-editor@example.test', is_staff=True)
        cls.editor.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='cinema', codename__in=('view_episode', 'change_episode'),
        ))
        cls.viewer = User.objects.create_user('intro-viewer', 'intro-viewer@example.test', is_staff=True)
        cls.viewer.user_permissions.add(Permission.objects.get(content_type__app_label='cinema', codename='view_episode'))
        cls.season = Movie.objects.create(title='Mùa có nhạc mở đầu', slug='intro-show-season-1', kind='series', published=True)
        cls.episodes = [
            Episode.objects.create(
                movie=cls.season, number=number, title=f'Tập {number}', status='ready', duration=600,
                source=f'originals/intro-{number}.mp4',
            )
            for number in (1, 2, 3)
        ]
        # Opening at 10s, 35s and 0s (no cold open in episode 3).
        cls.offsets = {1: 40, 2: 140, 3: 0}

    def setUp(self):
        self.intro = _noise(random.Random(7), 120)
        self.url = reverse('admin:intro_suggestions')

    def fake_levels(self, path):
        number = int(Path(path).stem.rsplit('-', 1)[1])
        before = self.offsets.get(number)
        if before is None:
            return _noise(random.Random(number), 500)
        return _episode_levels(self.intro, before, 300, seed=number)

    def analyse(self):
        return suggest_for_movie(self.season.pk, levels=self.fake_levels)

    def test_season_gets_inward_rounded_suggestions_once_per_video(self):
        self.assertEqual(pending_movie_ids(), [self.season.pk])
        self.assertEqual(self.analyse(), 3)
        suggestions = {s.episode.number: s for s in IntroSuggestion.objects.select_related('episode')}
        for number, start in ((1, 10), (2, 35), (3, 0)):
            suggestion = suggestions[number]
            self.assertTrue(suggestion.found)
            self.assertLessEqual(abs(suggestion.start_seconds - start), 1)
            self.assertLessEqual(abs(suggestion.end_seconds - (start + 30)), 1)
            self.assertEqual(suggestion.matched_episodes, 2)
        self.assertEqual(pending_movie_ids(), [])
        self.assertEqual(self.analyse(), 0)

        # A replaced video makes its old suggestion stale and queues the episode again.
        Episode.objects.filter(pk=self.episodes[0].pk).update(asset_id=uuid4())
        self.assertEqual(pending_movie_ids(), [self.season.pk])
        self.assertEqual(self.analyse(), 1)

    def test_episode_without_the_intro_is_recorded_as_not_found(self):
        self.offsets = {1: 40, 2: 140, 3: None}
        self.analyse()
        self.assertFalse(IntroSuggestion.objects.get(episode__number=3).found)
        self.assertTrue(IntroSuggestion.objects.get(episode__number=1).found)

    def test_episodes_with_markers_or_single_episode_seasons_are_skipped(self):
        Episode.objects.filter(pk=self.episodes[0].pk).update(intro_start_seconds=5, intro_end_seconds=20)
        self.analyse()
        self.assertFalse(IntroSuggestion.objects.filter(episode=self.episodes[0]).exists())
        solo = Movie.objects.create(title='Một tập', slug='solo-season-1', kind='series')
        Episode.objects.create(movie=solo, number=1, title='Tập 1', status='ready', duration=60, source='originals/intro-9.mp4')
        self.assertNotIn(solo.pk, pending_movie_ids())

    def test_failed_audio_read_does_not_stop_the_season(self):
        def broken(path):
            raise subprocess.CalledProcessError(1, 'ffmpeg')
        self.assertEqual(suggest_for_movie(self.season.pk, levels=broken), 3)
        self.assertFalse(IntroSuggestion.objects.filter(start_seconds__isnull=False).exists())

    def test_studio_applies_edited_markers_and_rejects_invalid_ones(self):
        self.analyse()
        one, two, three = (IntroSuggestion.objects.get(episode__number=n) for n in (1, 2, 3))
        self.client.force_login(self.editor)
        page = self.client.get(self.url)
        self.assertContains(page, self.season.title)
        self.assertContains(page, f'name="start_{one.pk}"')
        self.assertContains(self.client.get(reverse('admin:video_center')), reverse('admin:intro_suggestions'))

        response = self.client.post(self.url, {
            'action': 'apply', 'selected': [one.pk, two.pk, three.pk],
            f'start_{one.pk}': '9', f'end_{one.pk}': '41',
            f'start_{two.pk}': two.start_seconds, f'end_{two.pk}': two.end_seconds,
            f'start_{three.pk}': '50', f'end_{three.pk}': '20',  # end before start
        })
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        first, second, third = (Episode.objects.get(pk=e.pk) for e in self.episodes)
        self.assertEqual((first.intro_start_seconds, first.intro_end_seconds), (9, 41))
        self.assertEqual((second.intro_start_seconds, second.intro_end_seconds), (two.start_seconds, two.end_seconds))
        self.assertIsNone(third.intro_start_seconds)
        self.assertFalse(IntroSuggestion.objects.filter(pk__in=[one.pk, two.pk]).exists())
        self.assertTrue(IntroSuggestion.objects.filter(pk=three.pk).exists())

    def test_dismiss_reanalyse_and_permissions(self):
        self.analyse()
        one = IntroSuggestion.objects.get(episode__number=1)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertNotContains(self.client.get(self.url), 'name="selected"')
        self.assertEqual(self.client.post(self.url, {'action': 'dismiss', 'selected': [one.pk]}).status_code, 403)

        self.client.force_login(self.editor)
        self.client.post(self.url, {'action': 'dismiss', 'selected': [one.pk]})
        one.refresh_from_db()
        self.assertTrue(one.dismissed)
        self.assertNotContains(self.client.get(self.url), f'name="start_{one.pk}"')
        self.assertEqual(pending_movie_ids(), [])

        self.client.post(self.url, {'action': 'reanalyse', 'movie': self.season.pk})
        self.assertFalse(IntroSuggestion.objects.exists())
        self.assertEqual(pending_movie_ids(), [self.season.pk])

    def test_stale_suggestion_cannot_be_applied(self):
        self.analyse()
        one = IntroSuggestion.objects.get(episode__number=1)
        Episode.objects.filter(pk=self.episodes[0].pk).update(asset_id=uuid4())
        self.client.force_login(self.editor)
        self.client.post(self.url, {'action': 'apply', 'selected': [one.pk], f'start_{one.pk}': '10', f'end_{one.pk}': '40'})
        self.assertIsNone(Episode.objects.get(pk=self.episodes[0].pk).intro_start_seconds)

    def test_worker_analyses_only_when_the_video_queue_is_idle(self):
        worker = VideoWorker(stdout=io.StringIO(), stderr=io.StringIO())
        Episode.objects.create(movie=self.season, number=4, title='Tập 4', status='pending', source='originals/intro-4.mp4')
        with patch('cinema.playback_retention.prune_playback_sessions', return_value=0), \
                patch('cinema.intro_detection.suggest_for_movie') as suggest:
            worker.housekeeping(None)
            suggest.assert_not_called()
            Episode.objects.filter(number=4, movie=self.season).update(status='ready')
            worker.housekeeping(None)
            suggest.assert_called_once_with(self.season.pk)
