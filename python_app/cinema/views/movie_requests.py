"""Submit catalog requests and track your own requests."""
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from ..models import MovieRequest, User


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
            movie_request.user = user
            movie_request.save()
        messages.success(request, _('Đã gửi yêu cầu thêm phim.'))
        return redirect('movie_requests')

    requests = MovieRequest.objects.filter(user=request.user).select_related('movie')
    page = Paginator(requests, 20).get_page(request.GET.get('page'))
    return render(request, 'cinema/movie_requests.html', {'form': form, 'requests_page': page})
