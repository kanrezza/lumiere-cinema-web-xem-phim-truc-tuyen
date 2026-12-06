"""Review title requests from the Studio."""
from django.contrib import admin

from .common import LocalizedAdminMixin
from ..movie_request_models import MovieRequest


class MovieRequestAdmin(LocalizedAdminMixin, admin.ModelAdmin):
    model_label = MovieRequest._meta.verbose_name
    model_label_plural = MovieRequest._meta.verbose_name_plural
    list_display = ('title', 'user', 'status', 'movie', 'created_at')
    list_filter = ('status',)
    list_select_related = ('user', 'movie')
    search_fields = ('title', 'user__username')
    readonly_fields = ('title', 'user', 'note', 'created_at', 'updated_at')
    fields = ('title', 'user', 'note', 'status', 'movie', 'created_at', 'updated_at')
    autocomplete_fields = ('movie',)

    def has_add_permission(self, request):
        return False
