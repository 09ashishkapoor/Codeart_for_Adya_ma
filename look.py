"""Glyph look settings: atmosphere, glow, and camera.

Pure configuration shared by the glyph engine, the desktop GUI, and tests.  This
module deliberately contains no rendering code: it parses and validates option
values into an immutable :class:`Look`, and maps a resolved look back to CLI
flags for the GUI.  Defaults are the engine's original float literals, so an
unchanged render stays pixel-identical.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Mapping

from studio_common import StudioError, write_json_atomic


LOOK_VERSION = 1
LOOKS_DIR = Path(__file__).resolve().parent / "looks"

_HEX_COLOR = re.compile(r"^#([0-9a-fA-F]{6})$")

#: Destinations that are not per-element look values.
META_DESTS = {"look", "list_looks"}


@dataclass(frozen=True, slots=True)
class Look:
    """Resolved glyph look.  All values are scalars; arrays live in the context."""

    aura_color: tuple[float, float, float] = (0.90, 0.10, 0.07)
    aura_strength: float = 1.0
    aura_cycles: int = 8
    light_color: tuple[float, float, float] = (0.22, 0.06, 0.05)
    light_strength: float = 1.0
    spark_count: int = 55
    spark_color: tuple[float, float, float] = (1.0, 0.55, 0.25)
    bloom: float = 1.0
    flicker: float = 1.0
    vignette: float = 1.0
    grain: float = 1.0
    camera: str = "breath"
    zoom: float = 0.10
    pan_x: float = 0.0
    pan_y: float = 0.0
    pan_cycles: int = 1
    glow: str = "auto"
    # P2 atmosphere
    palette: str = ""
    rays: float = 0.0
    smoke: float = 0.0
    petals: int = 0
    mandala: float = 0.0
    # P3 beat
    bpm: float = 0.0
    beats_per_bar: int = 4
    front: float = 0.0
    beat_flash: float = 0.0
    beat_accent: float = 0.0
    audio: str = ""
    # P4 depth
    depth: str = "off"
    depth_strength: float = 0.25
    depth_focus: float = 0.4
    depth_defocus: float = 0.0
    depth_model: str = ""
    depth_preprocess: str = "auto"
    depth_cycles: int = 1
    # P5 texture
    texture: str = "ramp"
    texture_amount: float = 1.0
    # P1 edge/glyph quality
    mode: str = "braille"
    silhouette: float = 1.0
    variation: float = 1.0
    contrast: float = 1.0
    saturation: float = 1.35
    duotone: str = "off"
    cell_width: int = 7
    cell_height: int = 12
    # P14 print/paper
    print_mode: str = "off"
    paper: tuple[float, float, float] = (0.96, 0.94, 0.88)
    inks: tuple[tuple[float, float, float], ...] = ((0.0, 0.0, 0.0),)
    screen_period: float = 8.0
    screen_angles: tuple[float, ...] = (15.0, 75.0, 0.0)
    misregistration: float = 2.0
    print_grain: float = 0.0
    print_boil: int = 0
    print_invert: str = "off"
    print_background: float = 0.02
    print_edges: float = 0.0
    print_double_line: float = 0.0
    gold_leaf: float = 0.0
    # P25 thermal receipt
    thermal_width: float = 0.62
    thermal_length: float = 0.94
    thermal_dither: str = "atkinson"
    thermal_fade: float = 0.55
    thermal_stamp: float = 1.0
    # P15 signal
    signal: str = "off"
    signal_strength: float = 1.0
    # P22 textmode
    textmode: str = "off"
    textmode_cols: int = 80
    textmode_palette: str = "auto"
    # P16 glyph packs
    glyph_set: str = "braille"
    custom_charset: str = ""
    braille_dither: float = 0.0
    glyph_edges: float = 1.0
    # P17 frames / type / cover
    frame: str = "none"
    plate: str = "none"
    typography: str = "default"
    cover: str = "off"
    # P18 motion accents
    accent: str = "off"
    accent_seconds: float = 0.0
    accent_position: str = "intro"
    # Subject preparation (grade.py)
    lift: float = 0.0
    framing: str = "safe"
    underlay: float = 0.0
    tone_invert: str = "off"
    glyph_lock: str = "off"

    def as_dict(self) -> dict:
        return asdict(self)


DEFAULT_LOOK = Look()

CAMERA_MODES = ("breath", "pan", "both", "still")
PALETTE_MODES = ("sindoor", "marigold", "ash", "duotone")
DEPTH_MODES = ("off", "on")
DEPTH_PREPROCESS_MODES = ("auto", "imagenet-rgb", "imagenet-bgr", "none")
TEXTURE_MODES = ("ramp", "hatch", "dither", "stipple", "glyph+hatch")
MODE_MODES = ("ramp", "braille")
PRINT_MODES = ("off", "halftone", "riso", "xerox", "flat", "thermal", "ink")
FRAMING_MODES = ("safe", "fill")
SIGNAL_MODES = ("off", "scanlines", "vhs", "phosphor")
TEXTMODE_MODES = ("off", "teletext", "led")
TEXTMODE_PALETTES = ("auto", "teletext", "amber", "red", "green", "ice")
GLYPH_SETS = ("braille", "sextant", "blocks", "shade", "dense", "runes", "devanagari", "mantra", "custom")
FRAME_MODES = ("none", "yantra", "film", "deco", "torn-paper", "gold-leaf", "floral-border")
PLATE_MODES = ("none", "paper", "temple", "void")
TYPOGRAPHY_MODES = ("default", "display", "editorial", "devanagari", "mono")
COVER_MODES = ("off", "auto")
ACCENT_MODES = ("off", "beam-sweep", "ember-burst", "decrypt", "burn", "drift", "scan", "pulse")
ACCENT_POSITIONS = ("intro", "outro", "ambient")
DUOTONE_MODES = ("off", "sindoor", "ash", "copper", "gold", "cyan",
                 "temple-gold", "blood-gold", "bone", "indigo", "jade")
DUOTONE_PALETTES = {
    "sindoor": ((0.01, 0.0, 0.0), (0.95, 0.16, 0.06)),
    "ash": ((0.02, 0.02, 0.025), (0.78, 0.78, 0.78)),
    "copper": ((0.02, 0.01, 0.0), (0.85, 0.45, 0.18)),
    "gold": ((0.01, 0.0, 0.0), (1.0, 0.65, 0.15)),
    "cyan": ((0.0, 0.02, 0.05), (0.55, 0.90, 1.0)),
    # Three or more stops: evenly spaced from shadow to highlight.
    "temple-gold": ((0.05, 0.02, 0.0), (0.62, 0.30, 0.04), (1.0, 0.74, 0.22), (1.0, 0.97, 0.82)),
    "blood-gold": ((0.05, 0.0, 0.01), (0.72, 0.05, 0.05), (1.0, 0.62, 0.18), (1.0, 0.95, 0.76)),
    "bone": ((0.03, 0.025, 0.02), (0.58, 0.53, 0.46), (1.0, 0.97, 0.90)),
    "indigo": ((0.01, 0.01, 0.07), (0.16, 0.20, 0.72), (0.45, 0.68, 1.0), (0.96, 0.98, 1.0)),
    "jade": ((0.0, 0.03, 0.02), (0.02, 0.45, 0.30), (0.45, 0.95, 0.62), (0.95, 1.0, 0.90)),
}


@dataclass(frozen=True, slots=True)
class _Field:
    flag: str
    dest: str
    kind: str                 # color | float | int | choice | text
    look_field: str
    low: float = 0.0
    high: float = 0.0
    choices: tuple[str, ...] = ()
    metavar: str = "VALUE"
    help: str = ""


LOOK_FIELDS = (
    _Field("--aura", "aura", "color", "aura_color", metavar="COLOR",
           help="glow haze colour, off, or R,G,B / #RRGGBB / percentages (default 90%%,10%%,7%%)"),
    _Field("--aura-strength", "aura_strength", "float", "aura_strength", 0.0, 2.0,
           metavar="F", help="haze and glyph-pulse gain, 0..2 (default 1)"),
    _Field("--aura-cycles", "aura_cycles", "int", "aura_cycles", 0, 24,
           metavar="N", help="haze pulses per loop, 0 = steady (default 8)"),
    _Field("--light", "light", "color", "light_color", metavar="COLOR",
           help="moving light-band colour or off (default 22%%,6%%,5%%)"),
    _Field("--light-strength", "light_strength", "float", "light_strength", 0.0, 2.0,
           metavar="F", help="light-band gain, 0..2 (default 1)"),
    _Field("--sparks", "sparks", "int", "spark_count", 0, 200,
           metavar="N", help="rising spark count, 0..200 (default 55)"),
    _Field("--spark-color", "spark_color", "color", "spark_color", metavar="COLOR",
           help="spark colour or off (default 100%%,55%%,25%%)"),
    _Field("--bloom", "bloom", "float", "bloom", 0.0, 2.0,
           metavar="F", help="soft glow amount, 0 = off (default 1)"),
    _Field("--flicker", "flicker", "float", "flicker", 0.0, 1.0,
           metavar="F", help="glyph shimmer amount, 0..1 (default 1)"),
    _Field("--vignette", "vignette", "float", "vignette", 0.0, 1.0,
           metavar="F", help="edge darkening, 0 = off (default 1)"),
    _Field("--grain", "grain", "float", "grain", 0.0, 2.0,
           metavar="F", help="film grain amount, 0 = off (default 1)"),
    _Field("--camera", "camera", "choice", "camera", choices=CAMERA_MODES,
           metavar="MODE", help="breath, pan, both, or still (default breath)"),
    _Field("--zoom", "zoom", "float", "zoom", 0.0, 0.30,
           metavar="F", help="breathing zoom amount, 0..0.30 (default 0.10)"),
    _Field("--pan-x", "pan_x", "float", "pan_x", -0.20, 0.20,
           metavar="F", help="horizontal pan, fraction of width, -0.20..0.20 (default 0)"),
    _Field("--pan-y", "pan_y", "float", "pan_y", -0.20, 0.20,
           metavar="F", help="vertical pan, fraction of height, -0.20..0.20 (default 0)"),
    _Field("--pan-cycles", "pan_cycles", "int", "pan_cycles", 1, 6,
           metavar="N", help="pan cycles per loop, 1..6 (default 1)"),
    _Field("--palette", "palette", "choice", "palette", choices=PALETTE_MODES,
           metavar="NAME", help="atmosphere palette: sindoor, marigold, ash, duotone"),
    _Field("--rays", "rays", "float", "rays", 0.0, 2.0,
           metavar="F", help="slanted god-ray strength, 0..2 (default 0)"),
    _Field("--smoke", "smoke", "float", "smoke", 0.0, 2.0,
           metavar="F", help="incense-smoke strength, 0..2 (default 0)"),
    _Field("--petals", "petals", "int", "petals", 0, 80,
           metavar="N", help="falling marigold petals, 0..80 (default 0)"),
    _Field("--mandala", "mandala", "float", "mandala", 0.0, 2.0,
           metavar="F", help="mandala backdrop strength, 0..2 (default 0)"),
    _Field("--bpm", "bpm", "float", "bpm", 0.0, 240.0,
           metavar="BPM", help="beat clock; 0 = off (default 0)"),
    _Field("--beats-per-bar", "beats_per_bar", "int", "beats_per_bar", 1, 16,
           metavar="N", help="beats per bar for the accent (default 4)"),
    _Field("--front", "front", "float", "front", 0.0, 2.0,
           metavar="F", help="travelling light-front gain, 0..2 (default 0)"),
    _Field("--beat-flash", "beat_flash", "float", "beat_flash", 0.0, 2.0,
           metavar="F", help="beat tip-flash gain, 0..2 (default 0)"),
    _Field("--beat-accent", "beat_accent", "float", "beat_accent", 0.0, 1.0,
           metavar="F", help="first-beat accent gain, 0..1 (default 0)"),
    _Field("--audio", "audio", "text", "audio", metavar="FILE",
           help="audio track analysed with librosa for beat times (optional)"),
    _Field("--depth", "depth", "choice", "depth", choices=DEPTH_MODES,
           metavar="MODE", help="depth parallax: off or on (default off)"),
    _Field("--depth-strength", "depth_strength", "float", "depth_strength", 0.0, 1.0,
           metavar="F", help="depth parallax strength, 0..1 (default 0.25)"),
    _Field("--depth-focus", "depth_focus", "float", "depth_focus", 0.0, 1.0,
           metavar="F", help="in-focus depth plane, 0..1 (default 0.4)"),
    _Field("--depth-defocus", "depth_defocus", "float", "depth_defocus", 0.0, 1.0,
           metavar="F", help="depth-of-field blur, 0 = sharp (default 0)"),
    _Field("--depth-model", "depth_model", "text", "depth_model", metavar="FILE",
           help="ONNX depth model; also ASCII_STUDIO_DEPTH_MODEL"),
    _Field("--depth-preprocess", "depth_preprocess", "choice", "depth_preprocess",
           choices=DEPTH_PREPROCESS_MODES, metavar="MODE",
           help="auto, imagenet-rgb, imagenet-bgr, or none (default auto)"),
    _Field("--depth-cycles", "depth_cycles", "int", "depth_cycles", 1, 6,
           metavar="N", help="orbit cycles per loop, 1..6 (default 1)"),
    _Field("--texture", "texture", "choice", "texture", choices=TEXTURE_MODES,
           metavar="MODE", help="glyph, hatch, dither, stipple, or glyph+hatch (default ramp)"),
    _Field("--texture-amount", "texture_amount", "float", "texture_amount", 0.0, 2.0,
           metavar="F", help="texture blend amount, 0..2 (default 1)"),
    _Field("--mode", "mode", "choice", "mode", choices=MODE_MODES,
           metavar="MODE", help="ramp glyphs or 2x4 braille subcells (default ramp)"),
    _Field("--silhouette", "silhouette", "float", "silhouette", 0.0, 1.0,
           metavar="F", help="cutout silhouette outline gain, 0..1 (default 1)"),
    _Field("--variation", "variation", "float", "variation", 0.0, 1.0,
           metavar="F", help="stable hashed glyph variation, 0..1 (default 1)"),
    _Field("--contrast", "contrast", "float", "contrast", 0.0, 1.0,
           metavar="F", help="local contrast (CLAHE) blend, 0..1 (default 1)"),
    _Field("--saturation", "saturation", "float", "saturation", 0.0, 3.0,
           metavar="F", help="colour saturation gain; 0 = monochrome (default 1.35)"),
    _Field("--duotone", "duotone", "choice", "duotone", choices=DUOTONE_MODES,
           metavar="NAME", help="map glyph colour to sindoor, ash, copper, gold, cyan, temple-gold, blood-gold, bone, indigo, or jade"),
    _Field("--cell-width", "cell_width", "int", "cell_width", 5, 16,
           metavar="PX", help="glyph cell width in pixels (default 7)"),
    _Field("--cell-height", "cell_height", "int", "cell_height", 5, 16,
           metavar="PX", help="glyph cell height in pixels (default 12)"),
    _Field("--print", "print", "choice", "print_mode", choices=PRINT_MODES,
           metavar="MODE", help="print stage: off, halftone, riso, xerox, flat, thermal, or ink (default off)"),
    _Field("--paper", "paper", "color", "paper", metavar="COLOR",
           help="paper colour for the print stage (default 96%%,94%%,88%%)"),
    _Field("--inks", "inks", "colors", "inks", metavar="COLORS",
           help="comma-separated ink colours, 1-3 (default black)"),
    _Field("--screen-period", "screen_period", "float", "screen_period", 4.0, 16.0,
           metavar="PX", help="halftone screen period in pixels, 4..16 (default 8)"),
    _Field("--screen-angles", "screen_angles", "floats", "screen_angles", 0.0, 180.0,
           metavar="DEG", help="comma-separated screen angles, 1-4 (default 15,75,0)"),
    _Field("--misregistration", "misregistration", "float", "misregistration", 0.0, 6.0,
           metavar="PX", help="print plate offset in pixels, 0..6 (default 2)"),
    _Field("--print-grain", "print_grain", "float", "print_grain", 0.0, 2.0,
           metavar="F", help="paper grain amount, 0..2 (default 0)"),
    _Field("--print-boil", "print_boil", "int", "print_boil", 0, 30,
           metavar="FPS", help="paper boil rate; 0 = static (default 0)"),
    _Field("--print-invert", "print_invert", "choice", "print_invert",
           choices=("off", "on", "auto"), metavar="MODE",
           help="print density: off, on, or auto from the frame background"),
    _Field("--print-background", "print_background", "float", "print_background", 0.0, 0.5,
           metavar="F", help="luminance treated as paper background, 0..0.5 (default 0.02)"),
    _Field("--print-edges", "print_edges", "float", "print_edges", 0.0, 1.0,
           metavar="F", help="contour ink pass from frame luminance, 0..1 (default 0)"),
    _Field("--print-double-line", "print_double_line", "float", "print_double_line", 0.0, 4.0,
           metavar="PX", help="parallel double contour offset in pixels, 0 = off (default 0)"),
    _Field("--gold-leaf", "gold_leaf", "float", "gold_leaf", 0.0, 1.0,
           metavar="F", help="procedural gold-leaf speckle and emboss, 0..1 (default 0)"),
    _Field("--thermal-width", "thermal_width", "float", "thermal_width", 0.45, 0.85,
           metavar="F", help="receipt strip width fraction, 0.45..0.85 (default 0.62)"),
    _Field("--thermal-length", "thermal_length", "float", "thermal_length", 0.50, 1.00,
           metavar="F", help="receipt strip length fraction, 0.50..1.00 (default 0.94)"),
    _Field("--thermal-dither", "thermal_dither", "choice", "thermal_dither",
           choices=("atkinson", "stucki", "bayer"), metavar="MODE",
           help="thermal 1-bit dither: atkinson, stucki, or bayer (default atkinson)"),
    _Field("--thermal-fade", "thermal_fade", "float", "thermal_fade", 0.0, 1.0,
           metavar="F", help="receipt fade toward the tear, 0..1 (default 0.55)"),
    _Field("--thermal-stamp", "thermal_stamp", "float", "thermal_stamp", 0.0, 1.0,
           metavar="F", help="barcode and timestamp stamp gain, 0..1 (default 1)"),
    _Field("--signal", "signal", "choice", "signal", choices=SIGNAL_MODES,
           metavar="MODE", help="signal stage: off, scanlines, vhs, or phosphor (default off)"),
    _Field("--signal-strength", "signal_strength", "float", "signal_strength", 0.0, 2.0,
           metavar="F", help="signal effect gain, 0..2 (default 1)"),
    _Field("--textmode", "textmode", "choice", "textmode", choices=TEXTMODE_MODES,
           metavar="MODE", help="textmode stage: off, teletext, or led (scope is not implemented; phosphor covers it)"),
    _Field("--textmode-cols", "textmode_cols", "int", "textmode_cols", 16, 160,
           metavar="N", help="textmode columns; teletext needs at least 80 (default 80)"),
    _Field("--textmode-palette", "textmode_palette", "choice", "textmode_palette",
           choices=TEXTMODE_PALETTES, metavar="NAME",
           help="textmode palette: auto, teletext, amber, red, green, or ice (default auto)"),
    _Field("--glyph-set", "glyph_set", "choice", "glyph_set", choices=GLYPH_SETS,
           metavar="NAME", help="glyph pack: braille, sextant, blocks, shade, dense, runes, devanagari, mantra, custom"),
    _Field("--custom-charset", "custom_charset", "text", "custom_charset", metavar="FILE",
           help="text file of custom glyphs, ordered dark to light"),
    _Field("--braille-dither", "braille_dither", "float", "braille_dither", 0.0, 1.0,
           metavar="F", help="Bayer jitter around the braille tone cut-off, 0..1 (default 0)"),
    _Field("--glyph-edges", "glyph_edges", "float", "glyph_edges", 0.0, 1.0,
           metavar="F", help="directional edge glyphs for glyph packs, 0..1 (default 1)"),
    _Field("--frame", "frame", "choice", "frame", choices=FRAME_MODES,
           metavar="STYLE", help="frame overlay: none, yantra, film, deco, torn-paper, gold-leaf, or floral-border"),
    _Field("--plate", "plate", "choice", "plate", choices=PLATE_MODES,
           metavar="STYLE", help="background plate: none, paper, temple, or void"),
    _Field("--typography", "typography", "choice", "typography", choices=TYPOGRAPHY_MODES,
           metavar="STYLE", help="typography preset: default, display, editorial, devanagari, or mono"),
    _Field("--cover", "cover", "text", "cover", metavar="auto|SECONDS",
           help="write a cover still: auto or a time in seconds"),
    _Field("--accent", "accent", "choice", "accent", choices=ACCENT_MODES,
           metavar="NAME", help="motion accent: beam-sweep, ember-burst, decrypt, burn, drift, scan, pulse"),
    _Field("--accent-seconds", "accent_seconds", "float", "accent_seconds", 0.0, 10.0,
           metavar="SEC", help="accent duration; 0 = preset/default (default 0)"),
    _Field("--accent-position", "accent_position", "choice", "accent_position",
           choices=ACCENT_POSITIONS, metavar="POS",
           help="accent position: intro, outro, or ambient (default intro)"),
    _Field("--lift", "lift", "float", "lift", 0.0, 1.0,
           metavar="F", help="open the subject's shadows before drawing glyphs, 0..1 (default 0)"),
    _Field("--framing", "framing", "choice", "framing", choices=FRAMING_MODES,
           metavar="MODE", help="safe = fit inside the safe area; fill = large subject, "
                                "ignores --margin and --safe-area (default safe)"),
    _Field("--underlay", "underlay", "float", "underlay", 0.0, 1.0,
           metavar="F", help="dim photo behind the glyphs, 0..1 (default 0)"),
    _Field("--tone-invert", "tone_invert", "choice", "tone_invert", choices=("off", "on"),
           metavar="MODE", help="negative subject tone, for dark ink on paper (default off)"),
    _Field("--glyph-lock", "glyph_lock", "choice", "glyph_lock", choices=("off", "on"),
           metavar="MODE", help="on = glyphs stay fixed to the subject and the camera moves "
                                "over them; off = re-pick glyphs as it moves (default off)"),
)

_BY_DEST = {spec.dest: spec for spec in LOOK_FIELDS}

#: Options the ``--glow off`` master switch already zeroes.
_GLOW_DESTS = {
    "aura", "aura_strength", "aura_cycles", "light", "light_strength",
    "sparks", "spark_color", "bloom",
}

#: Built-in looks.  Values use the same keys and text forms as the CLI flags.
PRESETS: dict[str, dict] = {
    "default": {},
    "temple": {
        "palette": "sindoor",
        "rays": 1.0,
        "smoke": 1.0,
        "petals": 24,
        "mandala": 0.8,
        "aura_strength": 1.2,
        "light_strength": 0.8,
        "bpm": 66,
        "front": 0.8,
        "beat_flash": 0.6,
        "beat_accent": 0.5,
    },
    "engraving": {
        "mode": "ramp",
        "palette": "ash",
        "texture": "hatch",
        "texture_amount": 1.0,
        "camera": "still",
        "aura": "off",
        "light": "off",
        "spark_color": "off",
        "bloom": 0.0,
        "grain": 0.0,
        "flicker": 0.2,
        "vignette": 0.6,
    },
    "neon": {
        "aura": "30,180,255",
        "light": "160,60,255",
        "spark_color": "120,255,230",
        "bloom": 1.3,
    },
    "beat": {
        "bpm": 72,
        "front": 1.0,
        "beat_flash": 0.8,
        "beat_accent": 0.6,
    },
    "warm": {
        "aura": "100%,35%,10%",
        "light": "35%,12%,4%",
        "spark_color": "100%,60%,20%",
    },
    "cool": {
        "aura": "70,170,255",
        "light": "40,120,200",
        "spark_color": "170,215,255",
    },
    "mono": {
        "aura": "off",
        "light": "off",
        "spark_color": "235,235,235",
    },
    "glowless": {
        "glow": "off",
        "vignette": 0.0,
        "grain": 0.0,
    },
}


# ---------------------------------------------------------------------------
# Parsing and validation
# ---------------------------------------------------------------------------

def parse_color(value) -> tuple[float, float, float] | None:
    """Parse a colour token; ``None`` means disabled.

    Accepted forms: ``off``/``none``, ``#RRGGBB``, ``R,G,B`` (0..255),
    ``0.9,0.1,0.07`` (fractions when a decimal point is present),
    ``90%,10%,7%``, and a three-number sequence of fractions (saved looks).
    """
    if isinstance(value, (list, tuple)):
        if len(value) != 3:
            raise StudioError("colour must contain exactly three components")
        try:
            numbers = [float(component) for component in value]
        except (TypeError, ValueError) as exc:
            raise StudioError("colour components must be numbers") from exc
        for number in numbers:
            if not math.isfinite(number) or not 0.0 <= number <= 1.0:
                raise StudioError("colour components must be within 0..1")
        return (numbers[0], numbers[1], numbers[2])
    if not isinstance(value, str):
        raise StudioError("colour must be text such as 230,26,18, #E61A12, or 90%,10%,7%")
    token = value.strip().lower()
    if token in {"off", "none"}:
        return None
    if token.startswith("#"):
        match = _HEX_COLOR.fullmatch(token)
        if match is None:
            raise StudioError(f"invalid colour: {value}")
        digits = match.group(1)
        return tuple(int(digits[i:i + 2], 16) / 255.0 for i in (0, 2, 4))

    parts = [part.strip() for part in token.split(",")]
    if len(parts) != 3 or any(not part for part in parts):
        raise StudioError(f"invalid colour: {value} (expected R,G,B)")

    percent = tuple(part.endswith("%") for part in parts)
    if any(percent) and not all(percent):
        raise StudioError(f"invalid colour: {value} (do not mix percent and byte forms)")

    try:
        if all(percent):
            numbers = [float(part[:-1]) / 100.0 for part in parts]
        elif any("." in part for part in parts):
            numbers = [float(part) for part in parts]
        else:
            numbers = [float(part) / 255.0 for part in parts]
    except ValueError as exc:
        raise StudioError(f"invalid colour: {value}") from exc

    for number in numbers:
        if not math.isfinite(number) or not 0.0 <= number <= 1.0:
            raise StudioError(f"colour components must be within 0..1: {value}")
    return (numbers[0], numbers[1], numbers[2])


def color_text(color) -> str:
    """Canonical CLI text for a resolved colour triple (nearest byte values)."""
    return ",".join(str(int(round(float(component) * 255.0))) for component in color)


def hex_color(color) -> str:
    """Canonical #RRGGBB text for a resolved colour triple."""
    return "#" + "".join(
        f"{int(round(float(component) * 255.0)):02X}" for component in color
    )


