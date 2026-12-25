"""Single entry point for the packaged ASCII Reel Studio executable.

Normal launches open the PySide6 GUI. Internal renderer subprocesses pass
``--render-engine {glyph,reveal,gallery,cutouts}`` so the same executable can run the
bundled rendering engines without a separate Python installation.
"""

from __future__ import annotations

import sys

import studio_runtime


def _configure_streams() -> None:
    """Keep renderer logs valid UTF-8 when captured from a windowed executable."""

    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None or not hasattr(stream, "reconfigure"):
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


def main(argv=None) -> int:
    studio_runtime.use_bundled_tools()
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == [studio_runtime.RENDER_SWITCH]:
        _configure_streams()
        if len(args) < 2 or args[1] not in studio_runtime.RENDER_STYLES:
            print("error: invalid internal renderer selection", file=sys.stderr)
            return 2
        style, render_args = args[1], args[2:]
        if style == "glyph":
            import ascii_reel

            return int(ascii_reel.main(render_args))
        if style == "gallery":
            import gallery

            return int(gallery.main(render_args))
        if style == "cutouts":
            import cutouts

            return int(cutouts.main(render_args))
        import reveal_reel

        return int(reveal_reel.main(render_args))

    import ascii_gui

    return int(ascii_gui.main([sys.argv[0], *args]))


if __name__ == "__main__":
    raise SystemExit(main())
