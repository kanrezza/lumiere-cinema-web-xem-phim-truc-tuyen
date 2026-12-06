from django.contrib.auth.models import Permission
from django.test import Client, TestCase
from django.urls import reverse

from .models import Movie, MovieRequest, User


class MovieRequestTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user('request-owner', 'owner@example.test')
        cls.other = User.objects.create_user('other-viewer', 'other@example.test')
        cls.editor = User.objects.create_user('request-editor', 'editor@example.test', is_staff=True)
        cls.editor.user_permissions.add(Permission.objects.get(codename='change_movierequest'))
        cls.movie = Movie.objects.create(title='Phim mẫu', slug='movie-request-example', published=True)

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
        self.assertContains(response, 'Đã có')
        self.assertContains(response, reverse('movie', args=[self.movie.slug]))

        self.movie.published = False
        self.movie.save(update_fields=['published'])
        self.assertNotContains(self.client.get(reverse('movie_requests')), reverse('movie', args=[self.movie.slug]))
