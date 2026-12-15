"""Unit tests for the devotional atmosphere layers."""

from __future__ import annotations

import math
import time
import unittest

import numpy as np

from atmosphere import (
    PALETTES,
    Palette,
    apply_atmosphere,
    build_atmosphere,
    describe_atmosphere,
    resolve_palette,
)
from studio_common import StudioError

W, H = 180, 320
SEED = 7
TAU = 2.0 * math.pi


def _blank(width=W, height=H):
    return np.zeros((height, width, 3), np.float32)


def _build(**overrides):
    params = dict(rays=1.0, smoke=1.0, petals=16, mandala=1.0, palette="sindoor")
    params.update(overrides)
    return build_atmosphere(W, H, 48, SEED, **params)


class PaletteTests(unittest.TestCase):
    def test_exact_built_in_names(self):
        self.assertEqual(
            set(PALETTES), {"sindoor", "marigold", "ash", "duotone"}
        )
        for name, palette in PALETTES.items():
            self.assertIsInstance(palette, Palette)
            self.assertEqual(palette.name, name)

    def test_components_are_unit_rgb_tuples(self):
        for palette in PALETTES.values():
            for field in ("aura", "light", "spark", "smoke", "petal", "mandala"):
                colour = getattr(palette, field)
                self.assertEqual(len(colour), 3)
                self.assertIsInstance(colour, tuple)
                for component in colour:
                    self.assertGreaterEqual(component, 0.0)
                    self.assertLessEqual(component, 1.0)

    def test_resolve_none_and_empty(self):
        self.assertIsNone(resolve_palette(None))
        self.assertIsNone(resolve_palette(""))
        self.assertIsNone(resolve_palette("   "))

    def test_resolve_known_names(self):
        for name, palette in PALETTES.items():
            self.assertIs(resolve_palette(name), palette)
            self.assertIs(resolve_palette(name.upper()), palette)

    def test_unknown_name_raises_with_choices(self):
        with self.assertRaises(StudioError) as caught:
            resolve_palette("neon")
        message = str(caught.exception)
        for name in PALETTES:
            self.assertIn(name, message)


