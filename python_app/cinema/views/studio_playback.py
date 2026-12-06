"""Read playback counts separately from the catalog's lifetime poster clicks."""

from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, FilteredRelation, Q
from django.template.response import TemplateResponse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_safe

from ..models import Movie, PlaybackSession
from ..studio import can_view

WINDOWS = (7, 30, 90)
METRICS = {'starts': 'started', 'finishes': 'finished', 'failures': 'failed', 'stalls': 'stalled'}


@require_safe
def playback_stats(request, site):
    if not can_view(request.user, 'episode'):
        raise PermissionDenied
    days = {str(window): window for window in WINDOWS}.get(request.GET.get('days'), 30)
    cutoff = timezone.now() - timedelta(days=days)
    title_query = request.GET.get('q', '').strip()[:120]
    recent = PlaybackSession.objects.filter(recorded_at__gte=cutoff, episode__movie__published=True)
    if title_query:
        recent = recent.filter(episode__movie__title__icontains=title_query)
    movies = Movie.objects.filter(published=True).annotate(
        recent_playbacks=FilteredRelation(
            'episodes__playback_sessions', condition=Q(episodes__playback_sessions__recorded_at__gte=cutoff),
        ),
    )
    if title_query:
        movies = movies.filter(title__icontains=title_query)
    totals = recent.aggregate(**{
        key: Count('pk', filter=Q(**{field: True})) for key, field in METRICS.items()
    })
    ranked = movies.annotate(**{
        key: Count('recent_playbacks', filter=Q(**{f'recent_playbacks__{field}': True}))
        for key, field in METRICS.items()
    }).order_by('-starts', '-failures', '-poster_clicks', 'title', 'pk')
    page = Paginator(ranked, 25).get_page(request.GET.get('page'))
    for movie in page:
        movie.completion_percent = round(100 * movie.finishes / movie.starts) if movie.starts else None
    request.current_app = site.name
    return TemplateResponse(request, 'studio/playback_stats.html', {
        **site.each_context(request),
        'title': _('Thống kê lượt phát'), 'page_obj': page, 'windows': WINDOWS,
        'days': days, 'query': title_query, 'totals': totals,
    })
