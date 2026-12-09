"""Viewers can read and write comments on the watch page and stay with the player."""

from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from .models import Comment, Episode, Movie, Room, User
from .views.playback import WATCH_PAGE_COMMENTS


class WatchDiscussionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user('watch-talk-viewer', 'watch-talk-viewer@example.test')
        cls.other = User.objects.create_user('watch-talk-other', 'watch-talk-other@example.test')
        cls.movie = Movie.objects.create(title='Phim bình luận', slug='watch-talk-film', published=True)
        cls.episode = Episode.objects.create(movie=cls.movie, number=1, title='Bản đầy đủ', status='ready', duration=600)
        cls.watch_url = reverse('watch', args=[cls.episode.pk])
        cls.comment_url = reverse('comment', args=[cls.movie.pk])
        cls.film_discussion = reverse('movie', args=[cls.movie.slug]) + '#discussion'

    def setUp(self):
        self.client.force_login(self.viewer)

    def test_watch_page_has_a_comment_box_that_returns_to_the_player(self):
        page = self.client.get(self.watch_url)
        self.assertContains(page, '<section class="movie-discussion watch-discussion" id="discussion"')
        self.assertContains(page, f'action="{self.comment_url}" class="movie-comment-composer"')
        self.assertContains(page, f'name="next" value="{self.watch_url}"', count=2)  # Stars and comment box.
        self.assertContains(page, 'Chưa có bình luận.')
        self.assertContains(page, '<a href="#discussion">Bình luận (0)</a>')
        self.assertContains(page, 'movie-discussion.css')
        for template_note in ('{#', '#}', 'next_url', 'more_url'):
            self.assertNotContains(page, template_note)

    def test_posting_from_the_watch_page_returns_to_its_discussion(self):
        response = self.client.post(self.comment_url, {'content': 'Cảnh cuối rất đẹp.', 'next': self.watch_url})
        self.assertRedirects(response, self.watch_url + '#discussion', fetch_redirect_response=False)
        page = self.client.get(self.watch_url)
        self.assertContains(page, '<p>Cảnh cuối rất đẹp.</p>')
        self.assertContains(page, '<h2 id="watch-discussion-title">Bình luận <span>1</span></h2>')

    def test_comments_awaiting_review_are_shown_only_to_their_author(self):
        pending = Comment.objects.create(user=self.viewer, movie=self.movie, content='Đang chờ.', moderation_status=Comment.Status.PENDING)
        page = self.client.get(self.watch_url)
        self.assertContains(page, 'Bình luận của bạn đang chờ duyệt')
        self.assertContains(page, f'action="{reverse("delete_comment", args=[pending.pk])}"')
        self.assertContains(page, 'Bình luận (0)')

        self.client.force_login(self.other)
        self.assertNotContains(self.client.get(self.watch_url), 'Đang chờ.')

    def test_removing_from_the_watch_page_returns_to_its_discussion(self):
        mine = Comment.objects.create(user=self.viewer, movie=self.movie, content='Của tôi.')
        theirs = Comment.objects.create(user=self.other, movie=self.movie, content='Của bạn ấy.')
        self.assertContains(self.client.get(self.watch_url), 'Xóa bình luận', count=1)

        response = self.client.post(reverse('delete_comment', args=[mine.pk]), {'next': self.watch_url})
        self.assertRedirects(response, self.watch_url + '#discussion', fetch_redirect_response=False)
        self.assertFalse(Comment.objects.filter(pk=mine.pk).exists())
        self.assertEqual(self.client.post(reverse('delete_comment', args=[theirs.pk]), {'next': self.watch_url}).status_code, 403)

        moderator = User.objects.create_user('watch-talk-mod', 'watch-talk-mod@example.test', is_staff=True)
        moderator.user_permissions.add(Permission.objects.get(codename='delete_comment'))
        self.client.force_login(moderator)
        response = self.client.post(reverse('delete_comment', args=[theirs.pk]), {'next': self.watch_url})
        self.assertRedirects(response, self.watch_url + '#discussion', fetch_redirect_response=False)

    def test_watch_page_shows_the_newest_comments_and_links_to_the_rest(self):
        for number in range(WATCH_PAGE_COMMENTS + 2):
            Comment.objects.create(user=self.other, movie=self.movie, content=f'Bình luận số {number}.')
        Comment.objects.create(user=self.other, movie=self.movie, content='Bị ẩn.', moderation_status=Comment.Status.HIDDEN)

        page = self.client.get(self.watch_url)
        self.assertContains(page, '<article class="movie-comment">', count=WATCH_PAGE_COMMENTS)
        self.assertContains(page, f'Bình luận số {WATCH_PAGE_COMMENTS + 1}.')
        self.assertNotContains(page, 'Bình luận số 0.')
        self.assertNotContains(page, 'Bị ẩn.')
        self.assertContains(page, f'href="{self.film_discussion}">Xem tất cả {WATCH_PAGE_COMMENTS + 2} bình luận')

        film = self.client.get(reverse('movie', args=[self.movie.slug]))
        self.assertContains(film, '<article class="movie-comment">', count=WATCH_PAGE_COMMENTS + 2)
        self.assertNotContains(film, 'movie-comments-more')
        self.assertNotContains(film, 'name="next"')

    def test_comment_forms_never_redirect_off_site(self):
        for destination in ('https://evil.example/', '//evil.example/', '/\\evil.example/', ''):
            with self.subTest(destination=destination):
                response = self.client.post(self.comment_url, {'content': 'Một dòng.', 'next': destination})
                self.assertRedirects(response, self.film_discussion, fetch_redirect_response=False)
                mine = Comment.objects.filter(user=self.viewer).latest('pk')
                response = self.client.post(reverse('delete_comment', args=[mine.pk]), {'next': destination})
                self.assertRedirects(response, self.film_discussion, fetch_redirect_response=False)


class WatchTogetherButtonTests(TestCase):
    """The watch page no longer carries a room form; one button opens a room with the film."""

    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user('watch-room-viewer', 'watch-room-viewer@example.test')
        cls.movie = Movie.objects.create(title='Phim xem chung', slug='watch-room-film', published=True)
        cls.episode = Episode.objects.create(movie=cls.movie, number=1, title='Bản đầy đủ', status='ready', duration=600)

    def test_watch_with_friends_opens_a_room_for_this_film_in_one_click(self):
        self.client.force_login(self.viewer)
        page = self.client.get(reverse('watch', args=[self.episode.pk]))
        self.assertNotContains(page, 'Mời bạn bè vào buổi chiếu')
        self.assertNotContains(page, 'watch-together')
        self.assertNotContains(page, 'name="password"')
        self.assertContains(page, f'<form method="post" action="{reverse("create_room", args=[self.episode.pk])}" class="watch-room-form">')

        response = self.client.post(reverse('create_room', args=[self.episode.pk]))
        room = Room.objects.get(host=self.viewer)
        self.assertRedirects(response, reverse('room', args=[room.pk]), fetch_redirect_response=False)
        self.assertEqual((room.episode_id, room.name, room.password_hash), (self.episode.pk, self.movie.title, ''))
