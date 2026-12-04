"""Apply reviewed catalog metadata without replacing an editor's work or media."""
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.management.base import CommandError
from django.db import transaction

from .catalog_preparation import MOVIE_FIELDS
from .imdb_sync import IMDB_ID, queue_imdb_sync
from .models import Actor, Category, Director, Episode, Movie


def validate_identity(identity):
    identifier = identity.get('id', '')
    if not isinstance(identifier, str) or not IMDB_ID.fullmatch(identifier):
        raise CommandError('Mã IMDb trong dữ liệu tham chiếu không hợp lệ.')
    if identity.get('scope') not in ('title', 'series'):
        raise CommandError('Cần ghi rõ phạm vi điểm IMDb của tác phẩm hoặc loạt phim.')
    source = urlsplit(identity.get('source', ''))
    if (source.scheme != 'https' or source.netloc not in ('www.imdb.com', 'imdb.com')
            or source.path != f'/title/{identifier}/' or source.query or source.fragment):
        raise CommandError('Nguồn xác nhận IMDb phải trỏ đến đúng tác phẩm.')
    return identifier


def validate_enrichment(catalog):
    if 'original_voice_cast' in catalog and type(catalog['original_voice_cast']) is not bool:
        raise CommandError('Phân loại lồng tiếng bản gốc cần là giá trị đúng hoặc sai.')
    try:
        Movie(**{field: catalog['movie'][field] for field in MOVIE_FIELDS}).full_clean(
            validate_unique=False, validate_constraints=False)
        for category in catalog['categories']:
            Category(name=category['name'], slug=category['slug']).full_clean(
                validate_unique=False, validate_constraints=False)
        for key, model in (('actors', Actor), ('directors', Director)):
            for person in catalog.get(key, []):
                model(name=person['name'], bio=person.get('bio', '')).full_clean(
                    validate_unique=False, validate_constraints=False)
        if catalog.get('imdb'):
            validate_identity(catalog['imdb'])
    except (KeyError, TypeError, ValueError, ValidationError) as error:
        raise CommandError('Metadata tham chiếu chưa phù hợp với mô hình phim/diễn viên/đạo diễn.') from error


def attach_imdb(movie, identity):
    """Only fill a missing, reviewed identity; never overwrite a saved mapping."""
    identifier = validate_identity(identity)
    if movie.imdb_id:
        if movie.imdb_id != identifier:
            raise CommandError(f'{movie.slug} đã có mã IMDb khác; cần đối chiếu thủ công.')
        return False
    changed = Movie.objects.filter(pk=movie.pk, imdb_id='', title=movie.title,
                                   year=movie.year, kind=movie.kind).update(
        imdb_id=identifier, imdb_rating_scope=identity['scope'])
    if changed:
        queue_imdb_sync(Movie.objects.filter(pk=movie.pk, imdb_id=identifier))
        movie.imdb_id = identifier
        movie.imdb_rating_scope = identity['scope']
    return bool(changed)


@transaction.atomic
def enrich_catalog(catalog):
    validate_enrichment(catalog)
    metadata = {field: catalog['movie'][field] for field in MOVIE_FIELDS}
    movie, created = Movie.objects.get_or_create(slug=metadata['slug'], defaults=metadata)
    movie = Movie.objects.select_for_update().get(pk=movie.pk)
    if any(getattr(movie, field) != metadata[field] for field in ('title', 'year', 'kind')):
        raise CommandError(f'Đường dẫn {movie.slug} đang dùng cho nội dung khác; giữ nguyên dữ liệu.')
    for entry in catalog['categories']:
        category, _ = Category.objects.get_or_create(slug=entry['slug'], defaults={'name': entry['name']})
        movie.categories.add(category)
    # Only classify a previously uncredited cast. An editor may intentionally
    # use the neutral label for mixed live-action/voice credits on a later run.
    if catalog.get('original_voice_cast') and catalog.get('actors') and not movie.actors.exists():
        Movie.objects.filter(pk=movie.pk).update(original_voice_cast=True)
        movie.original_voice_cast = True
    people_added = {}
    for key, model in (('actors', Actor), ('directors', Director)):
        people_added[key] = 0
        for entry in catalog.get(key, []):
            person, new = model.objects.get_or_create(name=entry['name'], defaults={'bio': entry.get('bio', '')})
            if not new and not person.bio and entry.get('bio'):
                model.objects.filter(pk=person.pk, bio='').update(bio=entry['bio'])
            getattr(movie, key).add(person)
            people_added[key] += int(new)
    # Only a newly created catalog gets placeholder episodes. Existing episodes,
    # source files, processing state and release decisions belong to the editor.
    if created:
        movie.full_clean()
        for row in catalog['episodes']:
            Episode.objects.create(movie=movie, number=row['number'], title=row['title'],
                                   source='', status='planned')
    mapped = attach_imdb(movie, catalog['imdb']) if catalog.get('imdb') else False
    return {'movie': movie, 'created': created, 'actors_added': people_added['actors'],
            'directors_added': people_added['directors'], 'mapped': mapped}


def publish_if_ready(movie):
    current = Movie.objects.get(pk=movie.pk)
    artwork = current.poster or current.backdrop
    if not current.description.strip() or not artwork or not artwork.storage.exists(artwork.name):
        raise CommandError(f'{current.title} còn thiếu giới thiệu hoặc ảnh hợp lệ; chưa công khai.')
    return Movie.objects.filter(pk=current.pk, published=False).update(published=True)
