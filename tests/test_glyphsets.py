"""Unit tests for the non-braille glyph pack builder."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import glyphsets
from glyphsets import (
    EDGE_CHARS,
    GLYPH_SETS,
    GlyphPack,
    build_glyph_pack,
)
from studio_common import StudioError, load_font


CELL_W, CELL_H = 6, 10
FONT_NAMES = (
    "consola.ttf",
    "DejaVuSansMono.ttf",
    "DejaVuSans.ttf",
    "LiberationMono-Regular.ttf",
    "arial.ttf",
)


def make_font(size=12):
    return load_font(FONT_NAMES, size)


def render_ink(font, char, cell_w=CELL_W, cell_h=CELL_H) -> float:
    image = Image.new("L", (cell_w, cell_h), 0)
    ImageDraw.Draw(image).text(
        (cell_w / 2.0, cell_h / 2.0), char, font=font, fill=255, anchor="mm"
    )
    return float(np.asarray(image, dtype=np.float32).sum())


class _BlankGlyphFont(ImageFont.ImageFont):
    """A real font wrapper that renders one sentinel glyph with no ink."""

    def __init__(self, inner, blank):
        super().__init__()
        self.inner = inner
        self.blank = blank

    def getmask(self, text, mode="", *args, **kwargs):
        if text == self.blank:
            return Image.new("L", (1, 1), 0).im
        return self.inner.getmask(text, mode, *args, **kwargs)

    def getbbox(self, text, *args, **kwargs):
        return self.inner.getbbox(text, *args, **kwargs)

    def getlength(self, text, *args, **kwargs):
        return self.inner.getlength(text, *args, **kwargs)


class GlyphPackTests(unittest.TestCase):
    def test_mantra_tiles_rejoin_into_the_drawn_salutation(self):
        for width, height in ((14, 16), (7, 12)):
            pack = glyphsets.build_glyph_pack(
                "mantra", font=None, cell_width=width, cell_height=height)
            line = np.concatenate(pack.atlas[1:pack.ramp_count], axis=1)
            with Image.open(glyphsets.MANTRA_STRIP) as image:
                drawn = image.convert("L").resize(line.shape[::-1], Image.Resampling.LANCZOS)
            np.testing.assert_allclose(line, np.asarray(drawn) / 255.0, atol=1e-6)
            self.assertFalse(pack.atlas[0].any())
            self.assertEqual((pack.warning, pack.fallback), ("", None))

    @classmethod
    def setUpClass(cls):
        cls.font = make_font()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.tmp_path = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def write_custom(self, name, text):
        path = self.tmp_path / name
        path.write_text(text, encoding="utf-8")
        return path

    def assert_pack(self, pack, name, ramp_count):
        self.assertIsInstance(pack, GlyphPack)
        self.assertEqual(pack.name, name)
        self.assertEqual(pack.atlas.dtype, np.float32)
        self.assertEqual(pack.atlas.shape, (ramp_count + 4, CELL_H, CELL_W))
        self.assertEqual(pack.ramp_count, ramp_count)
        self.assertEqual(pack.edge_start, ramp_count)
        self.assertTrue(np.all(np.isfinite(pack.atlas)))
        self.assertGreaterEqual(float(pack.atlas.min()), 0.0)
        self.assertLessEqual(float(pack.atlas.max()), 1.0)
        self.assertFalse(pack.atlas.flags.writeable)
        with self.assertRaises(ValueError):
            pack.atlas[0, 0, 0] = 1.0
        self.assertIsInstance(pack.warning, str)
        self.assertIn(pack.fallback, (None, "braille"))
        self.assertEqual(len(pack.chars), ramp_count + 4)
        self.assertEqual(pack.chars[pack.edge_start:], EDGE_CHARS)

    def test_braille_uses_existing_path(self):
        with self.assertRaises(StudioError) as caught:
            build_glyph_pack(
                "braille", font=self.font, cell_width=CELL_W, cell_height=CELL_H
            )
        message = str(caught.exception).lower()
        self.assertIn("braille", message)
        self.assertIn("existing", message)

    def test_font_sets_build(self):
        for name in ("blocks", "shade", "dense", "runes", "devanagari"):
            with self.subTest(name=name):
                pack = build_glyph_pack(
                    name, font=self.font, cell_width=CELL_W, cell_height=CELL_H
                )
                self.assert_pack(pack, name, pack.ramp_count)
                self.assertGreater(pack.ramp_count, 0)
                self.assertEqual(len(set(pack.chars)), len(pack.chars))
                self.assertEqual(
                    len(set(pack.chars[: pack.ramp_count])), pack.ramp_count
                )
                for offset in range(4):
                    self.assertTrue(
                        np.any(pack.atlas[pack.edge_start + offset]),
                        f"{name} edge {EDGE_CHARS[offset]!r} is blank",
                    )

    def test_sextant_has_seven_density_patterns(self):
        pack = build_glyph_pack(
            "sextant", font=self.font, cell_width=CELL_W, cell_height=CELL_H
        )
        self.assertEqual(pack.ramp_count, 7)
        self.assertEqual(pack.edge_start, 7)
        self.assertEqual(pack.atlas.shape, (11, CELL_H, CELL_W))
        self.assertEqual(pack.chars, ())
        self.assertEqual(pack.atlas.dtype, np.float32)
        ramp = [pack.atlas[index].tobytes() for index in range(7)]
        self.assertEqual(len(set(ramp)), 7)
        edges = [pack.atlas[7 + offset].tobytes() for offset in range(4)]
        self.assertEqual(len(set(edges)), 4)
        for offset, tile in enumerate(edges):
            self.assertTrue(np.any(pack.atlas[7 + offset]))
            self.assertNotIn(tile, ramp)

    def test_every_non_braille_set_builds(self):
        custom = self.write_custom("default.txt", " .:-=+*#%@\n")
        for name in GLYPH_SETS:
            if name == "braille":
                continue
            with self.subTest(name=name):
                kwargs = {"custom_path": custom} if name == "custom" else {}
                pack = build_glyph_pack(
                    name,
                    font=self.font,
                    cell_width=CELL_W,
                    cell_height=CELL_H,
                    **kwargs,
                )
                self.assertEqual(pack.name, name)
                self.assertGreater(pack.ramp_count, 0)
                self.assertEqual(pack.edge_start, pack.ramp_count)

    def test_sextant_is_deterministic(self):
        first = build_glyph_pack(
            "sextant", font=self.font, cell_width=CELL_W, cell_height=CELL_H
        )
        second = build_glyph_pack(
            "sextant", font=self.font, cell_width=CELL_W, cell_height=CELL_H
        )
        self.assertTrue(np.array_equal(first.atlas, second.atlas))

    def test_font_packs_are_deterministic(self):
        for name in ("blocks", "shade", "dense", "runes", "devanagari"):
            with self.subTest(name=name):
                first = build_glyph_pack(
                    name, font=self.font, cell_width=CELL_W, cell_height=CELL_H
                )
                second = build_glyph_pack(
                    name, font=self.font, cell_width=CELL_W, cell_height=CELL_H
                )
                self.assertTrue(np.array_equal(first.atlas, second.atlas))
                self.assertEqual(first.chars, second.chars)

    def test_custom_single_line_ramp_with_bom(self):
        path = self.write_custom("ramp.txt", "\ufeff .:-=+*#%@\n")
        pack = build_glyph_pack(
            "custom",
            font=self.font,
            cell_width=CELL_W,
            cell_height=CELL_H,
            custom_path=path,
        )
        self.assert_pack(pack, "custom", 10)
        self.assertEqual(pack.chars[0], " ")
        self.assertFalse(np.any(pack.atlas[0]))
        self.assertTrue(np.any(pack.atlas[1]))
        self.assertIsNone(pack.fallback)
        self.assertEqual(pack.warning, "")

    def test_custom_whitespace_separated_glyphs(self):
        path = self.write_custom("separated.txt", "░ ▒ ▓ █\n")
        pack = build_glyph_pack(
            "custom",
            font=self.font,
            cell_width=CELL_W,
            cell_height=CELL_H,
            custom_path=path,
        )
        self.assert_pack(pack, "custom", 4)
        self.assertEqual(pack.chars[:4], ("░", "▒", "▓", "█"))
        for index in range(4):
            self.assertTrue(np.any(pack.atlas[index]))

    def test_custom_multiline_glyphs(self):
        path = self.write_custom("lines.txt", "░\n▒\n▓\n")
        pack = build_glyph_pack(
            "custom",
            font=self.font,
            cell_width=CELL_W,
            cell_height=CELL_H,
            custom_path=path,
        )
        self.assertEqual(pack.ramp_count, 3)
        self.assertEqual(pack.chars[:3], ("░", "▒", "▓"))

    def test_custom_rejects_empty_lists(self):
        for text in ("", "   ", "\n\t \r\n", "\ufeff   \n"):
            with self.subTest(text=text):
                path = self.write_custom("empty.txt", text)
                with self.assertRaises(StudioError):
                    build_glyph_pack(
                        "custom",
                        font=self.font,
                        cell_width=CELL_W,
                        cell_height=CELL_H,
                        custom_path=path,
                    )

    def test_custom_requires_path(self):
        with self.assertRaises(StudioError):
            build_glyph_pack(
                "custom", font=self.font, cell_width=CELL_W, cell_height=CELL_H
            )
        with self.assertRaises(StudioError):
            build_glyph_pack(
                "blocks",
                font=self.font,
                cell_width=CELL_W,
                cell_height=CELL_H,
                custom_path=self.tmp_path / "unused.txt",
            )

    def test_custom_rejects_duplicates(self):
        path = self.write_custom("dupes.txt", "abca\n")
        with self.assertRaisesRegex(StudioError, "duplicate"):
            build_glyph_pack(
                "custom",
                font=self.font,
                cell_width=CELL_W,
                cell_height=CELL_H,
                custom_path=path,
            )

    def test_custom_rejects_missing_glyph(self):
        missing = None
        font = self.font
        for candidate in ("\u034f", "\ufeff", "\u200b", "\u2060", "\u180e"):
            if render_ink(font, candidate) == 0.0:
                missing = candidate
                break
        if missing is None:
            missing = "\u034f"
            font = _BlankGlyphFont(font, missing)

        path = self.write_custom("missing.txt", "a" + missing + "b\n")
        with self.assertRaises(StudioError) as caught:
            build_glyph_pack(
                "custom",
                font=font,
                cell_width=CELL_W,
                cell_height=CELL_H,
                custom_path=path,
            )
        message = str(caught.exception)
        self.assertIn(f"U+{ord(missing):04X}", message)
        self.assertIn(repr(missing), message)

    def test_custom_rejects_invalid_utf8(self):
        path = self.tmp_path / "binary.txt"
        path.write_bytes(b"\xff\xfe\x00bad")
        with self.assertRaisesRegex(StudioError, "UTF-8"):
            build_glyph_pack(
                "custom",
                font=self.font,
                cell_width=CELL_W,
                cell_height=CELL_H,
                custom_path=path,
            )

    def test_rejects_bad_names_and_cells(self):
        with self.assertRaises(StudioError):
            build_glyph_pack(
                "ascii", font=self.font, cell_width=CELL_W, cell_height=CELL_H
            )
        for width, height in ((0, CELL_H), (CELL_W, 0), (2.5, CELL_H), (CELL_W, True)):
            with self.subTest(width=width, height=height):
                with self.assertRaises(StudioError):
                    build_glyph_pack(
                        "blocks",
                        font=self.font,
                        cell_width=width,
                        cell_height=height,
                    )


if __name__ == "__main__":
    unittest.main()
