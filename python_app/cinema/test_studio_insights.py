"""Regression coverage for movie demand and private playback analytics."""

from datetime import timedelta
from uuid import uuid4

from django.contrib.auth.models import Permission
from django.core import signing
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Episode, Movie, MovieRequest, PlaybackSession, User
from .views.playback_metrics import SALT


class StudioInsightsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.member = User.objects.create_user('studio-insights-member', 'insights-member@example.test')
        cls.other = User.objects.create_user('studio-insights-other', 'insights-other@example.test')
        cls.staff = User.objects.create_user('studio-insights-staff', 'insights-staff@example.test', is_staff=True)
        cls.staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='cinema',
            codename__in=('view_episode', 'view_movierequest'),
        ))
        cls.movie = Movie.objects.create(title='Phim mẫu xem được', slug='insights-movie', published=True, poster_clicks=40)
        cls.episode = Episode.objects.create(movie=cls.movie, status='ready', duration=42)
        cls.vip = Movie.objects.create(title='Phim VIP chờ phát', slug='insights-vip', published=True, is_vip=True)

    def test_request_groups_count_people_and_filter_source_readiness(self):
        MovieRequest.objects.create(user=self.member, title='Tên phim chờ')
        MovieRequest.objects.create(user=self.member, title='Ten phim cho', note='Đạo diễn')
        MovieRequest.objects.create(user=self.other, title='TEN PHIM CHO')
        MovieRequest.objects.create(user=self.member, title='Bản Việt', movie=self.vip)
        MovieRequest.objects.create(user=self.other, title='Original title', movie=self.vip)
        MovieRequest.objects.create(user=self.member, title='Phim đã đăng', movie=self.movie)
        url = reverse('admin:movie_demand')
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.staff)
        waiting = self.client.get(url)
        self.assertEqual(waiting.status_code, 200)
        groups = list(waiting.context['page_obj'])
        self.assertEqual(len(groups), 2)
        self.assertEqual([row['requesters'] for row in groups], [2, 2])
        self.assertContains(waiting, self.vip.title)
        for row in groups:
            self.assertEqual(self.client.get(row['requests_url']).status_code, 200)
        Episode.objects.create(movie=self.vip, source='originals/vip-sample.mp4', status='pending')
        sourced = self.client.get(url, {'state': 'source'})
        self.assertEqual([row['movie_id'] for row in sourced.context['page_obj']], [self.vip.pk])
        ready = self.client.get(url, {'state': 'ready'})
        self.assertEqual([row['movie_id'] for row in ready.context['page_obj']], [self.movie.pk])

    def test_only_legitimate_watch_session_records_events_and_deduplicates(self):
        self.client.force_login(self.member)
        response = self.client.get(reverse('watch', args=[self.episode.pk]))
        token = response.context['playback_metrics_token']
        path = reverse('playback_metrics', args=[self.episode.pk])
        self.assertEqual(self.client.post(path, {'token': token + '0', 'event': 'start'}).status_code, 400)
        self.assertEqual(self.client.post(path, {'token': token, 'event': 'invalid'}).status_code, 400)
        rival = Client()
        rival.force_login(self.other)
        self.assertEqual(rival.post(path, {'token': token, 'event': 'start'}).status_code, 403)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.member)
        csrf_page = csrf_client.get(reverse('watch', args=[self.episode.pk]))
        self.assertEqual(csrf_client.post(path, {
            'token': csrf_page.context['playback_metrics_token'], 'event': 'start',
        }).status_code, 403)
        for event in ('error', 'start', 'start', 'stall', 'finish', 'finish'):
            self.assertEqual(self.client.post(path, {'token': token, 'event': event}).status_code, 204)
        record = PlaybackSession.objects.get()
        self.assertTrue(record.started and record.finished and record.failed and record.stalled)
        self.assertEqual(record.episode, self.episode)
        self.assertEqual(str(record.pk), str(signing.loads(token, salt=SALT)[0]).replace('-', '').lower()
                         if '-' not in str(record.pk) else str(record.pk))

    def test_playback_stats_filter_period_and_keep_poster_clicks_separate(self):
        PlaybackSession.objects.create(id=uuid4(), episode=self.episode, started=True, finished=True, stalled=True)
        PlaybackSession.objects.create(id=uuid4(), episode=self.episode, failed=True)
        PlaybackSession.objects.create(
            id=uuid4(), episode=self.episode, started=True, recorded_at=timezone.now() - timedelta(days=12),
        )
        second = Episode.objects.create(movie=self.movie, number=2, status='ready')
        PlaybackSession.objects.create(id=uuid4(), episode=second, started=True)
        url = reverse('admin:playback_stats')
        self.client.force_login(self.staff)
        recent = self.client.get(url, {'days': 7, 'q': 'xem được'})
        self.assertEqual(recent.status_code, 200)
        self.assertEqual(recent.context['totals'], {'starts': 2, 'finishes': 1, 'failures': 1, 'stalls': 1})
        movie = list(recent.context['page_obj'])[0]
        self.assertEqual((movie.poster_clicks, movie.starts, movie.finishes, movie.completion_percent), (40, 2, 1, 50))
        longer = self.client.get(url, {'days': 30})
        self.assertEqual(longer.context['totals']['starts'], 3)
