"""Unit tests for the print and signal post effects."""

from __future__ import annotations

import unittest

import numpy as np

from postfx import (
    GOLD_LEAF_SEED_DERIVATION,
    PRINT_MODES,
    SIGNAL_MODES,
    TEXTMODE_MODES,
    TEXTMODE_PALETTES,
    THERMAL_STAMP_DERIVATION,
    apply_print,
    apply_signal,
    apply_textmode,
    gold_leaf_seed,
    resolve_textmode_palette,
    textmode_grid,
    textmode_palette,
    thermal_geometry,
    thermal_stamp_text,
    _thermal_dither,
)
from studio_common import StudioError


H, W = 36, 30
INKS = ((0.0, 0.42, 0.72), (1.0, 0.28, 0.55), (1.0, 0.9, 0.1))
PAPER = (0.96, 0.94, 0.88)


def make_frame(height=H, width=W):
    ys = np.linspace(0.0, 255.0, height, dtype=np.float32)[:, None]
    xs = np.linspace(0.0, 255.0, width, dtype=np.float32)[None, :]
    red = np.broadcast_to(xs, (height, width))
    green = np.broadcast_to(ys, (height, width))
    blue = 0.5 * (red + green)
    return np.stack((red, green, blue), axis=-1).astype(np.uint8)


class ModeConstantTests(unittest.TestCase):
    def test_print_modes(self):
        self.assertEqual(
            PRINT_MODES,
            ("off", "halftone", "riso", "xerox", "flat", "thermal", "ink"),
        )

    def test_signal_modes(self):
        self.assertEqual(SIGNAL_MODES, ("off", "scanlines", "vhs", "phosphor"))

    def test_textmode_modes(self):
        self.assertEqual(TEXTMODE_MODES, ("off", "teletext", "led"))
        self.assertEqual(
            TEXTMODE_PALETTES,
            ("auto", "teletext", "amber", "red", "green", "ice"),
        )


class IdentityTests(unittest.TestCase):
    def test_print_off_is_identity(self):
        frame = make_frame()
        self.assertIs(apply_print(frame), frame)

    def test_signal_off_is_identity(self):
        frame = make_frame()
        self.assertIs(apply_signal(frame), frame)

    def test_zero_strength_signal_is_identity(self):
        frame = make_frame()
        self.assertIs(apply_signal(frame, mode="vhs", strength=0.0), frame)


class PrintShapeTests(unittest.TestCase):
    def test_every_mode_returns_uint8_same_shape(self):
        frame = make_frame()
        cases = (
            dict(mode="halftone"),
            dict(mode="riso", inks=INKS),
            dict(mode="xerox"),
        )
        for params in cases:
            with self.subTest(mode=params["mode"]):
                out = apply_print(frame, **params)
                self.assertIsInstance(out, np.ndarray)
                self.assertEqual(out.dtype, np.uint8)
                self.assertEqual(out.shape, frame.shape)
                self.assertEqual(out.shape, (H, W, 3))

    def test_print_is_deterministic(self):
        frame = make_frame()
        for mode in ("halftone", "riso", "xerox"):
            with self.subTest(mode=mode):
                kwargs = dict(mode=mode, inks=INKS, grain=0.3, seed=11)
                first = apply_print(frame, **kwargs)
                second = apply_print(frame, **kwargs)
                np.testing.assert_array_equal(first, second)

    def test_xerox_and_halftone_differ(self):
        frame = make_frame()
        halftone = apply_print(frame, mode="halftone")
        xerox = apply_print(frame, mode="xerox")
        self.assertFalse(np.array_equal(halftone, xerox))

    def test_white_highlight_stays_paper(self):
        white = np.full((H, W, 3), 255, dtype=np.uint8)
        paper_px = np.round(np.asarray(PAPER) * 255.0).astype(np.uint8)
        cases = (
            ("halftone", ((0, 0, 0),)),
            ("riso", INKS),
            ("xerox", ((0, 0, 0),)),
        )
        for mode, inks in cases:
            with self.subTest(mode=mode):
                out = apply_print(white, mode=mode, inks=inks, grain=0.0)
                np.testing.assert_array_equal(out, np.broadcast_to(paper_px, (H, W, 3)))

    def test_black_produces_toner(self):
        black = np.zeros((H, W, 3), dtype=np.uint8)
        for mode in ("halftone", "xerox"):
            with self.subTest(mode=mode):
                out = apply_print(black, mode=mode)
                self.assertEqual(int(out.min()), 0)

    def test_three_ink_riso_shows_overprint(self):
        grey = np.full((H, W, 3), 128, dtype=np.uint8)
        out = apply_print(grey, mode="riso", inks=INKS, paper=PAPER, grain=0.0)
        colours = np.unique(out.reshape(-1, 3), axis=0)
        # paper, at least one plate, and multiply-blended overlaps of plates
        self.assertGreaterEqual(len(colours), 4)


