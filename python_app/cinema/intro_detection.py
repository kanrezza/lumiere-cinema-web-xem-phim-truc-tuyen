"""Find the shared opening of a season by comparing coarse audio fingerprints.

FFmpeg reports the loudness of four frequency bands every FRAME_SECONDS. Each
frame becomes a few bits describing how those bands change, so the same music
gives the same bits even after re-encoding. Two episodes are aligned by voting
on matching bit patterns, then the longest stretch that keeps matching is the
intro candidate. Nothing here changes an episode; Studio applies suggestions.
"""

import math
import subprocess
from collections import Counter, defaultdict
from statistics import median

from django.db import transaction
from django.db.models import Count, Exists, OuterRef

from .models import Episode, IntroSuggestion

FRAME_SECONDS = 0.25
SAMPLE_RATE = 8000
SCAN_SECONDS = 600
MIN_INTRO_SECONDS = 10
MAX_INTRO_SECONDS = 180
SILENCE_DB = -70.0
BANDS = 4
BITS = 7
HASH_FRAMES = 3
# Average bit distance in a 2-second window; unrelated audio averages about 3.5.
MATCH_DISTANCE = 1.6
WINDOW_FRAMES = 8
EDGE_DISTANCE = 1
MAX_REFERENCES = 3
TIMEOUT = 180

_FILTER = (
    f'[0:a:0]aformat=channel_layouts=mono,aresample={SAMPLE_RATE},asplit=4[a][b][c][d];'
    '[a]lowpass=f=300[l];[b]bandpass=f=700:width_type=h:w=600[m];'
    '[c]bandpass=f=1700:width_type=h:w=1400[n];[d]highpass=f=2600[h];'
    f'[l][m][n][h]join=inputs=4:channel_layout=4.0,asetnsamples=n={int(SAMPLE_RATE * FRAME_SECONDS)}:p=0,'
    'astats=metadata=1:reset=1:measure_overall=none:measure_perchannel=RMS_level,'
    'ametadata=mode=print:file=-'
)


def band_levels(path, seconds=SCAN_SECONDS):
    """Return one [band dB, ...] list per frame for the opening of a video."""
    result = subprocess.run(
        ['ffmpeg', '-nostdin', '-v', 'error', '-protocol_whitelist', 'file,pipe',
         '-format_whitelist', 'mov,matroska,webm', '-i', str(path), '-vn', '-sn', '-dn',
         '-t', str(seconds), '-filter_complex', _FILTER, '-f', 'null', '-'],
        capture_output=True, text=True, check=True, timeout=TIMEOUT,
    )
    return parse_levels(result.stdout)


def parse_levels(output):
    frames, current = [], None
    for line in output.splitlines():
        line = line.strip()
        if line.startswith('frame:'):
            if current is not None:
                frames.append(current)
            current = [SILENCE_DB - 50] * BANDS
        elif current is not None and line.startswith('lavfi.astats.') and '.RMS_level=' in line:
            key, _, value = line.partition('=')
            try:
                band = int(key.split('.')[2]) - 1
                level = float(value)
            except (IndexError, ValueError):
                continue
            if 0 <= band < BANDS:
                current[band] = level if math.isfinite(level) else SILENCE_DB - 50
    if current is not None:
        frames.append(current)
    return frames


def fingerprint(levels):
    """Turn band levels into per-frame codes; None marks frames too quiet to compare."""
    if not levels:
        return []
    # Smooth over one second so a sub-frame offset between episodes barely matters.
    power = [[10 ** (level / 10) for level in frame] for frame in levels]
    smoothed = []
    for index in range(len(power)):
        window = power[max(0, index - 1):index + 3]
        smoothed.append([10 * math.log10(max(sum(row[band] for row in window) / len(window), 1e-12)) for band in range(BANDS)])
    codes = [None]
    for index in range(1, len(smoothed)):
        now, before = smoothed[index], smoothed[max(0, index - 2)]
        if max(levels[index]) < SILENCE_DB:
            codes.append(None)
            continue
        code = 0
        for band in range(BANDS):
            code = code << 1 | (now[band] > before[band])
        for band in range(BANDS - 1):
            code = code << 1 | ((now[band] - now[band + 1]) > (before[band] - before[band + 1]))
        codes.append(code)
    return codes


def _hashes(codes):
    table = {}
    for index in range(len(codes) - HASH_FRAMES + 1):
        window = codes[index:index + HASH_FRAMES]
        if None in window:
            continue
        value = 0
        for code in window:
            value = value << BITS | code
        table.setdefault(value, []).append(index)
    return table


def _distance(a, b):
    if a is None or b is None:
        return BITS
    return (a ^ b).bit_count()


