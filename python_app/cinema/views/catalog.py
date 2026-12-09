"""Welcome page and searchable movie catalog endpoints."""

from django.utils.translation import gettext
import re
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.vary import vary_on_headers

from ..models import Actor, Category, Movie, Plan
from ..queries import catalog_movies, continue_cards, public_categories, public_country_groups, ready_first
from ..search import ranked_movie_search
from ..recommendations import recommendation_shelf
from ..language_preferences import taxonomy_label


def catalog_content_links(request):
    limits = {'q': 150, 'category': 100, 'country': 100, 'actor': 64, 'year': 32,
              'kind': 20, 'sort': 20, 'access': 20, 'availability': 24, 'release': 24, 'trailer': 12}
    current = {key: request.GET.get(key, '').strip()[:limit] for key, limit in limits.items()
               if request.GET.get(key, '').strip()}
    def link(label, key=None, value=None):
        query = dict(current)
        if key is None:
            active = not any(query.get(name) for name in ('availability', 'release', 'trailer'))
            for name in ('availability', 'release', 'trailer'):
                query.pop(name, None)
        else:
            active = query.get(key) == value
            if active:
                query.pop(key, None)
            else:
                query[key] = value
        return {'label': label, 'active': active,
                'href': reverse('catalog') + ('?' + urlencode(query) if query else '?sort=newest')}
    return [link(gettext('Tất cả')), link(gettext('Đã có phim'), 'availability', 'ready'),
            link(gettext('Chưa có bản xem'), 'availability', 'upcoming'),
            link(gettext('Phim chiếu rạp'), 'release', 'cinema'), link(gettext('Có trailer'), 'trailer', '1')]


def landing(request):
    """Public introduction stays distinct from the signed-in movie browser."""
    # Existing bookmarked filter links remain useful after moving discovery.
    if any(request.GET.get(key) for key in ('q', 'category', 'country', 'actor', 'year', 'kind', 'sort', 'page', 'access', 'availability', 'release', 'trailer')):
        return redirect(reverse('catalog') + '?' + request.GET.urlencode())
    movies = catalog_movies(request.user)
    return render(request, 'cinema/landing.html', {
        'landing_movies': list(ready_first(movies)[:7]),
        'featured': movies.filter(is_vip=False, ready_episode_id__isnull=False).first() or movies.filter(ready_episode_id__isnull=False).first() or movies.first(),
        'plans': Plan.objects.filter(active=True).order_by('price', 'pk'),
        'free_movie_count': movies.filter(is_vip=False).count(),
        'vip_movie_count': movies.filter(is_vip=True).count(),
        'landing_categories': Category.objects.filter(movie__published=True).distinct().order_by('name'),
    })


def catalog_results(request, context):
    page = context['page']
    genre = context['selected_category']
    actor = context['selected_actor']
    values = {
        'q': context['q'],
        'category': context['category'],
        'country': context['selected_country'],
        'year': context['selected_year'],
        'kind': request.GET.get('kind', ''),
        'sort': request.GET.get('sort', ''),
        'access': request.GET.get('access', ''),
        'actor': context['actor_filter'],
        'availability': context['availability'],
        'release': context['release'],
        'trailer': context['trailer_filter'],
    }
    active_filters = [
        (label, value) for label, value in (
            (gettext('Thể loại'), taxonomy_label(genre.name) if genre else ''),
            (gettext('Quốc gia'), taxonomy_label(values['country'])),
            (gettext('Diễn viên'), actor.name if actor else ''),
            (gettext('Năm'), values['year']),
        ) if value
    ]
    titles = [
        (values['q'], gettext('Kết quả cho “%(q)s”') % {'q': values['q']}),
        (actor, gettext('Phim có %(name)s') % {'name': actor.name} if actor else ''),
        (values['country'], gettext('Phim %(country)s') % {'country': taxonomy_label(values['country'])}),
        (genre, gettext('Phim %(genre)s') % {'genre': taxonomy_label(genre.name)} if genre else ''),
        (values['year'], gettext('Phim năm %(year)s') % {'year': values['year']}),
        (values['kind'] == 'movie', gettext('Phim lẻ')),
        (values['kind'] == 'series', gettext('Phim bộ')),
        (values['access'] == 'vip', gettext('Phim dành cho thành viên VIP')),
        (values['sort'] == 'rating', gettext('Phim được đánh giá cao')),
        (values['sort'] == 'popular', gettext('Phim được xem nhiều nhất')),
        (values['availability'] == 'ready', gettext('Xem được ngay')),
    ]
    pagination_query = {name: value for name, value in values.items() if value}

    def page_link(number):
        return '?' + urlencode({**pagination_query, 'page': number})

    return {
        'title': next((title for matches, title in titles if matches), gettext('Khám phá phim')),
        'count': page.paginator.count,
        'contentLinks': context['content_links'],
        'values': values,
        'categories': [{'value': item.slug, 'label': taxonomy_label(item.name)} for item in context['categories']],
        'countries': [{'value': item['name'], 'label': taxonomy_label(item['name'])} for item in context['countries']],
        'years': context['years'],
        'activeFilters': [f'{label}: {value}' for label, value in active_filters],
        'pagination': {
            'page': page.number,
            'pages': page.paginator.num_pages,
            'previous': page_link(page.previous_page_number()) if page.has_previous() else None,
            'next': page_link(page.next_page_number()) if page.has_next() else None,
        },
    }


