"""IMDb data is validated completely before visible metadata can change."""

import gzip
import http.client
import io
import os
import tempfile
import urllib.error
import urllib.request
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import OperationalError
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from .imdb_sync import (DATASET_URL, DatasetRedirectHandler, ImdbDatasetError,
                        download_dataset, fetch_ratings, parse_ratings,
                        queue_imdb_sync, sync_imdb_ratings, sync_lock, watch_lock)
from .models import Movie


HEADER = b'tconst\taverageRating\tnumVotes\n'


class DatasetFixtureMixin:
    def setUp(self):
        super().setUp()
        temporary = tempfile.TemporaryDirectory(prefix='lumiere-imdb-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        override = override_settings(IMDB_DATA_ROOT=self.root, IMDB_SYNC_ENABLED=True)
        override.enable()
        self.addCleanup(override.disable)
        self.counter = 0

    def feed(self, *rows, raw=None):
        self.counter += 1
        path = self.root / f'incoming-{self.counter}.gz'
        content = raw if raw is not None else HEADER + ''.join(rows).encode()
        path.write_bytes(gzip.compress(content))
        return path


class ImdbDatasetTests(DatasetFixtureMixin, SimpleTestCase):
    def test_complete_feed_is_filtered_without_changing_precision(self):
        path = self.feed('tt0000001\t7.6\t123\n', 'tt0000002\t10.0\t5\n')
        self.assertEqual(parse_ratings(path, {'tt0000001'}), {'tt0000001': (Decimal('7.6'), 123)})

    def test_invalid_rows_after_requested_rating_invalidate_whole_feed(self):
        for row in ('tt0000002\tNaN\t5\n', 'tt0000002\t10.1\t5\n',
                    'tt0000002\t0.0\t5\n', 'tt0000002\t7.66\t5\n',
                    'https://bad.invalid\t7.6\t5\n', 'tt0000002\t7.6\t-1\n',
                    'tt0000002\t7.6\t9223372036854775808\n', 'tt0000002\t7.6\n'):
            with self.subTest(row=row):
                path = self.feed('tt0000001\t7.6\t123\n', row)
                with self.assertRaises(ImdbDatasetError):
                    parse_ratings(path, {'tt0000001'})

    def test_truncated_gzip_or_duplicate_requested_id_is_never_accepted(self):
        path = self.feed('tt0000001\t7.6\t123\n')
        path.write_bytes(path.read_bytes()[:-6])
        with self.assertRaises(ImdbDatasetError):
            parse_ratings(path, {'tt0000001'})
        path = self.feed('tt0000001\t7.6\t123\n', 'tt0000001\t8.0\t125\n')
        with self.assertRaises(ImdbDatasetError):
            parse_ratings(path, {'tt0000001'})

    def test_invalid_deflate_member_after_valid_matching_data_is_rejected(self):
        path = self.feed('tt0000001\t7.6\t123\n')
        valid = path.read_bytes()
        # A valid first gzip member contains the requested score; a second
        # member has an invalid DEFLATE block type, which raises zlib.error.
        path.write_bytes(valid + valid[:10] + b'\xff' * 20 + valid[-8:])
        with self.assertRaises(ImdbDatasetError):
            parse_ratings(path, {'tt0000001'})

    def test_schema_expanded_size_and_line_bounds_are_enforced(self):
        for raw in (b'imdbID\tscore\tvotes\n', HEADER + b'x' * 4097):
            with self.assertRaises(ImdbDatasetError):
                parse_ratings(self.feed(raw=raw), set())
        with patch('cinema.imdb_sync.MAX_EXPANDED_BYTES', len(HEADER) + 10):
            with self.assertRaises(ImdbDatasetError):
                parse_ratings(self.feed('tt0000001\t7.6\t123\n'), set())

    def test_valid_daily_cache_is_reused_without_network(self):
        incoming = self.feed('tt0000001\t7.6\t123\n', 'tt0000002\t6.1\t22\n')
        with patch('cinema.imdb_sync.download_dataset', return_value=incoming) as download:
            self.assertEqual(fetch_ratings({'tt0000001'})['tt0000001'][0], Decimal('7.6'))
            self.assertEqual(fetch_ratings({'tt0000002'})['tt0000002'][0], Decimal('6.1'))
        download.assert_called_once()

    def test_invalid_fresh_download_keeps_previous_valid_cache(self):
        cache = self.root / 'title.ratings.tsv.gz'
        original = gzip.compress(HEADER + b'tt0000001\t7.6\t123\n')
        cache.write_bytes(original)
        candidate = self.feed('tt0000001\t8.0\t124\n', 'broken suffix\n')
        with patch('cinema.imdb_sync.download_dataset', return_value=candidate):
            with self.assertRaises(ImdbDatasetError):
                fetch_ratings({'tt0000001'}, refresh=True)
        self.assertEqual(cache.read_bytes(), original)
        self.assertFalse(candidate.exists())

    def test_previous_day_cache_is_refreshed(self):
        cache = self.root / 'title.ratings.tsv.gz'
        cache.write_bytes(gzip.compress(HEADER + b'tt0000001\t7.6\t123\n'))
        yesterday = (timezone.now() - timedelta(days=2)).timestamp()
        os.utime(cache, (yesterday, yesterday))
        candidate = self.feed('tt0000001\t7.7\t124\n')
        with patch('cinema.imdb_sync.download_dataset', return_value=candidate) as download:
            self.assertEqual(fetch_ratings({'tt0000001'})['tt0000001'][0], Decimal('7.7'))
        download.assert_called_once()

    def test_download_uses_fixed_https_and_private_temporary_file(self):
        data = gzip.compress(HEADER + b'tt0000001\t7.6\t123\n')
        response = io.BytesIO(data)
        response.status = 200
        response.headers = {'Content-Length': str(len(data))}
        opener = Mock()
        opener.open.return_value = response
        with patch('cinema.imdb_sync.urllib.request.build_opener', return_value=opener):
            path = download_dataset(self.root)
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(opener.open.call_args.args[0].full_url, DATASET_URL)
        self.assertEqual(opener.open.call_args.kwargs['timeout'], 20)

    def test_oversized_download_is_stopped_and_partial_file_removed(self):
        response = io.BytesIO(b'x' * 21)
        response.status = 200
        response.headers = {}
        opener = Mock()
        opener.open.return_value = response
        with patch('cinema.imdb_sync.urllib.request.build_opener', return_value=opener), \
                patch('cinema.imdb_sync.MAX_COMPRESSED_BYTES', 20):
            with self.assertRaises(ImdbDatasetError):
                download_dataset(self.root)
        self.assertEqual(list(self.root.glob('.ratings-*.gz')), [])

    def test_continuous_slow_fragments_cannot_extend_total_download_deadline(self):
        class SlowFragments:
            status = 200
            headers = {}
            elapsed = 0
            def __enter__(self): return self
            def __exit__(self, *_): pass
            def read(self, count):
                # Model one byte arriving each second: no individual receive
                # reaches the 20-second idle timeout, but filling a large read
                # would take hours before control returns to the deadline loop.
                self.elapsed += count
                return b'x' * count
            def read1(self, _count):
                self.elapsed += 1
                return b'x'
        response = SlowFragments()
        opener = Mock()
        opener.open.return_value = response
        with patch('cinema.imdb_sync.urllib.request.build_opener', return_value=opener), \
                patch('cinema.imdb_sync.DOWNLOAD_TIMEOUT', 3), \
                patch('cinema.imdb_sync.time.monotonic', side_effect=lambda: response.elapsed):
            with self.assertRaises(ImdbDatasetError):
                download_dataset(self.root)
        self.assertLessEqual(response.elapsed, 4)
        self.assertEqual(list(self.root.glob('.ratings-*.gz')), [])

    def test_redirect_cannot_change_host_protocol_path_or_credentials(self):
        handler = DatasetRedirectHandler()
        request = urllib.request.Request(DATASET_URL)
        for target in ('http://datasets.imdbws.com/title.ratings.tsv.gz',
                       'https://evil.invalid/title.ratings.tsv.gz',
                       'https://datasets.imdbws.com.evil.invalid/title.ratings.tsv.gz',
                       'https://user:secret@datasets.imdbws.com/title.ratings.tsv.gz',
                       'https://datasets.imdbws.com/private',
                       'https://datasets.imdbws.com:wrong/title.ratings.tsv.gz'):
            with self.subTest(target=target), self.assertRaises(ImdbDatasetError):
                handler.redirect_request(request, None, 302, '', {}, target)


class ImdbSyncTests(DatasetFixtureMixin, TestCase):
    def movie(self, **overrides):
        self.counter += 1
        values = {'title': 'Mapped fixture', 'slug': f'mapped-fixture-{self.counter}',
                  'imdb_id': 'tt0000001', 'imdb_rating': Decimal('7.0'),
                  'imdb_rating_checked_at': timezone.localdate() - timedelta(days=2),
                  'imdb_rating_votes': 100, 'imdb_rating_source': 'manual', 'poster_clicks': 3}
        values.update(overrides)
        return Movie.objects.create(**values)

    def test_queue_preserves_score_then_sync_updates_only_imdb_metadata(self):
        movie = self.movie()
        self.assertEqual(queue_imdb_sync(Movie.objects.filter(pk=movie.pk)), 1)
        movie.refresh_from_db()
        self.assertEqual(movie.imdb_rating, Decimal('7.0'))
        candidate = self.feed('tt0000001\t7.6\t123\n')
        with patch('cinema.imdb_sync.download_dataset', return_value=candidate):
            report = sync_imdb_ratings()
        movie.refresh_from_db()
        self.assertEqual((report['selected'], report['updated']), (1, 1))
        self.assertEqual((movie.imdb_rating, movie.imdb_rating_votes), (Decimal('7.6'), 123))
        self.assertEqual(movie.imdb_rating_checked_at, timezone.localdate())
        self.assertEqual(movie.imdb_rating_source, 'dataset')
        self.assertEqual(movie.poster_clicks, 3)
        self.assertIsNotNone(movie.imdb_sync_attempted_at)
        self.assertEqual(movie.imdb_sync_error, '')

    def test_fresh_score_is_not_polled_again_until_explicit_request(self):
        movie = self.movie(imdb_rating_checked_at=timezone.localdate())
        with patch('cinema.imdb_sync.fetch_ratings') as fetch:
            self.assertEqual(sync_imdb_ratings()['selected'], 0)
        fetch.assert_not_called()
        queue_imdb_sync(Movie.objects.filter(pk=movie.pk))
        with patch('cinema.imdb_sync.fetch_ratings', return_value={'tt0000001': (Decimal('7.6'), 123)}):
            self.assertEqual(sync_imdb_ratings()['updated'], 1)

    def test_network_failure_retains_rating_and_does_not_retry_every_poll(self):
        movie = self.movie()
        with patch('cinema.imdb_sync.fetch_ratings', side_effect=urllib.error.URLError('secret token should not appear')):
            report = sync_imdb_ratings()
        movie.refresh_from_db()
        self.assertEqual(movie.imdb_rating, Decimal('7.0'))
        self.assertEqual(movie.imdb_rating_votes, 100)
        self.assertEqual(movie.imdb_rating_source, 'manual')
        self.assertEqual(movie.imdb_rating_checked_at, timezone.localdate() - timedelta(days=2))
        self.assertEqual(report['errors'], 1)
        self.assertNotIn('secret', movie.imdb_sync_error)
        with patch('cinema.imdb_sync.fetch_ratings') as fetch:
            self.assertEqual(sync_imdb_ratings()['selected'], 0)
        fetch.assert_not_called()
        queue_imdb_sync(Movie.objects.filter(pk=movie.pk))
        with patch('cinema.imdb_sync.fetch_ratings', return_value={'tt0000001': (Decimal('7.7'), 124)}):
            self.assertEqual(sync_imdb_ratings()['updated'], 1)

    def test_missing_rating_is_not_zero_and_previous_score_is_kept(self):
        movie = self.movie()
        with patch('cinema.imdb_sync.fetch_ratings', return_value={}):
            report = sync_imdb_ratings()
        movie.refresh_from_db()
        self.assertEqual(report['missing'], 1)
        self.assertEqual(movie.imdb_rating, Decimal('7.0'))
        self.assertEqual(movie.imdb_rating_checked_at, timezone.localdate() - timedelta(days=2))
        self.assertTrue(movie.imdb_sync_error)

    def test_broken_chunked_http_response_records_a_safe_error(self):
        movie = self.movie()
        with patch('cinema.imdb_sync.fetch_ratings', side_effect=http.client.IncompleteRead(b'partial')):
            report = sync_imdb_ratings()
        movie.refresh_from_db()
        self.assertEqual(report['errors'], 1)
        self.assertEqual(movie.imdb_rating, Decimal('7.0'))
        self.assertIsNotNone(movie.imdb_sync_attempted_at)
        self.assertNotIn('partial', movie.imdb_sync_error)

    def test_identity_change_during_fetch_cannot_receive_old_title_rating(self):
        movie = self.movie()
        def changed(_identifiers, **_kwargs):
            Movie.objects.filter(pk=movie.pk).update(imdb_id='tt0000002')
            return {'tt0000001': (Decimal('9.0'), 123)}
        with patch('cinema.imdb_sync.fetch_ratings', side_effect=changed):
            report = sync_imdb_ratings()
        movie.refresh_from_db()
        self.assertEqual(report['skipped'], 1)
        self.assertEqual(movie.imdb_rating, Decimal('7.0'))
        self.assertIsNone(movie.imdb_sync_attempted_at)

    def test_new_request_during_fetch_remains_pending(self):
        movie = self.movie()
        def requested(_identifiers, **_kwargs):
            queue_imdb_sync(Movie.objects.filter(pk=movie.pk))
            return {'tt0000001': (Decimal('9.0'), 123)}
        with patch('cinema.imdb_sync.fetch_ratings', side_effect=requested):
            report = sync_imdb_ratings()
        movie.refresh_from_db()
        self.assertEqual(report['skipped'], 1)
        self.assertIsNotNone(movie.imdb_sync_requested_at)
        self.assertIsNone(movie.imdb_sync_attempted_at)

    def test_shared_series_id_updates_each_confirmed_scope_without_changing_titles(self):
        first = self.movie(title='Series season one', kind='series', imdb_rating_scope='series')
        second = self.movie(title='Series season two', kind='series', imdb_rating_scope='series')
        with patch('cinema.imdb_sync.fetch_ratings', return_value={'tt0000001': (Decimal('8.0'), 123)}) as fetch:
            report = sync_imdb_ratings()
        self.assertEqual(report['updated'], 2)
        self.assertEqual(fetch.call_args.args[0], {'tt0000001'})
        for film, title in ((first, 'Series season one'), (second, 'Series season two')):
            film.refresh_from_db()
            self.assertEqual((film.title, film.imdb_rating_scope, film.imdb_rating), (title, 'series', Decimal('8.0')))

    def test_unmapped_invalid_and_disabled_sources_never_fetch(self):
        self.movie(imdb_id='', imdb_rating=None, imdb_rating_checked_at=None, imdb_rating_votes=None)
        self.movie(imdb_id='javascript:alert(1)')
        with patch('cinema.imdb_sync.fetch_ratings') as fetch:
            self.assertEqual(sync_imdb_ratings()['selected'], 0)
        fetch.assert_not_called()
        mapped = self.movie()
        with override_settings(IMDB_SYNC_ENABLED=False), patch('cinema.imdb_sync.fetch_ratings') as fetch:
            self.assertFalse(sync_imdb_ratings()['enabled'])
        fetch.assert_not_called()
        mapped.refresh_from_db()
        self.assertIsNone(mapped.imdb_sync_attempted_at)

    def test_corrupt_tail_cannot_partially_update_matching_movies(self):
        first = self.movie()
        second = self.movie(imdb_id='tt0000002')
        candidate = self.feed('tt0000001\t9.0\t123\n', 'tt0000002\t8.0\t100\n', 'corrupt tail\n')
        with patch('cinema.imdb_sync.download_dataset', return_value=candidate):
            report = sync_imdb_ratings(refresh=True)
        self.assertEqual(report['errors'], 2)
        for movie in (first, second):
            movie.refresh_from_db()
            self.assertEqual(movie.imdb_rating, Decimal('7.0'))

    def test_dry_run_never_changes_movie_and_movie_filter_is_respected(self):
        first = self.movie()
        second = self.movie(imdb_id='tt0000002')
        with patch('cinema.imdb_sync.fetch_ratings', return_value={'tt0000001': (Decimal('9.0'), 123)}):
            report = sync_imdb_ratings([first.pk], dry_run=True)
        self.assertEqual((report['selected'], report['updated']), (1, 1))
        first.refresh_from_db(); second.refresh_from_db()
        self.assertEqual(first.imdb_rating, Decimal('7.0'))
        self.assertIsNone(first.imdb_sync_attempted_at)
        self.assertIsNone(second.imdb_sync_attempted_at)

    def test_overlapping_worker_is_skipped_without_network_or_database_writes(self):
        movie = self.movie()
        with sync_lock() as acquired:
            self.assertTrue(acquired)
            with patch('cinema.imdb_sync.fetch_ratings') as fetch:
                report = sync_imdb_ratings()
        self.assertTrue(report['locked'])
        fetch.assert_not_called()
        movie.refresh_from_db()
        self.assertIsNone(movie.imdb_sync_attempted_at)

    def test_command_reports_counts_and_disabled_watch_exits(self):
        self.movie()
        output = io.StringIO()
        with patch('cinema.imdb_sync.fetch_ratings', return_value={'tt0000001': (Decimal('8.0'), 123)}):
            call_command('sync_imdb_ratings', stdout=output)
        self.assertIn('"updated": 1', output.getvalue())
        with override_settings(IMDB_SYNC_ENABLED=False):
            call_command('sync_imdb_ratings', watch=True, stdout=io.StringIO())

    def test_watch_singleton_skips_duplicate_process_before_polling(self):
        output = io.StringIO()
        with watch_lock() as acquired:
            self.assertTrue(acquired)
            with patch('cinema.management.commands.sync_imdb_ratings.sync_imdb_ratings') as sync:
                call_command('sync_imdb_ratings', watch=True, stdout=output)
        sync.assert_not_called()
        self.assertIn('worker IMDb khác đang chạy', output.getvalue())

    def test_watch_closes_connections_and_retries_database_failure_safely(self):
        class StopAfterTwoWaits:
            waits = 0
            stopped = False
            def is_set(self): return self.stopped
            def set(self): self.stopped = True
            def wait(self, _interval):
                self.waits += 1
                self.stopped = self.waits >= 2
        prefix = 'cinema.management.commands.sync_imdb_ratings.'
        error_output = io.StringIO()
        with patch(prefix + 'threading.Event', return_value=StopAfterTwoWaits()), \
                patch(prefix + 'close_old_connections') as close, \
                patch(prefix + 'sync_imdb_ratings', side_effect=[
                    OperationalError('database URL with private credentials'),
                    {'enabled': True, 'errors': 0},
                ]) as sync:
            call_command('sync_imdb_ratings', watch=True, interval=5, stdout=io.StringIO(), stderr=error_output)
        self.assertEqual(sync.call_count, 2)
        self.assertEqual(close.call_count, 4)
        self.assertIn('sẽ thử lại', error_output.getvalue())
        self.assertNotIn('credentials', error_output.getvalue())

    def test_invalid_worker_options_fail_before_network(self):
        for options in ({'interval': 0}, {'interval': 4}, {'movie_ids': [-1]}, {'watch': True, 'dry_run': True}):
            with self.subTest(options=options), patch('cinema.imdb_sync.fetch_ratings') as fetch:
                with self.assertRaises(CommandError):
                    call_command('sync_imdb_ratings', stdout=io.StringIO(), **options)
            fetch.assert_not_called()
