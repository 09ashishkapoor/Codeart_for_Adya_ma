"""Synthetic tests for depth parallax, depth of field, and optional inference.

No model file, ONNX Runtime install, or network access is required: inference
tests use a fake ``onnxruntime`` module and confirm preprocessing/output shapes.
"""

from __future__ import annotations

import dataclasses
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

import ascii_reel as reel
import depth
from studio_common import StudioError

WIDTH, HEIGHT = 64, 96
GRID = types.SimpleNamespace(cols=12, rows=16)


def synthetic_canvas(width: int = WIDTH, height: int = HEIGHT) -> Image.Image:
    """Smooth, edge-free RGB gradient so interpolation differences stay tiny."""
    xs = np.linspace(0.0, 1.0, width, dtype=np.float32)
    ys = np.linspace(0.0, 1.0, height, dtype=np.float32)
    red = np.repeat(xs[None, :], height, axis=0)
    green = np.repeat(ys[:, None], width, axis=1)
    blue = 0.5 * (red + green)
    rgb = np.stack([red, green, blue], axis=-1)
    return Image.fromarray(np.round(rgb * 255.0).astype(np.uint8), "RGB")


def flat_depth(value: float = 0.0) -> np.ndarray:
    return np.full((HEIGHT, WIDTH), value, dtype=np.float32)


class NormaliseDepthTests(unittest.TestCase):
    def test_constant_field_is_neutral(self):
        out = depth.normalise_depth(np.full((4, 5), 0.3, dtype=np.float32))
        self.assertEqual(out.shape, (4, 5))
        self.assertEqual(out.dtype, np.float32)
        self.assertTrue(np.all(out == 0.5))

    def test_nan_and_inf_never_survive(self):
        values = np.array([[0.0, np.nan], [np.inf, 1.0]], dtype=np.float32)
        out = depth.normalise_depth(values)
        self.assertTrue(np.all(np.isfinite(out)))
        self.assertGreaterEqual(float(out.min()), 0.0)
        self.assertLessEqual(float(out.max()), 1.0)

    def test_all_non_finite_is_zero(self):
        out = depth.normalise_depth(np.full((3, 3), np.nan, dtype=np.float32))
        self.assertTrue(np.all(np.isfinite(out)))
        self.assertTrue(np.all(out == 0.0))

    def test_outliers_do_not_flatten_the_field(self):
        values = np.linspace(0.0, 1.0, 1600, dtype=np.float32).reshape(40, 40)
        values[0, 0] = 1000.0
        out = depth.normalise_depth(values)
        self.assertEqual(out.dtype, np.float32)
        self.assertTrue(np.all(np.isfinite(out)))
        self.assertLessEqual(float(out.max()), 1.0)
        self.assertGreaterEqual(float(out.min()), 0.0)
        # The bulk of the ramp still spans most of the range.
        self.assertGreater(float(np.percentile(out, 20)), 0.05)
        self.assertLess(float(np.percentile(out, 80)), 0.95)

    def test_rejects_non_2d_and_empty(self):
        with self.assertRaises(StudioError):
            depth.normalise_depth(np.zeros(4, dtype=np.float32))
        with self.assertRaises(StudioError):
            depth.normalise_depth(np.empty((0, 0), dtype=np.float32))


class DepthFieldTests(unittest.TestCase):
    def test_make_depth_field_freezes_and_normalises(self):
        field = depth.make_depth_field(np.linspace(2.0, 8.0, 12).reshape(3, 4))
        self.assertIsInstance(field, depth.DepthField)
        self.assertEqual(field.values.dtype, np.float32)
        self.assertEqual(field.focus, 0.5)
        self.assertEqual(field.strength, 1.0)
        self.assertFalse(field.values.flags.writeable)
        self.assertAlmostEqual(float(field.values.min()), 0.0, places=5)
        self.assertAlmostEqual(float(field.values.max()), 1.0, places=5)

    def test_invalid_focus_and_strength(self):
        for kwargs in (
            {"focus": -0.01},
            {"focus": 1.01},
            {"focus": float("nan")},
            {"strength": -0.1},
            {"strength": 1.5},
            {"strength": "wide"},
        ):
            with self.subTest(**kwargs):
                with self.assertRaises(StudioError):
                    depth.make_depth_field(np.zeros((2, 2)), **kwargs)

    def test_field_is_frozen(self):
        field = depth.make_depth_field(np.zeros((2, 2)), focus=0.25, strength=0.5)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            field.focus = 0.9  # type: ignore[misc]

    def test_describe_depth(self):
        field = depth.make_depth_field(np.linspace(0.0, 1.0, 20).reshape(4, 5))
        text = depth.describe_depth(field)
        self.assertIsInstance(text, str)
        self.assertIn("focus=0.50", text)
        self.assertIn("strength=1.00", text)
        with self.assertRaises(StudioError):
            depth.describe_depth(np.zeros((2, 2)))


