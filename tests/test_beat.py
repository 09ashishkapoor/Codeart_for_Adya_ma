"""Unit tests for the beat clock, audio beat analysis, and light-front effect."""

from __future__ import annotations

import sys
import types
import unittest
from unittest import mock

import numpy as np

from beat import (
    apply_beat,
    beats_from_audio,
    build_beat,
    describe_beat,
)
from studio_common import StudioError


FRAMES = 180
FPS = 30


class OffTests(unittest.TestCase):
    def test_disabled_without_bpm_or_audio(self):
        self.assertIsNone(build_beat(FRAMES, FPS))
        self.assertIsNone(build_beat(FRAMES, FPS, bpm=0.0))
        self.assertIsNone(build_beat(FRAMES, FPS, bpm=-12.0))
        self.assertIsNone(build_beat(FRAMES, FPS, bpm=0.0, audio_beats=[]))

    def test_validates_frame_count_fps_and_bar(self):
        bad = (
            dict(frame_count=0, fps=FPS),
            dict(frame_count=-4, fps=FPS),
            dict(frame_count=1.5, fps=FPS),
            dict(frame_count=FRAMES, fps=0),
            dict(frame_count=FRAMES, fps=float("nan")),
            dict(frame_count=FRAMES, fps=30, beats_per_bar=0),
            dict(frame_count=FRAMES, fps=30, beats_per_bar=2.5),
            dict(frame_count=FRAMES, fps=30, accent=-0.1),
            dict(frame_count=FRAMES, fps=30, accent=1.5),
            dict(frame_count=FRAMES, fps=30, bpm=float("nan")),
        )
        for kwargs in bad:
            with self.subTest(**kwargs):
                with self.assertRaises(StudioError):
                    build_beat(kwargs.pop("frame_count"), kwargs.pop("fps"), **kwargs)


class BpmBeatTests(unittest.TestCase):
    def test_integer_loop_safe_beats(self):
        clock = build_beat(FRAMES, FPS, bpm=72)
        self.assertIsNotNone(clock)
        self.assertFalse(clock.audio)
        self.assertEqual(clock.beats, 7)
        self.assertAlmostEqual(clock.bpm, 70.0, places=9)
        self.assertEqual(clock.beats_per_bar, 4)
        for name in ("energy", "accent", "front"):
            values = getattr(clock, name)
            self.assertEqual(values.shape, (FRAMES,))
            self.assertEqual(values.dtype, np.float32)
            self.assertTrue(np.all(values >= 0.0))

    def test_energy_closes_the_loop(self):
        clock = build_beat(FRAMES, FPS, bpm=72)
        self.assertAlmostEqual(float(clock.energy[0]), 1.0, places=5)
        self.assertAlmostEqual(float(clock.energy[0]), float(clock.energy[-1]), delta=0.05)
        self.assertAlmostEqual(float(clock.accent[0]), 1.0, places=5)

    def test_front_rises_and_wraps(self):
        clock = build_beat(FRAMES, FPS, bpm=72)
        front = clock.front
        step = clock.beats / FRAMES
        self.assertEqual(float(front[0]), 0.0)
        self.assertTrue(np.all(front >= 0.0))
        self.assertTrue(np.all(front < 1.0))
        self.assertAlmostEqual(float(front[1]), step, places=5)
        wraps = np.flatnonzero(np.diff(front) < 0)
        self.assertEqual(wraps.size, clock.beats - 1)
        self.assertAlmostEqual((float(front[-1]) + step) % 1.0, float(front[0]), places=5)

    def test_accent_marks_bar_starts(self):
        clock = build_beat(FRAMES, FPS, bpm=72)
        self.assertEqual(clock.beats_per_bar, 4)
        self.assertAlmostEqual(float(clock.accent[0]), 1.0, places=5)
        bar_frame = round(4 * FRAMES / clock.beats)
        window = clock.accent[bar_frame - 2:bar_frame + 3]
        self.assertGreater(float(window.max()), 0.9)
        non_bar_frame = round(1 * FRAMES / clock.beats)
        self.assertGreater(float(clock.energy[non_bar_frame]), 0.95)
        self.assertLess(float(clock.accent[non_bar_frame]), 0.05)
        midpoint = round(2 * FRAMES / clock.beats)
        self.assertLess(float(clock.accent[midpoint]), 0.05)

    def test_accent_strength_scales_bar_pulses(self):
        plain = build_beat(FRAMES, FPS, bpm=72)
        half = build_beat(FRAMES, FPS, bpm=72, accent=0.5)
        self.assertAlmostEqual(float(half.accent[0]), 0.5, places=6)
        self.assertAlmostEqual(float(half.accent[0]), 0.5 * float(plain.accent[0]), places=6)

    def test_deterministic(self):
        first = build_beat(FRAMES, FPS, bpm=72)
        second = build_beat(FRAMES, FPS, bpm=72)
        for name in ("energy", "accent", "front"):
            self.assertTrue(np.array_equal(getattr(first, name), getattr(second, name)))


