"""Match a folder manifest to catalog episodes, then queue reviewed uploads."""

import re
from collections import Counter, defaultdict
from pathlib import PurePosixPath
from uuid import uuid4

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils.translation import gettext as _

from .models import Episode, Subtitle
from .search import normalize_search
from .series import season_for
from .subtitles import MAX_SUBTITLE_BYTES


MAX_FILES = 500
MAX_PATH_LENGTH = 512
REVIEW_SALT = 'studio-video-batch'
REVIEW_AGE = 21600
VIDEO_SUFFIXES = frozenset({'.mp4', '.mkv', '.mov', '.webm'})
SUBTITLE_SUFFIXES = frozenset({'.srt', '.vtt'})
LANGUAGE_LABELS = {'vi': 'Tiếng Việt', 'en': 'English'}
_NUMBER = r'0*[1-9][0-9]{0,3}'
_SEASON_EPISODE = re.compile(
    rf'(?<![a-z0-9])(?:s(?P<season>{_NUMBER})[ ._-]*e|(?P<xseason>{_NUMBER})x)'
    rf'(?P<episode>{_NUMBER})(?![a-z0-9])'
)
_EPISODE = re.compile(rf'(?<![a-z0-9])(?:episode|ep|e|tap)[ ._-]*(?P<number>{_NUMBER})(?![a-z0-9])')
_SEASON_DIRECTORY = re.compile(rf'(?:season|mua|s)[ ._-]*(?P<number>{_NUMBER})\Z')
_EPISODE_ONLY = re.compile(rf'{_NUMBER}\Z')


def _manifest_file(entry, index):
    if not isinstance(entry, dict):
        raise ValidationError(_('Danh sách tệp không hợp lệ.'))
    path, size = entry.get('path'), entry.get('size')
    if (
        not isinstance(path, str) or not 0 < len(path) <= MAX_PATH_LENGTH
        or '\\' in path or any(ord(character) < 32 or ord(character) == 127 for character in path)
        or any(part in ('', '.', '..') or len(part) > 255 for part in path.split('/'))
        or type(size) is not int or not 0 <= size < 2**53
    ):
        raise ValidationError(_('Danh sách tệp không hợp lệ.'))
    relative_path = PurePosixPath(path)
    return {'index': index, 'path': relative_path, 'size': size}


def _numbers(path):
    # Read the basename and conventional Season/Mùa folders, never a filesystem path.
    basename = normalize_search(path.stem)
    paired_tokens = list(_SEASON_EPISODE.finditer(basename))
    seasons = {int(match['season'] or match['xseason']) for match in paired_tokens}
    episodes = {int(match['episode']) for match in paired_tokens}
    for directory in path.parts[:-1]:
        match = _SEASON_DIRECTORY.fullmatch(normalize_search(directory))
        if match:
            seasons.add(int(match['number']))
    remainder = _SEASON_EPISODE.sub(' ', basename)
    episodes.update(int(match['number']) for match in _EPISODE.finditer(remainder))
    if _EPISODE_ONLY.fullmatch(basename):
        episodes.add(int(basename))
    return seasons, episodes


def _signature(file_entry):
    return [file_entry['path'].name, file_entry['size']]


def can_queue(episode):
    # Preserve ready assets and files already assigned to the worker.
    return episode.status in ('planned', 'failed') or (episode.status == 'pending' and not episode.source)