def _number_text(value) -> str:
    if isinstance(value, int):
        return str(value)
    return repr(float(value))


def _coerce_bool(value, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"1", "true", "on", "yes"}:
            return True
        if text in {"0", "false", "off", "no", ""}:
            return False
    raise StudioError(f"{name} must be true or false")


def _coerce_float(value, name: str, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise StudioError(f"{name} must be a number from {low:g} to {high:g}") from exc
    if not math.isfinite(number) or not low <= number <= high:
        raise StudioError(f"{name} must be a finite number from {low:g} to {high:g}")
    return number


def _coerce_int(value, name: str, low: int, high: int) -> int:
    if isinstance(value, bool):
        raise StudioError(f"{name} must be an integer from {low} to {high}")
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise StudioError(f"{name} must be an integer from {low} to {high}")
        number = int(value)
    else:
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError):
            try:
                approx = float(str(value).strip())
            except (TypeError, ValueError) as exc:
                raise StudioError(f"{name} must be an integer from {low} to {high}") from exc
            if not math.isfinite(approx) or not approx.is_integer():
                raise StudioError(f"{name} must be an integer from {low} to {high}")
            number = int(approx)
    if not low <= number <= high:
        raise StudioError(f"{name} must be an integer from {low} to {high}")
    return number


