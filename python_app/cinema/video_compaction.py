"""Opt-in three-quality HLS trial for compatible, already compressed 1080p video.

The normal upload worker remains unchanged. This helper only builds a candidate;
the caller must independently verify it before publishing it.
"""

import json
import math
import subprocess
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

from .video_quality import encoding_renditions, master_playlist, media_segments, write_quality_metadata


def _run(arguments, *, timeout):
    return subprocess.run(arguments, capture_output=True, text=True, check=True, timeout=timeout)


def _source_info(source):
    result = _run([
        'ffprobe', '-v', 'error', '-protocol_whitelist', 'file,pipe',
        '-format_whitelist', 'mov,matroska,webm', '-show_streams', '-show_format',
        '-of', 'json', str(source),
    ], timeout=60)
    document = json.loads(result.stdout)
    streams = document.get('streams', [])
    videos = [item for item in streams if item.get('codec_type') == 'video']
    audio = [item for item in streams if item.get('codec_type') == 'audio']
    if len(videos) != 1 or len(audio) > 1:
        raise ValueError('Bản thử chỉ hỗ trợ một luồng hình và tối đa một luồng tiếng.')
    video = videos[0]
    rotations = [video.get('tags', {}).get('rotate', 0)]
    rotations.extend(item.get('rotation', 0) for item in video.get('side_data_list', []))
    try:
        fps = float(Fraction(video['r_frame_rate']))
        duration = float(video['duration']) if 'duration' in video else float(document['format']['duration'])
        compatible = (
            video.get('codec_name') == 'h264' and video.get('pix_fmt') == 'yuv420p'
            and video.get('field_order') == 'progressive'
            and (video.get('width'), video.get('height')) == (1920, 1080)
            and video.get('sample_aspect_ratio') == '1:1'
            and all(float(rotation) % 360 == 0 for rotation in rotations)
            and 1 <= fps <= 60 and 0 < duration <= 6 * 3600
            and abs(float(video.get('start_time', 0))) <= 1 / 90000
            and int(video.get('has_b_frames', 0)) in (0, 1, 2)
        )
        if audio:
            track = audio[0]
            compatible = compatible and (
                track.get('codec_name') == 'aac' and track.get('profile') == 'LC'
                and 1 <= int(track.get('channels', 0)) <= 2
                and abs(float(track.get('start_time', 0))) <= .1
            )
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError) as exc:
        raise ValueError('Không xác minh được thông số nguồn cho chế độ giữ nguyên 1080p.') from exc
    if not compatible:
        raise ValueError('Nguồn chưa phù hợp: cần H.264 1080p 8-bit progressive, SAR 1:1, không xoay và AAC-LC hoặc không tiếng.')
    return {'fps': fps, 'video_duration': duration,
            'b_frames': int(video.get('has_b_frames', 0)), 'has_audio': bool(audio)}


def _first_video_pts(path):
    result = _run([
        'ffprobe', '-v', 'error', '-protocol_whitelist', 'file,pipe', '-f', 'mpegts',
        '-select_streams', 'v:0', '-show_entries', 'stream=start_time', '-of', 'json', str(path),
    ], timeout=30)
    return float(json.loads(result.stdout)['streams'][0]['start_time'])


