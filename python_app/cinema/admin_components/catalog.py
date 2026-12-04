"""Film, episode, genre and actor editing."""
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponseRedirect
from django.urls import path, reverse
from django.utils.html import format_html
from django.views.decorators.http import require_POST

from ..search import normalize_search
from .common import LocalizedAdminMixin, MovieCountAdminMixin, UploadValidationAdminMixin, preview_text
from .readiness import ContentHealthFilter


class MovieAdmin(UploadValidationAdminMixin, LocalizedAdminMixin, admin.ModelAdmin):
    upload_error_attribute = '_trailer_upload_error'
    model_label = 'Phim'
    model_label_plural = 'Phim'
    list_display = ('movie_title', 'release_year', 'movie_kind', 'imdb_score', 'poster_clicks', 'cinema_release', 'vip_only', 'is_published')
    change_form_template = 'admin/cinema/movie/change_form.html'
    readonly_fields = ('poster_clicks', 'imdb_rating', 'imdb_rating_checked_at', 'imdb_rating_votes',
                       'imdb_rating_source', 'imdb_sync_status', 'imdb_sync_attempted_at',
                       'imdb_sync_error', 'imdb_identity_guide')
    actions = ('queue_selected_imdb',)
    list_filter = (ContentHealthFilter, 'is_vip', 'is_cinema_release', 'published', 'kind', 'country', 'year')
    search_fields = ('search_title', 'search_description', 'actors__search_name', 'directors__search_name', 'imdb_id')
    search_help_text = 'Tìm tên phim, tên Việt trong mô tả, diễn viên, đạo diễn hoặc mã IMDb; có thể nhập không dấu.'
    prepopulated_fields = {'slug': ('title',)}
    autocomplete_fields = ('categories', 'actors', 'directors')
    field_labels = {
        'title': 'Tên phim', 'slug': 'Đường dẫn', 'description': 'Giới thiệu phim',
        'poster': 'Ảnh bìa', 'backdrop': 'Ảnh nền', 'artwork': 'Ảnh minh họa dự phòng',
        'categories': 'Thể loại', 'actors': 'Diễn viên', 'directors': 'Đạo diễn', 'year': 'Năm phát hành',
        'country': 'Quốc gia', 'kind': 'Loại phim', 'is_vip': 'Dành cho thành viên VIP',
        'published': 'Hiển thị trong thư viện',
    }
    field_help = {
        'slug': 'Tự tạo từ tên phim; dùng chữ thường, số và dấu gạch nối.',
        'poster': 'Ảnh dọc hiển thị trên thẻ phim.',
        'artwork': 'Giữ mặc định nếu đã có ảnh bìa và ảnh nền.',
        'categories': 'Gõ tên để tìm và chọn một hoặc nhiều thể loại.',
        'actors': 'Gõ tên để tìm và chọn diễn viên trong phim.',
        'directors': 'Gõ tên để tìm và chọn một hoặc nhiều đạo diễn của phim.',
        'published': 'Bật khi thông tin phim đã sẵn sàng để người dùng khám phá.',
        'imdb_id': 'Xác nhận đúng tác phẩm một lần rồi lưu. Điểm và ngày đối chiếu sẽ được cập nhật tự động.',
        'imdb_rating_scope': 'Chọn toàn bộ loạt phim khi dùng mã IMDb của series cho một mục đang chia theo mùa.',
    }
    fieldsets = (
        ('Thông tin cơ bản', {'fields': ('title', 'slug', 'description', ('kind', 'year', 'country')), 'classes': ('studio-basic',)}),
        ('Hình ảnh', {'fields': ('poster', 'backdrop', 'artwork'), 'classes': ('studio-artwork',)}),
        ('Thể loại và diễn viên', {'fields': ('categories', 'actors', 'original_voice_cast', 'directors'), 'classes': ('studio-relations',)}),
        ('Trailer', {'fields': ('trailer_url', 'trailer_file', 'trailer_credit'), 'description': 'Chọn một nguồn trailer: liên kết YouTube hoặc file MP4.', 'classes': ('studio-trailer',)}),
        ('Điểm IMDb', {'fields': ('imdb_identity_guide', ('imdb_id', 'imdb_rating_scope'),
                                 ('imdb_rating', 'imdb_rating_votes', 'imdb_rating_checked_at'),
                                 ('imdb_rating_source', 'imdb_sync_status'),
                                 'imdb_sync_attempted_at', 'imdb_sync_error'), 'classes': ('studio-imdb',)}),
        ('Xuất bản và quyền xem', {'fields': ('published', 'is_vip', 'is_cinema_release'), 'classes': ('studio-publishing',)}),
        ('Tương tác', {'fields': ('poster_clicks',), 'description': 'Tổng số lần bấm poster/thẻ phim để mở thông tin; không phải lượt phát video.'}),
    )

    def get_search_results(self, request, queryset, search_term):
        return super().get_search_results(request, queryset, normalize_search(search_term))

    def get_fieldsets(self, request, obj=None):
        sections = []
        for title, options in super().get_fieldsets(request, obj):
            if title == 'Điểm IMDb':
                hidden = set()
                if not obj or not obj.imdb_sync_attempted_at:
                    hidden.add('imdb_sync_attempted_at')
                if not obj or not obj.imdb_sync_error:
                    hidden.add('imdb_sync_error')
                options = dict(options, fields=tuple(field for field in options['fields'] if not isinstance(field, str) or field not in hidden))
            sections.append((title, options))
        return sections

    def get_urls(self):
        return [path('<path:object_id>/sync-imdb/',
                     self.admin_site.admin_view(require_POST(self.sync_imdb_view)),
                     name='cinema_movie_sync_imdb')] + super().get_urls()

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        enabled = settings.IMDB_SYNC_ENABLED
        context.update({
            'imdb_sync_enabled': enabled,
            'imdb_can_sync': bool(enabled and obj and obj.imdb_url and self.has_change_permission(request, obj)),
            'imdb_sync_url': reverse('admin:cinema_movie_sync_imdb', args=[obj.pk]) if obj and obj.pk else '',
        })
        return super().render_change_form(request, context, add=add, change=change, form_url=form_url, obj=obj)

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == 'imdb_rating_scope':
            # Older forms/bookmarked POSTs predate the explicit source scope.
            kwargs['required'] = False
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def get_form(self, request, obj=None, **kwargs):
        base = super().get_form(request, obj, **kwargs)
        model_admin = self

        class MovieForm(base):
            def clean_imdb_rating_scope(self):
                fallback = self.instance.imdb_rating_scope if self.instance.pk else 'title'
                return self.cleaned_data.get('imdb_rating_scope') or fallback

            def clean(self):
                cleaned = super().clean()
                if 'imdb_id' in cleaned and 'imdb_id' in self.changed_data:
                    # Model.clean runs next; clearing an ID must not be rejected
                    # because a readonly score still belonged to the previous ID.
                    model_admin._reset_imdb_snapshot(self.instance)
                return cleaned

        return MovieForm

    @staticmethod
    def _reset_imdb_snapshot(obj):
        obj.imdb_rating = None
        obj.imdb_rating_checked_at = None
        obj.imdb_rating_votes = None
        obj.imdb_rating_source = 'manual'
        obj.imdb_sync_requested_at = None
        obj.imdb_sync_attempted_at = None
        obj.imdb_sync_error = ''

    def sync_imdb_view(self, request, object_id):
        obj = self.get_object(request, object_id)
        if obj is None:
            raise Http404
        if not self.has_change_permission(request, obj):
            raise PermissionDenied
        if not settings.IMDB_SYNC_ENABLED:
            self.message_user(request, 'Đồng bộ IMDb đang được tắt trong cấu hình.', messages.WARNING)
        elif not obj.imdb_url:
            self.message_user(request, 'Lưu mã IMDb hợp lệ trước khi đồng bộ điểm.', messages.WARNING)
        else:
            from ..imdb_sync import queue_imdb_sync
            count = queue_imdb_sync(self.model.objects.filter(pk=obj.pk, imdb_id=obj.imdb_id))
            self.message_user(request, 'Đã xếp hàng cập nhật điểm IMDb.' if count else 'Chưa xếp hàng được mục này.',
                              messages.SUCCESS if count else messages.WARNING)
        return HttpResponseRedirect(reverse('admin:cinema_movie_change', args=[obj.pk]))

    @admin.action(description='Đồng bộ điểm IMDb', permissions=['change'])
    def queue_selected_imdb(self, request, queryset):
        if not settings.IMDB_SYNC_ENABLED:
            self.message_user(request, 'Đồng bộ IMDb đang được tắt trong cấu hình.', messages.WARNING)
            return
        from ..imdb_sync import queue_imdb_sync
        allowed = [obj.pk for obj in queryset.iterator() if self.has_change_permission(request, obj)]
        count = queue_imdb_sync(queryset.filter(pk__in=allowed))
        self.message_user(request, f'Đã xếp hàng {count} phim có mã IMDb hợp lệ.',
                          messages.SUCCESS if count else messages.WARNING)

    def save_model(self, request, obj, form, change):
        if not change:
            super().save_model(request, obj, form, change)
            id_changed = bool(obj.imdb_id)
        else:
            current_id = self.model.objects.filter(pk=obj.pk).values_list('imdb_id', flat=True).get()
            id_changed = 'imdb_id' in form.changed_data and current_id != obj.imdb_id
            protected = {'poster_clicks', 'imdb_rating', 'imdb_rating_checked_at', 'imdb_rating_votes',
                         'imdb_rating_source', 'imdb_sync_requested_at', 'imdb_sync_attempted_at', 'imdb_sync_error'}
            concrete = {field.name for field in obj._meta.concrete_fields if not field.primary_key} - protected
            fields = set(form.changed_data) & concrete
            if id_changed:
                self._reset_imdb_snapshot(obj)
                fields.update(protected - {'poster_clicks'})
            if fields:
                # Keep both concurrent poster clicks and worker snapshots.
                obj.save(update_fields=fields)
        if id_changed and obj.imdb_url and settings.IMDB_SYNC_ENABLED:
            from ..imdb_sync import queue_imdb_sync
            queue_imdb_sync(self.model.objects.filter(pk=obj.pk, imdb_id=obj.imdb_id))

    @admin.display(description='Đối chiếu tác phẩm')
    def imdb_identity_guide(self, obj):
        query = ' '.join(str(value) for value in (obj.title, obj.year) if value) if obj and obj.pk else ''
        url = 'https://www.imdb.com/find/?' + urlencode({'q': query, 's': 'tt'})
        return format_html('Chọn đúng tên gốc, năm và loại tác phẩm. <a href="{}" target="_blank" '
                           'rel="noopener noreferrer">Tìm trên IMDb ↗</a>', url)

    @admin.display(description='Đồng bộ')
    def imdb_sync_status(self, obj):
        if not obj or not obj.imdb_url:
            return 'Chưa gắn mã IMDb'
        if not settings.IMDB_SYNC_ENABLED:
            return 'Đang tắt'
        if obj.imdb_sync_requested_at and (not obj.imdb_sync_attempted_at or obj.imdb_sync_requested_at > obj.imdb_sync_attempted_at):
            return 'Đang chờ cập nhật'
        if obj.imdb_sync_error:
            return 'Chưa cập nhật được · giữ điểm đã có'
        if obj.imdb_rating_source == 'dataset' and obj.has_imdb_rating:
            return 'Đã cập nhật từ IMDb'
        return 'Chờ lần đồng bộ đầu tiên' if not obj.has_imdb_rating else 'Điểm nhập thủ công'

    @admin.display(description='Tên phim', ordering='title')
    def movie_title(self, obj): return obj.title

    @admin.display(description='Năm', ordering='year')
    def release_year(self, obj): return obj.year

    @admin.display(description='Loại phim', ordering='kind')
    def movie_kind(self, obj): return obj.get_kind_display()

    @admin.display(description='IMDb', ordering='imdb_rating')
    def imdb_score(self, obj): return obj.imdb_rating

    @admin.display(description='Chiếu rạp', boolean=True, ordering='is_cinema_release')
    def cinema_release(self, obj): return obj.is_cinema_release

    @admin.display(description='VIP', boolean=True, ordering='is_vip')
    def vip_only(self, obj): return obj.is_vip

    @admin.display(description='Đã xuất bản', boolean=True, ordering='published')
    def is_published(self, obj): return obj.published