def parse_color_list(value, name: str, *, maximum: int = 3) -> tuple:
    """Parse a comma-separated or JSON list of 1..maximum ink colours."""
    if isinstance(value, str):
        tokens = [part.strip() for part in value.split(",") if part.strip()]
    elif isinstance(value, (list, tuple)):
        tokens = list(value)
    else:
        raise StudioError(f"{name} must be a colour list")
    if not 1 <= len(tokens) <= maximum:
        raise StudioError(f"{name} must contain 1 to {maximum} colours")
    colours = []
    for token in tokens:
        parsed = parse_color(token)
        if parsed is None:
            raise StudioError(f"{name} colours cannot be off")
        colours.append(parsed)
    return tuple(colours)


def parse_float_list(value, name: str, low: float, high: float,
                     *, maximum: int = 4) -> tuple[float, ...]:
    """Parse a comma-separated or JSON list of bounded numbers."""
    if isinstance(value, str):
        tokens = [part.strip() for part in value.split(",") if part.strip()]
    elif isinstance(value, (list, tuple)):
        tokens = list(value)
    else:
        raise StudioError(f"{name} must be a number list")
    if not 1 <= len(tokens) <= maximum:
        raise StudioError(f"{name} must contain 1 to {maximum} numbers")
    return tuple(_coerce_float(token, name, low, high) for token in tokens)


