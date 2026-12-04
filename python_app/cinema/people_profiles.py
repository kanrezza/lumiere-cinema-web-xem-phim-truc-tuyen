"""Apply reviewed person profiles and retain image attribution and editor changes."""
import io
import warnings
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.management.base import CommandError
from django.core.validators import URLValidator
from django.db import transaction
from PIL import Image, ImageOps

from .models import Actor, Director


PERSON_MODELS = {'actor': Actor, 'director': Director}
PHOTO_HOSTS = {
    'upload.wikimedia.org', 'thumb.wikimedia.org', 'image.tmdb.org',
    'studio.blender.org', 'archiv.hbksaar.de', 'pic8.iqiyipic.com',
    'www.artsvision.co.jp', 'kiramune.jp', 'stat.ameba.jp',
    'billkoppanimation.com',
}
MAX_PHOTO_BYTES = 12 * 1024 * 1024
MAX_PHOTO_PIXELS = 30_000_000
source_url_validator = URLValidator(schemes=['https'])


def validate_photo_url(url):
    try:
        parsed = urlsplit(url)
        valid = (parsed.scheme == 'https' and parsed.hostname in PHOTO_HOSTS
                 and not parsed.username and not parsed.password and parsed.port is None)
    except (TypeError, ValueError):
        valid = False
    if not valid:
        raise ValidationError('Ảnh chân dung cần dùng nguồn HTTPS từ máy chủ hình ảnh đã đối chiếu.')


class PersonPhotoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        validate_photo_url(new_url)
        return super().redirect_request(request, response, code, message, headers, new_url)


def normalize_person_photo(data):
    """Limit resource use, remove EXIF, and resize without changing a person's face."""
    if len(data) > MAX_PHOTO_BYTES:
        raise ValidationError('Ảnh chân dung vượt quá 12 MB.')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                width, height = image.size
                if (image.format not in ('JPEG', 'PNG', 'WEBP') or getattr(image, 'n_frames', 1) != 1
                        or min(width, height) <= 0 or max(width, height) > 12000
                        or width * height > MAX_PHOTO_PIXELS):
                    raise ValidationError('Chọn ảnh tĩnh JPG, PNG hoặc WebP, tối đa 30 megapixel.')
                image.verify()
            with Image.open(io.BytesIO(data)) as image:
                image = ImageOps.exif_transpose(image).convert('RGB')
                image.thumbnail((800, 1000), Image.Resampling.LANCZOS)
                clean = Image.new('RGB', image.size)
                clean.paste(image)
                output = io.BytesIO()
                clean.save(output, format='WEBP', quality=88)
        return output.getvalue()
    except ValidationError:
        raise
    except Exception as error:
        raise ValidationError('Không đọc được ảnh chân dung. Cần kiểm tra lại ảnh nguồn.') from error


def download_person_photo(url):
    validate_photo_url(url)
    request = Request(url, headers={'User-Agent': 'LumierePersonProfiles/1.0', 'Accept': 'image/*'})
    with build_opener(PersonPhotoRedirectHandler()).open(request, timeout=20) as response:
        # Validate the final URL too, including non-redirect handlers in tests.
        validate_photo_url(response.geturl())
        data = response.read(MAX_PHOTO_BYTES + 1)
    return normalize_person_photo(data)


def validate_profile_entry(entry):
    if not isinstance(entry, dict) or entry.get('kind') not in PERSON_MODELS:
        raise CommandError('Hồ sơ cần loại actor hoặc director.')
    for key in ('name', 'expected_bio', 'bio', 'bio_source'):
        if not isinstance(entry.get(key), str):
            raise CommandError(f'Hồ sơ thiếu trường văn bản {key}.')
    if not entry['name'].strip() or len(entry['name']) > 150 or not entry['bio'].strip():
        raise CommandError('Hồ sơ cần tên và tiểu sử hợp lệ.')
    for key in ('bio_source', 'photo_source'):
        value = entry.get(key, '')
        if not isinstance(value, str) or len(value) > 1000:
            raise CommandError('Nguồn hồ sơ không hợp lệ.')
        if value:
            try:
                source_url_validator(value)
            except ValidationError as error:
                raise CommandError('Nguồn hồ sơ cần là liên kết HTTPS hợp lệ.') from error
    if not entry['bio_source']:
        raise CommandError('Cần ghi nguồn đối chiếu tiểu sử.')
    if not isinstance(entry.get('photo_credit', ''), str):
        raise CommandError('Ghi công ảnh cần là văn bản.')
    url = entry.get('photo_url', '')
    if not isinstance(url, str):
        raise CommandError('Đường dẫn ảnh chân dung không hợp lệ.')
    if url:
        try:
            validate_photo_url(url)
        except ValidationError as error:
            raise CommandError(error.messages[0]) from error
        if not entry.get('photo_source') or not entry.get('photo_credit', '').strip():
            raise CommandError('Ảnh chân dung cần có nguồn và ghi công.')
    return PERSON_MODELS[entry['kind']]


def profile_target(entry):
    model = validate_profile_entry(entry)
    try:
        return model.objects.get(name=entry['name'])
    except model.DoesNotExist as error:
        raise CommandError(f'Chưa có hồ sơ {entry["name"]}; không tự tạo người từ nguồn ngoài.') from error
    except model.MultipleObjectsReturned as error:
        raise CommandError(f'Tên {entry["name"]} trùng nhiều hồ sơ; cần đối chiếu thủ công.') from error


def enrich_person(entry, *, with_photos=False, photo_cache=None):
    person = profile_target(entry)
    model = type(person)
    cache = photo_cache if photo_cache is not None else {}
    photo_data = None
    if with_photos and not person.photo and entry.get('photo_url'):
        url = entry['photo_url']
        if url not in cache:
            cache[url] = download_person_photo(url)
        photo_data = cache[url]
    changed = []
    stored = None
    try:
        with transaction.atomic():
            current = model.objects.select_for_update().get(pk=person.pk)
            if current.name != entry['name']:
                raise CommandError('Tên hồ sơ vừa được sửa; cần đối chiếu lại dữ liệu tham chiếu.')
            if current.bio == entry['expected_bio'] and current.bio != entry['bio']:
                current.bio = entry['bio']
                current.bio_source = entry['bio_source']
                changed.extend(['bio', 'bio_source'])
            elif current.bio == entry['bio'] and not current.bio_source:
                current.bio_source = entry['bio_source']
                changed.append('bio_source')
            if photo_data is not None and not current.photo:
                current.photo.save(f'{entry["kind"]}-{current.pk}.webp', ContentFile(photo_data), save=False)
                stored = (current.photo.storage, current.photo.name)
                current.photo_source = entry['photo_source']
                current.photo_credit = entry['photo_credit']
                changed.extend(['photo', 'photo_source', 'photo_credit'])
            if changed:
                current.save(update_fields=changed)
    except Exception:
        if stored:
            stored[0].delete(stored[1])
        raise
    return changed
