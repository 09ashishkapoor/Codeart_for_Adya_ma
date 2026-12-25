"""Cut out many photos in one process so they can be checked before a batch.

The cut-outs land in the same cache the renderers read, so nothing here is done
twice.  One ``cut NUMBER`` line is printed as each photo is finished.

    python cutouts.py photos.json --cache out/cut_cache --out thumbs/
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image

from studio_common import CutoutCache, StudioError, load_rgba, write_png_atomic

THUMB = (360, 480)
BACKDROP = (11, 11, 15)


def _thumb(rgba) -> Image.Image:
    small = rgba.copy()
    small.thumbnail(THUMB, Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", THUMB, BACKDROP + (255,))
    canvas.alpha_composite(small, ((THUMB[0] - small.width) // 2,
                                   (THUMB[1] - small.height) // 2))
    return canvas.convert("RGB")


def make_cutouts(photos, cache_dir, outdir, *, remove=None, report=print) -> int:
    """Write ``N_photo.png`` and ``N_cut.png`` for each photo; return the failures."""
    if remove is None:
        import ascii_reel

        remove = ascii_reel._remove_background
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    cache = CutoutCache(cache_dir)
    failed = 0
    for number, photo in enumerate(photos):
        try:
            write_png_atomic(_thumb(load_rgba(photo)), outdir / f"{number}_photo.png")
            report(f"photo {number}")
            rgba, _ = cache.get_or_create(photo, remove)
            write_png_atomic(_thumb(rgba), outdir / f"{number}_cut.png")
        except Exception as exc:  # one bad photo must not hide the others
            failed += 1
            report(f"failed {number} {' '.join(str(exc).split())}")
        else:
            report(f"cut {number}")
    return failed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("photos", help="JSON file holding a list of photo paths")
    parser.add_argument("--cache", required=True, help="cut-out cache folder to fill")
    parser.add_argument("--out", required=True, help="folder for the thumbnails")
    args = parser.parse_args(argv)
    try:
        photos = json.loads(Path(args.photos).read_text(encoding="utf-8"))
        failed = make_cutouts(photos, args.cache, args.out,
                              report=lambda line: print(line, flush=True))
    except (OSError, ValueError, StudioError) as exc:
        print(f"error: {exc}", file=sys.stderr, flush=True)
        return 1
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
