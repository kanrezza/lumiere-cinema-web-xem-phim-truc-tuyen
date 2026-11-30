"""Real-media checks for the opt-in source-preserving HLS candidate."""

import hashlib
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest import skipUnless

from django.test import SimpleTestCase

from .video_compaction import encode_compact
from .video_quality import asset_renditions, media_segments, probe_dimensions


@skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg and ffprobe required')
class CompactVideoTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.temporary = tempfile.TemporaryDirectory(prefix='lumiere-compact-fixture-')
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name)
        cls.source = cls.root / 'source.mp4'
        subprocess.run([
            'ffmpeg', '-nostdin', '-y', '-v', 'error', '-f', 'lavfi',
            '-i', 'testsrc2=s=1920x1080:r=6', '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000',
            '-t', '3', '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '28', '-threads', '2',
            '-pix_fmt', 'yuv420p', '-bf', '2', '-g', '6', '-sc_threshold', '0',
            '-c:a', 'aac', '-b:a', '96k', str(cls.source),
        ], capture_output=True, check=True, timeout=30)

    def temporary_output(self):
        temporary = tempfile.TemporaryDirectory(prefix='lumiere-compact-output-')
        self.addCleanup(temporary.cleanup)
        return Path(temporary.name)

    @staticmethod
    def decoded_video_hashes(path):
        result = subprocess.run([
            'ffmpeg', '-nostdin', '-v', 'error', '-protocol_whitelist', 'file,pipe',
            '-i', str(path), '-map', '0:v:0', '-f', 'framemd5', '-',
        ], capture_output=True, text=True, check=True, timeout=30)
        return [line.rsplit(',', 1)[-1].strip() for line in result.stdout.splitlines()
                if line and not line.startswith('#')]

    @staticmethod
    def compressed_audio_hash(path):
        result = subprocess.run([
            'ffmpeg', '-nostdin', '-v', 'error', '-protocol_whitelist', 'file,pipe',
            '-i', str(path), '-map', '0:a:0', '-c:a', 'copy', '-f', 'adts', '-',
        ], capture_output=True, check=True, timeout=30)
        return hashlib.sha256(result.stdout).hexdigest()

    def test_three_real_variants_align_and_highest_picture_and_audio_are_unchanged(self):
        output = self.temporary_output()
        before = hashlib.sha256(self.source.read_bytes()).hexdigest()
        report = encode_compact(self.source, output)
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), before)
        self.assertEqual([item.height for item in asset_renditions(output)], [480, 720, 1080])
        self.assertEqual([item['video_mode'] for item in report['renditions']], ['encode', 'encode', 'copy'])
        self.assertFalse(report['activated'])
        timelines = []
        for rendition in asset_renditions(output):
            _, segments = media_segments(output / rendition.playlist, rendition)
            timelines.append([(start, duration) for _, start, duration in segments])
            self.assertEqual(probe_dimensions(output / segments[0][0]), (rendition.width, rendition.video_height))
            subprocess.run([
                'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-protocol_whitelist', 'file,pipe',
                '-i', str(output / rendition.playlist), '-f', 'null', '-',
            ], capture_output=True, check=True, timeout=30)
        self.assertEqual(timelines[0], timelines[1])
        self.assertEqual(timelines[1], timelines[2])
        self.assertEqual(self.decoded_video_hashes(self.source), self.decoded_video_hashes(output / 'q1080.m3u8'))
        self.assertEqual(self.compressed_audio_hash(self.source), self.compressed_audio_hash(output / 'q1080.m3u8'))
        self.assertGreater(report['hls_bytes'], 0)

    def test_existing_output_is_never_overwritten(self):
        output = self.temporary_output()
        sentinel = output / 'existing.ts'
        sentinel.write_bytes(b'existing private media')
        with self.assertRaises(ValueError):
            encode_compact(self.source, output)
        self.assertEqual(sentinel.read_bytes(), b'existing private media')
        self.assertEqual(list(output.iterdir()), [sentinel])

    def test_unsupported_source_is_rejected_before_creating_candidate_media(self):
        output = self.temporary_output()
        source = output.parent / f'{output.name}-720.mp4'
        self.addCleanup(lambda: source.unlink(missing_ok=True))
        subprocess.run([
            'ffmpeg', '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'color=s=1280x720:r=4',
            '-t', '0.5', '-an', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-threads', '1', str(source),
        ], capture_output=True, check=True, timeout=30)
        with self.assertRaises(ValueError):
            encode_compact(source, output)
        self.assertEqual(list(output.iterdir()), [])
