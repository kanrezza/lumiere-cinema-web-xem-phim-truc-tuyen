"""Language changes belong to one account and remain local to each request."""
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.core.cache import cache
from django.http import HttpResponse
from django.test import Client, RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import translation

from .language_preferences import LanguagePreferenceMiddleware
from .models import User


class InterfaceLanguageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user('language-viewer', 'language-viewer@example.test', 'Test-language-482!')
        cls.other = User.objects.create_user('language-other', 'language-other@example.test', 'Test-language-572!')

    def setUp(self):
        cache.clear()
        self.client.force_login(self.viewer)

    def test_default_and_profile_form_start_in_vietnamese(self):
        response = self.client.get(reverse('profile'))
        self.assertEqual(self.viewer.interface_language, 'vi')
        self.assertEqual(response['Content-Language'], 'vi')
        self.assertEqual(response.context['language_form'].initial['language'], 'vi')
        self.assertEqual(response.context['LANGUAGE_CODE'], 'vi')

    def test_change_updates_only_current_account_and_sets_preference_cookie(self):
        response = self.client.post(reverse('profile_language'), {
            'language': 'en', 'user': self.other.pk, 'interface_language': 'vi', 'is_staff': 'on',
        })
        self.assertRedirects(response, reverse('profile') + '#language', fetch_redirect_response=False)
        self.assertEqual(response['Content-Language'], 'en')
        self.viewer.refresh_from_db()
        self.other.refresh_from_db()
        self.assertEqual(self.viewer.interface_language, 'en')
        self.assertEqual(self.other.interface_language, 'vi')
        self.assertFalse(self.viewer.is_staff)
        cookie = response.cookies[settings.LANGUAGE_COOKIE_NAME]
        self.assertEqual(cookie.value, 'en')
        self.assertEqual(cookie['samesite'], 'Lax')
        self.assertTrue(cookie['httponly'])
        self.assertEqual(cookie['path'], '/')

    def test_saved_language_wins_over_stale_cookie_in_a_new_session(self):
        self.client.post(reverse('profile_language'), {'language': 'en'})
        self.viewer.refresh_from_db()
        second = Client()
        second.force_login(self.viewer)
        second.cookies[settings.LANGUAGE_COOKIE_NAME] = 'vi'
        response = second.get(reverse('profile'))
        self.assertEqual(response['Content-Language'], 'en')
        self.assertEqual(response.wsgi_request.LANGUAGE_CODE, 'en')
        self.assertEqual(response.context['language_form'].initial['language'], 'en')
        self.assertEqual(response.cookies[settings.LANGUAGE_COOKIE_NAME].value, 'en')
        self.assertIn('Cookie', response.get('Vary', ''))

    def test_switching_back_and_profile_edits_preserve_unrelated_fields(self):
        self.client.post(reverse('profile_language'), {'language': 'en'})
        response = self.client.post(reverse('profile'), {
            'first_name': 'Lan', 'last_name': 'Tran', 'bio': 'A personal biography.',
            'interface_language': 'vi',
        })
        self.assertEqual(response.status_code, 200)
        self.viewer.refresh_from_db()
        self.assertEqual(self.viewer.interface_language, 'en')
        self.assertEqual(self.viewer.bio, 'A personal biography.')
        self.client.post(reverse('profile_language'), {'language': 'vi'})
        self.viewer.refresh_from_db()
        self.assertEqual(self.viewer.interface_language, 'vi')
        self.assertEqual(self.viewer.first_name, 'Lan')

    def test_invalid_language_does_not_change_preference(self):
        User.objects.filter(pk=self.viewer.pk).update(interface_language='en')
        for value in ('', 'fr', 'EN', 'vi-vn', '<script>'):
            with self.subTest(value=value):
                response = self.client.post(reverse('profile_language'), {'language': value})
                self.assertEqual(response.status_code, 400)
                self.assertIn('language', response.context['language_form'].errors)
                self.assertEqual(response['Content-Language'], 'en')
                self.viewer.refresh_from_db()
                self.assertEqual(self.viewer.interface_language, 'en')

    def test_post_login_and_csrf_are_required(self):
        self.assertEqual(self.client.get(reverse('profile_language')).status_code, 405)
        guest = Client()
        self.assertEqual(guest.post(reverse('profile_language'), {'language': 'en'}).status_code, 302)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.viewer)
        self.assertEqual(strict.post(reverse('profile_language'), {'language': 'en'}).status_code, 403)
        self.viewer.refresh_from_db()
        self.assertEqual(self.viewer.interface_language, 'vi')

    def test_redirect_accepts_local_destination_and_rejects_external_url(self):
        local = reverse('library') + '?status=all#saved-films'
        response = self.client.post(reverse('profile_language'), {'language': 'en', 'next': local})
        self.assertEqual(response.url, local)
        for destination in ('https://outside.example/', '//outside.example/', 'javascript:alert(1)'):
            with self.subTest(destination=destination):
                response = self.client.post(reverse('profile_language'), {'language': 'vi', 'next': destination})
                self.assertEqual(response.url, reverse('profile') + '#language')

    def test_guests_use_supported_cookie_or_vietnamese_default(self):
        guest = Client()
        response = guest.get(reverse('login'), HTTP_ACCEPT_LANGUAGE='en-US,en;q=.9')
        self.assertEqual(response['Content-Language'], 'vi')
        guest.cookies[settings.LANGUAGE_COOKIE_NAME] = 'en'
        self.assertEqual(guest.get(reverse('login'))['Content-Language'], 'en')
        guest.cookies[settings.LANGUAGE_COOKIE_NAME] = 'fr'
        self.assertEqual(guest.get(reverse('login'))['Content-Language'], 'vi')

    def test_logout_keeps_interface_choice_for_guest_pages(self):
        self.client.post(reverse('profile_language'), {'language': 'en'})
        self.client.post(reverse('logout'))
        response = self.client.get(reverse('login'))
        self.assertEqual(response['Content-Language'], 'en')


class LanguageRequestIsolationTests(SimpleTestCase):
    def test_locale_is_restored_after_success_or_exception(self):
        request = RequestFactory().get('/')
        request.user = AnonymousUser()
        request.COOKIES[settings.LANGUAGE_COOKIE_NAME] = 'en'

        def success(current_request):
            self.assertEqual(translation.get_language(), 'en')
            return HttpResponse(current_request.LANGUAGE_CODE)

        def failure(current_request):
            self.assertEqual(translation.get_language(), 'en')
            raise RuntimeError('Failure inside an English request')

        with translation.override('vi'):
            response = LanguagePreferenceMiddleware(success)(request)
            self.assertEqual(response.content, b'en')
            self.assertEqual(translation.get_language(), 'vi')
            with self.assertRaises(RuntimeError):
                LanguagePreferenceMiddleware(failure)(request)
            self.assertEqual(translation.get_language(), 'vi')
