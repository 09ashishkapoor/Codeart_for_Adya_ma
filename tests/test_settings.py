"""Headless tests for the tiny GUI preference store."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import studio_settings
from studio_common import StudioError


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.path = self.root / "settings.json"

    def tearDown(self):
        self.temp.cleanup()

    def test_missing_file_returns_defaults_without_creating_it(self):
        settings = studio_settings.load_settings(self.path)
        self.assertEqual(settings, {"version": 1, "out": "", "recent": [], "batch_cpu": 30,
                          "preset": "living-color", "mixes": {}})
        self.assertFalse(self.path.exists())

    def test_default_path_uses_home_and_missing_file_is_safe(self):
        with mock.patch.object(Path, "home", return_value=self.root):
            self.assertEqual(studio_settings.recent_images(), [])
            self.assertEqual(studio_settings.load_settings()["out"], "")

    def test_corrupt_or_wrong_shape_files_return_defaults(self):
        for payload in ("{not json", "[]", '"text"', '{"version": 2, "out": "x"}'):
            with self.subTest(payload=payload):
                self.path.write_text(payload, encoding="utf-8")
                self.assertEqual(
                    studio_settings.load_settings(self.path),
                    {"version": 1, "out": "", "recent": [], "batch_cpu": 30,
                          "preset": "living-color", "mixes": {}},
                )

    def test_bad_field_types_are_sanitized_not_raised(self):
        self.path.write_text(json.dumps({
            "version": 1,
            "out": 5,
            "recent": ["a.jpg", 3, "", "a.jpg", "b.jpg", None],
        }), encoding="utf-8")
        settings = studio_settings.load_settings(self.path)
        self.assertEqual(settings["out"], "")
        self.assertEqual(settings["recent"], ["a.jpg", "b.jpg"])

    def test_save_and_load_round_trip_atomically(self):
        saved = studio_settings.save_settings(
            {"out": str(self.root / "out"), "recent": ["one.jpg"]}, self.path,
        )
        self.assertEqual(saved["version"], studio_settings.SETTINGS_VERSION)
        self.assertEqual(studio_settings.load_settings(self.path), saved)
        self.assertTrue(self.path.is_file())
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), saved)
        # No sibling temporary JSON files survive the atomic replace.
        leftovers = [entry.name for entry in self.root.iterdir()
                     if entry.name != self.path.name]
        self.assertEqual(leftovers, [])

    def test_unknown_keys_are_dropped_on_save(self):
        studio_settings.save_settings(
            {"out": "out", "recent": [], "wat": True}, self.path,
        )
        self.assertEqual(
            sorted(studio_settings.load_settings(self.path)),
            ["batch_cpu", "mixes", "out", "preset", "recent", "version"],
        )

    def test_batch_cpu_round_trips_and_rejects_bad_values(self):
        for value, expected in ((10, 10), (100, 100), (4, 30), (101, 30),
                                ("10", 30), (True, 30)):
            with self.subTest(value=value):
                saved = studio_settings.save_settings({"batch_cpu": value}, self.path)
                self.assertEqual(saved["batch_cpu"], expected)
                self.assertEqual(
                    studio_settings.load_settings(self.path)["batch_cpu"], expected)

    def test_mixes_are_saved_deleted_and_cleaned(self):
        with mock.patch.object(Path, "home", return_value=self.root):
            studio_settings.save_mix("Navratri", ["neon", "xerox"])
            studio_settings.save_mix("Aarti", ["temple"])
            self.assertEqual(studio_settings.saved_mixes(),
                             {"Navratri": ["neon", "xerox"], "Aarti": ["temple"]})
            studio_settings.save_mix("Navratri", [])
            self.assertEqual(studio_settings.saved_mixes(), {"Aarti": ["temple"]})
        saved = studio_settings.save_settings(
            {"mixes": {"ok": ["neon", 3, ""], "": ["neon"], "bad": 5}}, self.path)
        self.assertEqual(saved["mixes"], {"ok": ["neon"]})

    def test_save_failure_raises_studio_error(self):
        blocker = self.root / "blocked"
        blocker.write_text("file", encoding="utf-8")
        with self.assertRaises(StudioError):
            studio_settings.save_settings({"out": "x"}, blocker / "settings.json")

    def test_recent_is_newest_first_deduped_and_capped(self):
        with mock.patch.object(Path, "home", return_value=self.root):
            for index in range(15):
                studio_settings.remember_image(self.root / f"img_{index}.jpg")
            recent = studio_settings.recent_images()
            self.assertEqual(len(recent), studio_settings.MAX_RECENT)
            self.assertEqual(recent[0], str(self.root / "img_14.jpg"))
            self.assertEqual(recent[-1], str(self.root / "img_3.jpg"))

            studio_settings.remember_image(self.root / "img_5.jpg")
            recent = studio_settings.recent_images()
            self.assertEqual(recent[0], str(self.root / "img_5.jpg"))
            self.assertEqual(len(recent), studio_settings.MAX_RECENT)
            self.assertEqual(len(set(recent)), len(recent))

    def test_remember_out_preserves_recent_images(self):
        image = self.root / "photo.jpg"
        out = self.root / "renders"
        with mock.patch.object(Path, "home", return_value=self.root):
            studio_settings.remember_image(image)
            saved = studio_settings.remember_out(out)
            self.assertEqual(saved["out"], str(out))
            self.assertEqual(studio_settings.load_settings()["out"], str(out))
            self.assertEqual(studio_settings.recent_images(), [str(image)])


if __name__ == "__main__":
    unittest.main()
