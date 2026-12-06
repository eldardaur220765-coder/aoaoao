from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from cutstudio.media import ffmpeg_path, inspect_media
from cutstudio.render import export_timeline


class MultiTrackRenderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cutstudio_test_")
        self.root = Path(self.temp.name)
        self.ffmpeg = ffmpeg_path()
        self.red = self.root / "red.mp4"
        self.blue = self.root / "blue.mp4"
        self.output = self.root / "result.mp4"
        self._make_source(self.red, "red", 440)
        self._make_source(self.blue, "blue", 660)

    def tearDown(self):
        self.temp.cleanup()

    def _make_source(self, path: Path, color: str, frequency: int):
        command = [
            self.ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"color=c={color}:s=320x180:r=24:d=1.5",
            "-f", "lavfi", "-i", f"sine=frequency={frequency}:sample_rate=48000:duration=1.5",
            "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", str(path),
        ]
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode:
            self.fail(f"Test fixture creation failed: {result.stderr}")

    def test_composite_video_audio_and_title(self):
        tracks = [
            {"id": "t1", "name": "T1", "type": "title", "muted": False, "visible": True},
            {"id": "v2", "name": "V2", "type": "video", "muted": False, "visible": True},
            {"id": "v1", "name": "V1", "type": "video", "muted": False, "visible": True},
            {"id": "a1", "name": "A1", "type": "audio", "muted": False, "visible": True},
        ]
        clips = [
            {
                "id": "base", "kind": "video", "path": str(self.red),
                "source_start": 0.0, "source_end": 1.5, "timeline_start": 0.0,
                "track_id": "v1", "has_audio": True, "include_audio": True,
                "volume": 0.8, "fade_in": 0.1, "fade_out": 0.1,
                "brightness": 0.0, "contrast": 1.0, "saturation": 1.0,
            },
            {
                "id": "overlay", "kind": "video", "path": str(self.blue),
                "source_start": 0.2, "source_end": 1.2, "timeline_start": 0.35,
                "track_id": "v2", "has_audio": True, "include_audio": True,
                "volume": 0.5, "fade_in": 0.1, "fade_out": 0.1,
                "brightness": 0.05, "contrast": 1.1, "saturation": 1.2,
            },
            {
                "id": "title", "kind": "title", "text": "CUTSTUDIO TEST",
                "source_start": 0.0, "source_end": 0.9, "timeline_start": 0.2,
                "track_id": "t1", "font_size": 42, "color": "#FFFFFF",
                "fade_in": 0.1, "fade_out": 0.1,
            },
            {
                "id": "music", "kind": "audio", "path": str(self.blue),
                "source_start": 0.0, "source_end": 1.5, "timeline_start": 0.0,
                "track_id": "a1", "has_audio": True, "volume": 0.2,
                "audio_fade_in": 0.1, "audio_fade_out": 0.1,
            },
        ]

        export_timeline(clips, tracks, str(self.output), 640, 360, 24)
        self.assertTrue(self.output.is_file())
        self.assertGreater(self.output.stat().st_size, 10_000)
        info = inspect_media(str(self.output))
        self.assertTrue(info.has_video)
        self.assertTrue(info.has_audio)
        self.assertGreater(info.duration, 1.2)
        self.assertLess(info.duration, 1.8)

    def test_export_refuses_to_overwrite_a_source(self):
        clips = [{
            "id": "one", "kind": "video", "path": str(self.red),
            "source_start": 0, "source_end": 1, "timeline_start": 0,
            "track_id": "v1", "has_audio": True,
        }]
        with self.assertRaises(ValueError):
            export_timeline(clips, [], str(self.red), 320, 180, 24)


if __name__ == "__main__":
    unittest.main()
