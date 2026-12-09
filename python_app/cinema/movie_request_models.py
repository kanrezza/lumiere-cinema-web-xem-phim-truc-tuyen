"""Viewer requests for new catalog titles."""
from hashlib import sha256

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from .search import normalize_search


def request_title_key(title):
    return sha256(normalize_search(title).encode()).hexdigest()


def linked_movie_ready(movie_id):
    from .models import Episode

    return models.Exists(Episode.objects.filter(
        movie_id=movie_id, movie__published=True, status='ready',
    ))


class MovieRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', _('Chờ tiếp nhận')
        RECEIVED = 'received', _('Đã nhận')
        PREPARING = 'preparing', _('Đang chuẩn bị')
        AVAILABLE = 'available', _('Đã có')

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='movie_requests', verbose_name=_('Người gửi'),
    )
    title = models.CharField(_('Tên phim'), max_length=200)
    title_key = models.CharField(max_length=64, editable=False, db_index=True)
    # Accent-free title so viewers typing a request can find what others asked for.
    search_title = models.CharField(max_length=200, blank=True, editable=False)
    note = models.CharField(_('Ghi chú (tùy chọn)'), max_length=500, blank=True)
    status = models.CharField(_('Trạng thái'), max_length=10, choices=Status.choices, default=Status.PENDING)
    movie = models.ForeignKey(
        'cinema.Movie', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='+', verbose_name=_('Phim trong thư viện'),
    )
    created_at = models.DateTimeField(_('Thời gian gửi'), auto_now_add=True)
    updated_at = models.DateTimeField(_('Cập nhật lần cuối'), auto_now=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        verbose_name = _('yêu cầu thêm phim')
        verbose_name_plural = _('Yêu cầu thêm phim')
        indexes = [models.Index(fields=['user', '-created_at'], name='movie_request_user_date')]

    def __str__(self):
        return self.title

    def save(self, *args, update_fields=None, **kwargs):
        if update_fields is None or 'title' in update_fields:
            self.title_key = request_title_key(self.title)
            self.search_title = normalize_search(self.title)
            if update_fields is not None:
                update_fields = {*update_fields, 'title_key', 'search_title'}
        return super().save(*args, update_fields=update_fields, **kwargs)

    @property
    def viewer_status(self):
        if self.movie_ready:
            return self.Status.AVAILABLE
        if self.status == self.Status.AVAILABLE:
            return self.Status.PREPARING
        return self.status

    @property
    def viewer_status_label(self):
        return self.Status(self.viewer_status).label
