"""Preset v2 catalog, preset sheets, and source x preset matrix planning."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

import preset_lab
import render_preset
from render_preset import load_render_preset

ROOT = Path(__file__).resolve().parents[1]
DEVOTIONAL = (
    "kali-yantra",
    "sindoor-night",
    "cremation-ash",
    "marigold-dawn",
    "copper-plate",
)


def source_image(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (180, 320), (22, 18, 20)).save(path)
    return path


def preset_file(name) -> Path:
    """Retired looks keep loading by name, so their files stay under test."""
    return render_preset._resolve_path(name)[0]


class Result:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class DevotionalPresetTests(unittest.TestCase):
    def test_all_five_are_v2_explicit_glyph_snapshots(self):
        for name in DEVOTIONAL:
            with self.subTest(name=name):
                defaults, source = load_render_preset(name, style="glyph")
                self.assertEqual(source["preset_version"], 2)
                self.assertEqual(defaults["seconds"], 6.0)
                self.assertEqual(defaults["depth"], "off")
                self.assertIn(defaults["mode"], ("braille", "ramp"))
                self.assertIn(defaults["palette"], ("", "sindoor", "ash", "marigold"))
                self.assertEqual(float(defaults["depth_defocus"]), 0.0)
                raw = json.loads(preset_file(name).read_text(encoding="utf-8"))
                self.assertEqual(raw["version"], 2)
                self.assertEqual(raw["style"], "glyph")
                self.assertIn(raw["family"], ("devotional", "mono"))
                self.assertFalse(raw["requires"]["depth_model"])
                self.assertTrue(raw["look"])


HERITAGE = ("kalighat", "tanjore", "madhubani")
TEXTMODE = ("teletext", "led-matrix")


class HeritagePresetTests(unittest.TestCase):
    def test_each_is_a_full_v2_devotional_print_preset(self):
        for name in HERITAGE:
            with self.subTest(name=name):
                defaults, source = load_render_preset(name, style="glyph")
                self.assertEqual(source["preset_version"], 2)
                self.assertEqual(defaults["depth"], "off")
                self.assertEqual(defaults["print"], "flat")
                raw = json.loads(preset_file(name).read_text(encoding="utf-8"))
                self.assertEqual(raw["family"], "devotional")
                for tag in ("heritage", "print", name):
                    self.assertIn(tag, raw["tags"])
                self.assertIn("inspired by", raw["description"].lower())
                self.assertIn("inspired-by", raw["intent"].lower())
                self.assertFalse(raw["requires"]["depth_model"])
                self.assertEqual(set(raw["look"]), set(render_preset._LOOK_KEYS))

    def test_effects_are_distinct_per_style(self):
        kalighat, _ = load_render_preset("kalighat", style="glyph")
        tanjore, _ = load_render_preset("tanjore", style="glyph")
        madhubani, _ = load_render_preset("madhubani", style="glyph")
        self.assertGreater(float(kalighat["print_edges"]), 0.0)
        self.assertEqual(float(kalighat["gold_leaf"]), 0.0)
        self.assertEqual(kalighat["frame"], "none")
        self.assertGreater(float(tanjore["gold_leaf"]), 0.0)
        self.assertEqual(tanjore["frame"], "gold-leaf")
        self.assertGreater(float(madhubani["print_double_line"]), 0.0)
        self.assertEqual(madhubani["frame"], "floral-border")
        self.assertLessEqual(len(self._inks("kalighat")), 3)
        self.assertLessEqual(len(self._inks("tanjore")), 3)
        self.assertLessEqual(len(self._inks("madhubani")), 3)

    @staticmethod
    def _inks(name):
        raw = json.loads(preset_file(name).read_text(encoding="utf-8"))
        inks = raw["look"]["inks"]
        if isinstance(inks, str):
            return [part for part in inks.split(",") if part.strip()]
        return list(inks)


class ThermalPresetTests(unittest.TestCase):
    def test_thermal_is_a_full_v2_print_snapshot(self):
        defaults, source = load_render_preset("thermal-darshan", style="glyph")
        self.assertEqual(source["preset_version"], 2)
        self.assertEqual(defaults["depth"], "off")
        self.assertEqual(defaults["print"], "thermal")
        self.assertEqual(defaults["camera"], "still")
        self.assertEqual(defaults["seconds"], 6.0)
        raw = json.loads(preset_file("thermal-darshan").read_text(encoding="utf-8"))
        self.assertEqual(raw["family"], "print")
        self.assertEqual(raw["requires"], {"fonts": [], "depth_model": False})
        for tag in ("print", "thermal", "receipt", "paper", "darshan"):
            self.assertIn(tag, raw["tags"])
        self.assertIn("inspired by", raw["description"].lower())
        self.assertIn("inspired-by", raw["intent"].lower())
        self.assertIn("thermal_width", raw["look"])
        self.assertEqual(raw["look"]["thermal_dither"], "atkinson")
        self.assertEqual(raw["look"]["thermal_width"], "0.52")
        self.assertEqual(raw["look"]["thermal_length"], "1.0")
        self.assertEqual(set(raw["look"]), set(render_preset._LOOK_KEYS))


class TextmodePresetTests(unittest.TestCase):
    def test_each_is_a_full_v2_signal_snapshot(self):
        for name in TEXTMODE:
            with self.subTest(name=name):
                defaults, source = load_render_preset(name, style="glyph")
                self.assertEqual(source["preset_version"], 2)
                self.assertEqual(defaults["depth"], "off")
                self.assertEqual(defaults["seconds"], 6.0)
                self.assertIn(defaults["textmode"], ("teletext", "led"))
                raw = json.loads(preset_file(name).read_text(encoding="utf-8"))
                self.assertEqual(raw["family"], "signal")
                self.assertIn("textmode", raw["tags"])
                self.assertIn(name.split("-")[0] if name == "led-matrix" else name, raw["tags"])
                self.assertFalse(raw["requires"]["depth_model"])
                self.assertEqual(set(raw["look"]), set(render_preset._LOOK_KEYS))

    def test_teletext_is_80_cols_and_led_is_portrait(self):
        teletext, _ = load_render_preset("teletext", style="glyph")
        led, _ = load_render_preset("led-matrix", style="glyph")
        self.assertEqual(int(teletext["textmode_cols"]), 80)
        self.assertEqual(teletext["textmode_palette"], "teletext")
        self.assertGreaterEqual(int(led["textmode_cols"]), 64)
        self.assertEqual(led["textmode_palette"], "amber")


class LookSnapshotTests(unittest.TestCase):
    def test_every_shipped_v2_preset_stores_all_look_fields(self):
        paths = sorted(render_preset.PRESET_DIR.glob("*.json"))
        self.assertTrue(paths)
        checked = 0
        for path in paths:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if raw.get("version") != 2 or raw.get("family") == "personal":
                continue  # looks saved from the GUI may predate newer options
            checked += 1
            with self.subTest(preset=path.stem):
                self.assertIsInstance(raw.get("look"), dict)
                self.assertEqual(set(raw["look"]), set(render_preset._LOOK_KEYS))
        self.assertGreater(checked, 0)


class PresetLabTests(unittest.TestCase):
    def test_names_resolve_all_and_reject_blank(self):
        names = preset_lab.resolve_preset_names("all")
        for name in DEVOTIONAL:
            if name != "cremation-ash":
                self.assertIn(name, names)
        self.assertNotIn("cremation-ash", names)  # retired, still loads by name
        self.assertEqual(
            preset_lab.resolve_preset_names("kali-yantra, sindoor-night,kali-yantra"),
            ["kali-yantra", "sindoor-night"],
        )
        with self.assertRaisesRegex(Exception, "needs"):
            preset_lab.resolve_preset_names("")

    def test_sheet_is_three_labelled_panels_wide_and_writes_sidecar(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = source_image(root / "source.png")
            output = root / "looks.png"

            def runner(command, cwd):
                target = Path(command[command.index("-o") + 1])
                Image.new("RGB", (1080, 1920), (40, 20, 10)).save(target)
                return Result()

            written = preset_lab.render_preset_sheet(
                source, ["kali-yantra", "sindoor-night", "marigold-dawn"],
                output, runner=runner,
            )
            self.assertEqual(written, output)
            with Image.open(output) as sheet:
                self.assertEqual(sheet.size[0], 3 * 360 + 4 * 8)
                self.assertEqual(sheet.size[1], 640 + 30 + 2 * 8)
            sidecar = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
            self.assertEqual(sidecar["kind"], "preset_sheet")
            self.assertEqual([item["name"] for item in sidecar["presets"]],
                             ["kali-yantra", "sindoor-night", "marigold-dawn"])
            self.assertEqual(len(sidecar["panels"]), 3)

    def test_matrix_numbers_duplicate_stems_and_writes_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first = source_image(root / "a" / "photo.png")
            second = source_image(root / "b" / "photo.png")
            outdir = root / "matrix"

            def runner(command, cwd):
                target = Path(command[command.index("-o") + 1])
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"mp4")
                return Result()

            records = preset_lab.run_matrix(
                [first, second], outdir, ["kali-yantra"], seconds=1, runner=runner,
            )
            self.assertEqual([record["status"] for record in records], ["ok", "ok"])
            outputs = [Path(record["output"]).name for record in records]
            self.assertEqual(outputs[0], "photo__kali-yantra.mp4")
            self.assertEqual(outputs[1], "photo__kali-yantra_002.mp4")
            self.assertTrue((outdir / outputs[0]).is_file())
            self.assertTrue((outdir / outputs[1]).is_file())
            manifest = json.loads((outdir / "matrix.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["kind"], "preset_matrix")
            self.assertEqual(manifest["summary"], {
                "total": 2, "succeeded": 2, "failed": 0,
            })
            with open(outdir / "matrix.csv", encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual([row["preset"] for row in rows], ["kali-yantra"] * 2)

    def test_catalog_exposes_family_tags_and_intent(self):
        catalog = preset_lab.preset_catalog()
        by_name = {item["name"]: item for item in catalog}
        self.assertIn("riso-kali", by_name)
        self.assertEqual(by_name["riso-kali"]["family"], "print")
        self.assertIn("riso", by_name["riso-kali"]["tags"])
        self.assertTrue(by_name["riso-kali"]["intent"])
        self.assertIn("kali-yantra", by_name)

    def test_build_save_and_import_round_trip(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            payload = preset_lab.build_preset_v2(
                "saved-look",
                look_values={"mode": "braille", "palette": "sindoor"},
                render={"seconds": 6, "bg": "key", "focus": [0.5, 0.36]},
                family="personal", tags=["test"], intent="round trip",
            )
            saved = preset_lab.save_preset_v2(root / "saved-look.json", payload)
            defaults, source = load_render_preset(str(saved), style="glyph")
            self.assertEqual(defaults["palette"], "sindoor")
            self.assertEqual(source["preset_version"], 2)
            imported = preset_lab.import_preset(saved, root / "imported")
            self.assertTrue(imported.is_file())
            with self.assertRaisesRegex(Exception, "already exists"):
                preset_lab.import_preset(saved, root / "imported")
            with self.assertRaisesRegex(Exception, "filename stem"):
                preset_lab.build_preset_v2("bad/name", look_values={})

    def test_render_preset_still_uses_fake_runner(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = source_image(root / "source.png")
            output = root / "preview.png"

            def runner(command, cwd):
                target = Path(command[command.index("-o") + 1])
                Image.new("RGB", (360, 640), (20, 10, 10)).save(target)
                return Result()

            written = preset_lab.render_preset_still(
                source, "kali-yantra", output, runner=runner,
            )
            self.assertEqual(written, output)
            self.assertTrue(output.is_file())

    def test_matrix_rejects_unknown_preset_before_running(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = source_image(root / "photo.png")
            with self.assertRaisesRegex(Exception, "preset not found"):
                preset_lab.plan_matrix([source], root / "out", ["nope"])


if __name__ == "__main__":
    unittest.main()
