from django.core.exceptions import ValidationError
from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse

from .models import Episode, Movie, User


class EpisodeMarkerTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('marker-admin', 'marker-admin@example.test', 'test-password')
        cls.viewer = User.objects.create_user('marker-viewer', 'marker-viewer@example.test', 'test-password')
        cls.movie = Movie.objects.create(title='Marker fixture', slug='marker-fixture', kind='series', published=True)
        cls.episode = Episode.objects.create(
            movie=cls.movie, number=1, title='First episode', status='ready',
            source='originals/marker-fixture.mp4', duration=160,
        )

    def test_rejects_incomplete_reversed_overlapping_and_out_of_range_markers(self):
        controls = [
            ({'intro_start_seconds': 0}, 'intro_end_seconds'),
            ({'intro_end_seconds': 20}, 'intro_start_seconds'),
            ({'intro_start_seconds': 20, 'intro_end_seconds': 5}, 'intro_end_seconds'),
            ({'intro_start_seconds': 0, 'intro_end_seconds': 160}, 'intro_end_seconds'),
            ({'intro_start_seconds': 0, 'intro_end_seconds': 20, 'credits_start_seconds': 17}, 'credits_start_seconds'),
            ({'credits_start_seconds': 0}, 'credits_start_seconds'),
            ({'credits_start_seconds': 160}, 'credits_start_seconds'),
        ]
        for markers, field in controls:
            with self.subTest(markers=markers):
                episode = Episode(movie=self.movie, number=2, title='Planned', status='planned', duration=160, **markers)
                with self.assertRaises(ValidationError) as raised:
                    episode.full_clean()
                self.assertIn(field, raised.exception.message_dict)

    def test_studio_updates_clearable_markers_and_watch_only_exposes_them_on_demand(self):
        self.client.force_login(self.admin)
        edit_url = reverse('admin:cinema_episode_change', args=[self.episode.pk])
        form = {'movie': self.movie.pk, 'number': 1, 'title': self.episode.title, '_save': 'Save'}
        result = self.client.post(edit_url, {
            **form, 'intro_start_seconds': 0, 'intro_end_seconds': 20, 'credits_start_seconds': 144,
        })
        self.assertEqual(result.status_code, 302)
        self.episode.refresh_from_db()
        self.assertEqual(self.episode.intro_start_seconds, 0)
        self.assertEqual(self.episode.intro_end_seconds, 20)
        self.assertEqual(self.episode.credits_start_seconds, 144)

        self.client.force_login(self.viewer)
        page = self.client.get(reverse('watch', args=[self.episode.pk]))
        self.assertContains(page, 'data-intro-start-seconds="0"')
        self.assertContains(page, 'data-intro-end-seconds="20"')
        self.assertContains(page, 'data-credits-start-seconds="144"')
        for synchronized in ({'room': True}, {'premiere': True, 'premiere_ticket_url': '/ticket/'}):
            with self.subTest(synchronized=synchronized):
                markup = render_to_string('cinema/player.html', {
                    'episode': self.episode, 'user': self.viewer, 'allow_episode_skips': True, **synchronized,
                })
                self.assertNotIn('data-intro-start-seconds', markup)
                self.assertNotIn('data-credits-start-seconds', markup)

        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(edit_url, form).status_code, 302)
        self.episode.refresh_from_db()
        self.assertIsNone(self.episode.intro_start_seconds)
        self.assertIsNone(self.episode.intro_end_seconds)
        self.assertIsNone(self.episode.credits_start_seconds)
