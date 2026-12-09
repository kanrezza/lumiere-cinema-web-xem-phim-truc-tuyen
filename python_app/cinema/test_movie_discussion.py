"""Personal star ratings and public discussion keep their access boundaries."""
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from .models import Comment, Movie, Rating, User


class MovieDiscussionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user('discussion-viewer', 'viewer@example.test', first_name='PrivateGivenName', last_name='PrivateFamilyName')
        cls.other = User.objects.create_user('discussion-other', 'other@example.test')
        cls.movie = Movie.objects.create(title='Discussion film', slug='discussion-film', published=True)
        cls.draft = Movie.objects.create(title='Draft film', slug='discussion-draft')

    def setUp(self):
        cache.clear()
        self.endpoint = reverse('rate', args=[self.movie.pk])

    def test_star_updates_are_personal_and_repeated_desired_score_is_safe(self):
        Rating.objects.create(user=self.other, movie=self.movie, score=5)
        self.client.force_login(self.viewer)
        for score in (2, 2, 4):
            response = self.client.post(self.endpoint, {'score': score}, HTTP_ACCEPT='application/json')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {'score': score, 'average': (score + 5) / 2, 'count': 2})
            self.assertIn('private', response['Cache-Control'])
            self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(Rating.objects.filter(user=self.viewer, movie=self.movie).count(), 1)
        self.assertEqual(Rating.objects.get(user=self.viewer, movie=self.movie).score, 4)
        self.assertEqual(Rating.objects.get(user=self.other, movie=self.movie).score, 5)

    def test_invalid_json_scores_do_not_replace_the_saved_rating(self):
        self.client.force_login(self.viewer)
        Rating.objects.create(user=self.viewer, movie=self.movie, score=3)
        for score in ('0', '6', '-1', '2.5', 'not-a-score', ''):
            with self.subTest(score=score):
                response = self.client.post(self.endpoint, {'score': score}, HTTP_ACCEPT='application/json')
                self.assertEqual(response.status_code, 400)
        self.assertEqual(Rating.objects.get(user=self.viewer, movie=self.movie).score, 3)

    def test_native_star_button_still_saves_and_redirects_without_javascript(self):
        self.client.force_login(self.viewer)
        response = self.client.post(self.endpoint, {'score': 4})
        self.assertRedirects(response, reverse('movie', args=[self.movie.slug]))
        self.assertEqual(Rating.objects.get(user=self.viewer, movie=self.movie).score, 4)

    def test_star_rating_requires_login_csrf_and_a_published_movie(self):
        self.assertEqual(self.client.post(self.endpoint, {'score': 4}, HTTP_ACCEPT='application/json').status_code, 302)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(self.endpoint).status_code, 405)
        self.assertEqual(self.client.post(reverse('rate', args=[self.draft.pk]), {'score': 4}, HTTP_ACCEPT='application/json').status_code, 404)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.viewer)
        self.assertEqual(strict.post(self.endpoint, {'score': 4}, HTTP_ACCEPT='application/json').status_code, 403)
        strict.get(reverse('movie', args=[self.movie.slug]))
        response = strict.post(self.endpoint, {'score': 4}, HTTP_ACCEPT='application/json', HTTP_X_CSRFTOKEN=strict.cookies['csrftoken'].value)
        self.assertEqual(response.json()['score'], 4)

    def test_public_comment_total_excludes_moderated_rows_and_is_not_the_list_limit(self):
        Comment.objects.bulk_create([
            Comment(user=self.viewer, movie=self.movie, content=f'Public comment {index}', moderation_status=Comment.Status.PUBLISHED)
            for index in range(51)
        ] + [
            Comment(user=self.other, movie=self.movie, content='Private pending text', moderation_status=Comment.Status.PENDING),
            Comment(user=self.other, movie=self.movie, content='Hidden moderation text', moderation_status=Comment.Status.HIDDEN),
        ])
        response = self.client.get(reverse('movie', args=[self.movie.slug]))
        self.assertEqual(response.context['comment_count'], 51)
        self.assertEqual(len(response.context['comments']), 50)
        self.assertContains(response, 'Bình luận <span>51</span>')
        self.assertNotContains(response, 'Private pending text')
        self.assertNotContains(response, 'Hidden moderation text')
        self.assertNotContains(response, self.viewer.first_name)
        self.assertNotContains(response, self.viewer.last_name)
        self.assertContains(response, self.viewer.username)
