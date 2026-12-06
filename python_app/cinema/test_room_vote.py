"""Public room ballot flows, entitlement checks and playlist ordering."""
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import Episode, Membership, Movie, Room, RoomPlaylistItem, User


@override_settings(
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'],
)
class RoomFilmVoteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.host = User.objects.create_user('vote-host', 'vote-host@example.test', is_staff=True)
        cls.guest = User.objects.create_user('vote-guest', 'vote-guest@example.test')
        cls.outsider = User.objects.create_user('vote-outsider', 'vote-outsider@example.test')
        cls.current, cls.next, cls.later, cls.vip = [
            Episode.objects.create(
                movie=Movie.objects.create(title=name, slug=slug, published=True, is_vip=vip),
                status='ready', duration=180,
            )
            for name, slug, vip in [
                ('Phim đang chiếu', 'vote-current', False), ('Tom và Jerry', 'vote-next', False),
                ('Big Buck Bunny', 'vote-later', False), ('Phim riêng VIP', 'vote-vip', True),
            ]
        ]
        cls.room = Room.objects.create(host=cls.host, episode=cls.current, name='Chọn phim tiếp')
        Membership.objects.create(room=cls.room, user=cls.host)
        Membership.objects.create(room=cls.room, user=cls.guest)
        RoomPlaylistItem.objects.create(room=cls.room, episode=cls.current, position=1)
        RoomPlaylistItem.objects.create(room=cls.room, episode=cls.later, position=2)

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.host_client, self.guest_client, self.outsider_client = Client(), Client(), Client()
        for client, user in zip((self.host_client, self.guest_client, self.outsider_client),
                                (self.host, self.guest, self.outsider)):
            client.force_login(user)
        self.url = reverse('room_vote', args=[self.room.pk])

    def command(self, client, action, round_number=1, **fields):
        return client.post(self.url, {'action': action, 'round_number': round_number, **fields},
                           HTTP_ACCEPT='application/json')

    def nominate(self, client, episode):
        response = self.command(client, 'nominate', episode=episode.pk)
        self.assertEqual(response.status_code, 200)
        return next(entry['id'] for entry in response.json()['nominations'] if entry['episode_id'] == episode.pk)

    def test_one_vote_per_member_and_host_queues_the_winner_next(self):
        earlier = self.nominate(self.guest_client, self.later)
        winner = self.nominate(self.host_client, self.next)
        self.assertEqual(self.nominate(self.guest_client, self.next), winner)
        first_vote = self.command(self.guest_client, 'vote', nomination=earlier).json()
        self.assertEqual(first_vote['nominations'][0]['score'], 1)
        self.command(self.host_client, 'vote', nomination=winner)
        changed = self.command(self.guest_client, 'vote', nomination=winner).json()
        self.assertEqual([(item['id'], item['score']) for item in changed['nominations']], [(winner, 2), (earlier, 0)])
        self.assertEqual(changed['my_nomination'], winner)
        self.assertEqual(self.command(self.guest_client, 'select', nomination=winner).status_code, 403)
        self.assertEqual(self.command(self.host_client, 'select', nomination=earlier).status_code, 409)
        response = self.command(self.host_client, 'select', nomination=winner)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['selected']['title'], self.next.movie.title)
        self.assertEqual(response.json()['nominations'], [])
        self.assertEqual(response.json()['round_number'], 2)
        self.room.refresh_from_db()
        self.assertEqual(self.room.episode_id, self.current.pk)
        self.assertEqual(self.room.media_version, 1)
        self.assertEqual(self.room.playlist_version, 2)
        self.assertEqual(list(self.room.playlist_items.values_list('episode_id', flat=True)),
                         [self.current.pk, self.next.pk, self.later.pk])
        self.assertEqual(self.command(self.guest_client, 'vote', nomination=winner).status_code, 409)

    def test_membership_and_playback_entitlement_apply_to_ballot(self):
        self.assertEqual(Client().get(self.url).status_code, 302)
        self.assertEqual(self.outsider_client.get(self.url).status_code, 404)
        self.assertEqual(self.command(self.outsider_client, 'nominate', episode=self.next.pk).status_code, 404)
        self.assertEqual(self.command(self.guest_client, 'nominate', episode=self.vip.pk).status_code, 403)
        self.assertEqual(self.command(self.host_client, 'nominate', episode=self.current.pk).status_code, 400)
        nominee = self.nominate(self.host_client, self.vip)
        guest_view = self.guest_client.get(self.url).json()['nominations'][0]
        self.assertFalse(guest_view['can_vote'])
        self.assertEqual(self.command(self.guest_client, 'vote', nomination=nominee).status_code, 403)
        Membership.objects.filter(room=self.room, user=self.guest).update(banned=True, active=False)
        self.assertEqual(self.guest_client.get(self.url).status_code, 404)

    def test_unavailable_titles_and_departed_voters_do_not_decide_result(self):
        first = self.nominate(self.guest_client, self.next)
        second = self.nominate(self.guest_client, self.later)
        self.command(self.guest_client, 'vote', nomination=first)
        self.command(self.host_client, 'vote', nomination=second)
        Membership.objects.filter(room=self.room, user=self.guest).update(active=False)
        state = self.host_client.get(self.url).json()['nominations']
        self.assertEqual([(item['id'], item['score']) for item in state], [(second, 1), (first, 0)])
        self.later.movie.published = False
        self.later.movie.save(update_fields=['published'])
        self.assertEqual(self.command(self.host_client, 'select', nomination=second).status_code, 409)
        self.assertEqual(self.host_client.get(self.url).json()['nominations'][0]['id'], first)

    def test_nomination_picker_renders_csrf_protected_submit_to_ballot(self):
        picker = self.guest_client.get(reverse('room_selection', args=[self.room.pk]), {'vote': 1})
        self.assertContains(picker, 'data-room-vote-selection')
        self.assertContains(picker, f'action="{self.url}"')
        self.assertNotContains(picker, self.vip.movie.title)
        self.assertNotContains(picker, self.current.movie.title)
        with_csrf = Client(enforce_csrf_checks=True)
        with_csrf.force_login(self.guest)
        self.assertEqual(self.command(with_csrf, 'nominate', episode=self.next.pk).status_code, 403)
