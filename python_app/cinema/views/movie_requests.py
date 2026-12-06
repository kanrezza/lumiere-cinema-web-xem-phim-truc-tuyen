"""Submit catalog requests and track your own requests."""
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import OuterRef
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from ..models import MovieRequest, User
from ..movie_request_models import linked_movie_ready, request_title_key
from ..search import normalize_search


class MovieRequestForm(forms.ModelForm):
    class Meta:
        model = MovieRequest
        fields = ('title', 'note')
        widgets = {'note': forms.Textarea(attrs={'rows': 3})}


@login_required
@require_http_methods(['GET', 'HEAD', 'POST'])
def movie_requests(request):
    if not request.user.is_active or request.user.erased_at:
        raise PermissionDenied

    form = MovieRequestForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=request.user.pk)
            if not user.is_active or user.erased_at:
                raise PermissionDenied
            movie_request = form.save(commit=False)
            same_title_notes = MovieRequest.objects.filter(
                user=user, title_key=request_title_key(movie_request.title),
            ).values_list('note', flat=True)
            duplicate = any(normalize_search(note) == normalize_search(movie_request.note) for note in same_title_notes)
            if not duplicate:
                movie_request.user = user
                movie_request.save()
        if duplicate:
            messages.info(request, _('Bạn đã gửi yêu cầu này.'))
        else:
            messages.success(request, _('Đã gửi yêu cầu thêm phim.'))
        return redirect('movie_requests')

    requests = MovieRequest.objects.filter(user=request.user).select_related('movie').annotate(
        movie_ready=linked_movie_ready(OuterRef('movie_id')),
    )
    page = Paginator(requests, 20).get_page(request.GET.get('page'))
    return render(request, 'cinema/movie_requests.html', {'form': form, 'requests_page': page})