def _preset_values(name: str) -> dict:
    preset = PRESETS.get(name)
    if preset is not None:
        return dict(preset)

    candidate = Path(name)
    if candidate.suffix.lower() == ".json" or candidate.exists():
        return load_look_file(candidate)

    saved = LOOKS_DIR / f"{name}.json"
    if saved.is_file():
        return load_look_file(saved)

    raise StudioError(f"unknown look preset: {name} (try --list-looks)")


def _apply(values: Mapping[str, object]) -> tuple[dict, set[str], str]:
    changes: dict[str, object] = {}
    disabled: set[str] = set()
    glow = "auto"

    for key, value in values.items():
        if value is None or key in META_DESTS:
            continue
        if key == "glow":
            glow = str(value).strip().lower()
            continue
        spec = _BY_DEST.get(key)
        if spec is None:
            continue
        if spec.kind in ("choice", "text") and isinstance(value, str) and not value.strip():
            continue
        if spec.kind == "color":
            parsed = parse_color(value)
            if parsed is None:
                disabled.add(spec.look_field)
            else:
                changes[spec.look_field] = parsed
        elif spec.kind == "float":
            changes[spec.look_field] = _coerce_float(
                value, spec.flag, spec.low, spec.high
            )
        elif spec.kind == "int":
            changes[spec.look_field] = _coerce_int(
                value, spec.flag, int(spec.low), int(spec.high)
            )
        elif spec.kind == "bool":
            changes[spec.look_field] = _coerce_bool(value, spec.flag)
        elif spec.kind == "choice":
            choice = str(value).strip().lower()
            if choice not in spec.choices:
                raise StudioError(
                    f"{spec.flag} must be one of {', '.join(spec.choices)}"
                )
            changes[spec.look_field] = choice
        elif spec.kind == "colors":
            changes[spec.look_field] = parse_color_list(value, spec.flag)
        elif spec.kind == "floats":
            changes[spec.look_field] = parse_float_list(
                value, spec.flag, spec.low, spec.high
            )
        elif spec.kind == "text":
            changes[spec.look_field] = str(value).strip()

    if glow not in {"auto", "off"}:
        raise StudioError("--glow must be auto or off")
    return changes, disabled, glow


