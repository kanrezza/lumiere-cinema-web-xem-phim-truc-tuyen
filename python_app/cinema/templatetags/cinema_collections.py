from django import template

from ..collections import collections_by_movie

register = template.Library()


@register.simple_tag
def movie_collection(movie):
    return collections_by_movie().get(movie.slug) if movie.published else None
