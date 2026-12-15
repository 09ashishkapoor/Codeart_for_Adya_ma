"""Unit tests for framing, plates, typography and cover selection."""

from __future__ import annotations

import unittest

import numpy as np

from frame import (
    FRAME_STYLES,
    PLATE_STYLES,
    apply_frame,
    apply_plate,
    choose_cover,
    frame_score,
    typography_style,
)
from studio_common import StudioError


H, W = 144, 84


def textured_frame(seed=0, height=H, width=W):
    rng = np.random.default_rng(seed)
    return rng.integers(0, 256, (height, width, 3), dtype=np.uint8)


def centred_subject(height=H, width=W):
    frame = np.zeros((height, width, 3), dtype=np.uint8)
    y0, y1 = height * 2 // 5, height * 3 // 4
    x0, x1 = width // 3, width * 2 // 3
    frame[y0:y1, x0:x1] = np.array([210, 180, 150], dtype=np.uint8)
    return frame


def central_box(frame):
    height, width = frame.shape[:2]
    # A conservative box well inside the protected face area.
    return (
        slice(int(round(height * 0.25)), int(round(height * 0.58))),
        slice(int(round(width * 0.32)), int(round(width * 0.68))),
    )


class StyleTableTests(unittest.TestCase):
    def test_style_tuples(self):
        self.assertEqual(
            FRAME_STYLES,
            ("none", "yantra", "film", "deco", "torn-paper", "gold-leaf", "floral-border"),
        )
        self.assertEqual(PLATE_STYLES, ("none", "paper", "temple", "void"))


class IdentityTests(unittest.TestCase):
    def test_none_styles_return_input_untouched(self):
        frame = textured_frame()
        self.assertIs(apply_frame(frame, "none"), frame)
        self.assertIs(apply_plate(frame, "none"), frame)
        for style in FRAME_STYLES:
            if style == "none":
                continue
            self.assertFalse(np.array_equal(apply_frame(frame, style), frame))
        for style in PLATE_STYLES:
            if style == "none":
                continue
            self.assertFalse(np.array_equal(apply_plate(frame, style), frame))

    def test_shape_and_dtype_preserved(self):
        frame = textured_frame()
        for style in FRAME_STYLES:
            out = apply_frame(frame, style, seed=4)
            self.assertEqual(out.shape, frame.shape)
            self.assertEqual(out.dtype, np.uint8)
        for style in PLATE_STYLES:
            out = apply_plate(frame, style, seed=4)
            self.assertEqual(out.shape, frame.shape)
            self.assertEqual(out.dtype, np.uint8)

    def test_invalid_frames_rejected(self):
        with self.assertRaises(StudioError):
            apply_frame(np.zeros((10, 10), dtype=np.uint8))
        with self.assertRaises(StudioError):
            apply_plate(np.zeros((10, 10, 3), dtype=np.float32))
        with self.assertRaises(StudioError):
            apply_frame(textured_frame(), "bogus")
        with self.assertRaises(StudioError):
            apply_plate(textured_frame(), "bogus")
        with self.assertRaises(StudioError):
            apply_frame(textured_frame(), "yantra", seed=1.5)
        with self.assertRaises(StudioError):
            apply_plate(textured_frame(), "paper", seed=True)


class DeterminismTests(unittest.TestCase):
    def test_same_seed_is_bit_identical(self):
        frame = textured_frame()
        for style in FRAME_STYLES:
            with self.subTest(style=style):
                first = apply_frame(frame, style, seed=17)
                second = apply_frame(frame, style, seed=17)
                self.assertTrue(np.array_equal(first, second))
        for style in PLATE_STYLES:
            with self.subTest(style=style):
                first = apply_plate(frame, style, seed=17)
                second = apply_plate(frame, style, seed=17)
                self.assertTrue(np.array_equal(first, second))

    def test_seed_changes_output(self):
        frame = textured_frame()
        for style in FRAME_STYLES + PLATE_STYLES:
            if style == "none":
                continue
            with self.subTest(style=style):
                first = apply_frame(frame, style, seed=1) if style in FRAME_STYLES else apply_plate(frame, style, seed=1)
                second = apply_frame(frame, style, seed=2) if style in FRAME_STYLES else apply_plate(frame, style, seed=2)
                self.assertFalse(np.array_equal(first, second))