def look_from_values(values: Mapping[str, object] | None = None) -> Look:
    """Resolve CLI/GUI values into a validated, immutable :class:`Look`."""
    raw = dict(values or {})

    merged: dict[str, object] = {}
    preset = raw.get("look")
    if preset not in (None, ""):
        merged.update(_preset_values(str(preset).strip()))

    for key, value in raw.items():
        if key in META_DESTS or value is None:
            continue
        merged[key] = value

    changes, disabled, glow = _apply(merged)
    look = replace(DEFAULT_LOOK, **changes)

    # An explicit "off" colour wins over an explicit strength.
    if "aura_color" in disabled:
        look = replace(look, aura_strength=0.0)
    if "light_color" in disabled:
        look = replace(look, light_strength=0.0)
    if "spark_color" in disabled:
        look = replace(look, spark_count=0)

    if glow == "off":
        look = replace(look, aura_strength=0.0, light_strength=0.0,
                       spark_count=0, bloom=0.0)
    return replace(look, glow=glow)


def default_values() -> dict[str, str]:
    """Canonical text values for every option, used by the GUI and tests."""
    values = {
        "look": "",
        "glow": "auto",
        "aura": "90%,10%,7%",
        "aura_strength": "1",
        "aura_cycles": "8",
        "light": "22%,6%,5%",
        "light_strength": "1",
        "sparks": "55",
        "spark_color": "100%,55%,25%",
        "bloom": "1",
        "flicker": "1",
        "vignette": "1",
        "grain": "1",
        "camera": "breath",
        "zoom": "0.1",
        "pan_x": "0",
        "pan_y": "0",
        "pan_cycles": "1",
        "palette": "",
        "rays": "0",
        "smoke": "0",
        "petals": "0",
        "mandala": "0",
        "bpm": "0",
        "beats_per_bar": "4",
        "front": "0",
        "beat_flash": "0",
        "beat_accent": "0",
        "audio": "",
        "depth": "off",
        "depth_strength": "0.25",
        "depth_focus": "0.4",
        "depth_defocus": "0",
        "depth_model": "",
        "depth_preprocess": "auto",
        "depth_cycles": "1",
        "texture": "ramp",
        "texture_amount": "1",
        "mode": "braille",
        "silhouette": "1",
        "variation": "1",
        "contrast": "1",
        "saturation": "1.35",
        "duotone": "off",
        "cell_width": "7",
        "cell_height": "12",
        "print": "off",
        "paper": "0.96,0.94,0.88",
        "inks": "#000000",
        "screen_period": "8.0",
        "screen_angles": "15.0,75.0,0.0",
        "misregistration": "2.0",
        "print_grain": "0.0",
        "print_boil": "0",
        "print_invert": "off",
        "print_background": "0.02",
        "print_edges": "0.0",
        "print_double_line": "0.0",
        "gold_leaf": "0.0",
        "thermal_width": "0.62",
        "thermal_length": "0.94",
        "thermal_dither": "atkinson",
        "thermal_fade": "0.55",
        "thermal_stamp": "1.0",
        "signal": "off",
        "signal_strength": "1.0",
        "textmode": "off",
        "textmode_cols": "80",
        "textmode_palette": "auto",
        "glyph_set": "braille",
        "custom_charset": "",
        "braille_dither": "0.0",
        "glyph_edges": "1.0",
        "frame": "none",
        "plate": "none",
        "typography": "default",
        "cover": "off",
        "accent": "off",
        "accent_seconds": "0.0",
        "accent_position": "intro",
        "lift": "0",
        "framing": "safe",
        "underlay": "0",
        "tone_invert": "off",
        "glyph_lock": "off",
    }
    return values


