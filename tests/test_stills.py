"""Still and contact-sheet output for both renderers, without ffmpeg."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

import ascii_reel
import reveal_reel
from studio_common import file_sha256


ROOT = Path(__file__).resolve().parents[1]


def synthetic_source(path: Path) -> Path:
    image = Image.new("RGB", (540, 960), (5, 3, 7))
    draw = ImageDraw.Draw(image)
    for y in range(960):
        shade = int(14 + 36 * y / 959)
        draw.line((0, y, 539, y), fill=(shade, max(0, shade - 6), max(0, shade - 12)))
    draw.ellipse((90, 60, 450, 520), fill=(150, 100, 60))
    draw.ellipse((150, 140, 390, 430), fill=(210, 170, 120))
    draw.rectangle((190, 200, 240, 230), fill=(18, 14, 12))
    draw.rectangle((300, 200, 350, 230), fill=(18, 14, 12))
    draw.polygon(((60, 958), (180, 500), (260, 958)), fill=(120, 20, 20))
    draw.polygon(((280, 958), (360, 470), (500, 958)), fill=(20, 80, 90))
    image.save(path)
    return path


def no_ffmpeg(*args, **kwargs):
    raise AssertionError("PNG output must not require ffmpeg")


class GlyphStillTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = synthetic_source(self.root / "source.png")

    def tearDown(self):
        self.temporary.cleanup()

    def run_main(self, arguments):
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(ascii_reel, "require_ffmpeg", side_effect=no_ffmpeg), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            result = ascii_reel.main(arguments)
        self.assertEqual(result, 0, stderr.getvalue())
        return stdout.getvalue()

    def test_still_writes_one_frame_and_a_truthful_sidecar(self):
        output = self.root / "still.png"
        self.run_main([str(self.source), "--still", "3", "-o", str(output)])
        with Image.open(output) as image:
            self.assertEqual(image.size, (1080, 1920))
            self.assertGreater(image.convert("L").getextrema()[1], 40)
        sidecar = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(sidecar["render_kind"], "still")
        self.assertFalse(sidecar["is_full"])
        self.assertEqual(sidecar["output"]["kind"], "still")
        self.assertEqual(sidecar["output"]["frame"], 90)
        self.assertEqual(sidecar["output"]["width"], 1080)
        self.assertEqual(sidecar["output"]["height"], 1920)
        self.assertEqual(sidecar["preset"], None)

    def test_preset_render_is_pixel_identical_to_the_default(self):
        plain = self.root / "plain.png"
        preset = self.root / "preset.png"
        self.run_main([str(self.source), "--still", "3", "-o", str(plain)])
        self.run_main([
            str(self.source), "--preset", "glyph", "--still", "3", "-o", str(preset),
        ])
        self.assertEqual(plain.read_bytes(), preset.read_bytes())
        sidecar = json.loads(preset.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(sidecar["preset"], {
            "preset": "glyph",
            "file": None,
            "preset_version": 1,
            "sha256": file_sha256(ROOT / "presets" / "glyph.json"),
        })

    def test_sheet_is_three_full_frames_and_records_its_frames(self):
        output = self.root / "sheet.png"
        self.run_main([str(self.source), "--sheet", "-o", str(output)])
        with Image.open(output) as image:
            self.assertEqual(image.size, (3240, 1920))
        sidecar = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(sidecar["render_kind"], "contact_sheet")
        self.assertEqual(sidecar["output"]["kind"], "contact_sheet")
        self.assertEqual(sidecar["output"]["frames"], [60, 150, 240])
        self.assertAlmostEqual(sidecar["output"]["times"][0], 2.0)

    def test_invalid_modes_fail_before_ffmpeg_or_image_loading(self):
        cases = (
            (["--still", "1", "--sheet"], "mutually exclusive"),
            (["--still", "1", "-o", str(self.root / "x.mp4")], ".png"),
            (["--sheet", "-o", str(self.root / "x.mp4")], ".png"),
            (["--still", "-1"], ">= 0"),
            (["--still", "nan"], ">= 0"),
            (["--still", "1", "--preview", str(self.root / "preview")], "cannot be combined"),
        )
        for extra, message in cases:
            with self.subTest(extra=extra):
                stderr = io.StringIO()
                with mock.patch.object(ascii_reel, "require_ffmpeg", side_effect=no_ffmpeg), \
                        mock.patch.object(ascii_reel, "load_rgba") as load, \
                        redirect_stderr(stderr):
                    result = ascii_reel.main([str(self.source), "-o", str(self.root / "out.png"), *extra])
                self.assertNotEqual(result, 0)
                self.assertIn(message, stderr.getvalue())
                load.assert_not_called()


class RevealStillTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = synthetic_source(self.root / "source.png")

    def tearDown(self):
        self.temporary.cleanup()

    def run_main(self, arguments):
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(reveal_reel, "require_ffmpeg", side_effect=no_ffmpeg), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            result = reveal_reel.main(arguments)
        self.assertEqual(result, 0, stderr.getvalue())
        return stdout.getvalue()

    def test_still_uses_the_one_shot_timeline_and_clamps_past_the_end(self):
        output = self.root / "still.png"
        self.run_main([
            str(self.source), "--preset", "reveal", "--bg", "key",
            "--still", "3", "-o", str(output),
        ])
        with Image.open(output) as image:
            self.assertEqual(image.size, (1080, 1920))
            self.assertGreater(image.convert("L").getextrema()[1], 40)
        sidecar = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(sidecar["render_kind"], "still")
        self.assertEqual(sidecar["output"]["frame"], 90)
        self.assertEqual(sidecar["preset"]["preset"], "reveal")

        clamped = self.root / "clamped.png"
        self.run_main([
            str(self.source), "--bg", "key", "--frames", "1",
            "--still", "99", "-o", str(clamped),
        ])
        sidecar = json.loads(clamped.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(sidecar["output"]["frame"], 0)

    def test_sheet_and_mode_errors(self):
        output = self.root / "sheet.png"
        self.run_main([str(self.source), "--bg", "key", "--sheet", "-o", str(output)])
        with Image.open(output) as image:
            self.assertEqual(image.size, (3240, 1920))
        sidecar = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(sidecar["render_kind"], "contact_sheet")

        stderr = io.StringIO()
        with mock.patch.object(reveal_reel, "require_ffmpeg", side_effect=no_ffmpeg), \
                mock.patch.object(reveal_reel, "prepare_source") as prepare, \
                redirect_stderr(stderr):
            result = reveal_reel.main([
                str(self.source), "--bg", "key", "--still", "1", "--sheet",
                "-o", str(self.root / "bad.png"),
            ])
        self.assertNotEqual(result, 0)
        self.assertIn("mutually exclusive", stderr.getvalue())
        prepare.assert_not_called()


if __name__ == "__main__":
    unittest.main()
