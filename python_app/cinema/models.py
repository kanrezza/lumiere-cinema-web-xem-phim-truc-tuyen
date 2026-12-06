from django.utils.translation import gettext, gettext_lazy
import uuid
import re
import math
from decimal import Decimal, InvalidOperation
from datetime import date
from pathlib import Path
from django.conf import settings
from django.contrib.auth.models import AbstractUser
from .storage import PrivateVideoStorage
from django.core.validators import MinValueValidator, MaxValueValidator, FileExtensionValidator, RegexValidator
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from .search import normalize_search
from .trailers import validate_trailer_file, validate_youtube_url, youtube_embed_url
from .subtitles import subtitle_language_validator

private_storage = PrivateVideoStorage()

def video_path(instance, filename):
    return f'originals/{uuid.uuid4().hex}{Path(filename).suffix.lower()}'

def avatar_path(instance, filename):
    return f'avatars/{uuid.uuid4().hex}.webp'

def trailer_path(instance, filename):
    return f'trailers/{uuid.uuid4().hex}.mp4'

def validate_video(file):
    if file.size > settings.MAX_VIDEO_BYTES:
        raise ValidationError(gettext('Video vượt quá dung lượng cho phép.'))

class User(AbstractUser):
    email = models.EmailField(unique=True)
    bio = models.CharField(max_length=500, blank=True)
    vip_until = models.DateTimeField(null=True, blank=True)
    erased_at = models.DateTimeField(null=True, blank=True, editable=False)
    avatar = models.ImageField(upload_to=avatar_path, blank=True)
    interface_language = models.CharField(gettext_lazy('Ngôn ngữ giao diện'), max_length=2, choices=[('vi', 'Tiếng Việt'), ('en', 'English')], default='vi')
    @property
    def is_vip(self):
        return self.is_active and bool(self.vip_until and self.vip_until > timezone.now())

class Category(models.Model):
    name = models.CharField(max_length=100)
    slug = models.SlugField(unique=True)
    def __str__(self): return self.name

class SearchableModel(models.Model):
    """Keep derived search fields in sync without changing partial-save semantics."""
    search_sources = {}

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        update_fields = kwargs.get('update_fields')
        requested = set(update_fields) if update_fields is not None else None
        deferred = self.get_deferred_fields()
        derived = set()
        for target, source in self.search_sources.items():
            should_update = source not in deferred if requested is None else bool({source, target} & requested)
            if should_update:
                setattr(self, target, normalize_search(getattr(self, source)))
                derived.add(target)
        if requested is not None:
            kwargs['update_fields'] = requested | derived
        return super().save(*args, **kwargs)


class Actor(SearchableModel):
    name = models.CharField(max_length=150)
    bio = models.TextField(blank=True)
    bio_source = models.URLField(max_length=1000, blank=True)
    photo = models.ImageField(upload_to='people/', blank=True)
    photo_source = models.URLField(max_length=1000, blank=True)
    photo_credit = models.TextField(blank=True)
    search_name = models.CharField(max_length=450, blank=True, editable=False, db_index=True)
    search_sources = {'search_name': 'name'}
    def __str__(self): return self.name

class Director(SearchableModel):
    name = models.CharField(max_length=150)
    bio = models.TextField(blank=True)
    bio_source = models.URLField(max_length=1000, blank=True)
    photo = models.ImageField(upload_to='people/', blank=True)
    photo_source = models.URLField(max_length=1000, blank=True)
    photo_credit = models.TextField(blank=True)
    search_name = models.CharField(max_length=450, blank=True, editable=False, db_index=True)
    search_sources = {'search_name': 'name'}

    class Meta:
        ordering = ['name', 'pk']
        verbose_name = gettext_lazy('đạo diễn')
        verbose_name_plural = gettext_lazy('đạo diễn')

    def __str__(self): return self.name

