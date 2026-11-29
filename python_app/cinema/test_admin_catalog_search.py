"""Editors can find imported English titles by Vietnamese aliases or actors."""
from django.contrib import admin
from django.test import RequestFactory, TestCase

from .admin_components.catalog import MovieAdmin
from .models import Actor, Movie


class AdminCatalogSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = Actor.objects.create(name='Lâm Chánh Anh')
        cls.movie = Movie.objects.create(title='Mr. Vampire', slug='mr-vampire',
                                        description='Cương Thi Tiên Sinh, phim hài kinh dị.', imdb_id='tt0089371')
        cls.movie.actors.add(cls.actor)
        Movie.objects.create(title='Another film', slug='another-film', description='Unrelated story.')

    def search(self, term, queryset=None):
        model_admin = MovieAdmin(Movie, admin.site)
        rows, _ = model_admin.get_search_results(
            RequestFactory().get('/admin/cinema/movie/'),
            Movie.objects.all() if queryset is None else queryset,
            term,
        )
        return list(rows.distinct().values_list('pk', flat=True))

    def test_vietnamese_aliases_and_actor_names_match_with_or_without_accents(self):
        for term in ('Cương Thi Tiên Sinh', 'cuong thi tien sinh', 'LÂM CHÁNH ANH', 'lam chanh anh', 'tt0089371'):
            with self.subTest(term=term):
                self.assertEqual(self.search(term), [self.movie.pk])

    def test_search_preserves_the_callers_queryset_scope(self):
        self.assertEqual(self.search('lam chanh anh', Movie.objects.exclude(pk=self.movie.pk)), [])
