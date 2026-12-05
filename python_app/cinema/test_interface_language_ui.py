"""Language selection changes interface labels while preserving viewer content."""
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from .models import Actor, Category, Episode, History, Movie, User, Watchlist


class InterfaceLanguageRenderingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user('locale-ui', 'locale-ui@example.test', bio='Ngôn ngữ')
        cls.movie = Movie.objects.create(title='Tên phim giữ nguyên', slug='locale-ui-film',
                                         description='Tủ phim', published=True)
        cls.movie.categories.add(Category.objects.create(name='Hoạt hình', slug='hoat-hinh'))
        cls.actor = Actor.objects.create(name='Tên diễn viên giữ nguyên', bio='Tiểu sử gốc tiếng Việt.')
        cls.movie.actors.add(cls.actor)
        cls.episode = Episode.objects.create(movie=cls.movie, title='Phim đầy đủ', status='ready', duration=600)
        Watchlist.objects.create(user=cls.viewer, movie=cls.movie)
        History.objects.create(user=cls.viewer, episode=cls.episode, position=90)

    def setUp(self):
        cache.clear()
        self.client.force_login(self.viewer)

    def test_switching_to_english_updates_library_and_crew_labels(self):
        response = self.client.post(reverse('profile_language'), {
            'language': 'en', 'next': reverse('library'),
        }, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<html lang="en"')
        self.assertContains(response, 'My library')
        self.assertContains(response, 'Continue watching')
        self.assertNotContains(response, '>Xem tiếp<')
        self.assertContains(response, self.movie.title)

        detail = self.client.get(reverse('movie', args=[self.movie.slug]))
        self.assertContains(detail, '<a href="#people">Cast &amp; crew</a>', html=True)
        self.assertContains(detail, self.actor.name)
        self.assertContains(detail, '<p>Tủ phim</p>', html=True)

    def test_account_language_controls_preserve_user_biography(self):
        self.client.post(reverse('profile_language'), {'language': 'en'})
        response = self.client.get(reverse('profile'))
        self.assertContains(response, '<html lang="en"')
        self.assertContains(response, 'Language')
        self.assertContains(response, 'value="en"')
        self.assertContains(response, 'value="vi"')
        self.assertContains(response, 'Ngôn ngữ')
        self.assertEqual(response.context['form'].initial['bio'], self.viewer.bio)

    def test_switching_back_restores_vietnamese_on_other_pages(self):
        self.client.post(reverse('profile_language'), {'language': 'en'})
        self.client.post(reverse('profile_language'), {'language': 'vi'})
        response = self.client.get(reverse('library'))
        self.assertContains(response, '<html lang="vi"')
        self.assertContains(response, '>Tủ phim<')
        self.assertContains(response, '>Xem tiếp<')
        self.assertNotContains(response, '>My library<')

    def test_catalog_json_translates_taxonomy_without_changing_filter_values(self):
        self.movie.country = 'Mỹ / Anh'
        self.movie.save(update_fields=['country'])
        self.client.post(reverse('profile_language'), {'language': 'en'})
        response = self.client.get(reverse('catalog'), {'country': self.movie.country},
                                   HTTP_X_LUMIERE_CATALOG='vue')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['values']['country'], 'Mỹ / Anh')
        self.assertIn({'value': 'Mỹ / Anh', 'label': 'USA / UK'}, data['countries'])
        self.assertIn({'value': 'hoat-hinh', 'label': 'Animation'}, data['categories'])
        self.assertIn(self.movie.title, data['gridHtml'])
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.country, 'Mỹ / Anh')
        self.assertEqual(self.movie.categories.get().name, 'Hoạt hình')

    def test_english_discovery_search_keeps_original_country_links(self):
        self.client.post(reverse('profile_language'), {'language': 'en'})
        for query in ('Việt Nam', 'Vietnam'):
            response = self.client.get(reverse('countries'), {'q': query},
                                       HTTP_X_LUMIERE_DIRECTORY='vue')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['items'][0]['name'], 'Vietnam')
            self.assertIn('country=Vi%E1%BB%87t+Nam', response.json()['items'][0]['href'])

    def test_staff_language_applies_to_studio_and_generated_admin_titles(self):
        staff = User.objects.create_user('locale-staff', 'locale-staff@example.test',
                                         is_staff=True, is_superuser=True, interface_language='en')
        self.client.force_login(staff)
        dashboard = self.client.get(reverse('studio'))
        self.assertContains(dashboard, '<html lang="en"')
        self.assertContains(dashboard, '<h1 id="studio-dashboard-title">System overview</h1>', html=True)
        self.assertContains(dashboard, '<p>Library</p>', html=True)
        self.assertContains(dashboard, '<span>Overview</span>', html=True)
        self.assertNotContains(dashboard, '>Tổng quan hệ thống<')

        films = self.client.get(reverse('admin:cinema_movie_changelist'))
        self.assertContains(films, '<html lang="en"')
        self.assertContains(films, '<h1>Film</h1>', html=True)
        self.assertContains(films, 'Film title')
        self.assertContains(films, self.movie.title)
        self.assertNotContains(films, '>Tên phim<')