def _longest_run(a, b, offset):
    """Longest stretch of a (as frame indexes) whose 2-second windows match b shifted by offset."""
    start = max(0, offset)
    stop = min(len(a), len(b) + offset)
    if stop - start < WINDOW_FRAMES:
        return None
    distances = [_distance(a[i], b[i - offset]) for i in range(start, stop)]
    good = [False] * len(distances)
    running = sum(distances[:WINDOW_FRAMES])
    for index in range(len(distances) - WINDOW_FRAMES + 1):
        if index:
            running += distances[index + WINDOW_FRAMES - 1] - distances[index - 1]
        if running / WINDOW_FRAMES <= MATCH_DISTANCE:
            for covered in range(index, index + WINDOW_FRAMES):
                good[covered] = True
    best, run_start = None, None
    for index, value in enumerate(good + [False]):
        if value and run_start is None:
            run_start = index
        elif not value and run_start is not None:
            if best is None or index - run_start > best[1] - best[0]:
                best = (run_start, index)
            run_start = None
    if best is None:
        return None
    first, last = best
    # A window that is mostly inside the intro still passes; trim edge frames that differ.
    while first < last and distances[first] > EDGE_DISTANCE:
        first += 1
    while last > first and distances[last - 1] > EDGE_DISTANCE:
        last -= 1
    return first + start, last + start


def shared_segment(a, b):
    """Return ((a_start, a_end), (b_start, b_end)) in seconds for the longest shared audio, or None."""
    table = _hashes(a)
    votes = Counter()
    for j, value in ((j, v) for v, positions in _hashes(b).items() for j in positions):
        for i in table.get(value, ()):
            votes[i - j] += 1
    best = None
    for offset, count in votes.most_common(5):
        if count < 3:
            break
        run = _longest_run(a, b, offset)
        if run and (best is None or run[1] - run[0] > best[1][1] - best[1][0]):
            best = (offset, run)
    if best is None:
        return None
    offset, (first, last) = best
    length = (last - first) * FRAME_SECONDS
    if not MIN_INTRO_SECONDS <= length <= MAX_INTRO_SECONDS:
        return None
    return (
        (first * FRAME_SECONDS, last * FRAME_SECONDS),
        ((first - offset) * FRAME_SECONDS, (last - offset) * FRAME_SECONDS),
    )


def _video_path(episode):
    try:
        path = episode.source.path
    except (ValueError, NotImplementedError):
        return None
    return path


def _needing_suggestion(episodes):
    current = IntroSuggestion.objects.filter(episode=OuterRef('pk'), asset_id=OuterRef('asset_id'))
    return episodes.filter(status='ready', intro_start_seconds__isnull=True).exclude(source='').filter(~Exists(current))


def pending_movie_ids(limit=None):
    """Series with at least one ready episode lacking markers and a fresh suggestion, and a second ready episode."""
    ready = Episode.objects.filter(status='ready').exclude(source='')
    movies = ready.values('movie_id').annotate(total=Count('pk')).filter(total__gte=2).values('movie_id')
    query = _needing_suggestion(Episode.objects.filter(movie_id__in=movies, movie__kind='series')).values_list(
        'movie_id', flat=True).distinct().order_by('movie_id')
    return list(query[:limit] if limit else query)


def suggest_for_movie(movie_id, *, levels=band_levels):
    """Analyse one season and store a suggestion (found or not) for every episode that needs one."""
    episodes = list(Episode.objects.filter(movie_id=movie_id, status='ready').exclude(source='').order_by('number'))
    targets = list(_needing_suggestion(Episode.objects.filter(movie_id=movie_id)).order_by('number'))
    if len(episodes) < 2 or not targets:
        return 0
    cache = {}

    def codes(episode):
        if episode.pk not in cache:
            path = _video_path(episode)
            try:
                cache[episode.pk] = fingerprint(levels(path)) if path else []
            except (OSError, ValueError, subprocess.SubprocessError):
                cache[episode.pk] = []
        return cache[episode.pk]

    stored = 0
    for target in targets:
        own = codes(target)
        others = sorted((e for e in episodes if e.pk != target.pk), key=lambda e: (abs(e.number - target.number), e.number))
        found = []
        for other in others[:MAX_REFERENCES]:
            segment = shared_segment(own, codes(other)) if own else None
            if segment:
                found.append(segment[0])
        start = end = None
        if found:
            # Round inwards: a late start or early end never skips past the episode's own content.
            start = max(0, math.ceil(median(s for s, _ in found)))
            end = math.floor(median(e for _, e in found))
            if target.duration and end >= target.duration:
                end = int(target.duration) - 1
            if end <= start:
                start = end = None
        with transaction.atomic():
            current = Episode.objects.select_for_update().filter(pk=target.pk, asset_id=target.asset_id).first()
            if current is None:
                continue
            IntroSuggestion.objects.update_or_create(episode=current, defaults={
                'asset_id': current.asset_id, 'start_seconds': start, 'end_seconds': end,
                'matched_episodes': len(found) if start is not None else 0, 'dismissed': False,
            })
            stored += 1
    return stored
