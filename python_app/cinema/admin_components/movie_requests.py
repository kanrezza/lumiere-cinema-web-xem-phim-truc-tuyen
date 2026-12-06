"""Review title requests from the Studio."""
from urllib.parse import urlencode

from django import forms
from django.contrib import admin
from django.db.models import Count, OuterRef, Q, Subquery
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext as _, gettext_lazy

from .common import LocalizedAdminMixin
from ..movie_request_models import MovieRequest


class MovieRequestReviewForm(forms.ModelForm):
    apply_to_group = forms.BooleanField(
        label=gettext_lazy('Cập nhật các yêu cầu cùng tên'),
        help_text=gettext_lazy('Đối chiếu năm hoặc mùa trước khi cập nhật cả nhóm. Các yêu cầu đã liên kết với phim khác được giữ riêng.'),
        required=False,
    )


class MovieRequestAdmin(LocalizedAdminMixin, admin.ModelAdmin):
    model_label = MovieRequest._meta.verbose_name
    model_label_plural = MovieRequest._meta.verbose_name_plural
    form = MovieRequestReviewForm
    list_display = ('title', 'group_link', 'user', 'status', 'movie', 'created_at')
    list_filter = ('status',)
    list_select_related = ('user', 'movie')
    search_fields = ('title', 'user__username')
    readonly_fields = ('title', 'user', 'note', 'group_link', 'created_at', 'updated_at')
    fields = ('title', 'user', 'note', 'group_link', 'status', 'movie', 'apply_to_group', 'created_at', 'updated_at')
    autocomplete_fields = ('movie',)

    def has_add_permission(self, request):
        return False

    def get_queryset(self, request):
        groups = MovieRequest.objects.filter(title_key=OuterRef('title_key')).order_by().values('title_key')
        return super().get_queryset(request).annotate(
            group_size=Subquery(groups.annotate(size=Count('pk')).values('size')),
        )

    @admin.display(description=gettext_lazy('Cùng tên'), ordering='group_size', empty_value='—')
    def group_link(self, obj):
        if obj.group_size > 1:
            url = reverse('admin:cinema_movierequest_changelist')
            return format_html('<a href="{}?{}">{}</a>', url, urlencode({'title_key__exact': obj.title_key}), obj.group_size)
        return None

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if form.cleaned_data.get('apply_to_group'):
            updated = MovieRequest.objects.filter(title_key=obj.title_key).exclude(pk=obj.pk).filter(
                Q(movie__isnull=True) | Q(movie_id=obj.movie_id),
            ).update(movie_id=obj.movie_id, status=obj.status, updated_at=timezone.now())
            if updated:
                self.message_user(request, _('Đã cập nhật các yêu cầu cùng tên.'))
