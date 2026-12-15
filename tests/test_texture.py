"""Unit tests for the procedural engraving texture layers."""

from __future__ import annotations

import unittest

import numpy as np

from studio_common import StudioError
from texture import (
    TEXTURES,
    bayer_matrix,
    blend,
    blue_noise_field,
    dither_layer,
    duotone,
    hatch_layer,
    render_texture,
    stipple_layer,
)


ROWS, COLS, CW, CH = 6, 8, 7, 12


def flat(value=0.5, rows=ROWS, cols=COLS):
    return np.full((rows, cols), value, dtype=np.float32)


def zeros(rows=ROWS, cols=COLS):
    return np.zeros((rows, cols), dtype=np.float32)


def base_args(**overrides):
    args = dict(rows=ROWS, cols=COLS, cell_w=CW, cell_h=CH)
    args.update(overrides)
    return args


class BayerTests(unittest.TestCase):
    def test_shape_range_and_dtype(self):
        for order in (1, 2, 3, 4):
            with self.subTest(order=order):
                matrix = bayer_matrix(order)
                size = 2 ** order
                self.assertEqual(matrix.shape, (size, size))
                self.assertEqual(matrix.dtype, np.float32)
                self.assertTrue(np.all(np.isfinite(matrix)))
                self.assertGreaterEqual(float(matrix.min()), 0.0)
                self.assertLessEqual(float(matrix.max()), 1.0)

    def test_tile_covers_thresholds_evenly(self):
        matrix = bayer_matrix(4)
        size = matrix.shape[0]
        values = np.sort(matrix.ravel())
        self.assertEqual(np.unique(values).size, size * size)
        spacing = np.diff(values)
        self.assertTrue(np.allclose(spacing, spacing[0], atol=1e-6))
        self.assertAlmostEqual(float(values[0]), 0.5 / size**2, places=6)
        self.assertAlmostEqual(float(values[-1]), 1.0 - 0.5 / size**2, places=6)

        tolerance = 1.0 / size**2
        for level in (0.1, 0.3, 0.5, 0.7, 0.9):
            with self.subTest(level=level):
                fraction = float(np.mean(matrix < level))
                self.assertLessEqual(abs(fraction - level), tolerance)

    def test_rejects_bad_orders(self):
        for order in (0, -1, 9, 2.5, "4", None, True):
            with self.subTest(order=order):
                with self.assertRaises(StudioError):
                    bayer_matrix(order)


class BlueNoiseTests(unittest.TestCase):
    def test_shape_range_and_dtype(self):
        field = blue_noise_field((17, 23))
        self.assertEqual(field.shape, (17, 23))
        self.assertEqual(field.dtype, np.float32)
        self.assertTrue(np.all(np.isfinite(field)))
        self.assertGreaterEqual(float(field.min()), 0.0)
        self.assertLess(float(field.max()), 1.0)

    def test_deterministic_and_seeded(self):
        first = blue_noise_field((64, 64), seed=3)
        second = blue_noise_field((64, 64), seed=3)
        other = blue_noise_field((64, 64), seed=4)
        shifted = blue_noise_field((64, 64), seed=3 + 2**32)
        self.assertTrue(np.array_equal(first, second))
        self.assertGreater(float(np.mean(np.abs(first - other))), 0.1)
        self.assertFalse(np.array_equal(first, shifted))

    def test_rejects_bad_shapes(self):
        for shape in ((0, 4), (4, 0), (4,), (4, 4, 4), "44", None):
            with self.subTest(shape=shape):
                with self.assertRaises(StudioError):
                    blue_noise_field(shape)


