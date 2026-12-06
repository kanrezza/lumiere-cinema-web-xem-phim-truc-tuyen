"""Navigate seasons backed by the catalog's existing Movie and Episode rows."""

from collections import defaultdict
from dataclasses import dataclass
import re

from django.db.models import Q
from django.utils.translation import gettext

from .access import can_watch
from .models import Episode, Movie
from .queries import public_history


_SEASON_SLUG = re.compile(r'(?P<show>.+)-season-(?P<number>[1-9][0-9]*)\Z')
_VAMPIRE_EXPERT = 'lam-ching-ying-vampire-expert'
_VAMPIRE_SEASONS = {f'{_VAMPIRE_EXPERT}-{number}': number for number in (1, 2)}


@dataclass(frozen=True)
class Season:
    show: str
    number: int
    movie: Movie


def season_for(movie):
    if movie.kind != 'series':
        return None
    if movie.slug in _VAMPIRE_SEASONS:
        return Season(_VAMPIRE_EXPERT, _VAMPIRE_SEASONS[movie.slug], movie)
    season = _SEASON_SLUG.fullmatch(movie.slug)
    if season:
        return Season(season['show'], int(season['number']), movie)
    return None


def show_title(season):
    if season.show == 'courage-the-cowardly-dog':
        return gettext('Chú chó nhút nhát')
    if season.show == _VAMPIRE_EXPERT:
        return gettext('Cương Thi Đạo Trưởng')
    return re.sub(
        r'\s+(?:[–—-]\s*)?(?:Mùa|Season)\s+[0-9]+\Z', '', season.movie.title, flags=re.IGNORECASE,
    )


def seasons_by_show(shows, *, published_only=False):
    if not shows:
        return {}
    conditions = Q(pk__in=[])
    for show in shows:
        conditions |= Q(slug__startswith=f'{show}-season-')
    if _VAMPIRE_EXPERT in shows:
        conditions |= Q(slug__in=_VAMPIRE_SEASONS)
    movies = Movie.objects.filter(conditions, kind='series').order_by()
    if published_only:
        movies = movies.filter(published=True)
    groups = defaultdict(list)
    for movie in movies:
        season = season_for(movie)
        if season and season.show in shows:
            groups[season.show].append(season)
    return {show: sorted(seasons, key=lambda item: item.number) for show, seasons in groups.items()}


def show_seasons(movie, *, published_only=True):
    season = season_for(movie)
    if season is None:
        return []
    return seasons_by_show({season.show}, published_only=published_only).get(season.show, [])


def next_viewable_episode(user, episode, seasons, *, current_episodes=None):
    if current_episodes is None:
        current_episodes = episode.movie.episodes.all()
    later = [item for item in current_episodes if item.number > episode.number]
    if later:
        return next((item for item in later if can_watch(user, item)), None)
    season = season_for(episode.movie)
    if season is None:
        return None
    following = next((item for item in seasons if item.number == season.number + 1), None)
    if following is None:
        return None
    first = Episode.objects.filter(movie=following.movie).select_related('movie').first()
    return first if can_watch(user, first) else None


def series_progress(user, seasons):
    if not seasons:
        return None, None
    history = public_history(user).filter(
        episode__movie_id__in=[season.movie.pk for season in seasons], position__gt=0, episode__duration__gt=0,
    )
    if user.is_authenticated and not (user.is_staff or user.is_vip):
        history = history.filter(episode__movie__is_vip=False)
    recent = history.select_related('episode__movie').first()
    if recent is None:
        return None, None
    if recent.position < recent.episode.duration - 1:
        return recent.episode, None
    return None, next_viewable_episode(user, recent.episode, seasons)
