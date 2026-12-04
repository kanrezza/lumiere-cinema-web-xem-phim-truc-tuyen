"""Install reviewed actor/director profiles without overwriting editor changes."""
import json
import time
from pathlib import Path
from urllib.error import HTTPError, URLError

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from cinema.people_profiles import enrich_person, profile_target


class Command(BaseCommand):
    help = 'Bổ sung tiểu sử và ảnh diễn viên/đạo diễn đã đối chiếu, giữ ảnh và nội dung tự sửa.'

    def add_arguments(self, parser):
        parser.add_argument('--manifest', type=Path,
                            default=settings.BASE_DIR / 'cinema/catalog_data/people_profiles.json')
        parser.add_argument('--with-photos', action='store_true', help='Chỉ tải ảnh cho hồ sơ chưa có ảnh.')
        parser.add_argument('--dry-run', action='store_true', help='Kiểm tra danh tính; không ghi dữ liệu hoặc tải ảnh.')

    def handle(self, *args, **options):
        try:
            entries = json.loads(options['manifest'].read_text())
        except (OSError, ValueError) as error:
            raise CommandError('Chưa đọc được danh mục hồ sơ đã đối chiếu.') from error
        if not isinstance(entries, list) or len(entries) > 1000:
            raise CommandError('Danh mục hồ sơ cần là danh sách tối đa 1000 mục.')
        identities = set()
        for entry in entries:
            profile_target(entry)
            identity = (entry['kind'], entry['name'])
            if identity in identities:
                raise CommandError('Danh mục hồ sơ trùng tên và loại.')
            identities.add(identity)
        if options['dry_run']:
            self.stdout.write(f'{len(entries)} hồ sơ đã kiểm tra. Chưa ghi dữ liệu hoặc tải ảnh.')
            return
        counts = {'profiles': len(entries), 'bios_updated': 0, 'photos_added': 0, 'kept': 0}
        errors = []
        cache = {}
        for entry in entries:
            try:
                for attempt in range(3):
                    try:
                        changed = enrich_person(entry, with_photos=options['with_photos'], photo_cache=cache)
                        break
                    except HTTPError as error:
                        if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                            raise
                        time.sleep(2 ** (attempt + 1))
                    except URLError:
                        if attempt == 2:
                            raise
                        time.sleep(2 ** (attempt + 1))
                counts['bios_updated'] += int('bio' in changed)
                counts['photos_added'] += int('photo' in changed)
                counts['kept'] += int(not changed)
                self.stdout.write(f'{entry["kind"]}: {entry["name"]}: ' + (', '.join(changed) or 'giữ nguyên'))
            except (CommandError, ValidationError, OSError, ValueError) as error:
                errors.append(entry['name'])
                self.stderr.write(f'{entry["name"]}: {error}')
        self.stdout.write(json.dumps(counts, ensure_ascii=False))
        if errors:
            raise CommandError(f'{len(errors)} hồ sơ chưa cập nhật được; có thể chạy lại để bổ sung.')
