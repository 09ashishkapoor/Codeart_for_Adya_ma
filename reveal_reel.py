#!/usr/bin/env python3
"""Render a one-shot contour reveal reel.

A source image becomes closed tonal contours, the contours are plotted like pen
strokes, and then a gold/mint/blue colour front floods through the drawing.  The
authored arc is seven seconds (trace, fill, shimmer); custom durations stretch
that arc rather than looping it.  ``--frames`` is a preview unless it resolves
to the complete requested one-shot duration.  There is intentionally no outro.

    python reveal_reel.py portrait.jpg
    python reveal_reel.py portrait.jpg --seconds 14 --safe-area on
    python reveal_reel.py portrait.jpg --frames 30 --preview out/preview_line

Required: numpy, OpenCV, Pillow, ffmpeg, and studio_common.  rembg is needed only
for ``--bg auto``.  Text is omitted unless ``--quote`` is supplied.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import functools
import inspect
import math
import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import frame as frame_mod
import look as look_mod
import motion
import overlay as overlay_mod
import postfx
import qa
import studio_common
from render_preset import apply_preset
from studio_common import (
    CUTOUT_CACHE_VERSION,
    CUTOUT_MODEL_NAME,
    ENGINE_VERSION,
    FPS,
    H,
    SAFE_BOTTOM,
    SAFE_TOP,
    W,
    CutoutCache,
    StudioError,
    cutout_cache_signature,
    dependency_versions,
    encode_video,
    file_sha256,
    fit_subject,
    font_descriptor,
    load_font,
    load_rgba,
    refine_cutout,
    require_ffmpeg,
    resolve_frame_count,
    source_descriptor,
    unique_output_path,
    validate_render_args,
    write_json_atomic,
    write_png_atomic,
)


SS = 2  # supersampling used only while a stroke is being plotted
AUTHORED_SECONDS = 7.0

# Minimum gap between "frame i/n" progress lines; the first frame always reports.
PROGRESS_SECONDS = 0.1

# Frames are a pure function of (index, context); one core stays for the encoder.
MAX_FRAME_WORKERS = 6


def default_frame_workers(frame_count=None):
    """Pick a conservative worker count: enough to help, never more than frames."""

    cpu = os.cpu_count() or 1
    workers = max(1, min(MAX_FRAME_WORKERS, cpu - 1))
    if frame_count is not None:
        workers = max(1, min(workers, int(frame_count)))
    return workers
FRONT_SOFTNESS = 0.22
RADIAL_FRONT_SCALE = 1.05
RIM_SOFTNESS = 0.05
NOISE_BANK_SIZE = 8

# Immutable tuples; mutable pixel arrays live in the resolved render context.
PALETTE_STOPS = (
    (255, 214, 150),
    (176, 232, 206),
    (110, 186, 240),
    (120, 140, 245),
)
IVORY = (1.00, 0.95, 0.86)
RIM_TINT = (1.0, 0.90, 0.72)
FACE_TINT = (1.0, 0.86, 0.66)
TIP_TINT = (1.0, 0.78, 0.48)
SHIMMER_TINT = (0.92, 0.96, 1.0)
FONT_NAMES = ("georgiai.ttf", "cambriai.ttf", "timesi.ttf", "constancia.ttf")
SERIF_SIZE = 47


@dataclass(frozen=True, slots=True)
class Timeline:
    """The authored seven-second arc, evaluated in stretched time (``tt``)."""

    authored_seconds: float = AUTHORED_SECONDS
    trace_start: float = 0.35
    trace_duration: float = 2.50
    fill_start: float = 2.95
    fill_duration: float = 2.05
    shimmer_start: float = 5.20
    shimmer_duration: float = 1.50
    quote_start: float = 5.10
    quote_step: float = 0.28
    quote_fade: float = 0.55
    intro_duration: float = 0.55
    face_cycles: float = 6.0


TIMELINE = Timeline()


def smoothstep(value: float) -> float:
    value = min(max(float(value), 0.0), 1.0)
    return value * value * (3.0 - 2.0 * value)


def lerp(a: float, b: float, amount: float) -> float:
    return a + (b - a) * amount


def lerp_stops(stops: Sequence[Sequence[float]], amount: float) -> tuple[int, int, int]:
    amount = min(max(float(amount), 0.0), 1.0) * (len(stops) - 1)
    index = min(int(amount), len(stops) - 2)
    fraction = amount - index
    return tuple(
        round(float(lerp(stops[index][channel], stops[index + 1][channel], fraction)) * 255)
        for channel in range(3)
    )


def _readonly(array: np.ndarray) -> np.ndarray:
    """Mark a context-owned array read-only so frame code cannot mutate it."""

    array.setflags(write=False)
    return array


# ---------------------------------------------------------------------------
# Source preparation
# ---------------------------------------------------------------------------


def key_alpha(rgb: Image.Image) -> Image.Image:
    """Subject mask for photos that already sit on black."""

    luminance = np.asarray(rgb.convert("L"), dtype=np.float32) / 255.0
    alpha = (luminance > 0.035).astype(np.uint8)
    alpha = cv2.morphologyEx(alpha, cv2.MORPH_CLOSE, np.ones((17, 17), np.uint8))
    alpha = cv2.GaussianBlur(alpha.astype(np.float32), (0, 0), 3.0)
    return Image.fromarray((np.clip(alpha, 0.0, 1.0) * 255).astype(np.uint8), "L")


@functools.lru_cache(maxsize=1)
def _rembg_session():
    """Build the rembg model session once per process."""

    from rembg import new_session

    return new_session(CUTOUT_MODEL_NAME)


def _supports_rembg_session(remove_fn: Callable) -> bool:
    """Return whether ``remove_fn`` accepts an explicit ``session`` object."""

    try:
        parameters = inspect.signature(remove_fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(
        parameter.name == "session"
        or parameter.kind == inspect.Parameter.VAR_KEYWORD
        for parameter in parameters
    )


def _remove_background(source: Image.Image) -> Image.Image:
    """Remove the background with an explicit, process-wide model session.

    ``remove(..., session_name=...)`` is not a rembg API: the keyword lands in
    ``**kwargs`` and the default model (bria-rmbg, ~1 GB, ~40 s per photo)
    runs instead of the u2net session named by the cache signature.
    """

    try:
        from rembg import remove
    except ImportError as exc:  # pragma: no cover - depends on optional install
        detail = str(exc).strip() or exc.__class__.__name__
        raise StudioError(
            f"--bg auto requires rembg: {detail}; install it or use --bg key"
        ) from exc
    print(f"  cutting out background ({CUTOUT_MODEL_NAME})", flush=True)
    try:
        if _supports_rembg_session(remove):
            result = remove(source, session=_rembg_session())
        else:
            result = remove(source)
    except Exception as exc:
        raise StudioError(f"background removal failed: {exc}") from exc
    if not isinstance(result, Image.Image):
        raise StudioError("background removal did not return an image")
    return refine_cutout(result.convert("RGBA"), source)


def prepare_source(
    path: str | Path,
    bg: str,
    cache_dir: str | Path | None,
) -> tuple[Image.Image, str | None]:
    """Return an oriented RGBA source and its auto-cutout cache key, if any.

    ``load_rgba`` applies EXIF orientation.  Auto mode deliberately delegates
    loading, hashing, cache validation, and atomic cache writes to CutoutCache.
    """

    source_path = Path(path)
    if bg == "key":
        rgba = load_rgba(source_path).convert("RGBA")
        rgba.putalpha(key_alpha(rgba.convert("RGB")))
        return rgba, None
    if bg != "auto":
        raise StudioError(f"unsupported background mode: {bg}")

    cache = CutoutCache(cache_dir) if cache_dir is not None else CutoutCache(Path("cut_cache"))
    cutout, cache_key = cache.get_or_create(source_path, _remove_background)
    return cutout.convert("RGBA"), cache_key


# ---------------------------------------------------------------------------
# Closed contour strokes and the random-access pen
# ---------------------------------------------------------------------------


def closed_points(points: np.ndarray) -> np.ndarray:
    """Return contour vertices with an explicit final-to-first segment."""

    pts = np.asarray(points, dtype=np.float32).reshape(-1, 2)
    if len(pts) < 2:
        return pts
    if np.array_equal(pts[0], pts[-1]):
        return pts
    return np.concatenate((pts, pts[:1]), axis=0)


def contour_length(points: np.ndarray, *, closed: bool = True) -> float:
    pts = np.asarray(points, dtype=np.float32).reshape(-1, 2)
    if len(pts) < 2:
        return 0.0
    path = closed_points(pts) if closed else pts
    delta = np.diff(path, axis=0)
    return float(np.hypot(delta[:, 0], delta[:, 1]).sum(dtype=np.float64))


@dataclass(frozen=True, slots=True)
class Stroke:
    """One closed contour and its plotting weight."""

    points: np.ndarray
    length: float
    weight: float = 1.0
    closed: bool = True

    @classmethod
    def from_points(
        cls,
        points: np.ndarray,
        weight: float = 1.0,
        *,
        closed: bool = True,
    ) -> "Stroke":
        pts = np.asarray(points, dtype=np.float32).reshape(-1, 2).copy()
        if len(pts) > 1 and closed and np.array_equal(pts[0], pts[-1]):
            pts = pts[:-1]
        return cls(
            points=_readonly(pts),
            length=contour_length(pts, closed=closed),
            weight=float(weight),
            closed=bool(closed),
        )


def line_art(
    rgb: Image.Image,
    mask: Image.Image,
    levels: int = 5,
    *,
    width: int = W,
    height: int = H,
) -> tuple[tuple[Stroke, ...], np.ndarray, np.ndarray]:
    """Contour strokes over a smoothed, contrast-lifted greyscale."""

    if rgb.size != (width, height) or mask.size != (width, height):
        raise ValueError("rgb and mask must match the requested canvas size")

    gray = np.asarray(rgb.convert("L"), dtype=np.float32) / 255.0
    silhouette_u8 = (np.asarray(mask, dtype=np.float32) / 255.0 > 0.5).astype(np.uint8)
    silhouette = silhouette_u8.astype(np.float32)

    clean = cv2.medianBlur((gray * 255).astype(np.uint8), 3)
    smooth = cv2.bilateralFilter(clean, 9, 55, 9)
    smooth = cv2.GaussianBlur(smooth.astype(np.float32) / 255.0, (0, 0), 2.8)
    tile_size = (max(1, min(8, width)), max(1, min(8, height)))
    lift = cv2.createCLAHE(2.0, tile_size).apply(
        np.clip(smooth * 255, 0, 255).astype(np.uint8)
    ).astype(np.float32) / 255.0

    # Fine hatch arrives with the colour, like shading on the drawing.
    shade = np.abs(
        cv2.GaussianBlur(lift, (0, 0), 0.9)
        - cv2.GaussianBlur(lift, (0, 0), 2.0)
    )
    shade = np.clip(shade * 16.0, 0.0, 1.0) * silhouette

    groups: list[list[np.ndarray]] = []
    contours, _ = cv2.findContours(
        silhouette_u8 * 255, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE
    )
    groups.append(
        [contour.reshape(-1, 2).astype(np.float32) for contour in contours if len(contour) > 2]
    )

    for level in range(1, levels):
        band = (((lift >= level / levels) & (silhouette_u8 > 0)) * 255).astype(np.uint8)
        band = cv2.morphologyEx(band, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        contours, _ = cv2.findContours(band, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        keep = [
            contour.reshape(-1, 2).astype(np.float32)
            for contour in contours
            if contour_length(contour.reshape(-1, 2), closed=True) > 40.0
        ]
        if keep:
            groups.append(keep)

    strokes: list[Stroke] = []
    for group_index, group in enumerate(groups):
        weight = 1.0 if group_index == 0 else 0.85
        for points in group:
            if len(points) < 2:
                continue
            stroke = Stroke.from_points(points, weight, closed=True)
            if stroke.length > 0.0:
                strokes.append(stroke)
    return tuple(strokes), silhouette, shade.astype(np.float32)


def rasterize(
    strokes: Iterable[Stroke],
    *,
    width: int = W,
    height: int = H,
) -> np.ndarray:
    """Rasterize every complete contour, including each closing segment."""

    canvas = np.zeros((height, width), dtype=np.uint8)
    for stroke in strokes:
        points = stroke.points
        if len(points) < 2:
            continue
        polygon = np.round(points).astype(np.int32).reshape(-1, 1, 2)
        # Let OpenCV add the closing edge once; pre-appending the first vertex
        # while also passing isClosed=True would double-rasterize that edge.
        cv2.polylines(canvas, [polygon], bool(stroke.closed), 255, 1, lineType=cv2.LINE_AA)
    line = canvas.astype(np.float32) / 255.0
    return cv2.GaussianBlur(line, (0, 0), 0.7).astype(np.float32)


@dataclass(frozen=True, slots=True)
class _TimedStroke:
    stroke: Stroke
    vertices: np.ndarray
    cumulative: np.ndarray
    start: float
    end: float


def _partial_points(
    points: np.ndarray,
    length: float,
    fraction: float,
    *,
    closed: bool = True,
) -> tuple[list[tuple[float, float]], tuple[float, float]]:
    """Plot a prefix by arc length, including the closing segment when present."""

    pts = np.asarray(points, dtype=np.float32).reshape(-1, 2)
    if len(pts) == 0:
        return [], (0.0, 0.0)
    if len(pts) == 1:
        point = (float(pts[0, 0]), float(pts[0, 1]))
        return [point], point

    path = closed_points(pts) if closed else pts
    delta = np.diff(path, axis=0)
    segment_lengths = np.hypot(delta[:, 0], delta[:, 1]).astype(np.float64)
    cumulative = np.concatenate(([0.0], np.cumsum(segment_lengths, dtype=np.float64)))
    actual_length = float(cumulative[-1])
    target = min(max(float(fraction), 0.0), 1.0) * (actual_length if actual_length > 0 else length)
    if target <= 0.0:
        point = (float(path[0, 0]), float(path[0, 1]))
        return [point], point

    segment_index = min(int(np.searchsorted(cumulative, target, side="right")) - 1, len(delta) - 1)
    segment_index = max(segment_index, 0)
    previous = float(cumulative[segment_index])
    segment = float(segment_lengths[segment_index])
    amount = 0.0 if segment <= 1e-12 else (target - previous) / segment
    tip = path[segment_index] + (path[segment_index + 1] - path[segment_index]) * amount
    out = [(float(point[0]), float(point[1])) for point in path[: segment_index + 1]]
    out.append((float(tip[0]), float(tip[1])))
    return out, out[-1]


class Pen:
    """Random-access stroke plotter with an output-neutral forward cache.

    Forward rendering extends one high-resolution completed-stroke layer.  A
    backward/random seek rebuilds that layer once, then forward rendering is
    incremental again.  The final downsampled layer is cached and returned
    directly during fill and shimmer.
    """

    def __init__(
        self,
        strokes: Iterable[Stroke],
        focus: Sequence[float],
        *,
        timeline: Timeline = TIMELINE,
        width: int = W,
        height: int = H,
        supersample: int = SS,
    ) -> None:
        self.width = int(width)
        self.height = int(height)
        self.supersample = int(supersample)
        self.timeline = timeline
        fx, fy = float(focus[0]) * self.width, float(focus[1]) * self.height

        ordered: list[tuple[float, int, Stroke]] = []
        for index, stroke in enumerate(strokes):
            centre = stroke.points.mean(axis=0)
            distance = float(np.hypot(centre[0] - fx, centre[1] - fy))
            ordered.append((distance, index, stroke))
        ordered.sort(key=lambda item: (item[0], item[1]))

        total_length = sum(item[2].length for item in ordered)
        timed: list[_TimedStroke] = []
        accumulated = 0.0
        for _, _, stroke in ordered:
            schedule_length = stroke.length if total_length > 0.0 else 1.0
            start = timeline.trace_start + timeline.trace_duration * accumulated / (
                total_length if total_length > 0.0 else max(1, len(ordered))
            )
            accumulated += schedule_length
            end = timeline.trace_start + timeline.trace_duration * accumulated / (
                total_length if total_length > 0.0 else max(1, len(ordered))
            )
            vertices = closed_points(stroke.points) if stroke.closed else stroke.points.copy()
            if len(vertices) > 1:
                delta = np.diff(vertices, axis=0)
                segment_lengths = np.hypot(delta[:, 0], delta[:, 1]).astype(np.float64)
                cumulative = np.concatenate(([0.0], np.cumsum(segment_lengths, dtype=np.float64)))
            else:
                cumulative = np.zeros(1, dtype=np.float64)
            timed.append(
                _TimedStroke(
                    stroke=stroke,
                    vertices=_readonly(vertices),
                    cumulative=_readonly(cumulative),
                    start=float(start),
                    end=float(end),
                )
            )

        self.strokes = tuple(timed)
        self.ends = np.asarray([stroke.end for stroke in timed], dtype=np.float64)
        self._image = Image.new("L", (self.width * self.supersample, self.height * self.supersample), 0)
        self._draw = ImageDraw.Draw(self._image)
        self._done = 0
        self._final_layer: np.ndarray | None = None
        self._lock = threading.RLock()

    @property
    def completed_count(self) -> int:
        return self._done

    @property
    def cached_final_layer(self) -> np.ndarray | None:
        return self._final_layer

    def _scaled_points(self, points: np.ndarray) -> list[tuple[float, float]]:
        return [
            (float(point[0]) * self.supersample, float(point[1]) * self.supersample)
            for point in points
        ]

    def _stroke_width(self, stroke: Stroke) -> int:
        return 3 if stroke.weight > 0.9 else 2

    def _draw_complete(self, timed: _TimedStroke) -> None:
        if len(timed.vertices) < 2:
            return
        points = self._scaled_points(timed.vertices)
        if timed.stroke.closed and points[0] != points[-1]:
            points.append(points[0])
        self._draw.line(points, fill=255, width=self._stroke_width(timed.stroke))

    def _draw_range(self, start: int, end: int) -> None:
        for index in range(start, end):
            self._draw_complete(self.strokes[index])

    def _rebuild_completed(self, count: int) -> None:
        self._image = Image.new(
            "L", (self.width * self.supersample, self.height * self.supersample), 0
        )
        self._draw = ImageDraw.Draw(self._image)
        self._done = 0
        self._draw_range(0, count)
        self._done = count

    def _downsample(self, image: Image.Image) -> np.ndarray:
        small = image.resize((self.width, self.height), Image.Resampling.LANCZOS)
        return _readonly(np.asarray(small, dtype=np.float32) / 255.0)

    @staticmethod
    def _partial(
        points: np.ndarray,
        length: float,
        fraction: float,
        *,
        closed: bool = True,
    ) -> tuple[list[tuple[float, float]], tuple[float, float]]:
        return _partial_points(points, length, fraction, closed=closed)

    def layer(self, tt: float) -> tuple[np.ndarray, tuple[float, float] | None]:
        """Return the pen layer at authored/stretched time ``tt``."""

        tt = float(tt)
        if not math.isfinite(tt):
            raise ValueError("pen time must be finite")
        with self._lock:
            completed = int(np.searchsorted(self.ends, tt, side="right"))
            if completed == len(self.strokes):
                if completed > self._done:
                    if self._done == 0:
                        self._rebuild_completed(completed)
                    else:
                        self._draw_range(self._done, completed)
                        self._done = completed
                if self._final_layer is None:
                    self._final_layer = self._downsample(self._image)
                return self._final_layer, None

            if completed < self._done:
                self._rebuild_completed(completed)
            elif completed > self._done:
                self._draw_range(self._done, completed)
                self._done = completed

            frame = self._image.copy()
            tip = None
            if completed < len(self.strokes):
                timed = self.strokes[completed]
                if tt > timed.start:
                    fraction = min(1.0, (tt - timed.start) / max(1e-6, timed.end - timed.start))
                    part, tip = self._partial(
                        timed.vertices, timed.stroke.length, fraction, closed=timed.stroke.closed
                    )
                    if len(part) > 1:
                        scaled = [(x * self.supersample, y * self.supersample) for x, y in part]
                        ImageDraw.Draw(frame).line(scaled, fill=255, width=2)
            return self._downsample(frame), tip


# ---------------------------------------------------------------------------
# Static palette and resolved render context
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PaletteData:
    color: np.ndarray
    radial: np.ndarray
    x: np.ndarray
    y: np.ndarray
    radial_extent: float
    front_max: float


@dataclass(frozen=True, slots=True)
class QuoteWord:
    text: str
    x: float
    y: float
    width: float
    color: tuple[int, int, int]
    start: float


@dataclass(frozen=True, slots=True)
class RenderContext:
    width: int
    height: int
    fps: int
    seconds: float
    frame_count: int
    seed: int
    focus: tuple[float, float]
    bg: str
    margin: float
    safe_area: bool
    placement: Mapping[str, object]
    levels: int
    crf: int
    quote: tuple[str, ...]
    render_kind: str
    is_full: bool
    timeline: Timeline
    palette: PaletteData
    pen: Pen
    line_glow: np.ndarray
    wide_glow: np.ndarray
    shade: np.ndarray
    halo: np.ndarray
    silhouette: np.ndarray
    rim_mask: np.ndarray
    vignette: np.ndarray
    noise_bank: tuple[np.ndarray, ...]
    face: np.ndarray
    band_coordinate: np.ndarray
    ivory: np.ndarray
    rim_tint: np.ndarray
    face_tint: np.ndarray
    tip_tint: np.ndarray
    shimmer_tint: np.ndarray
    quote_font: object | None
    font_descriptor: Mapping[str, object] | None
    quote_words: tuple[QuoteWord, ...]
    look: object | None = None
    overlay: object | None = None


def build_palette(
    focus: Sequence[float],
    mask: Image.Image | np.ndarray,
    *,
    width: int = W,
    height: int = H,
) -> PaletteData:
    """Build colour/radial arrays and a front maximum covering the whole mask."""

    if len(focus) != 2:
        raise ValueError("focus must contain exactly two coordinates")
    fx, fy = float(focus[0]), float(focus[1])
    if not (math.isfinite(fx) and math.isfinite(fy) and 0.0 <= fx <= 1.0 and 0.0 <= fy <= 1.0):
        raise ValueError("focus coordinates must be finite and in [0, 1]")

    x = np.arange(width, dtype=np.float32)[None, :]
    y = np.arange(height, dtype=np.float32)[:, None]
    yy = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
    gradient = np.clip(yy * 1.08 - 0.06 + (xx - 0.5) * 0.10, 0.0, 1.0)

    stops = np.asarray(PALETTE_STOPS, dtype=np.float32) / 255.0
    position = gradient * (len(stops) - 1)
    index = np.clip(position.astype(np.int32), 0, len(stops) - 2)
    fraction = (position - index)[..., None]
    color = (stops[index] * (1.0 - fraction) + stops[index + 1] * fraction) * 255.0

    radial = np.sqrt(
        ((x - fx * width) / (width * 0.55)) ** 2
        + ((y - fy * height) / (height * 0.55)) ** 2
    ).astype(np.float32)

    mask_array = np.asarray(mask)
    active = mask_array > 0
    if np.any(active):
        radial_extent = float(radial[active].max())
    else:
        # Keep a well-defined rim for an empty/degenerate subject.
        radial_extent = float(
            max(
                float(radial[0, 0]),
                float(radial[0, -1]),
                float(radial[-1, 0]),
                float(radial[-1, -1]),
            )
        )
    # At k=1 the farthest masked pixel has
    # (front_max - radial * RADIAL_FRONT_SCALE) == softness, hence fill == 1.
    # nextafter protects that boundary from float32 rounding.
    front_max = float(
        np.nextafter(
            np.float32(radial_extent * RADIAL_FRONT_SCALE + FRONT_SOFTNESS),
            np.float32(np.inf),
        )
    )

    return PaletteData(
        color=_readonly(color.astype(np.float32, copy=False)),
        radial=_readonly(radial),
        x=_readonly(x),
        y=_readonly(y),
        radial_extent=radial_extent,
        front_max=front_max,
    )


def reveal_front(
    tt: float,
    palette: PaletteData,
    timeline: Timeline = TIMELINE,
) -> tuple[np.ndarray, float, float]:
    """Return the colour fill, current front, and normalized fill progress."""

    progress = smoothstep((tt - timeline.fill_start) / timeline.fill_duration)
    front = progress * palette.front_max
    fill = np.clip(
        (front - palette.radial * RADIAL_FRONT_SCALE) / FRONT_SOFTNESS,
        0.0,
        1.0,
    ).astype(np.float32)
    fill *= smoothstep((tt - timeline.fill_start) / 0.45)
    return fill, front, progress


def build_vignette(width: int, height: int) -> np.ndarray:
    gx = (np.arange(width, dtype=np.float32) - width / 2.0) / max(width / 2.0, 1.0)
    gy = (np.arange(height, dtype=np.float32) - height / 2.0) / max(height / 2.0, 1.0)
    radius = np.sqrt(gx[None, :] ** 2 + gy[:, None] ** 2)
    y = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    sink = np.clip((0.94 - y) / 0.24, 0.0, 1.0)
    sink = 0.10 + 0.90 * (sink * sink * (3.0 - 2.0 * sink))
    vignette = np.clip(1.03 - 0.30 * radius**2, 0.42, 1.0)[..., None] * sink[..., None]
    return _readonly(vignette.astype(np.float32))


def build_noise_bank(
    seed: int,
    width: int = W,
    height: int = H,
    count: int = NOISE_BANK_SIZE,
) -> tuple[np.ndarray, ...]:
    """Generate the complete deterministic grain bank once per render."""

    rng = np.random.default_rng(seed)
    bank = tuple(
        _readonly((rng.standard_normal((height, width), dtype=np.float32) * 1.5).astype(np.int8))
        for _ in range(count)
    )
    return bank


def build_quote_words(
    lines: Sequence[str],
    font: object,
    width: int,
    timeline: Timeline = TIMELINE,
) -> tuple[QuoteWord, ...]:
    words: list[QuoteWord] = []
    all_words = [word for line in lines for word in line.split()]
    total = max(1, len(all_words))
    word_index = 0
    space = float(font.getlength(" ")) * 0.9  # type: ignore[attr-defined]
    stops = [tuple(channel / 255.0 for channel in stop) for stop in PALETTE_STOPS]
    for line_index, line in enumerate(lines):
        line_words = line.split()
        widths = [float(font.getlength(word)) for word in line_words]  # type: ignore[attr-defined]
        text_width = sum(widths) + space * max(0, len(line_words) - 1)
        x = (width - text_width) / 2.0
        y = 118.0 + line_index * int(SERIF_SIZE * 1.30)
        for word, word_width in zip(line_words, widths):
            color = lerp_stops(stops, word_index / max(1, total - 1))
            words.append(
                QuoteWord(
                    text=word,
                    x=x,
                    y=y,
                    width=word_width,
                    color=color,
                    start=timeline.quote_start + word_index * timeline.quote_step,
                )
            )
            x += word_width + space
            word_index += 1
    return tuple(words)


def build_context(
    rgb: Image.Image,
    mask: Image.Image,
    *,
    seconds: float = 7.0,
    frame_count: int | None = None,
    levels: int = 5,
    focus: Sequence[float] = (0.5, 0.40),
    seed: int = 7,
    bg: str = "key",
    margin: float = 0.12,
    safe_area: bool = True,
    placement: Mapping[str, object] | None = None,
    crf: int = 18,
    quote: Sequence[str] = (),
    render_kind: str = "full",
    is_full: bool = True,
    fps: int = FPS,
    width: int = W,
    height: int = H,
    timeline: Timeline = TIMELINE,
    overlay=None,
    look=None,
) -> RenderContext:
    """Resolve every static array, descriptor, timing value, and setting."""

    resolved_focus = (float(focus[0]), float(focus[1]))
    resolved_quote = tuple(line.strip() for line in quote if line.strip())
    resolved_frames = frame_count if frame_count is not None else max(1, round(seconds * fps))
    strokes, silhouette, shade = line_art(rgb, mask, levels, width=width, height=height)
    line = rasterize(strokes, width=width, height=height)
    line_glow = cv2.GaussianBlur(line, (0, 0), 6).astype(np.float32)
    wide_glow = cv2.GaussianBlur(line, (0, 0), 22).astype(np.float32)
    soft_shade = cv2.GaussianBlur(shade, (0, 0), 0.6).astype(np.float32)
    halo = cv2.GaussianBlur(silhouette, (0, 0), 55).astype(np.float32)
    soft_silhouette = cv2.GaussianBlur(silhouette, (0, 0), 3).astype(np.float32)
    rim_mask = np.clip(silhouette + halo * 0.35, 0.0, 1.0).astype(np.float32)

    palette = build_palette(resolved_focus, mask, width=width, height=height)
    face = np.exp(
        -(
            ((palette.x - resolved_focus[0] * width) / (width * 0.16)) ** 2
            + ((palette.y - resolved_focus[1] * height) / (height * 0.12)) ** 2
        )
    ).astype(np.float32)
    band_coordinate = (
        palette.x / width * 0.72 + palette.y / height * 0.28
    ).astype(np.float32)

    quote_font = load_font(FONT_NAMES, SERIF_SIZE) if resolved_quote else None
    font_info = font_descriptor(quote_font) if quote_font is not None else None
    resolved_font_descriptor = dict(font_info) if font_info is not None else None
    quote_words = (
        build_quote_words(resolved_quote, quote_font, width, timeline)
        if quote_font is not None
        else ()
    )

    return RenderContext(
        width=width,
        height=height,
        fps=int(fps),
        seconds=float(seconds),
        frame_count=int(resolved_frames),
        seed=int(seed),
        focus=resolved_focus,
        bg=bg,
        margin=float(margin),
        safe_area=bool(safe_area),
        placement=dict(placement or {}),
        levels=int(levels),
        crf=int(crf),
        quote=resolved_quote,
        render_kind=render_kind,
        is_full=bool(is_full),
        timeline=timeline,
        palette=palette,
        pen=Pen(strokes, resolved_focus, timeline=timeline, width=width, height=height),
        line_glow=_readonly(line_glow),
        wide_glow=_readonly(wide_glow),
        shade=_readonly(soft_shade),
        halo=_readonly(halo),
        silhouette=_readonly(soft_silhouette),
        rim_mask=_readonly(rim_mask),
        vignette=build_vignette(width, height),
        noise_bank=build_noise_bank(seed, width, height),
        face=_readonly(face),
        band_coordinate=_readonly(band_coordinate),
        ivory=_readonly(np.asarray(IVORY, dtype=np.float32)),
        rim_tint=_readonly(np.asarray(RIM_TINT, dtype=np.float32)),
        face_tint=_readonly(np.asarray(FACE_TINT, dtype=np.float32)),
        tip_tint=_readonly(np.asarray(TIP_TINT, dtype=np.float32)),
        shimmer_tint=_readonly(np.asarray(SHIMMER_TINT, dtype=np.float32)),
        quote_font=quote_font,
        font_descriptor=resolved_font_descriptor,
        quote_words=quote_words,
        look=look,
        overlay=overlay_mod.build_overlay_assets(
            overlay,
            **frame_mod.typography_style(
                getattr(look, "typography", "default") if look is not None else "default"
            ),
        ),
    )


# ---------------------------------------------------------------------------
# Quote and frame composition
# ---------------------------------------------------------------------------


def render_quote(tt: float, ctx: RenderContext) -> Image.Image:
    layer = Image.new("RGBA", (ctx.width, min(360, ctx.height)), (0, 0, 0, 0))
    if ctx.quote_font is None:
        return layer
    for word in ctx.quote_words:
        alpha = smoothstep((tt - word.start) / ctx.timeline.quote_fade)
        if alpha <= 0.01:
            continue
        temporary = Image.new(
            "RGBA", (int(word.width) + 14, int(SERIF_SIZE * 1.9)), (0, 0, 0, 0)
        )
        ImageDraw.Draw(temporary).text(
            (7, 2),
            word.text,
            font=ctx.quote_font,
            fill=word.color + (int(255 * alpha),),
        )
        layer.alpha_composite(
            temporary,
            (int(word.x) - 7, int(word.y - 2 + (1.0 - alpha) * 14)),
        )
    return layer


def composite_quote(canvas: np.ndarray, layer: Image.Image) -> None:
    glow = layer.filter(ImageFilter.GaussianBlur(10))
    glow.putalpha(glow.getchannel("A").point(lambda value: int(value * 0.55)))
    height = min(canvas.shape[0], layer.height)
    for source, additive in ((glow, True), (layer, False)):
        pixels = np.asarray(source, dtype=np.float32)[:height]
        rgb, alpha = pixels[..., :3], pixels[..., 3:4] / 255.0
        region = canvas[:height]
        if additive:
            region += rgb * alpha * 0.65
        else:
            region *= 1.0 - alpha
            region += rgb * alpha


def render_frame(frame_index: int, ctx: RenderContext) -> np.ndarray:
    """Render one frame solely from its index and the resolved context.

    Pen caches affect only work performed, never pixels, so backward seeks and
    repeated frame indices are deterministic.
    """

    if not isinstance(frame_index, (int, np.integer)) or int(frame_index) < 0:
        raise ValueError("frame_index must be a nonnegative integer")
    frame_index = int(frame_index)
    tt = (frame_index / ctx.fps) * (ctx.timeline.authored_seconds / ctx.seconds)

    drawn, tip = ctx.pen.layer(tt)
    fade_in = smoothstep(tt / ctx.timeline.intro_duration)

    ink = drawn[..., None] * ctx.ivory * 0.92 * 255.0
    glow = ctx.line_glow[..., None] * drawn[..., None] * ctx.ivory * 255.0
    canvas = (ink * 0.95 + glow * 0.45) * fade_in

    fill, front, fill_progress = reveal_front(tt, ctx.palette, ctx.timeline)
    coloured = ctx.palette.color * drawn[..., None] * 1.10
    canvas = canvas * (1.0 - fill[..., None]) + coloured * fill[..., None]
    canvas += (ctx.line_glow * fill)[..., None] * ctx.palette.color * 0.62
    canvas += (ctx.wide_glow * fill)[..., None] * ctx.palette.color * 0.16
    canvas += (ctx.shade * fill * 0.36)[..., None] * ctx.palette.color
    canvas += (ctx.halo * fill * 0.10)[..., None] * ctx.palette.color
    canvas += (ctx.silhouette * fill * 0.12)[..., None] * ctx.palette.color

    rim = np.exp(
        -((ctx.palette.radial * RADIAL_FRONT_SCALE - front) / RIM_SOFTNESS) ** 2
    )
    rim *= (1.0 - fill_progress) * (tt > ctx.timeline.fill_start) * ctx.rim_mask
    canvas += (rim * 52.0)[..., None] * ctx.rim_tint

    if tip is not None:
        x, y = tip
        radius = np.sqrt((ctx.palette.x - x) ** 2 + (ctx.palette.y - y) ** 2)
        canvas += (np.exp(-(radius / 6.0) ** 2) * 210.0)[..., None] * ctx.ivory
        canvas += (np.exp(-(radius / 40.0) ** 2) * 34.0)[..., None] * ctx.tip_tint

    beat = (
        0.5
        + 0.5
        * np.cos(
            2.0
            * np.pi
            * ctx.timeline.face_cycles
            * tt
            / ctx.timeline.authored_seconds
        )
    ) ** 3
    alive = smoothstep((tt - ctx.timeline.fill_start) / 1.8)
    canvas += (
        (ctx.face * fill)[..., None]
        * (alive * (6.0 + 26.0 * beat))
        * ctx.face_tint
    )

    shimmer = (tt - ctx.timeline.shimmer_start) / ctx.timeline.shimmer_duration
    if 0.0 < shimmer < 1.0:
        band_position = -0.15 + shimmer * 1.35
        band = np.exp(-((ctx.band_coordinate - band_position) ** 2) / 0.0045)
        canvas += (
            (band * np.sin(np.pi * shimmer) * 40.0)[..., None] * ctx.shimmer_tint
        )

    canvas *= ctx.vignette
    if ctx.quote:
        composite_quote(canvas, render_quote(tt, ctx))

    noise_index = int(tt * ctx.fps) % len(ctx.noise_bank)
    canvas += ctx.noise_bank[noise_index][..., None]
    return np.clip(canvas, 0.0, 255.0).astype(np.uint8)


# ---------------------------------------------------------------------------
# CLI resolution, transactional output, and sidecar
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ResolvedOptions:
    image: Path
    output: Path
    preview: Path | None
    seconds: float
    frames: int
    margin: float
    focus: tuple[float, float]
    levels: int
    crf: int
    seed: int
    bg: str
    safe_area: bool
    quote: tuple[str, ...]
    resolution: Mapping[str, object]
    still: float | None = None
    sheet: bool = False
    preset_source: Mapping[str, object] | None = None
    draft: bool = False
    workers: int = 0


def parse_focus(value: str | Sequence[float]) -> tuple[float, float]:
    if isinstance(value, str):
        parts = value.split(",")
    else:
        parts = list(value)
    if len(parts) != 2:
        raise StudioError("--focus must contain exactly two coordinates: fx,fy")
    try:
        focus = (float(parts[0]), float(parts[1]))
    except (TypeError, ValueError) as exc:
        raise StudioError("--focus must contain two finite numbers: fx,fy") from exc
    if not all(math.isfinite(coordinate) and 0.0 <= coordinate <= 1.0 for coordinate in focus):
        raise StudioError("--focus coordinates must be finite and in [0, 1]")
    return focus


def _validate_render_paths(
    image: Path,
    output: Path,
    preview: Path | None,
) -> None:
    """Cheap filesystem checks performed before ffmpeg or source decoding."""

    try:
        if not image.is_file():
            raise StudioError(f"image not found: {image.name or 'source'}")
        if output.is_dir():
            raise StudioError(f"output path is a directory: {output.name or 'output'}")
        if preview is not None and preview.exists() and not preview.is_dir():
            raise StudioError(
                f"preview path is not a directory: {preview.name or 'preview'}"
            )
    except OSError as exc:
        raise StudioError(f"cannot inspect render paths: {exc}") from exc


def resolve_options(args: argparse.Namespace) -> ResolvedOptions:
    """Validate every CLI value before ffmpeg, image loading, or cache work."""

    focus = parse_focus(args.focus)
    still = args.still
    sheet = bool(args.sheet)
    if still is not None:
        if isinstance(still, bool) or not math.isfinite(float(still)) or float(still) < 0.0:
            raise StudioError("--still must be a finite number of seconds >= 0")
        still = float(still)
    if still is not None and sheet:
        raise StudioError("--still and --sheet are mutually exclusive")
    png_mode = still is not None or sheet
    if png_mode and args.preview:
        raise StudioError("--preview cannot be combined with --still or --sheet")
    if png_mode and getattr(args, "draft", False):
        raise StudioError("--draft is video-only")
    if args.out:
        output = Path(args.out)
    elif still is not None:
        output = Path("out/reveal_still.png")
    elif sheet:
        output = Path("out/reveal_sheet.png")
    else:
        output = Path("out/reveal_reel.mp4")
    validate_render_args(
        seconds=args.seconds,
        frames=args.frames,
        margin=args.margin,
        focus=focus,
        levels=args.levels,
        crf=args.crf,
        output=output,
        output_suffix=".png" if png_mode else ".mp4",
    )
    raw_seed = args.seed
    if isinstance(raw_seed, bool):
        raise StudioError("--seed must be a nonnegative integer")
    if isinstance(raw_seed, int):
        seed = raw_seed
    elif isinstance(raw_seed, str):
        try:
            seed = int(raw_seed, 10)
        except ValueError as exc:
            raise StudioError("--seed must be a nonnegative integer") from exc
    else:
        raise StudioError("--seed must be a nonnegative integer")
    if seed < 0:
        raise StudioError("--seed must be a nonnegative integer")
    if args.bg not in ("auto", "key"):
        raise StudioError("--bg must be auto or key")
    if args.safe_area not in ("on", "off"):
        raise StudioError("--safe-area must be on or off")

    image = Path(args.image)
    preview = Path(args.preview) if args.preview else None
    _validate_render_paths(image, output, preview)
    output = unique_output_path(
        output,
        overwrite=bool(getattr(args, "overwrite", False)),
        caption=bool(args.caption),
    )
    resolution = dict(resolve_frame_count(args.seconds, args.frames))
    quote = tuple(line.strip() for line in args.quote.split("|") if line.strip())
    return ResolvedOptions(
        image=image,
        output=output,
        preview=preview,
        seconds=float(args.seconds),
        frames=int(args.frames),
        margin=float(args.margin),
        focus=focus,
        levels=int(args.levels),
        crf=int(args.crf),
        seed=seed,
        bg=args.bg,
        safe_area=args.safe_area == "on",
        quote=quote,
        resolution=resolution,
        still=still,
        sheet=sheet,
        preset_source=getattr(args, "preset_source", None),
        draft=bool(getattr(args, "draft", False)),
        workers=int(getattr(args, "workers", 0) or 0),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Render an explicit one-shot contour reveal (trace, colour fill, shimmer); "
            "custom seconds stretch the authored 7 s arc. There is no loop or outro."
        )
    )
    parser.add_argument("image")
    parser.add_argument("-o", "--out", default=None,
                        help="output .mp4, or .png with --still/--sheet")
    parser.add_argument("--preset", default=None,
                        help="render preset name from presets/ or a JSON file")
    parser.add_argument("--still", type=float, default=None,
                        help="write one PNG frame at SECONDS instead of a video")
    parser.add_argument("--sheet", action="store_true",
                        help="write a three-up PNG contact sheet instead of a video")
    parser.add_argument("--seconds", type=float, default=7.0, help="one-shot duration (default: 7)")
    parser.add_argument(
        "--frames",
        type=int,
        default=0,
        help="preview frame count; 0 = full resolved one-shot duration",
    )
    parser.add_argument("--preview", default="", help="write PNG previews here")
    parser.add_argument(
        "--workers",
        type=int,
        default=0,
        help="frame render threads: 0 = pick automatically, 1 = serial",
    )
    parser.add_argument("--bg", choices=["auto", "key"], default="auto")
    parser.add_argument("--margin", type=float, default=0.12, help="black air around the subject")
    parser.add_argument("--levels", type=int, default=5, help="tonal contour levels")
    parser.add_argument("--focus", default="0.5,0.40", help="where the reveal starts fx,fy")
    parser.add_argument("--quote", default="", help="optional line; '|' splits lines (off by default)")
    parser.add_argument("--mantra", default="", help="Devanagari/mantra lines, '|' splits")
    parser.add_argument("--title", default="", help="title text over the opening")
    parser.add_argument("--end-card", default="", help="end-card title over the last second")
    parser.add_argument("--hud", default="", help="optional HUD/code strip text")
    parser.add_argument("--guides", action="store_true", help="draw Instagram safe-area guides")
    parser.add_argument("--caption", default="", help="write a caption block beside the MP4")
    parser.add_argument("--overwrite", action="store_true",
                        help="replace an existing output, sidecar, and caption")
    parser.add_argument("--draft", action="store_true",
                        help="render a 360x640 draft preview instead of 1080x1920")
    parser.add_argument("--crf", type=int, default=18, help="H.264 CRF, 0..51")
    parser.add_argument(
        "--seed",
        default=7,
        help="nonnegative integer grain seed (default: 7)",
    )
    safe_area_help = (
        "fit inside the asymmetric content rectangle "
        f"(top {SAFE_TOP * 100:.0f}%, bottom {(1.0 - SAFE_BOTTOM) * 100:.0f}%); default: on"
    ).replace("%", "%%")
    parser.add_argument(
        "--safe-area",
        choices=("on", "off"),
        default="on",
        help=safe_area_help,
    )
    look_mod.add_look_arguments(parser)
    return parser


def _source_sidecar(descriptor: Mapping[str, object], path: Path) -> dict[str, object]:
    """Normalize the shared portable descriptor without exposing an absolute path."""

    source = dict(descriptor)
    basename = source.get("basename", source.get("name", path.name))
    sha256 = source.get("sha256")
    if not isinstance(sha256, str) or not sha256:
        raise StudioError("source descriptor did not include a SHA-256 hash")

    oriented_size = source.get("oriented_size")
    if oriented_size is None:
        width = source.get("oriented_width", source.get("width"))
        height = source.get("oriented_height", source.get("height"))
        if width is None or height is None:
            raise StudioError("source descriptor did not include oriented dimensions")
        oriented_size = [int(width), int(height)]
    else:
        oriented_size = [int(oriented_size[0]), int(oriented_size[1])]

    source["basename"] = Path(str(basename)).name or path.name
    source["sha256"] = sha256
    source["width"] = int(oriented_size[0])
    source["height"] = int(oriented_size[1])
    source["oriented_size"] = oriented_size
    # Defensive portability: never carry a path-like field from a descriptor.
    for key in ("path", "absolute_path", "source_path", "name"):
        source.pop(key, None)
    return source


def build_sidecar(
    options: ResolvedOptions,
    ctx: RenderContext,
    source: Mapping[str, object],
    cache_key: str | None,
) -> dict[str, object]:
    resolution = options.resolution
    requested_seconds = float(options.seconds)
    resolved_seconds = float(resolution["resolved_seconds"])
    requested_frames = int(options.frames)
    resolved_frames = int(resolution["frames"])
    is_full = bool(resolution["is_full"])
    render_kind = str(resolution["render_kind"])
    ink_length = float(sum(stroke.stroke.length for stroke in ctx.pen.strokes))
    cache_version = CUTOUT_CACHE_VERSION if cache_key is not None else None
    cache_algorithm_version = cutout_cache_signature() if cache_key is not None else None
    shared_file = getattr(studio_common, "__file__", None)
    if not shared_file:
        raise StudioError("studio_common module path is unavailable")

    return {
        "engine": "reveal_reel.py",
        "style": "line_reveal",
        "version": ENGINE_VERSION,
        "engine_version": ENGINE_VERSION,
        "engine_sha256": file_sha256(Path(__file__)),
        "shared_sha256": file_sha256(Path(shared_file)),
        "timeline_contract": "one_shot",
        "timeline": {
            "contract": "one_shot",
            "authored_seconds": ctx.timeline.authored_seconds,
            "trace_start": ctx.timeline.trace_start,
            "trace_duration": ctx.timeline.trace_duration,
            "fill_start": ctx.timeline.fill_start,
            "fill_duration": ctx.timeline.fill_duration,
            "shimmer_start": ctx.timeline.shimmer_start,
            "shimmer_duration": ctx.timeline.shimmer_duration,
            "outro": False,
        },
        "source": _source_sidecar(source, options.image),
        "requested_seconds": requested_seconds,
        "resolved_seconds": resolved_seconds,
        "seconds": resolved_seconds,
        "requested_frames": requested_frames,
        "resolved_frames": resolved_frames,
        "frames": resolved_frames,
        "render_kind": render_kind,
        "is_full": is_full,
        "seed": ctx.seed,
        "resolved_seed": ctx.seed,
        "seed_use": {
            "grain": "numpy.random.default_rng(seed), precomputed once per render",
        },
        "fps": ctx.fps,
        "width": ctx.width,
        "height": ctx.height,
        "size": [ctx.width, ctx.height],
        "bg": ctx.bg,
        "margin": ctx.margin,
        "safe_area": ctx.safe_area,
        "safe_area_fraction": {"top": SAFE_TOP, "bottom": 1.0 - SAFE_BOTTOM},
        "safe_area_bounds": {
            "top_fraction": SAFE_TOP,
            "bottom_fraction": 1.0 - SAFE_BOTTOM,
            "y0": round(SAFE_TOP * ctx.height),
            "y1": round(SAFE_BOTTOM * ctx.height),
        },
        "placement": dict(ctx.placement),
        "levels": ctx.levels,
        "focus": list(ctx.focus),
        "quote": list(ctx.quote),
        "font": dict(ctx.font_descriptor) if ctx.font_descriptor is not None else None,
        "normalization": {"method": "clahe", "clip_limit": 2.0, "tile_grid": [8, 8]},
        "strokes": len(ctx.pen.strokes),
        "stroke_count": len(ctx.pen.strokes),
        "ink_px": round(ink_length),
        "ink_length_px": ink_length,
        "cache_key": cache_key,
        "cache_version": cache_version,
        "cache_algorithm_version": cache_algorithm_version,
        "crf": ctx.crf,
        "dependencies": dependency_versions(),
        "look": ctx.look.as_dict() if ctx.look is not None else None,
        "print": (
            {
                "mode": ctx.look.print_mode, "paper": list(ctx.look.paper),
                "ink_order": [list(ink) for ink in ctx.look.inks],
                "inks": [list(ink) for ink in ctx.look.inks],
                "screen_period": ctx.look.screen_period,
                "screen_angles": list(ctx.look.screen_angles),
                "misregistration": ctx.look.misregistration,
                "grain": ctx.look.print_grain, "boil": ctx.look.print_boil,
                "edges": ctx.look.print_edges,
                "double_line": ctx.look.print_double_line,
                "gold_leaf": ctx.look.gold_leaf,
                "frame": ctx.look.frame,
                "gold_leaf_seed": (
                    postfx.gold_leaf_seed(ctx.seed)
                    if ctx.look.gold_leaf else None
                ),
                "gold_leaf_seed_derivation": (
                    postfx.GOLD_LEAF_SEED_DERIVATION
                    if ctx.look.gold_leaf else None
                ),
                "thermal": (
                    postfx.thermal_record(
                        ctx.width, ctx.height, ctx.seed,
                        thermal_width=ctx.look.thermal_width,
                        thermal_length=ctx.look.thermal_length,
                        thermal_dither=ctx.look.thermal_dither,
                        thermal_fade=ctx.look.thermal_fade,
                        thermal_stamp=ctx.look.thermal_stamp,
                        boil=ctx.look.print_boil,
                        frame_count=ctx.frame_count,
                        fps=ctx.fps,
                    )
                    if ctx.look.print_mode == "thermal" else None
                ),
            }
            if (ctx.look is not None
                and (ctx.look.print_mode != "off" or ctx.look.print_edges
                     or ctx.look.print_double_line or ctx.look.gold_leaf)) else None
        ),
        "textmode": (
            {
                "mode": ctx.look.textmode,
                "cols": ctx.look.textmode_cols,
                "rows": postfx.textmode_grid(
                    ctx.look.textmode, ctx.look.textmode_cols,
                    ctx.width, ctx.height,
                )[0],
                "palette": postfx.resolve_textmode_palette(
                    ctx.look.textmode, ctx.look.textmode_palette
                ),
                "resolution": [ctx.width, ctx.height],
                "grid": list(postfx.textmode_grid(
                    ctx.look.textmode, ctx.look.textmode_cols,
                    ctx.width, ctx.height,
                )[1:]),
            }
            if ctx.look is not None and ctx.look.textmode != "off" else None
        ),
        "signal": (
            {"mode": ctx.look.signal, "strength": ctx.look.signal_strength}
            if ctx.look is not None and ctx.look.signal != "off" else None
        ),
        "frame": (
            {
                "style": ctx.look.frame, "plate": ctx.look.plate,
                "typography": ctx.look.typography, "cover": ctx.look.cover,
            }
            if ctx.look is not None else None
        ),
        "accent": (
            {
                "name": ctx.look.accent, "seconds": ctx.look.accent_seconds,
                "position": ctx.look.accent_position,
            }
            if ctx.look is not None and ctx.look.accent != "off" else None
        ),
        "overlay": (
            {
                "title": ctx.overlay.config.title,
                "end_card": ctx.overlay.config.end_card,
                "mantra": list(ctx.overlay.config.mantra),
                "hud": ctx.overlay.config.hud,
                "guides": ctx.overlay.config.guides,
                "caption": bool(ctx.overlay.config.caption),
                "caption_path": ctx.overlay.config.caption_path or None,
                "title_font": (
                    overlay_mod.overlay_font_descriptor(ctx.overlay.title_font)
                    if ctx.overlay.title_font is not None else None
                ),
                "mantra_font": (
                    overlay_mod.overlay_font_descriptor(
                        ctx.overlay.mantra_font, devanagari=True
                    )
                    if ctx.overlay.mantra_font is not None else None
                ),
                "hud_font": (
                    overlay_mod.overlay_font_descriptor(ctx.overlay.hud_font)
                    if ctx.overlay.hud_font is not None else None
                ),
            }
            if ctx.overlay is not None else None
        ),
    }


def _compose_frame(ctx: RenderContext, frame_index: int) -> np.ndarray:
    frame = render_frame(frame_index, ctx)
    look = ctx.look
    if look is not None:
        if getattr(look, "plate", "none") != "none":
            frame = frame_mod.apply_plate(frame, look.plate, seed=ctx.seed)
        if (getattr(look, "print_mode", "off") != "off"
                or getattr(look, "print_edges", 0.0)
                or getattr(look, "print_double_line", 0.0)
                or getattr(look, "gold_leaf", 0.0)):
            frame = postfx.apply_print(
                frame, mode=look.print_mode, paper=look.paper, inks=look.inks,
                screen_period=look.screen_period, screen_angles=look.screen_angles,
                misregistration=look.misregistration, grain=look.print_grain,
                boil=look.print_boil, background=look.print_background,
                invert=look.print_invert, edges=look.print_edges,
                double_line=look.print_double_line, gold_leaf=look.gold_leaf,
                thermal_width=look.thermal_width,
                thermal_length=look.thermal_length,
                thermal_dither=look.thermal_dither,
                thermal_fade=look.thermal_fade,
                thermal_stamp=look.thermal_stamp,
                seed=ctx.seed,
                frame_index=frame_index,
                frame_count=ctx.frame_count, fps=ctx.fps,
            )
        if getattr(look, "textmode", "off") != "off":
            frame = postfx.apply_textmode(
                frame, mode=look.textmode, cols=look.textmode_cols,
                palette=look.textmode_palette,
            )
        if getattr(look, "signal", "off") != "off":
            frame = postfx.apply_signal(
                frame, mode=look.signal, strength=look.signal_strength,
                seed=ctx.seed, frame_index=frame_index,
                frame_count=ctx.frame_count, fps=ctx.fps,
            )
        if getattr(look, "accent", "off") != "off":
            if look.accent_position == "ambient":
                progress = frame_index / float(max(1, ctx.frame_count))
                one_shot = False
            else:
                duration = look.accent_seconds or 1.0
                span = max(1, int(round(duration * ctx.fps)))
                if look.accent_position == "outro":
                    start = max(0, ctx.frame_count - span)
                    progress = (frame_index - start) / float(span)
                else:
                    progress = frame_index / float(span)
                progress = min(max(progress, 0.0), 1.0)
                one_shot = True
            frame = motion.apply_accent(
                frame, look.accent, progress=progress, seed=ctx.seed,
                strength=1.0, one_shot=one_shot,
            )
        if getattr(look, "frame", "none") != "none":
            frame = frame_mod.apply_frame(frame, look.frame, seed=ctx.seed)
    if ctx.overlay is not None:
        frame = overlay_mod.compose(
            frame, frame_index, ctx.overlay,
            fps=ctx.fps, frame_count=ctx.frame_count,
        )
    return frame


def _parallel_frames(ctx: RenderContext, workers: int) -> Iterable[np.ndarray]:
    """Yield frames in index order, composing up to ``workers`` at once.

    ``_compose_frame`` is a pure function of (index, context), so the pool only
    changes scheduling; frames stay byte-identical to a serial render.
    """

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
    in_flight = collections.deque()
    try:
        remaining = iter(range(ctx.frame_count))
        for frame_index in remaining:
            in_flight.append(pool.submit(_compose_frame, ctx, frame_index))
            if len(in_flight) >= workers:
                break
        while in_flight:
            frame = in_flight.popleft().result()
            following = next(remaining, None)
            if following is not None:
                in_flight.append(pool.submit(_compose_frame, ctx, following))
            yield frame
    finally:
        # A consumer that stops early must not leave render threads running.
        pool.shutdown(wait=True, cancel_futures=True)


def _frame_iterator(
    ctx: RenderContext,
    preview_dir: Path | None,
    performance: dict | None = None,
    *,
    prefix: str = "",
    draft_size: tuple[int, int] | None = None,
    workers: int = 1,
) -> Iterable[np.ndarray]:
    marks = {
        int(ctx.frame_count * fraction)
        for fraction in (0.05, 0.15, 0.28, 0.40, 0.48, 0.56, 0.66, 0.78, 0.90, 0.99)
    }
    workers = max(1, int(workers or 1))
    frames = (
        _parallel_frames(ctx, workers)
        if workers > 1 and ctx.frame_count > 1
        else (_compose_frame(ctx, index) for index in range(ctx.frame_count))
    )
    started = time.perf_counter()
    # First frame reports immediately, then at most every PROGRESS_SECONDS.
    last_report = started - PROGRESS_SECONDS
    for frame_index, frame in enumerate(frames):
        if draft_size is not None:
            frame = np.asarray(
                Image.fromarray(frame).resize(draft_size, Image.Resampling.LANCZOS)
            )
        if preview_dir is not None and frame_index in marks:
            name = (
                f"frame_{prefix}_{frame_index:04d}.png"
                if prefix else f"frame_{frame_index:04d}.png"
            )
            Image.fromarray(frame).save(preview_dir / name)
        now = time.perf_counter()
        if now - last_report >= PROGRESS_SECONDS or frame_index + 1 == ctx.frame_count:
            print(f"  frame {frame_index}/{ctx.frame_count}", flush=True)
            last_report = now
        yield frame
    if performance is not None:
        elapsed = time.perf_counter() - started
        performance["render_seconds"] = round(elapsed, 3)
        performance["frames_per_second"] = (
            round(ctx.frame_count / elapsed, 3) if elapsed > 0 else None
        )


def _concise_error(exc: BaseException) -> str:
    message = " ".join(str(exc).split()) or exc.__class__.__name__
    return message[:500]


def _still_frame_index(seconds_value, frame_count, fps):
    """Clamp a one-shot still time onto the last frame instead of wrapping."""
    index = int(round(float(seconds_value) * int(fps)))
    return min(max(index, 0), int(frame_count) - 1)


def _write_still_outputs(options: ResolvedOptions, ctx: RenderContext) -> dict:
    """Render the PNG still or three-up sheet and describe it for the sidecar."""
    if options.still is not None:
        index = _still_frame_index(options.still, ctx.frame_count, ctx.fps)
        frame = _compose_frame(ctx, index)
        write_png_atomic(Image.fromarray(frame), options.output)
        return {
            "kind": "still",
            "seconds": float(options.still),
            "frame": index,
            "width": ctx.width,
            "height": ctx.height,
        }

    times = [ctx.seconds * part for part in (0.2, 0.5, 0.8)]
    indices = [_still_frame_index(value, ctx.frame_count, ctx.fps) for value in times]
    sheet = Image.new("RGB", (ctx.width * len(indices), ctx.height))
    for slot, index in enumerate(indices):
        sheet.paste(Image.fromarray(_compose_frame(ctx, index)), (slot * ctx.width, 0))
    write_png_atomic(sheet, options.output)
    return {
        "kind": "contact_sheet",
        "times": times,
        "frames": indices,
        "width": ctx.width * len(indices),
        "height": ctx.height,
    }


def _write_cover(ctx: RenderContext, output: Path, *, overwrite: bool) -> Path | None:
    """Write the requested cover still from the composed reveal timeline."""
    value = str(getattr(ctx.look, "cover", "off") or "off").strip().lower()
    if value in {"", "off", "none", "false"}:
        return None
    if value == "auto":
        indexes = sorted({
            max(0, min(ctx.frame_count - 1, ctx.frame_count // 5)),
            max(0, min(ctx.frame_count - 1, ctx.frame_count // 2)),
            max(0, min(ctx.frame_count - 1, (4 * ctx.frame_count) // 5)),
        })
        candidates = [(index, _compose_frame(ctx, index)) for index in indexes]
        index = frame_mod.choose_cover(candidates)
    else:
        try:
            seconds = float(value)
        except (TypeError, ValueError) as exc:
            raise StudioError("--cover must be auto or a number of seconds") from exc
        if not math.isfinite(seconds) or seconds < 0:
            raise StudioError("--cover must be auto or a nonnegative number of seconds")
        index = _still_frame_index(seconds, ctx.frame_count, ctx.fps)
    target = unique_output_path(
        output.with_name(f"{output.stem}_cover.png"),
        overwrite=overwrite,
    )
    write_png_atomic(Image.fromarray(_compose_frame(ctx, index)), target)
    print(f"wrote {target}")
    return target


def _write_caption(args, output: Path) -> None:
    """Write the optional caption block beside a successful output."""
    if not args.caption:
        return
    text = overlay_mod.caption_block(
        title=args.title, caption=args.caption,
        mantra=args.mantra, source=Path(args.image).name,
    )
    overlay_mod.write_caption(output.with_suffix(".caption.txt"), text)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        preset_source = apply_preset(parser, argv, style="reveal")
        args = parser.parse_args(argv)
        args.preset_source = preset_source
        if args.list_looks:
            print(look_mod.format_look_list())
            return 0
        look = look_mod.look_from_values(vars(args))
        cover = str(look.cover or "off").strip().lower()
        if cover not in {"", "off", "auto"}:
            try:
                cover_seconds = float(cover)
            except ValueError as exc:
                raise StudioError("--cover must be auto or a nonnegative number of seconds") from exc
            if not math.isfinite(cover_seconds) or cover_seconds < 0:
                raise StudioError("--cover must be auto or a nonnegative number of seconds")
        options = resolve_options(args)
        png_mode = options.still is not None or options.sheet
        mode = "still" if options.still is not None else "sheet" if options.sheet else "video"
        preset_label = "-"
        if preset_source:
            preset_label = preset_source.get("preset") or preset_source.get("file") or "-"
        # Preflight before source decoding, cutout work, contour analysis, or directories.
        # PNG stills never touch the encoder, so they do not need ffmpeg.
        ffmpeg = ffprobe = None
        if not png_mode:
            ffmpeg, ffprobe = require_ffmpeg()

        resolution = options.resolution
        frame_count = int(resolution["frames"])
        resolved_seconds = float(resolution["resolved_seconds"])
        is_full = bool(resolution["is_full"])
        render_kind = str(resolution["render_kind"])
        workers = (
            default_frame_workers(frame_count) if options.workers == 0
            else max(1, min(int(options.workers), frame_count))
        )

        print(
            f"config: engine=reveal_reel style=line_reveal mode={mode} "
            f"frames={frame_count} seconds={resolved_seconds:.6f} "
            f"render={render_kind} full={is_full} size={W}x{H} fps={FPS} "
            f"seed={options.seed} bg={options.bg} margin={options.margin:g} "
            f"safe_area={'on' if options.safe_area else 'off'} crf={options.crf} "
            f"levels={options.levels} preset={preset_label}",
            flush=True,
        )

        options.output.parent.mkdir(parents=True, exist_ok=True)
        source_info = source_descriptor(options.image)
        rgba, cache_key = prepare_source(
            options.image,
            options.bg,
            options.output.parent / "cut_cache",
        )
        rgb, mask, placement = fit_subject(
            rgba,
            margin=options.margin,
            safe_area=options.safe_area,
        )
        overlay_cfg = overlay_mod.overlay_config(
            title=args.title,
            end_card=args.end_card,
            mantra=args.mantra,
            hud=args.hud,
            guides=args.guides,
            caption=args.caption,
            caption_path=(
                str(options.output.with_suffix(".caption.txt"))
                if args.caption else ""
            ),
        )
        ctx = build_context(
            rgb,
            mask,
            seconds=resolved_seconds,
            frame_count=frame_count,
            levels=options.levels,
            focus=options.focus,
            seed=options.seed,
            bg=options.bg,
            margin=options.margin,
            safe_area=options.safe_area,
            placement=placement,
            crf=options.crf,
            quote=options.quote,
            render_kind=render_kind,
            is_full=is_full,
            overlay=overlay_cfg,
            look=look,
        )

        warnings = qa.collect_warnings(
            metrics={
                "mean": float(np.asarray(rgb, dtype=np.float32).mean() / 255.0),
                "contrast": float(np.asarray(rgb.convert("L"), dtype=np.float32).std() / 255.0),
                "black_fraction": 0.0,
                "safe_area_brightness": float(np.asarray(rgb, dtype=np.float32).mean() / 255.0),
            },
            font={} if ctx.font_descriptor is None else ctx.font_descriptor,
            placement=ctx.placement,
            preset=preset_source,
        )
        for warning in warnings:
            print(f"warning: {warning}", flush=True)
        print(
            f"  {len(ctx.pen.strokes)} strokes, "
            f"{sum(stroke.stroke.length for stroke in ctx.pen.strokes):,.0f} px of ink"
        )
        print(
            f"  one-shot {render_kind}: {frame_count} frames, "
            f"{resolved_seconds:.3f}s at {ctx.fps} fps, seed {ctx.seed}"
        )
        if not is_full:
            print("  preview only: the complete one-shot arc has not been rendered")

        if options.preview is not None:
            options.preview.mkdir(parents=True, exist_ok=True)

        sidecar = build_sidecar(options, ctx, source_info, cache_key)
        sidecar["preset"] = dict(preset_source) if preset_source else None
        sidecar["warnings"] = warnings
        sidecar["draft"] = bool(options.draft)
        if options.draft:
            sidecar["output_size"] = list(qa.draft_dimensions(ctx.width, ctx.height))
        if png_mode:
            still_started = time.perf_counter()
            still_info = _write_still_outputs(options, ctx)
            still_elapsed = time.perf_counter() - still_started
            sidecar["render_kind"] = (
                "still" if mode == "still" else "contact_sheet"
            )
            sidecar["is_full"] = False
            sidecar["output"] = still_info
            sidecar["performance"] = {
                "render_seconds": round(still_elapsed, 3),
                "frames_per_second": (
                    round(1.0 / still_elapsed, 3) if still_elapsed > 0 else None
                ),
            }
            write_json_atomic(options.output.with_suffix(".json"), sidecar)
            _write_caption(args, options.output)
            print(f"wrote {options.output}")
            return 0

        # Build metadata before encoding, then let the shared encoder commit the
        # verified MP4 and its success sidecar as one transactional pair.
        sidecar_path = options.output.with_suffix(".json")
        performance: dict[str, object] = {}
        sidecar["performance"] = performance
        draft_size = qa.draft_dimensions(ctx.width, ctx.height) if options.draft else None
        output_width, output_height = draft_size or (ctx.width, ctx.height)
        encode_video(
            options.output,
            _frame_iterator(
                ctx, options.preview, performance, prefix=options.output.stem,
                draft_size=draft_size, workers=workers,
            ),
            frame_count,
            fps=ctx.fps,
            width=output_width,
            height=output_height,
            crf=ctx.crf,
            ffmpeg=ffmpeg,
            ffprobe=ffprobe,
            sidecar_path=sidecar_path,
            sidecar_data=sidecar,
        )
        _write_caption(args, options.output)
        _write_cover(ctx, options.output, overwrite=bool(args.overwrite))
        print(f"wrote {options.output}")
        return 0
    except KeyboardInterrupt:
        print("error: render interrupted", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"error: {_concise_error(exc)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