class Movie(SearchableModel):
    title = models.CharField(max_length=200)
    slug = models.SlugField(unique=True)
    description = models.TextField()
    poster = models.ImageField(upload_to='posters/', blank=True)
    backdrop = models.ImageField(upload_to='backdrops/', blank=True, help_text=gettext_lazy('Ảnh ngang dùng cho trang chủ và trang chi tiết phim.'))
    artwork = models.CharField(max_length=40, default='orbit', help_text=gettext_lazy('Tên artwork minh họa trong static/art/'))
    categories = models.ManyToManyField(Category, blank=True)
    actors = models.ManyToManyField(Actor, blank=True)
    directors = models.ManyToManyField(Director, blank=True)
    original_voice_cast = models.BooleanField(gettext_lazy('Danh sách lồng tiếng bản gốc'), default=False, help_text=gettext_lazy('Chỉ bật khi danh sách diễn viên đã được đối chiếu là dàn lồng tiếng của bản gốc.'))
    year = models.PositiveIntegerField(default=2026)
    country = models.CharField(max_length=100, default='Việt Nam')
    kind = models.CharField(max_length=20, choices=[('movie', gettext_lazy('Phim lẻ')), ('series', gettext_lazy('Phim bộ'))], default='movie')
    imdb_id = models.CharField(gettext_lazy('Mã phim IMDb'), max_length=12, blank=True, validators=[RegexValidator(r'\Att[0-9]{7,10}\Z', gettext_lazy('Nhập mã IMDb như tt1254207, không dán URL.'))], help_text=gettext_lazy('Mã title trên IMDb. Liên kết nguồn được tạo từ mã này.'))
    imdb_rating = models.DecimalField(gettext_lazy('Điểm IMDb'), max_digits=3, decimal_places=1, null=True, blank=True, validators=[MinValueValidator(Decimal('1.0')), MaxValueValidator(Decimal('10.0'))], help_text=gettext_lazy('Điểm 1,0–10,0 từ nguồn IMDb đã đối chiếu; để trống nếu chưa có dữ liệu.'))
    imdb_rating_checked_at = models.DateField(gettext_lazy('Ngày đối chiếu điểm IMDb'), null=True, blank=True)
    imdb_rating_votes = models.PositiveBigIntegerField(gettext_lazy('Lượt đánh giá trên IMDb'), null=True, blank=True, editable=False)
    imdb_rating_source = models.CharField(gettext_lazy('Nguồn điểm IMDb'), max_length=16, default='manual', choices=[('manual', gettext_lazy('Đối chiếu thủ công')), ('dataset', gettext_lazy('Dữ liệu chính thức IMDb'))], editable=False)
    imdb_rating_scope = models.CharField(gettext_lazy('Phạm vi điểm IMDb'), max_length=16, default='title', choices=[('title', gettext_lazy('Tác phẩm này')), ('series', gettext_lazy('Toàn bộ loạt phim'))], help_text=gettext_lazy('Chọn Toàn bộ loạt phim khi gắn mã series cho một mục chia theo mùa; không gọi đó là điểm riêng của mùa.'))
    imdb_sync_requested_at = models.DateTimeField(gettext_lazy('Lần yêu cầu đồng bộ IMDb'), null=True, blank=True, editable=False)
    imdb_sync_attempted_at = models.DateTimeField(gettext_lazy('Lần thử đồng bộ IMDb'), null=True, blank=True, editable=False)
    imdb_sync_error = models.CharField(gettext_lazy('Thông báo đồng bộ IMDb'), max_length=240, blank=True, editable=False)
    is_cinema_release = models.BooleanField(gettext_lazy('Phim chiếu rạp'), default=False, help_text=gettext_lazy('Phân loại phim điện ảnh; không khẳng định phim hiện đang chiếu ngoài rạp.'))
    trailer_url = models.URLField(gettext_lazy('Liên kết trailer YouTube'), max_length=500, blank=True, validators=[validate_youtube_url], help_text=gettext_lazy('Chọn liên kết YouTube HTTPS hoặc upload MP4 bên dưới, không dùng đồng thời cả hai.'))
    trailer_file = models.FileField('File trailer MP4', upload_to=trailer_path, blank=True, validators=[FileExtensionValidator(['mp4']), validate_trailer_file], help_text=gettext_lazy('Trailer công khai, tối đa 50 MB / 5 phút, MP4 H.264 và AAC. Video phim đầy đủ vẫn upload ở Tập phim và lưu riêng tư.'))
    trailer_credit = models.CharField(gettext_lazy('Nguồn/ghi công trailer'), max_length=500, blank=True, help_text=gettext_lazy('Ghi tác giả, nguồn và giấy phép sử dụng trailer nếu cần; chỉ nhập văn bản hoặc liên kết, không nhập HTML.'))
    is_vip = models.BooleanField(default=False)
    published = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    poster_clicks = models.PositiveBigIntegerField(gettext_lazy('Lượt bấm poster'), default=0, editable=False, db_index=True)
    search_title = models.CharField(max_length=600, blank=True, editable=False, db_index=True)
    search_description = models.TextField(blank=True, editable=False)
    search_sources = {'search_title': 'title', 'search_description': 'description'}
    class Meta: ordering = ['-created_at']
    def __str__(self): return self.title

    def clean(self):
        super().clean()
        errors = {}
        if self.trailer_url and self.trailer_file:
            errors.update({'trailer_url': gettext('Chỉ chọn một nguồn trailer: YouTube hoặc file MP4.'), 'trailer_file': gettext('Xóa nguồn còn lại trước khi lưu.')})
        if self.imdb_rating is not None and not self.imdb_url:
            errors['imdb_id'] = gettext('Cần mã IMDb hợp lệ để xác định nguồn điểm.')
        if self.imdb_rating_votes is not None and (self.imdb_rating is None or not self.imdb_url):
            errors['imdb_rating_votes'] = gettext('Lượt đánh giá IMDb cần có mã phim và điểm tương ứng.')
        if self.imdb_rating_checked_at:
            if self.imdb_rating is None:
                errors['imdb_rating_checked_at'] = gettext('Chỉ nhập ngày đối chiếu khi có điểm IMDb.')
            elif isinstance(self.imdb_rating_checked_at, date) and self.imdb_rating_checked_at > timezone.localdate():
                errors['imdb_rating_checked_at'] = gettext('Ngày đối chiếu không được ở tương lai.')
        if errors:
            raise ValidationError(errors)

    @property
    def imdb_url(self):
        return f'https://www.imdb.com/title/{self.imdb_id}/' if isinstance(self.imdb_id, str) and re.fullmatch(r'tt[0-9]{7,10}', self.imdb_id) else ''

    @property
    def imdb_rating_label(self):
        return gettext('Điểm IMDb của toàn bộ loạt phim') if self.imdb_rating_scope == 'series' else gettext('Điểm IMDb')

    @property
    def has_imdb_rating(self):
        try:
            score = Decimal(str(self.imdb_rating))
            return bool(self.imdb_url and score.is_finite() and Decimal('1') <= score <= Decimal('10'))
        except (InvalidOperation, ValueError, TypeError):
            return False

    @property
    def trailer_embed_url(self):
        return youtube_embed_url(self.trailer_url)

    @property
    def has_trailer(self):
        return bool(self.trailer_file or self.trailer_embed_url)

    @property
    def trailer_source_kind(self):
        return 'file' if self.trailer_file else ('youtube' if self.trailer_embed_url else '')

