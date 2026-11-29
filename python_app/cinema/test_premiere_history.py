"""Archived screenings stay discoverable without reopening their live stream."""
from datetime import timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth.models import Permission
from django.core.management import call_command, CommandError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .management.commands.seed_premiere_demo import LIVE_ID, HISTORY_ID
from .models import Episode, Movie, Premiere, User


class PremiereHistoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user('history-viewer', 'history-viewer@example.invalid')
        cls.host = User.objects.create_superuser('history-host', 'history-host@example.invalid', 'Preview-demo-2026!')
        cls.movie = Movie.objects.create(title='A public film', slug='history-public-film', published=True)
        cls.episode = Episode.objects.create(movie=cls.movie, title='A full episode', status='ready', duration=600, source='originals/demo.mp4')

    def setUp(self):
        self.now = timezone.now().replace(microsecond=0)

    def screening(self, title, *, at=None, **fields):
        return Premiere.objects.create(title=title, episode=self.episode,
                                       scheduled_at=at or self.now, created_by=self.host, **fields)

    def listing(self, **params):
        with patch('cinema.views.premieres.timezone.now', return_value=self.now):
            return self.client.get(reverse('premieres'), params)

    def test_active_and_history_separate_natural_completion_at_exact_boundary(self):
        active = self.screening('Still live', at=self.now - timedelta(seconds=599), status='live')
        ended = self.screening('Natural finish', at=self.now - timedelta(seconds=600), status='scheduled')
        scheduled = self.screening('Tomorrow', at=self.now + timedelta(days=1))
        response = self.listing()
        self.assertEqual([item['premiere'].pk for item in response.context['screenings']], [active.pk, scheduled.pk])
        self.assertEqual(response.context['screening_counts'], {'active': 2, 'history': 1, 'cancelled': 0})
        history = self.listing(view='history')
        self.assertEqual([item['premiere'].pk for item in history.context['screenings']], [ended.pk])
        self.assertEqual(history.context['screenings'][0]['state']['status'], 'ended')
        self.assertEqual(history.context['screenings'][0]['times']['end'], self.now)
        ended.refresh_from_db()
        self.assertEqual(ended.status, 'scheduled')  # Display does not mutate historical records.

    def test_manually_ended_history_is_sorted_by_actual_end_instead_of_natural_end(self):
        old_manual = self.screening('Stopped early', at=self.now - timedelta(minutes=5), status='ended',
                                    ended_at=self.now - timedelta(minutes=5) + timedelta(seconds=20))
        recent = self.screening('Recent finish', at=self.now - timedelta(minutes=11), status='live')
        page = self.listing(view='history')
        self.assertEqual([item['premiere'].pk for item in page.context['screenings']], [recent.pk, old_manual.pk])
        self.assertContains(page, '20 giây')

    def test_started_at_overrides_original_scheduled_date(self):
        changed = self.screening('Started later', at=self.now - timedelta(days=1),
                                 started_at=self.now - timedelta(seconds=18), status='live')
        active = self.listing()
        self.assertEqual(active.context['screenings'][0]['premiere'].pk, changed.pk)
        self.assertEqual(active.context['screenings'][0]['times']['start'], changed.started_at)
        self.assertFalse(self.listing(view='history').context['screenings'])

    def test_fractional_duration_uses_the_same_microsecond_boundary_as_playback(self):
        duration = 596.461667
        Episode.objects.filter(pk=self.episode.pk).update(duration=duration)
        ended = self.screening('Fractional finish', at=self.now - timedelta(seconds=duration))
        active = self.screening('One microsecond left', at=self.now - timedelta(seconds=duration) + timedelta(microseconds=1))
        self.assertEqual([item['premiere'].pk for item in self.listing(view='history').context['screenings']], [ended.pk])
        self.assertEqual([item['premiere'].pk for item in self.listing().context['screenings']], [active.pk])

    def test_cancelled_screenings_have_their_own_filter_and_never_enter_history(self):
        cancelled = self.screening('Called off', at=self.now - timedelta(days=1), status='cancelled', ended_at=self.now)
        self.assertNotContains(self.listing(), cancelled.title)
        self.assertNotContains(self.listing(view='history'), cancelled.title)
        self.assertContains(self.listing(view='cancelled'), cancelled.title)
        self.assertEqual(self.listing(view='cancelled').context['screenings'][0]['state']['ticket_url'], '')

    def test_private_or_unready_films_never_leak_to_any_listing(self):
        archived = self.screening('Hidden archive', at=self.now - timedelta(days=1))
        Movie.objects.filter(pk=self.movie.pk).update(published=False)
        self.assertNotContains(self.listing(view='history'), archived.title)
        Movie.objects.filter(pk=self.movie.pk).update(published=True)
        Episode.objects.filter(pk=self.episode.pk).update(status='processing')
        self.assertNotContains(self.listing(view='history'), archived.title)

    def test_history_keeps_pagination_and_uses_bounded_results(self):
        for index in range(20):
            self.screening(f'Archive {index}', at=self.now - timedelta(days=index + 1))
        first = self.listing(view='history')
        self.assertEqual(len(first.context['screenings']), 18)
        self.assertContains(first, '?view=history&amp;page=2')
        second = self.listing(view='history', page='2')
        self.assertEqual(len(second.context['screenings']), 2)
        self.assertEqual(self.listing(view='unknown').context['screening_view'], 'active')

    def test_ended_detail_links_independent_vod_without_issuing_premiere_ticket(self):
        ended = self.screening('Past screening', at=self.now - timedelta(days=1), audience='vip')
        self.client.force_login(self.viewer)
        response = self.client.get(reverse('premiere', args=[ended.pk]))
        self.assertEqual(response.context['premiere_state']['ticket_url'], '')
        self.assertTrue(response.context['screening_archive'])
        self.assertEqual(response.context['vod_url'], reverse('watch', args=[self.episode.pk]))
        state = self.client.get(reverse('premiere_state', args=[ended.pk])).json()
        self.assertFalse(state['can_watch'])
        self.assertEqual(state['messages'], [])
        self.assertEqual(state['ticket_url'], '')
        self.assertEqual(self.client.post(reverse('premiere_state', args=[ended.pk]), {'action': 'chat', 'content': 'hello'}).status_code, 403)
        Movie.objects.filter(pk=self.movie.pk).update(is_vip=True)
        denied = self.client.get(reverse('premiere', args=[ended.pk]))
        self.assertEqual(denied.context['vod_url'], '')


