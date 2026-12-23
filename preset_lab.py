#!/usr/bin/env python3
"""Preset audition and matrix export (roadmap P12).

Examples::

    python preset_lab.py photo.jpg --preset-sheet kali-yantra,sindoor-night -o out/looks.png
    python preset_lab.py photo.jpg --preset-sheet all
    python preset_lab.py photo.jpg photo2.jpg --matrix out/matrix --presets all

The sheet is a review artifact: three labelled 360x640 panels per row.  The
matrix runs the normal CLI once per source x preset and writes an MP4 plus a
combined JSON/CSV manifest.  This module owns orchestration only; rendering
stays in ``ascii_reel.py``.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import look as look_mod
import render_preset
import studio_runtime
from studio_common import (
    StudioError,
    load_font,
    output_artifact_paths,
    source_descriptor,
    unique_output_path,
    write_json_atomic,
    write_png_atomic,
)

BASE = Path(__file__).resolve().parent
ASCII_REEL = (BASE / "ascii_reel.py").resolve()
PANEL_W, PANEL_H = 360, 640
LABEL_H = 30
GAP = 8
COLUMNS = 3
DEFAULT_SHEET = Path("out/preset_sheet.png")


def _preset_paths() -> list[Path]:
    try:
        return sorted(render_preset.PRESET_DIR.glob("*.json"), key=lambda p: p.stem.lower())
    except OSError as exc:
        raise StudioError(f"cannot list presets: {exc}") from exc


def glyph_preset_names() -> list[str]:
    names = []
    for path in _preset_paths():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(raw, dict) and raw.get("style") == "glyph":
            names.append(path.stem)
    return names


def resolve_preset_names(value) -> list[str]:
    """Resolve ``all`` or a comma-separated list, preserving order and no dups."""
    text = str(value or "").strip()
    if not text:
        raise StudioError("--presets needs a name, a comma-separated list, or 'all'")
    if text.lower() == "all":
        names = glyph_preset_names()
        if not names:
            raise StudioError("no glyph presets found")
        return names
    names = []
    for part in text.split(","):
        name = part.strip()
        if name and name not in names:
            names.append(name)
    if not names:
        raise StudioError("--presets needs at least one preset name")
    return names


def _load_glyph_preset(name: str):
    """Validate one preset against the glyph engine and return its source."""
    defaults, source = render_preset.load_render_preset(name, style="glyph")
    if source.get("preset_version") == 2:
        # A v2 preset must not require a model or audio file to audition.
        if defaults.get("depth") == "on":
            raise StudioError(f"preset {name!r} enables depth; disable it before shipping")
    return defaults, source


def _run_default(command, cwd=BASE):
    return subprocess.run(
        command, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace",
    )


def _command_tail(result) -> str:
    parts = []
    for value in (getattr(result, "stderr", ""), getattr(result, "stdout", "")):
        text = " ".join(str(value or "").split())
        if text:
            parts.append(text[-1200:])
    return " | ".join(parts)


def _still_command(source: Path, preset: str, output: Path, seconds: float, python_path) -> list[str]:
    return [
        *studio_runtime.renderer_command(
            "glyph", python_path=python_path or sys.executable, script=ASCII_REEL,
        ),
        str(source),
        "--preset", preset, "--still", format(float(seconds), ".17g"),
        "-o", str(output),
    ]


def _label_font(size: int):
    try:
        return load_font(["consola.ttf", "consolab.ttf", "DejaVuSans.ttf"], size)
    except Exception:
        return ImageFont.load_default()


def render_preset_sheet(
    source,
    names,
    output,
    *,
    seconds=3.0,
    overwrite=False,
    python_path=None,
    runner=None,
) -> Path:
    """Render one labelled contact sheet of preset stills and write its sidecar."""
    source = Path(source).expanduser().resolve()
    if not source.is_file():
        raise StudioError(f"image not found: {source.name}")
    names = list(names)
    if not names:
        raise StudioError("no presets selected")
    for name in names:
        _load_glyph_preset(name)

    destination = unique_output_path(
        Path(output).expanduser(), overwrite=overwrite, scheme="timestamp",
    )
    runner = runner or _run_default
    python_path = python_path or sys.executable
    font = _label_font(16)
    label_h = LABEL_H
    rows = math.ceil(len(names) / COLUMNS)
    width = COLUMNS * PANEL_W + (COLUMNS + 1) * GAP
    height = rows * (PANEL_H + label_h) + (rows + 1) * GAP
    sheet = Image.new("RGB", (width, height), (11, 11, 14))
    draw = ImageDraw.Draw(sheet)

    panels = []
    with tempfile.TemporaryDirectory(prefix="preset_sheet_") as temp:
        temp = Path(temp)
        for index, name in enumerate(names):
            still = temp / f"{index:03d}_{name}.png"
            result = runner(
                _still_command(source, name, still, seconds, python_path),
                BASE,
            )
            if getattr(result, "returncode", 1) != 0 or not still.is_file():
                detail = _command_tail(result)
                raise StudioError(
                    f"preset {name!r} failed to render"
                    + (f": {detail}" if detail else "")
                )
            with Image.open(still) as image:
                panel = image.convert("RGB").resize(
                    (PANEL_W, PANEL_H), Image.Resampling.LANCZOS
                )
            row, column = divmod(index, COLUMNS)
            x = GAP + column * (PANEL_W + GAP)
            y = GAP + row * (PANEL_H + label_h + GAP)
            sheet.paste(panel, (x, y + label_h))
            draw.text((x + 4, y + 6), name, fill=(235, 232, 225), font=font)
            panels.append({
                "preset": name,
                "x": x,
                "y": y + label_h,
                "width": PANEL_W,
                "height": PANEL_H,
            })

    write_png_atomic(sheet, destination)
    sidecar = {
        "engine": "preset_lab",
        "kind": "preset_sheet",
        "source": source_descriptor(source),
        "still_seconds": float(seconds),
        "presets": [
            {
                "name": name,
                "source": _load_glyph_preset(name)[1],
            }
            for name in names
        ],
        "panels": panels,
        "width": width,
        "height": height,
        "output": str(destination.name),
    }
    write_json_atomic(destination.with_suffix(".json"), sidecar)
    return destination


def plan_matrix(
    images,
    outdir,
    names,
    *,
    seconds=6.0,
    frames=0,
    python_path=None,
    cover=False,
) -> list[dict]:
    """Plan one unique output per source x preset without rendering."""
    outdir = Path(outdir).expanduser().resolve()
    names = list(names)
    for name in names:
        _load_glyph_preset(name)
    reserved: set[Path] = set()
    rows = []
    for image in images:
        source = Path(image).expanduser().resolve()
        if not source.is_file():
            raise StudioError(f"image not found: {source.name}")
        for name in names:
            base = outdir / f"{source.stem}__{name}.mp4"
            output = unique_output_path(
                base, scheme="sequence", reserved=reserved,
            )
            reserved.update(output_artifact_paths(output))
            command = [
                *studio_runtime.renderer_command(
                    "glyph", python_path=python_path or sys.executable, script=ASCII_REEL,
                ),
                str(source),
                "--preset", name, "--seconds", format(float(seconds), ".17g"),
                "-o", str(output),
            ]
            if int(frames) > 0:
                command.extend(["--frames", str(int(frames))])
            if cover:
                command.extend(["--cover", "1"])
            rows.append({
                "image": source,
                "preset": name,
                "output": output,
                "command": command,
            })
    return rows


def run_matrix(
    images,
    outdir,
    names,
    *,
    seconds=6.0,
    frames=0,
    python_path=None,
    runner=None,
    cover=False,
) -> list[dict]:
    """Render a source x preset matrix and write one combined manifest."""
    outdir = Path(outdir).expanduser().resolve()
    rows = plan_matrix(
        images, outdir, names, seconds=seconds, frames=frames,
        python_path=python_path, cover=cover,
    )
    runner = runner or _run_default
    records = []
    for row in rows:
        result = runner(row["command"], BASE)
        status = "ok" if getattr(result, "returncode", 1) == 0 and row["output"].is_file() else "failed"
        records.append({
            "image": row["image"],
            "preset": row["preset"],
            "output": row["output"],
            "status": status,
            "exit_code": getattr(result, "returncode", None),
            "cover": (
                str(row["output"].with_name(row["output"].stem + "_cover.png"))
                if cover and status == "ok" else None
            ),
            "log_tail": _command_tail(result)[-2000:],
        })
    manifest = {
        "kind": "preset_matrix",
        "summary": {
            "total": len(records),
            "succeeded": sum(record["status"] == "ok" for record in records),
            "failed": sum(record["status"] == "failed" for record in records),
        },
        "items": [
            {
                **record,
                "image": str(record["image"]),
                "output": str(record["output"]),
            }
            for record in records
        ],
    }
    outdir.mkdir(parents=True, exist_ok=True)
    write_json_atomic(outdir / "matrix.json", manifest)
    with open(outdir / "matrix.csv", "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["image", "preset", "output", "status", "exit_code"])
        for record in records:
            writer.writerow([
                Path(record["image"]).name, record["preset"], str(record["output"]),
                record["status"], record["exit_code"],
            ])
    return records


def preset_catalog(style="glyph") -> list[dict]:
    """Return portable metadata for every preset of one style.

    Bad or unrelated JSON files are skipped so the GUI can still open.
    """
    catalog = []
    for path in _preset_paths():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict) or raw.get("style") != style:
            continue
        family = raw.get("family") if isinstance(raw.get("family"), str) else ""
        tags = raw.get("tags") if isinstance(raw.get("tags"), list) else []
        tags = [tag for tag in tags if isinstance(tag, str)]
        intent = raw.get("intent") if isinstance(raw.get("intent"), str) else ""
        description = raw.get("description") if isinstance(raw.get("description"), str) else ""
        name = raw.get("name") if isinstance(raw.get("name"), str) else path.stem
        catalog.append({
            "name": path.stem,
            "title": name,
            "path": path,
            "version": raw.get("version", 1),
            "family": family or "personal",
            "tags": tags,
            "intent": intent,
            "description": description,
        })
    # Curated looks lead, so the first screen of any list is all strong choices.
    return sorted(catalog, key=lambda item: (
        "best" not in item["tags"], item["family"], item["name"]))


def render_preset_still(source, preset, output, *, seconds=3.0,
                        overwrite=False, python_path=None, runner=None) -> Path:
    """Render one preset still for the GUI preview."""
    source = Path(source).expanduser().resolve()
    if not source.is_file():
        raise StudioError(f"image not found: {source.name}")
    _load_glyph_preset(preset)
    destination = unique_output_path(
        Path(output).expanduser(), overwrite=overwrite, scheme="timestamp",
    )
    runner = runner or _run_default
    result = runner(
        _still_command(source, preset, destination, seconds, python_path or sys.executable),
        BASE,
    )
    if getattr(result, "returncode", 1) != 0 or not destination.is_file():
        detail = _command_tail(result)
        raise StudioError(f"preset {preset!r} preview failed" + (f": {detail}" if detail else ""))
    return destination


def _snapshot_values(values) -> dict:
    resolved = look_mod.look_from_values(values or {})
    snapshot = look_mod.values_from_look(resolved)
    snapshot.pop("look", None)
    return snapshot


def build_preset_v2(name, *, style="glyph", look_values=None, render=None,
                    overlay=None, family="personal", tags=(), intent="",
                    description="") -> dict:
    """Build a validated v2 preset document from current GUI settings."""
    name = str(name or "").strip()
    if not name or any(char in name for char in "/\\"):
        raise StudioError("preset name must be a non-empty filename stem")
    if style not in ("glyph", "reveal"):
        raise StudioError("preset style must be glyph or reveal")
    render = dict(render or {})
    required = {"seconds": 6.0, "frames": 0, "seed": 1234, "margin": 0.06,
                "safe_area": True, "bg": "key", "crf": 18}
    if style == "glyph":
        required.update({"reveal": 0.0, "focus": [0.5, 0.36]})
    else:
        required.update({"levels": 5, "focus": [0.5, 0.4], "quote": ""})
    required.update(render)
    if not isinstance(required["focus"], (list, tuple)) or len(required["focus"]) != 2:
        raise StudioError("preset focus must be [fx, fy]")
    required["focus"] = [float(required["focus"][0]), float(required["focus"][1])]
    required["seconds"] = float(required["seconds"])
    required["frames"] = int(required["frames"])
    required["seed"] = int(required["seed"])
    required["margin"] = float(required["margin"])
    required["crf"] = int(required["crf"])
    if style == "glyph":
        required["reveal"] = float(required["reveal"])
    else:
        required["levels"] = int(required["levels"])
    payload = {
        "version": 2,
        "style": style,
        "name": name,
        "family": str(family or "personal"),
        "description": str(description or ""),
        "intent": str(intent or ""),
        "tags": [str(tag) for tag in tags if str(tag).strip()],
        "requires": {"fonts": [], "depth_model": False},
        "render": required,
        "look": _snapshot_values(look_values),
        "overlay": {
            "title": str((overlay or {}).get("title", "")),
            "end_card": str((overlay or {}).get("end_card", "")),
            "mantra": (overlay or {}).get("mantra", ""),
            "hud": str((overlay or {}).get("hud", "")),
            "guides": bool((overlay or {}).get("guides", False)),
        },
    }
    # Validate through the real loader before it reaches the menu.
    with tempfile.TemporaryDirectory(prefix="preset_save_") as temp:
        probe = Path(temp) / f"{name}.json"
        probe.write_text(json.dumps(payload), encoding="utf-8")
        render_preset.load_render_preset(probe, style=style)
    return payload


def save_preset_v2(path, payload) -> Path:
    """Write one v2 preset atomically and return its path."""
    destination = Path(path).expanduser()
    if destination.suffix.lower() != ".json":
        destination = destination.with_suffix(".json")
    write_json_atomic(destination, payload)
    return destination


def import_preset(source, directory=None) -> Path:
    """Validate and copy one preset into the shipped preset folder."""
    source = Path(source).expanduser()
    if not source.is_file():
        raise StudioError(f"preset not found: {source.name}")
    raw = json.loads(source.read_text(encoding="utf-8"))
    style = raw.get("style") if isinstance(raw, dict) else None
    if style not in ("glyph", "reveal"):
        raise StudioError("preset must declare style glyph or reveal")
    render_preset.load_render_preset(source, style=style)
    destination = Path(directory or render_preset.PRESET_DIR) / source.name
    if destination.exists():
        raise StudioError(f"preset already exists: {destination.name}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return destination


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Audition presets as a labelled sheet or export a preset matrix.",
    )
    parser.add_argument("images", nargs="+", help="one or more source photos")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preset-sheet", metavar="NAMES",
                      help="comma-separated preset names or 'all'")
    mode.add_argument("--matrix", metavar="OUTDIR",
                      help="render every source x preset into OUTDIR")
    parser.add_argument("--presets", metavar="NAMES", default="all",
                        help="matrix presets: comma-separated names or 'all' (default: all)")
    parser.add_argument("-o", "--out", default=str(DEFAULT_SHEET),
                        help="preset-sheet PNG (default: out/preset_sheet.png)")
    parser.add_argument("--still", type=float, default=3.0,
                        help="preset-sheet sample time in seconds (default: 3)")
    parser.add_argument("--seconds", type=float, default=6.0,
                        help="matrix clip seconds (default: 6)")
    parser.add_argument("--frames", type=int, default=0,
                        help="matrix frame count; 0 = full duration")
    parser.add_argument("--cover", action="store_true",
                        help="also write a cover still for each matrix cell")
    parser.add_argument("--overwrite", action="store_true",
                        help="replace the sheet path instead of making a unique name")
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.preset_sheet:
            if args.matrix:
                raise StudioError("--preset-sheet and --matrix are mutually exclusive")
            if len(args.images) != 1:
                raise StudioError("--preset-sheet accepts exactly one source photo")
            names = resolve_preset_names(args.preset_sheet)
            output = render_preset_sheet(
                args.images[0], names, args.out, seconds=args.still,
                overwrite=args.overwrite,
            )
            print(f"wrote {output}")
            return 0
        names = resolve_preset_names(args.presets)
        records = run_matrix(
            args.images, args.matrix, names,
            seconds=args.seconds, frames=args.frames, cover=args.cover,
        )
        failed = sum(record["status"] == "failed" for record in records)
        print(f"wrote {len(records)} render(s) to {Path(args.matrix).resolve()}")
        if failed:
            print(f"error: {failed} render(s) failed; see matrix.json", file=sys.stderr)
            return 1
        return 0
    except StudioError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