class SampleDepthCellsTests(unittest.TestCase):
    def setUp(self):
        self.source = synthetic_canvas()

    def _sample(self, **kwargs):
        params = dict(
            zoom=1.0,
            pan_x=0.0,
            pan_y=0.0,
            grid=GRID,
            strength=0.0,
            focus=0.5,
            shift_x=0.0,
            shift_y=0.0,
        )
        params.update(kwargs)
        zoom = params.pop("zoom")
        pan_x = params.pop("pan_x")
        pan_y = params.pop("pan_y")
        return depth.sample_depth_cells(
            self.source, params.pop("depth", flat_depth()), zoom, pan_x, pan_y,
            **params,
        )

    def test_zero_strength_matches_plain_sampling(self):
        for zoom, pan_x, pan_y in ((1.0, 0.0, 0.0), (1.4, 6.0, -9.0)):
            with self.subTest(zoom=zoom):
                with mock.patch.object(reel, "W", WIDTH), mock.patch.object(
                    reel, "H", HEIGHT
                ):
                    reference = reel.sample_cells(
                        self.source, zoom, pan_y, pan_x, grid=GRID
                    )
                out = self._sample(zoom=zoom, pan_x=pan_x, pan_y=pan_y)
                self.assertEqual(out.shape, (GRID.rows, GRID.cols, 3))
                self.assertEqual(out.dtype, np.float32)
                np.testing.assert_allclose(out, reference, atol=0.02)

    def test_deterministic(self):
        first = self._sample(depth=flat_depth(0.8), strength=0.7, shift_x=3.0,
                             shift_y=-2.0)
        second = self._sample(depth=flat_depth(0.8), strength=0.7, shift_x=3.0,
                              shift_y=-2.0)
        np.testing.assert_array_equal(first, second)

    def test_depth_shift_moves_sampling(self):
        base = self._sample(depth=flat_depth(1.0), focus=0.0, strength=1.0,
                            shift_x=0.0)
        shifted = self._sample(depth=flat_depth(1.0), focus=0.0, strength=1.0,
                               shift_x=8.0)
        self.assertFalse(np.allclose(base, shifted))
        # The red channel ramps along x, so a +8 px read is brighter.
        delta = float(shifted[..., 0].mean() - base[..., 0].mean())
        self.assertGreater(delta, 0.08)
        self.assertLess(delta, 0.14)

    def test_depth_at_focus_does_not_shift(self):
        reference = self._sample(depth=flat_depth(0.5), focus=0.5, strength=1.0,
                                 shift_x=11.0, shift_y=-7.0)
        plain = self._sample(strength=0.0)
        np.testing.assert_allclose(reference, plain, atol=1e-6)

    def test_strength_and_shift_scale_the_offset(self):
        shallow = self._sample(depth=flat_depth(1.0), focus=0.0, strength=0.25,
                               shift_x=16.0)
        deep = self._sample(depth=flat_depth(1.0), focus=0.0, strength=1.0,
                            shift_x=16.0)
        self.assertGreater(
            float(deep[..., 0].mean() - shallow[..., 0].mean()), 0.01
        )

    def test_validation(self):
        with self.assertRaises(StudioError):
            self._sample(zoom=0.0)
        with self.assertRaises(StudioError):
            self._sample(depth=np.zeros((HEIGHT, WIDTH, 2), dtype=np.float32))
        with self.assertRaises(StudioError):
            self._sample(focus=2.0)
        with self.assertRaises(StudioError):
            self._sample(strength=2.0)
        with self.assertRaises(StudioError):
            depth.sample_depth_cells(
                self.source, flat_depth(), 1.0, 0.0, 0.0, grid=None
            )


class DefocusTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(3)
        self.cells = rng.random((GRID.rows, GRID.cols, 3), dtype=np.float32)
        ys = np.linspace(0.0, 1.0, GRID.rows, dtype=np.float32)
        self.depth_cells = np.repeat(ys[:, None], GRID.cols, axis=1)
        self.depth_cells[0, :] = 0.5  # exactly on the focus plane

    def test_zero_strength_is_exact_identity(self):
        out = depth.defocus(self.cells, self.depth_cells, focus=0.5, strength=0.0)
        np.testing.assert_array_equal(out, self.cells)
        self.assertIs(out, self.cells)

    def test_nonzero_strength_changes_pixels(self):
        out = depth.defocus(
            self.cells, self.depth_cells, focus=0.5, strength=0.9, sigma=2.0
        )
        self.assertEqual(out.dtype, np.float32)
        self.assertGreater(float(np.abs(out - self.cells).mean()), 1e-3)
        self.assertGreaterEqual(float(out.min()), 0.0)
        self.assertLessEqual(float(out.max()), 1.0)

    def test_focus_plane_is_untouched(self):
        out = depth.defocus(
            self.cells, self.depth_cells, focus=0.5, strength=1.0, sigma=3.0
        )
        np.testing.assert_allclose(out[0], self.cells[0], atol=1e-6)

    def test_validation(self):
        with self.assertRaises(StudioError):
            depth.defocus(self.cells, self.depth_cells, focus=2.0, strength=0.5)
        with self.assertRaises(StudioError):
            depth.defocus(self.cells, self.depth_cells[:-1], strength=0.5)
        with self.assertRaises(StudioError):
            depth.defocus(self.cells[..., :2], self.depth_cells, strength=0.5)