def values_from_look(look: Look, *, preset: str = "") -> dict[str, str]:
    """Canonical text values representing a resolved look."""
    def colour_text(color) -> str:
        return ",".join(repr(float(component)) for component in color)

    return {
        "look": preset,
        "glow": look.glow,
        "aura": colour_text(look.aura_color),
        "aura_strength": _number_text(look.aura_strength),
        "aura_cycles": str(look.aura_cycles),
        "light": colour_text(look.light_color),
        "light_strength": _number_text(look.light_strength),
        "sparks": str(look.spark_count),
        "spark_color": colour_text(look.spark_color),
        "bloom": _number_text(look.bloom),
        "flicker": _number_text(look.flicker),
        "vignette": _number_text(look.vignette),
        "grain": _number_text(look.grain),
        "camera": look.camera,
        "zoom": _number_text(look.zoom),
        "pan_x": _number_text(look.pan_x),
        "pan_y": _number_text(look.pan_y),
        "pan_cycles": str(look.pan_cycles),
        "palette": look.palette,
        "rays": _number_text(look.rays),
        "smoke": _number_text(look.smoke),
        "petals": str(look.petals),
        "mandala": _number_text(look.mandala),
        "bpm": _number_text(look.bpm),
        "beats_per_bar": str(look.beats_per_bar),
        "front": _number_text(look.front),
        "beat_flash": _number_text(look.beat_flash),
        "beat_accent": _number_text(look.beat_accent),
        "audio": look.audio,
        "depth": look.depth,
        "depth_strength": _number_text(look.depth_strength),
        "depth_focus": _number_text(look.depth_focus),
        "depth_defocus": _number_text(look.depth_defocus),
        "depth_model": look.depth_model,
        "depth_preprocess": look.depth_preprocess,
        "depth_cycles": str(look.depth_cycles),
        "texture": look.texture,
        "texture_amount": _number_text(look.texture_amount),
        "mode": look.mode,
        "silhouette": _number_text(look.silhouette),
        "variation": _number_text(look.variation),
        "contrast": _number_text(look.contrast),
        "saturation": _number_text(look.saturation),
        "duotone": look.duotone,
        "cell_width": str(look.cell_width),
        "cell_height": str(look.cell_height),
        "print": look.print_mode,
        "paper": ",".join(_number_text(value) for value in look.paper),
        "inks": ",".join(hex_color(colour) for colour in look.inks),
        "screen_period": _number_text(look.screen_period),
        "screen_angles": ",".join(_number_text(value) for value in look.screen_angles),
        "misregistration": _number_text(look.misregistration),
        "print_grain": _number_text(look.print_grain),
        "print_boil": str(look.print_boil),
        "print_invert": look.print_invert,
        "print_background": _number_text(look.print_background),
        "print_edges": _number_text(look.print_edges),
        "print_double_line": _number_text(look.print_double_line),
        "gold_leaf": _number_text(look.gold_leaf),
        "thermal_width": _number_text(look.thermal_width),
        "thermal_length": _number_text(look.thermal_length),
        "thermal_dither": look.thermal_dither,
        "thermal_fade": _number_text(look.thermal_fade),
        "thermal_stamp": _number_text(look.thermal_stamp),
        "signal": look.signal,
        "signal_strength": _number_text(look.signal_strength),
        "textmode": look.textmode,
        "textmode_cols": str(look.textmode_cols),
        "textmode_palette": look.textmode_palette,
        "glyph_set": look.glyph_set,
        "custom_charset": look.custom_charset,
        "braille_dither": _number_text(look.braille_dither),
        "glyph_edges": _number_text(look.glyph_edges),
        "frame": look.frame,
        "plate": look.plate,
        "typography": look.typography,
        "cover": look.cover,
        "accent": look.accent,
        "accent_seconds": _number_text(look.accent_seconds),
        "accent_position": look.accent_position,
        "lift": _number_text(look.lift),
        "framing": look.framing,
        "underlay": _number_text(look.underlay),
        "tone_invert": look.tone_invert,
        "glyph_lock": look.glyph_lock,
    }


