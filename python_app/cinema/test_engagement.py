from datetime import timedelta
from unittest.mock import patch

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .engagement_models import MovieFollow, PremiereReminder, ViewerNotification
from .models import Episode, Movie, Premiere, User


class ViewerEngagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user('engagement-viewer', 'viewer@example.test')
        cls.other = User.objects.create_user('engagement-other', 'other@example.test')
        cls.series = Movie.objects.create(
            slug='engagement-series', title='Tên phim giữ nguyên',
            description='Original content', published=True, kind='series',
        )
        cls.ready = Episode.objects.create(
            movie=cls.series, number=3, title='Already available', status='ready', duration=600,
        )
        cls.planned = Episode.objects.create(
            movie=cls.series, number=2, title='Newly available', status='planned', duration=600,
        )

    def setUp(self):
        self.client.force_login(self.viewer)
        self.follow_url = reverse('movie_follow', args=[self.series.slug])
        self.summary_url = reverse('notification_summary')
        self.inbox_url = reverse('notifications')

    def screening(self, **changes):
        defaults = {
            'title': 'Buổi chiếu thử', 'episode': self.ready, 'scheduled_at': timezone.now() + timedelta(minutes=25),
        }
        return Premiere.objects.create(**{**defaults, **changes})

    def unread(self, now=None):
        if now is None:
            response = self.client.get(self.summary_url)
        else:
            with patch('cinema.engagement.timezone.now', return_value=now):
                response = self.client.get(self.summary_url)
        self.assertEqual(response.status_code, 200)
        return response.json()['unread']

    def test_follow_only_alerts_episodes_that_become_ready_after_subscribing(self):
        response = self.client.post(self.follow_url, {'action': 'follow'})
        self.assertRedirects(response, reverse('movie', args=[self.series.slug]), fetch_redirect_response=False)
        self.assertEqual(self.unread(), 0)

        # The video worker updates readiness via the queryset, not model.save.
        Episode.objects.filter(pk=self.planned.pk).update(status='ready')
        self.assertEqual(self.unread(), 1)
        self.assertEqual(self.unread(), 1)
        alert = ViewerNotification.objects.get(user=self.viewer)
        self.assertEqual(alert.episode_id, self.planned.pk)
        self.assertContains(self.client.get(self.inbox_url), self.series.title)
        self.assertContains(self.client.get(self.inbox_url + '?view=following'), self.series.title)

        self.client.post(reverse('notification_read'), {'notification': alert.pk})
        self.assertEqual(self.unread(), 0)
        self.client.post(self.follow_url, {'action': 'unfollow'})
        Episode.objects.create(movie=self.series, number=4, title='After unfollowing', status='ready', duration=600)
        self.assertEqual(self.unread(), 0)
        self.assertFalse(MovieFollow.objects.filter(user=self.viewer).exists())

    def test_reading_and_episode_visibility_are_scoped_to_account_and_publication(self):
        self.client.post(self.follow_url, {'action': 'follow'})
        Episode.objects.filter(pk=self.planned.pk).update(status='ready')
        self.assertEqual(self.unread(), 1)
        alert = ViewerNotification.objects.get(user=self.viewer)
        self.client.force_login(self.other)
        self.client.post(reverse('notification_read'), {'notification': alert.pk})
        alert.refresh_from_db()
        self.assertIsNone(alert.read_at)
        self.assertEqual(self.unread(), 0)
        self.assertNotContains(self.client.get(self.inbox_url), self.series.title)

        self.client.force_login(self.viewer)
        Movie.objects.filter(pk=self.series.pk).update(published=False)
        self.assertEqual(self.unread(), 0)
        self.assertNotContains(self.client.get(self.inbox_url), self.series.title)

    def test_reminder_triggers_once_at_each_stage(self):
        screening = self.screening()
        reminder_url = reverse('premiere_reminder', args=[screening.pk])
        self.assertContains(self.client.get(reverse('premiere', args=[screening.pk])), 'Nhắc tôi')
        self.client.post(reminder_url, {'action': 'remind'})
        self.assertContains(self.client.get(reverse('premieres')), 'Đã bật nhắc')
        self.assertEqual(self.unread(), 0)
        self.assertEqual(self.unread(screening.scheduled_at - timedelta(minutes=15)), 1)
        self.assertEqual(self.unread(screening.scheduled_at - timedelta(minutes=1)), 1)
        self.assertEqual(self.unread(screening.scheduled_at), 2)
        self.assertEqual(self.unread(screening.scheduled_at + timedelta(seconds=30)), 2)
        self.assertEqual(set(ViewerNotification.objects.values_list('kind', flat=True)), {
            ViewerNotification.Kind.PREMIERE_SOON, ViewerNotification.Kind.PREMIERE_STARTED,
        })
        self.client.post(reverse('notification_read'), {'notification': 'all'})
        self.assertEqual(self.unread(screening.scheduled_at + timedelta(seconds=31)), 0)

    def test_early_start_is_in_inbox_even_if_viewer_returns_after_screening(self):
        screening = self.screening()
        self.client.post(reverse('premiere_reminder', args=[screening.pk]), {'action': 'remind'})
        early_start = timezone.now() + timedelta(seconds=5)
        Premiere.objects.filter(pk=screening.pk).update(started_at=early_start, status=Premiere.Status.LIVE)
        self.assertEqual(self.unread(early_start + timedelta(minutes=12)), 1)
        alert = ViewerNotification.objects.get(user=self.viewer)
        self.assertEqual(alert.kind, ViewerNotification.Kind.PREMIERE_STARTED)
        self.assertEqual(alert.scheduled_for, early_start)

    def test_moved_screening_replaces_stale_early_alert_and_cancellation_hides_it(self):
        screening = self.screening()
        self.client.post(reverse('premiere_reminder', args=[screening.pk]), {'action': 'remind'})
        self.assertEqual(self.unread(screening.scheduled_at - timedelta(minutes=10)), 1)

        changed_start = screening.scheduled_at + timedelta(hours=1)
        Premiere.objects.filter(pk=screening.pk).update(scheduled_at=changed_start)
        self.assertEqual(self.unread(screening.scheduled_at), 0)
        self.assertEqual(self.unread(changed_start - timedelta(minutes=10)), 1)
        Premiere.objects.filter(pk=screening.pk).update(status=Premiere.Status.CANCELLED)
        self.assertEqual(self.unread(changed_start), 0)

    def test_free_viewer_follows_public_vip_series_without_gaining_playback_access(self):
        Movie.objects.filter(pk=self.series.pk).update(is_vip=True)
        self.client.post(self.follow_url, {'action': 'follow'})
        Episode.objects.filter(pk=self.planned.pk).update(status='ready')
        self.assertEqual(self.unread(), 1)
        episode_list = reverse('movie', args=[self.series.slug]) + '#episodes'
        self.assertContains(self.client.get(self.inbox_url), f'href="{episode_list}"')
        self.assertEqual(self.client.get(reverse('watch', args=[self.planned.pk])).status_code, 403)

    def test_vip_reminders_respect_access_and_subscriptions_require_post_with_csrf(self):
        screening = self.screening(audience=Premiere.Audience.VIP)
        remind_url = reverse('premiere_reminder', args=[screening.pk])
        self.assertEqual(self.client.post(remind_url, {'action': 'remind'}).status_code, 403)
        self.assertFalse(PremiereReminder.objects.exists())
        self.assertEqual(self.client.get(self.follow_url).status_code, 405)
        self.assertEqual(self.client.get(remind_url).status_code, 405)

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.viewer)
        self.assertEqual(csrf_client.post(self.follow_url, {'action': 'follow'}).status_code, 403)
        self.assertFalse(MovieFollow.objects.exists())
