from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .engagement_models import MovieFollow, ViewerNotification
from .models import Episode, History, Movie, User
from .series import show_seasons


class SeriesJourneyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user('series-journey', 'series-journey@example.test')
        cls.vip = User.objects.create_user('series-vip', 'series-vip@example.test', vip_until=timezone.now() + timedelta(days=1))
        cls.first = cls.create_season(1)
        cls.second = cls.create_season(2)
        cls.third = cls.create_season(3, published=False)
        cls.feature = Movie.objects.create(
            title='Phineas and Ferb: The Movie', slug='phineas-ferb-candace-against-the-universe', published=True,
        )
        cls.final_episode = Episode.objects.create(movie=cls.first, number=2, title='Season finale', status='ready', duration=600)
        cls.next_episode = Episode.objects.create(movie=cls.second, number=1, title='Season premiere', status='ready', duration=600)
        cls.planned_episode = Episode.objects.create(movie=cls.second, number=2, title='Coming soon', status='planned', duration=600)

    @classmethod
    def create_season(cls, number, **options):
        return Movie.objects.create(**{
            'slug': f'phineas-and-ferb-season-{number}', 'title': f'Phineas and Ferb — Mùa {number}',
            'kind': 'series', 'published': True, **options,
        })

    def setUp(self):
        self.client.force_login(self.viewer)

    def detail(self, season):
        return self.client.get(reverse('movie', args=[season.slug]))

    def watch(self, episode=None):
        return self.client.get(reverse('watch', args=[(episode or self.final_episode).pk]))

    def follow(self, season, action='follow'):
        return self.client.post(reverse('movie_follow', args=[season.slug]), {'action': action})

    def test_picker_uses_existing_urls_and_shows_only_public_seasons(self):
        response = self.detail(self.first)
        self.assertContains(response, '<h1>Phineas and Ferb</h1>', html=True)
        self.assertContains(response, reverse('movie', args=[self.second.slug]) + '#episodes')
        self.assertNotContains(response, self.third.slug)
        self.assertNotContains(response, self.feature.slug)
        other = self.detail(self.second)
        self.assertEqual(other.context['current_season'].number, 2)
        self.assertContains(other, self.next_episode.title)
        self.assertNotContains(other, self.final_episode.title)

    def test_true_seasons_are_separate_from_spinoffs_and_collection_short_films(self):
        long_running = Movie.objects.create(slug='tom-and-jerry-show-2014-season-1', kind='series', published=True)
        second = Movie.objects.create(slug='tom-and-jerry-show-2014-season-2', kind='series', published=True)
        Movie.objects.create(slug='tom-and-jerry-tales-season-2', kind='series', published=True)
        Movie.objects.create(slug='tom-and-jerry-classic-shorts', kind='series', published=True)
        Movie.objects.create(slug='tom-and-jerry-show-2014-season-3', kind='movie', published=True)
        self.assertEqual([season.movie for season in show_seasons(long_running)], [long_running, second])

    def test_resumes_latest_season_and_advances_when_the_previous_season_is_complete(self):
        older = Episode.objects.create(movie=self.first, number=1, title='Episode 1', status='ready', duration=600)
        History.objects.create(user=self.viewer, episode=older, position=120)
        History.objects.create(user=self.viewer, episode=self.final_episode, position=600)
        response = self.detail(self.first)
        self.assertIsNone(response.context['resume_episode'])
        self.assertEqual(response.context['upcoming_episode'], self.next_episode)
        self.assertContains(response, reverse('watch', args=[self.next_episode.pk]) + '?play=1')
        history = History.objects.create(user=self.viewer, episode=self.next_episode, position=40)
        response = self.detail(self.first)
        self.assertIsNone(response.context['upcoming_episode'])
        self.assertEqual(response.context['resume_episode'], self.next_episode)
        self.assertEqual(self.watch(self.next_episode).context['position'], history.position)

    def test_watch_autoplay_stops_at_unavailable_or_locked_season(self):
        playing = self.watch()
        self.assertEqual(playing.context['next_episode'], self.next_episode)
        self.assertContains(playing, 'data-autoplay-next')
        self.assertContains(playing, 'Mùa 2 · Tập 1')

        Episode.objects.filter(pk=self.next_episode.pk).update(status='planned')
        Episode.objects.filter(pk=self.planned_episode.pk).update(status='ready')
        self.assertIsNone(self.watch().context['next_episode'])
        Episode.objects.filter(pk=self.next_episode.pk).update(status='ready')

        Movie.objects.filter(pk=self.second.pk).update(is_vip=True)
        self.assertNotContains(self.watch(), 'data-next-episode')
        self.assertEqual(self.watch(self.next_episode).status_code, 403)
        History.objects.create(user=self.viewer, episode=self.next_episode, position=350)
        self.assertIsNone(self.detail(self.first).context['resume_episode'])
        self.client.force_login(self.vip)
        self.assertEqual(self.watch().context['next_episode'], self.next_episode)

        Movie.objects.filter(pk=self.second.pk).update(published=False)
        Movie.objects.filter(pk=self.third.pk).update(published=True)
        Episode.objects.create(movie=self.third, title='Later season', duration=600, status='ready')
        self.assertIsNone(self.watch().context['next_episode'])

    def test_watch_uses_later_episode_in_current_season_before_crossing_seasons(self):
        trailing = Episode.objects.create(movie=self.first, number=3, title='Not released', status='planned', duration=600)
        self.assertIsNone(self.watch().context['next_episode'])
        Episode.objects.filter(pk=trailing.pk).update(status='ready')
        response = self.watch()
        self.assertEqual(response.context['next_episode'], trailing)
        self.assertIsNone(response.context['next_season'])

    def test_follow_is_visible_across_seasons_and_new_episodes_notify_once(self):
        self.assertEqual(self.follow(self.second).status_code, 302)
        self.assertTrue(self.detail(self.first).context['movie_following'])
        inbox = reverse('notifications')
        summary = reverse('notification_summary')
        follows = self.client.get(inbox + '?view=following').context['follows']
        self.assertEqual([(follow.movie, follow.title) for follow in follows], [(self.first, 'Phineas and Ferb')])
        self.assertEqual(self.client.get(summary).json()['unread'], 0)

        Episode.objects.filter(pk=self.planned_episode.pk).update(status='ready')
        for _ in range(2):
            self.assertEqual(self.client.get(summary).json()['unread'], 1)
        self.assertEqual(ViewerNotification.objects.get(user=self.viewer).episode_id, self.planned_episode.pk)

        fourth = self.create_season(4)
        future = Episode.objects.create(movie=fourth, title='New season', status='ready', duration=600)
        self.assertEqual(self.client.get(summary).json()['unread'], 2)
        self.assertTrue(ViewerNotification.objects.filter(user=self.viewer, episode=future).exists())
        self.assertEqual(self.follow(self.first, action='unfollow').status_code, 302)
        self.assertFalse(MovieFollow.objects.filter(user=self.viewer).exists())
        self.assertFalse(self.detail(fourth).context['movie_following'])
        other = Client()
        other.force_login(self.vip)
        self.assertEqual(other.get(summary).json()['unread'], 0)

    def test_legacy_follows_keep_their_baseline_and_adopt_existing_other_seasons(self):
        MovieFollow.objects.create(user=self.viewer, movie=self.first, initial_episode_ids=[self.final_episode.pk])
        self.assertTrue(self.detail(self.second).context['movie_following'])
        summary = reverse('notification_summary')
        self.assertEqual(self.client.get(summary).json()['unread'], 0)
        Episode.objects.filter(pk=self.planned_episode.pk).update(status='ready')
        self.assertEqual(self.client.get(summary).json()['unread'], 1)