@override_settings(DEBUG=True, PUBLIC_ORIGIN='http://127.0.0.1:8000')
class PremiereDemoCommandTests(TestCase):
    def setUp(self):
        self.host = User.objects.create_superuser('demo-host', 'demo-host@example.invalid', 'Demo-command-2026!')
        self.viewer = User.objects.create_user('demo-viewer', 'demo-viewer@example.invalid')
        self.movie = Movie.objects.create(title='Real local fixture', slug='premiere-command-fixture', published=True)
        self.episode = Episode.objects.create(movie=self.movie, title='A fixture', status='ready', duration=600, source='originals/fixture.mp4')
        self.media = TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        root = Path(self.media.name)
        self.override = override_settings(PRIVATE_MEDIA_ROOT=root)
        self.override.enable()
        self.addCleanup(self.override.disable)
        source = Path(self.episode.source.path)
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b'fixture-source')
        asset = root / 'hls' / str(self.episode.asset_id)
        asset.mkdir(parents=True)
        (asset / 'q360.m3u8').write_text('#EXTM3U\n')

    def run_demo(self, **kwargs):
        call_command('seed_premiere_demo', host=self.host.username, stdout=StringIO(), **kwargs)

    def test_creates_live_and_historical_examples_once_without_granting_permissions_or_vip(self):
        self.run_demo(episode=self.episode.pk)
        live = Premiere.objects.get(pk=LIVE_ID)
        history = Premiere.objects.get(pk=HISTORY_ID)
        self.assertEqual(live.status, 'live')
        self.assertEqual(history.status, 'ended')
        self.assertTrue(live.title.startswith('Demo ·'))
        self.assertEqual(live.episode_id, self.episode.pk)
        before = (live.started_at, live.state_version, history.started_at)
        live.title = 'A renamed demo'
        live.save(update_fields=['title'])
        self.run_demo()
        live.refresh_from_db()
        history.refresh_from_db()
        self.assertEqual(Premiere.objects.count(), 2)
        self.assertEqual((live.started_at, live.state_version, history.started_at), before)
        self.assertEqual(live.title, 'A renamed demo')
        self.host.refresh_from_db()
        self.assertIsNone(self.host.vip_until)

    def test_restart_is_explicit_and_preserves_the_archived_example(self):
        self.run_demo()
        before = Premiere.objects.get(pk=LIVE_ID)
        history_time = Premiere.objects.get(pk=HISTORY_ID).started_at
        future = before.started_at + timedelta(hours=1)
        with patch('cinema.management.commands.seed_premiere_demo.timezone.now', return_value=future):
            self.run_demo(restart=True)
        after = Premiere.objects.get(pk=LIVE_ID)
        self.assertGreater(after.started_at, before.started_at)
        self.assertEqual(after.state_version, before.state_version + 1)
        self.assertEqual(Premiere.objects.get(pk=HISTORY_ID).started_at, history_time)

    def test_nonlocal_or_production_configuration_is_rejected(self):
        for config in ({'DEBUG': False}, {'PUBLIC_ORIGIN': 'https://cinema.example.com'}):
            with self.subTest(config=config), override_settings(**config), self.assertRaises(CommandError):
                self.run_demo()
        self.assertFalse(Premiere.objects.exists())

    def test_staff_without_broadcast_permission_or_missing_media_is_rejected(self):
        with self.assertRaises(CommandError):
            call_command('seed_premiere_demo', host=self.viewer.username, stdout=StringIO())
        self.viewer.is_staff = True
        self.viewer.save(update_fields=['is_staff'])
        with self.assertRaises(CommandError):
            call_command('seed_premiere_demo', host=self.viewer.username, stdout=StringIO())
        self.viewer.user_permissions.add(Permission.objects.get(codename='manage_premieres'))
        call_command('seed_premiere_demo', host=self.viewer.username, stdout=StringIO())
        Premiere.objects.all().delete()
        Path(self.episode.source.path).unlink()
        with self.assertRaisesMessage(CommandError, 'Chưa có tập công khai'):
            self.run_demo()
        self.assertFalse(Premiere.objects.exists())
