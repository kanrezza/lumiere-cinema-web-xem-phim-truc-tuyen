"""Typing a movie request suggests films already here and requests others have made."""

from django.contrib.auth.models import Permission
from django.test import Client, TestCase
from django.urls import reverse

from .models import Episode, Movie, MovieRequest, User


class RequestSuggestionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user('suggest-viewer', 'suggest-viewer@example.test')
        cls.other = User.objects.create_user('suggest-other', 'suggest-other@example.test')
        cls.third = User.objects.create_user('suggest-third', 'suggest-third@example.test')
        cls.ready = Movie.objects.create(title='Vùng đất câm lặng', slug='suggest-ready', published=True,
                                         description='Tên gốc: A Quiet Place')
        Episode.objects.create(movie=cls.ready, number=1, title='Bản đầy đủ', status='ready', duration=600)
        cls.waiting = Movie.objects.create(title='Vùng đất mới', slug='suggest-waiting', published=True)
        cls.series = Movie.objects.create(title='Vùng đất xa xôi', slug='suggest-series', kind='series', published=True)
        cls.hidden = Movie.objects.create(title='Vùng đất bí mật', slug='suggest-hidden', published=False)
        cls.synopsis = Movie.objects.create(title='Một phim khác', slug='suggest-synopsis', published=True,
                                            description='Câu chuyện ở vùng đất xa lạ.')
        cls.url = reverse('movie_request_suggestions')

    def suggest(self, query, user=None):
        self.client.force_login(user or self.viewer)
        response = self.client.get(self.url, {'q': query})
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        return response.json()

    def test_requires_sign_in_and_two_characters(self):
        response = Client().get(self.url, {'q': 'vung dat'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.suggest('v'), {'query': 'v', 'movies': [], 'requests': []})

    def test_films_match_titles_without_accents_and_offer_the_right_action(self):
        movies = {movie['id']: movie for movie in self.suggest('vung dat')['movies']}
        self.assertEqual(set(movies), {self.ready.pk, self.waiting.pk, self.series.pk})
        self.assertEqual(next(iter(movies)), self.ready.pk)
        self.assertTrue(movies[self.ready.pk]['ready'])
        self.assertEqual(movies[self.ready.pk]['notify_url'], '')
        self.assertEqual(movies[self.waiting.pk]['notify_url'], reverse('movie_notify', args=[self.waiting.slug]))
        self.assertEqual(movies[self.series.pk]['notify_url'], '')
        self.assertTrue(movies[self.series.pk]['series'])
        self.assertEqual([movie['id'] for movie in self.suggest('a quiet place')['movies']], [self.ready.pk])

    def test_notify_from_the_request_form_returns_to_requests(self):
        self.client.force_login(self.viewer)
        response = self.client.post(reverse('movie_notify', args=[self.waiting.slug]), {
            'action': 'notify', 'return_to': 'requests', 'title': 'vùng đất', 'note': '',
        })
        self.assertRedirects(response, reverse('movie_requests'))
        self.assertTrue(MovieRequest.objects.filter(user=self.viewer, movie=self.waiting).exists())
        waiting = next(movie for movie in self.suggest('vung dat')['movies'] if movie['id'] == self.waiting.pk)
        self.assertTrue(waiting['waiting'])

    def test_open_requests_from_others_share_titles_and_counts_only(self):
        MovieRequest.objects.create(user=self.other, title='Chú thuật hồi chiến', note='Bí mật riêng')
        MovieRequest.objects.create(user=self.third, title='chu thuat hoi chien')
        MovieRequest.objects.create(user=self.viewer, title='Chú thuật riêng tôi')
        MovieRequest.objects.create(user=self.other, title='Chú thuật đã gắn phim', movie=self.waiting)
        MovieRequest.objects.create(user=self.other, title='Chú thuật đã có', status=MovieRequest.Status.AVAILABLE)

        payload = self.suggest('chu thuat')
        self.assertEqual(len(payload['requests']), 1)
        group = payload['requests'][0]
        self.assertEqual(group['people'], 2)
        self.assertFalse(group['joined'])
        # The first requester's spelling is shown, even though the bare one sorts first.
        self.assertEqual(group['title'], 'Chú thuật hồi chiến')
        self.assertNotIn('Bí mật', str(payload))
        self.assertNotIn(self.other.username, str(payload))

    def test_joining_counts_the_viewer_in_the_same_demand_group(self):
        MovieRequest.objects.create(user=self.other, title='Chú thuật hồi chiến')
        self.client.force_login(self.viewer)
        response = self.client.post(reverse('movie_requests'), {
            'title': 'Chú thuật hồi chiến', 'note': '', 'join': '1', 'return_to': 'requests',
        }, follow=True)
        self.assertContains(response, 'Đã ghi nhận: bạn cũng muốn xem phim này.')
        self.assertEqual(MovieRequest.objects.filter(title_key=MovieRequest.objects.get(user=self.other).title_key).count(), 2)
        self.assertTrue(self.suggest('chu thuat')['requests'][0]['joined'])

        staff = User.objects.create_user('suggest-staff', 'suggest-staff@example.test', is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename='view_movierequest'))
        self.client.force_login(staff)
        rows = list(self.client.get(reverse('admin:movie_demand')).context['page_obj'])
        self.assertEqual([row['requesters'] for row in rows], [2])

    def test_saved_requests_keep_a_searchable_title(self):
        entry = MovieRequest.objects.create(user=self.viewer, title='Đảo Hải Tặc')
        self.assertEqual(entry.search_title, 'dao hai tac')
        entry.title = 'Thám tử lừng danh'
        entry.save(update_fields=['title'])
        entry.refresh_from_db()
        self.assertEqual(entry.search_title, 'tham tu lung danh')

    def test_request_page_loads_the_suggestion_panel(self):
        self.client.force_login(self.viewer)
        page = self.client.get(reverse('movie_requests'))
        self.assertContains(page, f'data-request-suggestions="{self.url}"')
        self.assertContains(page, 'name="return_to" value="requests"')
