"""Bounded, opt-in synchronization of the official non-commercial IMDb feed.

Web requests only enqueue movie IDs. A separate worker downloads one private,
validated compressed snapshot per day and updates explicitly mapped titles.
"""

import fcntl
import gzip
import http.client
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from contextlib import contextmanager
from datetime import datetime, time as day_time, timezone as datetime_timezone
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.db.models import F, Q
from django.utils import timezone


DATASET_URL = 'https://datasets.imdbws.com/title.ratings.tsv.gz'
IMDB_ID_PATTERN = r'\Att[0-9]{7,10}\Z'
IMDB_ID = re.compile(IMDB_ID_PATTERN)
RATING = re.compile(r'(?:[1-9](?:\.[0-9])?|10(?:\.0)?)\Z')
MAX_COMPRESSED_BYTES = 64 * 1024 * 1024
MAX_EXPANDED_BYTES = 256 * 1024 * 1024
MAX_LINE_BYTES = 4096
SOCKET_TIMEOUT = 20
DOWNLOAD_TIMEOUT = 120
MAX_VOTES = 2**63 - 1
SOURCE_ERROR = 'Chưa thể đồng bộ nguồn IMDb. Điểm đã lưu được giữ nguyên; có thể yêu cầu thử lại.'
MISSING_ERROR = 'Nguồn IMDb chưa có điểm cho mã này. Điểm đã lưu được giữ nguyên.'


class ImdbDatasetError(ValueError):
    """Invalid or unavailable upstream data; never expose raw network errors."""


class DatasetRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        try:
            target = urllib.parse.urlsplit(new_url)
            allowed = (target.scheme == 'https' and target.hostname == 'datasets.imdbws.com'
                       and target.port in (None, 443) and not target.username and not target.password
                       and target.path == '/title.ratings.tsv.gz')
        except ValueError:
            allowed = False
        if not allowed:
            raise ImdbDatasetError('Nguồn IMDb chuyển hướng đến địa chỉ không được hỗ trợ.')
        return super().redirect_request(request, response, code, message, headers, new_url)


def parse_ratings(path, identifiers):
    """Consume and validate the entire gzip, retaining only requested IDs.

    Reading through EOF is necessary to check the gzip checksum before any
    database write or cache replacement. A corrupt suffix cannot publish a
    seemingly valid prefix of ratings.
    """
    identifiers = set(identifiers)
    result = {}
    expanded = 0
    try:
        with gzip.open(path, 'rb') as source:
            header = source.readline(MAX_LINE_BYTES + 1)
            if header.rstrip(b'\r\n') != b'tconst\taverageRating\tnumVotes':
                raise ImdbDatasetError('Cấu trúc dữ liệu IMDb không hợp lệ.')
            expanded += len(header)
            while True:
                line = source.readline(MAX_LINE_BYTES + 1)
                if not line:
                    break
                expanded += len(line)
                if len(line) > MAX_LINE_BYTES or expanded > MAX_EXPANDED_BYTES:
                    raise ImdbDatasetError('Dữ liệu IMDb vượt giới hạn xử lý.')
                columns = line.decode('utf-8').rstrip('\r\n').split('\t')
                if len(columns) != 3:
                    raise ImdbDatasetError('Một dòng dữ liệu IMDb không hợp lệ.')
                identifier, score, votes = columns
                if not IMDB_ID.fullmatch(identifier) or not RATING.fullmatch(score):
                    raise ImdbDatasetError('Mã hoặc điểm trong nguồn IMDb không hợp lệ.')
                if not re.fullmatch(r'[0-9]{1,19}', votes) or int(votes) > MAX_VOTES:
                    raise ImdbDatasetError('Số lượt đánh giá trong nguồn IMDb không hợp lệ.')
                if identifier in identifiers:
                    if identifier in result:
                        raise ImdbDatasetError('Nguồn IMDb có mã phim trùng lặp.')
                    result[identifier] = (Decimal(score).quantize(Decimal('0.1')), int(votes))
    except ImdbDatasetError:
        raise
    except (OSError, EOFError, UnicodeError, ValueError, zlib.error) as error:
        raise ImdbDatasetError('Không đọc được bản dữ liệu IMDb hoàn chỉnh.') from error
    return result


def _cache_root():
    return Path(settings.IMDB_DATA_ROOT)


