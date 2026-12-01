"""Import verified catalog posters and trailer links from bundled references."""
import io
import warnings
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from PIL import Image, ImageOps

from .models import Movie
from .trailers import validate_youtube_url


MAX_POSTER_BYTES = 8 * 1024 * 1024
ARTWORK_HOSTS = {
    'upload.wikimedia.org', 'lumiere-a.akamaihd.net', 'disney.images.edge.bamgrid.com',
    'static.tvmaze.com', 'image.tmdb.org', 'm.media-amazon.com',
    'images.moviesanywhere.com', 'images.cdn.prd.api.discomax.com',
    'media.themoviedb.org',
    'irs.www.warnerbros.com', 'artworks.thetvdb.com', 'is1-ssl.mzstatic.com',
    'www.fortunestarentertainment.com', 'eurekavideo.co.uk', 'www.eurekavideo.co.uk',
    'www.goldensunfilm.com', 'img.tvbaw.com',
    'image11.m1905.cn',
    'cdn.shopify.com',
    'metadata-static.plex.tv',
    'studio.blender.org',
}


def validate_poster_url(url):
    try:
        parsed = urlsplit(url)
        allowed = (parsed.scheme == 'https' and parsed.hostname in ARTWORK_HOSTS
                   and not parsed.username and not parsed.password and parsed.port is None)
    except (ValueError, TypeError):
        allowed = False
    if not allowed:
        raise ValidationError('Nguồn poster chưa nằm trong danh sách máy chủ hình ảnh đã đối chiếu.')


class PosterRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        validate_poster_url(new_url)
        return super().redirect_request(request, response, code, message, headers, new_url)


def download_artwork(url, *, portrait=True):
    validate_poster_url(url)
    request = Request(url, headers={'User-Agent': 'LumiereCatalog/1.0', 'Accept': 'image/*'})
    with build_opener(PosterRedirectHandler()).open(request, timeout=20) as response:
        data = response.read(MAX_POSTER_BYTES + 1)
    if len(data) > MAX_POSTER_BYTES:
        raise ValidationError('Poster vượt quá 8 MB.')
    return normalize_artwork(data, portrait=portrait)


def normalize_artwork(data, *, portrait=True):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                width, height = image.size
                if image.format not in ('JPEG', 'PNG', 'WEBP') or getattr(image, 'n_frames', 1) != 1:
                    raise ValidationError('Poster cần là ảnh tĩnh JPG, PNG hoặc WebP.')
                if min(width, height) <= 0 or max(width, height) > 8192 or width * height > 20_000_000:
                    raise ValidationError('Chọn ảnh hợp lệ, tối đa 20 megapixel.')
                image.verify()
            with Image.open(io.BytesIO(data)) as image:
                image = ImageOps.exif_transpose(image).convert('RGB')
                if (portrait and image.width >= image.height) or (not portrait and image.width <= image.height):
                    raise ValidationError('Poster cần là ảnh dọc; ảnh nền cần là ảnh ngang.')
                image.thumbnail((1200, 1800) if portrait else (1920, 1080), Image.Resampling.LANCZOS)
                clean = Image.new('RGB', image.size)
                clean.paste(image)
                output = io.BytesIO()
                clean.save(output, format='WEBP', quality=90)
        return output.getvalue()
    except ValidationError:
        raise
    except Exception as error:
        raise ValidationError('Không đọc được poster. Cần kiểm tra lại ảnh nguồn.') from error


def import_marketing(movie, catalog, *, poster_cache=None):
    poster_cache = poster_cache if poster_cache is not None else {}
    artwork = catalog.get('artwork', {})
    trailer = catalog.get('trailer', {})
    images = {}
    for field in ('poster', 'backdrop'):
        url = artwork.get(f'{field}_url', '')
        key = (url, field)
        if not getattr(movie, field) and url:
            if key not in poster_cache:
                poster_cache[key] = download_artwork(url, portrait=field == 'poster')
            images[field] = poster_cache[key]
    trailer_url = trailer.get('url', '')
    if trailer_url:
        validate_youtube_url(trailer_url)
    changed = []
    stored_files = []
    try:
        with transaction.atomic():
            current = Movie.objects.select_for_update().get(pk=movie.pk)
            for field, data in images.items():
                image = getattr(current, field)
                if image:
                    continue
                image.save(f'catalog-{current.slug}.webp', ContentFile(data), save=False)
                stored_files.append((image.storage, image.name))
                changed.append(field)
            if trailer_url and not current.trailer_url and not current.trailer_file:
                current.trailer_url = trailer_url
                credit = []
                if trailer.get('scope') == 'series':
                    credit.append('Trailer chung của loạt phim.')
                if trailer.get('note'):
                    credit.append(trailer['note'])
                credit.append(trailer.get('source', trailer_url))
                current.trailer_credit = ' '.join(credit)[:500]
                changed.extend(['trailer_url', 'trailer_credit'])
            if changed:
                current.save(update_fields=changed)
    except Exception:
        for storage, name in stored_files:
            storage.delete(name)
        raise
    return changed
