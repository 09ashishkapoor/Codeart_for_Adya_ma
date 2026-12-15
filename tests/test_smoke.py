"""End-to-end smoke renders through both CLIs and the real encoder.

Skipped when ffmpeg/ffprobe are unavailable.  The renderer's transactional
encoder already verifies H.264/yuv420p/1080x1920/30 fps/frame count/duration/
faststart; this test additionally checks the produced MP4 with ffprobe.
"""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from PIL import Image, ImageDraw

import ascii_reel
import reveal_reel
from studio_common import StudioError, require_ffmpeg


def synthetic_source(path: Path) -> Path:
    image = Image.new("RGB", (360, 640), (4, 3, 6))
    draw = ImageDraw.Draw(image)
    draw.ellipse((60, 40, 300, 340), fill=(150, 100, 60))
    draw.ellipse((100, 90, 260, 290), fill=(210, 170, 120))
    draw.rectangle((126, 130, 160, 150), fill=(18, 14, 12))
    draw.rectangle((200, 130, 234, 150), fill=(18, 14, 12))
    draw.polygon(((40, 638), (120, 330), (175, 638)), fill=(120, 20, 20))
    draw.polygon(((190, 638), (240, 310), (330, 638)), fill=(20, 80, 90))
    image.save(path)
    return path


def probe(path: Path, ffprobe: str) -> dict:
    result = subprocess.run(
        [
            ffprobe, "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height,pix_fmt,avg_frame_rate,nb_frames",
            "-of", "json", str(path),
        ],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    stream = json.loads(result.stdout)["streams"][0]
    return stream


class RealFfmpegSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.ffmpeg, cls.ffprobe = require_ffmpeg()
        except StudioError as exc:
            raise unittest.SkipTest(str(exc))

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = synthetic_source(self.root / "source.png")

    def tearDown(self):
        self.temporary.cleanup()

    def render(self, module, arguments):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = module.main([str(self.source), *arguments])
        self.assertEqual(result, 0, stderr.getvalue())
        return stdout.getvalue()

    def check_spec(self, path, frames):
        stream = probe(path, self.ffprobe)
        self.assertEqual((stream["width"], stream["height"]), (1080, 1920))
        self.assertEqual(stream["pix_fmt"], "yuv420p")
        self.assertEqual(stream["avg_frame_rate"], "30/1")
        if str(stream.get("nb_frames", "")).isdigit():
            self.assertEqual(int(stream["nb_frames"]), frames)
        self.assertTrue(path.with_suffix(".json").is_file())

    def test_glyph_one_six_and_full_resolved_render(self):
        for label, arguments, frames in (
            ("one", ["--frames", "1"], 1),
            ("six", ["--frames", "6"], 6),
            ("full", ["--seconds", "0.2"], 6),
        ):
            with self.subTest(label=label):
                output = self.root / f"glyph_{label}.mp4"
                self.render(ascii_reel, ["--bg", "key", "-o", str(output), *arguments])
                self.check_spec(output, frames)

    def test_reveal_six_frame_one_shot_render(self):
        output = self.root / "reveal.mp4"
        self.render(reveal_reel, ["--bg", "key", "--frames", "6", "-o", str(output)])
        self.check_spec(output, 6)


if __name__ == "__main__":
    unittest.main()
