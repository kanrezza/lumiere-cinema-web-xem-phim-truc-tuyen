"""Director credits reuse person editing while retaining separate permissions."""
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from .models import Actor, Director, Movie, User
from .studio import build_dashboard_context, build_navigation


class DirectorMetadataTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('director-admin', 'director-admin@example.invalid', 'Test-password-2026!')
        cls.staff = User.objects.create_user('director-staff', 'director-staff@example.invalid', is_staff=True)
        cls.director = Director.objects.create(name='Đạo diễn thử', bio='Biography')
        cls.movie = Movie.objects.create(title='Director credit', slug='director-credit', description='Description')

    def grant(self, *permissions):
        self.staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='cinema', codename__in=permissions,
        ))
        self.staff = User.objects.get(pk=self.staff.pk)
        return self.staff

    def test_director_names_normalize_without_losing_partial_save_behavior(self):
        self.assertEqual(self.director.search_name, 'dao dien thu')
        self.director.bio = 'Updated biography'
        self.director.save(update_fields=['bio'])
        self.director.refresh_from_db()
        self.assertEqual(self.director.search_name, 'dao dien thu')
        self.director.name = 'Đạo diễn mới'
        self.director.save(update_fields=['name'])
        self.director.refresh_from_db()
        self.assertEqual(self.director.search_name, 'dao dien moi')

    def test_movie_can_credit_multiple_directors_without_changing_actor_credits(self):
        second = Director.objects.create(name='Second director')
        actor = Actor.objects.create(name='Performer')
        self.movie.actors.add(actor)
        self.movie.directors.add(self.director, second)
        self.movie.directors.add(self.director)
        self.assertEqual(set(self.movie.directors.all()), {self.director, second})
        self.assertEqual(list(self.movie.actors.all()), [actor])
        self.director.delete()
        self.assertEqual(list(self.movie.directors.all()), [second])
        self.assertTrue(Movie.objects.filter(pk=self.movie.pk).exists())

    def test_actor_permission_does_not_grant_director_inventory_or_edits(self):
        staff = self.grant('view_actor', 'change_actor')
        self.client.force_login(staff)
        self.assertEqual(self.client.get(reverse('admin:cinema_director_changelist')).status_code, 403)
        self.assertEqual(self.client.get(reverse('admin:cinema_director_add')).status_code, 403)
        self.assertEqual(self.client.post(reverse('admin:cinema_director_change', args=[self.director.pk]), {
            'name': 'Unauthorized rename', 'bio': '',
        }).status_code, 403)
        self.assertNotIn('Đạo diễn', [item['label'] for section in build_navigation(staff) for item in section['items']])
        self.director.refresh_from_db()
        self.assertEqual(self.director.name, 'Đạo diễn thử')

    def test_director_editor_can_create_update_and_search_without_actor_access(self):
        staff = self.grant('view_director', 'add_director', 'change_director')
        self.client.force_login(staff)
        added = self.client.post(reverse('admin:cinema_director_add'), {'name': 'Nguyễn Văn An', 'bio': 'Reviewed biography'})
        self.assertEqual(added.status_code, 302)
        director = Director.objects.get(name='Nguyễn Văn An')
        self.assertEqual(director.search_name, 'nguyen van an')
        changed = self.client.post(reverse('admin:cinema_director_change', args=[director.pk]), {
            'name': 'Nguyễn Văn Bình', 'bio': 'Edited biography',
        })
        self.assertEqual(changed.status_code, 302)
        response = self.client.get(reverse('admin:cinema_director_changelist'), {'q': 'nguyen van binh'})
        self.assertEqual(list(response.context['cl'].result_list), [Director.objects.get(pk=director.pk)])
        self.assertEqual(self.client.get(reverse('admin:cinema_actor_changelist')).status_code, 403)
        context = build_dashboard_context(staff)
        self.assertTrue(context['dashboard_available'])
        self.assertIsNone(context['users_count'])
        self.assertIsNone(context['revenue'])

    def test_view_only_director_permission_does_not_allow_writes(self):
        self.client.force_login(self.grant('view_director'))
        url = reverse('admin:cinema_director_change', args=[self.director.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, {'name': 'Unauthorized', 'bio': ''}).status_code, 403)
        items = [item for section in build_navigation(self.staff) for item in section['items']]
        self.assertIn(reverse('admin:cinema_director_changelist'), [item['url'] for item in items])
        self.assertEqual([item['label'] for item in items], ['Tổng quan', 'Đạo diễn'])

    def test_add_only_director_navigation_opens_add_form_without_inventory(self):
        staff = self.grant('add_director')
        self.client.force_login(staff)
        items = [item for section in build_navigation(staff) for item in section['items']]
        self.assertEqual(items[-1]['url'], reverse('admin:cinema_director_add'))
        self.assertEqual(self.client.get(items[-1]['url']).status_code, 200)
        self.assertEqual(self.client.get(reverse('admin:cinema_director_changelist')).status_code, 403)

    def test_movie_admin_writes_director_relations_and_normalized_search_finds_film(self):
        self.client.force_login(self.admin)
        url = reverse('admin:cinema_movie_change', args=[self.movie.pk])
        response = self.client.get(url)
        self.assertEqual(response.context['adminform'].form.fields['directors'].label, 'Đạo diễn')
        self.assertContains(response, 'data-field-name="directors"')
        response = self.client.post(url, {
            'title': self.movie.title, 'slug': self.movie.slug, 'description': self.movie.description,
            'kind': 'movie', 'year': 2026, 'country': 'Việt Nam', 'artwork': 'orbit',
            'directors': [str(self.director.pk)],
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(list(self.movie.directors.all()), [self.director])
        self.movie.directors.add(Director.objects.create(name='Đạo diễn thứ hai'))
        listed = self.client.get(reverse('admin:cinema_movie_changelist'), {'q': 'dao dien'})
        self.assertEqual(list(listed.context['cl'].result_list), [self.movie])

    def test_director_autocomplete_enforces_target_permission_and_searches_without_accents(self):
        params = {'app_label': 'cinema', 'model_name': 'movie', 'field_name': 'directors', 'term': 'dao dien thu'}
        url = reverse('admin:autocomplete')
        self.client.force_login(self.grant('view_movie', 'view_actor'))
        self.assertEqual(self.client.get(url, params).status_code, 403)
        self.client.force_login(self.grant('view_director'))
        response = self.client.get(url, params)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['results'], [{'id': str(self.director.pk), 'text': 'Đạo diễn thử'}])
