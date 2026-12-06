"""Viewers can ask to hear about films that cannot be played yet."""

from django.contrib.auth.models import Permission
from django.test import Client, TestCase
from django.urls import reverse

from .engagement import sync_notifications
from .engagement_models import MovieFollow
from .models import Episode, Movie, MovieRequest, User, ViewerNotification


class MovieNotifyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user('notify-viewer', 'notify-viewer@example.test')
        cls.other = User.objects.create_user('notify-other', 'notify-other@example.test')
        cls.staff = User.objects.create_user('notify-staff', 'notify-staff@example.test', is_staff=True)
        cls.staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='cinema', codename__in=('view_movierequest', 'change_episode'),
        ))
        cls.movie = Movie.objects.create(title='Phim chờ bản xem', slug='notify-waiting', published=True)
        cls.episode = Episode.objects.create(movie=cls.movie, number=1, title='Bản đầy đủ', status='planned')
        cls.series = Movie.objects.create(title='Phim bộ chờ tập', slug='notify-series', kind='series', published=True)
        cls.url = reverse('movie_notify', args=[cls.movie.slug])

    def test_detail_page_offers_notify_instead_of_disabled_button(self):
        page = self.client.get(reverse('movie', args=[self.movie.slug]))
        self.assertNotContains(page, 'btn secondary disabled')
        self.assertContains(page, f'{reverse("login")}?next={reverse("movie", args=[self.movie.slug])}')
        self.assertContains(page, 'Báo tôi khi có phim')

        self.client.force_login(self.viewer)
        page = self.client.get(reverse('movie', args=[self.movie.slug]))
        self.assertContains(page, f'action="{self.url}"')
        self.assertContains(page, 'value="notify"')
        self.assertFalse(page.context['movie_notify_pending'])

        series_page = self.client.get(reverse('movie', args=[self.series.slug]))
        self.assertNotContains(series_page, 'movie_notify')
        self.assertNotContains(series_page, reverse('movie_notify', args=[self.series.slug]))

    def test_notify_links_one_request_and_delivers_when_ready(self):
        self.client.force_login(self.viewer)
        self.assertRedirects(self.client.post(self.url, {'action': 'notify'}), reverse('movie', args=[self.movie.slug]))
        self.client.post(self.url, {'action': 'notify'})
        entry = MovieRequest.objects.get(user=self.viewer)
        self.assertEqual(entry.movie, self.movie)
        self.assertEqual(entry.title, self.movie.title)
        self.assertEqual(entry.status, MovieRequest.Status.PREPARING)

        page = self.client.get(reverse('movie', args=[self.movie.slug]))
        self.assertTrue(page.context['movie_notify_pending'])
        self.assertContains(page, 'value="cancel"')
        following = self.client.get(reverse('notifications'), {'view': 'following'})
        self.assertEqual(following.context['awaited_movies'], [self.movie])

        sync_notifications(self.viewer)
        self.assertFalse(ViewerNotification.objects.exists())
        Episode.objects.filter(pk=self.episode.pk).update(status='ready')
        sync_notifications(self.viewer)
        notice = ViewerNotification.objects.get(user=self.viewer)
        self.assertEqual(notice.kind, ViewerNotification.Kind.MOVIE_AVAILABLE)
        self.assertEqual(notice.movie_request, entry)
        self.assertEqual(self.client.get(reverse('notifications', ), {'view': 'following'}).context['awaited_movies'], [])

    def test_cancel_removes_the_wait_and_returns_to_following(self):
        self.client.force_login(self.viewer)
        self.client.post(self.url, {'action': 'notify'})
        response = self.client.post(self.url, {'action': 'cancel', 'return_to': 'following'})
        self.assertRedirects(response, reverse('notifications') + '?view=following')
        self.assertFalse(MovieRequest.objects.exists())

    def test_ready_films_series_and_bad_input_are_rejected(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(self.url, {'action': 'subscribe'}).status_code, 400)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        series_url = reverse('movie_notify', args=[self.series.slug])
        self.assertEqual(self.client.post(series_url, {'action': 'notify'}).status_code, 404)
        Episode.objects.filter(pk=self.episode.pk).update(status='ready')
        self.client.post(self.url, {'action': 'notify'})
        self.assertFalse(MovieRequest.objects.exists())

        anonymous = Client()
        response = anonymous.post(self.url, {'action': 'notify'})
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('login'), response['Location'])

    def test_studio_counts_notify_requests_and_followed_empty_series(self):
        for user in (self.viewer, self.other):
            self.client.force_login(user)
            self.client.post(self.url, {'action': 'notify'})
        MovieFollow.objects.create(user=self.viewer, movie=self.series)

        self.client.force_login(self.staff)
        page = self.client.get(reverse('admin:movie_demand'))
        self.assertEqual(page.status_code, 200)
        rows = list(page.context['page_obj'])
        self.assertEqual([(row['movie_id'], row['requesters']) for row in rows], [(self.movie.pk, 2)])
        followed = list(page.context['followed_waiting'])
        self.assertEqual([(movie.pk, movie.followers) for movie in followed], [(self.series.pk, 1)])
        self.assertContains(page, 'Phim bộ được theo dõi nhưng chưa có tập')

        Episode.objects.create(movie=self.series, number=1, title='Tập 1', status='ready')
        page = self.client.get(reverse('admin:movie_demand'))
        self.assertEqual(list(page.context['followed_waiting']), [])
