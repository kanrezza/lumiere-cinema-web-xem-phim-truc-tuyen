"""Browse curated collections without showing unpublished titles."""
from django.http import Http404
from django.shortcuts import render
from django.utils.translation import gettext
from django.views.decorators.http import require_safe

from ..collections import COLLECTIONS, SECTIONS, collection_entries, collections_by_movie
from ..models import Movie
from ..queries import catalog_movies


@require_safe
def collections(request):
    movies = {
        movie.slug: movie
        for movie in Movie.objects.filter(published=True, slug__in=collections_by_movie())
        .only('slug', 'poster', 'backdrop', 'artwork')
    }
    cards = []
    for collection in COLLECTIONS:
        available = [entry.slug for entry in collection_entries(collection.slug) if entry.slug in movies]
        if not available:
            continue
        preferred = (slug for slug in collection.covers if slug in movies)
        cover_slugs = list(dict.fromkeys([*preferred, *available]))[:3]
        cards.append({
            'title': gettext(collection.title),
            'slug': collection.slug,
            'description': gettext(collection.description),
            'count': len(available),
            'covers': [movies[slug] for slug in cover_slugs],
        })
    return render(request, 'cinema/collections/index.html', {'collections': cards})


@require_safe
def collection_detail(request, slug):
    collection = next((spec for spec in COLLECTIONS if spec.slug == slug), None)
    if collection is None:
        raise Http404
    entries = collection_entries(collection.slug)
    movies = {
        movie.slug: movie
        for movie in catalog_movies(request.user).filter(slug__in=[entry.slug for entry in entries])
    }
    if not movies:
        raise Http404
    groups = {key: [] for key, _ in SECTIONS}
    for entry in entries:
        if entry.slug in movies:
            movie = movies[entry.slug]
            movie.collection_season = entry.season
            groups[entry.section].append(movie)
    sections = [
        {'key': key, 'label': gettext(label), 'movies': groups[key]}
        for key, label in SECTIONS if groups[key]
    ]
    return render(request, 'cinema/collections/detail.html', {
        'title': gettext(collection.title),
        'description': gettext(collection.description),
        'sections': sections,
    })