class EpisodeAdmin(LocalizedAdminMixin, admin.ModelAdmin):
    model_label = 'Tập phim'
    model_label_plural = 'Tập phim và video'
    list_display = ('episode_title', 'movie_name', 'episode_number', 'processing_state', 'duration_display')
    list_select_related = ('movie',)
    list_filter = ('status',)
    search_fields = ('movie__title', 'title')
    search_help_text = 'Tìm theo tên phim hoặc tên tập.'
    autocomplete_fields = ('movie',)
    readonly_fields = ('asset_identifier', 'processing_state', 'duration_display', 'processing_error')
    field_labels = {'movie': 'Phim', 'number': 'Số tập', 'title': 'Tên tập phim', 'source': 'File phim gốc', 'status': 'Trạng thái'}
    field_help = {'source': 'Chọn MP4, MKV, MOV hoặc WebM. Video được lưu riêng tư và xử lý trước khi phát.'}

    def get_fieldsets(self, request, obj=None):
        sections = [('Thông tin tập phim', {'fields': ('movie', ('number', 'title'))})]
        if not obj or not obj.source:
            sections.append(('Tải video', {'fields': ('source',)}))
        sections.append(('Trạng thái xử lý', {'fields': ('processing_state', 'duration_display', 'processing_error', 'asset_identifier')}))
        return sections

    def get_form(self, request, obj=None, **kwargs):
        base = super().get_form(request, obj, **kwargs)
        waiting_for_video = bool(obj and obj.status == 'planned' and not obj.source)

        class EpisodeForm(base):
            def __init__(self, *args, **form_kwargs):
                super().__init__(*args, **form_kwargs)
                if waiting_for_video and 'source' in self.fields:
                    self.fields['source'].required = False
                    self.fields['source'].help_text += ' Có thể để trống khi tập đang chờ video.'

            def clean(self):
                cleaned = super().clean()
                error = getattr(request, '_video_upload_error', None)
                if error:
                    self.add_error('source' if 'source' in self.fields else None, error)
                return cleaned

        return EpisodeForm

    @admin.display(description='Tên tập phim', ordering='title')
    def episode_title(self, obj): return obj.title

    @admin.display(description='Phim', ordering='movie__title')
    def movie_name(self, obj): return obj.movie.title

    @admin.display(description='Tập', ordering='number')
    def episode_number(self, obj): return obj.number

    @admin.display(description='Trạng thái', ordering='status')
    def processing_state(self, obj): return obj.get_status_display()

    @admin.display(description='Thời lượng', ordering='duration')
    def duration_display(self, obj):
        minutes, seconds = divmod(max(0, round(obj.duration)), 60)
        return f'{minutes}:{seconds:02d}' if obj.duration else 'Chưa có'

    @admin.display(description='Thông báo xử lý')
    def processing_error(self, obj): return obj.error or 'Không có lỗi'

    @admin.display(description='Mã video')
    def asset_identifier(self, obj): return str(obj.asset_id)

    def save_model(self, request, obj, form, change):
        fields = set(form.changed_data)
        if 'source' in fields:
            obj.status = 'pending'
            obj.error = ''
            fields.update(('status', 'error'))
        if not change:
            super().save_model(request, obj, form, change)
        elif fields:
            # A metadata form can remain open while FFmpeg updates status and duration.
            obj.save(update_fields=fields)

    # Original file URLs are never rendered; replacement requires a new episode.
    def get_exclude(self, request, obj=None): return ('source',) if obj and obj.source else ()


