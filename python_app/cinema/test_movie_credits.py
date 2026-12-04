"""Credits replace the duplicate film selector without affecting series playback."""
from django.test import TestCase
from django.urls import reverse

from .models import Actor, Category, Director, Episode, Movie, User


class MovieCreditsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.movie = Movie.objects.create(title='Film credits', slug='film-credits', description='Story', published=True)
        cls.episode = Episode.objects.create(movie=cls.movie, title='Full film', status='ready', duration=600)
        cls.actor = Actor.objects.create(name='Voice performer', photo='people/voice.webp')
        cls.director = Director.objects.create(name='Film director', photo='people/director.webp')
        cls.movie.actors.add(cls.actor)
        cls.movie.directors.add(cls.director)
        cls.viewer = User.objects.create_user('credits-viewer')

    def test_film_offers_portrait_profiles_and_keeps_playback_in_hero(self):
        response = self.client.get(reverse('movie', args=[self.movie.slug]))
        self.assertContains(response, 'href="#people"')
        self.assertContains(response, self.actor.photo.url)
        self.assertContains(response, self.director.photo.url)
        for route, person in (('actor', self.actor), ('director', self.director)):
            self.assertContains(response, f'href="{reverse(route, args=[person.pk])}"')
        self.assertContains(response, f'href="{reverse("watch", args=[self.episode.pk])}"', count=1)
        self.assertNotContains(response, 'id="episodes"')
        self.assertNotContains(response, 'Bắt đầu xem')

    def test_series_keeps_ready_and_planned_episodes_alongside_people(self):
        self.movie.kind = 'series'
        self.movie.save(update_fields=['kind'])
        pending = Episode.objects.create(movie=self.movie, number=2, title='Future episode', status='pending')
        response = self.client.get(reverse('movie', args=[self.movie.slug]))
        self.assertContains(response, 'href="#episodes"')
        self.assertContains(response, 'id="episodes"')
        self.assertContains(response, pending.title)
        self.assertNotContains(response, f'href="{reverse("watch", args=[pending.pk])}"')
        self.assertContains(response, self.actor.photo.url)

    def test_animation_marks_original_voice_cast_on_both_pages(self):
        self.movie.categories.add(Category.objects.create(name='Hoạt hình', slug='hoat-hinh'))
        self.movie.original_voice_cast = True
        self.movie.save(update_fields=['original_voice_cast'])
        self.client.force_login(self.viewer)
        for url in (reverse('movie', args=[self.movie.slug]), reverse('watch', args=[self.episode.pk])):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, 'Diễn viên lồng tiếng')
                self.assertContains(response, 'Bản gốc')
                self.assertContains(response, self.actor.photo.url)
                self.assertContains(response, reverse('director', args=[self.director.pk]))

    def test_animation_genre_alone_does_not_mislabel_a_mixed_cast(self):
        self.movie.categories.add(Category.objects.create(name='Hoạt hình', slug='hoat-hinh'))
        response = self.client.get(reverse('movie', args=[self.movie.slug]))
        self.assertContains(response, '<h3>Diễn viên</h3>', html=True)
        self.assertNotContains(response, 'Diễn viên lồng tiếng')

    def test_watch_title_links_back_to_film_information(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse('watch', args=[self.episode.pk]))
        detail_url = reverse('movie', args=[self.movie.slug])
        self.assertContains(response, f'<h1><a href="{detail_url}">{self.movie.title}')

    def test_missing_credits_do_not_leave_an_empty_tab_or_section(self):
        self.movie.actors.clear()
        self.movie.directors.clear()
        response = self.client.get(reverse('movie', args=[self.movie.slug]))
        self.assertNotContains(response, 'href="#people"')
        self.assertNotContains(response, 'id="people"')
