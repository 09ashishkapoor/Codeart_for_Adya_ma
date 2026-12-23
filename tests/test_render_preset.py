"""Render-preset loading, validation, precedence, and format checks."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import ascii_reel
import look as look_mod
import render_preset
import reveal_reel
from render_preset import load_render_preset, preset_value
from studio_common import StudioError, file_sha256


ROOT = Path(__file__).resolve().parents[1]


def _full_look_snapshot(**overrides):
    """A complete look snapshot in the same option form saved looks use."""
    values = look_mod.values_from_look(look_mod.DEFAULT_LOOK)
    values.pop("look", None)
    values.update(overrides)
    return values


def _v2_glyph_payload():
    return {
        "version": 2,
        "style": "glyph",
        "name": "midnight",
        "description": "A complete version 2 glyph preset.",
        "family": "cinematic",
        "tags": ["dark", "slow"],
        "intent": "moody logo sting",
        "render": {
            "seconds": 12,
            "frames": 6,
            "seed": 42,
            "margin": 0.08,
            "safe_area": False,
            "bg": "auto",
            "crf": 20,
            "reveal": 1.5,
            "focus": [0.25, 0.75],
        },
        "look": _full_look_snapshot(
            palette="ash", camera="still", glow="off", rays=1.5,
        ),
        "overlay": {
            "title": "Hi",
            "end_card": "End",
            "mantra": ["a", "b"],
            "hud": "100",
            "guides": True,
        },
        "requires": {"fonts": ["latin", "devanagari"], "depth_model": False},
    }


class PresetLoadingTests(unittest.TestCase):
    def test_builtin_glyph_preset_resolves_current_defaults(self):
        defaults, source = load_render_preset("glyph", style="glyph")
        self.assertEqual(defaults, {
            "bg": "key",
            "crf": 18,
            "focus": (0.5, 0.36),
            "look": "default",
            "margin": 0.06,
            "reveal": 0.0,
            "safe_area": "on",
            "seconds": 10.0,
            "seed": 1234,
        })
        self.assertEqual(source["preset"], "glyph")
        self.assertIsNone(source["file"])
        self.assertEqual(source["preset_version"], 1)
        self.assertEqual(source["sha256"], file_sha256(render_preset.RETIRED_DIR / "glyph.json"))

    def test_builtin_reveal_preset_resolves_current_defaults(self):
        defaults, source = load_render_preset("reveal", style="reveal")
        self.assertEqual(defaults, {
            "bg": "auto",
            "crf": 18,
            "focus": (0.5, 0.4),
            "levels": 5,
            "margin": 0.12,
            "quote": "",
            "safe_area": "on",
            "seconds": 7.0,
            "seed": 7,
        })
        self.assertEqual(source["preset"], "reveal")
        self.assertEqual(source["preset_version"], 1)

    def test_explicit_file_is_recorded_by_basename(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "mine.json"
            path.write_text(
                json.dumps({"version": 1, "style": "glyph",
                            "settings": {"seconds": 4, "safe_area": False}}),
                encoding="utf-8",
            )
            defaults, source = load_render_preset(str(path), style="glyph")
            digest = file_sha256(path)
        self.assertEqual(defaults, {"seconds": 4.0, "safe_area": "off"})
        self.assertEqual(source, {
            "preset": None,
            "file": "mine.json",
            "preset_version": 1,
            "sha256": digest,
        })

    def _rejects(self, payload, *, style="glyph", message="preset"):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "bad.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(StudioError, message):
                load_render_preset(str(path), style=style)

    def test_unknown_settings_meta_and_types_are_rejected(self):
        self._rejects({"settings": {"secnds": 4}}, message="unknown setting")
        self._rejects({"settings": {"seconds": 4}, "extra": 1}, message="unknown key")
        self._rejects({"settings": {"seconds": "4"}}, message="must be a number")
        self._rejects({"settings": {"seed": True}}, message="must be an integer")
        self._rejects({"settings": {"safe_area": "on"}}, message="true or false")
        self._rejects({"settings": {"bg": "blue"}}, message="'key' or 'auto'")
        self._rejects({"settings": {"focus": [0.5]}}, message=r"\[fx, fy\]")
        self._rejects({"version": 3, "settings": {}}, message="version must be 1 or 2")
        self._rejects({"style": "reveal", "settings": {}}, message="style is 'reveal'")
        self._rejects({"settings": []}, message="missing 'settings' object")

    def test_missing_name_and_malformed_json_are_clear_errors(self):
        with self.assertRaisesRegex(StudioError, "preset not found"):
            load_render_preset("does-not-exist", style="glyph")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "broken.json"
            path.write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(StudioError, "invalid JSON"):
                load_render_preset(str(path), style="glyph")


class PresetV2LoadingTests(unittest.TestCase):
    def _load(self, payload, *, style="glyph", name="preset.json"):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        defaults, source = load_render_preset(str(path), style=style)
        return defaults, source, path

    def _rejects(self, payload, message, *, style="glyph"):
        with self.assertRaisesRegex(StudioError, message):
            self._load(payload, style=style)

    def test_full_snapshot_resolves_every_section(self):
        payload = _v2_glyph_payload()
        defaults, source, path = self._load(payload)

        expected_look = look_mod.values_from_look(
            look_mod.look_from_values(payload["look"])
        )
        expected_look.pop("look")
        expected = {
            "seconds": 12.0,
            "frames": 6,
            "seed": 42,
            "margin": 0.08,
            "safe_area": "off",
            "bg": "auto",
            "crf": 20,
            "reveal": 1.5,
            "focus": (0.25, 0.75),
        }
        expected.update(expected_look)
        expected.update(payload["overlay"])
        self.assertEqual(defaults, expected)
        self.assertNotIn("look", defaults)
        self.assertEqual(defaults["palette"], "ash")
        self.assertEqual(defaults["camera"], "still")
        self.assertEqual(defaults["glow"], "off")
        self.assertEqual(source, {
            "preset": None,
            "file": "preset.json",
            "preset_version": 2,
            "sha256": file_sha256(path),
        })

    def test_each_v2_section_loads_on_its_own(self):
        base = {"version": 2, "style": "glyph", "render": {}}

        defaults, _, _ = self._load(base)
        self.assertEqual(defaults, {})

        metadata = {
            **base,
            "name": "n",
            "description": "d",
            "family": "f",
            "tags": [],
            "intent": "i",
            "requires": {"fonts": ["latin"], "depth_model": True},
        }
        defaults, _, _ = self._load(metadata)
        self.assertEqual(defaults, {})

        render = {**base, "render": {"seconds": 3, "safe_area": True}}
        defaults, _, _ = self._load(render)
        self.assertEqual(defaults, {"seconds": 3.0, "safe_area": "on"})

        look_only = {**base, "look": {"palette": "ash", "glow": "off", "rays": 0.5}}
        defaults, _, _ = self._load(look_only)
        self.assertNotIn("look", defaults)
        self.assertEqual(
            set(defaults),
            set(look_mod.values_from_look(look_mod.DEFAULT_LOOK)) - {"look"},
        )
        self.assertEqual(defaults["palette"], "ash")
        self.assertEqual(defaults["rays"], "0.5")

        overlay_only = {
            **base,
            "overlay": {
                "title": "T",
                "end_card": "E",
                "mantra": ["m1", "m2"],
                "hud": "H",
                "guides": True,
            },
        }
        defaults, _, _ = self._load(overlay_only)
        self.assertEqual(defaults, {
            "title": "T",
            "end_card": "E",
            "mantra": ["m1", "m2"],
            "hud": "H",
            "guides": True,
        })

        reveal = {
            "version": 2,
            "style": "reveal",
            "render": {"levels": 3, "quote": "one|two"},
            "overlay": {"guides": False},
        }
        defaults, _, _ = self._load(reveal, style="reveal")
        self.assertEqual(defaults, {"levels": 3, "quote": "one|two", "guides": False})

    def test_unknown_keys_are_rejected_in_every_section(self):
        base = {"version": 2, "style": "glyph", "render": {}}
        self._rejects({**base, "extra": 1}, "unknown key")
        self._rejects({**base, "render": {"secnds": 4}}, "unknown render setting")
        self._rejects({**base, "render": {"levels": 4}}, "unknown render setting")
        self._rejects({**base, "look": {"wobble": 1}}, "unknown look setting")
        self._rejects({**base, "overlay": {"caption": "x"}}, "unknown overlay setting")
        self._rejects({**base, "requires": {"audio": True}}, "unknown requires key")

    def test_required_shape_and_types_are_rejected(self):
        self._rejects({"version": 3, "style": "glyph", "render": {}},
                      "version must be 1 or 2")
        self._rejects({"version": 2, "style": "glyph"}, "missing 'render'")
        self._rejects({"version": 2, "render": {}}, "missing 'style'")
        self._rejects({"version": 2, "style": 5, "render": {}},
                      "'style' must be a string")
        self._rejects({"version": 2, "style": "reveal", "render": {}},
                      "style is 'reveal'")
        self._rejects({"version": 2, "style": "glyph", "render": []},
                      "missing 'render' object")
        self._rejects({"version": 2, "style": "glyph", "render": {"seconds": "4"}},
                      "must be a number")
        self._rejects({"version": 2, "style": "glyph", "render": {"seed": True}},
                      "must be an integer")
        self._rejects({"version": 2, "style": "glyph", "render": {"safe_area": "on"}},
                      "true or false")
        self._rejects({"version": 2, "style": "glyph", "render": {"bg": "blue"}},
                      "'key' or 'auto'")
        self._rejects({"version": 2, "style": "glyph", "render": {"focus": [0.5]}},
                      r"\[fx, fy\]")
        self._rejects({"version": 2, "style": "reveal", "render": {"quote": 5}},
                      "must be a string", style="reveal")

    def test_unknown_metadata_and_requires_types_are_rejected(self):
        base = {"version": 2, "style": "glyph", "render": {}}
        self._rejects({**base, "name": 1}, "'name' must be a string")
        self._rejects({**base, "family": 3}, "'family' must be a string")
        self._rejects({**base, "intent": []}, "'intent' must be a string")
        self._rejects({**base, "tags": "dark"}, "list of strings")
        self._rejects({**base, "requires": []}, "'requires' must be a JSON object")
        self._rejects({**base, "requires": {"fonts": "latin"}}, "list of strings")
        self._rejects({**base, "requires": {"depth_model": "yes"}}, "true or false")

    def test_look_snapshot_types_and_embedded_paths_are_rejected(self):
        base = {"version": 2, "style": "glyph", "render": {}}
        self._rejects({**base, "look": []}, "'look' must be a JSON object")
        self._rejects({**base, "look": {"palette": "nope"}}, "must be one of")
        self._rejects({**base, "look": {"glow": "sometimes"}}, "auto or off")
        self._rejects({**base, "look": {"aura_strength": 99}}, "must be a finite")
        self._rejects({**base, "look": {"audio": "song.mp3"}}, "must be empty")
        self._rejects({**base, "look": {"audio": 5}}, "must be a string")
        self._rejects({**base, "look": {"depth_model": "model.onnx"}}, "must be empty")

    def test_overlay_types_are_rejected(self):
        base = {"version": 2, "style": "glyph", "render": {}}
        self._rejects({**base, "overlay": []}, "'overlay' must be a JSON object")
        self._rejects({**base, "overlay": {"guides": "on"}},
                      "overlay setting 'guides' must be true or false")
        self._rejects({**base, "overlay": {"title": 5}},
                      "setting 'title' must be a string")
        self._rejects({**base, "overlay": {"mantra": [1]}},
                      "string or a list of strings")


class PresetCliPrecedenceTests(unittest.TestCase):
    def test_preset_supplies_defaults_and_explicit_flags_win(self):
        plain = ascii_reel._parse_args(["photo.jpg"])
        preset = ascii_reel._parse_args(["photo.jpg", "--preset", "glyph"])
        for attribute in ("seconds", "frames", "seed", "margin", "safe_area", "bg",
                          "crf", "reveal", "focus"):
            with self.subTest(attribute=attribute):
                self.assertEqual(getattr(preset, attribute), getattr(plain, attribute))
        self.assertEqual(preset.look, "default")
        self.assertEqual(preset.preset_source["preset"], "glyph")
        self.assertEqual(preset.preset_source["preset_version"], 1)

        overridden = ascii_reel._parse_args([
            "photo.jpg", "--preset", "glyph", "--seconds", "4", "--seed", "9",
        ])
        self.assertEqual(overridden.seconds, 4.0)
        self.assertEqual(overridden.seed, 9)

    def test_preset_equals_flag_form_and_last_value_wins(self):
        self.assertEqual(preset_value(["--preset", "a.json"]), "a.json")
        self.assertEqual(preset_value(["--preset=b.json"]), "b.json")
        self.assertEqual(preset_value(["--preset", "a.json", "--preset=c.json"]), "c.json")
        self.assertIsNone(preset_value(["photo.jpg"]))

    def test_reveal_main_applies_preset_before_parsing(self):
        parser = reveal_reel.build_parser()
        source = reveal_reel.apply_preset(parser, ["photo.jpg", "--preset", "reveal"],
                                          style="reveal")
        args = parser.parse_args(["photo.jpg", "--preset", "reveal"])
        self.assertEqual(args.seconds, 7.0)
        self.assertEqual(args.seed, 7)
        self.assertEqual(source["preset"], "reveal")
        self.assertEqual(source["preset_version"], 1)


class PresetV2CliPrecedenceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "midnight.json"
        self.payload = _v2_glyph_payload()
        self.path.write_text(json.dumps(self.payload), encoding="utf-8")

    def test_v2_defaults_resolve_a_complete_look(self):
        args = ascii_reel._parse_args(["photo.jpg", "--preset", str(self.path)])
        self.assertEqual(args.seconds, 12.0)
        self.assertEqual(args.safe_area, "off")
        self.assertEqual(args.focus, (0.25, 0.75))
        self.assertEqual(args.palette, "ash")
        self.assertEqual(args.camera, "still")
        self.assertEqual(args.glow, "off")
        self.assertEqual(args.rays, 1.5)
        self.assertIsNone(args.look)
        self.assertEqual(args.title, "Hi")
        self.assertTrue(args.guides)
        self.assertEqual(args.preset_source["preset_version"], 2)
        resolved = look_mod.look_from_values(vars(args))
        self.assertEqual(resolved.palette, "ash")
        self.assertEqual(resolved.camera, "still")
        self.assertEqual(resolved.glow, "off")

    def test_explicit_look_overrides_the_v2_snapshot(self):
        args = ascii_reel._parse_args([
            "photo.jpg", "--preset", str(self.path), "--look", "neon",
        ])
        self.assertEqual(args.look, "neon")
        self.assertIsNone(args.palette)
        self.assertIsNone(args.rays)
        self.assertEqual(args.seconds, 12.0)  # render defaults still apply
        self.assertTrue(args.guides)          # overlay defaults still apply
        resolved = look_mod.look_from_values(vars(args))
        self.assertEqual(resolved.palette, "")
        self.assertEqual(resolved.camera, "breath")
        self.assertEqual(resolved.glow, "auto")

    def test_individual_look_flags_override_snapshot_fields(self):
        args = ascii_reel._parse_args([
            "photo.jpg", "--preset", str(self.path),
            "--palette", "marigold", "--glow", "auto", "--camera", "pan",
        ])
        self.assertEqual(args.palette, "marigold")
        self.assertEqual(args.glow, "auto")
        self.assertEqual(args.camera, "pan")
        self.assertEqual(args.rays, 1.5)  # untouched snapshot field remains
        self.assertEqual(args.seconds, 12.0)

    def test_reveal_style_uses_render_and_overlay_defaults(self):
        payload = {
            "version": 2,
            "style": "reveal",
            "render": {
                "seconds": 9,
                "frames": 0,
                "seed": 11,
                "margin": 0.1,
                "safe_area": False,
                "bg": "key",
                "crf": 22,
                "levels": 3,
                "focus": [0.4, 0.6],
                "quote": "one|two",
            },
            "overlay": {
                "title": "Start", "end_card": "Fin",
                "mantra": ["a", "b"], "hud": "42", "guides": True,
            },
        }
        path = Path(self.temporary.name) / "reveal_v2.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        parser = reveal_reel.build_parser()
        source = reveal_reel.apply_preset(
            parser, ["photo.jpg", "--preset", str(path)], style="reveal",
        )
        args = parser.parse_args(["photo.jpg", "--preset", str(path)])
        self.assertEqual(source["preset_version"], 2)
        self.assertEqual(args.seconds, 9.0)
        self.assertEqual(args.levels, 3)
        self.assertEqual(args.quote, "one|two")
        self.assertEqual(args.focus, (0.4, 0.6))
        self.assertEqual(args.safe_area, "off")
        self.assertEqual(args.title, "Start")
        self.assertEqual(args.mantra, ["a", "b"])
        self.assertTrue(args.guides)


if __name__ == "__main__":
    unittest.main()
