"""Membership limits change the shelf length, never stored history or saved films."""
from datetime import timedelta

from django.contrib.auth.models import AnonymousUser
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Episode, History, Movie, User, Watchlist
from .queries import continue_cards


class ContinueMembershipLimitTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        now = timezone.now()
        cls.free = User.objects.create_user('continue-free', 'continue-free@example.test')
        cls.vip = User.objects.create_user('continue-vip', 'continue-vip@example.test', vip_until=now + timedelta(days=1))
        cls.expired = User.objects.create_user('continue-expired', 'continue-expired@example.test', vip_until=now - timedelta(days=1))
        cls.staff = User.objects.create_user('continue-staff', 'continue-staff@example.test', is_staff=True)
        cls.other = User.objects.create_user('continue-other', 'continue-other@example.test')
        cls.episodes = []
        for number in range(8):
            movie = Movie.objects.create(title=f'Continue film {number}', slug=f'continue-limit-{number}', published=True)
            cls.episodes.append(Episode.objects.create(movie=movie, title='Full film', status='ready', duration=600))
        for viewer in (cls.free, cls.vip, cls.expired, cls.staff):
            for number, episode in enumerate(cls.episodes):
                item = History.objects.create(user=viewer, episode=episode, position=60 + number)
                History.objects.filter(pk=item.pk).update(updated_at=now - timedelta(hours=1) + timedelta(minutes=number))
                Watchlist.objects.create(user=viewer, movie=episode.movie)

    def shelf_ids(self, viewer, route):
        self.client.force_login(viewer)
        response = self.client.get(reverse(route))
        self.assertEqual(response.status_code, 200)
        return [item.episode_id for item in response.context['continue_watching']]

    def test_free_sees_one_latest_film_on_home_and_library_without_losing_data(self):
        before = list(History.objects.filter(user=self.free).values_list('pk', 'position', 'updated_at'))
        for route in ('catalog', 'library'):
            with self.subTest(route=route):
                self.assertEqual(self.shelf_ids(self.free, route), [self.episodes[-1].pk])
        self.assertEqual(list(History.objects.filter(user=self.free).values_list('pk', 'position', 'updated_at')), before)
        library = self.client.get(reverse('library'))
        self.assertEqual(library.context['saved_count'], 8)
        self.assertEqual(library.context['library_page'].paginator.count, 8)
        self.assertEqual(Watchlist.objects.filter(user=self.free).count(), 8)

    def test_vip_sees_six_latest_distinct_films_on_both_surfaces(self):
        expected = [episode.pk for episode in reversed(self.episodes[-6:])]
        for route in ('catalog', 'library'):
            with self.subTest(route=route):
                self.assertEqual(self.shelf_ids(self.vip, route), expected)
        self.assertEqual(History.objects.filter(user=self.vip).count(), 8)
        self.assertEqual(Watchlist.objects.filter(user=self.vip).count(), 8)

    def test_expired_vip_returns_to_one_while_staff_has_six(self):
        for route in ('catalog', 'library'):
            with self.subTest(route=route):
                self.assertEqual(self.shelf_ids(self.expired, route), [self.episodes[-1].pk])
                self.assertEqual(len(self.shelf_ids(self.staff, route)), 6)

    def test_resuming_an_older_film_moves_it_to_the_front(self):
        oldest = self.episodes[0]
        History.objects.filter(user__in=(self.free, self.vip), episode=oldest).update(updated_at=timezone.now())
        self.assertEqual(self.shelf_ids(self.free, 'library'), [oldest.pk])
        self.assertEqual(self.shelf_ids(self.vip, 'catalog'),
                         [oldest.pk, *[episode.pk for episode in reversed(self.episodes[-5:])]])

    def test_shared_query_cannot_exceed_the_membership_cap(self):
        self.assertEqual(len(continue_cards(self.free, 100)), 1)
        self.assertEqual(len(continue_cards(self.vip, 100)), 6)
        self.assertEqual(len(continue_cards(self.vip, 3)), 3)
        self.assertEqual(continue_cards(AnonymousUser()), [])
        self.vip.is_active = False
        self.assertEqual(continue_cards(self.vip), [])

    def test_newer_episodes_of_one_series_take_only_one_slot(self):
        movie = self.episodes[-1].movie
        movie.kind = 'series'
        movie.save(update_fields=['kind'])
        later = Episode.objects.create(movie=movie, number=2, title='Later episode', status='ready', duration=600)
        History.objects.create(user=self.vip, episode=later, position=90)
        finished = Episode.objects.create(movie=movie, number=3, title='Finished episode', status='ready', duration=600)
        History.objects.create(user=self.vip, episode=finished, position=600)
        expected = [later.pk, *[episode.pk for episode in reversed(self.episodes[-6:-1])]]
        for route in ('catalog', 'library'):
            with self.subTest(route=route):
                self.assertEqual(self.shelf_ids(self.vip, route), expected)

    def test_ineligible_or_other_viewers_history_never_displaces_recent_films(self):
        for number, (published, status, position) in enumerate((
            (False, 'ready', 90), (True, 'planned', 90), (True, 'ready', 600), (True, 'ready', 0),
        )):
            movie = Movie.objects.create(title=f'Ineligible {number}', slug=f'continue-ineligible-{number}', published=published)
            episode = Episode.objects.create(movie=movie, title='Episode', status=status, duration=600)
            History.objects.create(user=self.vip, episode=episode, position=position)
        other_movie = Movie.objects.create(title='Another viewer film', slug='continue-other-only', published=True)
        other_episode = Episode.objects.create(movie=other_movie, title='Episode', status='ready', duration=600)
        History.objects.create(user=self.other, episode=other_episode, position=90)
        expected = [episode.pk for episode in reversed(self.episodes[-6:])]
        self.assertEqual(self.shelf_ids(self.vip, 'library'), expected)

    def test_premium_access_is_checked_before_selecting_the_latest_free_film(self):
        latest = self.episodes[-1]
        latest.movie.is_vip = True
        latest.movie.save(update_fields=['is_vip'])
        self.assertEqual(self.shelf_ids(self.free, 'library'), [self.episodes[-2].pk])
        self.assertEqual(self.shelf_ids(self.expired, 'catalog'), [self.episodes[-2].pk])
        self.assertEqual(self.shelf_ids(self.vip, 'library')[0], latest.pk)
