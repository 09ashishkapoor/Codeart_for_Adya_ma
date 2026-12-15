"""Golden-frame regression guard and friendly-error checks (ROADMAP P8)."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import PIL

import ascii_reel as reel
from look import PRESETS, look_from_values
from tests.test_ascii_reel import synthetic_portrait


ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "tests" / "golden_frames.json"


def frame_hash(frame) -> str:
    return hashlib.sha256(frame.tobytes()).hexdigest()


class GoldenFrameTests(unittest.TestCase):
    """Hash of one fixed frame per built-in look preset.

    Fonts and Pillow rasterisation differ across machines, so a mismatched
    environment is a skip, not a failure.  On the recorded environment this
    catches any accidental visual change to a shipped preset.
    """

    @classmethod
    def setUpClass(cls):
        cls.baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
        cls.source = synthetic_portrait()
        cls.context = reel.build_context(cls.source, frame_count=23, seed=1234)

    def test_recorded_environment_matches_itself(self):
        font = (dict(self.context.font) or {}).get("basename")
        environment = self.baseline["environment"]
        if font != environment["font"] or PIL.__version__ != environment["pillow"]:
            self.skipTest(
                f"golden baseline recorded on {environment['font']} / "
                f"Pillow {environment['pillow']}; this machine has {font} / "
                f"Pillow {PIL.__version__}"
            )
        numpy_version = self.baseline["environment"].get("numpy")
        if numpy_version is not None and numpy_version != np.__version__:
            self.skipTest(
                f"golden baseline recorded on NumPy {numpy_version}; "
                f"this machine has {np.__version__}"
            )

    def test_every_preset_matches_its_golden_frame(self):
        self.test_recorded_environment_matches_itself()
        expected = self.baseline["presets"]
        self.assertEqual(set(expected), set(PRESETS))
        frame_index = int(self.baseline["frame"])
        for name in PRESETS:
            with self.subTest(preset=name):
                look = look_from_values({"look": name})
                context = reel.build_context(
                    self.source, frame_count=23, seed=1234, look=look
                )
                self.assertEqual(
                    frame_hash(reel.render_frame(frame_index, context)),
                    expected[name],
                    f"{name} changed; regenerate tests/golden_frames.json "
                    "only for an intentional visual change",
                )


class FriendlyErrorTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / "source.png"
        with contextlib.suppress(Exception):
            synthetic_portrait().save(self.source)

    def tearDown(self):
        self.temporary.cleanup()

    def run_main(self, arguments, error):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            result = reel.main(arguments)
        self.assertNotEqual(result, 0)
        self.assertIn(error, stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())
        return stderr.getvalue()

    def test_depth_on_without_a_model_fails_before_image_work(self):
        with mock.patch.object(reel, "load_rgba") as load:
            self.run_main(
                [str(self.source), "-o", str(self.root / "x.mp4"), "--depth", "on"],
                "depth model not configured",
            )
        load.assert_not_called()

    def test_depth_model_path_must_exist(self):
        self.run_main(
            [str(self.source), "-o", str(self.root / "x.mp4"),
             "--depth", "on", "--depth-model", str(self.root / "missing.onnx")],
            "depth model not found",
        )

    def test_audio_requires_a_one_shot_reveal(self):
        self.run_main(
            [str(self.source), "-o", str(self.root / "x.mp4"),
             "--bpm", "72", "--audio", str(self.root / "track.wav")],
            "requires --reveal",
        )

    def test_audio_without_librosa_is_a_concise_error(self):
        with mock.patch.dict("sys.modules", {"librosa": None}):
            self.run_main(
                [str(self.source), "-o", str(self.root / "x.mp4"),
                 "--reveal", "1", "--audio", str(self.root / "track.wav")],
                "requires librosa",
            )

    def test_unknown_texture_is_rejected_before_image_work(self):
        with mock.patch.object(reel, "load_rgba") as load:
            self.run_main(
                [str(self.source), "-o", str(self.root / "x.mp4"),
                 "--texture", "crayon"],
                "invalid choice",
            )
        load.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class EffectIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = synthetic_portrait()

    def context(self, **look_fields):
        look = look_from_values(look_fields)
        return reel.build_context(
            self.source, frame_count=3, seed=1234, look=look
        )

    def test_texture_modes_render_and_differ_from_the_ramp(self):
        default = reel.render_frame(1, self.context(mode="ramp"))
        for mode in ("hatch", "dither", "stipple", "glyph+hatch"):
            with self.subTest(mode=mode):
                frame = reel.render_frame(1, self.context(texture=mode))
                self.assertFalse(np.array_equal(frame, default))
                self.assertGreater(int(frame.max()), 0)

    def test_glyph_hatch_with_reveal_finishes_like_the_plain_frame(self):
        # Regression: reveal multiplied the pixel-space glyph base by the
        # cell-grid fill mask, raising ValueError on frame 0.
        look = look_from_values({"texture": "glyph+hatch"})
        normal = reel.build_context(
            self.source, frame_count=23, seed=1234, look=look
        )
        reveal = reel.build_context(
            self.source, frame_count=23, seed=1234, look=look,
            reveal_seconds=0.5, focus=(0.5, 0.36),
        )
        first = reel.render_frame(0, reveal)
        self.assertLess(
            float(first.mean()), float(reel.render_frame(0, normal).mean())
        )
        np.testing.assert_array_equal(
            reel.render_frame(15, reveal), reel.render_frame(15, normal)
        )

    def test_temple_atmosphere_and_beat_change_the_frame(self):
        default = reel.render_frame(1, self.context())
        temple = reel.render_frame(
            1, self.context(**{"look": "temple"})
        )
        self.assertFalse(np.array_equal(temple, default))
        self.assertGreater(float(temple.mean()), float(default.mean()))
        beat = reel.render_frame(1, self.context(bpm=72, front=1.0))
        self.assertFalse(np.array_equal(beat, default))

    def test_depth_uses_the_synthetic_field_without_onnx(self):
        depth = np.linspace(0.0, 1.0, reel.H, dtype=np.float32)[:, None]
        depth = np.repeat(depth, reel.W, axis=1)
        with mock.patch.object(
            reel.depth_mod, "estimate_depth", return_value=depth
        ):
            context = self.context(
                depth="on", depth_strength=0.8, depth_focus=0.5, depth_cycles=1
            )
        self.assertIsNotNone(context.depth)
        zero = reel.render_frame(0, context)
        moved = reel.render_frame(1, context)
        self.assertFalse(np.array_equal(zero, moved))
        self.assertGreater(int(moved.max()), 0)

    def test_overlay_and_caption_reach_a_still(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.png"
            self.source.save(source)
            output = root / "still.png"
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                result = reel.main([
                    str(source), "--still", "1", "-o", str(output),
                    "--title", "KALI", "--mantra", "काली", "--guides",
                    "--caption", "जय माँ",
                ])
            self.assertEqual(result, 0, stderr.getvalue())
            self.assertTrue(output.is_file())
            caption = output.with_suffix(".caption.txt").read_text(encoding="utf-8")
            self.assertIn("KALI", caption)
            self.assertIn("जय माँ", caption)
            self.assertIn("Source: source.png", caption)
            sidecar = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
            self.assertEqual(sidecar["overlay"]["mantra"], ["काली"])
            self.assertTrue(sidecar["overlay"]["guides"])


class RevealPackagingTests(unittest.TestCase):
    def test_reveal_still_carries_overlay_and_caption(self):
        import reveal_reel

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.png"
            synthetic_portrait().save(source)
            output = root / "line.png"
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                result = reveal_reel.main([
                    str(source), "--bg", "key", "--still", "1",
                    "-o", str(output), "--title", "KALI",
                    "--mantra", "काली", "--guides", "--caption", "जय माँ",
                ])
            self.assertEqual(result, 0, stderr.getvalue())
            self.assertTrue(output.is_file())
            caption = output.with_suffix(".caption.txt").read_text(encoding="utf-8")
            self.assertIn("KALI", caption)
            self.assertIn("जय माँ", caption)
            sidecar = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
            self.assertEqual(sidecar["overlay"]["title"], "KALI")
            self.assertEqual(sidecar["overlay"]["mantra"], ["काली"])
            self.assertTrue(sidecar["overlay"]["guides"])


class DepthCacheTests(unittest.TestCase):
    def test_cached_depth_estimates_once_and_regenerates_corruption(self):
        import depth

        image = synthetic_portrait()
        values = np.linspace(0.0, 1.0, image.height * image.width,
                             dtype=np.float32).reshape(image.height, image.width)
        calls = []

        def fake_estimate(source, model_path, **kwargs):
            calls.append((model_path, kwargs.get("preprocess")))
            return values

        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.object(depth, "estimate_depth", side_effect=fake_estimate):
                first = depth.cached_depth(
                    image, "model.onnx", temp,
                    source_hash="a" * 64, model_hash="b" * 64,
                    preprocess="imagenet-rgb",
                )
                second = depth.cached_depth(
                    image, "model.onnx", temp,
                    source_hash="a" * 64, model_hash="b" * 64,
                    preprocess="imagenet-rgb",
                )
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][1], "imagenet-rgb")
                np.testing.assert_allclose(first, second, rtol=0, atol=1e-6)
                cache_file = (
                    Path(temp)
                    / "depth_aaaaaaaaaaaaaaaa_bbbbbbbbbbbbbbbb_imagenet-rgb.npy"
                )
                self.assertTrue(cache_file.is_file())
                cache_file.write_bytes(b"not a numpy array")
                third = depth.cached_depth(
                    image, "model.onnx", temp,
                    source_hash="a" * 64, model_hash="b" * 64,
                )
                self.assertEqual(len(calls), 2)
                np.testing.assert_allclose(first, third, rtol=0, atol=1e-6)