class AudioBeatTests(unittest.TestCase):
    def setUp(self):
        self.clock = build_beat(
            120, FPS, bpm=0.0, beats_per_bar=2, audio_beats=[0.5, 1.5, 2.5]
        )

    def test_audio_flag_and_count(self):
        self.assertIsNotNone(self.clock)
        self.assertTrue(self.clock.audio)
        self.assertEqual(self.clock.beats, 3)
        self.assertEqual(self.clock.beats_per_bar, 2)

    def test_spikes_at_supplied_times(self):
        energy = self.clock.energy
        for frame in (15, 45, 75):
            self.assertAlmostEqual(float(energy[frame]), 1.0, places=5)
        self.assertLess(float(energy[30]), 0.5 * float(energy[15]))
        self.assertLess(float(energy[60]), 0.5 * float(energy[45]))

    def test_accent_only_on_bar_beats(self):
        accent = self.clock.accent
        self.assertAlmostEqual(float(accent[15]), 1.0, places=5)
        self.assertGreater(float(accent[75]), 0.9)
        self.assertLess(float(accent[45]), 0.05)

    def test_front_tracks_local_interval(self):
        front = self.clock.front
        self.assertEqual(float(front[0]), 0.0)
        self.assertEqual(float(front[10]), 0.0)
        self.assertGreater(float(front[16]), float(front[15]))
        self.assertAlmostEqual(float(front[22]), 7.0 / 30.0, places=4)
        self.assertAlmostEqual(float(front[45]), 0.0, places=5)
        self.assertAlmostEqual(float(front[59]), 14.0 / 30.0, places=4)

    def test_beats_beyond_the_clip_are_ignored(self):
        clock = build_beat(30, FPS, bpm=0.0, audio_beats=[0.0, 5.0])
        self.assertIsNotNone(clock)
        self.assertEqual(clock.beats, 1)
        self.assertTrue(clock.audio)
        self.assertAlmostEqual(float(clock.energy[0]), 1.0, places=5)

    def test_empty_audio_falls_back_to_bpm(self):
        self.assertIsNone(build_beat(30, FPS, bpm=0.0, audio_beats=[]))
        fallback = build_beat(30, FPS, bpm=60.0, audio_beats=[])
        self.assertIsNotNone(fallback)
        self.assertFalse(fallback.audio)

    def test_rejects_invalid_audio_beats(self):
        cases = (
            [0.5, 0.2],
            [-0.1],
            [float("nan")],
            [float("inf")],
            ["0.5"],
            [True],
            0.5,
        )
        for value in cases:
            with self.subTest(value=value):
                with self.assertRaises(StudioError):
                    build_beat(120, FPS, bpm=0.0, audio_beats=value)

    def test_deterministic(self):
        again = build_beat(120, FPS, bpm=0.0, beats_per_bar=2,
                           audio_beats=[0.5, 1.5, 2.5])
        for name in ("energy", "accent", "front"):
            self.assertTrue(np.array_equal(getattr(self.clock, name), getattr(again, name)))


