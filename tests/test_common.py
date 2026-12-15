"""Synthetic regression tests for studio_common (no private assets or CLI args)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import struct
import subprocess
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageFont, ImageOps

import studio_common as sc


def valid_render_args(**changes):
    values = {
        "seconds": 7.0,
        "frames": 0,
        "margin": 0.06,
        "focus": (0.5, 0.4),
        "levels": 5,
        "crf": 18,
        "output": "out/reel.mp4",
    }
    values.update(changes)
    return values


def save_source(path, size=(4, 2), color=(20, 80, 160), orientation=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", size, color)
    kwargs = {}
    if orientation is not None:
        exif = Image.Exif()
        exif[274] = orientation
        kwargs["exif"] = exif
    image.save(path, **kwargs)
    return image


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)


class ValidationTests(unittest.TestCase):
    def test_valid_arguments_and_shared_constants(self):
        sc.validate_render_args(
            **valid_render_args(
                focus=(sc.FOCUS_MIN, sc.FOCUS_MAX), output="reel.MP4"
            )
        )
        # Glyph rendering has neither focus nor contour levels.
        sc.validate_render_args(**valid_render_args(focus=None, levels=None))
        self.assertEqual((sc.W, sc.H, sc.FPS), (1080, 1920, 30))
        self.assertEqual((sc.FOCUS_MIN, sc.FOCUS_MAX), (0.0, 1.0))
        self.assertEqual((sc.MIN_CRF, sc.MAX_CRF), (0, 51))
        self.assertLess(sc.GUI_MIN_SECONDS, sc.GUI_MAX_SECONDS)
        self.assertLess(sc.MIN_CONTOUR_LEVELS, sc.MAX_CONTOUR_LEVELS)

    def test_invalid_render_arguments_are_concise_studio_errors(self):
        cases = [
            ("seconds", 0),
            ("seconds", -1),
            ("seconds", float("nan")),
            ("seconds", float("inf")),
            ("seconds", True),
            ("frames", -1),
            ("frames", 1.0),
            ("frames", True),
            ("margin", -0.01),
            ("margin", 1),
            ("margin", float("nan")),
            ("margin", False),
            ("focus", (0.5,)),
            ("focus", (0.5, 0.4, 0.3)),
            ("focus", "0.5,0.4"),
            ("focus", (float("nan"), 0.4)),
            ("focus", (sc.FOCUS_MIN - 1e-9, 0.4)),
            ("focus", (0.4, sc.FOCUS_MAX + 1e-9)),
            ("focus", (False, 0.4)),
            ("levels", sc.MIN_CONTOUR_LEVELS - 1),
            ("levels", sc.MAX_CONTOUR_LEVELS + 1),
            ("levels", 3.0),
            ("levels", True),
            ("crf", sc.MIN_CRF - 1),
            ("crf", sc.MAX_CRF + 1),
            ("crf", 18.0),
            ("crf", True),
            ("output", "reel.mov"),
            ("output", "reel.mp4.json"),
            ("output", None),
        ]
        for field, value in cases:
            with self.subTest(field=field, value=value):
                with self.assertRaises(sc.StudioError) as caught:
                    sc.validate_render_args(**valid_render_args(**{field: value}))
                self.assertLess(len(str(caught.exception)), 160)

    def test_frame_count_full_preview_and_rounding_contract(self):
        full = sc.resolve_frame_count(7.0, 0)
        self.assertEqual(full["frames"], 210)
        self.assertEqual(full["requested_seconds"], 7.0)
        self.assertEqual(full["resolved_seconds"], 7.0)
        self.assertTrue(full["is_full"])
        self.assertEqual(full["render_kind"], "full")

        explicit_full = sc.resolve_frame_count(1.5, 45)
        self.assertTrue(explicit_full["is_full"])
        preview = sc.resolve_frame_count(1.5, 44)
        self.assertEqual(preview["render_kind"], "preview")
        self.assertAlmostEqual(preview["resolved_seconds"], 44 / 30)

        tiny = sc.resolve_frame_count(0.01, 0)
        self.assertEqual(tiny["frames"], 1)
        self.assertTrue(tiny["is_full"])
        explicit_tiny = sc.resolve_frame_count(0.01, 1)
        self.assertEqual(explicit_tiny["frames"], 1)
        self.assertTrue(explicit_tiny["is_full"])
        self.assertEqual(explicit_tiny["render_kind"], "full")

    def test_frame_count_rejects_invalid_values(self):
        for seconds, frames in ((0, 0), (float("inf"), 0), (1, -1), (1, True)):
            with self.subTest(seconds=seconds, frames=frames):
                with self.assertRaises(sc.StudioError):
                    sc.resolve_frame_count(seconds, frames)


class FFmpegPreflightTests(unittest.TestCase):
    def test_locates_tools_and_checks_libx264(self):
        result = subprocess.CompletedProcess(
            ["ffmpeg"], 0, stdout=" V....D libx264 H.264 encoder\n"
        )
        with patch.object(sc.shutil, "which", side_effect=["/bin/ffmpeg", "/bin/ffprobe"]) as which:
            with patch.object(sc.subprocess, "run", return_value=result) as run:
                self.assertEqual(sc.require_ffmpeg(), ("/bin/ffmpeg", "/bin/ffprobe"))
        self.assertEqual(which.call_count, 2)
        self.assertIn("-encoders", run.call_args.args[0])

    def test_missing_tools_fail_before_rendering(self):
        with patch.object(sc.shutil, "which", side_effect=[None]):
            with self.assertRaisesRegex(sc.StudioError, "ffmpeg.*PATH"):
                sc.require_ffmpeg()
        with patch.object(sc.shutil, "which", side_effect=["ffmpeg", None]):
            with self.assertRaisesRegex(sc.StudioError, "ffprobe.*PATH"):
                sc.require_ffmpeg()

    def test_failed_run_missing_encoder_and_timeout(self):
        cases = [
            (subprocess.CompletedProcess([], 2, stdout="bad build\n"), "exit 2"),
            (subprocess.CompletedProcess([], 0, stdout="h264_nvenc\n"), "libx264"),
        ]
        for result, message in cases:
            with self.subTest(message=message):
                with patch.object(sc.shutil, "which", side_effect=["ffmpeg", "ffprobe"]):
                    with patch.object(sc.subprocess, "run", return_value=result):
                        with self.assertRaisesRegex(sc.StudioError, message):
                            sc.require_ffmpeg()
        with patch.object(sc.shutil, "which", side_effect=["ffmpeg", "ffprobe"]):
            with patch.object(sc.subprocess, "run", side_effect=subprocess.TimeoutExpired("ffmpeg", 15)):
                with self.assertRaisesRegex(sc.StudioError, "timed out"):
                    sc.require_ffmpeg()


class ImageAndDescriptorTests(TempDirTestCase):
    def test_load_rgba_applies_exif_orientation_and_fully_decodes(self):
        path = self.root / "rotated.jpg"
        save_source(path, size=(2, 4), orientation=6)
        with Image.open(path) as source:
            expected = ImageOps.exif_transpose(source).convert("RGBA")
        actual = sc.load_rgba(path)
        path.unlink()
        self.assertEqual(actual.mode, "RGBA")
        self.assertEqual(actual.size, (4, 2))
        self.assertEqual(actual.tobytes(), expected.tobytes())

    def test_missing_and_bad_images_are_studio_errors(self):
        with self.assertRaisesRegex(sc.StudioError, "not found"):
            sc.load_rgba(self.root / "missing.png")
        bad = self.root / "bad.png"
        bad.write_bytes(b"not an image")
        with self.assertRaisesRegex(sc.StudioError, "cannot decode"):
            sc.load_rgba(bad)
        with self.assertRaisesRegex(sc.StudioError, "path is invalid"):
            sc.load_rgba(None)
        with self.assertRaisesRegex(sc.StudioError, "path is invalid"):
            sc.source_descriptor(None)

    def test_descriptor_is_portable_and_uses_oriented_size(self):
        path = self.root / "phone.jpg"
        save_source(path, size=(2, 4), orientation=6)
        descriptor = sc.source_descriptor(path)
        self.assertEqual(descriptor["basename"], "phone.jpg")
        self.assertEqual(descriptor["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual((descriptor["width"], descriptor["height"]), (4, 2))
        self.assertEqual(descriptor["exif_orientation"], 6)
        self.assertNotIn(str(path.resolve()), json.dumps(descriptor))
        self.assertNotIn("path", descriptor)

    def test_same_basename_different_content_has_different_descriptors(self):
        first = self.root / "a" / "same.png"
        second = self.root / "b" / "same.png"
        save_source(first, color=(1, 2, 3))
        save_source(second, color=(4, 5, 6))
        self.assertNotEqual(
            sc.source_descriptor(first)["sha256"],
            sc.source_descriptor(second)["sha256"],
        )


class CutoutCacheTests(TempDirTestCase):
    @staticmethod
    def opaque_remove(rgb):
        result = rgb.convert("RGBA")
        result.putalpha(Image.new("L", rgb.size, 255))
        return result

    def test_oriented_full_resolution_cache_hit_and_metadata(self):
        path = self.root / "portrait.png"
        save_source(path, size=(2, 4), color=(10, 40, 90), orientation=6)
        calls = []

        def remove(rgb):
            calls.append((rgb.mode, rgb.size))
            return self.opaque_remove(rgb)

        cache = sc.CutoutCache(self.root / "cache")
        first, key = cache.get_or_create(path, remove)
        second, second_key = cache.get_or_create(path, remove)
        self.assertEqual(key, second_key)
        self.assertEqual(calls, [("RGB", (4, 2))])
        self.assertEqual(first.mode, "RGBA")
        self.assertEqual(first.size, (4, 2))
        self.assertEqual(first.tobytes(), second.tobytes())
        png_files = list(cache.cache_dir.glob("*.png"))
        self.assertEqual(len(png_files), 1)
        metadata = json.loads(png_files[0].with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["source_sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(metadata["cache_version"], sc.CUTOUT_CACHE_VERSION)
        self.assertEqual(metadata["signature"], sc.cutout_cache_signature())
        self.assertEqual(
            metadata["signature_sha256"],
            hashlib.sha256(
                json.dumps(
                    metadata["signature"], ensure_ascii=True, sort_keys=True,
                    separators=(",", ":"), allow_nan=False,
                ).encode("utf-8")
            ).hexdigest(),
        )
        self.assertEqual((metadata["width"], metadata["height"]), (4, 2))

    def test_same_basename_and_modified_source_never_share_an_entry(self):
        calls = []
        cache = sc.CutoutCache(self.root / "cache")

        def remove(rgb):
            calls.append(rgb.getpixel((0, 0)))
            return self.opaque_remove(rgb)

        first = self.root / "one" / "same.png"
        second = self.root / "two" / "same.png"
        save_source(first, color=(255, 0, 0))
        save_source(second, color=(0, 255, 0))
        first_rgba, first_key = cache.get_or_create(first, remove)
        second_rgba, second_key = cache.get_or_create(second, remove)
        self.assertNotEqual(first_key, second_key)
        self.assertNotEqual(first_rgba.getpixel((0, 0)), second_rgba.getpixel((0, 0)))

        save_source(first, color=(0, 0, 255))
        changed_rgba, changed_key = cache.get_or_create(first, remove)
        self.assertNotIn(changed_key, (first_key, second_key))
        self.assertEqual(changed_rgba.getpixel((0, 0)), (0, 0, 255, 255))
        self.assertEqual(len(calls), 3)

    def test_corrupt_png_and_incompatible_metadata_regenerate(self):
        path = self.root / "source.png"
        save_source(path)
        changes = [
            ("source_sha256", "0" * 64),
            ("cache_version", sc.CUTOUT_CACHE_VERSION + 100),
            ("signature", {"format_version": sc.CUTOUT_CACHE_VERSION}),
            ("signature_sha256", "0" * 64),
            ("width", 999),
            ("height", 999),
            ("pixel_sha256", "f" * 64),
        ]
        for field, value in changes:
            with self.subTest(field=field):
                directory = self.root / field
                cache = sc.CutoutCache(directory)
                calls = []

                def remove(rgb):
                    calls.append(1)
                    return self.opaque_remove(rgb)

                cache.get_or_create(path, remove)
                png = next(directory.glob("*.png"))
                metadata_path = png.with_suffix(".json")
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                metadata[field] = value
                metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
                cache.get_or_create(path, remove)
                self.assertEqual(len(calls), 2)

        directory = self.root / "corrupt"
        cache = sc.CutoutCache(directory)
        calls = []

        def remove(rgb):
            calls.append(1)
            return self.opaque_remove(rgb)

        cache.get_or_create(path, remove)
        png = next(directory.glob("*.png"))
        png.write_bytes(b"broken png")
        cache.get_or_create(path, remove)
        self.assertEqual(len(calls), 2)

        # A decodable, correctly sized image with altered pixels is also wrong:
        # the metadata pixel digest must force regeneration.
        with Image.open(png) as cached:
            altered = cached.convert("RGBA")
        altered.putpixel((0, 0), (255, 255, 255, 255))
        altered.save(png)
        rgba, _ = cache.get_or_create(path, remove)
        self.assertEqual(len(calls), 3)
        self.assertEqual(rgba.getpixel((0, 0)), (20, 80, 160, 255))

    def test_valid_but_wrong_sized_png_is_not_returned(self):
        path = self.root / "source.png"
        save_source(path, size=(3, 2))
        cache = sc.CutoutCache(self.root / "cache")
        calls = []

        def remove(rgb):
            calls.append(1)
            return self.opaque_remove(rgb)

        cache.get_or_create(path, remove)
        Image.new("RGBA", (9, 9), (255, 0, 0, 255)).save(next(cache.cache_dir.glob("*.png")))
        rgba, _ = cache.get_or_create(path, remove)
        self.assertEqual(rgba.size, (3, 2))
        self.assertEqual(len(calls), 2)

    def test_callback_and_atomic_write_failures_clean_up_and_release_lock(self):
        path = self.root / "source.png"
        save_source(path)
        cache = sc.CutoutCache(self.root / "cache")

        def fail(rgb):
            raise RuntimeError("model failed")

        with self.assertRaisesRegex(sc.StudioError, "model failed"):
            cache.get_or_create(path, fail)
        self.assertFalse(list(cache.cache_dir.glob("*.png")))
        self.assertFalse(list(cache.cache_dir.glob("*.json")))

        real_replace = sc.os.replace

        def fail_metadata(source, destination):
            if Path(destination).suffix == ".json":
                raise OSError("simulated metadata replace failure")
            return real_replace(source, destination)

        with patch.object(sc.os, "replace", side_effect=fail_metadata):
            with self.assertRaisesRegex(sc.StudioError, "metadata replace failure"):
                cache.get_or_create(path, self.opaque_remove)
        self.assertFalse([p for p in cache.cache_dir.iterdir() if p.suffix in (".png", ".json")])

        rgba, _ = cache.get_or_create(path, self.opaque_remove)
        self.assertEqual(rgba.mode, "RGBA")

    def test_changed_algorithm_or_model_signature_regenerates(self):
        path = self.root / "source.png"
        save_source(path)
        base = sc.cutout_cache_signature()
        for field, value in (("rembg_version", "different-rembg"), ("model_sha256", "f" * 64)):
            with self.subTest(field=field):
                cache = sc.CutoutCache(self.root / field)
                calls = []
                changed = dict(base)
                changed[field] = value

                def remove(rgb):
                    calls.append(1)
                    return self.opaque_remove(rgb)

                with patch.object(sc, "cutout_cache_signature", return_value=base):
                    _, first_key = cache.get_or_create(path, remove)
                with patch.object(sc, "cutout_cache_signature", return_value=changed):
                    _, second_key = cache.get_or_create(path, remove)
                self.assertNotEqual(first_key, second_key)
                self.assertEqual(len(calls), 2)

    def test_model_download_during_removal_saves_under_final_signature(self):
        path = self.root / "source.png"
        save_source(path)
        before = {
            "format_version": sc.CUTOUT_CACHE_VERSION,
            "rembg_version": "rembg-test",
            "onnxruntime_version": "onnxruntime-test",
            "model_name": "u2net",
            "model_sha256": None,
        }
        after = dict(before, model_sha256="a" * 64)
        state = {"signature": before}
        calls = []

        def remove(rgb):
            calls.append(rgb.size)
            state["signature"] = after
            return self.opaque_remove(rgb)

        def unexpected_remove(rgb):
            calls.append("unexpected cache miss")
            return self.opaque_remove(rgb)

        cache = sc.CutoutCache(self.root / "cache")
        with patch.object(sc, "cutout_cache_signature", side_effect=lambda: state["signature"]):
            rgba, key = cache.get_or_create(path, remove)
            png_files = list(cache.cache_dir.glob("*.png"))
            self.assertEqual(len(png_files), 1)
            metadata = json.loads(png_files[0].with_suffix(".json").read_text(encoding="utf-8"))
            cached_rgba, hit_key = cache.get_or_create(path, unexpected_remove)

        final_digest = hashlib.sha256(
            json.dumps(
                after, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode("utf-8")
        ).hexdigest()
        self.assertEqual(calls, [(4, 2)])
        self.assertTrue(key.endswith(f"_{final_digest}"))
        self.assertEqual(hit_key, key)
        self.assertEqual(metadata["signature"], after)
        self.assertEqual(metadata["signature_sha256"], final_digest)
        self.assertEqual(cached_rgba.tobytes(), rgba.tobytes())

    def test_stale_lock_file_metadata_does_not_block_and_is_refreshed(self):
        path = self.root / "source.png"
        save_source(path)
        cache = sc.CutoutCache(self.root / "cache")
        signature = {
            "format_version": sc.CUTOUT_CACHE_VERSION,
            "rembg_version": "test-rembg",
            "onnxruntime_version": "test-onnxruntime",
            "model_name": "u2net",
            "model_sha256": None,
        }
        signature_digest = hashlib.sha256(
            json.dumps(
                signature, ensure_ascii=True, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()
        source_digest = hashlib.sha256(path.read_bytes()).hexdigest()
        stale = cache.cache_dir / (
            f"cutout_{source_digest}_v{sc.CUTOUT_CACHE_VERSION}_{signature_digest}.lock"
        )
        stale.write_text("abandoned stale metadata", encoding="utf-8")
        with patch.object(sc, "cutout_cache_signature", return_value=signature):
            cache.get_or_create(path, self.opaque_remove)
        metadata = json.loads(stale.read_text(encoding="utf-8"))
        self.assertEqual(metadata["pid"], os.getpid())

    def test_cleanup_is_bounded_and_preserves_unrelated_files(self):
        path = self.root / "source.png"
        save_source(path)
        cache = sc.CutoutCache(self.root / "cache", max_bytes=10 * 1024 * 1024)
        cache.get_or_create(path, self.opaque_remove)
        unrelated = cache.cache_dir / "notes.txt"
        unrelated.write_text("keep", encoding="utf-8")
        cache.max_bytes = 0
        removed = cache.cleanup()
        self.assertGreater(removed, 0)
        self.assertFalse(list(cache.cache_dir.glob("*.png")))
        self.assertFalse(list(cache.cache_dir.glob("*.json")))
        self.assertEqual(unrelated.read_text(encoding="utf-8"), "keep")

    def test_zero_budget_returns_cutout_but_does_not_retain_cache(self):
        path = self.root / "source.png"
        save_source(path)
        cache = sc.CutoutCache(self.root / "cache", max_bytes=0)
        rgba, _ = cache.get_or_create(path, self.opaque_remove)
        self.assertEqual(rgba.size, (4, 2))
        self.assertFalse(list(cache.cache_dir.glob("*.png")))


class RefineCutoutTests(unittest.TestCase):
    """rembg 2.x returns premultiplied colour; compositing must not square it."""

    def _sample(self, premultiplied=True):
        source = Image.new("RGB", (64, 48), (30, 30, 30))
        alpha = Image.new("L", (64, 48), 0)
        for x in range(16, 48):
            for y in range(12, 36):
                source.putpixel((x, y), (200, 120, 60))
                alpha.putpixel((x, y), 200 if 20 <= x < 44 else 40)
        for x in range(0, 64):          # faint fringe across the top border
            alpha.putpixel((x, 0), 2)
        arr = np.dstack([
            np.asarray(source, dtype=np.float32),
            np.asarray(alpha, dtype=np.float32)[..., None],
        ])
        if premultiplied:
            arr[..., :3] = arr[..., :3] * (arr[..., 3:4] / 255.0)
        return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGBA"), source

    def test_premultiplied_colour_is_restored_and_the_matte_hardened(self):
        rgba, source = self._sample(premultiplied=True)
        refined = sc.refine_cutout(rgba, source)
        values = np.asarray(refined)
        self.assertEqual(refined.mode, "RGBA")
        # Interior subject pixel: opaque and back to the source colour.
        self.assertEqual(int(values[24, 32, 3]), 255)
        np.testing.assert_allclose(values[24, 32, :3], (200, 120, 60), atol=2)
        # Low-confidence body pixel (alpha 0.16) is kept as subject too; 8-bit
        # premultiplication quantises it, so allow the rounding error.
        self.assertEqual(int(values[24, 18, 3]), 255)
        np.testing.assert_allclose(values[24, 18, :3], (200, 120, 60), atol=6)
        # Border fringe below the floor becomes background.
        self.assertEqual(int(values[0, 32, 3]), 0)
        self.assertEqual(int(values[0, 32, :3].max()), 0)

    def test_straight_colour_is_not_over_brightened(self):
        rgba, source = self._sample(premultiplied=False)
        refined = sc.refine_cutout(rgba, source)
        values = np.asarray(refined)
        np.testing.assert_allclose(values[24, 32, :3], (200, 120, 60), atol=2)
        self.assertEqual(int(values[24, 32, 3]), 255)

    def test_faint_cutout_keeps_its_soft_alpha(self):
        rgba = Image.new("RGBA", (8, 8), (10, 10, 10, 1))
        refined = sc.refine_cutout(rgba)
        self.assertEqual(int(np.asarray(refined)[..., 3].max()), 1)

    def test_rejects_a_non_rgba_image(self):
        with self.assertRaisesRegex(sc.StudioError, "RGBA"):
            sc.refine_cutout(Image.new("RGB", (4, 4)))


class FittingTests(unittest.TestCase):
    def subject(self, size=(40, 20)):
        rgba = Image.new("RGBA", (size[0] + 8, size[1] + 6), (0, 0, 0, 0))
        subject = Image.new("RGBA", size, (200, 100, 50, 255))
        rgba.paste(subject, (4, 3))
        return rgba

    def test_safe_area_uses_total_margin_and_asymmetric_rectangle(self):
        canvas, mask, placement = sc.fit_subject(self.subject(), margin=0.1, safe_area=True)
        safe_rect = [0, round(sc.SAFE_TOP * sc.H), sc.W, round(sc.SAFE_BOTTOM * sc.H)]
        self.assertEqual(placement["safe_rect"], safe_rect)
        self.assertEqual(placement["available_rect"], [108, 413, 972, 1411])
        self.assertEqual(placement["source_bbox"], [4, 3, 44, 23])
        self.assertEqual((placement["width"], placement["height"]), (864, 432))
        self.assertEqual((placement["x"], placement["y"]), (108, 696))
        self.assertEqual(canvas.size, (sc.W, sc.H))
        self.assertEqual(canvas.mode, "RGB")
        self.assertEqual(mask.mode, "L")
        self.assertGreater(np.asarray(mask).max(), 0)
        self.assertEqual(np.asarray(mask)[:288].max(), 0)
        self.assertEqual(np.asarray(mask)[1536:].max(), 0)

    def test_soft_cutout_fringe_does_not_inflate_the_fit(self):
        rgba = self.subject()
        alpha = np.asarray(rgba.getchannel("A")).copy()
        alpha[0, :] = 5   # faint rembg fringe along the frame border
        alpha[:, -1] = 4
        rgba.putalpha(Image.fromarray(alpha))
        _, _, placement = sc.fit_subject(rgba, margin=0.0, safe_area=False)
        self.assertEqual(placement["source_bbox"], [4, 3, 44, 23])
        self.assertEqual(placement["alpha_bbox_cutoff"], sc.ALPHA_FIT_CUTOFF)

    def test_alpha_only_subject_falls_back_to_any_visible_alpha(self):
        rgba = Image.new("RGBA", (20, 10), (0, 0, 0, 0))
        rgba.paste(Image.new("RGBA", (8, 4), (200, 100, 50, 10)), (2, 2))
        _, _, placement = sc.fit_subject(rgba, margin=0.0, safe_area=False)
        self.assertEqual(placement["source_bbox"], [2, 2, 10, 6])

    def test_full_canvas_fit_and_empty_subject(self):
        _, _, placement = sc.fit_subject(self.subject(), margin=0.1, safe_area=False)
        self.assertEqual(placement["safe_rect"], [0, 0, sc.W, sc.H])
        self.assertEqual(placement["available_rect"], [108, 192, 972, 1728])
        self.assertEqual((placement["x"], placement["y"]), (108, 744))
        with self.assertRaisesRegex(sc.StudioError, "no visible subject"):
            sc.fit_subject(Image.new("RGBA", (10, 10), (0, 0, 0, 0)))
        with self.assertRaises(sc.StudioError):
            sc.fit_subject(self.subject(), margin=1)
        canvas, mask, placement = sc.fit_subject(
            self.subject(), margin=0.9999, safe_area=False
        )
        self.assertGreaterEqual(placement["x"], 0)
        self.assertGreaterEqual(placement["y"], 0)
        self.assertLessEqual(placement["x"] + placement["width"], sc.W)
        self.assertLessEqual(placement["y"] + placement["height"], sc.H)
        self.assertEqual(np.asarray(mask).max(), 255)
        self.assertEqual(canvas.size, (sc.W, sc.H))


class NormalizationTests(unittest.TestCase):
    def test_empty_uniform_black_and_uniform_nonblack(self):
        self.assertEqual(sc.subject_percentiles([]), (0.0, 1.0))
        black = np.zeros((10, 10), dtype=np.float32)
        self.assertEqual(sc.subject_percentiles(black), (0.0, 0.0))
        np.testing.assert_array_equal(sc.normalize_luminance(black, 0.0, 0.0), black)

        uniform = np.full((10, 10), 0.4, dtype=np.float32)
        lo, hi = sc.subject_percentiles(uniform)
        self.assertAlmostEqual(lo, 0.4)
        self.assertAlmostEqual(hi, 0.4)
        normalized = sc.normalize_luminance(uniform, lo, hi)
        np.testing.assert_allclose(normalized, 0.5)

    def test_tiny_subject_retains_variation_and_black_background(self):
        lum = np.zeros((100, 100), dtype=np.float32)
        values = np.linspace(0.03, 0.05, 12, dtype=np.float32)
        lum[10:12, 10:16] = values.reshape(2, 6)
        lo, hi = sc.subject_percentiles(lum)
        self.assertGreaterEqual(lo, 0.03)
        self.assertLessEqual(hi, 0.05)
        normalized = sc.normalize_luminance(lum, lo, hi)
        self.assertEqual(normalized[0, 0], 0.0)
        self.assertAlmostEqual(float(normalized[10:12, 10:16].min()), 0.0)
        self.assertAlmostEqual(float(normalized[10:12, 10:16].max()), 1.0)
        self.assertGreater(float(np.ptp(normalized[10:12, 10:16])), 0.9)

    def test_mostly_black_prefers_subject_threshold_when_populated(self):
        lum = np.zeros(10000, dtype=np.float64)
        lum[:250] = np.linspace(0.03, 0.07, 250)
        lum[250:750] = 0.001
        lo, hi = sc.subject_percentiles(lum)
        self.assertAlmostEqual(lo, 0.0304, places=5)
        self.assertAlmostEqual(hi, 0.0696, places=5)

    def test_nonempty_threshold_subset_is_kept_even_when_sparse(self):
        lum = np.array([0.0, 0.001, 0.002, 0.2], dtype=np.float64)
        lo, hi = sc.subject_percentiles(lum)
        self.assertEqual((lo, hi), (0.2, 0.2))
        np.testing.assert_allclose(sc.normalize_luminance(lum, lo, hi)[-1], 0.5)

    def test_no_threshold_samples_fall_back_to_all_nonzero_samples(self):
        lum = np.array([0.0, 0.001, 0.002, 0.02], dtype=np.float64)
        lo, hi = sc.subject_percentiles(lum)
        self.assertLess(lo, 0.01)
        self.assertGreater(hi, 0.019)

    def test_tiny_bright_subject_is_not_buried_by_near_black_field(self):
        lum = np.zeros((200, 200), dtype=np.float32)
        lum[:] = 0.001
        lum[100, 100] = 0.2
        lum[100, 101] = 0.8
        lo, hi = sc.subject_percentiles(lum)
        self.assertGreaterEqual(lo, 0.2)
        self.assertLessEqual(hi, 0.8)
        normalized = sc.normalize_luminance(lum, lo, hi)
        self.assertEqual(float(normalized[0, 0]), 0.0)
        self.assertAlmostEqual(float(normalized[100, 100]), 0.0)
        self.assertAlmostEqual(float(normalized[100, 101]), 1.0)

    def test_near_zero_range_is_visible_without_graying_background(self):
        lum = np.array([0.0, 0.4, 0.4 + 1e-16, np.nan], dtype=np.float64)
        normalized = sc.normalize_luminance(lum, 0.4, 0.4 + 1e-16)
        self.assertEqual(normalized[0], 0.0)
        np.testing.assert_allclose(normalized[1:3], 0.5)
        self.assertEqual(normalized[3], 0.0)

    def test_tiny_nonzero_range_is_still_stretched(self):
        lum = np.array([0.0, 5e-13, 1e-12], dtype=np.float64)
        normalized = sc.normalize_luminance(lum, 0.0, 1e-12)
        np.testing.assert_allclose(normalized, [0.0, 0.5, 1.0])


class FontTests(TempDirTestCase):
    def test_environment_font_path_is_used(self):
        font_path = self.root / "custom.ttf"
        font_path.write_bytes(b"font placeholder")
        sentinel = object()
        with patch.dict(os.environ, {"ASCII_STUDIO_FONT": str(font_path)}):
            with patch.object(sc.ImageFont, "truetype", return_value=sentinel) as truetype:
                self.assertIs(sc.load_font(["missing.ttf"], 22), sentinel)
        self.assertEqual(truetype.call_args.args[0], str(font_path))

    def test_known_font_directory_discovery_is_case_insensitive(self):
        font_dir = self.root / "fonts"
        font_path = font_dir / "truetype" / "TestFont.ttf"
        font_path.parent.mkdir(parents=True)
        font_path.write_bytes(b"font placeholder")
        sentinel = object()
        with patch.dict(os.environ, {"ASCII_STUDIO_FONT": ""}):
            with patch.object(sc, "_FONT_DIRS", (font_dir,)):
                with patch.object(sc.ImageFont, "truetype", return_value=sentinel) as truetype:
                    self.assertIs(sc.load_font(["testfont.ttf"], 18), sentinel)
        self.assertEqual(truetype.call_args.args[0], str(font_path))

    def test_font_fallback_uses_sized_pillow_default(self):
        invalid = self.root / "invalid.ttf"
        invalid.write_bytes(b"not a font")
        sentinel = object()
        with patch.dict(os.environ, {"ASCII_STUDIO_FONT": str(invalid)}):
            with patch.object(sc, "_FONT_DIRS", (self.root / "no-fonts",)):
                with patch.object(sc.ImageFont, "truetype", side_effect=OSError("bad font")):
                    with patch.object(sc.ImageFont, "load_default", return_value=sentinel) as default:
                        self.assertIs(sc.load_font(["absent.ttf"], 24), sentinel)
        default.assert_called_once_with(24)


class FakeStdin:
    def __init__(self, broken=False):
        self.broken = broken
        self.closed = False
        self.payloads = []

    def write(self, data):
        if self.broken:
            raise BrokenPipeError("early pipe close")
        self.payloads.append(bytes(data))
        return len(data)

    def close(self):
        self.closed = True
        if self.broken:
            raise BrokenPipeError("already closed")


def fake_mp4_bytes(*, faststart=True):
    def atom(kind, payload=b""):
        return struct.pack(">I4s", 8 + len(payload), kind) + payload

    ftyp = atom(b"ftyp", b"isom")
    moov = atom(b"moov", b"metadata")
    mdat = atom(b"mdat", b"frame")
    return ftyp + (moov + mdat if faststart else mdat + moov)


ENCODED_MP4 = fake_mp4_bytes()


class FakeProcess:
    def __init__(self, command, *, mode="success", stderr=b""):
        self.command = command
        self.mode = mode
        self.stdin = FakeStdin(broken=mode == "broken")
        self.stderr = io.BytesIO(stderr)
        self.returncode = None
        self.terminated = False
        self.killed = False
        self.waited = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.waited = True
        if self.returncode is None:
            if self.mode in ("success", "slowstart"):
                Path(self.command[-1]).write_bytes(
                    fake_mp4_bytes(faststart=self.mode == "success")
                )
                self.returncode = 0
            else:
                Path(self.command[-1]).write_bytes(b"partial")
                self.returncode = 1
        return self.returncode

    def terminate(self):
        self.terminated = True
        if self.returncode is None:
            self.returncode = -15

    def kill(self):
        self.killed = True
        if self.returncode is None:
            self.returncode = -9


def probe_payload(
    *, frame_count=2, width=4, height=2, fps=7, duration=None, **stream_changes
):
    if duration is None:
        duration = frame_count / fps
    stream = {
        "codec_name": "h264",
        "width": width,
        "height": height,
        "pix_fmt": "yuv420p",
        "r_frame_rate": f"{fps}/1",
        "avg_frame_rate": f"{fps}/1",
        "nb_frames": str(frame_count),
        "duration": str(duration),
    }
    stream.update(stream_changes)
    return {
        "streams": [stream],
        "format": {"duration": str(duration), "size": str(len(ENCODED_MP4))},
    }


class EncodingTests(TempDirTestCase):
    def frame(self, value=0, width=4, height=2):
        return np.full((height, width, 3), value, dtype=np.uint8)

    @staticmethod
    def fake_probe_result(command, payload=None, *, returncode=0, stderr=""):
        if payload is None:
            payload = probe_payload()
        stdout = payload if isinstance(payload, str) else json.dumps(payload)
        return subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr=stderr)

    def assert_no_temps(self, output):
        self.assertFalse(list(output.parent.glob(f".{output.stem}.*.tmp.mp4")))

    @staticmethod
    def popen_for(process):
        def start(command, **kwargs):
            process.command = command
            return process
        return start

    def test_success_uses_exact_temp_name_and_atomically_replaces(self):
        output = self.root / "nested" / "reel.mp4"
        output.parent.mkdir(parents=True)
        output.write_bytes(b"previous final")
        process = FakeProcess([])
        stdin = process.stdin
        started = []

        def frames():
            self.assertTrue(started, "frames were consumed before Popen")
            yield self.frame(10)
            yield self.frame(20)

        def popen(command, **kwargs):
            started.append(True)
            process.command = command
            temp = Path(command[-1])
            self.assertEqual(temp.parent, output.parent)
            self.assertRegex(
                temp.name,
                rf"^\.{re.escape(output.stem)}\.[0-9a-f]{{32}}\.tmp\.mp4$",
            )
            self.assertNotEqual(temp, output)
            return process

        with patch.object(sc.subprocess, "Popen", side_effect=popen):
            with patch.object(sc.subprocess, "run", return_value=self.fake_probe_result([])):
                result = sc.encode_video(
                    output, frames(), 2, fps=7, width=4, height=2,
                    ffmpeg="fake-ffmpeg", ffprobe="fake-ffprobe",
                )
        self.assertEqual(result, output)
        self.assertEqual(output.read_bytes(), ENCODED_MP4)
        self.assertTrue(stdin.closed)
        self.assertTrue(process.waited)
        self.assertEqual(len(stdin.payloads), 2)
        self.assert_no_temps(output)

    def assert_no_sidecar_temps(self, sidecar):
        self.assertFalse(list(sidecar.parent.glob(".*.tmp.json")))
        self.assertFalse(list(sidecar.parent.glob(".*.bak")))

    def test_sidecar_is_staged_before_ffmpeg_and_pair_commit_succeeds(self):
        output = self.root / "reel.mp4"
        sidecar = output.with_suffix(".json")
        output.write_bytes(b"previous video")
        sidecar.write_text('{"previous": true}', encoding="utf-8")
        process = FakeProcess([])
        data = {"quote": "काली", "frames": 2}

        def popen(command, **kwargs):
            staged = list(output.parent.glob(".*.tmp.json"))
            self.assertEqual(len(staged), 1)
            self.assertEqual(json.loads(staged[0].read_text(encoding="utf-8")), data)
            process.command = command
            return process

        with patch.object(sc.subprocess, "Popen", side_effect=popen):
            with patch.object(sc.subprocess, "run", return_value=self.fake_probe_result([])):
                sc.encode_video(
                    output, iter([self.frame(), self.frame(1)]), 2,
                    width=4, height=2, fps=7, ffmpeg="fake", ffprobe="fake",
                    sidecar_path=sidecar, sidecar_data=data,
                )
        self.assertEqual(output.read_bytes(), ENCODED_MP4)
        self.assertEqual(json.loads(sidecar.read_text(encoding="utf-8")), data)
        self.assert_no_temps(output)
        self.assert_no_sidecar_temps(sidecar)

    def test_sidecar_serialization_and_write_failures_precede_rendering(self):
        output = self.root / "reel.mp4"
        sidecar = output.with_suffix(".json")
        output.write_bytes(b"previous video")
        sidecar.write_text('{"previous": true}', encoding="utf-8")
        consumed = []

        def frames():
            consumed.append(True)
            yield self.frame()

        with patch.object(sc.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(sc.StudioError, "serialize sidecar"):
                sc.encode_video(
                    output, frames(), 1, width=4, height=2,
                    ffmpeg="fake", ffprobe="fake",
                    sidecar_path=sidecar, sidecar_data={"bad": object()},
                )
        popen.assert_not_called()
        self.assertFalse(consumed)

        real_open = open

        def fail_staged_json(file, *args, **kwargs):
            if os.fspath(file).endswith(".tmp.json"):
                raise OSError("sidecar disk full")
            return real_open(file, *args, **kwargs)

        with patch("builtins.open", side_effect=fail_staged_json):
            with patch.object(sc.subprocess, "Popen") as popen:
                with self.assertRaisesRegex(sc.StudioError, "sidecar disk full"):
                    sc.encode_video(
                        output, frames(), 1, width=4, height=2,
                        ffmpeg="fake", ffprobe="fake",
                        sidecar_path=sidecar, sidecar_data={"new": True},
                    )
        popen.assert_not_called()
        self.assertFalse(consumed)
        self.assertEqual(output.read_bytes(), b"previous video")
        self.assertEqual(json.loads(sidecar.read_text(encoding="utf-8")), {"previous": True})
        self.assert_no_sidecar_temps(sidecar)

    def test_sidecar_preflight_failure_cleans_staged_json_and_preserves_pair(self):
        output = self.root / "reel.mp4"
        sidecar = output.with_suffix(".json")
        output.write_bytes(b"previous video")
        sidecar.write_text('{"previous": true}', encoding="utf-8")
        with patch.object(sc, "require_ffmpeg", side_effect=sc.StudioError("ffmpeg missing")):
            with patch.object(sc.subprocess, "Popen") as popen:
                with self.assertRaisesRegex(sc.StudioError, "ffmpeg missing"):
                    sc.encode_video(
                        output, iter([self.frame()]), 1, width=4, height=2,
                        sidecar_path=sidecar, sidecar_data={"new": True},
                    )
        popen.assert_not_called()
        self.assertEqual(output.read_bytes(), b"previous video")
        self.assertEqual(json.loads(sidecar.read_text(encoding="utf-8")), {"previous": True})
        self.assert_no_temps(output)
        self.assert_no_sidecar_temps(sidecar)

    def test_sidecar_directory_and_unpaired_kwargs_are_rejected_early(self):
        output = self.root / "reel.mp4"
        sidecar = output.with_suffix(".json")
        sidecar.mkdir()
        with patch.object(sc.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(sc.StudioError, "sidecar path is a directory"):
                sc.encode_video(
                    output, iter([self.frame()]), 1, width=4, height=2,
                    ffmpeg="fake", ffprobe="fake", sidecar_path=sidecar, sidecar_data={},
                )
            with self.assertRaisesRegex(sc.StudioError, "supplied together"):
                sc.encode_video(
                    output, iter([self.frame()]), 1, width=4, height=2,
                    ffmpeg="fake", ffprobe="fake", sidecar_path=sidecar,
                )
        popen.assert_not_called()

    def test_sidecar_replace_failure_rolls_back_previous_pair(self):
        output = self.root / "reel.mp4"
        sidecar = output.with_suffix(".json")
        output.write_bytes(b"previous video")
        sidecar.write_text('{"previous": true}', encoding="utf-8")
        real_replace = sc.os.replace

        def fail_sidecar_once(source, destination):
            if Path(destination) == sidecar and Path(source).name.endswith(".tmp.json"):
                raise OSError("sidecar replace denied")
            return real_replace(source, destination)

        with patch.object(sc.subprocess, "Popen", side_effect=self.popen_for(FakeProcess([]))):
            with patch.object(sc.subprocess, "run", return_value=self.fake_probe_result([])):
                with patch.object(sc.os, "replace", side_effect=fail_sidecar_once):
                    with self.assertRaisesRegex(sc.StudioError, "sidecar replace denied"):
                        sc.encode_video(
                            output, iter([self.frame(), self.frame(1)]), 2,
                            width=4, height=2, fps=7, ffmpeg="fake", ffprobe="fake",
                            sidecar_path=sidecar, sidecar_data={"new": True},
                        )
        self.assertEqual(output.read_bytes(), b"previous video")
        self.assertEqual(json.loads(sidecar.read_text(encoding="utf-8")), {"previous": True})
        self.assert_no_temps(output)
        self.assert_no_sidecar_temps(sidecar)

    def test_failed_rollback_preserves_the_relevant_backup_and_names_it(self):
        output = self.root / "reel.mp4"
        sidecar = output.with_suffix(".json")
        output.write_bytes(b"previous video")
        sidecar.write_text('{"previous": true}', encoding="utf-8")
        real_replace = sc.os.replace
        sidecar_failed = False

        def fail_sidecar_commit_then_video_restore(source, destination):
            nonlocal sidecar_failed
            source = Path(source)
            destination = Path(destination)
            if (
                not sidecar_failed
                and destination == sidecar
                and source.name.endswith(".tmp.json")
            ):
                sidecar_failed = True
                raise OSError("sidecar replace denied")
            if destination == output and source.name.endswith(".bak"):
                raise OSError("video restore denied")
            return real_replace(source, destination)

        with patch.object(sc.subprocess, "Popen", side_effect=self.popen_for(FakeProcess([]))):
            with patch.object(sc.subprocess, "run", return_value=self.fake_probe_result([])):
                with patch.object(
                    sc.os, "replace", side_effect=fail_sidecar_commit_then_video_restore
                ):
                    with self.assertRaisesRegex(sc.StudioError, "output rollback failed") as caught:
                        sc.encode_video(
                            output, iter([self.frame(), self.frame(1)]), 2,
                            width=4, height=2, fps=7, ffmpeg="fake", ffprobe="fake",
                            sidecar_path=sidecar, sidecar_data={"new": True},
                        )

        video_backups = list(output.parent.glob(f".{output.name}.*.bak"))
        self.assertEqual(len(video_backups), 1)
        self.assertEqual(video_backups[0].read_bytes(), b"previous video")
        self.assertIn(video_backups[0].name, str(caught.exception))
        self.assertEqual(output.read_bytes(), ENCODED_MP4)
        self.assertEqual(json.loads(sidecar.read_text(encoding="utf-8")), {"previous": True})
        self.assertFalse(list(sidecar.parent.glob(f".{sidecar.name}.*.bak")))
        self.assertFalse(list(output.parent.glob(".*.tmp.json")))
        self.assert_no_temps(output)

    def test_sidecar_replace_failure_removes_new_video_when_no_previous_existed(self):
        output = self.root / "reel.mp4"
        sidecar = output.with_suffix(".json")
        real_replace = sc.os.replace

        def fail_sidecar_once(source, destination):
            if Path(destination) == sidecar and Path(source).name.endswith(".tmp.json"):
                raise OSError("sidecar replace denied")
            return real_replace(source, destination)

        with patch.object(sc.subprocess, "Popen", side_effect=self.popen_for(FakeProcess([]))):
            with patch.object(sc.subprocess, "run", return_value=self.fake_probe_result([])):
                with patch.object(sc.os, "replace", side_effect=fail_sidecar_once):
                    with self.assertRaisesRegex(sc.StudioError, "sidecar replace denied"):
                        sc.encode_video(
                            output, iter([self.frame(), self.frame(1)]), 2,
                            width=4, height=2, fps=7, ffmpeg="fake", ffprobe="fake",
                            sidecar_path=sidecar, sidecar_data={"new": True},
                        )
        self.assertFalse(output.exists())
        self.assertFalse(sidecar.exists())
        self.assert_no_temps(output)
        self.assert_no_sidecar_temps(sidecar)

    def test_encoder_failure_with_sidecar_preserves_previous_pair(self):
        output = self.root / "reel.mp4"
        sidecar = output.with_suffix(".json")
        output.write_bytes(b"previous video")
        sidecar.write_text('{"previous": true}', encoding="utf-8")
        process = FakeProcess([], mode="failure", stderr=b"disk full")
        with patch.object(sc.subprocess, "Popen", side_effect=self.popen_for(process)):
            with patch.object(sc.subprocess, "run") as run:
                with self.assertRaisesRegex(sc.StudioError, "exit 1"):
                    sc.encode_video(
                        output, iter([self.frame(), self.frame(1)]), 2,
                        width=4, height=2, ffmpeg="fake", ffprobe="fake",
                        sidecar_path=sidecar, sidecar_data={"new": True},
                    )
        run.assert_not_called()
        self.assertEqual(output.read_bytes(), b"previous video")
        self.assertEqual(json.loads(sidecar.read_text(encoding="utf-8")), {"previous": True})
        self.assert_no_temps(output)
        self.assert_no_sidecar_temps(sidecar)

    def test_nonzero_encoder_preserves_final_and_reports_stderr(self):
        output = self.root / "reel.mp4"
        output.write_bytes(b"previous final")
        process = FakeProcess([], mode="failure", stderr=b"disk full\n")
        stdin = process.stdin
        with patch.object(sc.subprocess, "Popen", side_effect=self.popen_for(process)):
            with patch.object(sc.subprocess, "run") as run:
                with self.assertRaisesRegex(sc.StudioError, "exit 1.*disk full"):
                    sc.encode_video(
                        output, iter([self.frame(), self.frame(1)]), 2,
                        width=4, height=2, ffmpeg="fake", ffprobe="fake",
                    )
        run.assert_not_called()
        self.assertEqual(output.read_bytes(), b"previous final")
        self.assertTrue(stdin.closed)
        self.assertTrue(process.waited)
        self.assert_no_temps(output)

    def test_early_pipe_close_terminates_and_reaps_child(self):
        output = self.root / "reel.mp4"
        output.write_bytes(b"previous final")
        process = FakeProcess([], mode="broken")
        stdin = process.stdin
        with patch.object(sc.subprocess, "Popen", side_effect=self.popen_for(process)):
            with self.assertRaisesRegex(sc.StudioError, "pipe|encoding failed"):
                sc.encode_video(
                    output, iter([self.frame()]), 1,
                    width=4, height=2, ffmpeg="fake", ffprobe="fake",
                )
        self.assertEqual(output.read_bytes(), b"previous final")
        self.assertTrue(stdin.closed)
        self.assertTrue(process.terminated)
        self.assertTrue(process.waited)
        self.assert_no_temps(output)

    def test_generator_exception_cleans_up_without_probing(self):
        output = self.root / "reel.mp4"
        output.write_bytes(b"previous final")
        process = FakeProcess([])
        stdin = process.stdin

        def frames():
            yield self.frame()
            raise RuntimeError("renderer exploded")

        with patch.object(sc.subprocess, "Popen", side_effect=self.popen_for(process)):
            with patch.object(sc.subprocess, "run") as run:
                with self.assertRaisesRegex(sc.StudioError, "renderer exploded"):
                    sc.encode_video(
                        output, frames(), 2,
                        width=4, height=2, ffmpeg="fake", ffprobe="fake",
                    )
        run.assert_not_called()
        self.assertEqual(output.read_bytes(), b"previous final")
        self.assertTrue(stdin.closed)
        self.assertTrue(process.terminated)
        self.assertTrue(process.waited)
        self.assert_no_temps(output)

    def test_invalid_frame_shape_dtype_and_count_preserve_final(self):
        invalid_frames = [
            [np.zeros((2, 4, 3), dtype=np.float32)],
            [np.zeros((3, 4, 3), dtype=np.uint8)],
            [[[0, 0, 0]]],
        ]
        for index, frames in enumerate(invalid_frames):
            with self.subTest(case=index):
                output = self.root / f"invalid-{index}.mp4"
                output.write_bytes(b"old")
                process = FakeProcess([])
                with patch.object(sc.subprocess, "Popen", side_effect=self.popen_for(process)):
                    with self.assertRaises(sc.StudioError):
                        sc.encode_video(
                            output, iter(frames), 1,
                            width=4, height=2, ffmpeg="fake", ffprobe="fake",
                        )
                self.assertEqual(output.read_bytes(), b"old")
                self.assert_no_temps(output)

        for name, frames, count in (
            ("few", [self.frame()], 2),
            ("many", [self.frame(), self.frame(1), self.frame(2)], 2),
        ):
            with self.subTest(case=name):
                output = self.root / f"{name}.mp4"
                output.write_bytes(b"old")
                with patch.object(sc.subprocess, "Popen", side_effect=self.popen_for(FakeProcess([]))):
                    with self.assertRaisesRegex(sc.StudioError, "expected 2"):
                        sc.encode_video(
                            output, iter(frames), count,
                            width=4, height=2, ffmpeg="fake", ffprobe="fake",
                        )
                self.assertEqual(output.read_bytes(), b"old")

    def test_popen_failure_happens_before_consuming_frames(self):
        output = self.root / "reel.mp4"
        output.write_bytes(b"old")
        consumed = []

        def frames():
            consumed.append(True)
            yield self.frame()

        with patch.object(sc.subprocess, "Popen", side_effect=OSError("missing executable")):
            with self.assertRaisesRegex(sc.StudioError, "could not start ffmpeg"):
                sc.encode_video(
                    output, frames(), 1,
                    width=4, height=2, ffmpeg="fake", ffprobe="fake",
                )
        self.assertFalse(consumed)
        self.assertEqual(output.read_bytes(), b"old")
        self.assert_no_temps(output)

    def test_preflight_validation_happens_before_consuming_frames(self):
        consumed = []

        def frames():
            consumed.append(True)
            yield self.frame()

        cases = [
            {"frame_count": 0, "width": 4, "height": 2, "crf": 18, "fps": 7},
            {"frame_count": 1, "width": 3, "height": 2, "crf": 18, "fps": 7},
            {"frame_count": 1, "width": 4, "height": 2, "crf": 52, "fps": 7},
            {"frame_count": 1, "width": 4, "height": 2, "crf": 18, "fps": float("nan")},
        ]
        for index, options in enumerate(cases):
            with self.subTest(case=index):
                with patch.object(sc.subprocess, "Popen") as popen:
                    with self.assertRaises(sc.StudioError):
                        sc.encode_video(
                            self.root / "reel.mp4", frames(), ffmpeg="fake", ffprobe="fake",
                            **options,
                        )
                popen.assert_not_called()
        self.assertFalse(consumed)

    def test_ffprobe_rejects_bad_metadata_and_preserves_final(self):
        payloads = [
            probe_payload(codec_name="mpeg4"),
            probe_payload(width=8),
            probe_payload(pix_fmt="yuv444p"),
            probe_payload(fps=25),
            probe_payload(frame_count=3),
            probe_payload(duration=1.0),
            probe_payload(duration=2 / 7 + 0.6 / 7),
            probe_payload(nb_frames="N/A", avg_frame_rate="0/0", r_frame_rate="0/0"),
            {"streams": [], "format": {"size": "1"}},
            probe_payload(nb_frames="not-a-number"),
            {"streams": [probe_payload()["streams"][0]], "format": {"size": "0"}},
            {
                "streams": [{key: value for key, value in probe_payload()["streams"][0].items()
                             if key != "duration"}],
                "format": {"size": str(len(ENCODED_MP4))},
            },
            "not json",
        ]
        for index, payload in enumerate(payloads):
            with self.subTest(case=index):
                output = self.root / f"verify-{index}.mp4"
                output.write_bytes(b"old")
                with patch.object(sc.subprocess, "Popen", side_effect=self.popen_for(FakeProcess([]))):
                    with patch.object(
                        sc.subprocess, "run",
                        return_value=self.fake_probe_result([], payload),
                    ):
                        with self.assertRaises(sc.StudioError):
                            sc.encode_video(
                                output, iter([self.frame(), self.frame(1)]), 2,
                                width=4, height=2, fps=7, ffmpeg="fake", ffprobe="fake",
                            )
                self.assertEqual(output.read_bytes(), b"old")
                self.assert_no_temps(output)

        output = self.root / "probe-failure.mp4"
        output.write_bytes(b"old")
        with patch.object(sc.subprocess, "Popen", side_effect=self.popen_for(FakeProcess([]))):
            with patch.object(
                sc.subprocess, "run",
                return_value=self.fake_probe_result([], returncode=1, stderr="bad mp4"),
            ):
                with self.assertRaisesRegex(sc.StudioError, "ffprobe.*bad mp4"):
                    sc.encode_video(
                        output, iter([self.frame(), self.frame(1)]), 2,
                        width=4, height=2, fps=7, ffmpeg="fake", ffprobe="fake",
                    )
        self.assertEqual(output.read_bytes(), b"old")

    def test_duration_within_half_a_frame_is_accepted(self):
        for delta in (-0.4 / 7, 0.4 / 7):
            with self.subTest(delta=delta):
                output = self.root / f"duration-{delta}.mp4"
                payload = probe_payload(duration=2 / 7 + delta)
                with patch.object(sc.subprocess, "Popen", side_effect=self.popen_for(FakeProcess([]))):
                    with patch.object(
                        sc.subprocess, "run", return_value=self.fake_probe_result([], payload)
                    ):
                        sc.encode_video(
                            output, iter([self.frame(), self.frame(1)]), 2,
                            width=4, height=2, fps=7, ffmpeg="fake", ffprobe="fake",
                        )
                self.assertEqual(output.read_bytes(), ENCODED_MP4)

    def test_non_faststart_atom_order_is_rejected(self):
        output = self.root / "reel.mp4"
        output.write_bytes(b"old")
        process = FakeProcess([], mode="slowstart")
        with patch.object(sc.subprocess, "Popen", side_effect=self.popen_for(process)):
            with patch.object(sc.subprocess, "run", return_value=self.fake_probe_result([])):
                with self.assertRaisesRegex(sc.StudioError, "faststart"):
                    sc.encode_video(
                        output, iter([self.frame(), self.frame(1)]), 2,
                        width=4, height=2, fps=7, ffmpeg="fake", ffprobe="fake",
                    )
        self.assertEqual(output.read_bytes(), b"old")
        self.assert_no_temps(output)

    def test_missing_frame_count_metadata_is_allowed(self):
        output = self.root / "reel.mp4"
        payload = probe_payload()
        del payload["streams"][0]["nb_frames"]
        with patch.object(sc.subprocess, "Popen", side_effect=self.popen_for(FakeProcess([]))):
            with patch.object(
                sc.subprocess, "run", return_value=self.fake_probe_result([], payload)
            ):
                sc.encode_video(
                    output, iter([self.frame(), self.frame(1)]), 2,
                    width=4, height=2, fps=7, ffmpeg="fake", ffprobe="fake",
                )
        self.assertEqual(output.read_bytes(), ENCODED_MP4)

    def test_final_replace_failure_preserves_previous_output(self):
        output = self.root / "reel.mp4"
        output.write_bytes(b"old")
        with patch.object(sc.subprocess, "Popen", side_effect=self.popen_for(FakeProcess([]))):
            with patch.object(sc.subprocess, "run", return_value=self.fake_probe_result([])):
                with patch.object(sc.os, "replace", side_effect=OSError("access denied")):
                    with self.assertRaisesRegex(sc.StudioError, "access denied"):
                        sc.encode_video(
                            output, iter([self.frame(), self.frame(1)]), 2,
                            width=4, height=2, fps=7, ffmpeg="fake", ffprobe="fake",
                        )
        self.assertEqual(output.read_bytes(), b"old")
        self.assert_no_temps(output)

    def test_process_cleanup_escalates_to_kill_and_reaps(self):
        class StubbornProcess:
            def __init__(self):
                self.terminated = False
                self.killed = False
                self.wait_calls = 0

            def poll(self):
                return None

            def terminate(self):
                self.terminated = True

            def wait(self, timeout=None):
                self.wait_calls += 1
                if not self.killed:
                    raise subprocess.TimeoutExpired("stubborn", timeout)
                return -9

            def kill(self):
                self.killed = True

        process = StubbornProcess()
        self.assertEqual(sc.terminate_process(process, timeout=0.01), -9)
        self.assertTrue(process.terminated)
        self.assertTrue(process.killed)
        self.assertEqual(process.wait_calls, 2)

    def test_real_tiny_encode_when_ffmpeg_is_available(self):
        try:
            ffmpeg, ffprobe = sc.require_ffmpeg()
        except sc.StudioError as exc:
            self.skipTest(f"ffmpeg/libx264 unavailable: {exc}")
        output = self.root / "real.mp4"
        frames = (np.full((16, 16, 3), value, dtype=np.uint8) for value in (0, 80, 160))
        sc.encode_video(
            output, frames, 3, fps=5, width=16, height=16,
            ffmpeg=ffmpeg, ffprobe=ffprobe,
        )
        self.assertGreater(output.stat().st_size, 0)
        self.assert_no_temps(output)


class TemporaryCleanupTests(TempDirTestCase):
    def test_cleanup_removes_only_matching_uuid_video_temps(self):
        output = self.root / "reel.mp4"
        sidecar = output.with_suffix(".json")
        output.write_bytes(b"final")
        sidecar.write_text('{"ok": true}', encoding="utf-8")
        matching = [
            output.parent / f".{output.stem}.{uuid.uuid4().hex}.tmp.mp4",
            output.parent / f".{output.stem}.{uuid.uuid4().hex}.tmp.mp4",
        ]
        for path in matching:
            path.write_bytes(b"partial")
        unrelated = [
            output.parent / f".{output.stem}.not-a-uuid.tmp.mp4",
            output.parent / f".other.{uuid.uuid4().hex}.tmp.mp4",
            output.parent / f".{output.stem}.{uuid.uuid4().hex}.mp4",
        ]
        for path in unrelated:
            path.write_bytes(b"keep")
        directory = output.parent / f".{output.stem}.{uuid.uuid4().hex}.tmp.mp4"
        directory.mkdir()

        self.assertEqual(sc.cleanup_temporary_videos(output), 2)
        self.assertEqual(output.read_bytes(), b"final")
        self.assertEqual(sidecar.read_text(encoding="utf-8"), '{"ok": true}')
        self.assertTrue(all(not path.exists() for path in matching))
        self.assertTrue(all(path.exists() for path in unrelated))
        self.assertTrue(directory.is_dir())
        self.assertEqual(sc.cleanup_temporary_videos(self.root / "absent" / "reel.mp4"), 0)


class UtilityTests(TempDirTestCase):
    def test_write_json_atomic_is_utf8_and_leaves_no_temp(self):
        path = self.root / "nested" / "sidecar.json"
        sc.write_json_atomic(path, {"quote": "काली", "value": 1})
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["quote"], "काली")
        self.assertFalse(list(path.parent.glob("*.tmp")))

        old = path.read_bytes()
        with patch.object(sc.os, "replace", side_effect=OSError("replace failed")):
            with self.assertRaises(sc.StudioError):
                sc.write_json_atomic(path, {"new": True})
        self.assertEqual(path.read_bytes(), old)
        self.assertFalse(list(path.parent.glob("*.tmp")))

    @patch.object(sc.shutil, "which", return_value=None)
    def test_dependency_versions_uses_metadata_without_importing_optional_packages(self, _which):
        for opencv_distribution in ("opencv-python", "opencv-python-headless"):
            with self.subTest(opencv=opencv_distribution):
                available = {
                    "numpy": "metadata-numpy",
                    "pillow": "metadata-pillow",
                    opencv_distribution: "metadata-opencv",
                    "rembg": "metadata-rembg",
                }

                def metadata_version(name):
                    key = name.casefold()
                    if key not in available:
                        raise sc.importlib.metadata.PackageNotFoundError(name)
                    return available[key]

                with patch.object(sc.importlib.metadata, "version", side_effect=metadata_version):
                    with patch.object(
                        sc.importlib, "import_module",
                        side_effect=AssertionError("version lookup must not import packages"),
                    ):
                        versions = sc.dependency_versions()
                self.assertEqual(versions["numpy"], "metadata-numpy")
                self.assertEqual(versions["Pillow"], "metadata-pillow")
                self.assertEqual(versions["opencv"], "metadata-opencv")
                self.assertEqual(versions["rembg"], "metadata-rembg")

    @patch.object(sc.shutil, "which", return_value=None)
    def test_dependency_versions_tolerate_missing_optional_packages(self, _which):
        def missing_metadata(name):
            raise sc.importlib.metadata.PackageNotFoundError(name)

        with patch.object(sc.importlib.metadata, "version", side_effect=missing_metadata):
            with patch.object(
                sc.importlib, "import_module",
                side_effect=AssertionError("missing packages must not be imported"),
            ):
                with patch.dict(sc.sys.modules, {"cv2": None, "rembg": None}):
                    versions = sc.dependency_versions()
        self.assertIn("python", versions)
        self.assertEqual(versions["numpy"], np.__version__)
        self.assertEqual(versions["Pillow"], Image.__version__)
        self.assertNotIn("opencv", versions)
        self.assertNotIn("rembg", versions)
        self.assertNotIn("ffmpeg", versions)
        self.assertNotIn("ffprobe", versions)

    @patch.object(sc.shutil, "which", return_value=None)
    def test_dependency_versions_falls_back_to_already_loaded_module_attributes(self, _which):
        def missing_metadata(name):
            raise sc.importlib.metadata.PackageNotFoundError(name)

        loaded = {
            "cv2": SimpleNamespace(__version__="loaded-opencv"),
            "rembg": SimpleNamespace(VERSION=SimpleNamespace(__version__="loaded-rembg")),
        }
        with patch.object(sc.importlib.metadata, "version", side_effect=missing_metadata):
            with patch.object(
                sc.importlib, "import_module",
                side_effect=AssertionError("fallback must not import packages"),
            ):
                with patch.dict(sc.sys.modules, loaded):
                    versions = sc.dependency_versions()
        self.assertEqual(versions["opencv"], "loaded-opencv")
        self.assertEqual(versions["rembg"], "loaded-rembg")

    def test_dependency_versions_queries_ffmpeg_and_ffprobe_without_imports(self):
        def which(tool):
            return str(self.root / tool)

        def run(command, **kwargs):
            if Path(command[0]).name == "ffmpeg":
                output = "ffmpeg version 7.1.2 Copyright test\n"
            else:
                output = "ffprobe version 7.0.1 Copyright test\n"
            return subprocess.CompletedProcess(command, 0, stdout=output)

        with patch.object(sc.shutil, "which", side_effect=which):
            with patch.object(sc.subprocess, "run", side_effect=run):
                with patch.object(
                    sc.importlib, "import_module",
                    side_effect=AssertionError("tool lookup must not import packages"),
                ):
                    versions = sc.dependency_versions()
        self.assertEqual(versions["ffmpeg"], "7.1.2")
        self.assertEqual(versions["ffprobe"], "7.0.1")

    def test_file_sha256_streams_content_and_reports_missing_files(self):
        path = self.root / "model.onnx"
        content = b"model-data" * 150000
        path.write_bytes(content)
        self.assertEqual(sc.file_sha256(path), hashlib.sha256(content).hexdigest())
        with self.assertRaisesRegex(sc.StudioError, "file not found"):
            sc.file_sha256(self.root / "missing.onnx")

    def test_cutout_signature_uses_metadata_and_model_hash_without_import(self):
        model_home = self.root / "u2net"
        model_home.mkdir()
        model = model_home / "u2net.onnx"
        model.write_bytes(b"synthetic default model")
        def metadata_version(name):
            return {"rembg": "rembg-test", "onnxruntime": "onnxruntime-test"}[name]

        with patch.dict(os.environ, {"U2NET_HOME": str(model_home)}):
            with patch.object(sc.importlib.metadata, "version", side_effect=metadata_version):
                with patch.object(
                    sc.importlib, "import_module",
                    side_effect=AssertionError("signature lookup must not import rembg"),
                ):
                    signature = sc.cutout_cache_signature()
        self.assertEqual(signature["format_version"], sc.CUTOUT_CACHE_VERSION)
        self.assertEqual(signature["rembg_version"], "rembg-test")
        self.assertEqual(signature["onnxruntime_version"], "onnxruntime-test")
        self.assertEqual(signature["model_name"], "u2net")
        self.assertEqual(signature["model_sha256"], hashlib.sha256(model.read_bytes()).hexdigest())
        self.assertNotIn(str(model.resolve()), json.dumps(signature))

        with patch.object(sc.Path, "home", return_value=self.root):
            with patch.dict(os.environ, {"U2NET_HOME": str(self.root / "absent")}):
                with patch.object(
                    sc.importlib.metadata, "version",
                    side_effect=sc.importlib.metadata.PackageNotFoundError("missing"),
                ):
                    absent = sc.cutout_cache_signature()
        self.assertIsNone(absent["rembg_version"])
        self.assertIsNone(absent["onnxruntime_version"])
        self.assertIsNone(absent["model_sha256"])

    def test_cutout_signature_finds_current_rembg_model_before_legacy(self):
        home = self.root / "home"
        current = home / ".rembg" / "models" / "u2net" / "u2net.onnx"
        legacy = home / ".u2net" / "u2net.onnx"
        current.parent.mkdir(parents=True)
        legacy.parent.mkdir(parents=True)
        current.write_bytes(b"current rembg model")
        legacy.write_bytes(b"legacy model")

        with patch.object(sc.Path, "home", return_value=home):
            with patch.dict(os.environ, {"U2NET_HOME": str(self.root / "missing")}):
                with patch.object(
                    sc.importlib.metadata, "version",
                    side_effect=lambda name: f"{name}-test",
                ):
                    signature = sc.cutout_cache_signature()
        self.assertEqual(
            signature["model_sha256"], hashlib.sha256(current.read_bytes()).hexdigest()
        )
        self.assertEqual(signature["onnxruntime_version"], "onnxruntime-test")

        current.unlink()
        with patch.object(sc.Path, "home", return_value=home):
            with patch.dict(os.environ, {"U2NET_HOME": ""}):
                with patch.object(
                    sc.importlib.metadata, "version",
                    side_effect=lambda name: f"{name}-test",
                ):
                    legacy_signature = sc.cutout_cache_signature()
        self.assertEqual(
            legacy_signature["model_sha256"], hashlib.sha256(legacy.read_bytes()).hexdigest()
        )

    def test_font_descriptor_is_portable_and_skips_default_fonts(self):
        self.assertIsNone(sc.font_descriptor(None))
        self.assertIsNone(sc.font_descriptor(ImageFont.load_default(12)))
        font = SimpleNamespace(
            getname=lambda: ("Test Family", "Bold Italic"),
            path=r"C:\Windows\Fonts\TestFont.ttf",
        )
        self.assertEqual(
            sc.font_descriptor(font),
            {"family": "Test Family", "style": "Bold Italic", "basename": "TestFont.ttf"},
        )


if __name__ == "__main__":
    unittest.main()
