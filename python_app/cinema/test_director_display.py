"""Public credits show multiple directors and respect film publication."""
from django.test import TestCase
from django.urls import reverse
from django.utils.html import escape

from .models import Director, Movie


class DirectorDisplayTests(TestCase):
    def test_public_film_lists_multiple_directors_with_escaped_names(self):
        movie = Movie.objects.create(title='Public credits', slug='public-credits',
                                     description='Description', published=True)
        first = Director.objects.create(name='Christopher Nolan')
        other = Director.objects.create(name='<script>credit</script>')
        movie.directors.add(first, other)
        response = self.client.get(reverse('movie', args=[movie.slug]))
        self.assertContains(response, '<dt>Đạo diễn</dt>', html=True)
        self.assertContains(response, first.name)
        self.assertContains(response, escape(other.name))
        self.assertNotContains(response, other.name)

    def test_uncredited_films_do_not_show_empty_director_rows_and_drafts_stay_private(self):
        public = Movie.objects.create(title='No credits', slug='no-credits', description='D', published=True)
        response = self.client.get(reverse('movie', args=[public.slug]))
        self.assertNotContains(response, '<dt>Đạo diễn</dt>')
        draft = Movie.objects.create(title='Private credits', slug='private-credits', description='D')
        draft.directors.add(Director.objects.create(name='Draft-only director'))
        response = self.client.get(reverse('movie', args=[draft.slug]))
        self.assertEqual(response.status_code, 404)
        self.assertNotContains(response, 'Draft-only director', status_code=404)
