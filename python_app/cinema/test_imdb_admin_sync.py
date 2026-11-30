"""Admin synchronization queues work without weakening edit or CSRF boundaries."""

from datetime import timedelta
from decimal import Decimal
from html.parser import HTMLParser
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import Permission
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .admin_components.catalog import MovieAdmin
from .models import Movie, User


class FormStructure(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.depth = 0
        self.maximum_depth = 0
        self.actions = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == 'form':
            self.depth += 1
            self.maximum_depth = max(self.maximum_depth, self.depth)
            self.actions.append(dict(attrs).get('action', ''))

    def handle_endtag(self, tag):
        if tag == 'form':
            self.depth -= 1


@override_settings(IMDB_SYNC_ENABLED=True)
class ImdbAdminSyncTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('imdb-admin', 'imdb-admin@example.test', 'Test-only-password-144!')
        cls.viewer = User.objects.create_user('imdb-viewer', 'imdb-viewer@example.test', is_staff=True)
        cls.viewer.user_permissions.add(Permission.objects.get(codename='view_movie'))
        cls.member = User.objects.create_user('imdb-member', 'imdb-member@example.test')
        cls.movie = Movie.objects.create(title='IMDb fixture', slug='imdb-admin-fixture', description='Metadata fixture',
                                        imdb_id='tt1254207', imdb_rating=Decimal('6.4'),
                                        imdb_rating_checked_at=timezone.localdate() - timedelta(days=1),
                                        imdb_rating_votes=120, imdb_rating_source='dataset', published=True)
        cls.unmapped = Movie.objects.create(title='Unmapped fixture', slug='imdb-unmapped-fixture', description='No ID')

    def setUp(self):
        self.client.force_login(self.admin)

    def change_url(self, movie=None):
        return reverse('admin:cinema_movie_change', args=[(movie or self.movie).pk])

    def sync_url(self, movie=None):
        return reverse('admin:cinema_movie_sync_imdb', args=[(movie or self.movie).pk])

    def movie_data(self, **overrides):
        values = {'title': self.movie.title, 'slug': self.movie.slug, 'description': self.movie.description,
                  'kind': 'movie', 'year': self.movie.year, 'country': self.movie.country,
                  'artwork': 'orbit', 'imdb_id': self.movie.imdb_id, 'imdb_rating_scope': 'title', '_save': 'Save'}
        values.update(overrides)
        return values

    def test_editor_has_readonly_snapshot_and_a_separate_sync_form(self):
        response = self.client.get(self.change_url())
        self.assertEqual(response.status_code, 200)
        fields = response.context['adminform'].form.fields
        for name in ('imdb_rating', 'imdb_rating_checked_at', 'imdb_rating_votes', 'imdb_rating_source'):
            self.assertNotIn(name, fields)
        self.assertIn('imdb_id', fields)
        self.assertIn('imdb_rating_scope', fields)
        parsed = FormStructure(response.content.decode())
        self.assertEqual(parsed.maximum_depth, 1)
        self.assertIn(self.sync_url(), parsed.actions)
        self.assertContains(response, 'Đồng bộ IMDb')
        self.assertContains(response, 'Tìm trên IMDb')
        self.assertContains(response, 'Toàn bộ loạt phim')

    def test_post_queues_only_and_preserves_the_existing_snapshot(self):
        with patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('No network in admin requests')):
            response = self.client.post(self.sync_url(), {'next': 'https://untrusted.example/'})
        self.assertRedirects(response, self.change_url(), fetch_redirect_response=False)
        self.movie.refresh_from_db()
        self.assertIsNotNone(self.movie.imdb_sync_requested_at)
        self.assertEqual(self.movie.imdb_rating, Decimal('6.4'))
        self.assertEqual(self.movie.imdb_rating_votes, 120)

    def test_pending_and_failed_attempts_are_visible_without_injecting_source_messages(self):
        Movie.objects.filter(pk=self.movie.pk).update(imdb_sync_requested_at=timezone.now())
        self.assertContains(self.client.get(self.change_url()), 'Đang chờ cập nhật')
        Movie.objects.filter(pk=self.movie.pk).update(imdb_sync_attempted_at=timezone.now(),
                                                      imdb_sync_error='Nguồn trả về <script>unsafe()</script>')
        response = self.client.get(self.change_url())
        self.assertContains(response, 'giữ điểm đã có')
        self.assertContains(response, '&lt;script&gt;unsafe()&lt;/script&gt;')
        self.assertNotContains(response, '<script>unsafe()</script>')
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.imdb_rating, Decimal('6.4'))

    def test_sync_rejects_get_and_enforces_change_permission(self):
        self.assertEqual(self.client.get(self.sync_url()).status_code, 405)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(self.change_url()).status_code, 200)
        self.assertEqual(self.client.post(self.sync_url()).status_code, 403)
        self.movie.refresh_from_db()
        self.assertIsNone(self.movie.imdb_sync_requested_at)
        self.client.force_login(self.member)
        self.assertEqual(self.client.post(self.sync_url()).status_code, 302)
        self.movie.refresh_from_db()
        self.assertIsNone(self.movie.imdb_sync_requested_at)

    def test_per_object_permission_is_checked_on_sync_route(self):
        with patch.object(MovieAdmin, 'has_change_permission', return_value=False):
            self.assertEqual(self.client.post(self.sync_url()).status_code, 403)
        self.movie.refresh_from_db()
        self.assertIsNone(self.movie.imdb_sync_requested_at)

    def test_sync_requires_csrf_even_for_an_authorized_admin(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        page = client.get(self.change_url())
        self.assertEqual(page.status_code, 200)
        self.assertEqual(client.post(self.sync_url()).status_code, 403)
        self.movie.refresh_from_db()
        self.assertIsNone(self.movie.imdb_sync_requested_at)
        token = client.cookies[settings.CSRF_COOKIE_NAME].value
        self.assertEqual(client.post(self.sync_url(), HTTP_X_CSRFTOKEN=token).status_code, 302)
        self.movie.refresh_from_db()
        self.assertIsNotNone(self.movie.imdb_sync_requested_at)

    def test_disabled_or_unmapped_titles_are_not_queued(self):
        self.assertEqual(self.client.post(self.sync_url(self.unmapped)).status_code, 302)
        self.unmapped.refresh_from_db()
        self.assertIsNone(self.unmapped.imdb_sync_requested_at)
        with override_settings(IMDB_SYNC_ENABLED=False):
            self.assertEqual(self.client.post(self.sync_url()).status_code, 302)
        self.movie.refresh_from_db()
        self.assertIsNone(self.movie.imdb_sync_requested_at)

    def test_bulk_action_queues_mapped_titles_without_fetching_ratings(self):
        with patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('No network in admin requests')):
            response = self.client.post(reverse('admin:cinema_movie_changelist'), {
                'action': 'queue_selected_imdb', '_selected_action': [self.movie.pk, self.unmapped.pk], 'index': '0',
            })
        self.assertEqual(response.status_code, 302)
        self.movie.refresh_from_db()
        self.unmapped.refresh_from_db()
        self.assertIsNotNone(self.movie.imdb_sync_requested_at)
        self.assertIsNone(self.unmapped.imdb_sync_requested_at)

    def test_changed_id_discards_previous_snapshot_and_queues_new_identity(self):
        response = self.client.post(self.change_url(), self.movie_data(imdb_id='tt0433696'))
        self.assertEqual(response.status_code, 302)
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.imdb_id, 'tt0433696')
        self.assertIsNone(self.movie.imdb_rating)
        self.assertIsNone(self.movie.imdb_rating_checked_at)
        self.assertIsNone(self.movie.imdb_rating_votes)
        self.assertIsNone(self.movie.imdb_sync_attempted_at)
        self.assertIsNotNone(self.movie.imdb_sync_requested_at)

    def test_clearing_id_also_clears_the_previous_readonly_score(self):
        response = self.client.post(self.change_url(), self.movie_data(imdb_id=''))
        self.assertEqual(response.status_code, 302)
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.imdb_id, '')
        self.assertIsNone(self.movie.imdb_rating)
        self.assertIsNone(self.movie.imdb_rating_checked_at)
        self.assertIsNone(self.movie.imdb_rating_votes)
        self.assertIsNone(self.movie.imdb_sync_requested_at)

    def test_first_id_on_new_title_is_queued_and_manual_score_payload_is_ignored(self):
        response = self.client.post(reverse('admin:cinema_movie_add'), self.movie_data(
            title='New identity', slug='new-imdb-identity', imdb_rating='9.9',
            imdb_rating_checked_at='2020-01-01', imdb_rating_source='manual'))
        self.assertEqual(response.status_code, 302)
        movie = Movie.objects.get(slug='new-imdb-identity')
        self.assertIsNotNone(movie.imdb_sync_requested_at)
        self.assertIsNone(movie.imdb_rating)
        self.assertIsNone(movie.imdb_rating_checked_at)

    def test_legacy_metadata_posts_preserve_existing_series_rating_scope(self):
        Movie.objects.filter(pk=self.movie.pk).update(kind='series', imdb_rating_scope='series')
        self.movie.refresh_from_db()
        for value in (None, ''):
            with self.subTest(submitted_scope=value):
                data = self.movie_data(title='Renamed series metadata', kind='series')
                if value is None:
                    data.pop('imdb_rating_scope')
                else:
                    data['imdb_rating_scope'] = value
                response = self.client.post(self.change_url(), data)
                self.assertEqual(response.status_code, 302)
                self.movie.refresh_from_db()
                self.assertEqual(self.movie.title, 'Renamed series metadata')
                self.assertEqual(self.movie.imdb_rating_scope, 'series')
                self.assertEqual(self.movie.imdb_rating_label, 'Điểm IMDb của toàn bộ loạt phim')
                self.assertEqual(self.movie.imdb_rating, Decimal('6.4'))
                self.assertEqual(self.movie.imdb_rating_votes, 120)
                self.assertIsNone(self.movie.imdb_sync_requested_at)

    def test_new_title_without_submitted_rating_scope_uses_title_default(self):
        data = self.movie_data(title='Legacy new title', slug='legacy-new-title', imdb_id='')
        data.pop('imdb_rating_scope')
        response = self.client.post(reverse('admin:cinema_movie_add'), data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Movie.objects.get(slug='legacy-new-title').imdb_rating_scope, 'title')

    def test_metadata_save_preserves_worker_snapshot_changed_after_form_validation(self):
        original_save = MovieAdmin.save_model

        def finish_sync(model_admin, request, obj, form, change):
            Movie.objects.filter(pk=obj.pk).update(imdb_rating=Decimal('7.3'), imdb_rating_votes=987,
                                                   imdb_rating_checked_at=timezone.localdate(),
                                                   imdb_sync_attempted_at=timezone.now(), poster_clicks=42)
            original_save(model_admin, request, obj, form, change)

        with patch.object(MovieAdmin, 'save_model', finish_sync):
            response = self.client.post(self.change_url(), self.movie_data(title='Renamed metadata'))
        self.assertEqual(response.status_code, 302)
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.title, 'Renamed metadata')
        self.assertEqual(self.movie.imdb_rating, Decimal('7.3'))
        self.assertEqual(self.movie.imdb_rating_votes, 987)
        self.assertEqual(self.movie.imdb_rating_checked_at, timezone.localdate())
        self.assertEqual(self.movie.poster_clicks, 42)