@contextmanager
def _file_lock(filename):
    root = _cache_root()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(root / filename, os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(descriptor, 'ab') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            try:
                yield True
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


@contextmanager
def sync_lock():
    with _file_lock('.sync.lock') as acquired:
        yield acquired


@contextmanager
def watch_lock():
    """One polling process per shared private snapshot directory."""
    with _file_lock('.watch.lock') as acquired:
        yield acquired


def _cache_is_current(path):
    try:
        modified = datetime.fromtimestamp(path.stat().st_mtime, datetime_timezone.utc)
    except OSError:
        return False
    return timezone.localdate(modified) == timezone.localdate()


def download_dataset(root):
    """Download into a new private file; the caller validates then publishes it."""
    descriptor, name = tempfile.mkstemp(prefix='.ratings-', suffix='.gz', dir=root)
    path = Path(name)
    deadline = time.monotonic() + DOWNLOAD_TIMEOUT
    try:
        with os.fdopen(descriptor, 'wb') as output:
            opener = urllib.request.build_opener(DatasetRedirectHandler())
            request = urllib.request.Request(DATASET_URL, headers={
                'User-Agent': 'Lumiere-ImdbSync/1.0', 'Accept-Encoding': 'identity',
            })
            with opener.open(request, timeout=SOCKET_TIMEOUT) as response:
                if response.status != 200:
                    raise ImdbDatasetError('Nguồn IMDb chưa sẵn sàng.')
                length = response.headers.get('Content-Length')
                if length is not None and (not length.isdigit() or int(length) > MAX_COMPRESSED_BYTES):
                    raise ImdbDatasetError('Dung lượng nguồn IMDb không hợp lệ.')
                read_chunk = getattr(response, 'read1', None)
                if not callable(read_chunk):
                    raise ImdbDatasetError('Nguồn IMDb chưa hỗ trợ phương thức tải an toàn.')
                received = 0
                while True:
                    if time.monotonic() > deadline:
                        raise ImdbDatasetError('Tải nguồn IMDb quá thời gian cho phép.')
                    # read() can wait to fill 64 KiB indefinitely while small
                    # TCP fragments keep resetting the socket's idle timeout.
                    # read1() returns after one underlying read, allowing the
                    # total deadline to be checked between those fragments.
                    block = read_chunk(64 * 1024)
                    if time.monotonic() > deadline:
                        raise ImdbDatasetError('Tải nguồn IMDb quá thời gian cho phép.')
                    if not block:
                        break
                    received += len(block)
                    if received > MAX_COMPRESSED_BYTES:
                        raise ImdbDatasetError('Nguồn IMDb vượt giới hạn dung lượng.')
                    output.write(block)
                if not received or (length is not None and received != int(length)):
                    raise ImdbDatasetError('Nguồn IMDb tải chưa hoàn tất.')
            output.flush()
            os.fsync(output.fileno())
        return path
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def fetch_ratings(identifiers, *, refresh=False):
    """The caller holds sync_lock, so snapshot publication is serialized."""
    root = _cache_root()
    cache = root / 'title.ratings.tsv.gz'
    if not refresh and _cache_is_current(cache):
        try:
            return parse_ratings(cache, identifiers)
        except ImdbDatasetError:
            # A damaged local cache never replaces a score with partial data.
            # A fresh valid download may recover it, while failed downloads keep
            # the previous file in place for inspection.
            pass
    downloaded = download_dataset(root)
    try:
        ratings = parse_ratings(downloaded, identifiers)
        os.replace(downloaded, cache)
        return ratings
    finally:
        downloaded.unlink(missing_ok=True)


def queue_imdb_sync(queryset):
    """Request work for mapped titles without changing their visible scores."""
    return queryset.filter(imdb_id__regex=IMDB_ID_PATTERN).update(imdb_sync_requested_at=timezone.now())


def _due_movies(movie_ids, *, refresh, now):
    from .models import Movie

    queryset = Movie.objects.exclude(imdb_id='')
    if movie_ids is not None:
        queryset = queryset.filter(pk__in=movie_ids)
    if not refresh:
        today = timezone.localdate(now)
        start_today = timezone.make_aware(datetime.combine(today, day_time.min), timezone.get_current_timezone())
        pending = Q(imdb_sync_requested_at__isnull=False) & (
            Q(imdb_sync_attempted_at__isnull=True) | Q(imdb_sync_requested_at__gt=F('imdb_sync_attempted_at')))
        not_attempted_today = Q(imdb_sync_attempted_at__isnull=True) | Q(imdb_sync_attempted_at__lt=start_today)
        stale = (Q(imdb_rating_checked_at__isnull=True) | Q(imdb_rating_checked_at__lt=today)) & not_attempted_today
        queryset = queryset.filter(pending | stale)
    return [movie for movie in queryset.only('pk', 'imdb_id', 'imdb_sync_requested_at')
            if IMDB_ID.fullmatch(movie.imdb_id)]


def _unchanged_movie(movie):
    from .models import Movie

    return Movie.objects.filter(pk=movie.pk, imdb_id=movie.imdb_id,
                                imdb_sync_requested_at=movie.imdb_sync_requested_at)


def sync_imdb_ratings(movie_ids=None, *, refresh=False, dry_run=False):
    """Sync queued or stale mapped movies, with no network in DB transactions."""
    report = {'enabled': bool(getattr(settings, 'IMDB_SYNC_ENABLED', False)), 'selected': 0,
              'updated': 0, 'missing': 0, 'errors': 0, 'skipped': 0, 'locked': False}
    if not report['enabled']:
        return report
    try:
        with sync_lock() as acquired:
            if not acquired:
                report['locked'] = True
                return report
            attempted = timezone.now()
            movies = _due_movies(movie_ids, refresh=refresh, now=attempted)
            report['selected'] = len(movies)
            if not movies:
                return report
            try:
                ratings = fetch_ratings({movie.imdb_id for movie in movies}, refresh=refresh)
            except (ImdbDatasetError, OSError, urllib.error.URLError, TimeoutError, http.client.HTTPException):
                report['error'] = SOURCE_ERROR
                for movie in movies:
                    changed = 1 if dry_run else _unchanged_movie(movie).update(
                        imdb_sync_attempted_at=attempted, imdb_sync_error=SOURCE_ERROR)
                    report['errors' if changed else 'skipped'] += 1
                return report
            checked = timezone.localdate()
            for movie in movies:
                score = ratings.get(movie.imdb_id)
                values = {'imdb_sync_attempted_at': attempted, 'imdb_sync_error': '' if score else MISSING_ERROR}
                if score:
                    values.update(imdb_rating=score[0], imdb_rating_votes=score[1],
                                  imdb_rating_source='dataset', imdb_rating_checked_at=checked)
                changed = 1 if dry_run else _unchanged_movie(movie).update(**values)
                report[('updated' if score else 'missing') if changed else 'skipped'] += 1
            return report
    except OSError:
        # Configuration/filesystem failures occur before the source is touched.
        # Keep their paths and any raw OS details out of the admin-facing result.
        report['error'] = SOURCE_ERROR
        report['errors'] = max(1, report['selected'])
        return report
