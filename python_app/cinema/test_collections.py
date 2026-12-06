"""Collections preserve publication and playback rules from the main catalog."""
from django.test import TestCase
from django.urls import reverse

from .models import Episode, Movie


class CollectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.shorts = Movie.objects.create(
            slug='tom-and-jerry-classic-shorts', title='Tom và Jerry kinh điển',
            kind='series', published=True, poster='posters/classic-shorts.jpg',
        )
        cls.feature = Movie.objects.create(
            slug='tom-and-jerry-blast-off-to-mars', title='Tom và Jerry: Bay đến Sao Hỏa',
            published=True, is_vip=True, poster='posters/blast-off-to-mars.jpg',
        )
        cls.draft = Movie.objects.create(
            slug='tom-and-jerry-show-2014-season-1', title='Một mùa đang soạn',
            kind='series', poster='posters/private.jpg',
        )
        Episode.objects.create(movie=cls.feature, status='ready', duration=4470)
        Movie.objects.create(slug='not-in-collections', title='Không thuộc bộ sưu tập', published=True)

    def test_directory_uses_published_artwork_and_excludes_empty_collections(self):
        response = self.client.get(reverse('collections'))
        self.assertContains(response, reverse('collection', args=['tom-jerry']))
        self.assertContains(response, 'posters/classic-shorts.jpg')
        self.assertNotContains(response, 'posters/private.jpg')
        self.assertNotContains(response, reverse('collection', args=['courage']))
        self.assertEqual(response.context['collections'][0]['count'], 2)
        self.assertEqual(self.client.get(reverse('collection', args=['courage'])).status_code, 404)

    def test_detail_groups_shorts_and_features_without_exposing_drafts(self):
        response = self.client.get(reverse('collection', args=['tom-jerry']))
        self.assertContains(response, self.shorts.title)
        self.assertContains(response, self.feature.title)
        self.assertContains(response, 'Xem với VIP')
        self.assertNotContains(response, self.draft.title)
        self.assertNotContains(response, 'Không thuộc bộ sưu tập')
        self.assertEqual(
            [(section['key'], [movie.pk for movie in section['movies']])
             for section in response.context['sections']],
            [('shorts', [self.shorts.pk]), ('features', [self.feature.pk])],
        )

    def test_movie_breadcrumb_opens_its_collection(self):
        response = self.client.get(reverse('movie', args=[self.feature.slug]))
        self.assertContains(response, reverse('collection', args=['tom-jerry']))
        self.assertContains(response, 'Bộ sưu tập · Tom &amp; Jerry')