class Episode(models.Model):
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='episodes')
    number = models.PositiveIntegerField(default=1)
    title = models.CharField(max_length=200)
    source = models.FileField(storage=private_storage, upload_to=video_path, validators=[FileExtensionValidator(['mp4', 'mkv', 'mov', 'webm']), validate_video])
    asset_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    status = models.CharField(max_length=20, choices=[('planned', gettext_lazy('Chờ video')), ('pending', gettext_lazy('Chờ xử lý')), ('processing', gettext_lazy('Đang xử lý')), ('ready', gettext_lazy('Sẵn sàng')), ('failed', gettext_lazy('Lỗi'))], default='pending')
    duration = models.FloatField(default=0)
    error = models.CharField(max_length=500, blank=True)
    intro_start_seconds = models.PositiveIntegerField(null=True, blank=True)
    intro_end_seconds = models.PositiveIntegerField(null=True, blank=True)
    credits_start_seconds = models.PositiveIntegerField(null=True, blank=True)
    class Meta:
        ordering = ['number']
        constraints = [models.UniqueConstraint(fields=['movie', 'number'], name='unique_episode')]
    def __str__(self): return f'{self.movie} — {self.number}'

    def clean_fields(self, exclude=None):
        # Catalog rows can precede their video; ordinary uploads still require one.
        if self.status == 'planned' and not self.source:
            exclude = set(exclude or ()) | {'source'}
        return super().clean_fields(exclude=exclude)

    def clean(self):
        from .episode_markers import validate_episode_markers

        super().clean()
        validate_episode_markers(self)

