"""Tests for the pure pre-flight QA helpers in :mod:`qa`."""

from __future__ import annotations

import unittest

import numpy as np

import qa


FONT = "test-font.ttf"


def synthetic_subject(height=160, width=120):
    """Deterministic dark background with a bright, centred subject."""

    yy, xx = np.mgrid[0:height, 0:width]
    frame = np.empty((height, width, 3), dtype=np.uint8)
    frame[..., 0] = 10
    frame[..., 1] = 12
    frame[..., 2] = 22
    subject = (((xx - width * 0.5) / (width * 0.27)) ** 2
               + ((yy - height * 0.48) / (height * 0.27)) ** 2) <= 1.0
    frame[subject] = (215, 175, 130)
    return frame


def blank_warnings(warnings):
    return [w for w in warnings if "blank" in w or "contrast" in w]


class AnalyzeFrameTests(unittest.TestCase):
    def test_black_frame_is_blank(self):
        metrics = qa.analyze_frame(np.zeros((80, 60, 3), dtype=np.uint8))
        self.assertAlmostEqual(metrics["mean"], 0.0)
        self.assertAlmostEqual(metrics["contrast"], 0.0)
        self.assertAlmostEqual(metrics["black_fraction"], 1.0)
        self.assertAlmostEqual(metrics["safe_area_brightness"], 0.0)
        self.assertEqual(metrics["width"], 60)
        self.assertEqual(metrics["height"], 80)

        warnings = qa.collect_warnings(metrics=metrics, font=FONT)
        self.assertTrue(blank_warnings(warnings), warnings)

    def test_uniform_gray_is_low_contrast(self):
        metrics = qa.analyze_frame(np.full((60, 60, 3), 128, dtype=np.uint8))
        self.assertLess(metrics["contrast"], 0.01)
        warnings = qa.collect_warnings(metrics=metrics, font=FONT)
        self.assertTrue(any("contrast" in w for w in warnings), warnings)
        self.assertFalse(any("blank" in w for w in warnings), warnings)

    def test_subject_frame_has_no_blank_warning(self):
        frame = synthetic_subject()
        metrics = qa.analyze_frame(frame)
        self.assertGreater(metrics["mean"], 0.05)
        self.assertGreater(metrics["contrast"], 0.05)
        self.assertLess(metrics["black_fraction"], 0.9)
        self.assertGreater(metrics["safe_area_brightness"], 0.05)
        self.assertEqual(qa.collect_warnings(metrics=metrics, font=FONT), [])

    def test_grayscale_and_float_frames(self):
        gray = np.full((40, 40), 200, dtype=np.uint8)
        metrics = qa.analyze_frame(gray)
        self.assertAlmostEqual(metrics["mean"], 200 / 255.0, places=6)

        scaled = np.zeros((40, 40, 3), dtype=np.float32)
        scaled[..., :] = 0.5
        metrics = qa.analyze_frame(scaled)
        self.assertAlmostEqual(metrics["mean"], 0.5, places=6)

    def test_rejects_bad_shape(self):
        with self.assertRaises(ValueError):
            qa.analyze_frame(np.zeros((0, 10, 3), dtype=np.uint8))
        with self.assertRaises(ValueError):
            qa.analyze_frame(np.zeros((10, 10, 2), dtype=np.uint8))
        with self.assertRaises(ValueError):
            qa.analyze_frame(np.zeros((10, 10, 1, 1), dtype=np.uint8))

    def test_analysis_is_deterministic(self):
        frame = synthetic_subject()
        self.assertEqual(qa.analyze_frame(frame), qa.analyze_frame(frame))


