"""Synthetic regression tests for the one-shot reveal renderer.

No private photographs, network models, or rembg installation are required.
The optional encoder smoke test is skipped when ffmpeg/ffprobe are unavailable.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np
from PIL import Image

import reveal_reel as reel
import studio_common
from studio_common import CutoutCache, StudioError, load_rgba, require_ffmpeg, source_descriptor


def synthetic_canvas(width: int = 64, height: int = 96) -> tuple[Image.Image, Image.Image]:
    rgb = np.zeros((height, width, 3), dtype=np.uint8)
    mask = np.zeros((height, width), dtype=np.uint8)
    x0, x1 = max(2, width // 8), min(width - 2, width * 7 // 8)
    y0, y1 = max(2, height // 8), min(height - 2, height * 7 // 8)
    yy, xx = np.mgrid[y0:y1, x0:x1]
    rgb[y0:y1, x0:x1, 0] = (80 + xx).clip(0, 255).astype(np.uint8)
    rgb[y0:y1, x0:x1, 1] = (110 + yy).clip(0, 255).astype(np.uint8)
    rgb[y0:y1, x0:x1, 2] = 150
    mask[y0:y1, x0:x1] = 255
    return Image.fromarray(rgb, "RGB"), Image.fromarray(mask, "L")


def make_context(
    *,
    seconds: float = 7.0,
    seed: int = 7,
    fps: int = 10,
    frame_count: int | None = None,
    quote: tuple[str, ...] = (),
) -> reel.RenderContext:
    rgb, mask = synthetic_canvas()
    return reel.build_context(
        rgb,
        mask,
        seconds=seconds,
        frame_count=frame_count if frame_count is not None else max(1, round(seconds * fps)),
        seed=seed,
        fps=fps,
        quote=quote,
        width=rgb.width,
        height=rgb.height,
        placement={"x": 4, "y": 6, "width": 56, "height": 84},
    )


def frame_hash(frame: np.ndarray) -> str:
    return hashlib.sha256(frame.tobytes()).hexdigest()


class ClosedContourTests(unittest.TestCase):
    def test_length_includes_final_to_first_segment(self) -> None:
        points = np.asarray([[2, 2], [14, 2], [14, 14]], dtype=np.float32)
        stroke = reel.Stroke.from_points(points)
        expected = 24.0 + float(np.hypot(12.0, 12.0))
        self.assertAlmostEqual(stroke.length, expected, places=5)
        path = reel.closed_points(points)
        self.assertEqual(len(path), 4)
        np.testing.assert_array_equal(path[0], path[-1])

    def test_static_rasterization_draws_closing_segment(self) -> None:
        points = np.asarray([[2, 2], [14, 2], [14, 14]], dtype=np.float32)
        stroke = reel.Stroke.from_points(points)
        layer = reel.rasterize([stroke], width=32, height=32)
        # The old open polyline omitted this diagonal from (14, 14) to (2, 2).
        self.assertGreater(float(layer[8, 8]), 0.20)

        open_canvas = np.zeros((32, 32), dtype=np.uint8)
        cv2.polylines(open_canvas, [points.astype(np.int32).reshape(-1, 1, 2)], False, 255, 1)
        self.assertEqual(int(open_canvas[8, 8]), 0)

    def test_partial_plot_includes_closing_segment(self) -> None:
        square = np.asarray([[2, 2], [14, 2], [14, 14], [2, 14]], dtype=np.float32)
        stroke = reel.Stroke.from_points(square)
        self.assertAlmostEqual(stroke.length, 48.0)

        part, tip = reel.Pen._partial(square, stroke.length, 42.0 / 48.0, closed=True)
        np.testing.assert_allclose(tip, (2.0, 8.0), atol=1e-5)
        np.testing.assert_allclose(part[-2], (2.0, 14.0), atol=1e-5)

        pen = reel.Pen(
            [stroke],
            (0.5, 0.5),
            timeline=reel.Timeline(trace_start=0.0, trace_duration=2.0),
            width=32,
            height=32,
        )
        layer, pen_tip = pen.layer(1.75)
        np.testing.assert_allclose(pen_tip, (2.0, 8.0), atol=1e-5)
        self.assertGreater(float(layer[8, 2]), 0.20)

    def test_completed_pen_stroke_draws_closing_segment(self) -> None:
        points = np.asarray([[2, 2], [14, 2], [14, 14]], dtype=np.float32)
        stroke = reel.Stroke.from_points(points)
        pen = reel.Pen(
            [stroke],
            (0.5, 0.5),
            timeline=reel.Timeline(trace_start=0.0, trace_duration=1.0),
            width=32,
            height=32,
        )
        layer, tip = pen.layer(1.0)
        self.assertIsNone(tip)
        self.assertGreater(float(layer[8, 8]), 0.20)

    def test_unclosed_stroke_does_not_gain_a_closing_segment(self) -> None:
        points = np.asarray([[2, 2], [14, 2], [14, 14]], dtype=np.float32)
        stroke = reel.Stroke.from_points(points, closed=False)
        self.assertAlmostEqual(stroke.length, 24.0)
        layer = reel.rasterize([stroke], width=32, height=32)
        self.assertLess(float(layer[8, 8]), 0.05)


class PenAccessTests(unittest.TestCase):
    @staticmethod
    def make_pen() -> reel.Pen:
        strokes = [
            reel.Stroke.from_points(np.asarray([[4, 5], [24, 4], [28, 25]], np.float32), 1.0),
            reel.Stroke.from_points(np.asarray([[38, 7], [57, 12], [52, 34]], np.float32), 0.85),
            reel.Stroke.from_points(np.asarray([[10, 39], [31, 34], [35, 58], [12, 55]], np.float32)),
        ]
        return reel.Pen(
            strokes,
            (0.5, 0.5),
            timeline=reel.Timeline(trace_start=0.0, trace_duration=4.0),
            width=64,
            height=64,
        )

    def test_forward_backward_and_random_access_are_identical(self) -> None:
        forward_times = [0.0, 0.1, 0.8, 1.4, 2.2, 3.0, 3.9, 4.0, 5.0]
        reference_pen = self.make_pen()
        reference = {time: reference_pen.layer(time) for time in forward_times}

        random_pen = self.make_pen()
        random_times = [5.0, 1.4, 0.0, 3.9, 0.8, 4.0, 2.2, 0.1, 3.0]
        for time in random_times:
            actual_layer, actual_tip = random_pen.layer(time)
            expected_layer, expected_tip = reference[time]
            np.testing.assert_array_equal(actual_layer, expected_layer)
            self.assertEqual(actual_tip, expected_tip)

    def test_forward_cache_does_not_rebuild_completed_strokes(self) -> None:
        pen = self.make_pen()
        with mock.patch.object(pen, "_rebuild_completed", wraps=pen._rebuild_completed) as rebuild:
            for time in np.linspace(0.0, 4.0, 17):
                pen.layer(float(time))
            self.assertEqual(rebuild.call_count, 0)
            pen.layer(0.0)
            self.assertEqual(rebuild.call_count, 1)

    def test_final_downsampled_layer_is_cached_and_reused(self) -> None:
        pen = self.make_pen()
        first, tip = pen.layer(4.0)
        self.assertIsNone(tip)
        self.assertIs(pen.cached_final_layer, first)
        with mock.patch.object(pen, "_downsample", side_effect=AssertionError("rerasterized")):
            second, tip = pen.layer(6.5)
        self.assertIs(second, first)
        self.assertIsNone(tip)


class RevealFrontTests(unittest.TestCase):
    def test_all_masked_pixels_reach_full_colour_at_focus_extremes(self) -> None:
        # A full-canvas subject touches every edge and is the worst case for every focus.
        mask = np.ones((40, 24), dtype=np.uint8) * 255
        focuses = [
            (0.0, 0.0),
            (0.0, 0.5),
            (0.0, 1.0),
            (0.5, 0.0),
            (0.5, 0.5),
            (0.5, 1.0),
            (1.0, 0.0),
            (1.0, 0.5),
            (1.0, 1.0),
        ]
        for focus in focuses:
            with self.subTest(focus=focus):
                palette = reel.build_palette(focus, mask, width=24, height=40)
                fill, front, progress = reel.reveal_front(5.0, palette)
                self.assertEqual(progress, 1.0)
                self.assertAlmostEqual(front, palette.front_max)
                self.assertTrue(np.all(fill[mask > 0] == 1.0))
                expected_front = float(
                    np.nextafter(
                        np.float32(
                            palette.radial_extent * reel.RADIAL_FRONT_SCALE
                            + reel.FRONT_SOFTNESS
                        ),
                        np.float32(np.inf),
                    )
                )
                self.assertEqual(palette.front_max, expected_front)

    def test_corner_focus_exceeds_old_fixed_front_limit(self) -> None:
        mask = np.ones((40, 40), dtype=np.uint8)
        palette = reel.build_palette((0.0, 0.0), mask, width=40, height=40)
        self.assertGreater(palette.radial_extent, 1.55)
        self.assertGreater(palette.front_max, 1.55)


class DeterminismAndTimelineTests(unittest.TestCase):
    def test_frame_hashes_are_seek_independent(self) -> None:
        indices = [0, 7, 31, 55, 69]
        first_context = make_context()
        first = {index: frame_hash(reel.render_frame(index, first_context)) for index in indices}

        second_context = make_context()
        second = {
            index: frame_hash(reel.render_frame(index, second_context))
            for index in reversed(indices)
        }
        self.assertEqual(first, second)

    def test_seed_changes_grain_and_is_recorded_in_context(self) -> None:
        first_context = make_context(seed=7)
        second_context = make_context(seed=8)
        first = reel.render_frame(60, first_context)
        second = reel.render_frame(60, second_context)
        self.assertNotEqual(frame_hash(first), frame_hash(second))
        self.assertEqual(first_context.seed, 7)
        self.assertEqual(second_context.seed, 8)

    def test_custom_duration_stretches_authored_time_without_changing_frames(self) -> None:
        seven_seconds = make_context(seconds=7.0, seed=7, fps=10)
        fourteen_seconds = make_context(seconds=14.0, seed=7, fps=10)
        # Both samples are at real t=1.4 s, hence authored tt=1.4 s.
        np.testing.assert_array_equal(
            reel.render_frame(14, seven_seconds),
            reel.render_frame(28, fourteen_seconds),
        )
        self.assertEqual(seven_seconds.frame_count, 70)
        self.assertEqual(fourteen_seconds.frame_count, 140)

    def test_render_context_replaces_mutable_pixel_globals(self) -> None:
        for name in ("COLOR", "RADIAL", "PIX_X", "PIX_Y", "VIGNETTE", "NOISE"):
            self.assertFalse(hasattr(reel, name), name)
        self.assertTrue(hasattr(reel.RenderContext, "__dataclass_fields__"))

    def test_context_pixel_arrays_are_float32(self) -> None:
        ctx = make_context()
        for array in (
            ctx.palette.color,
            ctx.palette.radial,
            ctx.line_glow,
            ctx.wide_glow,
            ctx.shade,
            ctx.halo,
            ctx.silhouette,
            ctx.vignette,
            ctx.face,
            ctx.band_coordinate,
            ctx.tip_tint,
        ):
            self.assertEqual(array.dtype, np.float32)

    def test_quote_is_optional_and_off_by_default(self) -> None:
        args = reel.build_parser().parse_args(["source.jpg"])
        self.assertEqual(args.quote, "")
        self.assertEqual(args.seed, 7)
        self.assertEqual(args.safe_area, "on")
        self.assertIn("one-shot", reel.build_parser().format_help().lower())


class RembgSelectionTests(unittest.TestCase):
    def test_supported_rembg_builds_one_explicit_u2net_session(self) -> None:
        remove_calls: list[tuple[Image.Image, object]] = []
        session_calls: list[str] = []
        sessions: list[object] = []

        def fake_new_session(model_name: str):
            session = object()
            session_calls.append(model_name)
            sessions.append(session)
            return session

        def fake_remove(source: Image.Image, session=None):
            remove_calls.append((source, session))
            return source.convert("RGBA")

        module = types.ModuleType("rembg")
        module.remove = fake_remove
        module.new_session = fake_new_session
        source = Image.new("RGB", (8, 8), "white")
        reel._rembg_session.cache_clear()
        with mock.patch.dict(sys.modules, {"rembg": module}):
            result = reel._remove_background(source)
            reel._remove_background(source)
        self.assertEqual(result.mode, "RGBA")
        self.assertEqual(session_calls, [studio_common.CUTOUT_MODEL_NAME])
        self.assertEqual(
            remove_calls, [(source, sessions[0]), (source, sessions[0])]
        )

    def test_unsupported_rembg_falls_back_without_a_session_argument(self) -> None:
        calls: list[Image.Image] = []

        def fake_remove(source: Image.Image):
            calls.append(source)
            return source.convert("RGBA")

        module = types.ModuleType("rembg")
        module.remove = fake_remove
        module.new_session = lambda model_name: object()
        source = Image.new("RGB", (8, 8), "white")
        reel._rembg_session.cache_clear()
        with mock.patch.dict(sys.modules, {"rembg": module}):
            result = reel._remove_background(source)
        self.assertEqual(result.mode, "RGBA")
        self.assertEqual(calls, [source])

    def test_rembg_model_failure_propagates_once(self) -> None:
        calls = 0

        def fake_remove(source: Image.Image, session=None):
            nonlocal calls
            calls += 1
            raise TypeError("synthetic model failure")

        module = types.ModuleType("rembg")
        module.remove = fake_remove
        module.new_session = lambda model_name: object()
        reel._rembg_session.cache_clear()
        with mock.patch.dict(sys.modules, {"rembg": module}):
            with self.assertRaisesRegex(StudioError, "synthetic model failure"):
                reel._remove_background(Image.new("RGB", (8, 8), "white"))
        self.assertEqual(calls, 1)


class SourceAndCacheTests(unittest.TestCase):
    @staticmethod
    def write_oriented_jpeg(path: Path) -> None:
        pixels = np.zeros((3, 2, 3), dtype=np.uint8)
        pixels[0, :, :] = (255, 20, 20)
        pixels[1, :, :] = (20, 255, 20)
        pixels[2, :, :] = (20, 20, 255)
        image = Image.fromarray(pixels, "RGB")
        exif = Image.Exif()
        exif[274] = 6  # rotate 90 degrees clockwise
        image.save(path, format="JPEG", exif=exif)

    def test_exif_orientation_is_applied_before_keying(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "oriented.jpg"
            self.write_oriented_jpeg(path)
            rgba = load_rgba(path)
            self.assertEqual(rgba.size, (3, 2))

            keyed, cache_key = reel.prepare_source(path, "key", None)
            self.assertEqual(keyed.size, (3, 2))
            self.assertEqual(keyed.mode, "RGBA")
            self.assertIsNone(cache_key)

            descriptor = source_descriptor(path)
            self.assertEqual(descriptor["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            portable = reel._source_sidecar(descriptor, path)
            self.assertNotIn("path", portable)
            self.assertNotIn("absolute_path", portable)
            self.assertNotIn(str(path.resolve()), json.dumps(portable))

    def test_auto_cache_orients_source_and_regenerates_corruption(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "oriented.jpg"
            self.write_oriented_jpeg(path)
            seen: list[Image.Image] = []

            def fake_remove(source: Image.Image) -> Image.Image:
                seen.append(source)
                return source.convert("RGBA")

            cache_dir = root / "cache"
            with mock.patch.object(reel, "_remove_background", side_effect=fake_remove) as remove:
                cutout, key = reel.prepare_source(path, "auto", cache_dir)
                cached, second_key = reel.prepare_source(path, "auto", cache_dir)
                cached_png = cache_dir / f"cutout_{key}.png"
                cached_png.write_bytes(b"corrupt cache entry")
                regenerated, third_key = reel.prepare_source(path, "auto", cache_dir)

            self.assertEqual(remove.call_count, 2)  # hit once, then regenerate corruption
            self.assertEqual(seen[0].mode, "RGB")
            self.assertEqual(seen[0].size, (3, 2))
            self.assertEqual(cutout.size, (3, 2))
            self.assertEqual(cached.size, (3, 2))
            self.assertEqual(regenerated.size, (3, 2))
            self.assertEqual(second_key, key)
            self.assertEqual(third_key, key)
            self.assertTrue(key.startswith(hashlib.sha256(path.read_bytes()).hexdigest()))
            self.assertTrue((cache_dir / f"cutout_{key}.png").is_file())
            self.assertTrue((cache_dir / f"cutout_{key}.json").is_file())

    def test_shared_cache_keys_change_with_source_content(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache = CutoutCache(root / "cache")

            def fake_remove(rgba: Image.Image) -> Image.Image:
                result = rgba.convert("RGBA")
                alpha = np.asarray(result.getchannel("R"), dtype=np.uint8)
                result.putalpha(Image.fromarray(alpha, "L"))
                return result

            first_path = root / "a" / "same.png"
            second_path = root / "b" / "same.png"
            first_path.parent.mkdir()
            second_path.parent.mkdir()
            Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(first_path)
            Image.new("RGBA", (8, 8), (0, 0, 255, 255)).save(second_path)

            first, first_key = cache.get_or_create(first_path, fake_remove)
            second, second_key = cache.get_or_create(second_path, fake_remove)
            self.assertNotEqual(first_key, second_key)
            self.assertEqual(int(np.asarray(first)[..., 3].max()), 255)
            self.assertEqual(int(np.asarray(second)[..., 3].max()), 0)

            Image.new("RGBA", (8, 8), (0, 255, 0, 255)).save(first_path)
            changed, changed_key = cache.get_or_create(first_path, fake_remove)
            self.assertNotEqual(changed_key, first_key)
            self.assertEqual(int(np.asarray(changed)[..., 3].max()), 0)


class FontMetadataTests(unittest.TestCase):
    def test_quote_off_has_null_font_descriptor(self) -> None:
        with mock.patch.object(reel, "font_descriptor") as describe:
            context = make_context()
        describe.assert_not_called()
        self.assertIsNone(context.font_descriptor)

    def test_quote_font_descriptor_is_resolved_and_recorded(self) -> None:
        class SyntheticFont:
            def getlength(self, text: str) -> float:
                return float(len(text) * 10)

        font = SyntheticFont()
        metadata = {
            "family": "Synthetic",
            "style": "Regular",
            "basename": "synthetic.ttf",
        }
        with (
            mock.patch.object(reel, "load_font", return_value=font),
            mock.patch.object(reel, "font_descriptor", return_value=metadata) as describe,
        ):
            context = make_context(quote=("light",))
        describe.assert_called_once_with(font)
        self.assertEqual(context.font_descriptor, metadata)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.png"
            Image.new("RGB", (8, 8), "white").save(source)
            args = reel.build_parser().parse_args(
                [str(source), "--out", str(root / "reveal.mp4"), "--bg", "key"]
            )
            options = reel.resolve_options(args)
            sidecar = reel.build_sidecar(options, context, source_descriptor(source), None)
        self.assertEqual(sidecar["font"], metadata)


class ValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.source = Path(self.temporary.name) / "source.png"
        Image.new("RGB", (4, 4), "white").save(self.source)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def options(self, *arguments: str) -> reel.ResolvedOptions:
        default_output = self.source.parent / "reveal.mp4"
        args = reel.build_parser().parse_args(
            [str(self.source), "--out", str(default_output), *arguments]
        )
        return reel.resolve_options(args)

    def test_invalid_values_fail_before_ffmpeg_or_source_work(self) -> None:
        cases = [
            ("--seconds", "nan"),
            ("--seconds", "inf"),
            ("--seconds", "0"),
            ("--seconds", "-1"),
            ("--frames", "-1"),
            ("--focus", "0.5"),
            ("--focus", "0.5,0.5,0.5"),
            ("--focus", "nan,0.5"),
            ("--focus", "1.01,0.5"),
            ("--margin", "-0.01"),
            ("--margin", "1"),
            ("--margin", "nan"),
            ("--levels", "0"),
            ("--levels", "100"),
            ("--crf", "-1"),
            ("--crf", "52"),
            ("--out", "result.mov"),
            ("--seed", "-1"),
            ("--seed", "nope"),
            ("--seed", "1.5"),
        ]
        for flag, value in cases:
            with self.subTest(flag=flag, value=value):
                with self.assertRaises(StudioError):
                    self.options(flag, value)

    def test_valid_boundary_values_are_accepted(self) -> None:
        options = self.options(
            "--seconds", "1",
            "--frames", "0",
            "--focus", "0,1",
            "--margin", "0",
            "--levels", "5",
            "--crf", "0",
            "--seed", "0",
            "--safe-area", "off",
            "--out", str(self.source.parent / "result.MP4"),
        )
        self.assertEqual(options.focus, (0.0, 1.0))
        self.assertFalse(options.safe_area)

    def test_cheap_path_checks_reject_invalid_source_output_and_preview(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.png"
            Image.new("RGB", (4, 4), "white").save(source)

            def resolve(image: Path, output: Path, preview: Path | None = None):
                arguments = [str(image), "--out", str(output)]
                if preview is not None:
                    arguments.extend(("--preview", str(preview)))
                return reel.resolve_options(reel.build_parser().parse_args(arguments))

            output_directory = root / "output.mp4"
            output_directory.mkdir()
            preview_file = root / "preview.txt"
            preview_file.write_text("not a directory", encoding="utf-8")

            cases = [
                (root / "missing.png", root / "new.mp4", None, "image not found"),
                (root, root / "new.mp4", None, "image not found"),
                (source, output_directory, None, "output path is a directory"),
                (source, root / "new.mp4", preview_file, "preview path is not a directory"),
            ]
            for image, output, preview, message in cases:
                with self.subTest(image=image, output=output, preview=preview):
                    with self.assertRaisesRegex(StudioError, message):
                        resolve(image, output, preview)

            preview_directory = root / "previews"
            preview_directory.mkdir()
            options = resolve(source, root / "new.mp4", preview_directory)
            self.assertEqual(options.preview, preview_directory)

    def test_main_path_failure_does_not_preflight_ffmpeg_or_read_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.png"
            stderr = io.StringIO()
            with (
                mock.patch.object(reel, "require_ffmpeg") as preflight,
                mock.patch.object(reel, "source_descriptor") as descriptor,
                contextlib.redirect_stderr(stderr),
            ):
                status = reel.main([str(missing)])
            self.assertEqual(status, 1)
            preflight.assert_not_called()
            descriptor.assert_not_called()
            self.assertIn("image not found", stderr.getvalue())

    def test_arbitrary_frames_are_previews_but_full_count_is_full(self) -> None:
        preview = self.options("--seconds", "2", "--frames", "59")
        full = self.options("--seconds", "2", "--frames", "60")
        self.assertFalse(bool(preview.resolution["is_full"]))
        self.assertEqual(preview.resolution["render_kind"], "preview")
        self.assertTrue(bool(full.resolution["is_full"]))
        self.assertEqual(full.resolution["render_kind"], "full")

    def test_invalid_seed_is_a_concise_studio_error_before_preflight(self) -> None:
        stderr = io.StringIO()
        with (
            mock.patch.object(reel, "require_ffmpeg") as preflight,
            mock.patch.object(reel, "source_descriptor") as descriptor,
            contextlib.redirect_stderr(stderr),
        ):
            status = reel.main([str(self.source), "--seed", "not-an-integer"])
        self.assertEqual(status, 1)
        preflight.assert_not_called()
        descriptor.assert_not_called()
        self.assertIn("--seed must be a nonnegative integer", stderr.getvalue())

    def test_main_reports_invalid_input_without_preflighting_ffmpeg(self) -> None:
        stderr = io.StringIO()
        stdout = io.StringIO()
        with (
            mock.patch.object(reel, "require_ffmpeg") as preflight,
            mock.patch.object(reel, "source_descriptor") as descriptor,
            contextlib.redirect_stderr(stderr),
            contextlib.redirect_stdout(stdout),
        ):
            status = reel.main([str(self.source), "--seconds", "nan"])
        self.assertEqual(status, 1)
        preflight.assert_not_called()
        descriptor.assert_not_called()
        self.assertIn("error:", stderr.getvalue())
        self.assertNotIn("wrote", stdout.getvalue())


class OutputTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.output = self.root / "reveal.mp4"
        self.source = self.root / "source.png"
        Image.new("RGB", (16, 16), (120, 80, 40)).save(self.source)
        self.context = make_context(seconds=2.0 / 30.0, seed=9, fps=10, frame_count=2)
        self.descriptor = {
            "basename": "source.png",
            "sha256": hashlib.sha256(self.source.read_bytes()).hexdigest(),
            "oriented_size": [16, 16],
        }

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def patched_pipeline(self, encoder):
        rgba = Image.new("RGBA", (16, 16), (120, 80, 40, 255))
        rgb, mask = synthetic_canvas()
        return (
            mock.patch.object(reel, "require_ffmpeg", return_value=("ffmpeg", "ffprobe")),
            mock.patch.object(reel, "source_descriptor", return_value=self.descriptor),
            mock.patch.object(reel, "prepare_source", return_value=(rgba, None)),
            mock.patch.object(
                reel,
                "cutout_cache_signature",
                return_value={"model_name": "u2net", "model_sha256": None},
            ),
            mock.patch.object(
                reel,
                "fit_subject",
                return_value=(rgb, mask, {"x": 4, "y": 6, "width": 56, "height": 84}),
            ),
            mock.patch.object(reel, "build_context", return_value=self.context),
            mock.patch.object(reel, "encode_video", side_effect=encoder),
        )

    def test_encoder_commits_sidecar_pair_and_metadata_is_complete(self) -> None:
        def successful_encoder(
            output,
            frames,
            frame_count,
            *,
            sidecar_path=None,
            sidecar_data=None,
            **kwargs,
        ):
            self.assertEqual(sidecar_path, output.with_suffix(".json"))
            self.assertIsInstance(sidecar_data, dict)
            self.assertFalse(sidecar_path.exists())
            self.assertEqual(frame_count, 2)
            rendered = list(frames)
            self.assertEqual(len(rendered), 2)
            output.write_bytes(b"synthetic-success")
            sidecar_path.write_text(json.dumps(sidecar_data), encoding="utf-8")

        patches = self.patched_pipeline(successful_encoder)
        stdout = io.StringIO()
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            stack.enter_context(contextlib.redirect_stdout(stdout))
            status = reel.main(
                [
                    str(self.source),
                    "--out", str(self.output),
                    "--bg", "key",
                    "--frames", "2",
                    "--seed", "9",
                ]
            )

        self.assertEqual(status, 0)
        self.assertIn("wrote", stdout.getvalue())
        sidecar = json.loads(self.output.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(sidecar["timeline_contract"], "one_shot")
        self.assertEqual(sidecar["seed"], 9)
        self.assertEqual(sidecar["resolved_seed"], 9)
        self.assertIsInstance(sidecar["seed"], int)
        self.assertIsInstance(sidecar["resolved_seed"], int)
        self.assertEqual(sidecar["requested_seconds"], 7.0)
        self.assertEqual(sidecar["resolved_frames"], 2)
        self.assertFalse(sidecar["is_full"])
        self.assertEqual(sidecar["render_kind"], "preview")
        self.assertEqual(sidecar["source"]["basename"], "source.png")
        self.assertEqual(sidecar["source"]["oriented_size"], [16, 16])
        self.assertEqual(
            sidecar["engine_sha256"],
            hashlib.sha256(Path(reel.__file__).read_bytes()).hexdigest(),
        )
        self.assertEqual(
            sidecar["shared_sha256"],
            hashlib.sha256(Path(studio_common.__file__).read_bytes()).hexdigest(),
        )
        self.assertIsNone(sidecar["font"])
        self.assertIsNone(sidecar["cache_key"])
        self.assertIsNone(sidecar["cache_version"])
        self.assertIsNone(sidecar["cache_algorithm_version"])
        self.assertTrue(sidecar["safe_area"])
        self.assertEqual(sidecar["placement"]["x"], 4)
        self.assertEqual(sidecar["levels"], 5)
        self.assertEqual(sidecar["quote"], [])
        self.assertEqual(sidecar["focus"], [0.5, 0.4])
        self.assertIn("dependencies", sidecar)
        self.assertNotIn(str(self.source.resolve()), json.dumps(sidecar))

    def test_encoder_failure_preserves_output_and_writes_no_sidecar(self) -> None:
        previous = b"previous-success"
        self.output.write_bytes(previous)

        def failing_encoder(*args, **kwargs):
            self.assertEqual(kwargs["sidecar_path"], self.output.with_suffix(".json"))
            self.assertIsInstance(kwargs["sidecar_data"], dict)
            self.assertFalse(kwargs["sidecar_path"].exists())
            raise StudioError("synthetic encoder failure")

        patches = self.patched_pipeline(failing_encoder)
        arguments = [
            str(self.source), "--out", str(self.output), "--bg", "key",
            "--frames", "2", "--overwrite",
        ]
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            stack.enter_context(contextlib.redirect_stdout(stdout))
            stack.enter_context(contextlib.redirect_stderr(stderr))
            status = reel.main(arguments)

        self.assertEqual(status, 1)
        self.assertEqual(self.output.read_bytes(), previous)
        self.assertFalse(self.output.with_suffix(".json").exists())
        self.assertNotIn("wrote", stdout.getvalue())
        self.assertIn("synthetic encoder failure", stderr.getvalue())

    def test_encoder_failure_preserves_previous_output_and_sidecar(self) -> None:
        previous_video = b"previous-success"
        previous_sidecar = b'{"previous": true}\n'
        self.output.write_bytes(previous_video)
        sidecar_path = self.output.with_suffix(".json")
        sidecar_path.write_bytes(previous_sidecar)

        def failing_encoder(*args, **kwargs):
            self.assertEqual(kwargs["sidecar_path"], sidecar_path)
            self.assertEqual(sidecar_path.read_bytes(), previous_sidecar)
            raise StudioError("synthetic pair commit failure")

        patches = self.patched_pipeline(failing_encoder)
        arguments = [
            str(self.source), "--out", str(self.output), "--bg", "key",
            "--frames", "2", "--overwrite",
        ]
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            stack.enter_context(contextlib.redirect_stdout(stdout))
            stack.enter_context(contextlib.redirect_stderr(stderr))
            status = reel.main(arguments)
        self.assertEqual(status, 1)
        self.assertEqual(self.output.read_bytes(), previous_video)
        self.assertEqual(sidecar_path.read_bytes(), previous_sidecar)
        self.assertNotIn("wrote", stdout.getvalue())
        self.assertIn("synthetic pair commit failure", stderr.getvalue())

    def test_keyboard_interrupt_returns_130_without_success_record(self) -> None:
        def interrupted_encoder(*args, **kwargs):
            self.assertEqual(kwargs["sidecar_path"], self.output.with_suffix(".json"))
            self.assertIsInstance(kwargs["sidecar_data"], dict)
            self.assertFalse(kwargs["sidecar_path"].exists())
            raise KeyboardInterrupt

        patches = self.patched_pipeline(interrupted_encoder)
        stderr = io.StringIO()
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            stack.enter_context(contextlib.redirect_stderr(stderr))
            status = reel.main(
                [str(self.source), "--out", str(self.output), "--bg", "key", "--frames", "2"]
            )
        self.assertEqual(status, 130)
        self.assertFalse(self.output.with_suffix(".json").exists())
        self.assertIn("interrupted", stderr.getvalue())

    def test_auto_cache_algorithm_signature_is_recorded(self) -> None:
        args = reel.build_parser().parse_args(
            [
                str(self.source),
                "--out", str(self.output),
                "--bg", "auto",
            ]
        )
        options = reel.resolve_options(args)
        signature = {
            "format_version": studio_common.CUTOUT_CACHE_VERSION,
            "rembg_version": "synthetic",
            "model_name": "u2net",
            "model_sha256": None,
        }
        with mock.patch.object(reel, "cutout_cache_signature", return_value=signature) as describe:
            sidecar = reel.build_sidecar(options, self.context, self.descriptor, "auto-key")
        describe.assert_called_once_with()
        self.assertEqual(sidecar["cache_algorithm_version"], signature)
        self.assertEqual(sidecar["cache_key"], "auto-key")
        self.assertEqual(sidecar["cache_version"], studio_common.CUTOUT_CACHE_VERSION)

    def run_with_encoder(self, encoder, *arguments: str) -> str:
        """Run main() with a fake encoder and return its stdout."""
        patches = self.patched_pipeline(encoder)
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            stack.enter_context(contextlib.redirect_stdout(stdout))
            stack.enter_context(contextlib.redirect_stderr(stderr))
            status = reel.main(
                [str(self.source), "--bg", "key", "--frames", "2", *arguments]
            )
        self.assertEqual(status, 0, stderr.getvalue())
        return stdout.getvalue()

    @staticmethod
    def committing_encoder(written, payloads):
        def encoder(output, frames, frame_count, *, sidecar_path=None,
                    sidecar_data=None, **kwargs):
            written.append(Path(output))
            list(frames)
            Path(output).write_bytes(payloads[len(written) - 1])
            sidecar_path.write_text(json.dumps(sidecar_data), encoding="utf-8")

        return encoder

    def test_second_render_to_same_output_gets_timestamped_sibling(self) -> None:
        written: list[Path] = []
        encoder = self.committing_encoder(written, [b"first-video", b"second-video"])
        self.run_with_encoder(encoder, "--out", str(self.output))
        first_sidecar = self.output.with_suffix(".json").read_bytes()
        stdout = self.run_with_encoder(encoder, "--out", str(self.output))

        self.assertEqual(written[0], self.output)
        second = written[1]
        self.assertNotEqual(second, self.output)
        self.assertEqual(second.parent, self.output.parent)
        self.assertRegex(second.name, r"^reveal_\d{8}-\d{6}\.mp4$")
        self.assertEqual(self.output.read_bytes(), b"first-video")
        self.assertEqual(self.output.with_suffix(".json").read_bytes(), first_sidecar)
        self.assertEqual(second.read_bytes(), b"second-video")
        self.assertTrue(second.with_suffix(".json").is_file())
        self.assertIn(f"wrote {second}", stdout)

    def test_overwrite_replaces_the_named_output(self) -> None:
        self.output.write_bytes(b"old-video")
        self.output.with_suffix(".json").write_bytes(b'{"previous": true}\n')
        written: list[Path] = []
        encoder = self.committing_encoder(written, [b"new-video"])

        stdout = self.run_with_encoder(
            encoder, "--out", str(self.output), "--overwrite"
        )

        self.assertEqual(written, [self.output])
        self.assertEqual(self.output.read_bytes(), b"new-video")
        self.assertEqual(
            json.loads(self.output.with_suffix(".json").read_text(encoding="utf-8"))["engine"],
            "reveal_reel.py",
        )
        self.assertIn(f"wrote {self.output}", stdout)

    def test_caption_collision_forces_a_unique_stem(self) -> None:
        caption_path = self.output.with_suffix(".caption.txt")
        caption_path.write_text("previous caption\n", encoding="utf-8")
        written: list[Path] = []
        encoder = self.committing_encoder(written, [b"caption-video"])

        self.run_with_encoder(
            encoder, "--out", str(self.output), "--caption", "new caption"
        )

        unique = written[0]
        self.assertNotEqual(unique, self.output)
        self.assertRegex(unique.name, r"^reveal_\d{8}-\d{6}\.mp4$")
        self.assertFalse(self.output.exists())
        self.assertEqual(caption_path.read_text(encoding="utf-8"), "previous caption\n")
        self.assertIn(
            "new caption",
            unique.with_suffix(".caption.txt").read_text(encoding="utf-8"),
        )

    def test_previews_from_two_renders_share_a_folder(self) -> None:
        preview = self.root / "previews"
        written: list[Path] = []
        encoder = self.committing_encoder(
            written, [b"first-video", b"second-video"]
        )

        self.run_with_encoder(
            encoder,
            "--out", str(self.root / "first.mp4"),
            "--preview", str(preview),
        )
        self.run_with_encoder(
            encoder,
            "--out", str(self.root / "second.mp4"),
            "--preview", str(preview),
        )

        self.assertEqual(
            sorted(path.name for path in preview.glob("*.png")),
            [
                "frame_first_0000.png",
                "frame_first_0001.png",
                "frame_second_0000.png",
                "frame_second_0001.png",
            ],
        )

    def test_real_ffmpeg_smoke_is_optional(self) -> None:
        try:
            ffmpeg, ffprobe = require_ffmpeg()
        except StudioError as exc:
            self.skipTest(str(exc))

        from studio_common import encode_video

        output = self.root / "smoke.mp4"
        sidecar_path = output.with_suffix(".json")
        sidecar_data = {"timeline_contract": "one_shot", "seed": 7}
        frames = [
            np.zeros((96, 64, 3), dtype=np.uint8),
            np.full((96, 64, 3), 180, dtype=np.uint8),
        ]
        encode_video(
            output,
            iter(frames),
            2,
            fps=10,
            width=64,
            height=96,
            crf=18,
            ffmpeg=ffmpeg,
            ffprobe=ffprobe,
            sidecar_path=sidecar_path,
            sidecar_data=sidecar_data,
        )
        self.assertTrue(output.is_file())
        self.assertGreater(output.stat().st_size, 0)
        self.assertEqual(json.loads(sidecar_path.read_text(encoding="utf-8")), sidecar_data)


class ProgressReportTests(unittest.TestCase):
    """The reveal engine throttles progress lines the same way the glyph one does."""

    def _lines(self, frame_count, interval):
        ctx = types.SimpleNamespace(frame_count=frame_count)
        frames = []
        stdout = io.StringIO()
        with mock.patch.object(
            reel, "_compose_frame",
            return_value=np.zeros((2, 2, 3), dtype=np.uint8),
        ), mock.patch.object(reel, "PROGRESS_SECONDS", interval),                 contextlib.redirect_stdout(stdout):
            for frame in reel._frame_iterator(ctx, None):
                frames.append(frame)
        self.assertEqual(len(frames), frame_count)
        return [line.strip() for line in stdout.getvalue().splitlines()]

    def test_a_throttled_render_reports_first_and_last_frame(self) -> None:
        self.assertEqual(self._lines(3, 3600.0), ["frame 0/3", "frame 2/3"])

    def test_an_unthrottled_render_reports_every_frame(self) -> None:
        self.assertEqual(
            self._lines(3, 0.0), ["frame 0/3", "frame 1/3", "frame 2/3"],
        )


class ParallelFrameTests(unittest.TestCase):
    """Concurrent composing must not change a single pixel or the frame order."""

    def test_worker_count_leaves_a_core_and_never_exceeds_the_frames(self) -> None:
        cpu = os.cpu_count() or 1
        expected = max(1, min(reel.MAX_FRAME_WORKERS, cpu - 1))
        self.assertEqual(reel.default_frame_workers(), expected)
        self.assertEqual(reel.default_frame_workers(1), 1)

    def test_a_pool_composes_byte_identical_frames_in_order(self) -> None:
        ctx = make_context(frame_count=3)
        serial = [frame.tobytes() for frame in reel._frame_iterator(ctx, None)]
        parallel = [
            frame.tobytes()
            for frame in reel._frame_iterator(ctx, None, workers=3)
        ]
        self.assertEqual(len(parallel), 3)
        self.assertEqual(parallel, serial)

    def test_a_pool_shuts_down_when_the_consumer_stops(self) -> None:
        calls = []

        def counting_compose(ctx, index):
            calls.append(index)
            return np.zeros((2, 2, 3), dtype=np.uint8)

        ctx = make_context(frame_count=40)
        with mock.patch.object(reel, "_compose_frame", counting_compose):
            frames = reel._frame_iterator(ctx, None, workers=3)
            self.assertIsNotNone(next(frames))
            frames.close()
        self.assertLessEqual(len(calls), 6)


if __name__ == "__main__":
    unittest.main()
