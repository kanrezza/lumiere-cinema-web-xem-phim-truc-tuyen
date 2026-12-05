"""Genre, country and actor directory endpoints."""

from django.utils.translation import gettext, gettext_lazy
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.text import Truncator
from django.views.decorators.vary import vary_on_headers

from ..models import Actor, Director
from ..queries import catalog_movies, public_categories, public_country_groups
from ..search import filter_actor_search, normalize_search
from ..language_preferences import taxonomy_label


def directory_response(request, template_name, context, data):
    if request.headers.get('X-Lumiere-Directory') == 'vue':
        return JsonResponse(data, headers={'Cache-Control': 'private, no-store'})
    return render(request, template_name, {**context, 'directory_data': data})


@vary_on_headers('X-Lumiere-Directory')
def discovery_index(request, kind):
    query = request.GET.get('q', '').strip()[:150]
    if kind == 'countries':
        items = [{'name': group['name'], 'count': group['count'],
                  'href': reverse('catalog') + '?' + urlencode({'country': group['name']})}
                 for group in public_country_groups()]
        title, eyebrow = gettext('Quốc gia'), gettext('KHÁM PHÁ THEO QUỐC GIA')
        description = gettext('Tìm những câu chuyện từ các nền điện ảnh có trong thư viện Lumière.')
    else:
        items = [{'name': genre.name, 'count': genre.published_count,
                  'href': reverse('catalog') + '?' + urlencode({'category': genre.slug})}
                 for genre in public_categories()]
        title, eyebrow = gettext('Thể loại'), gettext('KHÁM PHÁ THEO THỂ LOẠI')
        description = gettext('Chọn thể loại phù hợp với tâm trạng và tìm bộ phim tiếp theo của bạn.')
    total_count = len(items)
    search_term = normalize_search(query)
    if search_term:
        items = [item for item in items if search_term in normalize_search(item['name'])
                 or search_term in normalize_search(taxonomy_label(item['name']))]
    items = [{**item, 'name': taxonomy_label(item['name'])} for item in items]
    context = {
        'title': title, 'eyebrow': eyebrow, 'description': description,
        'discovery_kind': kind, 'items': items, 'q': query, 'total_count': total_count,
    }
    return directory_response(request, 'cinema/discovery_index.html', context, {
        'kind': kind,
        'title': title,
        'eyebrow': eyebrow,
        'description': description,
        'items': items,
        'query': query,
        'count': len(items),
        'url': reverse('countries' if kind == 'countries' else 'categories'),
        'catalogUrl': reverse('catalog'),
    })


def countries(request):
    return discovery_index(request, 'countries')


def categories(request):
    return discovery_index(request, 'categories')


PERSON_DIRECTORIES = {
    'actors': {'model': Actor, 'detail': 'actor', 'label': gettext_lazy('diễn viên'),
               'title': gettext_lazy('Diễn viên'), 'role': gettext_lazy('DIỄN VIÊN'), 'relation': 'actors',
               'description': gettext_lazy('Những gương mặt, giọng nói và câu chuyện phía sau vai diễn.')},
    'directors': {'model': Director, 'detail': 'director', 'label': gettext_lazy('đạo diễn'),
                  'title': gettext_lazy('Đạo diễn'), 'role': gettext_lazy('ĐẠO DIỄN'), 'relation': 'directors',
                  'description': gettext_lazy('Khám phá những người tạo nên thế giới và ngôn ngữ của mỗi bộ phim.')},
}


def published_people(model):
    return model.objects.annotate(
        film_count=Count('movie', filter=Q(movie__published=True), distinct=True),
    ).filter(film_count__gt=0)


def people_directory(request, kind):
    config = PERSON_DIRECTORIES[kind]
    query = request.GET.get('q', '').strip()[:150]
    people = published_people(config['model']).order_by('name', 'pk')
    if query:
        people = filter_actor_search(people, query)
    page = Paginator(people, 24).get_page(request.GET.get('page'))
    admin_url = reverse(f"admin:cinema_{config['detail']}_add") if request.user.has_perm(f"cinema.add_{config['detail']}") else None
    tabs = [{'label': row['title'], 'href': reverse(key), 'active': key == kind}
            for key, row in PERSON_DIRECTORIES.items()]
    context = {'actors': page, 'people': page, 'q': query, 'total_count': page.paginator.count,
               'person_label': config['label'], 'people_title': config['title'],
               'people_description': config['description'], 'person_detail_route': config['detail'],
               'people_url': reverse(kind), 'people_tabs': tabs, 'add_person_url': admin_url}
    return directory_response(request, 'cinema/actors.html', context, {
        'kind': kind,
        'title': config['title'],
        'personLabel': config['label'],
        'eyebrow': gettext('KHÁM PHÁ LUMIÈRE'),
        'description': config['description'],
        'items': [
            {'name': person.name, 'count': person.film_count,
             'href': reverse(config['detail'], args=[person.pk]),
             'photo': person.photo.url if person.photo else None,
             'bio': Truncator(person.bio).words(24)}
            for person in page
        ],
        'query': query,
        'count': page.paginator.count,
        'url': reverse(kind),
        'tabs': tabs,
        'catalogUrl': reverse('catalog'),
        'addPersonUrl': admin_url,
        'addActorUrl': admin_url if kind == 'actors' else None,
        'pagination': {
            'page': page.number,
            'pages': page.paginator.num_pages,
            'previous': '?' + urlencode({'q': query, 'page': page.previous_page_number()}) if page.has_previous() else None,
            'next': '?' + urlencode({'q': query, 'page': page.next_page_number()}) if page.has_next() else None,
        },
    })


@vary_on_headers('X-Lumiere-Directory')
def actors(request):
    return people_directory(request, 'actors')


@vary_on_headers('X-Lumiere-Directory')
def directors(request):
    return people_directory(request, 'directors')


def person_detail(request, pk, kind):
    config = PERSON_DIRECTORIES[kind]
    person = get_object_or_404(published_people(config['model']), pk=pk)
    return render(request, 'cinema/actor.html', {
        'actor': person, 'person': person, 'person_label': config['label'],
        'person_role': config['role'], 'people_url': reverse(kind),
        'filmography_title': gettext('Phim đạo diễn') if kind == 'directors' else gettext('Phim tham gia'),
        'movies': catalog_movies(request.user).filter(**{config['relation']: person}),
    })


def actor_detail(request, pk):
    return person_detail(request, pk, 'actors')


def director_detail(request, pk):
    return person_detail(request, pk, 'directors')