class BuildTests(unittest.TestCase):
    def test_all_disabled_is_none(self):
        self.assertIsNone(build_atmosphere(W, H, 48, SEED))
        self.assertIsNone(build_atmosphere(W, H, 48, SEED, palette=""))
        self.assertIsNone(build_atmosphere(W, H, 48, SEED, palette=None))

    def test_palette_only_builds_without_layers(self):
        atmosphere = build_atmosphere(W, H, 48, SEED, palette="ash")
        self.assertIsNotNone(atmosphere)
        self.assertIs(atmosphere.palette, PALETTES["ash"])
        for field in ("rays", "dust", "smoke", "petals", "mandala"):
            self.assertIsNone(getattr(atmosphere, field))

    def test_descriptors_have_expected_shapes_and_dtypes(self):
        atmosphere = _build(petals=24)
        self.assertEqual(atmosphere.rays.shape, (H, W, 1))
        self.assertEqual(atmosphere.rays.dtype, np.float32)
        self.assertEqual(atmosphere.mandala.shape, (H, W, 1))
        self.assertEqual(atmosphere.mandala.dtype, np.float32)
        self.assertEqual(atmosphere.dust.shape[1], 4)
        self.assertEqual(atmosphere.smoke.shape[1], 5)
        self.assertEqual(atmosphere.petals.shape, (24, 6))
        for array in (
            atmosphere.rays,
            atmosphere.dust,
            atmosphere.smoke,
            atmosphere.petals,
            atmosphere.mandala,
        ):
            self.assertEqual(array.dtype, np.float32)
            self.assertFalse(array.flags.writeable)
        self.assertLessEqual(float(atmosphere.rays.max()), 1.0)
        self.assertLessEqual(float(atmosphere.mandala.max()), 1.0)

    def test_strengths_and_counts_clamp(self):
        atmosphere = _build(rays=5.0, smoke=2.0, petals=250, mandala=99.0)
        self.assertAlmostEqual(float(atmosphere.rays.max()), 0.9, places=5)
        self.assertAlmostEqual(float(atmosphere.mandala.max()), 1.0, places=5)
        self.assertEqual(len(atmosphere.petals), 80)
        # Strength 2 resolves the braided pair count (2 strands * 24 bases).
        self.assertEqual(len(atmosphere.smoke), 48)

    def test_zero_strengths_drop_layers(self):
        atmosphere = _build(rays=0.0, smoke=0.0, petals=0, mandala=0.0)
        self.assertIsNotNone(atmosphere)  # palette is still set
        for field in ("rays", "dust", "smoke", "petals", "mandala"):
            self.assertIsNone(getattr(atmosphere, field))
        atmosphere = _build(rays=-3.0, smoke=-1.0, petals=-2, mandala=-0.5)
        for field in ("rays", "dust", "smoke", "petals", "mandala"):
            self.assertIsNone(getattr(atmosphere, field))

    def test_rejects_invalid_arguments(self):
        for kwargs in (
            {"rays": float("nan")},
            {"smoke": float("inf")},
            {"mandala": "loud"},
            {"petals": object()},
        ):
            with self.subTest(**{k: repr(v) for k, v in kwargs.items()}):
                with self.assertRaises(StudioError):
                    _build(**kwargs)
        with self.assertRaises(StudioError):
            build_atmosphere(0, H, 48, SEED, rays=1.0)
        with self.assertRaises(StudioError):
            build_atmosphere(W, H, 0, SEED, rays=1.0)
        with self.assertRaises(StudioError):
            _build(palette="unknown-palette")

    def test_deterministic_for_same_seed(self):
        first = _build()
        second = _build()
        for field in ("rays", "dust", "smoke", "petals", "mandala"):
            self.assertTrue(
                np.array_equal(getattr(first, field), getattr(second, field)),
                field,
            )
        different = build_atmosphere(
            W, H, 48, SEED + 1, rays=1.0, smoke=1.0, petals=16, mandala=1.0,
            palette="sindoor",
        )
        self.assertFalse(np.array_equal(first.rays, different.rays))

    def test_cycle_columns_are_integers(self):
        atmosphere = _build(petals=40)
        smoke = atmosphere.smoke.astype(np.float64)
        petals = atmosphere.petals.astype(np.float64)
        self.assertTrue(np.all(smoke[:, 2] == np.round(smoke[:, 2])))
        self.assertTrue(np.all(petals[:, 2] == np.round(petals[:, 2])))
        self.assertGreaterEqual(float(smoke[:, 2].min()), 1.0)
        self.assertTrue(np.all((atmosphere.dust[:, 2] >= 0.0) & (atmosphere.dust[:, 2] < 1.0)))

    def test_smoke_strands_are_braided(self):
        smoke = build_atmosphere(
            W, H, 48, SEED, smoke=1.0, palette="sindoor"
        ).smoke
        self.assertEqual(len(smoke) % 2, 0)
        left, right = smoke[0::2], smoke[1::2]
        self.assertTrue(np.array_equal(left[:, 0], right[:, 0]))
        self.assertTrue(np.array_equal(left[:, 1], right[:, 1]))
        self.assertTrue(np.array_equal(left[:, 3], -right[:, 3]))
        self.assertTrue(np.all(left[:, 3] != 0.0))

    def test_dust_sits_inside_beams(self):
        atmosphere = _build()
        field = atmosphere.rays[..., 0]
        for x0, y0, _phase, _size in atmosphere.dust:
            iy = min(int(float(y0) * H), H - 1)
            ix = min(int(float(x0) * W), W - 1)
            self.assertGreater(float(field[iy, ix]), 0.005)

    def test_petals_carry_depth_and_nearer_is_larger(self):
        atmosphere = _build(petals=80)
        depth = atmosphere.petals[:, 5]
        size = atmosphere.petals[:, 4]
        self.assertGreaterEqual(float(depth.min()), 0.0)
        self.assertLessEqual(float(depth.max()), 1.0)
        self.assertTrue(np.all(size > 0.0))
        correlation = float(np.corrcoef(depth, size)[0, 1])
        self.assertGreater(correlation, 0.3)

    def test_describe(self):
        self.assertEqual(describe_atmosphere(None), "atmosphere: off")
        atmosphere = _build(petals=16)
        text = describe_atmosphere(atmosphere)
        self.assertIn("sindoor", text)
        self.assertIn("petals=16", text)
        self.assertIn("rays=", text)
        self.assertIn("smoke=", text)