class BeatsFromAudioTests(unittest.TestCase):
    def test_missing_librosa_raises_studio_error(self):
        with mock.patch.dict(sys.modules, {"librosa": None}):
            with self.assertRaisesRegex(StudioError, "librosa"):
                beats_from_audio("track.wav")

    def test_converts_frames_to_sorted_seconds(self):
        fake = types.ModuleType("librosa")
        fake.load = lambda path, sr=22050, mono=False: (np.zeros(8, np.float32), sr)
        fake.beat = types.SimpleNamespace(
            beat_track=lambda y, sr: (120.0, np.array([0, 22050, 11025]))
        )
        fake.frames_to_time = lambda frames, sr: np.asarray(frames, np.float64) / float(sr)
        with mock.patch.dict(sys.modules, {"librosa": fake}):
            moments = beats_from_audio("track.wav")
        self.assertEqual(moments, [0.0, 0.5, 1.0])
        self.assertTrue(all(isinstance(t, float) for t in moments))


class ApplyBeatTests(unittest.TestCase):
    def setUp(self):
        self.clock = build_beat(30, FPS, bpm=60.0)
        self.frame = np.zeros((24, 32, 3), dtype=np.float32)

    def test_zero_strengths_are_identity(self):
        original = self.frame.copy()
        result = apply_beat(self.frame, 0, self.clock, front=0.0, flash=0.0)
        self.assertTrue(np.array_equal(result, original))
        self.assertTrue(np.array_equal(self.frame, original))

    def test_front_changes_pixels_near_its_position(self):
        result = apply_beat(self.frame, 0, self.clock, front=1.0, flash=0.0)
        self.assertFalse(np.array_equal(result, self.frame))
        self.assertEqual(result.shape, self.frame.shape)
        self.assertEqual(result.dtype, np.float32)
        self.assertGreater(float(result[0].mean()), float(result[-1].mean()))
        self.assertTrue(np.all(np.isfinite(result)))

    def test_flash_brightens_the_tip(self):
        result = apply_beat(self.frame, 0, self.clock, front=0.0, flash=1.0,
                            tip=(0.5, 0.2))
        tip_rows = result[4:7, 14:18].mean()
        far_rows = result[18:22, 14:18].mean()
        self.assertGreater(float(tip_rows), float(far_rows))
        self.assertGreater(float(tip_rows), 0.0)

    def test_stays_finite_and_clipped(self):
        rng = np.random.default_rng(7)
        frame = rng.random((24, 32, 3), dtype=np.float32) * 255.0
        result = apply_beat(frame, 3, self.clock, front=0.8, flash=0.6)
        self.assertTrue(np.all(np.isfinite(result)))
        self.assertGreaterEqual(float(result.min()), 0.0)
        self.assertLessEqual(float(result.max()), 255.0)

    def test_index_wraps(self):
        result = apply_beat(self.frame, 12345, self.clock, front=1.0)
        self.assertTrue(np.all(np.isfinite(result)))

    def test_rejects_non_rgb_frames(self):
        for shape in ((24, 32), (24, 32, 4)):
            with self.subTest(shape=shape):
                with self.assertRaises(StudioError):
                    apply_beat(np.zeros(shape, np.float32), 0, self.clock, front=1.0)

    def test_rejects_invalid_tip(self):
        with self.assertRaises(StudioError):
            apply_beat(self.frame, 0, self.clock, front=0.0, flash=1.0, tip="bad")


class DescribeTests(unittest.TestCase):
    def test_describes_bpm_and_audio_clocks(self):
        bpm_text = describe_beat(build_beat(FRAMES, FPS, bpm=72))
        self.assertIn("bpm", bpm_text)
        self.assertIn("4/4", bpm_text)
        audio_text = describe_beat(
            build_beat(120, FPS, bpm=0.0, audio_beats=[0.5, 1.5])
        )
        self.assertIn("audio", audio_text)
        self.assertEqual(describe_beat(None), "no beat")


if __name__ == "__main__":
    unittest.main()
