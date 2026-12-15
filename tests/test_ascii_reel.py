"""Synthetic regression tests for the glyph reel renderer."""

from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import time
import types
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import ascii_reel as reel
from look import PRESETS, Look, look_from_values
from studio_common import (
    CUTOUT_CACHE_VERSION, CUTOUT_MODEL_NAME, FPS, H, SAFE_BOTTOM, SAFE_TOP, W,
    cutout_cache_signature, file_sha256, font_descriptor, normalize_luminance,
)


ROOT = Path(__file__).resolve().parents[1]


def frame_hash(frame):
    return hashlib.sha256(frame.tobytes()).hexdigest()


def font_metadata(context):
    return dict(context.font) if context.font is not None else None


def synthetic_portrait():
    """A deterministic, private-data-free tonal test image."""
    image = Image.new("RGB", (240, 320), (8, 6, 10))
    draw = ImageDraw.Draw(image)
    for y in range(320):
        shade = int(18 + 42 * y / 319)
        draw.line((0, y, 239, y), fill=(shade, max(0, shade - 9), max(0, shade - 17)))
    draw.ellipse((58, 34, 182, 202), fill=(176, 126, 83))
    draw.ellipse((83, 67, 157, 161), fill=(224, 190, 145))
    draw.rectangle((92, 86, 108, 94), fill=(25, 18, 15))
    draw.rectangle((134, 86, 150, 94), fill=(25, 18, 15))
    draw.arc((101, 112, 143, 147), 15, 165, fill=(93, 37, 31), width=4)
    draw.polygon(((28, 318), (77, 191), (120, 318)), fill=(123, 37, 31))
    draw.polygon(((120, 318), (164, 188), (218, 318)), fill=(31, 78, 91))
    return image.resize((W, H), Image.Resampling.LANCZOS)


