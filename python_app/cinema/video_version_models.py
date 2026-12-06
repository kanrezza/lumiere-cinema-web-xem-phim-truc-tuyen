"""Stored playback versions that can be prepared without changing an episode."""

from uuid import uuid4

from django.db import models
from django.utils.translation import gettext_lazy as _


class VideoVersion(models.Model):
    class Mode(models.TextChoices):
        REPLACEMENT = 'replacement', _('Video thay thế')
        COMPACT = 'compact', _('Tối ưu dung lượng')
        PREVIOUS = 'previous', _('Bản đang phát trước đó')

    class Status(models.TextChoices):
        PENDING = 'pending', _('Chờ xử lý')
        PROCESSING = 'processing', _('Đang xử lý')
        READY = 'ready', _('Sẵn sàng')
        FAILED = 'failed', _('Lỗi')
        RECLAIMING = 'reclaiming', _('Đang dọn')

    # Identical to the HLS directory name. The live Episode points to this
    # identifier only after a staff member activates the verified version.
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    episode = models.ForeignKey('cinema.Episode', on_delete=models.CASCADE, related_name='video_versions')
    base_asset_id = models.UUIDField(null=True)
    source_name = models.CharField(max_length=100)
    mode = models.CharField(max_length=12, choices=Mode.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    duration = models.FloatField(default=0)
    error = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    activated_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ('-created_at', '-id')
        indexes = [models.Index(fields=('status', 'created_at'), name='video_version_queue_idx')]
