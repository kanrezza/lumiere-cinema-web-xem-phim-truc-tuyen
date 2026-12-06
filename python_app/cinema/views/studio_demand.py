"""Rank requests and show which catalog titles can move into video intake."""

from urllib.parse import urlencode

from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Case, Count, Exists, F, Max, Min, OuterRef, Value, When
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_safe

from ..models import Episode, Movie, MovieRequest
from ..movie_request_models import linked_movie_ready
from ..studio import can_view


def _episode_source(ref):
    return Exists(Episode.objects.filter(movie_id=ref).exclude(source=''))


@require_safe
def movie_demand(request, site):
    if not can_view(request.user, 'movierequest'):
        raise PermissionDenied
    filters = {
        'waiting': _('Chờ nguồn'),
        'source': _('Đã có file nguồn'),
        'ready': _('Đã có bản xem'),
        'all': _('Tất cả'),
    }
    selected = request.GET.get('state', '')
    if selected not in filters:
        selected = 'waiting'
    requests = MovieRequest.objects.annotate(
        ready=linked_movie_ready(OuterRef('movie_id')), has_source=_episode_source(OuterRef('movie_id')),
    )
    states = {
        'waiting': {'ready': False, 'has_source': False},
        'source': {'ready': False, 'has_source': True},
        'ready': {'ready': True},
    }
    groups = requests.filter(**states.get(selected, {})).order_by().annotate(
        group_key=Case(When(movie__isnull=True, then=F('title_key')), default=Value('')),
    ).values('movie_id', 'group_key', 'ready', 'has_source').annotate(
        title=Min('title'), requesters=Count('user_id', distinct=True), newest=Max('created_at'),
    ).order_by('-requesters', '-newest', 'movie_id', 'group_key')
    page = Paginator(groups, 24).get_page(request.GET.get('page'))
    movies = Movie.objects.in_bulk({row['movie_id'] for row in page if row['movie_id']})
    requests_url = reverse('admin:cinema_movierequest_changelist')
    for row in page:
        movie = movies.get(row['movie_id'])
        row['movie'] = movie
        row['state'] = filters['ready' if row['ready'] else 'source' if row['has_source'] else 'waiting']
        query = {'movie__exact': movie.pk} if movie else {'title_key__exact': row['group_key'], 'movie__isnull': 'True'}
        row['requests_url'] = requests_url + '?' + urlencode(query)

    # Show pending VIP titles even when nobody has requested them yet.
    vip_queue = Movie.objects.filter(published=True, is_vip=True).annotate(
        has_source=_episode_source(OuterRef('pk')),
    ).filter(~linked_movie_ready(OuterRef('pk'))).order_by('-has_source', 'title', 'pk')[:12]
    # Series followers are demand too: following an empty season waits for its first episode.
    followed_waiting = Movie.objects.filter(published=True, kind='series').filter(
        ~linked_movie_ready(OuterRef('pk')),
    ).annotate(
        followers=Count('moviefollow', distinct=True), has_source=_episode_source(OuterRef('pk')),
    ).filter(followers__gt=0).order_by('-followers', '-has_source', 'title', 'pk')[:12]
    request.current_app = site.name
    return TemplateResponse(request, 'studio/movie_demand.html', {
        **site.each_context(request),
        'title': _('Ưu tiên bổ sung phim'),
        'filters': filters.items(), 'selected': selected, 'page_obj': page,
        'vip_queue': vip_queue, 'followed_waiting': followed_waiting, 'requests_url': requests_url,
        'can_edit_movies': request.user.has_perm('cinema.change_movie'),
        'can_intake': request.user.has_perm('cinema.change_episode'),
    })
