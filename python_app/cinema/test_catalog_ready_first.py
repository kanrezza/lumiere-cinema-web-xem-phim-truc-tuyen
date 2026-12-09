"""Watchable films lead every catalog surface; films without video wait in their own shelf."""

from django.test import TestCase
from django.urls import reverse

from .models import Category, Episode, Movie


class ReadyFirstCatalogTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.genre = Category.objects.create(name='Hoạt hình', slug='ready-first-animation')
        cls.ready = Movie.objects.create(title='Phim xem được', slug='ready-first-playable', published=True)
        Episode.objects.create(movie=cls.ready, number=1, title='Bản đầy đủ', status='ready', duration=600)
        # Created later, so these unready films are the newest in the library.
        cls.waiting = [
            Movie.objects.create(title=f'Phim sắp có {number}', slug=f'ready-first-waiting-{number}', published=True)
            for number in range(3)
        ]
        for film in (cls.ready, *cls.waiting):
            film.categories.add(cls.genre)

    def test_browsing_lists_watchable_films_before_newer_unready_ones(self):
        for query in ({'sort': 'newest'}, {'category': self.genre.slug}, {'kind': 'movie'}):
            with self.subTest(query=query):
                page = self.client.get(reverse('catalog'), query).context['page']
                self.assertEqual(page[0].pk, self.ready.pk)
                self.assertEqual([film.pk for film in page[1:]], [film.pk for film in reversed(self.waiting)])

    def test_explicit_sorts_and_search_keep_their_own_order(self):
        Movie.objects.filter(pk=self.waiting[0].pk).update(poster_clicks=50)
        popular = self.client.get(reverse('catalog'), {'sort': 'popular'}).context['page']
        self.assertEqual(popular[0].pk, self.waiting[0].pk)
        newest = self.client.get(reverse('catalog'), {'q': 'phim', 'sort': 'newest'}).context['page']
        self.assertEqual(newest[0].pk, self.waiting[-1].pk)

    def test_home_shelves_put_unready_films_in_a_coming_soon_shelf(self):
        response = self.client.get(reverse('catalog'))
        shelves = {shelf['title']: shelf for shelf in response.context['shelves']}
        self.assertNotIn('Mới trên Lumière', shelves)
        upcoming = shelves['Sắp có trên Lumière']
        self.assertEqual({film.pk for film in upcoming['movies']}, {film.pk for film in self.waiting})
        self.assertEqual(upcoming['href'], reverse('catalog') + '?availability=upcoming')
        self.assertIs(response.context['shelves'][-1], upcoming)
        genre = next(shelf for shelf in response.context['shelves'] if shelf['title'] == 'Hoạt hình')
        self.assertEqual(genre['movies'][0].pk, self.ready.pk)
        self.assertContains(response, 'Báo tôi khi có phim')

    def test_landing_and_related_films_start_with_watchable_ones(self):
        self.assertEqual(self.client.get(reverse('landing')).context['landing_movies'][0].pk, self.ready.pk)
        related = self.client.get(reverse('movie', args=[self.waiting[0].slug])).context['related']
        self.assertEqual(related[0].pk, self.ready.pk)

    def test_coming_soon_shelf_is_omitted_when_everything_is_ready(self):
        for film in self.waiting:
            Episode.objects.create(movie=film, number=1, title='Bản đầy đủ', status='ready', duration=600)
        titles = [shelf['title'] for shelf in self.client.get(reverse('catalog')).context['shelves']]
        self.assertNotIn('Sắp có trên Lumière', titles)