class Subtitle(models.Model):
    episode = models.ForeignKey(Episode, on_delete=models.CASCADE, related_name='subtitles', verbose_name=gettext_lazy('Tập phim'))
    language = models.CharField(gettext_lazy('Mã ngôn ngữ'), max_length=35, validators=[subtitle_language_validator], help_text=gettext_lazy('Ví dụ: vi, en hoặc en-US.'))
    label = models.CharField(gettext_lazy('Tên hiển thị'), max_length=80, help_text=gettext_lazy('Ví dụ: Tiếng Việt hoặc English.'))
    content = models.TextField(gettext_lazy('WebVTT đã chuẩn hóa'), editable=False)

    class Meta:
        ordering = ['language', 'pk']
        constraints = [models.UniqueConstraint(fields=['episode', 'language'], name='unique_episode_subtitle_language')]
        verbose_name = gettext_lazy('Phụ đề')
        verbose_name_plural = gettext_lazy('Phụ đề')

    def clean(self):
        super().clean()
        self.language = self.language.strip().lower()
        self.label = self.label.strip()
        if not self.label or any(ord(char) < 32 for char in self.label) or '<' in self.label or '>' in self.label:
            raise ValidationError({'label': gettext('Tên phụ đề cần là văn bản thuần, không chứa mã HTML hoặc ký tự điều khiển.')})

    def __str__(self):
        return f'{self.episode} · {self.label}'

class Watchlist(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE)
    class Meta: constraints = [models.UniqueConstraint(fields=['user', 'movie'], name='unique_watchlist')]

class History(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    episode = models.ForeignKey(Episode, on_delete=models.CASCADE)
    position = models.FloatField(default=0)
    hidden_from_continue = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        ordering = ['-updated_at']
        constraints = [models.UniqueConstraint(fields=['user', 'episode'], name='unique_history')]

class Comment(models.Model):
    class Status(models.TextChoices):
        PUBLISHED = 'published', gettext_lazy('Đang hiển thị')
        PENDING = 'pending', gettext_lazy('Chờ duyệt')
        HIDDEN = 'hidden', gettext_lazy('Đã ẩn')

    class Reason(models.TextChoices):
        REGIONAL = 'regional', gettext_lazy('Phân biệt vùng miền')
        COUNTRY_PARTY = 'country_party', gettext_lazy('Xúc phạm đất nước hoặc tổ chức chính trị')
        HARASSMENT = 'harassment', gettext_lazy('Công kích, quấy rối')
        SENSITIVE = 'sensitive', gettext_lazy('Nội dung nhạy cảm')
        PROFANITY = 'profanity', gettext_lazy('Chửi bới, tục tĩu')

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='comments')
    content = models.CharField(max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True)
    moderation_status = models.CharField(max_length=12, choices=Status.choices, default=Status.PUBLISHED, db_index=True)
    moderation_reason = models.CharField(max_length=16, choices=Reason.choices, blank=True, default='')
    moderation_matches = models.JSONField(default=dict, editable=False)
    class Meta: ordering = ['-created_at']

    def save(self, *args, **kwargs):
        from .moderation import classify_comment_v1

        fields = kwargs.get('update_fields')
        if fields is None or 'content' in fields:
            previous = None
            if not self._state.adding:
                comments = type(self).objects.using(kwargs.get('using') or self._state.db)
                previous = comments.filter(pk=self.pk).values_list('content', 'moderation_status').first()
            if previous is None or previous[0] != self.content:
                self.moderation_matches = classify_comment_v1(self.content)
                self.moderation_reason = next(iter(self.moderation_matches), '')
                if self.moderation_matches and self.moderation_status != self.Status.HIDDEN:
                    self.moderation_status = self.Status.PENDING
                elif previous and previous[1] == self.Status.PENDING and self.moderation_status == self.Status.PENDING:
                    self.moderation_status = self.Status.PUBLISHED
                if fields is not None:
                    kwargs['update_fields'] = set(fields) | {'moderation_status', 'moderation_reason', 'moderation_matches'}
        super().save(*args, **kwargs)

