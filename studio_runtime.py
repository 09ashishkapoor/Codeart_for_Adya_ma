"""Runtime helpers shared by the source checkout and frozen Windows build."""

from __future__ import annotations

import os
import sys
from pathlib import Path


RENDER_SWITCH = "--render-engine"
RENDER_STYLES = ("glyph", "reveal", "gallery", "cutouts")
_ENGINE_BY_STYLE = {"glyph": "glyph", "line": "reveal", "reveal": "reveal",
                    "gallery": "gallery", "cutouts": "cutouts"}


def is_frozen() -> bool:
    """Return whether this process is running from a packaged executable."""

    return bool(getattr(sys, "frozen", False))


def use_bundled_tools(bundle=None) -> None:
    """Point this process and its children at the packaged FFmpeg and u2net model.

    The bundled copies win over anything installed on the PC, so every install
    behaves the same. Source checkouts are left alone.
    """

    if bundle is None:
        if not is_frozen():
            return
        bundle = sys._MEIPASS
    ffmpeg = Path(bundle) / "ffmpeg"
    paths = os.environ.get("PATH", "").split(os.pathsep)
    if ffmpeg.is_dir() and str(ffmpeg) not in paths:
        os.environ["PATH"] = os.pathsep.join([str(ffmpeg), *paths])
    u2net = Path(bundle) / "u2net"
    if (u2net / "u2net.onnx").is_file():
        os.environ["U2NET_HOME"] = str(u2net)


def renderer_command(style, *, python_path=None, script=None, frozen=None) -> list[str]:
    """Return an absolute, cwd-independent command prefix for a renderer.

    Source checkouts run Python against ``ascii_reel.py`` or ``reveal_reel.py``.
    Frozen builds re-enter the bundled executable through the internal render
    switch; the entry point then dispatches to the matching engine module.
    """

    try:
        engine = _ENGINE_BY_STYLE[style]
    except KeyError as exc:
        raise ValueError(f"unknown render style: {style}") from exc
    executable = Path(python_path or sys.executable).expanduser().resolve()
    frozen = is_frozen() if frozen is None else bool(frozen)
    if frozen:
        return [str(executable), RENDER_SWITCH, engine]
    if script is None:
        raise ValueError("a renderer script is required outside a frozen build")
    return [str(executable), str(Path(script).expanduser().resolve())]


def default_output_dir(base=None, *, frozen=None) -> Path:
    """Return a writable default output folder without changing source behavior."""

    frozen = is_frozen() if frozen is None else bool(frozen)
    if frozen:
        return Path.home() / "Documents" / "ASCII Reel Studio"
    root = Path(base) if base is not None else Path(__file__).resolve().parent
    return root.expanduser().resolve() / "out"
