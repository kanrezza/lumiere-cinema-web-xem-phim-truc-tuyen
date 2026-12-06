from django.contrib.auth.models import Permission
from django.test import Client, TestCase
from django.urls import reverse

from .models import Episode, Movie, MovieRequest, User, ViewerNotification


class MovieRequestTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user('request-owner', 'owner@example.test')
        cls.other = User.objects.create_user('other-viewer', 'other@example.test')
        cls.editor = User.objects.create_user('request-editor', 'editor@example.test', is_staff=True)
        cls.editor.user_permissions.add(Permission.objects.get(codename='change_movierequest'))
        cls.movie = Movie.objects.create(title='Phim mẫu', slug='movie-request-example', published=True)
        cls.episode = Episode.objects.create(movie=cls.movie, number=1, title='Phim đầy đủ', status='planned')

    def test_request_status_is_controlled_by_studio_and_private_to_its_owner(self):
        self.client.force_login(self.viewer)
        response = self.client.post(reverse('movie_requests'), {
            'title': '  Tựa phim muốn xem  ', 'note': 'Mùa 2',
            'status': 'available', 'user': self.other.pk, 'movie': self.movie.pk,
        })
        self.assertRedirects(response, reverse('movie_requests'))
        entry = MovieRequest.objects.get()
        self.assertEqual(entry.title, 'Tựa phim muốn xem')
        self.assertEqual(entry.note, 'Mùa 2')
        self.assertEqual(entry.user, self.viewer)
        self.assertEqual(entry.status, MovieRequest.Status.PENDING)
        self.assertIsNone(entry.movie_id)

        edit_url = reverse('admin:cinema_movierequest_change', args=[entry.pk])
        self.assertEqual(self.client.get(edit_url).status_code, 302)

        editor_client = Client()
        editor_client.force_login(self.editor)
        response = editor_client.post(edit_url, {'status': 'available', 'movie': self.movie.pk})
        self.assertEqual(response.status_code, 302)
        entry.refresh_from_db()
        self.assertEqual(entry.status, MovieRequest.Status.AVAILABLE)
        self.assertEqual(entry.movie, self.movie)

        other_client = Client()
        other_client.force_login(self.other)
        self.assertNotContains(other_client.get(reverse('movie_requests')), entry.title)
        response = self.client.get(reverse('movie_requests'))
        self.assertContains(response, entry.title)
        self.assertContains(response, 'Đang chuẩn bị')
        self.assertContains(response, reverse('movie', args=[self.movie.slug]))

        self.episode.status = 'ready'
        self.episode.save(update_fields=['status'])
        response = self.client.get(reverse('movie_requests'))
        self.assertContains(response, 'Đã có')
        self.assertContains(response, reverse('movie', args=[self.movie.slug]))

        self.movie.published = False
        self.movie.save(update_fields=['published'])
        self.assertNotContains(self.client.get(reverse('movie_requests')), reverse('movie', args=[self.movie.slug]))

    def test_same_title_and_note_deduplicate_per_user(self):
        self.client.force_login(self.viewer)
        url = reverse('movie_requests')
        self.client.post(url, {'title': 'Chú chó nhút nhát', 'note': 'Mùa 2'})
        response = self.client.post(url, {'title': 'chu cho  nhut nhat', 'note': 'mua 2'}, follow=True)
        self.assertContains(response, 'Bạn đã gửi yêu cầu này')
        self.client.post(url, {'title': 'Chú chó nhút nhát', 'note': 'Mùa 3'})
        self.assertEqual(MovieRequest.objects.filter(user=self.viewer).count(), 2)

    def test_studio_links_group_and_notifies_each_owner_once_when_ready(self):
        first = MovieRequest.objects.create(user=self.viewer, title='Phim mẫu')
        second = MovieRequest.objects.create(user=self.other, title='phim mau')
        different_movie = Movie.objects.create(title='Bản khác', slug='request-other')
        protected = MovieRequest.objects.create(user=self.editor, title='Phim mẫu', movie=different_movie)
        unrelated = MovieRequest.objects.create(user=self.viewer, title='Phim khác')
        self.client.force_login(self.editor)
        group_url = reverse('admin:cinema_movierequest_changelist') + '?title_key__exact=' + first.title_key
        self.assertContains(self.client.get(group_url), second.title)
        self.assertNotContains(self.client.get(group_url), unrelated.title)
        response = self.client.post(reverse('admin:cinema_movierequest_change', args=[first.pk]), {
            'status': 'preparing', 'movie': self.movie.pk, 'apply_to_group': 'on',
        })
        self.assertEqual(response.status_code, 302)
        second.refresh_from_db()
        protected.refresh_from_db()
        unrelated.refresh_from_db()
        self.assertEqual(second.movie, self.movie)
        self.assertEqual(second.status, MovieRequest.Status.PREPARING)
        self.assertEqual(protected.movie, different_movie)
        self.assertIsNone(unrelated.movie)

        self.client.force_login(self.viewer)
        other_client = Client()
        other_client.force_login(self.other)
        summary = reverse('notification_summary')
        self.assertEqual(self.client.get(summary).json(), {'unread': 0})
        self.episode.status = 'ready'
        self.episode.save(update_fields=['status'])
        for client in (self.client, other_client):
            self.assertEqual(client.get(summary).json(), {'unread': 1})
            self.assertContains(client.get(reverse('notifications')), 'Phim bạn yêu cầu đã có bản xem')
        self.assertEqual(ViewerNotification.objects.filter(kind='movie_available').count(), 2)
        self.client.post(reverse('notification_read'), {'notification': 'all'})
        self.assertEqual(self.client.get(summary).json(), {'unread': 0})
        self.assertEqual(other_client.get(summary).json(), {'unread': 1})

        self.movie.published = False
        self.movie.save(update_fields=['published'])
        self.assertEqual(other_client.get(summary).json(), {'unread': 0})
