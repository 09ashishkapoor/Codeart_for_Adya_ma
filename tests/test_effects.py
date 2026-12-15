"""Integration tests for print, signal, glyph packs, frames, motion and draft."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from PIL import Image, ImageDraw

import ascii_reel
import render_preset
import reveal_reel
from studio_common import require_ffmpeg

ROOT = Path(__file__).resolve().parents[1]


def source_image(path: Path) -> Path:
    image = Image.new("RGB", (540, 960), (4, 3, 6))
    draw = ImageDraw.Draw(image)
    for y in range(960):
        shade = int(10 + 28 * y / 959)
        draw.line((0, y, 539, y), fill=(shade, max(0, shade - 5), max(0, shade - 9)))
    draw.ellipse((80, 55, 460, 570), fill=(150, 94, 56))
    draw.ellipse((150, 140, 390, 450), fill=(210, 170, 120))
    draw.rectangle((198, 210, 246, 244), fill=(20, 14, 10))
    draw.rectangle((294, 210, 342, 244), fill=(20, 14, 10))
    draw.polygon(((40, 958), (180, 520), (260, 958)), fill=(120, 18, 18))
    draw.polygon(((280, 958), (360, 500), (510, 958)), fill=(20, 80, 90))
    image.save(path)
    return path


def run_main(arguments):
    stdout, stderr = io.StringIO(), io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = ascii_reel.main(arguments)
    return code, stdout.getvalue(), stderr.getvalue()


class PresetCatalogTests(unittest.TestCase):
    def test_all_new_packs_load_with_expected_effects(self):
        expected = {
            "riso-kali": ("print", "riso"),
            "xerox": ("print", "xerox"),
            "newsprint": ("print", "halftone"),
            "blueprint": ("print", "halftone"),
            "vhs-darshan": ("signal", "vhs"),
            "phosphor": ("signal", "phosphor"),
            "shade-soft": ("glyph_set", "shade"),
            "block-poster": ("glyph_set", "blocks"),
            "tarot-ink": ("frame", "torn-paper"),
            "film-strip": ("frame", "film"),
            "darshan-open": ("accent", "beam-sweep"),
            "signal-cut": ("accent", "decrypt"),
            "ash-close": ("accent", "burn"),
            "kalighat": ("print", "flat"),
            "tanjore": ("print", "flat"),
            "madhubani": ("print", "flat"),
            "teletext": ("textmode", "teletext"),
            "led-matrix": ("textmode", "led"),
            "thermal-darshan": ("print", "thermal"),
        }
        for name, (key, value) in expected.items():
            with self.subTest(name=name):
                defaults, source = render_preset.load_render_preset(name, style="glyph")
                self.assertEqual(source["preset_version"], 2)
                self.assertEqual(defaults[key], value)
                self.assertEqual(defaults["depth"], "off")
                self.assertEqual(defaults["seconds"], 6.0)


class EffectIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = source_image(self.root / "source.png")
        self.base = self.root / "base.png"
        code, _, err = run_main([str(self.source), "--still", "1", "-o", str(self.base)])
        self.assertEqual(code, 0, err)
        self.baseline = self.base.read_bytes()

    def tearDown(self):
        self.temp.cleanup()

    def render(self, name, extra):
        output = self.root / name
        code, stdout, stderr = run_main(
            [str(self.source), "--still", "1", "-o", str(output), *extra]
        )
        self.assertEqual(code, 0, stderr or stdout)
        return output, json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))

    def test_riso_print_changes_pixels_and_records_settings(self):
        output, sidecar = self.render("riso.png", [
            "--print", "riso", "--paper", "0.96,0.94,0.88",
            "--inks", "#0078BF,#FF48B0,#FFE800", "--screen-period", "6",
            "--screen-angles", "15,75,0", "--misregistration", "2",
        ])
        self.assertNotEqual(output.read_bytes(), self.baseline)
        self.assertEqual(sidecar["print"]["mode"], "riso")
        self.assertEqual(len(sidecar["print"]["inks"]), 3)
        self.assertEqual(
            sidecar["print"]["ink_order"], sidecar["print"]["inks"]
        )
        self.assertEqual(sidecar["print"]["screen_angles"], [15.0, 75.0, 0.0])
        self.assertIsNone(sidecar["print"]["thermal"])

    def test_thermal_changes_pixels_and_records_receipt(self):
        output, sidecar = self.render("thermal.png", [
            "--print", "thermal", "--thermal-dither", "bayer",
            "--thermal-width", "0.62", "--thermal-length", "0.94",
            "--thermal-fade", "0.55", "--thermal-stamp", "1.0",
        ])
        self.assertNotEqual(output.read_bytes(), self.baseline)
        record = sidecar["print"]
        self.assertEqual(record["mode"], "thermal")
        block = record["thermal"]
        self.assertIsNotNone(block)
        self.assertEqual(block["paper_px"], [670, 1805])
        self.assertEqual(block["paper_origin"], [205, 57])
        self.assertEqual(block["dot_matrix"], [384, 1150])
        self.assertEqual(block["dither"], "bayer")
        self.assertEqual(block["stamp_text"], "20/05/2026 12:34")
        self.assertEqual(block["barcode"], "procedural-60-module")
        self.assertTrue(block["paper_texture"])
        self.assertTrue(block["tear_edge"])
        self.assertEqual(block["boil_period_frames"], 1)

    def test_flat_heritage_flags_change_pixels_and_record_finish(self):
        output, sidecar = self.render("heritage.png", [
            "--print", "flat", "--paper", "0.94,0.90,0.79",
            "--inks", "#D33A16,#0C0A09", "--print-invert", "on",
            "--print-edges", "0.9", "--print-double-line", "2",
            "--gold-leaf", "0.5", "--frame", "floral-border",
        ])
        self.assertNotEqual(output.read_bytes(), self.baseline)
        record = sidecar["print"]
        self.assertEqual(record["mode"], "flat")
        self.assertEqual(record["ink_order"], record["inks"])
        self.assertEqual(record["edges"], 0.9)
        self.assertEqual(record["double_line"], 2.0)
        self.assertEqual(record["gold_leaf"], 0.5)
        self.assertEqual(
            record["gold_leaf_seed"],
            (1234 * 0x9E3779B1 + 0x47C0A11) & 0xFFFFFFFF,
        )
        self.assertIn("0x9E3779B1", record["gold_leaf_seed_derivation"])
        self.assertEqual(sidecar["frame"]["style"], "floral-border")

    def test_textmode_changes_pixels_and_records_grid(self):
        output, sidecar = self.render("teletext.png", [
            "--textmode", "teletext", "--textmode-cols", "80",
            "--textmode-palette", "teletext",
        ])
        self.assertNotEqual(output.read_bytes(), self.baseline)
        block = sidecar["textmode"]
        self.assertEqual(block["mode"], "teletext")
        self.assertEqual(block["cols"], 80)
        self.assertEqual(block["rows"], 50)
        self.assertEqual(block["palette"], "teletext")
        self.assertEqual(block["resolution"], [1080, 1920])
        self.assertEqual(block["grid"], [160, 150])

    def test_glyph_pack_changes_pixels_and_records_pack(self):
        output, sidecar = self.render("sextant.png", ["--glyph-set", "sextant"])
        self.assertNotEqual(output.read_bytes(), self.baseline)
        self.assertEqual(sidecar["glyph_set"]["name"], "sextant")
        self.assertEqual(sidecar["glyph_set"]["fallback"], None)

    def test_duotone_changes_colour_and_is_recorded(self):
        output, sidecar = self.render("duotone.png", [
            "--duotone", "sindoor", "--saturation", "0",
        ])
        self.assertNotEqual(output.read_bytes(), self.baseline)
        self.assertEqual(sidecar["look"]["duotone"], "sindoor")
        self.assertEqual(sidecar["look"]["saturation"], 0.0)

    def test_frame_signal_accent_and_plate_are_recorded(self):
        output, sidecar = self.render("packaged.png", [
            "--frame", "yantra", "--plate", "paper", "--signal", "scanlines",
            "--accent", "pulse", "--accent-position", "ambient",
        ])
        self.assertNotEqual(output.read_bytes(), self.baseline)
        self.assertEqual(sidecar["frame"]["style"], "yantra")
        self.assertEqual(sidecar["frame"]["plate"], "paper")
        self.assertEqual(sidecar["signal"]["mode"], "scanlines")
        self.assertEqual(sidecar["accent"]["name"], "pulse")

    def test_warning_is_recorded_for_flat_source(self):
        flat = self.root / "flat.png"
        Image.new("RGB", (540, 960), (80, 80, 80)).save(flat)
        output = self.root / "flat_render.png"
        code, stdout, stderr = run_main([str(flat), "--still", "1", "-o", str(output)])
        self.assertEqual(code, 0, stderr or stdout)
        sidecar = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertTrue(sidecar["warnings"])
        self.assertTrue(any("contrast" in warning or "blank" in warning
                            for warning in sidecar["warnings"]))

    def test_custom_charset_file_loads(self):
        charset = self.root / "chars.txt"
        charset.write_text(" .:-=+*#%@\n", encoding="utf-8")
        output, sidecar = self.render("custom.png", [
            "--glyph-set", "custom", "--custom-charset", str(charset),
        ])
        self.assertTrue(output.is_file())
        self.assertEqual(sidecar["glyph_set"]["name"], "custom")


class VideoModeTests(unittest.TestCase):
    def setUp(self):
        try:
            require_ffmpeg()
        except Exception as exc:
            self.skipTest(f"ffmpeg unavailable: {exc}")
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = source_image(self.root / "source.png")

    def tearDown(self):
        self.temp.cleanup()

    def test_reveal_draft_is_360x640(self):
        output = self.root / "reveal_draft.mp4"
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = reveal_reel.main([
                str(self.source), "--frames", "1", "--draft", "--bg", "key",
                "-o", str(output),
            ])
        self.assertEqual(code, 0, stderr.getvalue() or stdout.getvalue())
        sidecar = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(sidecar["output_size"], [360, 640])
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0", str(output)],
            capture_output=True, text=True,
        )
        self.assertEqual(probe.stdout.strip(), "360,640")

    def test_draft_is_360x640_and_still_embeds_cover(self):
        output = self.root / "draft.mp4"
        code, stdout, stderr = run_main([
            str(self.source), "--frames", "1", "--draft",
            "--cover", "0", "-o", str(output),
        ])
        self.assertEqual(code, 0, stderr or stdout)
        cover = output.with_name(output.stem + "_cover.png")
        self.assertTrue(cover.is_file())
        with Image.open(cover) as image:
            self.assertEqual(image.size, (1080, 1920))
        sidecar = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertTrue(sidecar["draft"])
        self.assertEqual(sidecar["output_size"], [360, 640])
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0", str(output)],
            capture_output=True, text=True,
        )
        self.assertEqual(probe.stdout.strip(), "360,640")


if __name__ == "__main__":
    unittest.main()
