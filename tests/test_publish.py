"""Music tracks, post images, and the cut-out worker."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

import cutouts
import publish
from studio_common import StudioError, encode_video

FFMPEG, FFPROBE = shutil.which("ffmpeg"), shutil.which("ffprobe")


class PostImageTests(unittest.TestCase):
    def test_images_are_portrait_posts_around_the_subject_and_focus(self):
        frame = np.zeros((1920, 1080, 3), np.uint8)
        frame[288:1536] = 90                 # the safe area holds the subject
        frame[680:700, 530:550] = (255, 0, 0)  # the face, at the default focus
        whole, close = publish.post_images(
            frame, (0.5, 0.36), {"y": 288, "height": 1248})
        self.assertEqual((whole.size, close.size), ((1080, 1350),) * 2)
        lit = np.flatnonzero(np.asarray(whole)[:, 5, 0])
        self.assertEqual(len(lit), 1536 - 288)
        red = np.argwhere(np.asarray(close)[..., 0] > 200).mean(axis=0)
        self.assertTrue(np.all(np.abs(red - (675, 540)) < 12), red)

    def test_a_tall_subject_keeps_its_head(self):
        frame = np.zeros((1920, 1080, 3), np.uint8)
        frame[150:1780] = 90
        whole, _ = publish.post_images(frame, (0.5, 0.36), {"y": 150, "height": 1630})
        self.assertEqual(np.flatnonzero(np.asarray(whole)[:, 5, 0])[0],
                         publish.HEAD_ROOM)

    def test_a_focus_at_the_edge_stays_inside_the_frame(self):
        frame = np.full((1920, 1080, 3), 7, np.uint8)
        for focus in ((0, 0), (1, 1)):
            _, close = publish.post_images(
                frame, focus, {"y": 0, "height": 1920})
            self.assertEqual(np.asarray(close).min(), 7)


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg is required")
class MusicTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def _tone(self, name, seconds):
        path = self.root / name
        subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i",
                        f"sine=frequency=440:duration={seconds}", str(path)], check=True)
        return path

    def _levels(self, music, parts):
        """Encode a 3 s clip and return its loudness in equal parts."""
        out = self.root / "clip.mp4"
        frames = (np.zeros((64, 64, 3), np.uint8) for _ in range(90))
        encode_video(out, frames, 90, width=64, height=64, music=music)
        raw = subprocess.run([FFMPEG, "-v", "error", "-i", str(out), "-vn", "-f", "f32le",
                              "-ac", "1", "-"], capture_output=True, check=True).stdout
        samples = np.frombuffer(raw, "<f4")
        self.assertAlmostEqual(len(samples) / 48000, 3.0, delta=0.03)
        return [float(np.sqrt((part ** 2).mean())) for part in np.array_split(samples, parts)]

    def test_long_track_is_trimmed_and_faded(self):
        levels = self._levels(publish.load_music(self._tone("a.mp3", 9), 4, FFPROBE), 6)
        self.assertGreater(levels[1], 0.05)
        self.assertLess(levels[-1], levels[1] * 0.4)

    def test_short_track_fades_before_its_silence(self):
        levels = self._levels(publish.load_music(self._tone("a.wav", 1), 0, FFPROBE), 6)
        self.assertGreater(levels[0], 0.05)
        self.assertLess(max(levels[2:]), 0.001)

    def test_bad_tracks_are_refused_before_rendering(self):
        self.assertIsNone(publish.load_music("", 0, FFPROBE))
        picture = self.root / "p.png"
        Image.new("RGB", (8, 8)).save(picture)
        tone = self._tone("a.wav", 2)
        for path, start, message in ((self.root / "no.mp3", 0, "not found"),
                                     (picture, 0, "no playable audio"),
                                     (tone, 5, "only 2.0s long"),
                                     (tone, -1, ">= 0")):
            with self.subTest(message=message), \
                    self.assertRaisesRegex(StudioError, message):
                publish.load_music(path, start, FFPROBE)


class CutoutWorkerTests(unittest.TestCase):
    def test_photos_are_cut_once_and_a_broken_one_is_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            Image.new("RGB", (60, 80), (200, 40, 40)).save(root / "a.png")
            (root / "bad.png").write_bytes(b"nope")
            calls, lines = [], []

            def remove(image):
                calls.append(image.size)
                cut = image.convert("RGBA")
                cut.putalpha(0)
                return cut

            photos = [str(root / "bad.png"), str(root / "a.png")]
            for _ in range(2):
                failed = cutouts.make_cutouts(photos, root / "cache", root / "out",
                                              remove=remove, report=lines.append)
                self.assertEqual(failed, 1)
            self.assertEqual(calls, [(60, 80)])  # the second run used the cache
            self.assertTrue(lines[0].startswith("failed 0 "))
            self.assertEqual(lines[1:3], ["photo 1", "cut 1"])
            for name, red in (("1_photo.png", True), ("1_cut.png", False)):
                image = Image.open(root / "out" / name)
                self.assertEqual(image.size, cutouts.THUMB)
                self.assertEqual(image.getpixel((180, 240))[0] > 150, red)

    def test_command_line_reads_a_json_list(self):
        with tempfile.TemporaryDirectory() as temp:
            listing = Path(temp) / "photos.json"
            listing.write_text(json.dumps([]), encoding="utf-8")
            self.assertEqual(cutouts.main(
                [str(listing), "--cache", temp + "/c", "--out", temp + "/o"]), 0)


if __name__ == "__main__":
    unittest.main()