def look_cli_args(values: Mapping[str, object] | None = None) -> list[str]:
    """Return only the flags that differ from the documented defaults."""
    raw = dict(values or {})
    look = look_from_values(raw)
    args: list[str] = []

    preset = raw.get("look")
    if preset not in (None, ""):
        args.extend(["--look", str(preset).strip()])
        if look.glow == "off":
            args.extend(["--glow", "off"])
        return args
    if look.glow == "off":
        args.extend(["--glow", "off"])

    for spec in LOOK_FIELDS:
        if look.glow == "off" and spec.dest in _GLOW_DESTS:
            continue
        current = getattr(look, spec.look_field)
        default = getattr(DEFAULT_LOOK, spec.look_field)
        if spec.kind == "color":
            if tuple(current) != tuple(default):
                args.extend([spec.flag, color_text(current)])
        elif spec.kind == "colors":
            if tuple(current) != tuple(default):
                args.extend([
                    spec.flag,
                    ",".join(hex_color(colour) for colour in current),
                ])
        elif spec.kind == "floats":
            if tuple(current) != tuple(default):
                args.extend([
                    spec.flag,
                    ",".join(_number_text(value) for value in current),
                ])
        elif spec.kind == "bool":
            if current != default:
                if current:
                    args.append(spec.flag)
        elif spec.kind in ("choice", "text"):
            if current != default:
                args.extend([spec.flag, str(current)])
        elif current != default:
            args.extend([spec.flag, _number_text(current)])
    return args


