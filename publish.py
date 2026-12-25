"""Extras for posting a reel: a music track and Instagram-ready images.

Both engines share these options, so a glyph loop and a line reveal publish the
same way.
"""

from __future__ import annotations

import json
import math
import subprocess
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from studio_common import (
    H, StudioError, W, _creationflags, unique_output_path,
    write_image_atomic,
)

#: Instagram's tallest feed post, 4:5.
POST_SIZE = (1080, 1350)
#: Width of the close-up crop; it is enlarged to the full post width.
CLOSE_UP_WIDTH = 720
#: Least space kept above the subject in the first post image.
HEAD_ROOM = 40
FADE_OUT_SECONDS = 1.5


@dataclass(frozen=True)
class Music:
    """A checked track, trimmed and faded to a reel by :meth:`output_args`."""

    path: Path
    start: float
    available: float  # seconds of music from ``start`` to the end of the file

    def input_args(self) -> list[str]:
        return ["-ss", f"{self.start:.3f}", "-i", str(self.path)]

    def output_args(self, seconds: float) -> list[str]:
        """Filters that make the track exactly ``seconds`` long.

        The fade ends with the music, so a short track fades before its silence.
        """
        end = min(seconds, self.available)
        fade = min(FADE_OUT_SECONDS, end / 2.0)
        filters = [f"atrim=duration={end:.6f}", "asetpts=PTS-STARTPTS"]
        if self.start > 0:
            filters.append("afade=t=in:d=0.05")  # no click when starting mid-song
        filters += [f"afade=t=out:st={end - fade:.6f}:d={fade:.6f}",
                    f"apad=whole_dur={seconds:.6f}", f"atrim=duration={seconds:.6f}"]
        return ["-map", "0:v:0", "-map", "1:a:0", "-af", ",".join(filters),
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]


def add_publish_arguments(parser) -> None:
    parser.add_argument("--music", default="", metavar="FILE",
                        help="put this audio file in the video, with a fade-out")
    parser.add_argument("--music-start", type=float, default=0.0, metavar="SECONDS",
                        help="where in the audio file to start (default: 0)")
    parser.add_argument("--post-images", action="store_true",
                        help="also write a cover and two 4:5 images for a feed post")


def check_music_start(value) -> float:
    try:
        start = float(value)
    except (TypeError, ValueError) as exc:
        raise StudioError("music start must be a number of seconds >= 0") from exc
    if not math.isfinite(start) or start < 0:
        raise StudioError("music start must be a number of seconds >= 0")
    return start


def load_music(path, start, ffprobe) -> Music | None:
    """Check the track before any rendering; an empty path means no music."""
    if not path:
        return None
    start = check_music_start(start)
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise StudioError(f"music file not found: {path.name}")
    try:
        result = subprocess.run(
            [str(ffprobe), "-v", "error", "-select_streams", "a:0", "-show_entries",
             "stream=codec_name:format=duration", "-of", "json", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, creationflags=_creationflags(), check=False)
        probe = json.loads(result.stdout or "{}")
        has_audio = bool(probe.get("streams"))
        duration = float(probe.get("format", {}).get("duration", "nan"))
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise StudioError(f"could not read music file: {path.name}") from exc
    if not has_audio or not math.isfinite(duration) or duration <= 0:
        raise StudioError(f"no playable audio in {path.name}")
    if start > duration - 0.5:
        raise StudioError(
            f"music start is {start:g}s, but {path.name} is only {duration:.1f}s long")
    return Music(path, start, duration - start)


def post_images(frame, focus, placement) -> tuple[Image.Image, Image.Image]:
    """Return the subject and a close-up around ``focus``, both 4:5.

    ``placement`` says where the engine put the subject.  One taller than the
    post keeps its head and loses its foot, never the other way round.
    """
    image = Image.fromarray(frame)
    if image.size != (W, H):
        image = image.resize((W, H), Image.Resampling.LANCZOS)
    spare = POST_SIZE[1] - placement["height"]
    top = placement["y"] - max(HEAD_ROOM, spare // 2)
    top = min(max(top, 0), H - POST_SIZE[1])
    whole = image.crop((0, top, W, top + POST_SIZE[1]))
    width = CLOSE_UP_WIDTH
    height = width * POST_SIZE[1] // POST_SIZE[0]
    left = min(max(round(focus[0] * W - width / 2), 0), W - width)
    upper = min(max(round(focus[1] * H - height / 2), 0), H - height)
    close = image.crop((left, upper, left + width, upper + height))
    return whole, close.resize(POST_SIZE, Image.Resampling.LANCZOS)


def write_post_images(frame, out, focus, placement, *, overwrite=False) -> list[Path]:
    """Write ``<reel>_post_1.jpg`` and ``<reel>_post_2.jpg`` beside the reel."""
    out, written = Path(out), []
    for number, image in enumerate(post_images(frame, focus, placement), 1):
        target = unique_output_path(
            out.with_name(f"{out.stem}_post_{number}.jpg"), overwrite=overwrite)
        write_image_atomic(image, target, format="JPEG", quality=95, subsampling=0)
        print("wrote", target)
        written.append(target)
    return written


__all__ = ["Music", "POST_SIZE", "add_publish_arguments", "check_music_start",
           "load_music", "post_images", "write_post_images"]