class Rating(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='ratings')
    score = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    updated_at = models.DateTimeField(auto_now=True, null=True)
    class Meta: constraints = [models.UniqueConstraint(fields=['user', 'movie'], name='unique_rating')]

class Report(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    episode = models.ForeignKey(Episode, on_delete=models.CASCADE)
    description = models.CharField(max_length=1000)
    resolved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

class Plan(models.Model):
    name = models.CharField(max_length=100)
    price = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    days = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    active = models.BooleanField(default=True)
    def __str__(self): return self.name

class Order(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    checkout_key = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.PROTECT)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT)
    amount = models.PositiveIntegerField()
    days = models.PositiveIntegerField()
    status = models.CharField(max_length=20, default='pending', choices=[('pending', gettext_lazy('Chờ thanh toán')), ('paid', gettext_lazy('Đã thanh toán')), ('failed', gettext_lazy('Không thành công'))])
    transaction_no = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    plan_name_snapshot = models.CharField(gettext_lazy('Tên gói khi mua'), max_length=100, blank=True, default='', editable=False)
    period_start = models.DateTimeField(gettext_lazy('VIP bắt đầu'), null=True, blank=True, editable=False)
    period_end = models.DateTimeField(gettext_lazy('VIP kết thúc'), null=True, blank=True, editable=False)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=(models.Q(period_start__isnull=True, period_end__isnull=True) |
                       models.Q(period_start__isnull=False, period_end__isnull=False, period_end__gt=models.F('period_start'))),
            name='valid_order_vip_period',
        )]

    @property
    def membership_name(self):
        return self.plan_name_snapshot or self.plan.name

class Room(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    host = models.ForeignKey(User, on_delete=models.CASCADE)
    episode = models.ForeignKey(Episode, on_delete=models.SET_NULL, null=True, blank=True)
    media_version = models.PositiveIntegerField(default=1, editable=False)
    playlist_version = models.PositiveIntegerField(default=1, editable=False)
    name = models.CharField(max_length=100)
    position = models.FloatField(default=0)
    playing = models.BooleanField(default=False)
    updated_at = models.DateTimeField(default=timezone.now)
    closed = models.BooleanField(default=False)
    password_hash = models.CharField(max_length=128, blank=True, editable=False)
    requires_approval = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)


class RoomPlaylistItem(models.Model):
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='playlist_items')
    episode = models.ForeignKey(Episode, on_delete=models.CASCADE)
    position = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ['position', 'pk']
        constraints = [models.UniqueConstraint(fields=['room', 'episode'], name='unique_room_playlist_episode')]


class RoomSuggestion(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', gettext_lazy('Chờ chủ phòng duyệt')
        APPROVED = 'approved', gettext_lazy('Đã thêm vào danh sách')
        REJECTED = 'rejected', gettext_lazy('Đã từ chối')

    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='suggestions')
    episode = models.ForeignKey(Episode, on_delete=models.CASCADE)
    proposed_by = models.ForeignKey(User, on_delete=models.CASCADE)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'pk']
        constraints = [models.UniqueConstraint(fields=['room', 'episode'], name='unique_room_suggestion_episode')]


class RoomJoinRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', gettext_lazy('Chờ duyệt')
        APPROVED = 'approved', gettext_lazy('Đã duyệt')
        REJECTED = 'rejected', gettext_lazy('Từ chối')

    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='join_requests')
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['room', 'user'], name='unique_room_join_request')]
        indexes = [models.Index(fields=['room', 'status', 'created_at'], name='room_approval_queue_idx')]

class Membership(models.Model):
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='members')
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    banned = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    last_seen = models.DateTimeField(default=timezone.now)
    voice_session = models.UUIDField(null=True, blank=True, editable=False)
    voice_seen_at = models.DateTimeField(null=True, blank=True, editable=False)
    voice_mic_on = models.BooleanField(default=False, editable=False)
    voice_host_muted = models.BooleanField(default=False, editable=False)
    class Meta: constraints = [models.UniqueConstraint(fields=['room', 'user'], name='unique_membership')]


class RoomVoiceSignal(models.Model):
    room = models.ForeignKey(Room, on_delete=models.CASCADE)
    sender = models.ForeignKey(User, on_delete=models.CASCADE, related_name='+')
    recipient = models.ForeignKey(User, on_delete=models.CASCADE, related_name='+')
    sender_session = models.UUIDField()
    recipient_session = models.UUIDField()
    kind = models.CharField(max_length=9)
    payload = models.JSONField()
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        indexes = [models.Index(fields=['room', 'recipient', 'recipient_session', 'id'], name='room_voice_pending_idx')]


class Chat(models.Model):
    room = models.ForeignKey(Room, on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    content = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)

class LegacyRecord(models.Model):
    source = models.CharField(max_length=150)
    table = models.CharField(max_length=40)
    source_id = models.PositiveBigIntegerField()
    target_id = models.PositiveBigIntegerField()
    class Meta:
        constraints = [models.UniqueConstraint(fields=['source', 'table', 'source_id'], name='unique_legacy_record')]