# ---------------------------------------------------------------------------
# Presets and saved looks
# ---------------------------------------------------------------------------

_ALLOWED_KEYS = set(_BY_DEST) | {"glow", "name", "version"}


def load_look_file(path) -> dict:
    """Read a versioned look JSON file and return its option values."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise StudioError(f"cannot read look file {path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise StudioError(f"look file {path.name} must contain a JSON object")

    version = data.get("version", LOOK_VERSION)
    if version != LOOK_VERSION:
        raise StudioError(
            f"look file {path.name} uses unsupported version {version!r}"
        )
    unknown = sorted(set(data) - _ALLOWED_KEYS)
    if unknown:
        raise StudioError(
            f"look file {path.name} has unknown keys: {', '.join(unknown)}"
        )
    return {key: value for key, value in data.items()
            if key in _BY_DEST or key == "glow"}


def save_look_file(path, values: Mapping[str, object], *, name: str | None = None) -> Path:
    """Validate and atomically write the non-default parts of a look."""
    path = Path(path)
    look = look_from_values(values)
    payload: dict[str, object] = {
        "version": LOOK_VERSION,
        "name": name or path.stem,
    }
    for spec in LOOK_FIELDS:
        if look.glow == "off" and spec.dest in _GLOW_DESTS:
            continue
        current = getattr(look, spec.look_field)
        default = getattr(DEFAULT_LOOK, spec.look_field)
        if spec.kind == "color":
            if tuple(current) != tuple(default):
                payload[spec.dest] = list(current)
        elif current != default:
            payload[spec.dest] = current
    if look.glow == "off":
        payload["glow"] = "off"

    path.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(path, payload)
    return path


def saved_looks() -> list[str]:
    if not LOOKS_DIR.is_dir():
        return []
    return sorted(path.stem for path in LOOKS_DIR.glob("*.json"))


def format_look_list() -> str:
    lines = ["built-in looks:"]
    lines.extend(f"  {name}" for name in PRESETS)
    saved = saved_looks()
    if saved:
        lines.append("saved looks:")
        lines.extend(f"  {name}" for name in saved)
    return "\n".join(lines)


def describe(values: Mapping[str, object] | None = None) -> str:
    """One-line summary for the GUI."""
    raw = dict(values or {})
    look = look_from_values(raw)
    parts = []
    preset = raw.get("look")
    if preset not in (None, ""):
        parts.append(str(preset).strip())
    else:
        parts.append("default" if look == DEFAULT_LOOK else "custom")
    parts.append("glow off" if look.glow == "off" else f"glow {look.aura_strength:g}")
    if look.light_strength:
        parts.append(f"light {look.light_strength:g}")
    if look.spark_count:
        parts.append(f"sparks {look.spark_count}")
    parts.append(f"camera {look.camera}")
    if look.camera in ("pan", "both"):
        parts.append(f"pan {look.pan_x:g},{look.pan_y:g}")
    if look.palette:
        parts.append(f"palette {look.palette}")
    if look.rays or look.smoke or look.petals or look.mandala:
        parts.append(
            f"temple rays {look.rays:g} smoke {look.smoke:g} "
            f"petals {look.petals} mandala {look.mandala:g}"
        )
    if look.bpm:
        parts.append(f"beat {look.bpm:g}bpm")
    if look.texture != "ramp":
        parts.append(f"texture {look.texture}")
    if look.mode != "ramp":
        parts.append(f"mode {look.mode}")
    if (look.cell_width, look.cell_height) != (7, 12):
        parts.append(f"cell {look.cell_width}x{look.cell_height}")
    if look.depth != "off":
        parts.append(f"depth {look.depth_strength:g}")
    if look.print_mode != "off":
        parts.append(f"print {look.print_mode}")
    if look.print_mode == "thermal":
        parts.append(f"thermal {look.thermal_dither} {look.thermal_width * 100:.0f}%")
    if look.print_edges:
        parts.append(f"contour {look.print_edges:g}")
    if look.print_double_line:
        parts.append(f"double line {look.print_double_line:g}px")
    if look.gold_leaf:
        parts.append(f"gold leaf {look.gold_leaf:g}")
    if look.signal != "off":
        parts.append(f"signal {look.signal}")
    if look.textmode != "off":
        parts.append(
            f"textmode {look.textmode} {look.textmode_cols}c {look.textmode_palette}"
        )
    if look.glyph_set != "braille":
        parts.append(f"glyphs {look.glyph_set}")
    if look.frame != "none":
        parts.append(f"frame {look.frame}")
    if look.plate != "none":
        parts.append(f"plate {look.plate}")
    if look.accent != "off":
        parts.append(f"accent {look.accent}")
    if look.lift:
        parts.append(f"lift {look.lift:g}")
    if look.framing != "safe":
        parts.append(f"framing {look.framing}")
    if look.underlay:
        parts.append(f"photo {look.underlay:g}")
    return " · ".join(parts)


def add_look_arguments(parser) -> None:
    """Register preset/glow and every look option on an argparse parser."""
    parser.add_argument("--look", metavar="NAME|FILE", default=None,
                        help="apply a built-in or saved look (see --list-looks)")
    parser.add_argument("--list-looks", action="store_true",
                        help="list built-in and saved looks and exit")
    parser.add_argument("--glow", choices=("auto", "off"), default=None,
                        help="auto keeps the atmosphere; off disables aura, band, sparks, and bloom")

    for spec in LOOK_FIELDS:
        kwargs = {
            "dest": spec.dest,
            "default": None,
            "help": spec.help,
        }
        if spec.kind != "bool":
            kwargs["metavar"] = spec.metavar
        if spec.kind == "choice":
            kwargs["choices"] = spec.choices
        elif spec.kind == "float":
            kwargs["type"] = float
        elif spec.kind == "int":
            kwargs["type"] = int
        elif spec.kind == "bool":
            kwargs["action"] = "store_true"
        parser.add_argument(spec.flag, **kwargs)