class DepthMotionTests(unittest.TestCase):
    def test_loop_equality(self):
        for cycles in (1, 2, 3):
            with self.subTest(cycles=cycles):
                start = depth.depth_motion(0.0, cycles=cycles)
                end = depth.depth_motion(1.0, cycles=cycles)
                self.assertEqual(start, end)

    def test_strength_zero_is_still(self):
        self.assertEqual(depth.depth_motion(0.25, strength=0.0), (0.0, 0.0))

    def test_motion_is_nonzero_somewhere(self):
        self.assertNotEqual(depth.depth_motion(0.25), (0.0, 0.0))
        self.assertNotEqual(depth.depth_motion(0.1), depth.depth_motion(0.9))

    def test_validation(self):
        with self.assertRaises(StudioError):
            depth.depth_motion(float("nan"))
        with self.assertRaises(StudioError):
            depth.depth_motion(0.2, cycles=0)
        with self.assertRaises(StudioError):
            depth.depth_motion(0.2, cycles=1.5)
        with self.assertRaises(StudioError):
            depth.depth_motion(0.2, strength=-1.0)


class _FakeSession:
    """Mimics the slice of onnxruntime.InferenceSession depth.py uses."""

    feeds: list[dict] = []
    output = np.linspace(0.0, 1.0, 64, dtype=np.float32).reshape(1, 1, 8, 8)

    def __init__(self, path, providers=None):
        self.path = path
        self.providers = providers or []

    def get_inputs(self):
        return [types.SimpleNamespace(name="pixel_values", shape=[1, 3, 64, 64])]

    def run(self, output_names, feed):
        type(self).feeds.append(feed)
        return [type(self).output]


def _fake_onnxruntime():
    module = types.ModuleType("onnxruntime")
    module.InferenceSession = _FakeSession
    return module


class EstimateDepthTests(unittest.TestCase):
    def setUp(self):
        self.image = synthetic_canvas()
        _FakeSession.feeds = []

    def _model_file(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name) / "midas.onnx"
        path.write_bytes(b"not a real model; onnxruntime is faked")
        return path

    def test_missing_configuration(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(depth.DEPTH_MODEL_ENV, None)
            with self.assertRaises(StudioError) as caught:
                depth.estimate_depth(self.image)
        self.assertIn("depth model not configured", str(caught.exception))
        self.assertIn("ASCII_STUDIO_DEPTH_MODEL", str(caught.exception))

    def test_missing_model_file(self):
        missing = Path(tempfile.gettempdir()) / "ascii-studio-no-such-depth.onnx"
        with self.assertRaises(StudioError) as caught:
            depth.estimate_depth(self.image, model_path=str(missing))
        self.assertIn("depth model not found", str(caught.exception))

    def test_missing_onnxruntime(self):
        model = self._model_file()
        with mock.patch.dict(sys.modules, {"onnxruntime": None}):
            with self.assertRaises(StudioError) as caught:
                depth.estimate_depth(self.image, model_path=str(model))
        self.assertIn("requires onnxruntime", str(caught.exception))

    def test_preprocessing_and_output_shape_with_fake_onnxruntime(self):
        model = self._model_file()
        with mock.patch.dict(sys.modules, {"onnxruntime": _fake_onnxruntime()}):
            out = depth.estimate_depth(self.image, model_path=str(model))
        self.assertEqual(out.shape, (HEIGHT, WIDTH))
        self.assertEqual(out.dtype, np.float32)
        self.assertTrue(np.all(np.isfinite(out)))
        self.assertGreaterEqual(float(out.min()), 0.0)
        self.assertLessEqual(float(out.max()), 1.0)
        self.assertGreater(float(out.max() - out.min()), 0.5)
        self.assertEqual(len(_FakeSession.feeds), 1)
        tensor = _FakeSession.feeds[0]["pixel_values"]
        self.assertEqual(tensor.shape, (1, 3, 64, 64))
        self.assertEqual(tensor.dtype, np.float32)

    def test_env_model_path(self):
        model = self._model_file()
        with mock.patch.dict(
            os.environ, {depth.DEPTH_MODEL_ENV: str(model)}, clear=False
        ), mock.patch.dict(sys.modules, {"onnxruntime": _fake_onnxruntime()}):
            out = depth.estimate_depth(self.image)
        self.assertEqual(out.shape, (HEIGHT, WIDTH))

    def test_bad_output_shape_is_reported(self):
        model = self._model_file()

        class BadSession(_FakeSession):
            output = np.zeros((1, 5, 2, 3, 4), dtype=np.float32)

        module = _fake_onnxruntime()
        module.InferenceSession = BadSession
        with mock.patch.dict(sys.modules, {"onnxruntime": module}):
            with self.assertRaises(StudioError) as caught:
                depth.estimate_depth(self.image, model_path=str(model))
        self.assertIn("unsupported shape", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
