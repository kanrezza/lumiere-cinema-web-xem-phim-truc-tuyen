"""Shared page headings and menus for viewers, shared navigation inside Studio, and one colour source."""

import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import Permission
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .models import Movie, User
from .studio import build_navigation


class ViewerHeadingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user('heading-viewer', 'heading-viewer@example.test')

    def test_viewer_pages_use_the_shared_heading(self):
        self.client.force_login(self.viewer)
        pages = [
            reverse('library'), reverse('movie_requests'), reverse('notifications'), reverse('rooms'),
            reverse('collections'), reverse('premieres'), reverse('actors'), reverse('privacy_policy'),
            reverse('account_privacy'), reverse('catalog') + '?kind=movie',
        ]
        for url in pages:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'page-heading.css')
                self.assertContains(response, 'page-heading"', count=1)

    def test_welcome_page_uses_the_same_menu_as_the_catalog(self):
        menu = re.compile(r'<nav class="main-nav[^"]*".*?</nav>', re.S)
        links = lambda html: re.findall(r'href="([^"#]+)"', menu.search(html).group(0))
        for client_user in (None, self.viewer):
            with self.subTest(signed_in=bool(client_user)):
                if client_user:
                    self.client.force_login(client_user)
                welcome = self.client.get(reverse('landing')).content.decode()
                catalog = self.client.get(reverse('catalog')).content.decode()
                self.assertEqual(links(welcome), links(catalog))
                self.assertNotIn('href="#discover"', menu.search(welcome).group(0))

    def test_narrow_pages_keep_the_shared_left_edge(self):
        self.client.force_login(self.viewer)
        self.assertContains(self.client.get(reverse('notifications')), 'inbox-page page-width-reading')
        self.assertContains(self.client.get(reverse('movie_requests')), 'request-page page-width-medium')
        self.assertContains(self.client.get(reverse('rooms')), 'rooms-page page-width-medium')


class StudioVideoTabsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user('tabs-viewer', 'tabs-viewer@example.test', is_staff=True)
        cls.viewer.user_permissions.add(Permission.objects.get(codename='view_episode'))
        cls.editor = User.objects.create_user('tabs-editor', 'tabs-editor@example.test', is_staff=True)
        cls.editor.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='cinema', codename__in=('view_episode', 'change_episode'),
        ))

    def test_every_video_page_shares_one_tab_bar(self):
        self.client.force_login(self.editor)
        names = ['video_center', 'video_batch_intake', 'video_storage', 'intro_suggestions', 'playback_stats']
        for name in names:
            with self.subTest(page=name):
                response = self.client.get(reverse(f'admin:{name}'))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'class="studio-tabs"', count=1)
                tabs = re.search(r'<nav class="studio-tabs".*?</nav>', response.content.decode(), re.S).group(0)
                self.assertEqual(tabs.count('aria-current="page"'), 1)
                self.assertIn(f'href="{reverse(f"admin:{name}")}" aria-current="page"', tabs)
                for other in names:
                    self.assertIn(f'href="{reverse(f"admin:{other}")}"', tabs)
                self.assertContains(response, 'LUMIÈRE STUDIO')
                self.assertNotContains(response, 'svs-back')
                self.assertNotContains(response, 'svb-back')
                if name != 'video_center':
                    self.assertContains(
                        response, f'&rsaquo; <a href="{reverse("admin:video_center")}">Trung tâm xử lý video</a> &rsaquo;',
                    )

    def test_batch_tab_needs_change_permission(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse('admin:video_storage'))
        self.assertContains(response, 'class="studio-tabs"')
        self.assertNotContains(response, reverse('admin:video_batch_intake'))

    def test_stats_live_under_video_center_and_old_link_redirects(self):
        stats = reverse('admin:playback_stats')
        self.assertTrue(stats.startswith(reverse('admin:video_center')))
        self.client.force_login(self.viewer)
        self.assertRedirects(self.client.get('/admin/playback-stats/?days=7'), stats + '?days=7')
        self.assertEqual(self.client.get(stats).status_code, 200)
        items = [item for section in build_navigation(self.viewer, stats) for item in section['items']]
        video = next(item for item in items if item['url'] == reverse('admin:video_center'))
        self.assertTrue(video['active'])


class StudioFilterPanelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('filters-admin', 'filters-admin@example.test', None)
        Movie.objects.create(title='Phim lọc', slug='filter-movie', is_vip=True)

    def test_filters_collapse_behind_a_translated_toggle(self):
        self.client.force_login(self.admin)
        url = reverse('admin:cinema_movie_changelist')
        response = self.client.get(url)
        self.assertContains(response, 'data-studio-filter-toggle hidden')
        self.assertContains(response, 'id="changelist-filter-body"')
        self.assertContains(response, 'Hiện số lượng')
        self.assertNotContains(response, 'Show counts')
        self.assertNotContains(response, 'Đang áp dụng')

        filtered = self.client.get(url, {'is_vip__exact': '1'})
        self.assertContains(filtered, 'Đang áp dụng')
        self.assertContains(filtered, 'Xóa tất cả bộ lọc')


class StylesheetTests(SimpleTestCase):
    static = Path(settings.BASE_DIR) / 'static'

    def test_colour_tokens_load_before_every_other_stylesheet(self):
        base = (Path(settings.BASE_DIR) / 'templates' / 'base.html').read_text()
        sheets = re.findall(r"\{% static '([\w-]+\.css)' %\}", base)
        self.assertEqual(sheets[0], 'tokens.css')
        self.assertLess(sheets.index('tokens.css'), sheets.index('streaming.css'))

    def test_every_stylesheet_is_used(self):
        """Stylesheets nobody loads drift out of date and mislead whoever edits colours next."""
        sources = [*Path(settings.BASE_DIR, 'templates').rglob('*.html'), *Path(settings.BASE_DIR, 'cinema').rglob('*.py'),
                   *Path(settings.BASE_DIR, 'frontend', 'src').rglob('*.[tv][su]*'), *self.static.glob('*.css')]
        text = {path: path.read_text(errors='ignore') for path in sources}
        unused = [sheet.name for sheet in self.static.glob('*.css')
                  if not any(sheet.name in body for path, body in text.items() if path != sheet)]
        self.assertEqual(unused, [])