class FlatPrintTests(unittest.TestCase):
    def test_flat_uses_only_inks_and_paper(self):
        frame = make_frame()
        out = apply_print(
            frame, mode="flat", inks=INKS[:2], paper=PAPER, grain=0.0,
            misregistration=1.0, edges=1.0,
        )
        colours = np.unique(out.reshape(-1, 3), axis=0)
        expected = {tuple(np.round(np.asarray(PAPER) * 255.0).astype(np.uint8))}
        expected.update(tuple(np.round(np.asarray(ink) * 255.0).astype(np.uint8)) for ink in INKS[:2])
        self.assertLessEqual(len(colours), 3)
        for colour in colours:
            self.assertIn(tuple(colour), expected)

    def test_flat_is_deterministic(self):
        frame = make_frame()
        kwargs = dict(
            mode="flat", inks=INKS[:2], paper=PAPER, grain=0.3,
            misregistration=2.0, edges=0.8, double_line=2.0,
            gold_leaf=0.4, seed=17,
        )
        first = apply_print(frame, **kwargs)
        second = apply_print(frame, **kwargs)
        np.testing.assert_array_equal(first, second)

    def test_flat_misregistration_changes_output(self):
        frame = make_frame()
        aligned = apply_print(frame, mode="flat", inks=INKS[:2], misregistration=0.0)
        shifted = apply_print(frame, mode="flat", inks=INKS[:2], misregistration=2.0)
        self.assertFalse(np.array_equal(aligned, shifted))

    def test_contour_is_stable_across_frame_indices(self):
        frame = make_frame()
        kwargs = dict(
            mode="flat", inks=INKS[:2], paper=PAPER, grain=0.2,
            boil=0, frame_count=30, fps=30, edges=0.9,
        )
        first = apply_print(frame, frame_index=0, **kwargs)
        later = apply_print(frame, frame_index=17, **kwargs)
        np.testing.assert_array_equal(first, later)

    def test_double_line_differs_from_single_contour(self):
        # A localized step edge: a smooth ramp makes the soft-threshold mask
        # cover the whole frame, where an offset is indistinguishable.
        frame = np.zeros((H, W, 3), dtype=np.uint8)
        frame[:, W // 2:] = 255
        single = apply_print(frame, mode="flat", inks=INKS[:2], edges=0.9)
        double = apply_print(
            frame, mode="flat", inks=INKS[:2], edges=0.9, double_line=2.0,
        )
        self.assertFalse(np.array_equal(single, double))

    def test_gold_leaf_is_deterministic_and_seeded(self):
        frame = make_frame()
        first = apply_print(frame, mode="flat", inks=INKS[:2], gold_leaf=0.6, seed=4)
        again = apply_print(frame, mode="flat", inks=INKS[:2], gold_leaf=0.6, seed=4)
        other = apply_print(frame, mode="flat", inks=INKS[:2], gold_leaf=0.6, seed=5)
        plain = apply_print(frame, mode="flat", inks=INKS[:2])
        np.testing.assert_array_equal(first, again)
        self.assertFalse(np.array_equal(first, other))
        self.assertFalse(np.array_equal(first, plain))

    def test_gold_leaf_seed_derivation_is_fixed(self):
        self.assertEqual(gold_leaf_seed(0), 0x47C0A11)
        self.assertEqual(gold_leaf_seed(1234), (1234 * 0x9E3779B1 + 0x47C0A11) & 0xFFFFFFFF)
        self.assertIn("0x9E3779B1", GOLD_LEAF_SEED_DERIVATION)


class ThermalPrintTests(unittest.TestCase):
    def test_geometry_is_centered_and_58mm_strip(self):
        geometry = thermal_geometry(1080, 1920)
        self.assertEqual(geometry["paper_px"], [670, 1805])
        self.assertEqual(geometry["paper_origin"], [205, 57])
        self.assertEqual(geometry["dot_matrix"], [384, 1150])
        self.assertEqual(geometry["art_rows"], 1000)
        self.assertEqual(geometry["dot_pitch_px"], 1.5)

    def test_timestamp_is_seed_derived_and_fixed(self):
        self.assertEqual(thermal_stamp_text(1234), "20/05/2026 12:34")
        self.assertNotEqual(thermal_stamp_text(1234), thermal_stamp_text(1235))
        self.assertIn("2026-01-01", THERMAL_STAMP_DERIVATION)
        self.assertIn("0x9E3779B1", THERMAL_STAMP_DERIVATION)

    def test_thermal_is_deterministic_and_seeded(self):
        frame = make_frame()
        kwargs = dict(
            mode="thermal", thermal_dither="bayer", grain=0.3,
            thermal_fade=0.55, thermal_stamp=1.0, seed=41,
        )
        first = apply_print(frame, **kwargs)
        again = apply_print(frame, **kwargs)
        other = apply_print(frame, **{**kwargs, "seed": 42})
        np.testing.assert_array_equal(first, again)
        self.assertFalse(np.array_equal(first, other))

    def test_dark_field_outside_strip_and_width(self):
        frame = make_frame()
        geometry = thermal_geometry(W, H)
        out = apply_print(
            frame, mode="thermal", thermal_dither="bayer",
            thermal_stamp=0.0, grain=0.0, seed=7,
        )
        field = np.round(np.array([0.045, 0.045, 0.05], dtype=np.float32) * 255.0).astype(np.uint8)
        np.testing.assert_array_equal(out[0, 0], field)
        paper_w, _ = geometry["paper_px"]
        x0, _ = geometry["paper_origin"]
        self.assertLess(paper_w, W)
        np.testing.assert_array_equal(out[H // 2, x0 - 1], field)
        self.assertFalse(np.array_equal(out[H // 2, x0], field))

    def test_dither_patterns_are_pinned(self):
        flat = np.full((4, 4), 0.4, dtype=np.float32)
        atkinson = _thermal_dither(flat, "atkinson").astype(int)
        stucki = _thermal_dither(flat, "stucki").astype(int)
        np.testing.assert_array_equal(
            atkinson,
            np.array([[0, 0, 1, 0], [1, 0, 0, 0], [0, 1, 0, 1], [0, 1, 0, 0]]),
        )
        np.testing.assert_array_equal(
            stucki,
            np.array([[0, 0, 1, 0], [0, 1, 0, 0], [1, 0, 1, 0], [0, 0, 1, 0]]),
        )
        self.assertEqual(_thermal_dither(flat, "bayer").dtype, bool)
        hot = np.zeros((5, 5), dtype=np.float32)
        hot[2, 2] = 1.0
        self.assertTrue(_thermal_dither(hot, "atkinson")[2, 2])

    def test_unknown_dither_and_bounds_raise(self):
        frame = make_frame()
        with self.assertRaises(StudioError):
            apply_print(frame, mode="thermal", thermal_dither="floyd")
        for field in ("thermal_width", "thermal_length", "thermal_fade", "thermal_stamp"):
            with self.subTest(field=field):
                with self.assertRaises(StudioError):
                    apply_print(frame, mode="thermal", **{field: 9.0})


class HalftoneTests(unittest.TestCase):
    def test_one_ink_on_flat_paper_has_two_colours(self):
        frame = make_frame()
        out = apply_print(frame, mode="halftone", paper=PAPER, inks=((0, 0, 0),), grain=0.0)
        colours = np.unique(out.reshape(-1, 3), axis=0)
        expected_paper = np.round(np.asarray(PAPER) * 255.0).astype(np.uint8)
        self.assertEqual(len(colours), 2)
        self.assertTrue(np.any(np.all(colours == expected_paper, axis=1)))
        self.assertTrue(np.any(np.all(colours == np.zeros(3, dtype=np.uint8), axis=1)))

    def test_angle_and_period_change_output(self):
        frame = make_frame()
        base = apply_print(frame, mode="halftone", screen_period=8.0, screen_angles=(15,))
        angled = apply_print(frame, mode="halftone", screen_period=8.0, screen_angles=(45,))
        finer = apply_print(frame, mode="halftone", screen_period=5.0, screen_angles=(15,))
        self.assertFalse(np.array_equal(base, angled))
        self.assertFalse(np.array_equal(base, finer))


class RisoTests(unittest.TestCase):
    def test_single_and_three_inks(self):
        frame = make_frame()
        for inks in (((0, 0, 0),), INKS):
            with self.subTest(inks=len(inks)):
                out = apply_print(frame, mode="riso", inks=inks)
                self.assertEqual(out.dtype, np.uint8)
                self.assertEqual(out.shape, frame.shape)

    def test_misregistration_changes_output(self):
        frame = make_frame()
        aligned = apply_print(frame, mode="riso", inks=INKS, misregistration=0.0)
        shifted = apply_print(frame, mode="riso", inks=INKS, misregistration=2.0)
        self.assertFalse(np.array_equal(aligned, shifted))

    def test_angles_change_output(self):
        frame = make_frame()
        first = apply_print(frame, mode="riso", inks=INKS, screen_angles=(15, 75, 0))
        second = apply_print(frame, mode="riso", inks=INKS, screen_angles=(0, 45, 90))
        self.assertFalse(np.array_equal(first, second))

    def test_default_misregistration_is_active(self):
        frame = make_frame()
        default = apply_print(frame, mode="riso", inks=INKS)
        aligned = apply_print(frame, mode="riso", inks=INKS, misregistration=0.0)
        self.assertFalse(np.array_equal(default, aligned))


class GrainAndBoilTests(unittest.TestCase):
    def test_grain_is_deterministic_and_seeded(self):
        frame = make_frame()
        first = apply_print(frame, mode="halftone", grain=0.5, seed=4)
        again = apply_print(frame, mode="halftone", grain=0.5, seed=4)
        other = apply_print(frame, mode="halftone", grain=0.5, seed=5)
        np.testing.assert_array_equal(first, again)
        self.assertFalse(np.array_equal(first, other))

    def test_grain_changes_paper(self):
        frame = make_frame()
        smooth = apply_print(frame, mode="halftone", grain=0.0)
        grainy = apply_print(frame, mode="halftone", grain=0.6)
        self.assertFalse(np.array_equal(smooth, grainy))

    def test_boil_zero_is_static(self):
        frame = make_frame()
        kwargs = dict(mode="halftone", grain=0.4, boil=0, frame_count=30, fps=30)
        first = apply_print(frame, frame_index=0, **kwargs)
        later = apply_print(frame, frame_index=17, **kwargs)
        np.testing.assert_array_equal(first, later)

    def test_boil_changes_on_integer_period(self):
        frame = make_frame()
        # 15 boils/s at 30 fps gives a 2-frame period, which divides 30 frames.
        kwargs = dict(mode="halftone", boil=15, frame_count=30, fps=30)
        first = apply_print(frame, frame_index=0, **kwargs)
        same_state = apply_print(frame, frame_index=1, **kwargs)
        next_state = apply_print(frame, frame_index=2, **kwargs)
        np.testing.assert_array_equal(first, same_state)
        self.assertFalse(np.array_equal(first, next_state))

    def test_boil_visibly_changes_even_without_grain(self):
        frame = make_frame()
        kwargs = dict(mode="xerox", grain=0.0, boil=15, frame_count=30, fps=30)
        first = apply_print(frame, frame_index=0, **kwargs)
        next_state = apply_print(frame, frame_index=2, **kwargs)
        self.assertFalse(np.array_equal(first, next_state))


class TextmodeTests(unittest.TestCase):
    def test_off_is_identity(self):
        frame = make_frame()
        self.assertIs(apply_textmode(frame), frame)

    def test_grids(self):
        self.assertEqual(textmode_grid("teletext", 80, 1080, 1920), (50, 160, 150))
        self.assertEqual(textmode_grid("led", 64, 1080, 1920), (114, 64, 114))
        self.assertEqual(textmode_grid("led", 80, 1080, 1920), (142, 80, 142))

    def test_palettes_are_eight_or_fewer(self):
        self.assertEqual(len(textmode_palette("teletext")), 8)
        for name in TEXTMODE_PALETTES[1:]:
            with self.subTest(name=name):
                self.assertLessEqual(len(textmode_palette(name)), 8)
        self.assertEqual(resolve_textmode_palette("teletext", "auto"), "teletext")
        self.assertEqual(resolve_textmode_palette("led", "auto"), "amber")

    def test_teletext_and_led_are_deterministic_and_differ(self):
        frame = make_frame()
        teletext = apply_textmode(frame, mode="teletext", cols=80)
        led = apply_textmode(frame, mode="led", cols=64, palette="amber")
        for name, first, kwargs in (
            ("teletext", teletext, dict(mode="teletext", cols=80)),
            ("led", led, dict(mode="led", cols=64, palette="amber")),
        ):
            with self.subTest(name=name):
                again = apply_textmode(frame, **kwargs)
                np.testing.assert_array_equal(first, again)
                self.assertEqual(first.shape, frame.shape)
                self.assertEqual(first.dtype, np.uint8)
                self.assertFalse(np.array_equal(first, frame))
                colours = np.unique(first.reshape(-1, 3), axis=0)
                self.assertLessEqual(len(colours), 8)
        self.assertFalse(np.array_equal(teletext, led))

    def test_teletext_blue_tones_are_palette_only(self):
        frame = make_frame()
        out = apply_textmode(frame, mode="teletext", cols=80)
        palette = {tuple(np.round(colour * 255.0).astype(np.uint8))
                   for colour in textmode_palette("teletext")}
        colours = {tuple(colour) for colour in np.unique(out.reshape(-1, 3), axis=0)}
        self.assertTrue(colours <= palette)

    def test_teletext_rejects_40_columns(self):
        with self.assertRaisesRegex(StudioError, "at least 80"):
            apply_textmode(make_frame(), mode="teletext", cols=40)
        with self.assertRaises(StudioError):
            textmode_grid("teletext", 40, 1080, 1920)

    def test_invalid_mode_and_palette(self):
        with self.assertRaises(StudioError):
            apply_textmode(make_frame(), mode="scope")
        with self.assertRaises(StudioError):
            apply_textmode(make_frame(), mode="teletext", palette="neon")


class SignalTests(unittest.TestCase):
    def test_every_mode_changes_and_is_deterministic(self):
        frame = make_frame()
        for mode in SIGNAL_MODES[1:]:
            with self.subTest(mode=mode):
                first = apply_signal(frame, mode=mode, seed=7, frame_index=3, frame_count=30)
                second = apply_signal(frame, mode=mode, seed=7, frame_index=3, frame_count=30)
                self.assertEqual(first.dtype, np.uint8)
                self.assertEqual(first.shape, frame.shape)
                np.testing.assert_array_equal(first, second)
                self.assertFalse(np.array_equal(first, frame))

    def test_scanlines_darken_rows(self):
        frame = make_frame()
        out = apply_signal(frame, mode="scanlines", strength=1.0)
        self.assertLess(int(out[0].sum()), int(frame[0].sum()))
        self.assertTrue(np.array_equal(out[1], frame[1]))

    def test_phosphor_is_green_dominant(self):
        frame = make_frame()
        out = apply_signal(frame, mode="phosphor", strength=1.0)
        means = out.reshape(-1, 3).mean(axis=0)
        self.assertGreater(means[1], means[0])
        self.assertGreater(means[1], means[2])

    def test_vhs_band_moves_with_frame_index(self):
        frame = make_frame()
        first = apply_signal(frame, mode="vhs", frame_index=0, frame_count=30)
        later = apply_signal(frame, mode="vhs", frame_index=15, frame_count=30)
        self.assertFalse(np.array_equal(first, later))


class InvalidTests(unittest.TestCase):
    def setUp(self):
        self.frame = make_frame()

    def test_invalid_print_mode(self):
        with self.assertRaises(StudioError):
            apply_print(self.frame, mode="newsprint")

    def test_invalid_signal_mode(self):
        with self.assertRaises(StudioError):
            apply_signal(self.frame, mode="glitch")

    def test_invalid_ink_counts(self):
        for inks in ((), ((0, 0, 0),) * 4, ((0, 0, 0),) * 2 + ((0, 0),)):
            with self.subTest(inks=inks):
                with self.assertRaises(StudioError):
                    apply_print(self.frame, mode="riso", inks=inks)

    def test_invalid_screen_period(self):
        for period in (0, 0.0, -8.0, float("nan"), float("inf")):
            with self.subTest(period=period):
                with self.assertRaises(StudioError):
                    apply_print(self.frame, mode="halftone", screen_period=period)

    def test_invalid_angles(self):
        with self.assertRaises(StudioError):
            apply_print(self.frame, mode="riso", screen_angles=())
        with self.assertRaises(StudioError):
            apply_print(self.frame, mode="riso", screen_angles=(15, 75, 0, 45))

    def test_invalid_grain_and_boil(self):
        with self.assertRaises(StudioError):
            apply_print(self.frame, mode="halftone", grain=1.5)
        with self.assertRaises(StudioError):
            apply_print(self.frame, mode="halftone", boil=-1)
        with self.assertRaises(StudioError):
            apply_print(self.frame, mode="halftone", boil=1.5)

    def test_invalid_contour_and_gold_ranges(self):
        with self.assertRaises(StudioError):
            apply_print(self.frame, mode="flat", edges=1.5)
        with self.assertRaises(StudioError):
            apply_print(self.frame, mode="flat", double_line=-1.0)
        with self.assertRaises(StudioError):
            apply_print(self.frame, mode="flat", double_line=5.0)
        with self.assertRaises(StudioError):
            apply_print(self.frame, mode="flat", gold_leaf=-0.1)
        with self.assertRaises(StudioError):
            apply_print(self.frame, mode="flat", gold_leaf=1.1)

    def test_invalid_signal_strength(self):
        with self.assertRaises(StudioError):
            apply_signal(self.frame, mode="scanlines", strength=-0.5)

    def test_non_uint8_frame_rejected(self):
        with self.assertRaises(StudioError):
            apply_print(self.frame.astype(np.float32), mode="halftone")

    def test_wrong_shape_rejected(self):
        with self.assertRaises(StudioError):
            apply_signal(np.zeros((H, W), dtype=np.uint8), mode="scanlines")


if __name__ == "__main__":
    unittest.main()