def encode_compact(source, output, *, run_encode=None):
    """Build 480/720/1080p, retaining the highest video/audio bitstreams.

    ``output`` must already exist and be empty. Exceptions leave only an
    unpublished candidate for the caller to discard; source is never modified.
    """
    source, output = Path(source), Path(output)
    if not source.is_file() or not output.is_dir() or any(output.iterdir()):
        raise ValueError('Cần file nguồn và một thư mục bản thử rỗng riêng biệt.')
    info = _source_info(source)
    renditions = [item for item in encoding_renditions(1920, 1080) if item.height in (480, 720, 1080)]
    common = [
        'ffmpeg', '-nostdin', '-y', '-v', 'error', '-protocol_whitelist', 'file,pipe',
        '-format_whitelist', 'mov,matroska,webm', '-i', str(source),
        '-map', '0:v:0', '-map', '0:a:0?', '-map_metadata', '-1',
    ]
    manifests = {}
    encode_order = list(reversed(renditions))
    qualities = tuple(rendition.height for rendition in encode_order)
    for index, rendition in enumerate(encode_order):
        if rendition.height == 1080:
            codec = ['-c', 'copy']
        else:
            rate = 1600000 if rendition.height == 720 else 800000
            crf = '20' if rendition.height == 720 else '21'
            codec = [
                '-vf', f'scale={rendition.width}:{rendition.video_height},setsar=1',
                '-c:v', 'libx264', '-preset', 'medium', '-crf', crf, '-tune', 'animation',
                '-threads', '4', '-pix_fmt', 'yuv420p', '-bf', str(info['b_frames']),
                '-g', '100000', '-sc_threshold', '0', '-x264-params', 'open-gop=0',
                '-forced-idr', '1', '-force_key_frames', 'source',
                '-fps_mode', 'passthrough', '-enc_time_base:v', '1:90000',
                '-maxrate', str(rate), '-bufsize', str(rate * 2), '-c:a', 'copy',
            ]
        arguments = common + codec + [
            '-f', 'hls', '-hls_time', '6', '-hls_playlist_type', 'vod',
            '-hls_flags', 'independent_segments', '-hls_segment_filename',
            str(output / f'q{rendition.height}_seg%05d.ts'), str(output / rendition.playlist),
        ]
        if run_encode is None:
            _run(arguments, timeout=6 * 3600)
        else:
            run_encode(arguments, index, qualities)
        playlist = output / rendition.playlist
        if '#EXT-X-ENDLIST' not in playlist.read_text(encoding='utf-8').splitlines():
            raise ValueError('Bản thử chưa có danh sách phát hoàn tất.')
        _, segments = media_segments(playlist, rendition)
        if len({item[0] for item in segments}) != len(segments):
            raise ValueError('Bản thử chứa đoạn video trùng lặp.')
        for name, _, _ in segments:
            if not (output / name).is_file() or (output / name).stat().st_size <= 0:
                raise ValueError('Bản thử thiếu đoạn video.')
        duration = sum(item[2] for item in segments)
        if abs(duration - info['video_duration']) > .25:
            raise ValueError('Thời lượng hình của bản thử không khớp nguồn.')
        manifests[rendition.height] = segments

    reference = manifests[1080]
    tolerance = 1 / info['fps'] + .001
    report = []
    measured = []
    for rendition in renditions:
        segments = manifests[rendition.height]
        if len(segments) != len(reference):
            raise ValueError('Các chất lượng không có cùng số đoạn HLS.')
        for index, ((_, start, duration), (_, expected_start, expected_duration)) in enumerate(zip(segments, reference)):
            if abs(start - expected_start) > tolerance or (index < len(segments) - 1 and abs(duration - expected_duration) > tolerance):
                raise ValueError('Các chất lượng chưa căn cùng mốc đoạn HLS.')
        for index in sorted({0, len(segments) // 2, len(segments) - 1}):
            offset = _first_video_pts(output / segments[index][0]) - _first_video_pts(output / reference[index][0])
            if abs(offset) > tolerance:
                raise ValueError('Mốc hình giữa các chất lượng chưa đồng bộ.')
        sizes = [(output / name).stat().st_size for name, _, _ in segments]
        bandwidth = max(1000, math.ceil(max(size * 8 / segment[2] for size, segment in zip(sizes, segments)) * 1.1))
        if bandwidth > 100000000:
            raise ValueError('Băng thông bản thử vượt giới hạn nguồn phát.')
        measured.append(replace(rendition, bandwidth=bandwidth))
        report.append({'quality': rendition.height, 'width': rendition.width, 'height': rendition.video_height,
                       'bytes': sum(sizes), 'segments': len(segments), 'duration': sum(item[2] for item in segments),
                       'video_mode': 'copy' if rendition.height == 1080 else 'encode', 'audio_mode': 'copy' if info['has_audio'] else 'none'})
    write_quality_metadata(output, measured)
    (output / 'index.m3u8').write_text(master_playlist(measured, lambda name: name), encoding='utf-8')
    return {'profile': 'compact-1080-copy-v1', 'source_bytes': source.stat().st_size,
            'lower_encoding': {'preset': 'medium', 'crf': {'720': 20, '480': 21},
                               'video_maxrate': {'720': 1600000, '480': 800000}},
            'renditions': report, 'hls_bytes': sum(path.stat().st_size for path in output.iterdir() if path.is_file()),
            'timeline_alignment_seconds': tolerance, 'activated': False}
