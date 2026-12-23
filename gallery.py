"""Render small thumbnails of many looks on one photo, in one process.

The GUI shows every look on the user's own photo.  Starting a renderer per look
would repeat the imports, the background cutout, and the grading each time, so
this worker does them once and shares them.  One ``thumb NAME`` line is printed
as each file lands, which lets the cards fill in progressively.

    python gallery.py photo.jpg --bg auto --out thumbs/ --presets blood-moon,neon
"""

from __future__ import annotations

import argparse
import concurrent.futures
import os
import sys
from pathlib import Path

from PIL import Image

import look as look_mod
import render_preset
from studio_common import StudioError, write_png_atomic

DEFAULT_NAME = "default"
THUMB_SIZE = (270, 480)
#: Loop length used for thumbnails, and the frame sampled from it.
FRAMES, SAMPLE = 90, 40
MAX_WORKERS = 4


def _look(name):
    """Resolve a preset name to ``(look, margin)``."""
    if name == DEFAULT_NAME:
        return look_mod.DEFAULT_LOOK, 0.06
    defaults, _ = render_preset.load_render_preset(name, style="glyph")
    values = {key: value for key, value in defaults.items()
              if key == "glow" or key == "look" or key in render_preset._LOOK_KEYS}
    return look_mod.look_from_values(values), float(defaults.get("margin", 0.06))


def render_gallery(source, names, outdir, *, bg="auto", cache_dir=None, workers=None,
                   report=print):
    """Write ``outdir/<name>.png`` for each look; return the names that failed."""
    import ascii_reel  # heavy; the GUI imports this module only for constants

    source, outdir = Path(source), Path(outdir)
    if not source.is_file():
        raise StudioError(f"image not found: {source}")
    outdir.mkdir(parents=True, exist_ok=True)
    # _prepare_source keeps its cutout cache beside the output it is given.
    anchor = Path(cache_dir or outdir) / "gallery.png"

    failed, jobs, prepared = [], [], {}
    for name in names:
        try:
            look, margin = _look(name)
        except StudioError as exc:
            failed.append(name)
            report(f"failed {name}: {exc}")
            continue
        key = (look.framing, look.lift, look.tone_invert, margin)
        jobs.append((name, look, key))

    def draw(job):
        name, look, key = job
        rgb, mask, placement = prepared[key]
        context = ascii_reel.build_context(
            rgb, frame_count=FRAMES, bg=bg, mask=mask, placement=placement, look=look)
        frame = Image.fromarray(ascii_reel.render_frame(SAMPLE, context))
        write_png_atomic(frame.resize(THUMB_SIZE, Image.Resampling.LANCZOS),
                         outdir / f"{name}.png")
        return name

    workers = workers or max(1, min(MAX_WORKERS, (os.cpu_count() or 2) // 2))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {}
        for job in jobs:
            name, look, key = job
            if key not in prepared:
                prepared[key] = ascii_reel._prepare_source(
                    source, anchor, bg, key[3], True, look)
            futures[pool.submit(draw, job)] = name
        for future in concurrent.futures.as_completed(futures):
            name = futures[future]
            try:
                future.result()
            except Exception as exc:  # one broken look must not hide the others
                failed.append(name)
                report(f"failed {name}: {exc}")
            else:
                report(f"thumb {name}")
    return failed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("image")
    parser.add_argument("--bg", choices=("auto", "key"), default="auto")
    parser.add_argument("--out", required=True)
    parser.add_argument("--cache", default=None, help="folder holding the cutout cache")
    parser.add_argument("--presets", required=True, help="comma-separated preset names")
    args = parser.parse_args(argv)
    names = [name.strip() for name in args.presets.split(",") if name.strip()]
    try:
        failed = render_gallery(
            args.image, names, args.out, bg=args.bg, cache_dir=args.cache,
            report=lambda line: print(line, flush=True))
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr, flush=True)
        return 1
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
