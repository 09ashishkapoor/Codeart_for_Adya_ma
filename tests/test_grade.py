"""Subject framing, shadow lift, ink printing, and readable scripts."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

import ascii_reel
import gallery
import glyphsets
import grade
import look
import postfx
import render_preset
from studio_common import H, StudioError, W, fit_subject


def dark_statue(size=(600, 800)) -> Image.Image:
    """A dark, textured cutout that reaches the bottom of the photo."""
    width, height = size
    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    rng = np.random.default_rng(3)
    body = rng.integers(8, 60, size=(height - 100, width - 200, 1), dtype=np.uint8)
    rgba[100:, 100:-100, :3] = body
    rgba[100:, 100:-100, 3] = 255
    return Image.fromarray(rgba, "RGBA")


def luma(image) -> np.ndarray:
    return np.asarray(image, np.float32) @ np.array([0.299, 0.587, 0.114]) / 255.0


class FramingTests(unittest.TestCase):
    def test_fill_makes_the_subject_larger_than_the_safe_fit(self):
        _, safe, _ = fit_subject(dark_statue())
        canvas, fill, placement = grade.fill_subject(dark_statue())
        self.assertEqual(canvas.size, (W, H))
        area = lambda mask: int((np.asarray(mask) > 128).sum())
        self.assertGreater(area(fill), 1.4 * area(safe))
        self.assertLessEqual(placement["x"] + placement["width"], W)
        self.assertLessEqual(placement["y"] + placement["height"], H)

    def test_edge_cut_by_the_photo_fades_out(self):
        _, mask, placement = grade.fill_subject(dark_statue())
        column = np.asarray(mask)[:, W // 2]
        bottom = placement["y"] + placement["height"] - 1
        self.assertLess(int(column[bottom - 2]), 30)
        self.assertGreater(int(column[bottom - 200]), 240)

    def test_uncut_photo_covers_the_canvas(self):
        photo = Image.new("RGBA", (640, 480), (90, 80, 70, 255))
        canvas, mask, _ = grade.fill_subject(photo)
        self.assertEqual(int(np.asarray(mask).min()), 255)
        self.assertGreater(int(np.asarray(canvas).min()), 0)

    def test_empty_subject_is_an_error(self):
        with self.assertRaises(StudioError):
            grade.fill_subject(Image.new("RGBA", (50, 50), (0, 0, 0, 0)))

    def test_matte_cleanup_drops_islands_and_black_holes(self):
        values = np.asarray(dark_statue()).copy()
        values[300:400, 250:350, :3] = 0          # an arm gap filled with black
        values[10:22, 10:22] = (200, 200, 200, 255)  # a floating scrap
        alpha = np.asarray(grade.clean_matte(Image.fromarray(values, "RGBA")))[..., 3]
        self.assertEqual(int(alpha[350, 300]), 0)
        self.assertEqual(int(alpha[16, 16]), 0)
        self.assertEqual(int(alpha[600, 300]), 255)


class ToneTests(unittest.TestCase):
    def setUp(self):
        self.canvas, self.mask, _ = grade.fill_subject(dark_statue())
        self.inside = np.asarray(self.mask) > 250

    def test_lift_opens_shadows_and_leaves_background_black(self):
        lifted = grade.lift_subject(self.canvas, self.mask, 1.0)
        before, after = luma(self.canvas), luma(lifted)
        self.assertLess(np.median(before[self.inside]), 0.22)  # braille would drop it
        self.assertGreater(np.median(after[self.inside]), 0.33)
        self.assertEqual(int(np.asarray(lifted)[np.asarray(self.mask) == 0].max()), 0)

    def test_zero_lift_returns_the_same_image(self):
        self.assertIs(grade.lift_subject(self.canvas, self.mask, 0.0), self.canvas)

    def test_invert_flips_subject_only(self):
        out = luma(grade.invert_subject(self.canvas, self.mask))
        self.assertGreater(np.median(out[self.inside]), 0.75)
        self.assertEqual(float(out[np.asarray(self.mask) == 0].max()), 0.0)

    def test_black_photo_does_not_fail(self):
        black = Image.new("RGB", (W, H))
        self.assertIs(grade.lift_subject(black, None, 1.0), black)

    def test_underlay_shows_the_photo_between_glyphs(self):
        base = {"glyph_set": "dense", "glow": "off", "grain": "0"}
        frames = []
        for amount in ("0", "0.6"):
            context = ascii_reel.build_context(
                self.canvas, frame_count=4, mask=self.mask,
                look=look.look_from_values({**base, "underlay": amount}))
            frames.append(ascii_reel.render_frame(0, context))
        self.assertGreater(frames[1].mean(), frames[0].mean() + 2)
        # still a loop: the frame after the last one is the first one
        np.testing.assert_array_equal(ascii_reel.render_frame(4, context), frames[1])


class GlyphLockTests(unittest.TestCase):
    def test_locked_glyphs_follow_the_camera_instead_of_being_repicked(self):
        canvas, mask, _ = grade.fill_subject(dark_statue())
        canvas = grade.lift_subject(canvas, mask, 1.0)
        base = {"glyph_set": "dense", "glow": "off", "grain": "0", "flicker": "0",
                "vignette": "0", "zoom": "0.06"}
        error = {}
        for lock in ("off", "on"):
            context = ascii_reel.build_context(
                canvas, frame_count=60, mask=mask,
                look=look.look_from_values({**base, "glyph_lock": lock}))
            first = ascii_reel.render_frame(0, context)
            peak = ascii_reel.render_frame(30, context).astype(np.float32)
            moved = ascii_reel._move_camera(first, 1.06, 0.0, 0.0)
            error[lock] = float(np.abs(moved - peak).mean())
            np.testing.assert_array_equal(ascii_reel.render_frame(60, context), first)
        self.assertLess(error["on"], 1.5)
        self.assertGreater(error["off"], 4 * error["on"])


class InkTests(unittest.TestCase):
    def test_black_field_is_paper_and_glyphs_are_ink(self):
        frame = np.zeros((32, 32, 3), np.uint8)
        frame[8:16] = 255
        frame[20:28] = (220, 20, 20)
        out = postfx.apply_print(frame, mode="ink", paper=(1.0, 0.9, 0.8),
                                 inks=((0, 0, 0), (0.8, 0, 0)))
        np.testing.assert_allclose(out[2, 2], (255, 230, 204), atol=1)
        self.assertLess(int(out[12, 4].max()), 3)
        self.assertGreater(int(out[24, 4, 0]), 180)
        self.assertLess(int(out[24, 4, 1]), 20)


class ScriptTests(unittest.TestCase):
    def test_script_sets_have_a_font_with_their_letters(self):
        for name in ("mantra", "devanagari", "runes"):
            font = glyphsets.script_font(name, 14, 16, None)
            if "Pillow" in str(getattr(font, "path", "")) or not hasattr(font, "path"):
                self.skipTest("no script font on this machine")
            pack = glyphsets.build_glyph_pack(name, font=font, cell_width=14, cell_height=16)
            with self.subTest(name=name):
                self.assertEqual(pack.warning, "")
                tiles = {tile.tobytes() for tile in pack.atlas[1:pack.ramp_count]}
                self.assertGreater(len(tiles), (pack.ramp_count - 1) * 0.8)

    def test_missing_letters_are_reported_not_drawn_as_boxes_silently(self):
        from studio_common import load_font
        font = load_font(ascii_reel.FONT_NAMES, 14)
        with mock.patch.object(glyphsets, "_font_coverage", return_value=None):
            pack = glyphsets.build_glyph_pack(
                "devanagari", font=font, cell_width=12, cell_height=16)
        self.assertIn("missing", pack.warning)

    def test_multi_stop_duotone_hits_its_stops(self):
        out = ascii_reel._duotone(np.array([[0.0, 1.0]]), "temple-gold")
        stops = look.DUOTONE_PALETTES["temple-gold"]
        np.testing.assert_allclose(out[0], (stops[0], stops[-1]), atol=1e-6)


class CatalogTests(unittest.TestCase):
    def test_retired_names_still_load_but_are_not_listed(self):
        listed = {path.stem for path in render_preset.PRESET_DIR.glob("*.json")}
        retired = {path.stem for path in render_preset.RETIRED_DIR.glob("*.json")}
        self.assertTrue(retired)
        self.assertFalse(listed & retired)
        for name in retired:
            render_preset.load_render_preset(name, style="glyph")

    def test_gallery_writes_each_look_and_reports_failures(self):
        with tempfile.TemporaryDirectory() as temp:
            root, lines = Path(temp), []
            photo = root / "photo.png"
            dark_statue((360, 640)).convert("RGB").save(photo)
            failed = gallery.render_gallery(
                photo, ["default", "ink-scroll", "no-such-look"], root / "thumbs",
                bg="key", report=lines.append)
            self.assertEqual(failed, ["no-such-look"])
            for name in ("default", "ink-scroll"):
                self.assertIn(f"thumb {name}", lines)
                with Image.open(root / "thumbs" / f"{name}.png") as thumb:
                    self.assertEqual(thumb.size, gallery.THUMB_SIZE)


if __name__ == "__main__":
    unittest.main()
