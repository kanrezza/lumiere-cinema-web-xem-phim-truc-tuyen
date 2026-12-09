"""Submit catalog requests and track your own requests."""
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, F, Max, OuterRef, Q, Subquery
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from ..models import MovieRequest, User
from ..movie_request_models import linked_movie_ready, request_title_key
from ..queries import catalog_movies
from ..search import normalize_search, ranked_movie_search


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
        elif request.POST.get('join') == '1':
            messages.success(request, _('Đã ghi nhận: bạn cũng muốn xem phim này.'))
        else:
            messages.success(request, _('Đã gửi yêu cầu thêm phim.'))
        return redirect('movie_requests')

    requests = MovieRequest.objects.filter(user=request.user).select_related('movie').annotate(
        movie_ready=linked_movie_ready(OuterRef('movie_id')),
    )
    page = Paginator(requests, 20).get_page(request.GET.get('page'))
    return render(request, 'cinema/movie_requests.html', {'form': form, 'requests_page': page})


@login_required
@require_GET
@never_cache
def movie_request_suggestions(request):
    """While a viewer types a request: films already in the catalog, then what others asked for."""
    user = request.user
    if not user.is_active or user.erased_at:
        raise PermissionDenied
    query = request.GET.get('q', '').strip()[:200]
    normalized = normalize_search(query)
    payload = {'query': query, 'movies': [], 'requests': []}
    if len(normalized) < 2:
        return JsonResponse(payload)

    # Title and original-title matches only: a synopsis mention is not the film being asked for.
    titled = catalog_movies(user).filter(
        Q(search_title__contains=normalized) | Q(search_description__contains='ten goc: ' + normalized),
    )
    films = list(ranked_movie_search(titled, normalized, Q(ready_episode_id__isnull=False))[:4])
    waiting = set(MovieRequest.objects.filter(
        user=user, movie_id__in=[film.pk for film in films],
    ).values_list('movie_id', flat=True))
    for film in films:
        ready = film.ready_episode_id is not None
        series = film.kind == 'series'
        payload['movies'].append({
            'id': film.pk, 'title': film.title, 'meta': f'{film.year} · {film.get_kind_display()}',
            'url': reverse('movie', args=[film.slug]), 'ready': ready, 'series': series,
            'waiting': film.pk in waiting,
            'notify_url': reverse('movie_notify', args=[film.slug]) if not ready and not series else '',
        })

    # Open text requests from other viewers. Only titles and head counts are shared, never notes or names.
    open_requests = MovieRequest.objects.filter(movie__isnull=True).exclude(status=MovieRequest.Status.AVAILABLE)
    # Show the group under the spelling its first requester typed, accents and capitals included.
    first_title = open_requests.filter(title_key=OuterRef('title_key')).order_by('created_at', 'pk').values('title')[:1]
    groups = open_requests.filter(search_title__contains=normalized).values('title_key').annotate(
        first_title=Subquery(first_title), people=Count('user_id', distinct=True),
        mine=Count('user_id', filter=Q(user=user), distinct=True), newest=Max('created_at'),
    ).filter(people__gt=F('mine')).order_by('-people', '-newest')[:3]
    payload['requests'] = [{
        'title': group['first_title'], 'people': group['people'], 'joined': bool(group['mine']),
    } for group in groups]
    return JsonResponse(payload)
