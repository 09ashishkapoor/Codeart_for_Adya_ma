"""Runtime helpers shared by the source checkout and frozen Windows build."""

from __future__ import annotations

import sys
from pathlib import Path


RENDER_SWITCH = "--render-engine"
RENDER_STYLES = ("glyph", "reveal", "gallery")
_ENGINE_BY_STYLE = {"glyph": "glyph", "line": "reveal", "reveal": "reveal",
                    "gallery": "gallery"}


def is_frozen() -> bool:
    """Return whether this process is running from a packaged executable."""

    return bool(getattr(sys, "frozen", False))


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