class HatchTests(unittest.TestCase):
    def test_shape_dtype_and_range(self):
        ink = hatch_layer(flat(0.5), zeros(), zeros(), **base_args())
        self.assertEqual(ink.shape, (ROWS * CH, COLS * CW))
        self.assertEqual(ink.dtype, np.float32)
        self.assertTrue(np.all(np.isfinite(ink)))
        self.assertGreaterEqual(float(ink.min()), 0.0)
        self.assertLessEqual(float(ink.max()), 1.0)

    def test_ink_increases_with_luminance_on_flat_gradient(self):
        totals = []
        for level in np.linspace(0.0, 1.0, 11):
            ink = hatch_layer(
                flat(float(level)), zeros(), zeros(), **base_args()
            )
            totals.append(float(ink.sum()))
        differences = np.diff(totals)
        self.assertTrue(np.all(differences >= -1e-4), differences)
        self.assertGreater(totals[-1], totals[0] + 0.25 * ink.size)

    def test_orientation_follows_dominant_gradient(self):
        horizontal = hatch_layer(
            flat(0.3), np.ones((ROWS, COLS), np.float32), zeros(), **base_args()
        )
        vertical = hatch_layer(
            flat(0.3), zeros(), np.ones((ROWS, COLS), np.float32), **base_args()
        )
        diagonal = hatch_layer(
            flat(0.3),
            np.ones((ROWS, COLS), np.float32),
            np.ones((ROWS, COLS), np.float32),
            **base_args(),
        )

        horizontal_down = float(np.mean(np.std(horizontal, axis=0)))
        horizontal_across = float(np.mean(np.std(horizontal, axis=1)))
        self.assertLess(horizontal_down, 1e-5)
        self.assertGreater(horizontal_across, 0.1)

        vertical_across = float(np.mean(np.std(vertical, axis=1)))
        vertical_down = float(np.mean(np.std(vertical, axis=0)))
        self.assertLess(vertical_across, 1e-5)
        self.assertGreater(vertical_down, 0.1)

        self.assertGreater(float(np.mean(np.std(diagonal, axis=0))), 0.05)
        self.assertGreater(float(np.mean(np.std(diagonal, axis=1))), 0.05)

    def test_rejects_bad_inputs(self):
        with self.assertRaises(StudioError):
            hatch_layer(zeros(2, 3), zeros(), zeros(), **base_args())
        with self.assertRaises(StudioError):
            hatch_layer(flat(np.nan), zeros(), zeros(), **base_args())
        with self.assertRaises(StudioError):
            hatch_layer(flat(), zeros(), zeros(), **base_args(spacing=0.0))
        with self.assertRaises(StudioError):
            hatch_layer(flat(), zeros(), zeros(), **base_args(threshold=-1.0))
        with self.assertRaises(StudioError):
            hatch_layer(flat(), zeros(), zeros(), **base_args(rows=0))


class DitherTests(unittest.TestCase):
    def test_shape_dtype_and_binary_output(self):
        ink = dither_layer(flat(0.5), **base_args())
        self.assertEqual(ink.shape, (ROWS * CH, COLS * CW))
        self.assertEqual(ink.dtype, np.float32)
        self.assertTrue(np.all(np.isfinite(ink)))
        self.assertGreaterEqual(float(ink.min()), 0.0)
        self.assertLessEqual(float(ink.max()), 1.0)
        self.assertEqual(set(np.unique(ink).tolist()), {0.0, 1.0})

    def test_more_levels_produce_quantized_values(self):
        ink = dither_layer(flat(0.5), levels=4, **base_args())
        scaled = np.rint(ink * 3.0)
        self.assertTrue(np.allclose(ink * 3.0, scaled, atol=1e-6))

    def test_density_increases_with_luminance(self):
        totals = []
        for level in np.linspace(0.0, 1.0, 11):
            totals.append(float(dither_layer(flat(float(level)), **base_args()).sum()))
        differences = np.diff(totals)
        self.assertTrue(np.all(differences >= 0.0), differences)
        self.assertGreater(totals[-1], totals[3])

    def test_deterministic(self):
        first = dither_layer(flat(0.4), **base_args())
        second = dither_layer(flat(0.4), **base_args())
        self.assertTrue(np.array_equal(first, second))

    def test_rejects_bad_levels(self):
        for levels in (1, 33, 2.5, True):
            with self.subTest(levels=levels):
                with self.assertRaises(StudioError):
                    dither_layer(flat(), levels=levels, **base_args())


