"""Film, episode, genre and actor editing."""
from django.utils.translation import gettext, gettext_lazy
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponseRedirect, JsonResponse
from django.urls import path, reverse
from django.utils.html import format_html
from django.views.decorators.http import require_POST

from ..search import normalize_search
from .common import LocalizedAdminMixin, MovieCountAdminMixin, UploadValidationAdminMixin, preview_text
from .readiness import ContentHealthFilter


class MovieAdmin(UploadValidationAdminMixin, LocalizedAdminMixin, admin.ModelAdmin):
    upload_error_attribute = '_trailer_upload_error'
    model_label = gettext_lazy('Phim')
    model_label_plural = gettext_lazy('Phim')
    list_display = ('movie_title', 'release_year', 'movie_kind', 'imdb_score', 'poster_clicks', 'cinema_release', 'vip_only', 'is_published')
    change_form_template = 'admin/cinema/movie/change_form.html'
    readonly_fields = ('poster_clicks', 'imdb_rating', 'imdb_rating_checked_at', 'imdb_rating_votes',
                       'imdb_rating_source', 'imdb_sync_status', 'imdb_sync_attempted_at',
                       'imdb_sync_error', 'imdb_identity_guide')
    actions = ('queue_selected_imdb',)
    list_filter = (ContentHealthFilter, 'is_vip', 'is_cinema_release', 'published', 'kind', 'country', 'year')
    search_fields = ('search_title', 'search_description', 'actors__search_name', 'directors__search_name', 'imdb_id')
    search_help_text = gettext_lazy('Tìm tên phim, tên Việt trong mô tả, diễn viên, đạo diễn hoặc mã IMDb; có thể nhập không dấu.')
    prepopulated_fields = {'slug': ('title',)}
    autocomplete_fields = ('categories', 'actors', 'directors')
    field_labels = {
        'title': gettext_lazy('Tên phim'), 'slug': gettext_lazy('Đường dẫn'), 'description': gettext_lazy('Giới thiệu phim'),
        'poster': gettext_lazy('Ảnh bìa'), 'backdrop': gettext_lazy('Ảnh nền'), 'artwork': gettext_lazy('Ảnh minh họa dự phòng'),
        'categories': gettext_lazy('Thể loại'), 'actors': gettext_lazy('Diễn viên'), 'directors': gettext_lazy('Đạo diễn'), 'year': gettext_lazy('Năm phát hành'),
        'country': gettext_lazy('Quốc gia'), 'kind': gettext_lazy('Loại phim'), 'is_vip': gettext_lazy('Dành cho thành viên VIP'),
        'published': gettext_lazy('Hiển thị trong thư viện'),
    }
    field_help = {
        'slug': gettext_lazy('Tự tạo từ tên phim; dùng chữ thường, số và dấu gạch nối.'),
        'poster': gettext_lazy('Ảnh dọc hiển thị trên thẻ phim.'),
        'artwork': gettext_lazy('Giữ mặc định nếu đã có ảnh bìa và ảnh nền.'),
        'categories': gettext_lazy('Gõ tên để tìm và chọn một hoặc nhiều thể loại.'),
        'actors': gettext_lazy('Gõ tên để tìm và chọn diễn viên trong phim.'),
        'directors': gettext_lazy('Gõ tên để tìm và chọn một hoặc nhiều đạo diễn của phim.'),
        'published': gettext_lazy('Bật khi thông tin phim đã sẵn sàng để người dùng khám phá.'),
        'imdb_id': gettext_lazy('Xác nhận đúng tác phẩm một lần rồi lưu. Điểm và ngày đối chiếu sẽ được cập nhật tự động.'),
        'imdb_rating_scope': gettext_lazy('Chọn toàn bộ loạt phim khi dùng mã IMDb của series cho một mục đang chia theo mùa.'),
    }
    fieldsets = (
        (gettext_lazy('Thông tin cơ bản'), {'fields': ('title', 'slug', 'description', ('kind', 'year', 'country')), 'classes': ('studio-basic',)}),
        (gettext_lazy('Hình ảnh'), {'fields': ('poster', 'backdrop', 'artwork'), 'classes': ('studio-artwork',)}),
        (gettext_lazy('Thể loại và diễn viên'), {'fields': ('categories', 'actors', 'original_voice_cast', 'directors'), 'classes': ('studio-relations',)}),
        ('Trailer', {'fields': ('trailer_url', 'trailer_file', 'trailer_credit'), 'description': gettext_lazy('Chọn một nguồn trailer: liên kết YouTube hoặc file MP4.'), 'classes': ('studio-trailer',)}),
        (gettext_lazy('Điểm IMDb'), {'fields': ('imdb_identity_guide', ('imdb_id', 'imdb_rating_scope'),
                                 ('imdb_rating', 'imdb_rating_votes', 'imdb_rating_checked_at'),
                                 ('imdb_rating_source', 'imdb_sync_status'),
                                 'imdb_sync_attempted_at', 'imdb_sync_error'), 'classes': ('studio-imdb',)}),
        (gettext_lazy('Xuất bản và quyền xem'), {'fields': ('published', 'is_vip', 'is_cinema_release'), 'classes': ('studio-publishing',)}),
        (gettext_lazy('Tương tác'), {'fields': ('poster_clicks',), 'description': gettext_lazy('Tổng số lần bấm poster/thẻ phim để mở thông tin; không phải lượt phát video.')}),
    )

    def get_search_results(self, request, queryset, search_term):
        return super().get_search_results(request, queryset, normalize_search(search_term))

    def get_fieldsets(self, request, obj=None):
        sections = []
        for title, options in super().get_fieldsets(request, obj):
            if title == gettext('Điểm IMDb'):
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
            self.message_user(request, gettext('Đồng bộ IMDb đang được tắt trong cấu hình.'), messages.WARNING)
        elif not obj.imdb_url:
            self.message_user(request, gettext('Lưu mã IMDb hợp lệ trước khi đồng bộ điểm.'), messages.WARNING)
        else:
            from ..imdb_sync import queue_imdb_sync
            count = queue_imdb_sync(self.model.objects.filter(pk=obj.pk, imdb_id=obj.imdb_id))
            self.message_user(request, gettext('Đã xếp hàng cập nhật điểm IMDb.') if count else gettext('Chưa xếp hàng được mục này.'),
                              messages.SUCCESS if count else messages.WARNING)
        return HttpResponseRedirect(reverse('admin:cinema_movie_change', args=[obj.pk]))

    @admin.action(description=gettext_lazy('Đồng bộ điểm IMDb'), permissions=['change'])
    def queue_selected_imdb(self, request, queryset):
        if not settings.IMDB_SYNC_ENABLED:
            self.message_user(request, gettext('Đồng bộ IMDb đang được tắt trong cấu hình.'), messages.WARNING)
            return
        from ..imdb_sync import queue_imdb_sync
        allowed = [obj.pk for obj in queryset.iterator() if self.has_change_permission(request, obj)]
        count = queue_imdb_sync(queryset.filter(pk__in=allowed))
        self.message_user(request, gettext('Đã xếp hàng %(count)s phim có mã IMDb hợp lệ.') % {'count': count},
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

    @admin.display(description=gettext_lazy('Đối chiếu tác phẩm'))
    def imdb_identity_guide(self, obj):
        query = ' '.join(str(value) for value in (obj.title, obj.year) if value) if obj and obj.pk else ''
        url = 'https://www.imdb.com/find/?' + urlencode({'q': query, 's': 'tt'})
        return format_html(gettext('Chọn đúng tên gốc, năm và loại tác phẩm. <a href="{}" target="_blank" rel="noopener noreferrer">Tìm trên IMDb ↗</a>'), url)

    @admin.display(description=gettext_lazy('Đồng bộ'))
    def imdb_sync_status(self, obj):
        if not obj or not obj.imdb_url:
            return gettext('Chưa gắn mã IMDb')
        if not settings.IMDB_SYNC_ENABLED:
            return gettext('Đang tắt')
        if obj.imdb_sync_requested_at and (not obj.imdb_sync_attempted_at or obj.imdb_sync_requested_at > obj.imdb_sync_attempted_at):
            return gettext('Đang chờ cập nhật')
        if obj.imdb_sync_error:
            return gettext('Chưa cập nhật được · giữ điểm đã có')
        if obj.imdb_rating_source == 'dataset' and obj.has_imdb_rating:
            return gettext('Đã cập nhật từ IMDb')
        return gettext('Chờ lần đồng bộ đầu tiên') if not obj.has_imdb_rating else gettext('Điểm nhập thủ công')

    @admin.display(description=gettext_lazy('Tên phim'), ordering='title')
    def movie_title(self, obj): return obj.title

    @admin.display(description=gettext_lazy('Năm'), ordering='year')
    def release_year(self, obj): return obj.year

    @admin.display(description=gettext_lazy('Loại phim'), ordering='kind')
    def movie_kind(self, obj): return obj.get_kind_display()

    @admin.display(description='IMDb', ordering='imdb_rating')
    def imdb_score(self, obj): return obj.imdb_rating

    @admin.display(description=gettext_lazy('Chiếu rạp'), boolean=True, ordering='is_cinema_release')
    def cinema_release(self, obj): return obj.is_cinema_release

    @admin.display(description='VIP', boolean=True, ordering='is_vip')
    def vip_only(self, obj): return obj.is_vip

    @admin.display(description=gettext_lazy('Đã xuất bản'), boolean=True, ordering='published')
    def is_published(self, obj): return obj.published


class EpisodeAdmin(LocalizedAdminMixin, admin.ModelAdmin):
    change_form_template = 'admin/cinema/episode/change_form.html'
    model_label = gettext_lazy('Tập phim')
    model_label_plural = gettext_lazy('Tập phim và video')
    list_display = ('episode_title', 'movie_name', 'episode_number', 'processing_state', 'duration_display')
    list_select_related = ('movie',)
    list_filter = ('status',)
    search_fields = ('movie__title', 'title')
    search_help_text = gettext_lazy('Tìm theo tên phim hoặc tên tập.')
    autocomplete_fields = ('movie',)
    readonly_fields = ('asset_identifier', 'processing_state', 'duration_display', 'processing_error')
    field_labels = {
        'movie': gettext_lazy('Phim'), 'number': gettext_lazy('Số tập'), 'title': gettext_lazy('Tên tập phim'),
        'source': gettext_lazy('File phim gốc'), 'status': gettext_lazy('Trạng thái'),
        'intro_start_seconds': gettext_lazy('Mở đầu từ giây'), 'intro_end_seconds': gettext_lazy('Mở đầu đến giây'),
        'credits_start_seconds': gettext_lazy('Danh đề từ giây'),
    }
    field_help = {'source': gettext_lazy('Chọn MP4, MKV, MOV hoặc WebM. Video được lưu riêng tư và xử lý trước khi phát.')}

    def get_fieldsets(self, request, obj=None):
        sections = [(gettext('Thông tin tập phim'), {'fields': ('movie', ('number', 'title'))})]
        if not obj or not obj.source:
            sections.append((gettext('Tải video'), {'fields': ('source',)}))
        sections.append((gettext('Mốc bỏ qua'), {
            'fields': (('intro_start_seconds', 'intro_end_seconds'), 'credits_start_seconds'),
            'description': gettext('Nhập số giây tính từ đầu video. Bỏ trống để ẩn nút tương ứng.'),
            'classes': ('collapse',),
        }))
        sections.append((gettext('Trạng thái xử lý'), {'fields': ('processing_state', 'duration_display', 'processing_error', 'asset_identifier')}))
        return sections

    def get_form(self, request, obj=None, **kwargs):
        base = super().get_form(request, obj, **kwargs)
        waiting_for_video = bool(obj and obj.status == 'planned' and not obj.source)

        class EpisodeForm(base):
            def __init__(self, *args, **form_kwargs):
                super().__init__(*args, **form_kwargs)
                if waiting_for_video and 'source' in self.fields:
                    self.fields['source'].required = False
                    self.fields['source'].help_text += gettext(' Có thể để trống khi tập đang chờ video.')

            def clean(self):
                cleaned = super().clean()
                error = getattr(request, '_video_upload_error', None)
                if error:
                    self.add_error('source' if 'source' in self.fields else None, error)
                return cleaned

        return EpisodeForm

    @staticmethod
    def _upload_progress_requested(request):
        return request.method == 'POST' and request.headers.get('X-Lumiere-Video-Upload') == '1'

    def changeform_view(self, request, object_id=None, form_url='', extra_context=None):
        response = super().changeform_view(request, object_id, form_url, extra_context)
        if not self._upload_progress_requested(request) or response.status_code != 200:
            return response

        context = getattr(response, 'context_data', None) or {}
        admin_form = context.get('adminform')
        if not admin_form or not admin_form.form.errors:
            return response

        form = admin_form.form
        errors = []
        for name, field_errors in form.errors.get_json_data().items():
            label = str(form[name].label) if name in form.fields else ''
            errors.extend({'label': label, 'message': entry['message']} for entry in field_errors)
        return JsonResponse({'errors': errors}, status=422)

    def _upload_response(self, request, obj, response):
        if not self._upload_progress_requested(request) or not isinstance(response, HttpResponseRedirect):
            return response

        location = response.url
        save_and_finish = not any(
            key in request.POST for key in ('_continue', '_addanother', '_saveasnew')
        )
        if save_and_finish and 'source' in request.FILES and self.has_view_or_change_permission(request, obj):
            location = reverse('admin:video_center') + '?' + urlencode({'episode': obj.pk})
        return JsonResponse({'redirect': location})

    def response_add(self, request, obj, post_url_continue=None):
        response = super().response_add(request, obj, post_url_continue)
        return self._upload_response(request, obj, response)

    def response_change(self, request, obj):
        response = super().response_change(request, obj)
        return self._upload_response(request, obj, response)

    @admin.display(description=gettext_lazy('Tên tập phim'), ordering='title')
    def episode_title(self, obj): return obj.title

    @admin.display(description=gettext_lazy('Phim'), ordering='movie__title')
    def movie_name(self, obj): return obj.movie.title

    @admin.display(description=gettext_lazy('Tập'), ordering='number')
    def episode_number(self, obj): return obj.number

    @admin.display(description=gettext_lazy('Trạng thái'), ordering='status')
    def processing_state(self, obj): return obj.get_status_display()

    @admin.display(description=gettext_lazy('Thời lượng'), ordering='duration')
    def duration_display(self, obj):
        minutes, seconds = divmod(max(0, round(obj.duration)), 60)
        return f'{minutes}:{seconds:02d}' if obj.duration else gettext('Chưa có')

    @admin.display(description=gettext_lazy('Thông báo xử lý'))
    def processing_error(self, obj): return obj.error or gettext('Không có lỗi')

    @admin.display(description=gettext_lazy('Mã video'))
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
    model_label = gettext_lazy('Thể loại')
    model_label_plural = gettext_lazy('Thể loại')
    list_display = ('display_name', 'path_slug', 'movie_count')
    search_fields = ('name',)
    prepopulated_fields = {'slug': ('name',)}
    field_labels = {'name': gettext_lazy('Tên thể loại'), 'slug': gettext_lazy('Đường dẫn')}

    @admin.display(description=gettext_lazy('Thể loại'), ordering='name')
    def display_name(self, obj): return obj.name

    @admin.display(description=gettext_lazy('Đường dẫn'), ordering='slug')
    def path_slug(self, obj): return obj.slug


class ActorAdmin(MovieCountAdminMixin, LocalizedAdminMixin, admin.ModelAdmin):
    model_label = gettext_lazy('Diễn viên')
    model_label_plural = gettext_lazy('Diễn viên')
    list_display = ('photo_preview', 'display_name', 'movie_count', 'biography')
    list_display_links = ('display_name',)
    search_fields = ('name',)
    readonly_fields = ('photo_preview',)
    field_labels = {
        'name': gettext_lazy('Tên diễn viên'), 'bio': gettext_lazy('Tiểu sử'), 'bio_source': gettext_lazy('Nguồn tiểu sử'),
        'photo': gettext_lazy('Ảnh chân dung'), 'photo_source': gettext_lazy('Nguồn ảnh'), 'photo_credit': gettext_lazy('Tác giả và giấy phép ảnh'),
    }
    field_help = {'photo_credit': gettext_lazy('Ghi tác giả, giấy phép và thông tin ghi công của ảnh nguồn.')}
    fieldsets = (
        (gettext_lazy('Thông tin'), {'fields': ('name', 'bio', 'bio_source')}),
        (gettext_lazy('Ảnh chân dung'), {'fields': ('photo', 'photo_preview', 'photo_source', 'photo_credit')}),
    )

    @admin.display(description=gettext_lazy('Ảnh'))
    def photo_preview(self, obj):
        if not obj or not obj.photo:
            return '—'
        return format_html('<img src="{}" alt="{}" width="56" height="70" style="object-fit:cover;border-radius:4px">',
                           obj.photo.url, obj.name)

    @admin.display(description=gettext_lazy('Diễn viên'), ordering='name')
    def display_name(self, obj): return obj.name

    @admin.display(description=gettext_lazy('Tiểu sử'))
    def biography(self, obj): return preview_text(obj.bio, 120)


class DirectorAdmin(ActorAdmin):
    model_label = gettext_lazy('Đạo diễn')
    model_label_plural = gettext_lazy('Đạo diễn')
    field_labels = {**ActorAdmin.field_labels, 'name': gettext_lazy('Tên đạo diễn')}
    search_fields = ('search_name',)
    ordering = ('name', 'pk')

    def get_search_results(self, request, queryset, search_term):
        return super().get_search_results(request, queryset, normalize_search(search_term))

    @admin.display(description=gettext_lazy('Đạo diễn'), ordering='name')
    def display_name(self, obj): return obj.name