class CollectWarningsTests(unittest.TestCase):
    def test_missing_font_warns(self):
        frame = synthetic_subject()
        metrics = qa.analyze_frame(frame)
        warnings = qa.collect_warnings(metrics=metrics, font=None)
        self.assertTrue(any("font" in w for w in warnings), warnings)
        provided = qa.collect_warnings(metrics=metrics, font=FONT)
        self.assertFalse(any("font" in w for w in provided), provided)

    def test_out_of_safe_area_normalized_bounds_warn(self):
        low = qa.collect_warnings(font=FONT, placement={"top": 0.02, "bottom": 0.2})
        self.assertTrue(any("safe area" in w for w in low), low)

        overflow = qa.collect_warnings(font=FONT,
                                       placement={"top": 0.3, "bottom": 0.95})
        self.assertTrue(any("safe area" in w for w in overflow), overflow)

        inside = qa.collect_warnings(font=FONT,
                                     placement={"top": 0.2, "bottom": 0.7})
        self.assertEqual(inside, [])

    def test_out_of_safe_area_pixel_placement_warns(self):
        placement = {
            "y": 10,
            "height": 100,
            "safe_area": True,
            "safe_top": 150,
            "safe_bottom": 800,
            "safe_rect": [0, 150, 1080, 800],
        }
        warnings = qa.collect_warnings(font=FONT, placement=placement)
        self.assertTrue(any("safe area" in w for w in warnings), warnings)

        placement["y"] = 200
        placement["height"] = 500
        self.assertEqual(qa.collect_warnings(font=FONT, placement=placement), [])

    def test_subject_inside_full_canvas_is_not_warned(self):
        placement = {
            "y": 5,
            "height": 90,
            "safe_area": False,
            "safe_top": 0,
            "safe_bottom": 100,
            "safe_rect": [0, 0, 100, 100],
        }
        self.assertEqual(qa.collect_warnings(font=FONT, placement=placement), [])

    def test_depth_model_preset_warns(self):
        requires = {
            "version": 2,
            "requires": {"fonts": [], "depth_model": True},
            "look": {"depth": "off"},
        }
        warnings = qa.collect_warnings(font=FONT, preset=requires)
        self.assertTrue(any("depth" in w and "model" in w for w in warnings), warnings)

        look_driven = {
            "version": 2,
            "requires": {"fonts": [], "depth_model": False},
            "look": {"depth": "smooth", "depth_model": ""},
        }
        warnings = qa.collect_warnings(font=FONT, preset=look_driven)
        self.assertTrue(any("depth" in w for w in warnings), warnings)

        flat = {
            "version": 2,
            "requires": {"fonts": [], "depth_model": False},
            "look": {"depth": "off", "depth_model": ""},
        }
        self.assertEqual(qa.collect_warnings(font=FONT, preset=flat), [])

    def test_hash_mismatch_warns(self):
        mismatch = {"sha256": "a" * 64, "expected_sha256": "b" * 64}
        warnings = qa.collect_warnings(font=FONT, preset=mismatch)
        self.assertTrue(any("hash" in w for w in warnings), warnings)

        match = {"sha256": "A" * 64, "expected_sha256": "a" * 64}
        self.assertEqual(qa.collect_warnings(font=FONT, preset=match), [])

    def test_draft_flag_notes_scaled_preview(self):
        warnings = qa.collect_warnings(font=FONT, draft=True)
        self.assertTrue(any("draft" in w for w in warnings), warnings)


class DraftDimensionsTests(unittest.TestCase):
    def test_1080x1920_scales_to_360x640(self):
        self.assertEqual(qa.draft_dimensions(1080, 1920), (360, 640))

    def test_dimensions_are_always_even(self):
        for width, height, scale in ((1081, 1921, 1), (99, 101, 3),
                                     (7, 9, 2), (1080, 1920, 4)):
            draft = qa.draft_dimensions(width, height, scale)
            self.assertEqual(draft[0] % 2, 0)
            self.assertEqual(draft[1] % 2, 0)
            self.assertGreaterEqual(min(draft), 2)

    def test_invalid_scale_or_size_rejected(self):
        for scale in (0, -1, float("nan"), float("inf"), "3", True):
            with self.assertRaises(ValueError):
                qa.draft_dimensions(1080, 1920, scale)
        for width, height in ((0, 1920), (1080, -1), (1080.5, 1920), (True, 1920)):
            with self.assertRaises(ValueError):
                qa.draft_dimensions(width, height)
        with self.assertRaises(ValueError):
            qa.draft_dimensions(1080, 1920, scale=10000)


class ManifestSummaryTests(unittest.TestCase):
    def test_empty_manifest(self):
        self.assertEqual(
            qa.manifest_summary([]),
            {"total": 0, "ok": 0, "failed": 0, "skipped": 0},
        )
        self.assertEqual(
            qa.manifest_summary(None),
            {"total": 0, "ok": 0, "failed": 0, "skipped": 0},
        )

    def test_mixed_records(self):
        records = [
            {"status": "ok", "cover": "auto"},
            {"status": "ok", "cover": "off"},
            {"status": "failed"},
            {"status": "skipped"},
            {"status": "cancelled"},
        ]
        summary = qa.manifest_summary(records)
        self.assertEqual(summary["total"], 5)
        self.assertEqual(summary["ok"], 2)
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["skipped"], 1)
        self.assertEqual(summary["cancelled"], 1)
        self.assertEqual(summary["covers"], 1)

    def test_no_cover_info_omits_covers(self):
        summary = qa.manifest_summary([{"status": "ok"}, {"status": "failed"}])
        self.assertNotIn("covers", summary)
        self.assertEqual(summary, {"total": 2, "ok": 1, "failed": 1, "skipped": 0})

    def test_unknown_status_and_non_mapping_records(self):
        summary = qa.manifest_summary([
            {"status": "ok"},
            {"status": "weird"},
            "not-a-record",
        ])
        self.assertEqual(summary, {"total": 3, "ok": 1, "failed": 0, "skipped": 0})

    def test_summary_is_deterministic(self):
        records = [{"status": "ok"}, {"status": "failed"}]
        self.assertEqual(qa.manifest_summary(records), qa.manifest_summary(records))


if __name__ == "__main__":
    unittest.main()
