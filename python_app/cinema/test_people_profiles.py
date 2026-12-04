"""Reviewed person imports retain attribution and protect manual edits and local files."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.admin.sites import AdminSite
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase
from PIL import Image

from .admin_components.catalog import ActorAdmin, DirectorAdmin
from .models import Actor, Director
from .people_profiles import (
    MAX_PHOTO_BYTES, PersonPhotoRedirectHandler, download_person_photo,
    enrich_person, normalize_person_photo, validate_photo_url,
)


def image_bytes(size=(600, 800)):
    output = io.BytesIO()
    image = Image.new('RGB', size, 'orange')
    image.save(output, 'JPEG', exif=Image.Exif())
    return output.getvalue()


class PersonPhotoValidationTests(SimpleTestCase):
    def test_only_reviewed_https_hosts_are_followed(self):
        for host in ('upload.wikimedia.org', 'thumb.wikimedia.org', 'image.tmdb.org'):
            validate_photo_url(f'https://{host}/person.jpg')
        for url in ('http://upload.wikimedia.org/x.jpg', 'https://upload.wikimedia.org.evil.test/x.jpg',
                    'https://user@upload.wikimedia.org/x.jpg', 'https://upload.wikimedia.org:443/x.jpg',
                    'https://127.0.0.1/x.jpg', 'file:///private/image.jpg'):
            with self.subTest(url=url), self.assertRaises(ValidationError):
                validate_photo_url(url)
        with self.assertRaises(ValidationError):
            PersonPhotoRedirectHandler().redirect_request(None, None, 302, '', {}, 'https://127.0.0.1/private')

    def test_normalization_preserves_shape_and_bounds_size_without_cropping(self):
        for size, expected in (((600, 800), (600, 800)), ((1600, 900), (800, 450))):
            with Image.open(io.BytesIO(normalize_person_photo(image_bytes(size)))) as result:
                self.assertEqual(result.format, 'WEBP')
                self.assertEqual(result.size, expected)
                self.assertFalse(result.getexif())

    def test_bad_bitmap_or_excessive_bytes_are_rejected(self):
        for data in (b'<svg>not a portrait</svg>', b'\0' * (MAX_PHOTO_BYTES + 1)):
            with self.assertRaises(ValidationError):
                normalize_person_photo(data)

    def test_final_response_url_is_checked_and_reads_are_bounded(self):
        with patch('cinema.people_profiles.build_opener') as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.geturl.return_value = 'https://127.0.0.1/private'
            with self.assertRaises(ValidationError):
                download_person_photo('https://upload.wikimedia.org/person.jpg')
            response.read.assert_not_called()
            response.geturl.return_value = 'https://upload.wikimedia.org/person.jpg'
            response.read.return_value = image_bytes()
            download_person_photo('https://upload.wikimedia.org/person.jpg')
            response.read.assert_called_once_with(MAX_PHOTO_BYTES + 1)


class PeopleProfileImportTests(TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.storage = FileSystemStorage(location=self.folder.name)
        for model in (Actor, Director):
            mocked = patch.object(model._meta.get_field('photo'), 'storage', self.storage)
            mocked.start()
            self.addCleanup(mocked.stop)
        self.actor = Actor.objects.create(name='Reviewed actor', bio='Old short biography.')
        self.director = Director.objects.create(name='Reviewed director', bio='')
        self.entry = {
            'kind': 'actor', 'name': self.actor.name, 'expected_bio': self.actor.bio,
            'bio': 'A longer, reviewed biography with career details.',
            'bio_source': 'https://en.wikipedia.org/wiki/Reviewed_actor',
            'photo_url': 'https://upload.wikimedia.org/person.jpg',
            'photo_source': 'https://commons.wikimedia.org/wiki/File:Person.jpg',
            'photo_credit': 'Photographer / CC BY-SA 4.0',
        }

    def manifest(self, entries):
        path = Path(self.folder.name) / 'profiles.json'
        path.write_text(json.dumps(entries))
        return path

    def test_import_applies_bio_and_attributed_optimized_photo_and_is_idempotent(self):
        data = normalize_person_photo(image_bytes())
        with patch('cinema.people_profiles.download_person_photo', return_value=data) as download:
            changed = enrich_person(self.entry, with_photos=True)
            self.assertEqual(set(changed), {'bio', 'bio_source', 'photo', 'photo_source', 'photo_credit'})
            self.assertEqual(enrich_person(self.entry, with_photos=True), [])
        download.assert_called_once_with(self.entry['photo_url'])
        self.actor.refresh_from_db()
        self.assertEqual(self.actor.bio, self.entry['bio'])
        self.assertEqual(self.actor.photo_credit, self.entry['photo_credit'])
        self.assertEqual(self.actor.photo_source, self.entry['photo_source'])
        self.assertTrue(Path(self.actor.photo.path).is_file())

    def test_import_leaves_manually_edited_bio_and_photo_alone_without_download(self):
        self.actor.bio = 'Edited by administrator.'
        self.actor.photo = 'people/custom.webp'
        self.actor.photo_source = 'https://example.org/custom'
        self.actor.photo_credit = 'Custom credit'
        self.actor.save()
        with patch('cinema.people_profiles.download_person_photo') as download:
            self.assertEqual(enrich_person(self.entry, with_photos=True), [])
        download.assert_not_called()
        self.actor.refresh_from_db()
        self.assertEqual(self.actor.bio, 'Edited by administrator.')
        self.assertEqual(self.actor.photo.name, 'people/custom.webp')
        self.assertEqual(self.actor.photo_credit, 'Custom credit')

    def test_photo_can_fill_while_an_edited_biography_is_preserved(self):
        self.actor.bio = 'Editor biography'
        self.actor.save(update_fields=['bio'])
        with patch('cinema.people_profiles.download_person_photo', return_value=normalize_person_photo(image_bytes())):
            changed = enrich_person(self.entry, with_photos=True)
        self.actor.refresh_from_db()
        self.assertNotIn('bio', changed)
        self.assertEqual(self.actor.bio, 'Editor biography')
        self.assertTrue(self.actor.photo)

    def test_photo_download_happens_before_database_transaction_and_respects_racing_upload(self):
        def download(url):
            # A local upload completing during the network call must win.
            Actor.objects.filter(pk=self.actor.pk).update(photo='people/upload.webp')
            return normalize_person_photo(image_bytes())
        with patch('cinema.people_profiles.download_person_photo', side_effect=download):
            changed = enrich_person(self.entry, with_photos=True)
        self.actor.refresh_from_db()
        self.assertNotIn('photo', changed)
        self.assertEqual(self.actor.photo.name, 'people/upload.webp')
        self.assertFalse(list(Path(self.folder.name).rglob('*.webp')))

    def test_failed_database_save_removes_newly_written_photo(self):
        with patch('cinema.people_profiles.download_person_photo', return_value=normalize_person_photo(image_bytes())):
            with patch.object(Actor, 'save', side_effect=RuntimeError('Database failure')):
                with self.assertRaises(RuntimeError):
                    enrich_person(self.entry, with_photos=True)
        self.assertFalse(list(Path(self.folder.name).rglob('*.webp')))
        self.actor.refresh_from_db()
        self.assertEqual(self.actor.bio, self.entry['expected_bio'])

    def test_bio_only_import_never_downloads_and_directors_use_same_contract(self):
        director_entry = {**self.entry, 'kind': 'director', 'name': self.director.name, 'expected_bio': ''}
        with patch('cinema.people_profiles.download_person_photo') as download:
            self.assertEqual(set(enrich_person(director_entry)), {'bio', 'bio_source'})
        download.assert_not_called()
        self.director.refresh_from_db()
        self.assertEqual(self.director.bio, self.entry['bio'])
        self.assertFalse(self.director.photo)

    def test_missing_or_ambiguous_identity_never_creates_person(self):
        with self.assertRaises(CommandError):
            enrich_person({**self.entry, 'name': 'Unknown actor'})
        Actor.objects.create(name=self.actor.name)
        with self.assertRaises(CommandError):
            enrich_person(self.entry)
        self.assertEqual(Actor.objects.count(), 2)

    def test_missing_photo_attribution_and_non_https_sources_reject_manifest(self):
        for change in ({'photo_credit': ''}, {'photo_source': ''}, {'bio_source': 'javascript:alert(1)'},
                       {'kind': 'person'}, {'expected_bio': None}):
            with self.subTest(change=change), self.assertRaises(CommandError):
                enrich_person({**self.entry, **change})

    def test_command_dry_run_does_not_download_write_or_create_files(self):
        with patch('cinema.people_profiles.download_person_photo') as download:
            call_command('enrich_people', manifest=self.manifest([self.entry]), dry_run=True,
                         with_photos=True, stdout=io.StringIO())
        download.assert_not_called()
        self.actor.refresh_from_db()
        self.assertEqual(self.actor.bio, self.entry['expected_bio'])
        self.assertFalse(self.actor.photo)

    def test_command_validates_all_identities_before_first_write(self):
        manifest = self.manifest([self.entry, {**self.entry, 'name': 'Unknown'}])
        with self.assertRaises(CommandError):
            call_command('enrich_people', manifest=manifest, stdout=io.StringIO())
        self.actor.refresh_from_db()
        self.assertEqual(self.actor.bio, self.entry['expected_bio'])

    def test_command_rejects_duplicate_records(self):
        with self.assertRaises(CommandError):
            call_command('enrich_people', manifest=self.manifest([self.entry, self.entry]), stdout=io.StringIO())

    def test_admin_photo_previews_escape_names_and_missing_photos_remain_empty(self):
        admin = ActorAdmin(Actor, AdminSite())
        self.assertEqual(admin.photo_preview(self.actor), '—')
        self.actor.name = '<script>alert(1)</script>'
        self.actor.photo = 'people/example.webp'
        self.assertIn('&lt;script&gt;', admin.photo_preview(self.actor))
        self.assertNotIn('<script>', admin.photo_preview(self.actor))
        self.assertEqual(DirectorAdmin(Director, AdminSite()).field_labels['photo'], 'Ảnh chân dung')

class ReviewedPeopleReferenceTests(SimpleTestCase):
    def test_bundled_profiles_have_distinct_identity_photos_and_sourced_biographies(self):
        from django.conf import settings
        from .people_profiles import validate_profile_entry

        path = settings.BASE_DIR / 'cinema/catalog_data/people_profiles.json'
        entries = json.loads(path.read_text())
        self.assertGreaterEqual(sum(row['kind'] == 'actor' for row in entries), 92)
        self.assertGreaterEqual(sum(row['kind'] == 'director' for row in entries), 34)
        identities, photo_people = set(), {}
        for entry in entries:
            with self.subTest(name=entry['name'], kind=entry['kind']):
                validate_profile_entry(entry)
                identity = (entry['kind'], entry['name'])
                self.assertNotIn(identity, identities)
                identities.add(identity)
                self.assertGreaterEqual(len(entry['bio'].split()), 60)
                self.assertIn('\n\n', entry['bio'])
                self.assertTrue(entry['photo_url'])
                self.assertTrue(entry['photo_source'].startswith('https://'))
                self.assertTrue(entry['photo_credit'].strip())
                previous = photo_people.setdefault(entry['photo_url'], entry['name'])
                self.assertEqual(previous, entry['name'], 'Different people must not share a portrait.')
