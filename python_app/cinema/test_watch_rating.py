"""Viewers can rate a film from the watch page without leaving the player."""

from django.test import TestCase
from django.urls import reverse

from .models import Comment, Episode, Movie, Rating, User


class WatchRatingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user('watch-rating-viewer', 'watch-rating-viewer@example.test')
        cls.other = User.objects.create_user('watch-rating-other', 'watch-rating-other@example.test')
        cls.third = User.objects.create_user('watch-rating-third', 'watch-rating-third@example.test')
        cls.movie = Movie.objects.create(title='Phim chấm điểm', slug='watch-rating-film', published=True)
        cls.episode = Episode.objects.create(movie=cls.movie, number=1, title='Bản đầy đủ', status='ready', duration=600)
        cls.watch_url = reverse('watch', args=[cls.episode.pk])
        cls.rate_url = reverse('rate', args=[cls.movie.pk])

    def setUp(self):
        self.client.force_login(self.viewer)

    def test_watch_page_offers_stars_that_return_to_the_player(self):
        page = self.client.get(self.watch_url)
        self.assertContains(page, f'action="{self.rate_url}"')
        self.assertContains(page, 'data-current-score=""')
        self.assertContains(page, f'name="next" value="{self.watch_url}"')
        self.assertContains(page, 'class="movie-rating-star"', count=5)
        self.assertContains(page, '<span data-rating-empty>Chưa có ai chấm phim này</span>')
        self.assertContains(page, '<b data-rating-filled hidden>')
        self.assertContains(page, 'movie-rating.css')

    def test_watch_page_shows_the_viewers_stars_the_average_and_public_comment_count(self):
        Rating.objects.create(user=self.viewer, movie=self.movie, score=3)
        Rating.objects.create(user=self.other, movie=self.movie, score=5)
        Comment.objects.create(user=self.other, movie=self.movie, content='Phim hay.')
        Comment.objects.create(user=self.third, movie=self.movie, content='Đã bị ẩn.', moderation_status=Comment.Status.HIDDEN)

        page = self.client.get(self.watch_url)
        self.assertContains(page, 'data-current-score="3"')
        self.assertContains(page, 'class="movie-rating-star is-filled"', count=3)
        self.assertContains(page, '<span data-rating-empty hidden>')
        # Vietnamese decimal comma, as on the film page.
        self.assertContains(page, '<span data-rating-average>4,0</span>/5')
        self.assertContains(page, '<span data-rating-count>2</span> lượt chấm trên Lumière')
        self.assertContains(page, '<a href="#discussion">Bình luận (1)</a>')

    def test_saving_in_place_returns_the_new_average_for_the_summary(self):
        Rating.objects.create(user=self.other, movie=self.movie, score=5)
        response = self.client.post(self.rate_url, {'score': 2}, HTTP_ACCEPT='application/json')
        self.assertEqual(response.json(), {'score': 2, 'average': 3.5, 'count': 2})
        response = self.client.post(self.rate_url, {'score': 3}, HTTP_ACCEPT='application/json')
        self.assertEqual(response.json(), {'score': 3, 'average': 4.0, 'count': 2})

    def test_rating_without_javascript_returns_to_the_watch_page(self):
        response = self.client.post(self.rate_url, {'score': 4, 'next': self.watch_url})
        self.assertRedirects(response, self.watch_url, fetch_redirect_response=False)
        self.assertEqual(Rating.objects.get(user=self.viewer, movie=self.movie).score, 4)
        self.assertContains(self.client.get(self.watch_url), 'data-current-score="4"')

        invalid = self.client.post(self.rate_url, {'score': 9, 'next': self.watch_url})
        self.assertRedirects(invalid, self.watch_url, fetch_redirect_response=False)
        self.assertEqual(Rating.objects.get(user=self.viewer, movie=self.movie).score, 4)

    def test_rating_never_redirects_off_site(self):
        movie_url = reverse('movie', args=[self.movie.slug])
        for destination in ('https://evil.example/', '//evil.example/watch/', '/\\evil.example/', 'javascript:alert(1)', ''):
            with self.subTest(destination=destination):
                response = self.client.post(self.rate_url, {'score': 2, 'next': destination})
                self.assertRedirects(response, movie_url, fetch_redirect_response=False)

    def test_film_page_still_uses_the_same_star_form(self):
        page = self.client.get(reverse('movie', args=[self.movie.slug]))
        self.assertContains(page, f'action="{self.rate_url}"')
        self.assertContains(page, 'class="movie-rating-star"', count=5)
        self.assertNotContains(page, 'name="next"')
        self.assertContains(page, 'movie-rating.css')