class CategoryAdmin(MovieCountAdminMixin, LocalizedAdminMixin, admin.ModelAdmin):
    model_label = 'Thể loại'
    model_label_plural = 'Thể loại'
    list_display = ('display_name', 'path_slug', 'movie_count')
    search_fields = ('name',)
    prepopulated_fields = {'slug': ('name',)}
    field_labels = {'name': 'Tên thể loại', 'slug': 'Đường dẫn'}

    @admin.display(description='Thể loại', ordering='name')
    def display_name(self, obj): return obj.name

    @admin.display(description='Đường dẫn', ordering='slug')
    def path_slug(self, obj): return obj.slug


class ActorAdmin(MovieCountAdminMixin, LocalizedAdminMixin, admin.ModelAdmin):
    model_label = 'Diễn viên'
    model_label_plural = 'Diễn viên'
    list_display = ('photo_preview', 'display_name', 'movie_count', 'biography')
    list_display_links = ('display_name',)
    search_fields = ('name',)
    readonly_fields = ('photo_preview',)
    field_labels = {
        'name': 'Tên diễn viên', 'bio': 'Tiểu sử', 'bio_source': 'Nguồn tiểu sử',
        'photo': 'Ảnh chân dung', 'photo_source': 'Nguồn ảnh', 'photo_credit': 'Tác giả và giấy phép ảnh',
    }
    field_help = {'photo_credit': 'Ghi tác giả, giấy phép và thông tin ghi công của ảnh nguồn.'}
    fieldsets = (
        ('Thông tin', {'fields': ('name', 'bio', 'bio_source')}),
        ('Ảnh chân dung', {'fields': ('photo', 'photo_preview', 'photo_source', 'photo_credit')}),
    )

    @admin.display(description='Ảnh')
    def photo_preview(self, obj):
        if not obj or not obj.photo:
            return '—'
        return format_html('<img src="{}" alt="{}" width="56" height="70" style="object-fit:cover;border-radius:4px">',
                           obj.photo.url, obj.name)

    @admin.display(description='Diễn viên', ordering='name')
    def display_name(self, obj): return obj.name

    @admin.display(description='Tiểu sử')
    def biography(self, obj): return preview_text(obj.bio, 120)


class DirectorAdmin(ActorAdmin):
    model_label = 'Đạo diễn'
    model_label_plural = 'Đạo diễn'
    field_labels = {**ActorAdmin.field_labels, 'name': 'Tên đạo diễn'}
    search_fields = ('search_name',)
    ordering = ('name', 'pk')

    def get_search_results(self, request, queryset, search_term):
        return super().get_search_results(request, queryset, normalize_search(search_term))

    @admin.display(description='Đạo diễn', ordering='name')
    def display_name(self, obj): return obj.name
