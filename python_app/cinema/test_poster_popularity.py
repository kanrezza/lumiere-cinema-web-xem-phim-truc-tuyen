"""Popularity is a recorded poster activation, never a detail-page GET."""
from unittest.mock import patch

from django.core.cache import cache
from django.db.models import F
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .admin_components.catalog import MovieAdmin
from .models import Actor, Category, Movie, User


class PosterPopularityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.genre = Category.objects.create(name='Hoạt hình', slug='animation')
        cls.movie = Movie.objects.create(title='Tom movie', slug='tom-clicks', description='A reference title.', published=True)
        cls.movie.categories.add(cls.genre)
        cls.private = Movie.objects.create(title='Private Tom', slug='private-tom', description='Private draft.')

    def setUp(self):
        cache.clear()

    def test_detail_catalog_trailer_and_endpoint_gets_do_not_increment_clicks(self):
        self.client.get(reverse('catalog'), {'q': 'tom'})
        self.client.get(reverse('movie', args=[self.movie.slug]))
        self.client.get(reverse('movie', args=[self.movie.slug]))
        self.client.get(reverse('trailer', args=[self.movie.slug]))
        self.assertEqual(self.client.get(reverse('movie_poster_click', args=[self.movie.slug])).status_code, 405)
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.poster_clicks, 0)

    def test_each_valid_post_adds_exactly_one_and_ignores_client_supplied_totals(self):
        endpoint = reverse('movie_poster_click', args=[self.movie.slug])
        for _ in range(3):
            response = self.client.post(endpoint, {'poster_clicks': 1000000, 'delta': 999})
            self.assertEqual(response.status_code, 204)
            self.assertIn('no-store', response['Cache-Control'])
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.poster_clicks, 3)

    def test_private_or_unknown_movies_never_receive_clicks(self):
        self.assertEqual(self.client.post(reverse('movie_poster_click', args=[self.private.slug])).status_code, 404)
        self.assertEqual(self.client.post(reverse('movie_poster_click', args=['missing-movie'])).status_code, 404)
        self.private.refresh_from_db()
        self.assertEqual(self.private.poster_clicks, 0)

    def test_guest_post_requires_the_csrf_token_issued_on_the_catalog(self):
        client = Client(enforce_csrf_checks=True)
        endpoint = reverse('movie_poster_click', args=[self.movie.slug])
        self.assertEqual(client.post(endpoint).status_code, 403)
        page = client.get(reverse('catalog'), {'q': 'tom'})
        self.assertContains(page, 'name="csrf-token"')
        csrf = client.cookies['csrftoken'].value
        self.assertEqual(client.post(endpoint, HTTP_X_CSRFTOKEN=csrf, HTTP_ORIGIN='http://testserver').status_code, 204)
        self.assertEqual(client.post(endpoint, HTTP_X_CSRFTOKEN=csrf, HTTP_ORIGIN='https://untrusted.example').status_code, 403)
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.poster_clicks, 1)

    def test_popular_order_preserves_filters_and_uses_a_stable_tie_breaker(self):
        now = timezone.now()
        titles = []
        for index in range(14):
            movie = Movie.objects.create(title=f'Tom {index}', slug=f'tom-popular-{index}', kind='series', published=True)
            movie.categories.add(self.genre)
            Movie.objects.filter(pk=movie.pk).update(poster_clicks=20, created_at=now)
            titles.append(movie)
        unrelated = Movie.objects.create(title='Other Tom', slug='other-tom', kind='series', published=True)
        Movie.objects.filter(pk=unrelated.pk).update(poster_clicks=500)
        Movie.objects.filter(pk=self.private.pk).update(poster_clicks=999)
        filters = {'q': 'tom', 'kind': 'series', 'category': self.genre.slug, 'sort': 'popular'}
        response = self.client.get(reverse('catalog'), filters)
        self.assertEqual([movie.pk for movie in response.context['page'].object_list], [m.pk for m in reversed(titles)][:12])
        self.assertContains(response, 'value="popular" selected')
        self.assertContains(response, 'sort=popular')
        second = self.client.get(reverse('catalog'), {**filters, 'page': 2}, HTTP_X_LUMIERE_CATALOG='vue').json()
        self.assertEqual(second['values']['sort'], 'popular')
        self.assertEqual(second['count'], 14)
        self.assertIn('sort=popular', second['pagination']['previous'])
        self.assertNotIn(self.private.title, second['gridHtml'])

    def test_editor_save_cannot_undo_a_click_that_arrives_during_metadata_editing(self):
        admin = User.objects.create_superuser('popularity-admin', 'popularity-admin@example.test', 'Test-only-Admin-2026!')
        self.client.force_login(admin)
        save_model = MovieAdmin.save_model

        def click_before_save(model_admin, request, obj, form, change):
            Movie.objects.filter(pk=obj.pk).update(poster_clicks=F('poster_clicks') + 1)
            save_model(model_admin, request, obj, form, change)

        with patch.object(MovieAdmin, 'save_model', click_before_save):
            response = self.client.post(reverse('admin:cinema_movie_change', args=[self.movie.pk]), {
                'title': 'Tom renamed', 'slug': self.movie.slug, 'description': self.movie.description,
                'kind': 'movie', 'year': 2026, 'country': 'Mỹ', 'artwork': 'orbit', 'published': 'on',
                'poster_clicks': 9000, '_save': 'Save',
            })
        self.assertEqual(response.status_code, 302)
        self.movie.refresh_from_db()
        self.assertEqual((self.movie.title, self.movie.poster_clicks), ('Tom renamed', 1))

    def test_editor_can_save_only_actor_relations_without_editing_the_counter(self):
        admin = User.objects.create_superuser('relation-admin', 'relation-admin@example.test', 'Test-only-Admin-2026!')
        actor = Actor.objects.create(name='A performer')
        self.client.force_login(admin)
        response = self.client.post(reverse('admin:cinema_movie_change', args=[self.movie.pk]), {
            'title': self.movie.title, 'slug': self.movie.slug, 'description': self.movie.description,
            'kind': self.movie.kind, 'year': self.movie.year, 'country': self.movie.country,
            'artwork': self.movie.artwork, 'published': 'on', 'categories': [self.genre.pk],
            'actors': [actor.pk], '_save': 'Save',
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.movie.actors.filter(pk=actor.pk).exists())