class SubtitleTranslation(models.Model):
    """Versioned, private translations never overwrite a curated subtitle."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    subtitle = models.ForeignKey(Subtitle, on_delete=models.CASCADE, related_name='translations')
    source_hash = models.CharField(max_length=64, editable=False)
    source_language = models.CharField(max_length=35, editable=False)
    target_language = models.CharField(max_length=35, editable=False)
    provider_key = models.CharField(max_length=64, editable=False)
    source_content = models.TextField(editable=False)
    content = models.TextField(blank=True, editable=False)
    status = models.CharField(max_length=12, default='pending', choices=[('pending', gettext_lazy('Đang chờ')), ('processing', gettext_lazy('Đang dịch')), ('ready', gettext_lazy('Sẵn sàng')), ('failed', gettext_lazy('Lỗi'))])
    error = models.CharField(max_length=300, blank=True)
    requested_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['created_at', 'pk']
        constraints = [models.UniqueConstraint(fields=['subtitle', 'source_hash', 'target_language', 'provider_key'], name='unique_subtitle_translation_version')]


class SubtitleTranscription(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    episode = models.ForeignKey(Episode, on_delete=models.CASCADE, related_name='transcriptions')
    source_key = models.CharField(max_length=64, editable=False)
    language = models.CharField(max_length=12, default='auto')
    detected_language = models.CharField(max_length=35, blank=True)
    status = models.CharField(max_length=12, default='pending', choices=[('pending', gettext_lazy('Đang chờ')), ('processing', gettext_lazy('Đang nhận dạng')), ('ready', gettext_lazy('Sẵn sàng')), ('failed', gettext_lazy('Lỗi'))])
    subtitle = models.ForeignKey(Subtitle, on_delete=models.SET_NULL, null=True, blank=True)
    error = models.CharField(max_length=300, blank=True)
    requested_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['created_at', 'pk']
        constraints = [models.UniqueConstraint(fields=['episode', 'source_key', 'language'], name='unique_episode_transcription_version')]


class SecurityEvent(models.Model):
    class Action(models.TextChoices):
        OBSERVED = 'observed', gettext_lazy('Cảnh báo')
        BLOCKED = 'blocked', gettext_lazy('Đã chặn')

    class Reason(models.TextChoices):
        UNSAFE_PATH = 'unsafe_path', gettext_lazy('Đường dẫn không hợp lệ')
        REQUEST_TARGET = 'request_target', gettext_lazy('Địa chỉ yêu cầu vượt giới hạn')
        INVALID_METHOD = 'invalid_method', gettext_lazy('Phương thức không được hỗ trợ')
        RATE_LIMIT = 'rate_limit', gettext_lazy('Vượt giới hạn tần suất POST')
        ROUTE_MISS_BURST = 'route_miss_burst', gettext_lazy('Nhiều yêu cầu đến đường dẫn không khả dụng')
        QUERY_ANOMALY = 'query_anomaly', gettext_lazy('Chuỗi truy vấn khác thường')
        BEHAVIOR_ANOMALY = 'behavior_anomaly', gettext_lazy('Nhiều tín hiệu bất thường cùng nguồn')
        BEHAVIOR_COOLDOWN = 'behavior_cooldown', gettext_lazy('Giảm tốc do hành vi bất thường')

    class Area(models.TextChoices):
        AUTH = 'auth', gettext_lazy('Tài khoản')
        STUDIO = 'studio', gettext_lazy('Quản trị')
        CATALOG = 'catalog', gettext_lazy('Danh mục')
        VIEWING = 'viewing', 'Xem phim'
        ROOM = 'room', gettext_lazy('Phòng xem')
        PAYMENT = 'payment', gettext_lazy('Thanh toán')
        ASSET = 'asset', gettext_lazy('Tài nguyên')
        OTHER = 'other', gettext_lazy('Khác')

    class Signal(models.TextChoices):
        LENGTH = 'length', gettext_lazy('Truy vấn dài hiếm gặp')
        FIELD_COUNT = 'field_count', gettext_lazy('Số trường truy vấn hiếm gặp')
        COMBINATION = 'combination', gettext_lazy('Độ dài và số trường hiếm khi xuất hiện cùng nhau')
        ROUTE_MISSES = 'route_misses', gettext_lazy('Đường dẫn không khả dụng')
        RULE_MATCHES = 'rule_matches', gettext_lazy('Yêu cầu khớp quy tắc WAF')
        DENIED = 'denied', gettext_lazy('Yêu cầu bị từ chối quyền truy cập')
        LOGIN_FAILURES = 'login_failures', gettext_lazy('Lần đăng nhập thất bại')
        QUERY_ANOMALIES = 'query_anomalies', gettext_lazy('Truy vấn có điểm bất thường cao')
        AREAS = 'areas', gettext_lazy('Khu vực có hoạt động bất thường')

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    action = models.CharField(max_length=8, choices=Action.choices)
    reason = models.CharField(max_length=20, choices=Reason.choices)
    area = models.CharField(max_length=8, choices=Area.choices)
    method = models.CharField(max_length=8)
    source = models.CharField(max_length=16)
    risk_score = models.PositiveSmallIntegerField(null=True, blank=True)
    baseline_samples = models.PositiveIntegerField(null=True, blank=True)
    signals = models.JSONField(default=list, blank=True)
    behavior_metadata = models.JSONField(default=dict, blank=True)

    @property
    def model_signal_labels(self):
        return [signal.label for signal in self.Signal if signal.value in self.signals]

    @property
    def behavior_evidence(self):
        return [
            (signal.label, count)
            for signal in self.Signal
            if (count := self.behavior_metadata.get(signal.value, 0)) > 0
        ]

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [models.CheckConstraint(condition=models.Q(risk_score__lte=100), name='waf_risk_score_max_100')]
        indexes = [models.Index(fields=['source', '-created_at'], name='waf_source_time_idx')]


class ErasureRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', gettext_lazy('Đang chờ xử lý')
        CANCELLED = 'cancelled', gettext_lazy('Đã hủy')
        COMPLETED = 'completed', gettext_lazy('Đã xử lý hồ sơ')

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name='erasure_requests')
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.PENDING)
    notice_version = models.CharField(max_length=20)
    requested_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True)
    avatar_pending = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ['-requested_at', '-id']
        indexes = [models.Index(fields=['status', 'requested_at'], name='erasure_status_time_idx')]


class Premiere(models.Model):
    """An editorial screening is independent of user-created watch rooms."""
    MIN_DURATION = 13
    class Status(models.TextChoices):
        SCHEDULED = 'scheduled', gettext_lazy('Đã lên lịch')
        LIVE = 'live', gettext_lazy('Đang công chiếu')
        ENDED = 'ended', gettext_lazy('Đã kết thúc')
        CANCELLED = 'cancelled', gettext_lazy('Đã hủy')

    class Audience(models.TextChoices):
        FREE = 'free', gettext_lazy('Mọi tài khoản')
        VIP = 'vip', gettext_lazy('Thành viên VIP')

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(gettext_lazy('Tên suất chiếu'), max_length=160)
    episode = models.ForeignKey(Episode, on_delete=models.PROTECT, related_name='premieres', verbose_name=gettext_lazy('Tập phim'))
    audience = models.CharField(gettext_lazy('Người xem'), max_length=4, choices=Audience.choices, default=Audience.FREE)
    scheduled_at = models.DateTimeField(gettext_lazy('Giờ công chiếu'), db_index=True)
    started_at = models.DateTimeField(gettext_lazy('Bắt đầu thực tế'), null=True, blank=True, editable=False)
    ended_at = models.DateTimeField(gettext_lazy('Kết thúc thực tế'), null=True, blank=True, editable=False)
    status = models.CharField(gettext_lazy('Trạng thái'), max_length=9, choices=Status.choices, default=Status.SCHEDULED)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, editable=False, related_name='+')
    state_version = models.PositiveIntegerField(default=1, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-scheduled_at', '-pk']
        verbose_name = gettext_lazy('suất công chiếu')
        verbose_name_plural = gettext_lazy('Công chiếu')
        permissions = [('manage_premieres', gettext_lazy('Tổ chức và điều khiển công chiếu'))]

    def __str__(self):
        return self.title

    def clean(self):
        super().clean()
        if self.episode_id:
            episode = self.episode
            if not episode.movie.published or episode.status != 'ready' or not math.isfinite(episode.duration) or episode.duration < self.MIN_DURATION:
                raise ValidationError({'episode': gettext('Chọn tập phim đã công khai, xử lý xong và dài ít nhất 13 giây để có đủ bộ đệm công chiếu.')})


class PremiereMessage(models.Model):
    premiere = models.ForeignKey(Premiere, on_delete=models.CASCADE, related_name='messages')
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    content = models.CharField(gettext_lazy('Nội dung'), max_length=500)
    hidden = models.BooleanField(gettext_lazy('Đang ẩn'), default=False)
    moderation_matches = models.JSONField(default=dict, editable=False)
    created_at = models.DateTimeField(gettext_lazy('Thời gian gửi'), auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'pk']
        verbose_name = gettext_lazy('tin nhắn công chiếu')
        verbose_name_plural = gettext_lazy('Tin nhắn công chiếu')
        indexes = [models.Index(fields=['premiere', '-id'], name='premiere_chat_recent_idx')]

    def __str__(self):
        return f'{self.user} · {self.premiere}'


# Feature models use lazy foreign keys and are registered with the cinema app.
from .engagement_models import MovieFollow, PremiereReminder, ViewerNotification
from .intro_suggestion_models import IntroSuggestion
from .movie_request_models import MovieRequest
from .playback_metrics_models import PlaybackSession
from .room_vote_models import RoomFilmNomination, RoomFilmPoll, RoomFilmVote
from .video_version_models import VideoVersion
