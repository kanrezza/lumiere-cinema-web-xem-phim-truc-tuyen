"""Viewer requests for new catalog titles."""
from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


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
