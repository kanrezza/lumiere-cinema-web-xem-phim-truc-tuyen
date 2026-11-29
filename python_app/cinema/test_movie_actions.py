"""Inline trailer data and explicit favorite state preserve existing access."""
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from .models import Movie, User, Watchlist


class MovieActionsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.movie = Movie.objects.create(title='Public trailer', slug='public-inline-trailer', published=True,
                                        trailer_url='https://www.youtube.com/watch?v=jcqziqIcJ_g', trailer_credit='Disney')
        cls.private = Movie.objects.create(title='Private trailer', slug='private-inline-trailer',
                                          trailer_url='https://www.youtube.com/watch?v=jcqziqIcJ_g')
        cls.viewer = User.objects.create_user('inline-viewer', 'inline-viewer@example.test')
        cls.other = User.objects.create_user('other-viewer', 'other-viewer@example.test')

    def setUp(self):
        cache.clear()

    def test_public_trailer_metadata_is_available_without_full_movie_or_login(self):
        response = self.client.get(reverse('trailer_data', args=[self.movie.slug]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['title'], self.movie.title)
        self.assertTrue(response.json()['embed_url'].startswith('https://www.youtube-nocookie.com/embed/'))
        self.assertEqual(response.json()['video_url'], '')
        self.assertEqual(response.json()['credit'], 'Disney')
        self.assertEqual(self.movie.episodes.count(), 0)
        self.assertEqual(self.client.post(reverse('trailer_data', args=[self.movie.slug])).status_code, 405)

    def test_trailer_json_does_not_expose_drafts_or_missing_trailers(self):
        no_trailer = Movie.objects.create(title='No trailer', slug='no-inline-trailer', published=True)
        for slug in (self.private.slug, no_trailer.slug, 'missing'):
            with self.subTest(slug=slug):
                self.assertEqual(self.client.get(reverse('trailer_data', args=[slug])).status_code, 404)

    def test_player_api_scripts_are_scoped_to_public_html_with_trailer_controls(self):
        def scripts(response):
            return response['Content-Security-Policy'].split('script-src ', 1)[1].split(';', 1)[0].split()

        allowed = ["'self'", 'https://www.youtube.com/iframe_api', 'https://www.youtube.com/s/player/']
        for url in (reverse('catalog'), reverse('movie', args=[self.movie.slug])):
            with self.subTest(url=url):
                self.assertEqual(scripts(self.client.get(url)), allowed)
        for url in (reverse('login'), reverse('admin:login'), reverse('trailer_data', args=[self.movie.slug])):
            with self.subTest(url=url):
                self.assertEqual(scripts(self.client.get(url)), ["'self'"])
        catalog_data = self.client.get(reverse('catalog'), {'q': 'public'}, HTTP_X_LUMIERE_CATALOG='vue')
        self.assertEqual(catalog_data['Content-Type'], 'application/json')
        self.assertEqual(scripts(catalog_data), ["'self'"])

    def test_local_mp4_uses_the_public_trailer_and_never_an_episode_source(self):
        self.movie.trailer_url = ''
        self.movie.trailer_file = 'trailers/promotional.mp4'
        self.movie.save(update_fields=['trailer_url', 'trailer_file'])
        result = self.client.get(reverse('trailer_data', args=[self.movie.slug])).json()
        self.assertEqual(result['video_url'], '/media/trailers/promotional.mp4')
        self.assertEqual((result['embed_url'], result['external_url']), ('', ''))

    def test_explicit_favorite_requests_are_idempotent_and_personal(self):
        self.client.force_login(self.viewer)
        endpoint = reverse('save', args=[self.movie.pk])
        for _ in range(2):
            self.assertEqual(self.client.post(endpoint, {'saved': '1'}, HTTP_ACCEPT='application/json').json(), {'saved': True})
        self.assertEqual(Watchlist.objects.filter(user=self.viewer, movie=self.movie).count(), 1)
        Watchlist.objects.create(user=self.other, movie=self.movie)
        for _ in range(2):
            self.assertEqual(self.client.post(endpoint, {'saved': '0'}, HTTP_ACCEPT='application/json').json(), {'saved': False})
        self.assertFalse(Watchlist.objects.filter(user=self.viewer).exists())
        self.assertTrue(Watchlist.objects.filter(user=self.other, movie=self.movie).exists())

    def test_native_form_still_toggles_with_a_detail_page_redirect(self):
        self.client.force_login(self.viewer)
        endpoint = reverse('save', args=[self.movie.pk])
        self.assertRedirects(self.client.post(endpoint), reverse('movie', args=[self.movie.slug]))
        self.assertTrue(Watchlist.objects.filter(user=self.viewer, movie=self.movie).exists())
        self.assertRedirects(self.client.post(endpoint), reverse('movie', args=[self.movie.slug]))
        self.assertFalse(Watchlist.objects.filter(user=self.viewer).exists())

    def test_favorites_require_login_csrf_a_public_movie_and_valid_state(self):
        endpoint = reverse('save', args=[self.movie.pk])
        self.assertEqual(self.client.post(endpoint, {'saved': '1'}, HTTP_ACCEPT='application/json').status_code, 302)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(reverse('save', args=[self.private.pk]), {'saved': '1'}).status_code, 404)
        self.assertEqual(self.client.post(endpoint, {'saved': 'unexpected'}, HTTP_ACCEPT='application/json').status_code, 400)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.viewer)
        self.assertEqual(strict.post(endpoint, {'saved': '1'}, HTTP_ACCEPT='application/json').status_code, 403)
        self.assertFalse(Watchlist.objects.filter(user=self.viewer).exists())