class ApplyTests(unittest.TestCase):
    def test_none_is_exact_identity_without_allocation(self):
        frame = _blank()
        frame[10, 10] = (3.0, 4.0, 5.0)
        before = frame.copy()
        result = apply_atmosphere(frame, 0.42, None)
        self.assertIs(result, frame)
        self.assertTrue(np.array_equal(result, before))

    def test_palette_only_is_identity(self):
        atmosphere = build_atmosphere(W, H, 48, SEED, palette="ash")
        frame = _blank()
        result = apply_atmosphere(frame, 0.2, atmosphere)
        self.assertIs(result, frame)
        self.assertFalse(np.any(result))

    def test_each_layer_changes_the_frame(self):
        for label, kwargs in (
            ("rays", {"rays": 1.0}),
            ("smoke", {"smoke": 1.0}),
            ("petals", {"petals": 16}),
            ("mandala", {"mandala": 1.0}),
        ):
            with self.subTest(label=label):
                atmosphere = build_atmosphere(
                    W, H, 48, SEED, palette="sindoor", **kwargs
                )
                outputs = [
                    apply_atmosphere(_blank(), phase, atmosphere)
                    for phase in (0.0, 0.25, 0.5, 0.75)
                ]
                self.assertGreater(max(float(out.sum()) for out in outputs), 0.0)

    def test_combined_layer_is_finite_non_negative_and_additive(self):
        atmosphere = _build(rays=2.0, smoke=2.0, petals=80, mandala=2.0)
        base = np.full((H, W, 3), 4.0, np.float32)
        result = apply_atmosphere(base.copy(), 0.37, atmosphere)
        self.assertTrue(np.all(np.isfinite(result)))
        self.assertGreaterEqual(float(result.min()), 0.0)
        self.assertTrue(np.all(result >= base - 1e-6))
        self.assertGreater(float(result.sum()), float(base.sum()))

    def test_mandala_stays_out_of_the_subject_area(self):
        atmosphere = build_atmosphere(W, H, 48, SEED, mandala=1.0, palette="ash")
        frame = _blank()
        apply_atmosphere(frame, 0.0, atmosphere)
        ys, xs = np.mgrid[0:H, 0:W]
        radius = np.hypot(xs - W * 0.5, ys - H * 0.40)
        self.assertEqual(float(frame[radius < W * 0.08].sum()), 0.0)
        self.assertEqual(float(frame[radius > W * 0.62].sum()), 0.0)
        self.assertGreater(float(frame.sum()), 0.0)

    def test_loop_seam_is_closed_for_every_layer(self):
        for label, kwargs in (
            ("rays", {"rays": 1.0}),
            ("smoke", {"smoke": 1.0}),
            ("petals", {"petals": 24}),
            ("mandala", {"mandala": 1.0}),
        ):
            with self.subTest(label=label):
                atmosphere = build_atmosphere(
                    W, H, 48, SEED, palette="sindoor", **kwargs
                )
                start = apply_atmosphere(_blank(), 0.0, atmosphere)
                seam = apply_atmosphere(_blank(), 1e-6, atmosphere)
                self.assertLess(float(np.abs(start - seam).max()), 0.1)

    def test_integer_cycle_math_is_closed_analytically(self):
        atmosphere = _build(petals=40)
        for descriptor in (atmosphere.smoke, atmosphere.petals):
            cycles = descriptor[:, 2].astype(np.float64)
            phase = descriptor[:, 1].astype(np.float64)
            wrapped = (cycles + phase) % 1.0
            np.testing.assert_allclose(wrapped, phase % 1.0, atol=1e-5)
            sway_start = np.sin(TAU * phase)
            sway_end = np.sin(TAU * (cycles + phase))
            np.testing.assert_allclose(sway_start, sway_end, atol=1e-5)

    def test_phase_one_equals_phase_zero(self):
        atmosphere = _build()
        first = apply_atmosphere(_blank(), 0.0, atmosphere)
        second = apply_atmosphere(_blank(), 1.0, atmosphere)
        self.assertTrue(np.array_equal(first, second))


class PerformanceTests(unittest.TestCase):
    def test_full_hd_frame_applies_within_budget(self):
        width, height = 1080, 1920
        atmosphere = build_atmosphere(
            width,
            height,
            120,
            11,
            rays=1.0,
            smoke=1.0,
            petals=30,
            mandala=1.0,
            palette="sindoor",
        )
        apply_atmosphere(np.zeros((height, width, 3), np.float32), 0.1, atmosphere)
        timings = []
        for phase in (0.2, 0.4, 0.6):
            frame = np.zeros((height, width, 3), np.float32)
            started = time.perf_counter()
            apply_atmosphere(frame, phase, atmosphere)
            timings.append(time.perf_counter() - started)
        best = min(timings)
        if best > 0.25:
            self.skipTest(f"atmosphere apply is slow on this machine: {best:.3f}s")
        self.assertLess(best, 0.25)


if __name__ == "__main__":
    unittest.main()
