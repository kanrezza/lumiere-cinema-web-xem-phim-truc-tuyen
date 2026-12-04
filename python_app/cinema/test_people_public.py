"""Portraits and public biographies share actor/director publication boundaries."""
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils.html import escape

from .models import Actor, Director, Movie, User


class PublicPeopleProfilesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.public = Movie.objects.create(title='Published film', slug='people-public', description='Public', published=True)
        cls.private = Movie.objects.create(title='Private film', slug='people-private', description='Private')
        cls.actor = Actor.objects.create(name='Đỗ Hải Yến', bio='A longer first paragraph.\n\nA second paragraph.',
                                        photo='people/actor.webp', photo_source='https://commons.wikimedia.org/wiki/File:Actor.jpg',
                                        photo_credit='Photographer · CC BY-SA 4.0', bio_source='https://en.wikipedia.org/wiki/Actor')
        cls.director = Director.objects.create(name='Đặng Nhật Minh', bio='First director paragraph.\n\nSecond director paragraph.',
                                               photo='people/director.webp', photo_source='https://commons.wikimedia.org/wiki/File:Director.jpg',
                                               photo_credit='Director photographer · CC BY 4.0', bio_source='https://en.wikipedia.org/wiki/Director')
        cls.hidden_actor = Actor.objects.create(name='Hidden actor')
        cls.hidden_director = Director.objects.create(name='Hidden director')
        cls.public.actors.add(cls.actor)
        cls.public.directors.add(cls.director)
        cls.private.actors.add(cls.actor, cls.hidden_actor)
        cls.private.directors.add(cls.director, cls.hidden_director)

    def test_both_directories_show_portrait_and_excerpt_without_private_credits(self):
        for kind, person in (('actors', self.actor), ('directors', self.director)):
            with self.subTest(kind=kind):
                html = self.client.get(reverse(kind))
                self.assertEqual(html.status_code, 200)
                self.assertContains(html, person.photo.url)
                self.assertContains(html, reverse('directors'))
                self.assertNotContains(html, 'Hidden actor')
                self.assertNotContains(html, 'Hidden director')
                data = self.client.get(reverse(kind), headers={'X-Lumiere-Directory': 'vue'}).json()
                self.assertEqual(data['kind'], kind)
                self.assertEqual(data['count'], 1)
                self.assertEqual(data['items'][0]['count'], 1)
                self.assertEqual(data['items'][0]['photo'], person.photo.url)
                self.assertIn('paragraph', data['items'][0]['bio'])
                self.assertIsNone(data['addPersonUrl'])

    def test_public_profiles_render_paragraphs_sources_and_only_public_films(self):
        for route, person in (('actor', self.actor), ('director', self.director)):
            with self.subTest(route=route):
                response = self.client.get(reverse(route, args=[person.pk]))
                self.assertContains(response, f'alt="Chân dung {person.name}"')
                self.assertContains(response, person.photo.url)
                self.assertContains(response, person.photo_source)
                self.assertContains(response, person.photo_credit)
                self.assertContains(response, person.bio_source)
                self.assertContains(response, '<p>' + person.bio.split('\n\n')[1] + '</p>', html=True)
                self.assertEqual(list(response.context['movies']), [self.public])
                self.assertNotContains(response, self.private.title)
        for route, person in (('actor', self.hidden_actor), ('director', self.hidden_director)):
            self.assertEqual(self.client.get(reverse(route, args=[person.pk])).status_code, 404)

    def test_empty_portraits_have_initials_and_no_empty_image_source(self):
        self.actor.photo = ''
        self.actor.save(update_fields=['photo'])
        response = self.client.get(reverse('actor', args=[self.actor.pk]))
        self.assertContains(response, 'class="actor-profile-avatar"')
        self.assertNotContains(response, 'class="actor-profile-photo"')
        self.assertNotContains(response, 'src=""')
        data = self.client.get(reverse('actors'), headers={'X-Lumiere-Directory': 'vue'}).json()
        self.assertIsNone(data['items'][0]['photo'])

    def test_biography_name_and_credit_are_plain_escaped_text(self):
        self.director.name = '<script>director</script>'
        self.director.bio = '<script>bio</script>\n\nSecond paragraph.'
        self.director.photo_credit = '<img src=x onerror=alert(1)>'
        self.director.save()
        response = self.client.get(reverse('director', args=[self.director.pk]))
        for value in (self.director.name, '<script>bio</script>', self.director.photo_credit):
            self.assertContains(response, escape(value))
            self.assertNotContains(response, value)

    def test_director_search_normalizes_names_and_pagination_keeps_query(self):
        response = self.client.get(reverse('directors'), {'q': 'DANG NHAT'})
        self.assertEqual(list(response.context['people']), [self.director])
        for number in range(25):
            self.public.directors.add(Director.objects.create(name=f'Nguyễn Director {number:02d}'))
        data = self.client.get(reverse('directors'), {'q': 'nguyen director'}, headers={'X-Lumiere-Directory': 'vue'}).json()
        self.assertEqual(data['count'], 25)
        self.assertEqual(len(data['items']), 24)
        self.assertEqual(data['pagination']['next'], '?q=nguyen+director&page=2')
        final = self.client.get(reverse('directors') + data['pagination']['next'], headers={'X-Lumiere-Directory': 'vue'}).json()
        self.assertEqual([row['name'] for row in final['items']], ['Nguyễn Director 24'])

    def test_add_links_obey_separate_actor_and_director_permissions(self):
        viewer = User.objects.create_user('people-editor')
        viewer.user_permissions.add(Permission.objects.get(content_type__app_label='cinema', codename='add_director'))
        self.client.force_login(viewer)
        director_data = self.client.get(reverse('directors'), headers={'X-Lumiere-Directory': 'vue'}).json()
        actor_data = self.client.get(reverse('actors'), headers={'X-Lumiere-Directory': 'vue'}).json()
        self.assertEqual(director_data['addPersonUrl'], reverse('admin:cinema_director_add'))
        self.assertIsNone(actor_data['addPersonUrl'])
        self.assertIsNone(director_data['addActorUrl'])

    def test_movie_director_credit_opens_public_profile(self):
        response = self.client.get(reverse('movie', args=[self.public.slug]))
        self.assertContains(response, f'href="{reverse("director", args=[self.director.pk])}"')
