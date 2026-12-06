"""Keep one series subscription across the season catalog's per-title rows."""

from collections import defaultdict
from dataclasses import dataclass

from .engagement_models import MovieFollow
from .models import Episode, Movie
from .series import season_for, seasons_by_show, show_seasons, show_title


def subscription_movie_ids(movie):
    seasons = show_seasons(movie, published_only=False)
    return [season.movie.pk for season in seasons] or [movie.pk]


def add_missing_follows(user, subscriptions):
    """Add season rows under the caller's account lock, preserving existing baselines."""
    if not subscriptions:
        return
    baseline_ids = [movie_id for movie_id, snapshot in subscriptions.items() if snapshot]
    ready_episodes = defaultdict(list)
    for movie_id, episode_id in Episode.objects.filter(
        movie_id__in=baseline_ids, status='ready',
    ).values_list('movie_id', 'pk'):
        ready_episodes[movie_id].append(episode_id)
    MovieFollow.objects.bulk_create([
        MovieFollow(user=user, movie_id=movie_id, initial_episode_ids=ready_episodes[movie_id])
        for movie_id in subscriptions
    ])


def follow_movie(user, movie):
    movie_ids = subscription_movie_ids(movie)
    if not MovieFollow.objects.filter(user=user, movie_id__in=movie_ids).exists():
        add_missing_follows(user, dict.fromkeys(movie_ids, True))


def _follow_groups(user):
    follows = MovieFollow.objects.filter(user=user, movie__kind='series').select_related('movie')
    seasonal = defaultdict(list)
    standalone = []
    for follow in follows:
        season = season_for(follow.movie)
        if season:
            seasonal[season.show].append(follow)
        elif follow.movie.published:
            standalone.append(follow)
    return seasonal, standalone


def missing_season_follows(user):
    seasonal, _ = _follow_groups(user)
    groups = seasons_by_show(seasonal)
    missing = {}
    for show, follows in seasonal.items():
        followed_ids = {follow.movie_id for follow in follows}
        started_at = min(follow.created_at for follow in follows)
        for season in groups.get(show, ()):
            if season.movie.pk not in followed_ids:
                # When upgrading an existing per-season follow, skip episodes already ready
                # in existing sibling seasons. A season added later is new to the subscriber.
                missing[season.movie.pk] = season.movie.created_at <= started_at
    return missing


@dataclass(frozen=True)
class FollowedShow:
    movie: Movie
    title: str


def followed_shows(user):
    seasonal, standalone = _follow_groups(user)
    groups = seasons_by_show(seasonal, published_only=True)
    items = [(follow.created_at, FollowedShow(follow.movie, follow.movie.title)) for follow in standalone]
    for show, follows in seasonal.items():
        if show in groups:
            first = groups[show][0]
            items.append((min(follow.created_at for follow in follows), FollowedShow(first.movie, show_title(first))))
    return [item for _, item in sorted(items, key=lambda pair: (pair[0], pair[1].movie.pk), reverse=True)]