def review_batch(user, movie, raw_files, supplied_season, language):
    if not isinstance(raw_files, list) or not 0 < len(raw_files) <= MAX_FILES:
        raise ValidationError(_('Chọn từ 1 đến 500 tệp video hoặc phụ đề để đối chiếu.'))
    files = [_manifest_file(entry, index) for index, entry in enumerate(raw_files)]
    known_season = season_for(movie)
    season = known_season.number if known_season else supplied_season
    episodes = {episode.number: episode for episode in movie.episodes.all()}
    videos, subtitles = defaultdict(list), defaultdict(list)
    duplicate_paths = Counter(entry['path'] for entry in files)
    issues = []

    def flag(entry, reason):
        issues.append({'path': str(entry['path']), 'reason': reason})

    for entry in files:
        path = entry['path']
        suffix = path.suffix.lower()
        if suffix not in VIDEO_SUFFIXES | SUBTITLE_SUFFIXES:
            flag(entry, _('Định dạng tệp này chưa được hỗ trợ.'))
            continue
        is_subtitle = suffix in SUBTITLE_SUFFIXES
        if is_subtitle and not language:
            continue
        if duplicate_paths[path] > 1:
            flag(entry, _('Tệp xuất hiện nhiều lần.'))
            continue
        if not 0 < entry['size'] <= (MAX_SUBTITLE_BYTES if is_subtitle else settings.MAX_VIDEO_BYTES):
            flag(entry, _('Tệp rỗng hoặc vượt quá dung lượng cho phép.'))
            continue
        seasons, numbers = _numbers(path)
        if seasons and (season is None or seasons != {season}):
            flag(entry, _('Số mùa trong tên tệp hoặc thư mục không khớp.'))
            continue
        if len(numbers) != 1:
            flag(entry, _('Không xác định được một số tập từ tên tệp.'))
            continue
        number = next(iter(numbers))
        if number not in episodes:
            flag(entry, _('Số tập này chưa có trong danh mục.'))
            continue
        if not can_queue(episodes[number]):
            flag(entry, _('Tập này đã có bản phát hoặc đang được xử lý.'))
            continue
        (subtitles if is_subtitle else videos)[number].append(entry)

    candidates = []
    existing_subtitles = set(Subtitle.objects.filter(
        episode__movie=movie, language=language,
    ).values_list('episode_id', flat=True)) if language else set()
    for number, choices in sorted(videos.items()):
        if len(choices) > 1:
            for entry in choices:
                flag(entry, _('Có nhiều video trùng số tập. Hãy chọn lại một tệp cho tập này.'))
            continue
        episode = episodes[number]
        video = choices[0]
        tracks = subtitles.pop(number, [])
        subtitle = tracks[0] if len(tracks) == 1 and episode.pk not in existing_subtitles else None
        if tracks and subtitle is None:
            reason = (
                _('Tập này đã có phụ đề ở ngôn ngữ đã chọn.') if episode.pk in existing_subtitles
                else _('Có nhiều phụ đề trùng số tập. Video có thể được nhập riêng.')
            )
            for track in tracks:
                flag(track, reason)
        candidates.append({
            'number': number,
            'title': episode.title,
            'video': {'index': video['index'], 'path': str(video['path'])},
            'subtitle': {'index': subtitle['index'], 'path': str(subtitle['path'])} if subtitle else None,
            'review': signing.dumps({
                'user': user.pk, 'episode': episode.pk, 'movie': movie.pk, 'asset': str(episode.asset_id),
                'source': _signature(video), 'subtitle': _signature(subtitle) if subtitle else None,
                'language': language if subtitle else '',
            }, salt=REVIEW_SALT),
        })

    for entries in subtitles.values():
        for entry in entries:
            flag(entry, _('Phụ đề chưa có video tương ứng trong danh sách nhập.'))
    matched = {candidate['number'] for candidate in candidates}
    missing = [
        {'number': number, 'title': episode.title}
        for number, episode in episodes.items()
        if number not in matched and can_queue(episode)
    ]
    return {'candidates': candidates, 'issues': issues, 'missing': missing}


def load_review(user, token):
    try:
        review = signing.loads(token, salt=REVIEW_SALT, max_age=REVIEW_AGE)
    except (signing.BadSignature, TypeError, ValueError) as error:
        raise ValidationError(_('Phiên đối chiếu đã hết hạn. Hãy kiểm tra lại thư mục.')) from error
    if review['user'] != user.pk:
        raise ValidationError(_('Phiên đối chiếu này thuộc tài khoản khác.'))
    return review


def _selected_episode(review, *, locked=False):
    episodes = Episode.objects.select_for_update() if locked else Episode.objects
    episode = episodes.filter(pk=review['episode'], movie_id=review['movie']).first()
    if episode is None or str(episode.asset_id) != review['asset'] or not can_queue(episode):
        raise ValidationError(_('Tập phim đã thay đổi. Hãy kiểm tra lại danh sách nhập.'))
    return episode


def queue_reviewed_file(review, source, subtitle_content):
    """Write once into private storage and make the verified episode visible to the worker."""
    episode = _selected_episode(review)
    field = Episode._meta.get_field('source')
    name = field.storage.save(field.generate_filename(episode, source.name), source)
    queued = False
    try:
        with transaction.atomic():
            episode = _selected_episode(review, locked=True)
            language = review['language']
            if subtitle_content is not None:
                if Subtitle.objects.filter(episode=episode, language=language).exists():
                    raise ValidationError(_('Tập này đã có phụ đề ở ngôn ngữ đã chọn.'))
                Subtitle.objects.create(
                    episode=episode, language=language, label=LANGUAGE_LABELS[language], content=subtitle_content,
                )
            episode.source = name
            episode.asset_id = uuid4()
            episode.status = 'pending'
            episode.duration = 0
            episode.error = ''
            episode.save(update_fields=('source', 'asset_id', 'status', 'duration', 'error'))
        queued = True
    except IntegrityError as error:
        raise ValidationError(_('Tập phim đã thay đổi. Hãy kiểm tra lại danh sách nhập.')) from error
    finally:
        if not queued:
            field.storage.delete(name)
    return episode
