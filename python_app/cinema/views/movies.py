"""Public film details and trailers."""

from django.utils.translation import gettext
from django.db.models import F
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET, require_POST

from ..engagement_models import MovieFollow
from ..models import Comment, Movie, MovieRequest, Watchlist
from ..movie_credits import credit_groups
from ..queries import catalog_movies, ready_first
from ..series import season_for, series_progress, show_seasons, show_title


def movie_detail(request, slug):
    movies = catalog_movies(request.user)
    movie = get_object_or_404(movies.prefetch_related('actors', 'directors'), slug=slug)
    episodes = list(movie.episodes.all())
    first_ready_episode = next((episode for episode in episodes if episode.status == 'ready'), None)
    resume_episode_id = getattr(movie, 'resume_episode_id', None)
    resume_episode = next((episode for episode in episodes if episode.pk == resume_episode_id), None)
    current_season = season_for(movie)
    all_seasons = show_seasons(movie, published_only=False)
    seasons = [season for season in all_seasons if season.movie.published]
    upcoming_episode = None
    if current_season:
        resume_episode, upcoming_episode = series_progress(request.user, seasons)
    journey_episode = resume_episode or upcoming_episode
    journey_season = season_for(journey_episode.movie) if journey_episode and current_season else None
    related = ready_first(movies.filter(categories__in=movie.categories.all()).exclude(pk=movie.pk).distinct())[:8]
    viewer_score = None
    if request.user.is_authenticated:
        viewer_score = movie.ratings.filter(user=request.user).values_list('score', flat=True).first()
    return render(request, 'cinema/movie.html', {
        'movie': movie, 'episodes': episodes, 'first_ready_episode': first_ready_episode,
        'resume_episode': resume_episode,
        'upcoming_episode': upcoming_episode,
        'current_season': current_season,
        'series_title': show_title(current_season) if current_season else '',
        'seasons': seasons,
        'journey_season': journey_season,
        'movie_credits': credit_groups(movie),
        'comments': movie.comments.filter(moderation_status=Comment.Status.PUBLISHED).select_related('user')[:50],
        'comment_count': movie.comments.filter(moderation_status=Comment.Status.PUBLISHED).count(),
        'pending_comments': movie.comments.filter(user=request.user, moderation_status=Comment.Status.PENDING)[:3] if request.user.is_authenticated else [],
        'score': movie.score,
        'viewer_score': viewer_score,
        'rating_choices': range(5, 0, -1),
        'saved': request.user.is_authenticated and Watchlist.objects.filter(user=request.user, movie=movie).exists(),
        'movie_following': (
            request.user.is_authenticated and movie.kind == 'series'
            and MovieFollow.objects.filter(
                user=request.user, movie_id__in=[season.movie.pk for season in all_seasons] or [movie.pk],
            ).exists()
        ),
        'movie_notify_pending': (
            request.user.is_authenticated and movie.kind != 'series' and first_ready_episode is None
            and MovieRequest.objects.filter(user=request.user, movie=movie).exists()
        ),
        'related': related,
    })


@require_GET
def movie_trailer(request, slug):
    movie = get_object_or_404(catalog_movies(), slug=slug)
    if not movie.has_trailer:
        raise Http404(gettext('Phim chưa có trailer.'))
    return render(request, 'cinema/trailer.html', {'movie': movie})


@require_GET
def movie_trailer_data(request, slug):
    movie = get_object_or_404(Movie, slug=slug, published=True)
    if not movie.has_trailer:
        raise Http404(gettext('Phim chưa có trailer.'))
    return JsonResponse({
        'title': movie.title,
        'embed_url': movie.trailer_embed_url,
        'video_url': movie.trailer_file.url if movie.trailer_file else '',
        'poster_url': movie.backdrop.url if movie.backdrop else movie.poster.url if movie.poster else '',
        'credit': movie.trailer_credit,
        'external_url': movie.trailer_url if movie.trailer_embed_url else '',
    }, headers={'Cache-Control': 'no-store'})


@require_POST
def movie_poster_click(request, slug):
    changed = Movie.objects.filter(slug=slug, published=True).update(poster_clicks=F('poster_clicks') + 1)
    if not changed:
        raise Http404(gettext('Không tìm thấy phim.'))
    return HttpResponse(status=204, headers={'Cache-Control': 'no-store'})
