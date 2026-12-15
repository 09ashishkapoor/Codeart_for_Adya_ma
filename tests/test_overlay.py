"""Tests for reel packaging overlays, captions, and overlay configuration."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import ImageFont

import overlay
from overlay import (
    DEVANAGARI_FONT_NAMES,
    LATIN_FONT_NAMES,
    OverlayConfig,
    apply_end_card,
    apply_guides,
    apply_hud,
    apply_text,
    caption_block,
    find_overlay_font,
    overlay_config,
    overlay_font_descriptor,
    split_quote,
    write_caption,
)
from studio_common import StudioError


class OverlayTestCase(unittest.TestCase):
    def setUp(self):
        self.frame = np.full((640, 360, 3), 20, dtype=np.uint8)
        self.font = find_overlay_font(32)

    def changed_rows(self, result):
        return np.unique(np.where(np.any(result != self.frame, axis=2))[0])


class FontTests(OverlayTestCase):
    def test_font_names_are_requested_constants(self):
        self.assertIn("NotoSansDevanagari-Regular.ttf", DEVANAGARI_FONT_NAMES)
        self.assertEqual(LATIN_FONT_NAMES[0], "georgiai.ttf")

    def test_latin_font_has_descriptor(self):
        descriptor = overlay_font_descriptor(self.font, devanagari=False)
        self.assertIn("family", descriptor)
        self.assertFalse(descriptor["fallback"])
        self.assertEqual(descriptor["requested"], "latin")

    def test_devanagari_font_or_documented_fallback(self):
        font = find_overlay_font(32, devanagari=True)
        descriptor = overlay_font_descriptor(font, devanagari=True)
        self.assertIn("devanagari", descriptor)
        self.assertIn("basename", descriptor)
        self.assertEqual(descriptor["requested"], "devanagari")
        if descriptor["fallback"]:
            self.assertIn("note", descriptor)
        else:
            self.assertTrue(descriptor["devanagari"])

    def test_missing_font_descriptor_notes_fallback(self):
        descriptor = overlay_font_descriptor(None, devanagari=True)
        self.assertTrue(descriptor["fallback"])
        self.assertFalse(descriptor["devanagari"])
        self.assertIn("Devanagari", descriptor["note"])

    def test_bad_font_size_is_rejected(self):
        for size in (0, -4, True, 21.5, None):
            with self.subTest(size=size):
                with self.assertRaises(StudioError):
                    find_overlay_font(size)


class ApplyTextTests(OverlayTestCase):
    def test_empty_lines_are_identity(self):
        for lines in ([], (), None, ["", "   ", "\t"]):
            with self.subTest(lines=lines):
                self.assertIs(apply_text(self.frame, lines, font=self.font), self.frame)

    def test_zero_alpha_is_identity(self):
        self.assertIs(
            apply_text(self.frame, ["KALI"], font=self.font, alpha=0.0), self.frame
        )

    def test_bottom_text_changes_pixels_above_safe_area(self):
        result = apply_text(self.frame, ["KALI", "ॐ"], font=self.font)
        self.assertEqual(result.dtype, np.uint8)
        self.assertEqual(result.shape, self.frame.shape)
        self.assertTrue(np.any(result != self.frame))
        self.assertTrue(np.isfinite(result.astype(np.float32)).all())
        rows = self.changed_rows(result)
        self.assertGreaterEqual(rows.min(), 0)
        self.assertLess(rows.max(), int(round(0.80 * self.frame.shape[0])))

    def test_top_text_starts_below_safe_area(self):
        result = apply_text(self.frame, ["KALI"], font=self.font, position="top")
        rows = self.changed_rows(result)
        self.assertGreaterEqual(rows.min(), int(round(0.15 * self.frame.shape[0])))
        self.assertLess(rows.max(), self.frame.shape[0])

    def test_centred_text_and_alignment_inside_frame(self):
        for align in ("left", "center", "right"):
            with self.subTest(align=align):
                result = apply_text(
                    self.frame,
                    ["KALI"],
                    font=self.font,
                    position="center",
                    align=align,
                )
                columns = np.unique(np.where(np.any(result != self.frame, axis=2))[1])
                self.assertGreaterEqual(columns.min(), 0)
                self.assertLess(columns.max(), self.frame.shape[1])

    def test_automatic_font_and_alpha_blend(self):
        result = apply_text(self.frame, ["काली"], font=None, alpha=0.6)
        self.assertTrue(np.any(result != self.frame))
        self.assertLess(int(result.max()), 255)

    def test_invalid_arguments_raise_studio_error(self):
        with self.assertRaises(StudioError):
            apply_text(self.frame, ["x"], font=self.font, position="middle")
        with self.assertRaises(StudioError):
            apply_text(self.frame, ["x"], font=self.font, align="justify")
        with self.assertRaises(StudioError):
            apply_text(self.frame, ["x"], font=self.font, alpha=1.5)
        with self.assertRaises(StudioError):
            apply_text(np.zeros((10, 10), dtype=np.uint8), ["x"], font=self.font)


class ApplyGuidesTests(OverlayTestCase):
    def test_guides_draw_at_safe_area_boundaries(self):
        result = apply_guides(self.frame)
        self.assertTrue(np.any(result != self.frame))
        self.assertTrue(np.isfinite(result.astype(np.float32)).all())
        self.assertTrue(np.any(result[96] != self.frame[96]))
        self.assertTrue(np.any(result[512] != self.frame[512]))
        self.assertTrue(np.array_equal(result[300], self.frame[300]))

    def test_full_frame_guides_are_identity(self):
        self.assertIs(
            apply_guides(self.frame, top=0.0, bottom=1.0), self.frame
        )
        self.assertIs(apply_guides(self.frame, alpha=0.0), self.frame)

    def test_invalid_guides_raise(self):
        for kwargs in (
            {"top": -0.1},
            {"bottom": 1.1},
            {"top": 0.9, "bottom": 0.2},
            {"alpha": -1.0},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(StudioError):
                    apply_guides(self.frame, **kwargs)


class ApplyHudTests(OverlayTestCase):
    def test_empty_hud_is_identity(self):
        for text in ("", "   ", None):
            with self.subTest(text=text):
                self.assertIs(apply_hud(self.frame, text), self.frame)

    def test_hud_draws_strip_above_bottom_safe_area(self):
        result = apply_hud(self.frame, "FPS 30 | KALI")
        self.assertTrue(np.any(result != self.frame))
        rows = self.changed_rows(result)
        self.assertGreaterEqual(rows.min(), 0)
        self.assertLess(rows.max(), int(round(0.80 * self.frame.shape[0])))
        self.assertTrue(np.isfinite(result.astype(np.float32)).all())

    def test_hud_accepts_explicit_font(self):
        result = apply_hud(self.frame, "0x1F", font=self.font)
        self.assertTrue(np.any(result != self.frame))


class ApplyEndCardTests(OverlayTestCase):
    def test_empty_title_or_zero_fade_is_identity(self):
        self.assertIs(apply_end_card(self.frame, ""), self.frame)
        self.assertIs(apply_end_card(self.frame, "KALI", fade=0.0), self.frame)

    def test_end_card_darkens_and_adds_title(self):
        result = apply_end_card(self.frame, "काली")
        self.assertEqual(result.dtype, np.uint8)
        self.assertTrue(np.any(result != self.frame))
        self.assertTrue(np.isfinite(result.astype(np.float32)).all())
        self.assertLess(int(result[0, 0, 0]), int(self.frame[0, 0, 0]))
        self.assertGreater(int(result.max()), int(self.frame.max()))

    def test_end_card_supports_multiple_lines(self):
        result = apply_end_card(self.frame, "KALI|ॐ", fade=0.8)
        self.assertTrue(np.any(result != self.frame))
        self.assertEqual(result.dtype, np.uint8)


class CaptionTests(unittest.TestCase):
    def test_caption_block_formats_title_mantra_and_source(self):
        self.assertEqual(
            caption_block(
                title="Kali", mantra="ॐ काली ॐ", source="Kali Mandir"
            ),
            "Kali\n\nॐ काली ॐ\n\nSource: Kali Mandir\n",
        )
        self.assertEqual(
            caption_block(title="Kali", mantra=("ॐ", "काली"), source=""),
            "Kali\n\nॐ\nकाली\n",
        )
        self.assertEqual(caption_block(), "")

    def test_split_quote_matches_reveal_behaviour(self):
        self.assertEqual(split_quote(" a | b || c "), ("a", "b", "c"))
        self.assertEqual(split_quote("| |"), ())
        with self.assertRaises(StudioError):
            split_quote(None)

    def test_write_caption_round_trip(self):
        text = "Kali\n\nॐ काली ॐ\n\nSource: Kali Mandir\n"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "clip.caption.txt"
            returned = write_caption(path, text)
            self.assertEqual(returned, path)
            self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_write_caption_replaces_atomically_without_temps(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "clip.caption.txt"
            write_caption(path, "old\n")
            write_caption(path, "new\n")
            self.assertEqual(path.read_text(encoding="utf-8"), "new\n")
            self.assertEqual([entry.name for entry in Path(directory).iterdir()],
                             [path.name])

    def test_write_caption_creates_parent_and_wraps_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nested" / "clip.txt"
            write_caption(path, "hello")
            self.assertEqual(path.read_text(encoding="utf-8"), "hello")
            blocker = Path(directory) / "a_directory"
            blocker.mkdir()
            with self.assertRaises(StudioError):
                write_caption(blocker, "text")
            with self.assertRaises(StudioError):
                write_caption(path, None)


class OverlayConfigTests(unittest.TestCase):
    def test_defaults_and_normalisation(self):
        config = overlay_config()
        self.assertIsInstance(config, OverlayConfig)
        self.assertEqual(config.mantra, ())
        self.assertFalse(config.guides)
        config = overlay_config(
            title=" Kali ",
            mantra="ॐ|काली",
            hud=" FPS  30 ",
            guides=True,
            caption=" body ",
            caption_path="clip.caption.txt",
        )
        self.assertEqual(config.title, "Kali")
        self.assertEqual(config.mantra, ("ॐ", "काली"))
        self.assertEqual(config.hud, "FPS 30")
        self.assertTrue(config.guides)
        self.assertEqual(config.caption, "body")

    def test_invalid_configs_raise_studio_error(self):
        cases = (
            {"title": "x" * 121},
            {"end_card": "x" * 161},
            {"hud": "x" * 81},
            {"mantra": "a|b|c|d|e"},
            {"mantra": ("x" * 121,)},
            {"guides": "yes"},
            {"caption_path": "bad\x00path"},
            {"unknown": True},
        )
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(StudioError):
                    overlay_config(**kwargs)

    def test_direct_construction_validates_too(self):
        with self.assertRaises(StudioError):
            OverlayConfig(guides=1)


class ImportTests(unittest.TestCase):
    def test_module_imports_without_tk(self):
        root = Path(__file__).resolve().parents[1]
        script = "import overlay, sys; raise SystemExit(1 if 'tkinter' in sys.modules else 0)"
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_devanagari_renders_with_builtin_fallback(self):
        frame = np.full((640, 360, 3), 20, dtype=np.uint8)
        builtin = ImageFont.load_default(24)
        result = overlay.apply_text(frame, ["ॐ काली"], font=builtin)
        self.assertTrue(np.any(result != frame))
        self.assertTrue(np.isfinite(result.astype(np.float32)).all())


if __name__ == "__main__":
    unittest.main()
