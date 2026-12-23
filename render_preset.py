"""Versioned JSON render presets for the studio CLIs.

A preset is a set of renderer arguments, applied as parser defaults so an
explicit command-line flag always wins.  Presets deliberately cannot set the
source image, output path, or preview directory: those describe a single run,
not a look.

Version 1 keeps the original ``settings`` object (including a look *name*).
Version 2 splits the document into ``render``, an explicit ``look`` snapshot,
and ``overlay`` sections, plus descriptive metadata.

    python ascii_reel.py photo.jpg --preset glyph -o out/reel.mp4
    python reveal_reel.py photo.jpg --preset reveal --seconds 9

``--preset`` accepts a name resolved from ``presets/<name>.json`` or an explicit
path to a ``.json`` file.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import look as look_mod
from studio_common import StudioError, file_sha256

PRESET_VERSION = 1
PRESET_VERSION_V2 = 2
SUPPORTED_VERSIONS = (PRESET_VERSION, PRESET_VERSION_V2)

BASE = Path(__file__).resolve().parent
PRESET_DIR = BASE / "presets"
#: Looks no longer offered in lists; their names still resolve for old commands.
RETIRED_DIR = PRESET_DIR / "retired"

_META_KEYS = {"version", "style", "name", "description", "settings"}

# setting name -> (kind, conventional default)
_GLYPH_FIELDS = {
    "seconds": "float",
    "frames": "integer",
    "seed": "integer",
    "margin": "float",
    "safe_area": "boolean",
    "bg": "choice",
    "crf": "integer",
    "reveal": "float",
    "focus": "focus",
    "look": "text",
}

_REVEAL_FIELDS = {
    "seconds": "float",
    "frames": "integer",
    "seed": "integer",
    "margin": "float",
    "safe_area": "boolean",
    "bg": "choice",
    "crf": "integer",
    "levels": "integer",
    "focus": "focus",
    "quote": "text",
}

_FIELDS = {"glyph": _GLYPH_FIELDS, "reveal": _REVEAL_FIELDS}
_BG_CHOICES = ("key", "auto")

# --- version 2 -------------------------------------------------------------

_V2_REQUIRED_KEYS = {"version", "style", "render"}
_V2_OPTIONAL_KEYS = {
    "name", "description", "family", "tags", "intent", "requires", "look", "overlay",
}
_V2_KEYS = _V2_REQUIRED_KEYS | _V2_OPTIONAL_KEYS

_GLYPH_RENDER_FIELDS = {
    "seconds": "float",
    "frames": "integer",
    "seed": "integer",
    "margin": "float",
    "safe_area": "boolean",
    "bg": "choice",
    "crf": "integer",
    "reveal": "float",
    "focus": "focus",
}

_REVEAL_RENDER_FIELDS = {
    "seconds": "float",
    "frames": "integer",
    "seed": "integer",
    "margin": "float",
    "safe_area": "boolean",
    "bg": "choice",
    "crf": "integer",
    "levels": "integer",
    "focus": "focus",
    "quote": "text",
}

_RENDER_FIELDS = {"glyph": _GLYPH_RENDER_FIELDS, "reveal": _REVEAL_RENDER_FIELDS}

_OVERLAY_FIELDS = {
    "title": "text",
    "end_card": "text",
    "mantra": "mantra",
    "hud": "text",
    "guides": "flag",
}

_REQUIRES_KEYS = {"fonts", "depth_model"}
_LOOK_KEYS = frozenset(spec.dest for spec in look_mod.LOOK_FIELDS) | {"glow"}
_LOOK_PATH_KEYS = ("audio", "depth_model")


def _invalid(path: Path, detail: str) -> StudioError:
    return StudioError(f"preset {path.name!r}: {detail}")


def _require_bool(value, path: Path, key: str) -> str:
    if not isinstance(value, bool):
        raise _invalid(path, f"setting {key!r} must be true or false")
    return "on" if value else "off"


def _require_flag(value, path: Path, key: str) -> bool:
    if not isinstance(value, bool):
        raise _invalid(path, f"overlay setting {key!r} must be true or false")
    return value


def _require_int(value, path: Path, key: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _invalid(path, f"setting {key!r} must be an integer")
    return value


def _require_float(value, path: Path, key: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _invalid(path, f"setting {key!r} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise _invalid(path, f"setting {key!r} must be finite")
    return number


def _require_text(value, path: Path, key: str) -> str:
    if not isinstance(value, str):
        raise _invalid(path, f"setting {key!r} must be a string")
    return value


def _require_choice(value, path: Path, key: str) -> str:
    text = _require_text(value, path, key).strip().lower()
    if text not in _BG_CHOICES:
        raise _invalid(path, f"setting {key!r} must be 'key' or 'auto'")
    return text


def _require_focus(value, path: Path, key: str) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise _invalid(path, f"setting {key!r} must be [fx, fy]")
    coordinates = []
    for component in value:
        if isinstance(component, bool) or not isinstance(component, (int, float)):
            raise _invalid(path, f"setting {key!r} must contain two numbers")
        number = float(component)
        if not math.isfinite(number):
            raise _invalid(path, f"setting {key!r} must contain finite numbers")
        coordinates.append(number)
    return (coordinates[0], coordinates[1])


def _require_mantra(value, path: Path, key: str):
    if isinstance(value, str):
        return value
    if not isinstance(value, list) or any(not isinstance(line, str) for line in value):
        raise _invalid(path, f"overlay setting {key!r} must be a string or a list of strings")
    return list(value)


def _require_str_list(value, path: Path, key: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise _invalid(path, f"{key!r} must be a list of strings")
    return list(value)


_CONVERTERS = {
    "float": _require_float,
    "integer": _require_int,
    "boolean": _require_bool,
    "text": _require_text,
    "choice": _require_choice,
    "focus": _require_focus,
}


def _resolve_path(value) -> tuple[Path, dict[str, str | None]]:
    text = str(value).strip()
    if not text:
        raise StudioError("--preset needs a preset name or JSON path")
    candidate = Path(text)
    if candidate.is_file():
        return candidate, {"preset": None, "file": candidate.name}
    if candidate.suffix.lower() == ".json" or candidate.parent != Path("."):
        raise StudioError(f"preset not found: {text}")
    for directory in (PRESET_DIR, RETIRED_DIR):
        named = directory / f"{text}.json"
        if named.is_file():
            return named, {"preset": text, "file": None}
    raise StudioError(f"preset not found: {text} (try a file in {PRESET_DIR.name}/)")


def load_render_preset(value, *, style: str) -> tuple[dict, dict]:
    """Load one preset, returning parser defaults and a portable source record."""

    if style not in _FIELDS:
        raise StudioError(f"unknown preset style: {style}")
    path, source = _resolve_path(value)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise StudioError(f"cannot read preset {path.name!r}: {exc}") from exc
    except ValueError as exc:
        raise _invalid(path, f"invalid JSON ({exc})") from exc
    if not isinstance(raw, dict):
        raise _invalid(path, "top level must be a JSON object")

    version = raw.get("version", PRESET_VERSION)
    if (
        isinstance(version, bool)
        or not isinstance(version, int)
        or version not in SUPPORTED_VERSIONS
    ):
        raise _invalid(path, "version must be 1 or 2")

    if version == PRESET_VERSION:
        defaults = _load_v1(raw, path, style)
    else:
        defaults = _load_v2(raw, path, style)

    source["preset_version"] = version
    source["sha256"] = file_sha256(path)
    return defaults, source


def _load_v1(raw: dict, path: Path, style: str) -> dict:
    """Original ``settings`` schema: applies values and a look *name*."""

    preset_style = raw.get("style")
    if preset_style is not None and preset_style != style:
        raise _invalid(path, f"style is {preset_style!r}, not {style!r}")
    for meta in ("name", "description"):
        if meta in raw and not isinstance(raw[meta], str):
            raise _invalid(path, f"{meta!r} must be a string")

    unknown_meta = sorted(set(raw) - _META_KEYS)
    if unknown_meta:
        raise _invalid(path, f"unknown key {unknown_meta[0]!r}")

    settings = raw.get("settings")
    if not isinstance(settings, dict):
        raise _invalid(path, "missing 'settings' object")

    fields = _FIELDS[style]
    defaults: dict[str, object] = {}
    for key in sorted(settings):
        kind = fields.get(key)
        if kind is None:
            allowed = ", ".join(sorted(fields))
            raise _invalid(path, f"unknown setting {key!r} (allowed: {allowed})")
        defaults[key] = _CONVERTERS[kind](settings[key], path, key)
    return defaults


def _load_v2(raw: dict, path: Path, style: str) -> dict:
    """Version 2: explicit ``render``, ``look`` snapshot, and ``overlay`` sections."""

    unknown_meta = sorted(set(raw) - _V2_KEYS)
    if unknown_meta:
        raise _invalid(path, f"unknown key {unknown_meta[0]!r}")
    for required in ("style", "render"):
        if required not in raw:
            raise _invalid(path, f"missing {required!r}")

    preset_style = raw["style"]
    if not isinstance(preset_style, str):
        raise _invalid(path, "'style' must be a string")
    if preset_style != style:
        raise _invalid(path, f"style is {preset_style!r}, not {style!r}")

    for meta in ("name", "description", "family", "intent"):
        if meta in raw and not isinstance(raw[meta], str):
            raise _invalid(path, f"{meta!r} must be a string")
    if "tags" in raw:
        _require_str_list(raw["tags"], path, "tags")
    if "requires" in raw:
        _validate_requires(raw["requires"], path)

    render = raw["render"]
    if not isinstance(render, dict):
        raise _invalid(path, "missing 'render' object")

    fields = _RENDER_FIELDS[style]
    defaults: dict[str, object] = {}
    for key in sorted(render):
        kind = fields.get(key)
        if kind is None:
            allowed = ", ".join(sorted(fields))
            raise _invalid(path, f"unknown render setting {key!r} (allowed: {allowed})")
        defaults[key] = _CONVERTERS[kind](render[key], path, key)

    if "look" in raw:
        defaults.update(_look_defaults(raw["look"], path))
    if "overlay" in raw:
        defaults.update(_overlay_defaults(raw["overlay"], path))
    return defaults


def _validate_requires(section, path: Path) -> None:
    if not isinstance(section, dict):
        raise _invalid(path, "'requires' must be a JSON object")
    unknown = sorted(set(section) - _REQUIRES_KEYS)
    if unknown:
        allowed = ", ".join(sorted(_REQUIRES_KEYS))
        raise _invalid(path, f"unknown requires key {unknown[0]!r} (allowed: {allowed})")
    if "fonts" in section:
        _require_str_list(section["fonts"], path, "fonts")
    if "depth_model" in section and not isinstance(section["depth_model"], bool):
        raise _invalid(path, "'depth_model' must be true or false")


def _look_defaults(section, path: Path) -> dict[str, object]:
    """Validate a look snapshot and expand it to one explicit value per field."""

    if not isinstance(section, dict):
        raise _invalid(path, "'look' must be a JSON object")
    unknown = sorted(set(section) - _LOOK_KEYS)
    if unknown:
        allowed = ", ".join(sorted(_LOOK_KEYS))
        raise _invalid(path, f"unknown look setting {unknown[0]!r} (allowed: {allowed})")
    for key in _LOOK_PATH_KEYS:
        if key not in section:
            continue
        value = section[key]
        if not isinstance(value, str):
            raise _invalid(path, f"look {key!r} must be a string")
        if value.strip():
            raise _invalid(path, f"look {key!r} must be empty (no file paths in a preset)")

    try:
        resolved = look_mod.look_from_values(section)
    except StudioError as exc:
        raise _invalid(path, f"look {exc}") from exc
    values = look_mod.values_from_look(resolved)
    values.pop("look", None)
    return values


def _overlay_defaults(section, path: Path) -> dict[str, object]:
    if not isinstance(section, dict):
        raise _invalid(path, "'overlay' must be a JSON object")
    unknown = sorted(set(section) - set(_OVERLAY_FIELDS))
    if unknown:
        allowed = ", ".join(sorted(_OVERLAY_FIELDS))
        raise _invalid(path, f"unknown overlay setting {unknown[0]!r} (allowed: {allowed})")

    defaults: dict[str, object] = {}
    for key in sorted(section):
        kind = _OVERLAY_FIELDS[key]
        if kind == "flag":
            defaults[key] = _require_flag(section[key], path, key)
        elif kind == "mantra":
            defaults[key] = _require_mantra(section[key], path, key)
        else:
            defaults[key] = _require_text(section[key], path, key)
    return defaults


def preset_value(argv) -> str | None:
    """Find the last ``--preset`` value without consuming the real parse."""

    tokens = list(sys.argv[1:] if argv is None else argv)
    value = None
    for index, token in enumerate(tokens):
        if token == "--preset" and index + 1 < len(tokens):
            value = tokens[index + 1]
        elif token.startswith("--preset="):
            value = token.split("=", 1)[1]
    return value


def _has_explicit_look(argv) -> bool:
    tokens = list(sys.argv[1:] if argv is None else argv)
    return any(
        token == "--look" or token.startswith("--look=") for token in tokens
    )


def apply_preset(parser, argv, *, style: str) -> dict | None:
    """Set preset values as parser defaults; explicit flags still overrule them."""

    value = preset_value(argv)
    if value is None:
        return None
    defaults, source = load_render_preset(value, style=style)
    if source["preset_version"] == PRESET_VERSION_V2 and _has_explicit_look(argv):
        # An explicit --look states the whole look, so a v2 snapshot must not
        # leak field defaults into it.  Render and overlay defaults still apply.
        for key in look_mod.values_from_look(look_mod.DEFAULT_LOOK):
            defaults.pop(key, None)
    parser.set_defaults(**defaults)
    return source
