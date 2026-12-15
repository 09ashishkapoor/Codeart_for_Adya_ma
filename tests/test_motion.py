"""Unit tests for deterministic motion accents."""

from __future__ import annotations

import unittest

import numpy as np

from motion import ACCENTS, apply_accent
from studio_common import StudioError

HEIGHT, WIDTH = 48, 36
MID = 0.5


def _frame(seed: int = 11) -> np.ndarray:
    return np.random.default_rng(seed).integers(
        0, 256, size=(HEIGHT, WIDTH, 3), dtype=np.uint8
    )


class AccentSurfaceTests(unittest.TestCase):
    def test_accent_names(self):
        self.assertEqual(
            ACCENTS,
            (
                "off",
                "beam-sweep",
                "ember-burst",
                "decrypt",
                "burn",
                "drift",
                "scan",
                "pulse",
            ),
        )

    def test_off_is_exact_identity(self):
        frame = _frame()
        for progress in (0.0, 0.25, MID, 1.0):
            with self.subTest(progress=progress):
                self.assertIs(apply_accent(frame, "off", progress=progress), frame)

    def test_output_shape_and_dtype(self):
        frame = _frame()
        for accent in ACCENTS[1:]:
            with self.subTest(accent=accent):
                result = apply_accent(
                    frame, accent, progress=0.37, seed=3, one_shot=False
                )
                self.assertEqual(result.shape, frame.shape)
                self.assertEqual(result.dtype, np.uint8)

    def test_every_accent_changes_mid_progress(self):
        frame = _frame()
        for accent in ACCENTS[1:]:
            with self.subTest(accent=accent):
                result = apply_accent(
                    frame, accent, progress=MID, seed=5, one_shot=False
                )
                self.assertFalse(np.array_equal(result, frame))

    def test_invalid_accent_raises(self):
        frame = _frame()
        for accent in ("spin", "", "Beam-Sweep", None):
            with self.subTest(accent=accent):
                with self.assertRaises(StudioError):
                    apply_accent(frame, accent)

    def test_zero_strength_is_identity(self):
        frame = _frame()
        for accent in ACCENTS[1:]:
            with self.subTest(accent=accent):
                result = apply_accent(frame, accent, progress=0.4, strength=0.0)
                self.assertTrue(np.array_equal(result, frame))


class DeterminismTests(unittest.TestCase):
    def test_repeated_calls_match(self):
        frame = _frame()
        for accent in ACCENTS[1:]:
            with self.subTest(accent=accent):
                first = apply_accent(
                    frame, accent, progress=0.37, seed=9, one_shot=False
                )
                second = apply_accent(
                    frame, accent, progress=0.37, seed=9, one_shot=False
                )
                self.assertTrue(np.array_equal(first, second))

    def test_seed_changes_random_accents(self):
        frame = _frame()
        for accent in ("ember-burst", "decrypt", "burn"):
            with self.subTest(accent=accent):
                first = apply_accent(frame, accent, progress=0.4, seed=1)
                second = apply_accent(frame, accent, progress=0.4, seed=2)
                self.assertFalse(np.array_equal(first, second))


class LoopSafetyTests(unittest.TestCase):
    def test_ambient_endpoints_are_identical(self):
        frame = _frame()
        for accent in ACCENTS[1:]:
            for seed in (0, 7, 123):
                with self.subTest(accent=accent, seed=seed):
                    start = apply_accent(
                        frame, accent, progress=0.0, seed=seed, one_shot=False
                    )
                    end = apply_accent(
                        frame, accent, progress=1.0, seed=seed, one_shot=False
                    )
                    self.assertTrue(np.array_equal(start, end))

    def test_one_shot_is_empty_at_both_ends(self):
        frame = _frame()
        for accent in ACCENTS[1:]:
            for progress in (0.0, 1.0):
                with self.subTest(accent=accent, progress=progress):
                    result = apply_accent(
                        frame, accent, progress=progress, seed=4, one_shot=True
                    )
                    self.assertIs(result, frame)

    def test_one_shot_changes_in_the_middle(self):
        frame = _frame()
        for accent in ACCENTS[1:]:
            with self.subTest(accent=accent):
                result = apply_accent(
                    frame, accent, progress=MID, seed=4, one_shot=True
                )
                self.assertFalse(np.array_equal(result, frame))


class DecryptTests(unittest.TestCase):
    def test_noise_is_strongest_at_low_progress(self):
        frame = _frame()
        low = apply_accent(frame, "decrypt", progress=0.02, seed=2)
        middle = apply_accent(frame, "decrypt", progress=MID, seed=2)
        low_diff = np.abs(low.astype(np.int16) - frame.astype(np.int16)).mean()
        middle_diff = np.abs(
            middle.astype(np.int16) - frame.astype(np.int16)
        ).mean()
        self.assertGreater(low_diff, middle_diff)


if __name__ == "__main__":
    unittest.main()
