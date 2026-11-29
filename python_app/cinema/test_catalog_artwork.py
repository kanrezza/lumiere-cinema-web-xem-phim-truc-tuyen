"""Catalog art uses verified image hosts and preserves administrator choices."""
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.test import SimpleTestCase, TestCase
from PIL import Image

from .catalog_artwork import PosterRedirectHandler, import_marketing, normalize_artwork, validate_poster_url
from .models import Movie


def image_bytes(size=(60, 90)):
    output = io.BytesIO()
    Image.new('RGB', size, 'orange').save(output, 'PNG')
    return output.getvalue()


class CatalogImageValidationTests(SimpleTestCase):
    def test_only_verified_https_image_hosts_are_accepted_including_redirects(self):
        validate_poster_url('https://upload.wikimedia.org/wikipedia/en/a/ab/poster.jpg')
        for url in ('http://upload.wikimedia.org/poster.jpg', 'https://127.0.0.1/poster',
                    'https://upload.wikimedia.org.evil.test/poster', 'https://user@upload.wikimedia.org/a.jpg',
                    'https://upload.wikimedia.org:443/a.jpg', 'https://unverified.test/a.jpg'):
            with self.subTest(url=url), self.assertRaises(ValidationError):
                validate_poster_url(url)
        with self.assertRaises(ValidationError):
            PosterRedirectHandler().redirect_request(None, None, 302, '', {}, 'https://127.0.0.1/private')

    def test_artwork_preserves_the_real_image_aspect_and_rejects_wrong_orientation(self):
        normalized = normalize_artwork(image_bytes())
        with Image.open(io.BytesIO(normalized)) as image:
            self.assertEqual((image.format, image.size), ('WEBP', (60, 90)))
            self.assertFalse(image.getexif())
        with self.assertRaises(ValidationError):
            normalize_artwork(image_bytes((160, 90)))
        with self.assertRaises(ValidationError):
            normalize_artwork(b'<svg>not a bitmap</svg>')
        with Image.open(io.BytesIO(normalize_artwork(image_bytes((160, 90)), portrait=False))) as image:
            self.assertEqual(image.size, (160, 90))


class CatalogMarketingImportTests(TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        storage = FileSystemStorage(location=self.folder.name)
        for name in ('poster', 'backdrop'):
            mocked = patch.object(Movie._meta.get_field(name), 'storage', storage)
            mocked.start()
            self.addCleanup(mocked.stop)
        self.movie = Movie.objects.create(title='Reference film', slug='reference-film', description='Edited description.')
        self.catalog = {
            'artwork': {'poster_url': 'https://upload.wikimedia.org/example.jpg'},
            'trailer': {'url': 'https://www.youtube.com/watch?v=jcqziqIcJ_g', 'source': 'https://www.youtube.com/@Disney'},
        }

    def test_import_fills_missing_assets_without_publishing_or_changing_description(self):
        with patch('cinema.catalog_artwork.download_artwork', return_value=normalize_artwork(image_bytes())) as download:
            fields = import_marketing(self.movie, self.catalog)
        download.assert_called_once()
        self.movie.refresh_from_db()
        self.assertEqual(set(fields), {'poster', 'trailer_url', 'trailer_credit'})
        self.assertTrue(Path(self.movie.poster.path).is_file())
        self.assertFalse(self.movie.published)
        self.assertEqual(self.movie.description, 'Edited description.')
        self.assertEqual(self.movie.trailer_url, self.catalog['trailer']['url'])

    def test_existing_artwork_and_trailer_are_preserved_without_network_requests(self):
        self.movie.poster = 'posters/custom.webp'
        self.movie.trailer_url = 'https://www.youtube.com/watch?v=kP9TfCWaQT4'
        self.movie.save(update_fields=['poster', 'trailer_url'])
        with patch('cinema.catalog_artwork.download_artwork') as download:
            self.assertEqual(import_marketing(self.movie, self.catalog), [])
        download.assert_not_called()
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.poster.name, 'posters/custom.webp')
        self.assertEqual(self.movie.trailer_url, 'https://www.youtube.com/watch?v=kP9TfCWaQT4')

    def test_failed_database_save_removes_the_new_image_file(self):
        with patch('cinema.catalog_artwork.download_artwork', return_value=normalize_artwork(image_bytes())):
            with patch.object(Movie, 'save', side_effect=RuntimeError('test database failure')):
                with self.assertRaises(RuntimeError):
                    import_marketing(self.movie, self.catalog)
        self.assertFalse(list(Path(self.folder.name).rglob('*.webp')))