def tiny_subject():
    image = Image.new("RGB", (W, H), (0, 0, 0))
    patch = np.zeros((48, 32, 3), dtype=np.uint8)
    for x in range(32):
        value = int(25 + 210 * x / 31)
        patch[:, x] = (value, value, value)
    image.paste(Image.fromarray(patch), ((W - 32) // 2, (H - 48) // 2))
    return image


def write_synthetic(path, color, size=(40, 80), orientation=None):
    image = Image.new("RGB", size, color)
    exif = None
    if orientation is not None:
        exif = Image.Exif()
        exif[274] = orientation
    image.save(path, exif=exif)


class GlyphRendererTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = synthetic_portrait()
        cls.context = reel.build_context(cls.source, frame_count=23, seed=1234)

    def test_deterministic_random_access_hashes(self):
        indices = (0, 1, 8, 16, 22)
        direct = {index: frame_hash(reel.render_frame(index, self.context)) for index in indices}
        for index in (15, 2, 10, 3, 21):
            reel.render_frame(index, self.context)
        random_access = {
            index: frame_hash(reel.render_frame(index, self.context)) for index in indices
        }
        self.assertEqual(direct, random_access)
        self.assertEqual(len(set(direct.values())), len(indices))

    def test_seed_changes_particle_shimmer_and_grain_output(self):
        other = reel.build_context(self.source, frame_count=23, seed=1235)
        self.assertNotEqual(
            frame_hash(reel.render_frame(8, self.context)),
            frame_hash(reel.render_frame(8, other)),
        )

    def test_context_builds_font_once_and_records_its_descriptor(self):
        font = reel.load_font(reel.FONT_NAMES, reel.CH)
        descriptor = font_descriptor(font)
        with mock.patch.object(reel, "load_font", return_value=font) as load, \
                mock.patch.object(reel, "build_atlas", wraps=reel.build_atlas) as atlas, \
                mock.patch.object(reel, "font_descriptor", return_value=descriptor) as describe:
            context = reel.build_context(self.source, frame_count=1)
        load.assert_called_once_with(reel.FONT_NAMES, reel.CH)
        atlas.assert_called_once_with(font, cell_width=reel.CW, cell_height=reel.CH)
        describe.assert_called_once_with(font)
        self.assertEqual(font_metadata(context), descriptor)
        compatible_atlas = reel.build_atlas()
        self.assertEqual(compatible_atlas.shape, (len(reel.CHARSET), reel.CH, reel.CW))
        np.testing.assert_array_equal(context.atlas, compatible_atlas)

    def test_bloom_inplace_arithmetic_matches_original_pixel_for_pixel(self):
        yy, xx = np.ogrid[0:H, 0:W]
        frame = np.empty((H, W, 3), dtype=np.uint8)
        frame[..., 0] = (xx // 3 % 256).astype(np.uint8)
        frame[..., 1] = (yy // 5 % 256).astype(np.uint8)
        frame[..., 2] = ((xx + yy) // 7 % 256).astype(np.uint8)

        image = Image.fromarray(frame)
        narrow = image.filter(ImageFilter.GaussianBlur(4))
        wide = image.resize((W // 2, H // 2), Image.Resampling.BILINEAR).filter(
            ImageFilter.GaussianBlur(10)
        ).resize((W, H), Image.Resampling.BILINEAR)
        a = np.asarray(image, np.float32)
        g1 = np.asarray(narrow, np.float32)
        g2 = np.asarray(wide, np.float32)
        expected = 255 - (255 - a) * (255 - g1 * 0.55) / 255
        expected = 255 - (255 - expected) * (255 - g2 * 0.35) / 255
        np.testing.assert_array_equal(reel.bloom(frame), expected)

    def test_glyph_composition_uses_preallocated_output_without_visual_change(self):
        grid = reel.Grid(
            cols=3, rows=2, cell_width=2, cell_height=4,
            glyph_width=6, glyph_height=8, offset_y=0,
        )
        atlas = np.linspace(
            0.0, 1.0, len(reel.CHARSET) * 4 * 2, dtype=np.float32
        ).reshape(len(reel.CHARSET), 4, 2)
        chars = np.arange(6, dtype=np.int16).reshape(2, 3)
        tint = np.linspace(0.1, 0.9, 18, dtype=np.float32).reshape(2, 3, 3)
        expected = (
            atlas[chars][..., None] * tint[:, :, None, None, :]
        ).transpose(0, 2, 1, 3, 4).reshape(8, 6, 3)

        multiply = np.multiply
        with mock.patch.object(reel.np, "multiply", wraps=multiply) as guarded:
            actual = reel._compose_glyphs(atlas, chars, tint, grid)
        self.assertIn("out", guarded.call_args.kwargs)
        self.assertIsNotNone(guarded.call_args.kwargs["out"])
        self.assertEqual(
            guarded.call_args.kwargs["out"].shape, (2, 3, 4, 2, 3)
        )
        np.testing.assert_array_equal(actual, expected)

    def test_context_is_resolved_frozen_and_has_no_mutable_globals(self):
        for name in ("VIGNETTE", "HAZE", "NORM", "DUR"):
            self.assertFalse(hasattr(reel, name), name)
        tree = ast.parse((ROOT / "ascii_reel.py").read_text(encoding="utf-8"))
        self.assertFalse(any(isinstance(node, ast.Global) for node in ast.walk(tree)))
        with self.assertRaises(FrozenInstanceError):
            self.context.seed = 99
        for array in (
            self.context.atlas,
            self.context.coordinates.aura,
            self.context.coordinates.band_position,
            self.context.coordinates.vignette,
            self.context.coordinates.haze,
            self.context.coordinates.camera_zooms,
            self.context.particles.ember_phase,
            self.context.particles.shimmer_phase,
            self.context.particles.grain_keys,
        ):
            self.assertFalse(array.flags.writeable)
        for array in (
            self.context.atlas,
            self.context.coordinates.aura,
            self.context.coordinates.band_position,
            self.context.coordinates.vignette,
            self.context.coordinates.haze,
            self.context.coordinates.camera_zooms,
            self.context.particles.ember_phase,
            self.context.particles.ember_x0,
            self.context.particles.shimmer_phase,
        ):
            self.assertEqual(array.dtype, np.float32)

        source_before = self.context.source.tobytes()
        atlas_before = self.context.atlas.tobytes()
        haze_before = self.context.coordinates.haze.tobytes()
        reel.render_frame(4, self.context)
        self.assertEqual(self.context.source.tobytes(), source_before)
        self.assertEqual(self.context.atlas.tobytes(), atlas_before)
        self.assertEqual(self.context.coordinates.haze.tobytes(), haze_before)

    def test_analytic_endpoint_equality_and_float32_grain(self):
        context = self.context
        total = context.timing.frame_count
        np.testing.assert_array_equal(reel.render_frame(0, context), reel.render_frame(total, context))
        np.testing.assert_array_equal(reel.render_frame(0, context), reel.render_frame(2 * total, context))
        self.assertAlmostEqual(context.timing.duration, total / FPS)
        self.assertTrue(np.issubdtype(context.particles.ember_travel_cycles.dtype, np.integer))
        self.assertTrue(np.issubdtype(context.particles.ember_wobble_cycles.dtype, np.integer))
        grain = reel._grain(context, 0)
        self.assertEqual(grain.dtype, np.float32)
        self.assertEqual(grain.shape, (H, W, 1))
        np.testing.assert_array_equal(grain, reel._grain(context, total))

        coordinates = context.coordinates
        hashed = np.bitwise_xor(
            coordinates.grain_y[:, None], coordinates.grain_x[None, :]
        )
        hashed ^= context.particles.grain_keys[0]
        hashed ^= hashed >> np.uint32(16)
        hashed *= np.uint32(0x7FEB352D)
        hashed ^= hashed >> np.uint32(15)
        hashed *= np.uint32(0x846CA68B)
        hashed ^= hashed >> np.uint32(16)
        reference = hashed.astype(np.float32)
        reference *= np.float32(2.0 * (3.0 ** 0.5) / 4294967295.0)
        reference -= np.float32(1.0)
        np.testing.assert_array_equal(grain, reference[..., None])

        # The periodized band is continuous across the 1.0 -> 0.0 seam.
        def band_at(phase):
            delta = context.coordinates.band_position - phase
            return (np.exp(-(delta * delta) / 0.006)
                    + np.exp(-((delta - 1.0) ** 2) / 0.006)
                    + np.exp(-((delta + 1.0) ** 2) / 0.006))

        np.testing.assert_allclose(band_at(0.0), band_at(1.0), atol=1e-6, rtol=0)
        np.testing.assert_allclose(
            band_at(1.0 - 1e-5), band_at(1.0 + 1e-5), atol=5e-4, rtol=0
        )

    def test_custom_duration_loop_behavior(self):
        for frame_count in (1, 6, 23):
            with self.subTest(frame_count=frame_count):
                context = reel.build_context(
                    self.source, frame_count=frame_count, seed=77
                )
                self.assertEqual(context.timing.frame_count, frame_count)
                self.assertAlmostEqual(context.timing.duration, frame_count / FPS)
                np.testing.assert_array_equal(
                    reel.render_frame(0, context),
                    reel.render_frame(frame_count, context),
                )
                if frame_count > 1:
                    self.assertFalse(
                        np.array_equal(
                            reel.render_frame(0, context),
                            reel.render_frame(frame_count // 2, context),
                        )
                    )

    def test_default_look_matches_an_explicit_default_context(self):
        context = reel.build_context(
            self.source, frame_count=23, seed=1234, look=Look()
        )
        self.assertEqual(context.look, Look())
        for index in (0, 7, 22):
            np.testing.assert_array_equal(
                reel.render_frame(index, context),
                reel.render_frame(index, self.context),
            )

    def test_pan_values_are_ignored_without_a_pan_camera(self):
        context = reel.build_context(
            self.source, frame_count=23, seed=1234,
            look=look_from_values({"pan_x": "0.19", "pan_y": "0.19"}),
        )
        np.testing.assert_array_equal(
            reel.render_frame(7, context),
            reel.render_frame(7, self.context),
        )

    def test_reveal_is_off_by_default_and_completes_on_time(self):
        self.assertIsNone(self.context.reveal)
        reveal = reel.build_context(
            self.source, frame_count=23, seed=1234,
            reveal_seconds=0.5, focus=(0.5, 0.36),
        )
        self.assertIsNotNone(reveal.reveal)
        self.assertEqual(reveal.reveal.frame_count, 15)
        self.assertAlmostEqual(reveal.reveal.seconds, 0.5)
        self.assertEqual(reveal.reveal.focus, (0.5, 0.36))
        self.assertFalse(reveal.reveal.distance.flags.writeable)
        self.assertEqual(reveal.reveal.distance.dtype, np.float32)

        first = reel.render_frame(0, reveal)
        self.assertLess(float(first.mean()), 1.0)
        self.assertFalse(np.array_equal(first, reel.render_frame(0, self.context)))
        self.assertFalse(np.array_equal(
            reel.render_frame(7, reveal), reel.render_frame(7, self.context)
        ))
        np.testing.assert_array_equal(
            reel.render_frame(15, reveal), reel.render_frame(15, self.context)
        )

    def test_reveal_works_with_every_look_preset(self):
        for name in PRESETS:
            with self.subTest(preset=name):
                resolved = look_from_values({"look": name})
                normal = reel.build_context(
                    self.source, frame_count=23, seed=1234, look=resolved,
                )
                reveal = reel.build_context(
                    self.source, frame_count=23, seed=1234, look=resolved,
                    reveal_seconds=0.5, focus=(0.5, 0.36),
                )
                np.testing.assert_array_equal(
                    reel.render_frame(15, reveal),
                    reel.render_frame(15, normal),
                )
                self.assertLess(float(reel.render_frame(0, reveal).mean()), 1.0)

    def test_reveal_focus_orders_the_front(self):
        top = reel.build_context(
            self.source, frame_count=23, seed=1234,
            reveal_seconds=0.5, focus=(0.5, 0.20),
        )
        bottom = reel.build_context(
            self.source, frame_count=23, seed=1234,
            reveal_seconds=0.5, focus=(0.5, 0.80),
        )
        self.assertFalse(np.array_equal(
            reel.render_frame(7, top), reel.render_frame(7, bottom)
        ))

    def test_reveal_rejects_invalid_duration_and_focus(self):
        for seconds in (-0.1, 61.0, float("nan"), float("inf")):
            with self.subTest(seconds=seconds):
                with self.assertRaises(reel.StudioError):
                    reel.build_context(
                        self.source, frame_count=6, seed=1, reveal_seconds=seconds,
                    )
        for focus in ((1.5, 0.5), (0.5, -0.1), (float("nan"), 0.5)):
            with self.subTest(focus=focus):
                with self.assertRaises(reel.StudioError):
                    reel.build_context(
                        self.source, frame_count=6, seed=1,
                        reveal_seconds=0.5, focus=focus,
                    )

    def test_look_controls_change_the_frame(self):
        def frame_for(**values):
            context = reel.build_context(
                self.source, frame_count=23, seed=1234,
                look=look_from_values(values),
            )
            return reel.render_frame(7, context)

        default = frame_for()
        for values in (
            {"aura": "70,170,255"},
            {"aura": "off"},
            {"light": "off"},
            {"sparks": "0"},
            {"bloom": "0"},
            {"grain": "0"},
            {"vignette": "0"},
            {"flicker": "0"},
            {"camera": "still"},
        ):
            with self.subTest(values=values):
                self.assertFalse(np.array_equal(default, frame_for(**values)))

    def test_glowless_look_leaves_empty_cells_black(self):
        look = look_from_values({"glow": "off", "vignette": "0", "grain": "0"})
        context = reel.build_context(
            self.source, frame_count=23, seed=1234, look=look
        )
        frame = reel.render_frame(0, context)
        self.assertEqual(int(frame[:150, :150].max()), 0)
        self.assertFalse(np.array_equal(frame, reel.render_frame(0, self.context)))

    def test_spark_count_sizes_particles(self):
        context = reel.build_context(
            self.source, frame_count=6, seed=3,
            look=look_from_values({"sparks": "3"}),
        )
        self.assertEqual(context.particles.ember_phase.size, 3)
        self.assertEqual(context.particles.ember_travel_cycles.size, 3)
        empty = reel.build_context(
            self.source, frame_count=6, seed=3,
            look=look_from_values({"sparks": "0"}),
        )
        self.assertEqual(empty.particles.ember_phase.size, 0)
        self.assertEqual(reel.render_frame(0, empty).shape, (H, W, 3))

    def test_pan_camera_is_loop_safe_and_has_crop_headroom(self):
        for frame_count in (1, 6, 23):
            with self.subTest(frame_count=frame_count):
                context = reel.build_context(
                    self.source, frame_count=frame_count, seed=77,
                    look=look_from_values({
                        "camera": "both",
                        "pan_x": "0.03",
                        "pan_y": "0.04",
                        "pan_cycles": "2",
                    }),
                )
                np.testing.assert_array_equal(
                    reel.render_frame(0, context),
                    reel.render_frame(frame_count, context),
                )
                expected_zoom = max(1 / (1 - 2 * 0.03), 1 / (1 - 2 * 0.04))
                self.assertGreaterEqual(
                    float(context.coordinates.camera_zooms.min()), expected_zoom
                )
                self.assertFalse(context.coordinates.camera_pans_x.flags.writeable)
                self.assertFalse(context.coordinates.camera_pans_y.flags.writeable)
                if frame_count > 1:
                    self.assertFalse(np.array_equal(
                        reel.render_frame(0, context),
                        reel.render_frame(frame_count // 2, context),
                    ))

    def test_look_state_is_frozen_and_read_only(self):
        self.assertIsInstance(self.context.look, Look)
        with self.assertRaises(FrozenInstanceError):
            self.context.look = Look()
        with self.assertRaises(FrozenInstanceError):
            self.context.look.camera = "pan"
        for array in (
            self.context.colours.aura,
            self.context.colours.band,
            self.context.colours.spark,
        ):
            self.assertFalse(array.flags.writeable)
            self.assertEqual(array.dtype, np.float32)

    def test_resolution_contract_full_versus_arbitrary_preview(self):
        full = reel.resolve_frame_count(seconds=2.5, frames=0)
        self.assertEqual(full["frames"], 75)
        self.assertEqual(full["requested_seconds"], 2.5)
        self.assertEqual(full["resolved_seconds"], 2.5)
        self.assertTrue(full["is_full"])
        self.assertIn("full", full["render_kind"])

        explicit_full = reel.resolve_frame_count(seconds=2.5, frames=75)
        self.assertTrue(explicit_full["is_full"])
        self.assertEqual(explicit_full["render_kind"], full["render_kind"])

        preview = reel.resolve_frame_count(seconds=2.5, frames=7)
        self.assertEqual(preview["frames"], 7)
        self.assertFalse(preview["is_full"])
        self.assertIn("preview", preview["render_kind"])
        self.assertAlmostEqual(preview["resolved_seconds"], 7 / FPS)

    def test_tiny_subject_retains_tonal_variation(self):
        source = tiny_subject()
        normalization = reel._normalization_from_source(source, None, reel._grid())
        self.assertGreater(normalization.sample_count, 1)
        self.assertLess(normalization.sample_count, 200)
        self.assertEqual(normalization.sample_source, "luminance_threshold")
        self.assertGreater(normalization.hi, normalization.lo)
        samples = reel.sample_cells(source, 1.0)
        lum = reel.luminance(np.clip(samples, 0, 1) ** 0.75)
        normalized = normalize_luminance(lum, normalization.lo, normalization.hi)
        self.assertGreater(float(np.ptp(normalized)), 0.5)

    def test_uniform_nonblack_subject_is_not_blank(self):
        source = Image.new("RGB", (W, H), (128, 128, 128))
        normalization = reel._normalization_from_source(source, None, reel._grid())
        self.assertGreater(normalization.hi, normalization.lo)
        samples = reel.sample_cells(source, 1.0)
        lum = reel.luminance(np.clip(samples, 0, 1) ** 0.75)
        normalized = normalize_luminance(lum, normalization.lo, normalization.hi)
        self.assertGreater(float(normalized.mean()), 0.25)

        context = reel.build_context(source, frame_count=1, seed=5)
        frame = reel.render_frame(0, context)
        center = frame[H // 4:3 * H // 4, W // 4:3 * W // 4]
        self.assertGreater(int(center.max()), 80)
        self.assertGreater(float(center.std()), 5.0)

    def test_key_mode_exif_orientation_preview_and_sidecar(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "oriented.jpg"
            write_synthetic(source, (190, 40, 30), orientation=6)
            output = root / "reel.mp4"
            preview = root / "preview"
            observed = {}

            def fake_encode(
                path, frames, frame_count, *, sidecar_path=None,
                sidecar_data=None, **kwargs,
            ):
                self.assertIsNotNone(sidecar_path)
                self.assertIsNotNone(sidecar_data)
                self.assertEqual(sidecar_path, path.with_suffix(".json"))
                self.assertFalse(sidecar_path.exists())
                self.assertNotIn("wrote", stdout.getvalue())
                observed["frame_count"] = frame_count
                observed["kwargs"] = kwargs
                observed["sidecar_path"] = sidecar_path
                observed["sidecar_data"] = sidecar_data
                observed["frames"] = list(frames)
                # The renderer must not stage the sidecar itself; the encoder
                # receives it and commits the pair only after consuming frames.
                self.assertFalse(sidecar_path.exists())
                Path(path).write_bytes(b"mock-mp4")
                sidecar_path.write_text(
                    json.dumps(sidecar_data, ensure_ascii=False, allow_nan=False),
                    encoding="utf-8",
                )

            stdout, stderr = io.StringIO(), io.StringIO()
            with mock.patch.object(reel, "require_ffmpeg", return_value=("ffmpeg", "ffprobe")), \
                    mock.patch.object(reel, "encode_video", side_effect=fake_encode), \
                    mock.patch.object(reel, "fit_subject", wraps=reel.fit_subject) as fit, \
                    mock.patch.object(reel, "build_context", wraps=reel.build_context) as build, \
                    contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                result = reel.main([
                    str(source), "-o", str(output), "--frames", "1",
                    "--preview", str(preview), "--seed", "912",
                    "--reveal", "0.5",
                ])

            self.assertEqual(result, 0, stderr.getvalue())
            self.assertIn("config:", stdout.getvalue())
            self.assertIn("wrote", stdout.getvalue())
            self.assertEqual(observed["frame_count"], 1)
            self.assertEqual(observed["kwargs"]["width"], W)
            self.assertEqual(observed["kwargs"]["height"], H)
            self.assertEqual(observed["sidecar_path"], output.with_suffix(".json"))
            self.assertEqual(observed["sidecar_data"]["engine"], "ascii_reel")
            self.assertEqual(fit.call_args.args[0].size, (80, 40))
            self.assertEqual(fit.call_args.kwargs, {"margin": 0.06, "safe_area": True})
            self.assertIsNone(build.call_args.kwargs["mask"])
            self.assertEqual(
                sorted(path.name for path in preview.glob("*.png")),
                ["frame_reel_0000.png"],
            )
            with Image.open(preview / "frame_reel_0000.png") as image:
                self.assertEqual(image.size, (W, H))

            sidecar = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
            self.assertEqual(sidecar["engine"], "ascii_reel")
            self.assertEqual(sidecar["style"], "glyph")
            self.assertEqual(sidecar["engine_sha256"], file_sha256(ROOT / "ascii_reel.py"))
            self.assertEqual(sidecar["shared_sha256"], file_sha256(ROOT / "studio_common.py"))
            self.assertEqual(sidecar["font"], font_metadata(self.context))
            self.assertEqual(sidecar["source"]["basename"], source.name)
            self.assertEqual(len(sidecar["source"]["sha256"]), 64)
            self.assertEqual(sidecar["source"]["oriented_size"], [80, 40])
            self.assertEqual(sidecar["seed"], 912)
            self.assertIs(type(sidecar["seed"]), int)
            self.assertEqual(sidecar["resolved_seed"], 912)
            self.assertIs(type(sidecar["resolved_seed"]), int)
            self.assertEqual(sidecar["requested_frames"], 1)
            self.assertEqual(sidecar["frames"], 1)
            self.assertIs(type(sidecar["frames"]), int)
            self.assertEqual(sidecar["resolved_frames"], 1)
            self.assertFalse(sidecar["is_full"])
            self.assertIn("preview", sidecar["render_kind"])
            self.assertAlmostEqual(sidecar["resolved_seconds"], 1 / FPS)
            self.assertEqual(sidecar["crf"], 18)
            self.assertEqual(sidecar["safe_area_bounds"], {
                "top_fraction": SAFE_TOP,
                "bottom_fraction": 1.0 - SAFE_BOTTOM,
                "y0": round(SAFE_TOP * H),
                "y1": round(SAFE_BOTTOM * H),
            })
            self.assertLess(sidecar["safe_area_bounds"]["y0"], sidecar["safe_area_bounds"]["y1"])
            self.assertIsNone(sidecar["cache_key"])
            self.assertIsNone(sidecar["cache_version"])
            self.assertIsNone(sidecar["cache_algorithm_version"])
            self.assertIn("lo", sidecar["normalization"])
            self.assertIn("sample_count", sidecar["normalization"])
            self.assertEqual(sidecar["look"]["camera"], "breath")
            self.assertEqual(sidecar["look"]["glow"], "auto")
            self.assertEqual(sidecar["look"]["spark_count"], 55)
            self.assertEqual(sidecar["look"]["aura_color"], [0.9, 0.1, 0.07])
            self.assertEqual(sidecar["look_source"], {"preset": None, "file": None})
            self.assertEqual(sidecar["parameters"]["camera"]["mode"], "breath")
            self.assertEqual(sidecar["parameters"]["ember_count"],
                             sidecar["look"]["spark_count"])
            self.assertEqual(sidecar["reveal"]["seconds"], 0.5)
            self.assertEqual(sidecar["reveal"]["frames"], 15)
            self.assertEqual(sidecar["reveal"]["focus"], [0.5, 0.36])
            self.assertFalse(sidecar["reveal"]["seamless_loop"])
            self.assertNotIn(str(source.resolve()), json.dumps(sidecar))

    def test_seed_is_resolved_to_a_nonnegative_integer(self):
        for value in (True, False, np.bool_(True), 1.0, 1.5, "12", None, -1):
            with self.subTest(value=value):
                with self.assertRaises(reel.StudioError):
                    reel._resolve_seed(value)
        resolved = reel._resolve_seed(np.int64(1234))
        self.assertEqual(resolved, 1234)
        self.assertIs(type(resolved), int)

    def test_rembg_uses_one_explicit_u2net_session_with_legacy_fallback(self):
        source = Image.new("RGB", (3, 2), (20, 40, 60))
        remove_calls = []
        session_calls = []
        sessions = []

        def new_session(model_name):
            session = object()
            session_calls.append(model_name)
            sessions.append(session)
            return session

        def modern_remove(image, *, session):
            remove_calls.append((image.size, session))
            return image

        modern_module = types.ModuleType("rembg")
        modern_module.remove = modern_remove
        modern_module.new_session = new_session
        reel._rembg_session.cache_clear()
        with mock.patch.dict(sys.modules, {"rembg": modern_module}):
            result = reel._remove_background(source)
            reel._remove_background(source)
        self.assertEqual(result.mode, "RGBA")
        # One session for the whole process, built from the shared model name.
        self.assertEqual(session_calls, [CUTOUT_MODEL_NAME])
        self.assertEqual(remove_calls, [((3, 2), sessions[0]), ((3, 2), sessions[0])])

        legacy_calls = []

        def legacy_remove(image):
            legacy_calls.append(image.size)
            return image

        legacy_module = types.ModuleType("rembg")
        legacy_module.remove = legacy_remove
        legacy_module.new_session = new_session
        reel._rembg_session.cache_clear()
        with mock.patch.dict(sys.modules, {"rembg": legacy_module}):
            result = reel._remove_background(source)
        self.assertEqual(result.mode, "RGBA")
        self.assertEqual(legacy_calls, [(3, 2)])

        # A model failure propagates; it is never retried as a bad keyword.
        failing_calls = []

        def failing_remove(image, *, session):
            failing_calls.append(session)
            raise TypeError("model failed")

        failing_module = types.ModuleType("rembg")
        failing_module.remove = failing_remove
        failing_module.new_session = new_session
        reel._rembg_session.cache_clear()
        with mock.patch.dict(sys.modules, {"rembg": failing_module}):
            with self.assertRaisesRegex(TypeError, "model failed"):
                reel._remove_background(source)
        self.assertEqual(len(failing_calls), 1)

    def test_invalid_arguments_fail_before_ffmpeg_or_image_processing(self):
        cases = (
            ["--seconds", "0"], ["--seconds", "nan"], ["--seconds", "inf"],
            ["--frames", "-1"], ["--margin", "-0.01"], ["--margin", "1"],
            ["--margin", "nan"], ["--crf", "-1"], ["--crf", "52"],
            ["--seed", "-1"], ["--seed", "true"], ["--seed", "1.5"],
            ["--safe-area", "maybe"],
            ["--aura", "nope"], ["--aura-strength", "3"], ["--aura-cycles", "25"],
            ["--light", "#fff"], ["--light-strength", "-1"], ["--sparks", "-1"],
            ["--sparks", "201"], ["--spark-color", "1,2"], ["--bloom", "2.1"],
            ["--flicker", "1.1"], ["--vignette", "-0.1"], ["--grain", "2.1"],
            ["--camera", "orbit"], ["--zoom", "0.31"], ["--pan-x", "0.21"],
            ["--pan-y", "-0.21"], ["--pan-cycles", "0"], ["--glow", "maybe"],
            ["--look", "no-such-look"],
            ["--spark", "1"],
            ["--reveal", "-0.1"], ["--reveal", "nan"], ["--reveal", "inf"],
            ["--reveal", "61"], ["--focus", "0.5"], ["--focus", "0.5,1.2"],
            ["--focus", "nan,0.5"],
        )
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.png"
            write_synthetic(source, (100, 120, 140), size=(20, 30))
            for extra in cases:
                with self.subTest(extra=extra):
                    stdout, stderr = io.StringIO(), io.StringIO()
                    with mock.patch.object(reel, "require_ffmpeg") as require, \
                            mock.patch.object(reel, "load_rgba") as load, \
                            contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                        result = reel.main([str(source), "-o", str(root / "out.mp4"), *extra])
                    self.assertNotEqual(result, 0)
                    self.assertIn("error:", stderr.getvalue())
                    self.assertNotIn("wrote", stdout.getvalue())
                    require.assert_not_called()
                    load.assert_not_called()

            for output in (root / "out.mov", root / "out"):
                with self.subTest(output=output.name):
                    stderr = io.StringIO()
                    with mock.patch.object(reel, "require_ffmpeg") as require, \
                            contextlib.redirect_stderr(stderr):
                        result = reel.main([str(source), "-o", str(output)])
                    self.assertNotEqual(result, 0)
                    self.assertIn(".mp4", stderr.getvalue())
                    require.assert_not_called()

    def test_ffmpeg_preflight_precedes_image_loading(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.png"
            write_synthetic(source, (100, 120, 140), size=(20, 30))
            stderr = io.StringIO()
            with mock.patch.object(reel, "require_ffmpeg", side_effect=reel.StudioError("ffmpeg missing")), \
                    mock.patch.object(reel, "load_rgba") as load, \
                    contextlib.redirect_stderr(stderr):
                result = reel.main([str(source), "-o", str(root / "out.mp4")])
            self.assertNotEqual(result, 0)
            self.assertIn("error: ffmpeg missing", stderr.getvalue())
            load.assert_not_called()

    def test_encode_failure_preserves_previous_output_and_sidecar(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.png"
            write_synthetic(source, (100, 120, 140), size=(20, 30))
            output = root / "out.mp4"
            sidecar_path = output.with_suffix(".json")
            output.write_bytes(b"previous-mp4")
            sidecar_path.write_text('{"previous": true}', encoding="utf-8")
            stdout, stderr = io.StringIO(), io.StringIO()
            with mock.patch.object(reel, "require_ffmpeg", return_value=("ffmpeg", "ffprobe")), \
                    mock.patch.object(reel, "encode_video", side_effect=reel.StudioError("encode failed")) as encode, \
                    contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                result = reel.main([
                    str(source), "-o", str(output), "--frames", "1", "--overwrite",
                ])
            self.assertNotEqual(result, 0)
            self.assertIn("error: encode failed", stderr.getvalue())
            self.assertNotIn("wrote", stdout.getvalue())
            self.assertEqual(output.read_bytes(), b"previous-mp4")
            self.assertEqual(json.loads(sidecar_path.read_text(encoding="utf-8")), {"previous": True})
            self.assertEqual(encode.call_args.kwargs["sidecar_path"], sidecar_path)
            self.assertEqual(encode.call_args.kwargs["sidecar_data"]["engine"], "ascii_reel")

            new_output = root / "new.mp4"
            with mock.patch.object(reel, "require_ffmpeg", return_value=("ffmpeg", "ffprobe")), \
                    mock.patch.object(reel, "encode_video", side_effect=reel.StudioError("encode failed")), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                new_result = reel.main([str(source), "-o", str(new_output), "--frames", "1"])
            self.assertNotEqual(new_result, 0)
            self.assertFalse(new_output.exists())
            self.assertFalse(new_output.with_suffix(".json").exists())

    def test_keyboard_interrupt_returns_130_without_success_message(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.png"
            write_synthetic(source, (100, 120, 140), size=(20, 30))
            stdout, stderr = io.StringIO(), io.StringIO()
            with mock.patch.object(reel, "require_ffmpeg", return_value=("ffmpeg", "ffprobe")), \
                    mock.patch.object(reel, "encode_video", side_effect=KeyboardInterrupt), \
                    contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                result = reel.main([str(source), "-o", str(root / "out.mp4"), "--frames", "1"])
            self.assertEqual(result, 130)
            self.assertIn("error: interrupted", stderr.getvalue())
            self.assertNotIn("wrote", stdout.getvalue())

    def test_auto_cache_is_content_addressed_and_uses_oriented_full_resolution(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "same.png"
            output_dir = root / "renders"
            callback_sizes = []

            def identity_cutout(image):
                callback_sizes.append(image.size)
                return image

            def fake_encode(
                path, frames, frame_count, *, sidecar_path=None,
                sidecar_data=None, **kwargs,
            ):
                self.assertIsNotNone(sidecar_path)
                self.assertIsNotNone(sidecar_data)
                self.assertEqual(sidecar_path, path.with_suffix(".json"))
                self.assertFalse(sidecar_path.exists())
                list(frames)
                self.assertFalse(sidecar_path.exists())
                Path(path).write_bytes(b"mock-mp4")
                sidecar_path.write_text(
                    json.dumps(sidecar_data, ensure_ascii=False, allow_nan=False),
                    encoding="utf-8",
                )

            with mock.patch.object(reel, "require_ffmpeg", return_value=("ffmpeg", "ffprobe")), \
                    mock.patch.object(reel, "encode_video", side_effect=fake_encode), \
                    mock.patch.object(reel, "load_rgba") as load, \
                    mock.patch.object(reel, "_remove_background", side_effect=identity_cutout):
                write_synthetic(source, (200, 30, 20), orientation=6)
                first = reel.main([
                    str(source), "-o", str(output_dir / "first.mp4"),
                    "--frames", "1", "--bg", "auto",
                ])
                write_synthetic(source, (20, 40, 210), orientation=6)
                second = reel.main([
                    str(source), "-o", str(output_dir / "second.mp4"),
                    "--frames", "1", "--bg", "auto",
                ])

            self.assertEqual(first, 0)
            self.assertEqual(second, 0)
            load.assert_not_called()
            self.assertEqual(callback_sizes, [(80, 40), (80, 40)])
            first_sidecar = json.loads(
                (output_dir / "first.json").read_text(encoding="utf-8")
            )
            second_sidecar = json.loads(
                (output_dir / "second.json").read_text(encoding="utf-8")
            )
            self.assertIsNotNone(first_sidecar["cache_key"])
            self.assertNotEqual(first_sidecar["cache_key"], second_sidecar["cache_key"])
            self.assertNotEqual(
                first_sidecar["source"]["sha256"], second_sidecar["source"]["sha256"]
            )
            self.assertEqual(first_sidecar["cache_version"], CUTOUT_CACHE_VERSION)
            self.assertEqual(
                first_sidecar["cache_algorithm_version"], cutout_cache_signature()
            )
            self.assertEqual(
                second_sidecar["cache_algorithm_version"], cutout_cache_signature()
            )
            self.assertEqual(first_sidecar["font"], dict(self.context.font))
            self.assertEqual(first_sidecar["source"]["oriented_size"], [80, 40])
            self.assertEqual(list((output_dir / "cut_cache").rglob("*_fit.png")), [])

    def _render_with_fake(self, source, arguments, payload):
        """Run main() with an encoder that commits ``payload`` and its sidecar."""
        written = []

        def fake_encode(path, frames, frame_count, *, sidecar_path=None,
                        sidecar_data=None, **kwargs):
            written.append(Path(path))
            list(frames)
            Path(path).write_bytes(payload)
            sidecar_path.write_text(
                json.dumps(sidecar_data, ensure_ascii=False, allow_nan=False),
                encoding="utf-8",
            )

        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(reel, "require_ffmpeg", return_value=("ffmpeg", "ffprobe")), \
                mock.patch.object(reel, "encode_video", side_effect=fake_encode), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = reel.main([str(source), *arguments])
        self.assertEqual(result, 0, stderr.getvalue())
        return written[0], stdout.getvalue()

    def test_same_output_gets_a_timestamped_sibling(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.png"
            write_synthetic(source, (90, 120, 140), size=(20, 30))
            output = root / "reel.mp4"
            arguments = ["-o", str(output), "--frames", "1"]

            first_path, _ = self._render_with_fake(source, arguments, b"first-mp4")
            self.assertEqual(first_path, output)
            first_sidecar = output.with_suffix(".json").read_bytes()
            second_path, stdout = self._render_with_fake(
                source, arguments, b"second-mp4"
            )

            self.assertNotEqual(second_path, output)
            self.assertEqual(second_path.parent, output.parent)
            self.assertRegex(second_path.name, r"^reel_\d{8}-\d{6}\.mp4$")
            self.assertEqual(output.read_bytes(), b"first-mp4")
            self.assertEqual(output.with_suffix(".json").read_bytes(), first_sidecar)
            self.assertEqual(second_path.read_bytes(), b"second-mp4")
            self.assertTrue(second_path.with_suffix(".json").is_file())
            self.assertIn(f"wrote {second_path}", stdout)

    def test_overwrite_replaces_the_named_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.png"
            write_synthetic(source, (90, 120, 140), size=(20, 30))
            output = root / "reel.mp4"
            output.write_bytes(b"old-mp4")
            output.with_suffix(".json").write_text(
                '{"previous": true}', encoding="utf-8"
            )

            written, stdout = self._render_with_fake(
                source,
                ["-o", str(output), "--frames", "1", "--overwrite"],
                b"new-mp4",
            )

            self.assertEqual(written, output)
            self.assertEqual(output.read_bytes(), b"new-mp4")
            self.assertEqual(
                json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))["engine"],
                "ascii_reel",
            )
            self.assertIn(f"wrote {output}", stdout)

    def test_caption_collision_forces_a_unique_stem(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.png"
            write_synthetic(source, (90, 120, 140), size=(20, 30))
            output = root / "reel.mp4"
            caption_path = output.with_suffix(".caption.txt")
            caption_path.write_text("previous caption\n", encoding="utf-8")

            written, _ = self._render_with_fake(
                source,
                ["-o", str(output), "--frames", "1", "--caption", "new caption"],
                b"caption-mp4",
            )

            self.assertNotEqual(written, output)
            self.assertRegex(written.name, r"^reel_\d{8}-\d{6}\.mp4$")
            self.assertFalse(output.exists())
            self.assertEqual(
                caption_path.read_text(encoding="utf-8"), "previous caption\n"
            )
            unique_caption = written.with_suffix(".caption.txt")
            self.assertIn(
                "new caption", unique_caption.read_text(encoding="utf-8")
            )

    def test_previews_from_two_renders_share_a_folder(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.png"
            write_synthetic(source, (90, 120, 140), size=(20, 30))
            preview = root / "previews"

            self._render_with_fake(
                source,
                ["-o", str(root / "first.mp4"), "--frames", "1",
                 "--preview", str(preview)],
                b"first-mp4",
            )
            self._render_with_fake(
                source,
                ["-o", str(root / "second.mp4"), "--frames", "1",
                 "--preview", str(preview)],
                b"second-mp4",
            )

            self.assertEqual(
                sorted(path.name for path in preview.glob("*.png")),
                ["frame_first_0000.png", "frame_second_0000.png"],
            )


class ParallelFrameTests(unittest.TestCase):
    """Concurrent frame rendering must not change a single pixel or the order."""

    def test_worker_count_leaves_a_core_and_never_exceeds_the_frames(self):
        cpu = os.cpu_count() or 1
        expected = max(1, min(reel.MAX_FRAME_WORKERS, cpu - 1))
        self.assertEqual(reel.default_frame_workers(), expected)
        self.assertEqual(reel.default_frame_workers(1), 1)
        self.assertEqual(reel.default_frame_workers(2), min(2, expected))

    def test_a_pool_renders_byte_identical_frames_in_order(self):
        context = reel.build_context(synthetic_portrait(), frame_count=3, seed=7)
        serial = [frame.tobytes() for frame in reel._frame_iterator(context, 3, None)]
        parallel = [
            frame.tobytes()
            for frame in reel._frame_iterator(context, 3, None, workers=3)
        ]
        self.assertEqual(len(parallel), 3)
        self.assertEqual(parallel, serial)

    def test_a_pool_stops_rendering_when_the_consumer_walks_away(self):
        calls = []

        def counting_render(index, context):
            time.sleep(0.02)
            calls.append(index)
            return np.zeros((2, 2, 3), dtype=np.uint8)

        with mock.patch.object(reel, "render_frame", counting_render):
            frames = reel._frame_iterator(object(), 40, None, workers=3)
            self.assertIsNotNone(next(frames))
            frames.close()
        # Only the bounded prefetch may have started; never all forty frames.
        time.sleep(0.1)
        self.assertLessEqual(len(calls), 6)

    def test_a_failing_frame_propagates_and_shuts_the_pool_down(self):
        def failing_render(index, context):
            if index == 1:
                raise RuntimeError("frame blew up")
            return np.zeros((2, 2, 3), dtype=np.uint8)

        with mock.patch.object(reel, "render_frame", failing_render):
            with self.assertRaisesRegex(RuntimeError, "frame blew up"):
                list(reel._frame_iterator(object(), 5, None, workers=2))


class ProgressReportTests(unittest.TestCase):
    """The progress line is throttled, but the first and last frame always report."""

    def _lines(self, frame_count, interval):
        frames = []
        stdout = io.StringIO()
        with mock.patch.object(
            reel, "render_frame",
            return_value=np.zeros((2, 2, 3), dtype=np.uint8),
        ), mock.patch.object(reel, "PROGRESS_SECONDS", interval), \
                contextlib.redirect_stdout(stdout):
            for frame in reel._frame_iterator(object(), frame_count, None):
                frames.append(frame)
        self.assertEqual(len(frames), frame_count)
        return [line.strip() for line in stdout.getvalue().splitlines()]

    def test_a_throttled_render_reports_first_and_last_frame(self):
        self.assertEqual(
            self._lines(3, 3600.0), ["frame 0/3", "frame 2/3"],
        )

    def test_an_unthrottled_render_reports_every_frame(self):
        self.assertEqual(
            self._lines(3, 0.0), ["frame 0/3", "frame 1/3", "frame 2/3"],
        )

    def test_a_single_frame_render_reports_once(self):
        self.assertEqual(self._lines(1, 3600.0), ["frame 0/1"])


if __name__ == "__main__":
    unittest.main()
