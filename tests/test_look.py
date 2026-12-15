"""Unit tests for glyph look parsing, presets, and CLI mapping."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from look import (
    DEFAULT_LOOK,
    LOOK_FIELDS,
    Look,
    color_text,
    default_values,
    describe,
    format_look_list,
    load_look_file,
    look_cli_args,
    look_from_values,
    parse_color,
    save_look_file,
    values_from_look,
)
from studio_common import StudioError


class ColorParsingTests(unittest.TestCase):
    def test_accepts_hex_byte_fraction_and_percent_forms(self):
        bytes_value = (230 / 255.0, 26 / 255.0, 18 / 255.0)
        cases = (
            ("#e61a12", bytes_value),
            ("#E61A12", bytes_value),
            ("230,26,18", bytes_value),
            ("0.9,0.1,0.07", (0.9, 0.1, 0.07)),
            ("90%,10%,7%", (0.9, 0.1, 0.07)),
            (" 90% , 10% , 7% ", (0.9, 0.1, 0.07)),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                parsed = parse_color(text)
                for actual, wanted in zip(parsed, expected):
                    self.assertAlmostEqual(actual, wanted, places=12)

    def test_accepts_saved_float_sequence(self):
        self.assertEqual(parse_color([0.9, 0.1, 0.07]), (0.9, 0.1, 0.07))

    def test_off_and_none_disable_a_colour(self):
        for text in ("off", "none", " OFF ", "None"):
            with self.subTest(text=text):
                self.assertIsNone(parse_color(text))

    def test_rejects_invalid_colours(self):
        for text in (
            "red", "#fff", "#gggggg", "1,2", "1,2,3,4", "", "   ", ",,",
            "101%,0%,0%", "1%,2,3", "nan,0,0", "1.2,0,0", "1,2,nan",
        ):
            with self.subTest(text=text):
                with self.assertRaises(StudioError):
                    parse_color(text)
        for value in (3, [1, 2], [1.1, 0, 0], [0, 0, float("inf")]):
            with self.subTest(value=value):
                with self.assertRaises(StudioError):
                    parse_color(value)

    def test_color_text_uses_nearest_byte_values(self):
        self.assertEqual(color_text((0.9, 0.1, 0.07)), "230,26,18")
        self.assertEqual(color_text((1.0, 0.55, 0.25)), "255,140,64")


class DefaultLookTests(unittest.TestCase):
    def test_documented_defaults(self):
        self.assertEqual(DEFAULT_LOOK, Look(
            aura_color=(0.90, 0.10, 0.07),
            aura_strength=1.0,
            aura_cycles=8,
            light_color=(0.22, 0.06, 0.05),
            light_strength=1.0,
            spark_count=55,
            spark_color=(1.0, 0.55, 0.25),
            bloom=1.0,
            flicker=1.0,
            vignette=1.0,
            grain=1.0,
            camera="breath",
            zoom=0.10,
            pan_x=0.0,
            pan_y=0.0,
            pan_cycles=1,
            glow="auto",
        ))

    def test_default_values_round_trip_without_flags(self):
        self.assertEqual(look_from_values({}), DEFAULT_LOOK)
        self.assertEqual(look_from_values(default_values()), DEFAULT_LOOK)
        self.assertEqual(look_cli_args({}), [])
        self.assertEqual(look_cli_args(default_values()), [])

    def test_values_from_look_covers_every_option(self):
        values = values_from_look(DEFAULT_LOOK)
        self.assertEqual(set(values), set(default_values()))
        self.assertEqual(look_from_values(values), DEFAULT_LOOK)

    def test_every_field_is_reachable_from_the_cli_table(self):
        look_fields = {field.look_field for field in LOOK_FIELDS}
        self.assertEqual(look_fields | {"glow"}, set(Look.__dataclass_fields__))

    def test_thermal_fields_round_trip_and_enforce_bounds(self):
        values = default_values()
        values.update({
            "thermal_width": "0.7", "thermal_length": "0.9",
            "thermal_dither": "bayer", "thermal_fade": "0.4",
            "thermal_stamp": "0.8",
        })
        look = look_from_values(values)
        self.assertEqual(look.thermal_dither, "bayer")
        self.assertAlmostEqual(look.thermal_width, 0.7)
        self.assertEqual(values_from_look(look)["thermal_length"], "0.9")
        with self.assertRaises(StudioError):
            look_from_values({"thermal_width": "0.9"})
        with self.assertRaises(StudioError):
            look_from_values({"thermal_dither": "floyd"})


class LookResolutionTests(unittest.TestCase):
    def test_explicit_values_apply(self):
        look = look_from_values({
            "aura": "70,170,255",
            "aura_strength": "0.5",
            "aura_cycles": "0",
            "light": "off",
            "sparks": "3",
            "spark_color": "235,235,235",
            "bloom": "0",
            "flicker": "0",
            "vignette": "0",
            "grain": "0",
            "camera": "pan",
            "zoom": "0.2",
            "pan_x": "0.1",
            "pan_y": "-0.1",
            "pan_cycles": "3",
        })
        self.assertEqual(look.aura_strength, 0.5)
        self.assertEqual(look.aura_cycles, 0)
        self.assertEqual(look.light_strength, 0.0)
        self.assertEqual(look.spark_count, 3)
        self.assertEqual(look.bloom, 0.0)
        self.assertEqual(look.camera, "pan")
        self.assertEqual(look.zoom, 0.2)
        self.assertEqual(look.pan_x, 0.1)
        self.assertEqual(look.pan_y, -0.1)
        self.assertEqual(look.pan_cycles, 3)

    def test_preset_then_explicit_value_overrides(self):
        warm = look_from_values({"look": "warm"})
        overridden = look_from_values({"look": "warm", "aura": "off"})
        self.assertGreater(warm.aura_color[0], 0.99)
        self.assertEqual(overridden.aura_strength, 0.0)
        self.assertEqual(overridden.light_color, warm.light_color)

    def test_glow_off_is_a_master_switch(self):
        look = look_from_values({"glow": "off", "vignette": "0", "grain": "0"})
        self.assertEqual(look.glow, "off")
        self.assertEqual(look.aura_strength, 0.0)
        self.assertEqual(look.light_strength, 0.0)
        self.assertEqual(look.spark_count, 0)
        self.assertEqual(look.bloom, 0.0)
        self.assertEqual(look.vignette, 0.0)
        self.assertEqual(look.grain, 0.0)
        self.assertEqual(look.flicker, 1.0)

    def test_off_colour_wins_over_explicit_strength(self):
        self.assertEqual(
            look_from_values({"aura": "off", "aura_strength": "1.5"}).aura_strength,
            0.0,
        )
        self.assertEqual(
            look_from_values({"light": "none", "light_strength": "2"}).light_strength,
            0.0,
        )
        self.assertEqual(
            look_from_values({"spark_color": "off"}).spark_count,
            0,
        )

    def test_rejects_out_of_range_or_malformed_values(self):
        cases = (
            {"aura_strength": "-0.1"}, {"aura_strength": "2.1"},
            {"aura_strength": "nan"}, {"aura_strength": "inf"},
            {"aura_cycles": "-1"}, {"aura_cycles": "25"}, {"aura_cycles": "1.5"},
            {"sparks": "-1"}, {"sparks": "201"}, {"sparks": "True"},
            {"bloom": "2.1"}, {"flicker": "1.1"}, {"vignette": "-0.1"},
            {"grain": "2.1"}, {"zoom": "0.31"},
            {"pan_x": "0.21"}, {"pan_y": "-0.21"},
            {"pan_cycles": "0"}, {"pan_cycles": "7"},
            {"camera": "orbit"}, {"glow": "yes"},
            {"aura_cycles": 1.5}, {"sparks": 2.5}, {"pan_cycles": 2.5},
        )
        for values in cases:
            with self.subTest(values=values):
                with self.assertRaises(StudioError):
                    look_from_values(values)

    def test_unknown_preset_is_a_clear_error(self):
        with self.assertRaisesRegex(StudioError, "unknown look preset"):
            look_from_values({"look": "no-such-look"})

    def test_preset_emits_only_the_preset(self):
        values = values_from_look(look_from_values({"look": "warm"}))
        values["look"] = "warm"
        self.assertEqual(look_cli_args(values), ["--look", "warm"])

    def test_cli_args_emit_only_changes(self):
        values = default_values()
        values.update({"aura": "70,170,255", "camera": "both", "pan_y": "0.04"})
        self.assertEqual(
            look_cli_args(values),
            ["--aura", "70,170,255", "--camera", "both", "--pan-y", "0.04"],
        )

    def test_glow_off_does_not_emit_redundant_zero_flags(self):
        args = look_cli_args({"glow": "off", "grain": "0", "camera": "pan",
                              "pan_x": "0.05"})
        self.assertEqual(
            args,
            ["--glow", "off", "--grain", "0.0", "--camera", "pan", "--pan-x", "0.05"],
        )

    def test_describe_summarizes_the_resolved_look(self):
        text = describe({"look": "warm", "camera": "both", "pan_y": "0.04"})
        self.assertIn("warm", text)
        self.assertIn("camera both", text)
        self.assertIn("pan 0,0.04", text)
        self.assertIn("glow off", describe({"glow": "off"}))


class PresetFileTests(unittest.TestCase):
    def test_save_and_load_round_trip(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "cool.json"
            values = {"aura": "70,170,200", "light": "40,120,200",
                      "camera": "pan", "pan_x": "0.05", "sparks": "10"}
            saved = save_look_file(path, values, name="cool-saved")
            self.assertEqual(saved, path)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["version"], 1)
            self.assertEqual(data["name"], "cool-saved")
            self.assertEqual(data["aura"], [70 / 255.0, 170 / 255.0, 200 / 255.0])

            resolved = look_from_values(values)
            self.assertEqual(look_from_values({"look": str(path)}), resolved)
            self.assertEqual(look_from_values(load_look_file(path)), resolved)

    def test_named_saved_look_resolves_from_the_looks_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            with mock.patch("look.LOOKS_DIR", directory):
                save_look_file(directory / "custom.json", {"bloom": "0.25"})
                self.assertEqual(
                    look_from_values({"look": "custom"}).bloom,
                    0.25,
                )
                self.assertIn("custom", format_look_list())

    def test_rejects_malformed_or_unknown_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bad_json = root / "bad.json"
            bad_json.write_text("{not json", encoding="utf-8")
            with self.assertRaises(StudioError):
                load_look_file(bad_json)

            unknown = root / "unknown.json"
            unknown.write_text(json.dumps({"version": 1, "mystery": 1}), encoding="utf-8")
            with self.assertRaisesRegex(StudioError, "unknown keys"):
                load_look_file(unknown)

            version = root / "version.json"
            version.write_text(json.dumps({"version": 99}), encoding="utf-8")
            with self.assertRaisesRegex(StudioError, "unsupported version"):
                load_look_file(version)

            not_object = root / "list.json"
            not_object.write_text("[]", encoding="utf-8")
            with self.assertRaisesRegex(StudioError, "JSON object"):
                load_look_file(not_object)

    def test_builtin_presets_are_listed(self):
        listing = format_look_list()
        for name in ("default", "warm", "cool", "mono", "glowless"):
            self.assertIn(name, listing)


if __name__ == "__main__":
    unittest.main()