class PlateTests(unittest.TestCase):
    def test_plate_preserves_bright_subject(self):
        frame = np.zeros((H, W, 3), dtype=np.uint8)
        subject = np.zeros_like(frame)
        subject[40:100, 20:60] = np.array([210, 180, 150], dtype=np.uint8)
        frame[:] = 12
        frame[40:100, 20:60] = subject[40:100, 20:60]
        for style in PLATE_STYLES:
            if style == "none":
                continue
            with self.subTest(style=style):
                out = apply_plate(frame, style, seed=9)
                self.assertTrue(
                    np.array_equal(out[40:100, 20:60], frame[40:100, 20:60])
                )
                background = out[:20, :20]
                self.assertFalse(np.array_equal(background, frame[:20, :20]))

    def test_plate_ignores_mid_bright_pixels(self):
        frame = np.full((40, 40, 3), 120, dtype=np.uint8)
        self.assertTrue(np.array_equal(apply_plate(frame, "paper"), frame))
        # Even with a different seed the untouched frame comes back.
        self.assertTrue(np.array_equal(apply_plate(frame, "temple"), frame))


class FrameSafeAreaTests(unittest.TestCase):
    def test_frames_stay_out_of_central_face_box(self):
        frame = textured_frame()
        box = central_box(frame)
        for style in FRAME_STYLES:
            if style == "none":
                continue
            with self.subTest(style=style):
                out = apply_frame(frame, style, seed=6)
                self.assertTrue(np.array_equal(out[box], frame[box]))
                self.assertFalse(np.array_equal(out, frame))


class TypographyTests(unittest.TestCase):
    def test_presets_are_sane(self):
        for name in ("default", "display", "editorial", "devanagari", "mono"):
            preset = typography_style(name)
            self.assertEqual(
                set(preset), {"title_size", "mantra_size", "hud_size"}
            )
            for value in preset.values():
                self.assertIsInstance(value, int)
                self.assertGreater(value, 0)
            self.assertGreater(preset["title_size"], preset["mantra_size"])
            self.assertGreater(preset["mantra_size"], preset["hud_size"])

    def test_display_is_larger_than_default(self):
        default = typography_style("default")
        display = typography_style("display")
        self.assertGreater(display["title_size"], default["title_size"])
        self.assertGreater(display["mantra_size"], default["mantra_size"])

    def test_returned_dict_is_a_copy(self):
        preset = typography_style("default")
        preset["title_size"] = 1
        self.assertGreater(typography_style("default")["title_size"], 1)

    def test_unknown_preset_raises(self):
        with self.assertRaises(StudioError):
            typography_style("nope")
        with self.assertRaises(StudioError):
            typography_style(None)


class CoverSelectionTests(unittest.TestCase):
    def test_blank_frames_are_skipped(self):
        blank_black = np.zeros((H, W, 3), dtype=np.uint8)
        blank_grey = np.full((H, W, 3), 128, dtype=np.uint8)
        sharp = textured_frame(seed=3)
        self.assertGreater(frame_score(sharp), frame_score(blank_black))
        chosen = choose_cover([(0, blank_black), (1, blank_grey), (5, sharp)])
        self.assertEqual(chosen, 5)

    def test_ties_break_on_lowest_index(self):
        sharp = textured_frame(seed=8)
        chosen = choose_cover([(9, sharp.copy()), (2, sharp.copy()), (4, sharp.copy())])
        self.assertEqual(chosen, 2)

    def test_centred_subject_beats_offcentre(self):
        centred = centred_subject()
        offset = np.zeros_like(centred)
        offset[0:centred.shape[0] // 3, : centred.shape[1] // 3] = 210
        self.assertGreater(frame_score(centred), frame_score(offset))

    def test_all_blank_is_still_deterministic(self):
        dark = np.zeros((H, W, 3), dtype=np.uint8)
        grey = np.full((H, W, 3), 128, dtype=np.uint8)
        self.assertEqual(choose_cover([(7, dark), (3, grey)]), 3)

    def test_empty_candidates_raise(self):
        with self.assertRaises(StudioError):
            choose_cover([])
        with self.assertRaises(StudioError):
            choose_cover(iter(()))

    def test_malformed_candidate_raises(self):
        with self.assertRaises(StudioError):
            choose_cover([(0,)])
        with self.assertRaises(StudioError):
            choose_cover([("0", textured_frame())])


if __name__ == "__main__":
    unittest.main()