@vary_on_headers('X-Lumiere-Catalog')
def catalog(request):
    movies = catalog_movies(request.user)
    categories = list(public_categories())
    country_groups = public_country_groups()
    country_options = [{'name': group['name'], 'count': group['count']} for group in country_groups]
    q = request.GET.get('q', '').strip()[:150]
    selected_year = request.GET.get('year', '').strip()[:32]
    years = list(Movie.objects.filter(published=True, year__range=(1, 9999)).order_by('-year').values_list('year', flat=True).distinct())
    category = request.GET.get('category', '')
    kind = request.GET.get('kind', '')
    country = request.GET.get('country', '').strip()[:100]
    selected_country_group = next((group for group in country_groups if group['name'].casefold() == country.casefold()), None)
    selected_country = selected_country_group['name'] if selected_country_group else country
    actor_filter = request.GET.get('actor', '').strip()[:64]
    selected_actor = None
    actor_id = None
    if re.fullmatch(r'[1-9][0-9]{0,18}', actor_filter):
        actor_id = int(actor_filter)
        if actor_id <= 9223372036854775807:
            selected_actor = Actor.objects.filter(pk=actor_id, movie__published=True).distinct().first()
        else:
            actor_id = None
    selected_category = next((genre for genre in categories if genre.slug == category), None)
    availability = request.GET.get('availability', '').strip()[:24]
    release = request.GET.get('release', '').strip()[:24]
    trailer_filter = request.GET.get('trailer', '').strip()[:12]
    is_browsing = any(request.GET.get(key) for key in ('q', 'category', 'country', 'actor', 'year', 'kind', 'sort', 'page', 'access', 'availability', 'release', 'trailer'))
    filtered = movies
    if selected_year:
        filtered = filtered.filter(year=int(selected_year)) if re.fullmatch(r'[1-9][0-9]{0,3}', selected_year) else filtered.none()
    if category: filtered = filtered.filter(categories__slug=category)
    if country:
        filtered = filtered.filter(country__in=selected_country_group['values']) if selected_country_group else filtered.none()
    if actor_filter:
        filtered = filtered.filter(actors__pk=actor_id) if actor_id else filtered.none()
    if kind in ('movie', 'series'): filtered = filtered.filter(kind=kind)
    if request.GET.get('access') == 'vip': filtered = filtered.filter(is_vip=True)
    elif request.GET.get('access') == 'free': filtered = filtered.filter(is_vip=False)
    if availability:
        filtered = filtered.filter(ready_episode_id__isnull=availability == 'upcoming') if availability in ('ready', 'upcoming') else filtered.none()
    if release:
        filtered = filtered.filter(is_cinema_release=True) if release == 'cinema' else filtered.none()
    if trailer_filter:
        filtered = filtered.exclude(trailer_url='', trailer_file='') if trailer_filter == '1' else filtered.none()
    if q:
        filtered = ranked_movie_search(filtered, q, Q(ready_episode_id__isnull=False))
    sort = request.GET.get('sort')
    if sort == 'rating': filtered = filtered.order_by('-score', '-created_at', '-pk')
    elif sort == 'popular': filtered = filtered.order_by('-poster_clicks', '-created_at', '-pk')
    elif sort == 'newest' and q: filtered = filtered.order_by('-created_at', '-pk')
    # Browsing without a search shows what can be watched before what is still being prepared.
    elif not q: filtered = ready_first(filtered)

    shelves = []
    ready_shelf = None
    ready_url = ''
    continue_watching = []
    featured_movies = []
    if not is_browsing:
        ready_movies = movies.filter(ready_episode_id__isnull=False)
        featured_movies = list(ready_movies[:3])
        can_play_vip = request.user.is_authenticated and request.user.is_active and (request.user.is_vip or request.user.is_staff)
        playable = ready_movies if can_play_vip else ready_movies.filter(is_vip=False)
        ready_filters = {'availability': 'ready'}
        if not can_play_vip:
            ready_filters['access'] = 'free'
        ready_url = reverse('catalog') + '?' + urlencode(ready_filters)
        playable_movies = list(playable[:12])
        if playable_movies:
            ready_shelf = {
                'title': gettext('Xem được ngay'), 'movies': playable_movies,
                'href': ready_url,
            }
        personal = recommendation_shelf(request.user)
        if personal:
            shelves.append(personal)
        vip_movies = list(ready_first(movies.filter(is_vip=True))[:12])
        if vip_movies:
            preparing = not any(film.ready_episode_id for film in vip_movies)
            subtitle = gettext('Những bộ phim VIP đang được chuẩn bị.') if preparing else gettext('Mở thêm những bộ phim dành riêng cho bạn.')
            shelves.append({'title': gettext('Dành cho thành viên VIP'), 'subtitle': subtitle, 'preparing': preparing, 'movies': vip_movies, 'href': reverse('catalog') + '?access=vip'})
        for genre in categories:
            if genre.published_count < 2:
                continue
            selections = list(ready_first(movies.filter(categories=genre))[:12])
            if not selections:
                continue
            shelves.append({'title': taxonomy_label(genre.name), 'subtitle': '', 'movies': selections, 'href': reverse('catalog') + '?' + urlencode({'category': genre.slug})})
            if len(shelves) >= 4:
                break
        # Films without video wait in their own shelf, where viewers can ask to be notified.
        upcoming = list(movies.filter(ready_episode_id__isnull=True)[:12])
        if upcoming:
            shelves.append({
                'title': gettext('Sắp có trên Lumière'),
                'subtitle': gettext('Mở phim và bấm “Báo tôi khi có phim” để nhận thông báo khi có bản xem.'),
                'preparing': True, 'movies': upcoming,
                'href': reverse('catalog') + '?availability=upcoming',
            })
        continue_watching = continue_cards(request.user)
    context = {
        'page': Paginator(filtered.distinct(), 12).get_page(request.GET.get('page')),
        'featured': featured_movies[0] if featured_movies else None,
        'categories': categories, 'q': q, 'category': category,
        'is_browsing': is_browsing, 'shelves': shelves, 'continue_watching': continue_watching,
        'ready_shelf': ready_shelf, 'ready_url': ready_url,
        'featured_movies': featured_movies,
        'countries': country_options, 'selected_country': selected_country,
        'years': years, 'selected_year': selected_year,
        'content_links': catalog_content_links(request), 'availability': availability,
        'release': release, 'trailer_filter': trailer_filter,
        'selected_category': selected_category, 'selected_actor': selected_actor, 'actor_filter': actor_filter,
    }
    if is_browsing:
        results = catalog_results(request, context)
        if request.headers.get('X-Lumiere-Catalog') == 'vue':
            results['gridHtml'] = render_to_string('cinema/catalog_grid.html', context, request=request)
            return JsonResponse(results, headers={'Cache-Control': 'private, no-store'})
        context['catalog_results'] = results
    return render(request, 'cinema/catalog.html', context)
