"""Staff history filtering shares the public premiere's effective clock."""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Episode, Movie, Premiere, User


class PremiereAdminHistoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('premiere-history-admin', 'premiere-history-admin@example.invalid', 'Test-password-2026!')
        cls.staff = User.objects.create_user('premiere-history-staff', 'premiere-history-staff@example.invalid', is_staff=True)
        movie = Movie.objects.create(title='History film', slug='history-admin-film', published=True)
        episode = Episode.objects.create(movie=movie, title='Film', duration=120, status='ready')
        now = timezone.now()
        cls.natural_end = Premiere.objects.create(title='Naturally ended', episode=episode, scheduled_at=now-timedelta(hours=1), status='live')
        cls.manual_end = Premiere.objects.create(title='Manually ended', episode=episode, scheduled_at=now-timedelta(minutes=2), ended_at=now-timedelta(minutes=1), status='ended')
        cls.live = Premiere.objects.create(title='Live', episode=episode, scheduled_at=now-timedelta(seconds=10), status='live')
        cls.future = Premiere.objects.create(title='Scheduled', episode=episode, scheduled_at=now+timedelta(hours=1))
        cls.cancelled = Premiere.objects.create(title='Cancelled', episode=episode, scheduled_at=now+timedelta(hours=2), ended_at=now, status='cancelled')

    def setUp(self):
        self.client.force_login(self.admin)

    def test_phase_filter_includes_natural_and_manually_ended_screenings(self):
        response = self.client.get(reverse('admin:cinema_premiere_changelist'), {'phase': 'ended'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(item.pk for item in response.context['cl'].result_list), {self.natural_end.pk, self.manual_end.pk})
        self.assertContains(response, 'Kết thúc')

    def test_phase_filters_do_not_mix_live_future_and_cancelled(self):
        for phase, expected in [('live', self.live), ('scheduled', self.future), ('cancelled', self.cancelled)]:
            with self.subTest(phase=phase):
                response = self.client.get(reverse('admin:cinema_premiere_changelist'), {'phase': phase})
                self.assertEqual(response.status_code, 200)
                self.assertEqual([item.pk for item in response.context['cl'].result_list], [expected.pk])

    def test_history_fields_are_read_only_and_live_controls_cannot_edit_old_screenings(self):
        response = self.client.get(reverse('admin:cinema_premiere_change', args=[self.natural_end.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Giờ bắt đầu theo đồng hồ chiếu')
        self.assertNotIn('screening_start', response.context['adminform'].form.fields)
        self.assertNotIn('screening_finish', response.context['adminform'].form.fields)

    def test_ordinary_staff_cannot_open_history_without_broadcast_permission(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse('admin:cinema_premiere_changelist'), {'phase': 'ended'})
        self.assertEqual(response.status_code, 403)