class StippleTests(unittest.TestCase):
    def test_shape_dtype_and_range(self):
        ink = stipple_layer(flat(0.5), **base_args())
        self.assertEqual(ink.shape, (ROWS * CH, COLS * CW))
        self.assertEqual(ink.dtype, np.float32)
        self.assertTrue(np.all(np.isfinite(ink)))
        self.assertEqual(set(np.unique(ink).tolist()), {0.0, 1.0})

    def test_density_increases_with_luminance(self):
        totals = []
        for level in np.linspace(0.0, 1.0, 11):
            totals.append(float(stipple_layer(flat(float(level)), **base_args()).sum()))
        differences = np.diff(totals)
        self.assertTrue(np.all(differences >= 0.0), differences)
        self.assertEqual(totals[0], 0.0)
        self.assertEqual(totals[-1], float(np.prod(ink_shape(ROWS, COLS))))

    def test_deterministic_and_seeded(self):
        first = stipple_layer(flat(0.4), seed=7, **base_args())
        second = stipple_layer(flat(0.4), seed=7, **base_args())
        other = stipple_layer(flat(0.4), seed=8, **base_args())
        self.assertTrue(np.array_equal(first, second))
        self.assertFalse(np.array_equal(first, other))

    def test_rejects_bad_seed(self):
        with self.assertRaises(StudioError):
            stipple_layer(flat(), seed=1.5, **base_args())


def ink_shape(rows, cols, cell_w=CW, cell_h=CH):
    return (rows * cell_h, cols * cell_w)


class RenderTextureTests(unittest.TestCase):
    def _fields(self):
        luminance = np.linspace(0.05, 0.95, COLS, dtype=np.float32)
        luminance = np.tile(luminance, (ROWS, 1))
        gx = np.cos(np.linspace(0.0, np.pi, ROWS * COLS, dtype=np.float32))
        gy = np.sin(np.linspace(0.0, np.pi, ROWS * COLS, dtype=np.float32))
        return luminance, gx.reshape(ROWS, COLS), gy.reshape(ROWS, COLS)

    def test_every_mode_returns_canvas_sized_ink(self):
        luminance, gx, gy = self._fields()
        for mode in TEXTURES:
            with self.subTest(mode=mode):
                ink = render_texture(
                    mode, luminance, gx, gy, **base_args()
                )
                self.assertEqual(ink.shape, ink_shape(ROWS, COLS))
                self.assertEqual(ink.dtype, np.float32)
                self.assertTrue(np.all(np.isfinite(ink)))
                self.assertGreaterEqual(float(ink.min()), 0.0)
                self.assertLessEqual(float(ink.max()), 1.0)

    def test_modes_are_deterministic(self):
        luminance, gx, gy = self._fields()
        for mode in TEXTURES:
            with self.subTest(mode=mode):
                first = render_texture(mode, luminance, gx, gy, **base_args())
                second = render_texture(mode, luminance, gx, gy, **base_args())
                self.assertTrue(np.array_equal(first, second))

    def test_ramp_is_quantized_and_ignores_gradients(self):
        luminance, _, _ = self._fields()
        ramp = render_texture("ramp", luminance, None, None, **base_args())
        scaled = ramp * 9.0
        self.assertTrue(np.allclose(scaled, np.rint(scaled), atol=1e-6))
        self.assertGreater(float(ramp.max()), 0.0)

    def test_dither_and_stipple_ignore_gradients(self):
        luminance, gx, gy = self._fields()
        self.assertTrue(
            np.array_equal(
                render_texture("dither", luminance, gx, gy, **base_args()),
                render_texture("dither", luminance, None, None, **base_args()),
            )
        )
        self.assertTrue(
            np.array_equal(
                render_texture("stipple", luminance, gx, gy, **base_args()),
                render_texture("stipple", luminance, None, None, **base_args()),
            )
        )

    def test_glyph_hatch_adds_ink(self):
        luminance, gx, gy = self._fields()
        hatch = render_texture("hatch", luminance, gx, gy, **base_args())
        combined = render_texture("glyph+hatch", luminance, gx, gy, **base_args())
        self.assertGreater(float(combined.sum()), 0.0)
        self.assertLessEqual(float(combined.sum()), float(hatch.sum()) + 1e-4)

    def test_unknown_mode_raises(self):
        for mode in ("engraving", "", None, 123):
            with self.subTest(mode=mode):
                with self.assertRaises(StudioError):
                    render_texture(
                        mode, flat(), zeros(), zeros(), **base_args()
                    )

    def test_gradient_shape_mismatch_raises(self):
        with self.assertRaises(StudioError):
            render_texture(
                "hatch", flat(), zeros(2, 3), zeros(), **base_args()
            )


