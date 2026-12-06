"""One active nomination round per room and one ballot per member."""
from django.db import models


class RoomFilmPoll(models.Model):
    room = models.OneToOneField('cinema.Room', on_delete=models.CASCADE, related_name='film_poll')
    round_number = models.PositiveIntegerField(default=1)
    selected_episode = models.ForeignKey('cinema.Episode', null=True, blank=True, on_delete=models.SET_NULL)


class RoomFilmNomination(models.Model):
    poll = models.ForeignKey(RoomFilmPoll, on_delete=models.CASCADE, related_name='nominations')
    episode = models.ForeignKey('cinema.Episode', on_delete=models.CASCADE)
    proposed_by = models.ForeignKey('cinema.Membership', on_delete=models.SET_NULL, null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['poll', 'episode'], name='unique_room_poll_episode')]


class RoomFilmVote(models.Model):
    member = models.OneToOneField('cinema.Membership', on_delete=models.CASCADE)
    nomination = models.ForeignKey(RoomFilmNomination, on_delete=models.CASCADE, related_name='votes')