class DuotoneTests(unittest.TestCase):
    def test_endpoints_and_midpoint(self):
        ink = np.array([[0.0, 0.5, 1.0]], dtype=np.float32)
        image = duotone(ink)
        self.assertEqual(image.shape, (1, 3, 3))
        self.assertEqual(image.dtype, np.float32)
        self.assertTrue(np.all(np.isfinite(image)))
        self.assertTrue(np.allclose(image[0, 0], (0.05, 0.04, 0.04)))
        self.assertTrue(np.allclose(image[0, 2], (1.0, 0.93, 0.80)))
        self.assertTrue(np.allclose(image[0, 1], (0.525, 0.485, 0.42)))

    def test_clips_out_of_range_ink(self):
        image = duotone(np.array([[-4.0, 4.0]], dtype=np.float32))
        self.assertTrue(np.allclose(image[0, 0], (0.05, 0.04, 0.04)))
        self.assertTrue(np.allclose(image[0, 1], (1.0, 0.93, 0.80)))

    def test_custom_palette(self):
        image = duotone(
            np.array([[1.0]], dtype=np.float32),
            dark=(0.0, 0.0, 0.0),
            light=(0.5, 0.25, 0.0),
        )
        self.assertTrue(np.allclose(image[0, 0], (0.5, 0.25, 0.0)))

    def test_rejects_bad_inputs(self):
        with self.assertRaises(StudioError):
            duotone(np.zeros((4,), dtype=np.float32))
        with self.assertRaises(StudioError):
            duotone(np.zeros((2, 2), dtype=np.float32), dark=(1.0, 0.0))
        with self.assertRaises(StudioError):
            duotone(np.full((2, 2), np.nan, dtype=np.float32))


class BlendTests(unittest.TestCase):
    def test_amount_zero_is_identity(self):
        glyph = np.random.default_rng(0).random((12, 9, 3), dtype=np.float32)
        ink = np.linspace(0.0, 1.0, 108, dtype=np.float32).reshape(12, 9)
        original = glyph.copy()
        output = blend(glyph, ink, 0.0)
        self.assertTrue(np.array_equal(output, original))
        self.assertTrue(np.array_equal(glyph, original))

    def test_ink_one_lifts_to_white_and_ink_zero_preserves(self):
        glyph = np.full((4, 4, 3), 0.2, dtype=np.float32)
        ink = np.zeros((4, 4), dtype=np.float32)
        ink[:, 2:] = 1.0
        output = blend(glyph, ink, 1.0)
        self.assertTrue(np.allclose(output[:, :2], glyph[:, :2]))
        self.assertTrue(np.allclose(output[:, 2:], 1.0))
        self.assertTrue(np.all(output >= glyph - 1e-6))
        self.assertLessEqual(float(output.max()), 1.0)

    def test_amount_is_clipped(self):
        glyph = np.full((3, 5, 3), 0.3, dtype=np.float32)
        ink = np.full((3, 5), 1.0, dtype=np.float32)
        self.assertTrue(np.array_equal(blend(glyph, ink, 2.0), blend(glyph, ink, 1.0)))
        self.assertTrue(np.array_equal(blend(glyph, ink, -1.0), glyph))

    def test_rejects_bad_shapes(self):
        with self.assertRaises(StudioError):
            blend(np.zeros((4, 4), dtype=np.float32), np.zeros((4, 4), np.float32), 1.0)
        with self.assertRaises(StudioError):
            blend(np.zeros((4, 4, 3), np.float32), np.zeros((3, 4), np.float32), 1.0)
        with self.assertRaises(StudioError):
            blend(np.zeros((4, 4, 3), np.float32), np.zeros((4, 4), np.float32), np.nan)
        with self.assertRaises(StudioError):
            blend(
                np.full((4, 4, 3), np.nan, np.float32),
                np.zeros((4, 4), np.float32),
                1.0,
            )
        with self.assertRaises(StudioError):
            blend(
                np.zeros((4, 4, 3), np.float32),
                np.full((4, 4), np.nan, np.float32),
                1.0,
            )


class ModuleIsolationTests(unittest.TestCase):
    def test_exports(self):
        self.assertEqual(
            TEXTURES, ("ramp", "hatch", "dither", "stipple", "glyph+hatch")
        )


if __name__ == "__main__":
    unittest.main()
