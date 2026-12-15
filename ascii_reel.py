#!/usr/bin/env python3
"""
ASCII devotion reel generator (original implementation).

Image -> animated ASCII artwork -> vertical H.264 mp4 for Instagram reels.

Design goals:
  * black-background imagery (a cutout) is keyed by luminance
  * brightness -> glyph density, strong edges -> directional glyphs
  * slow breathing camera, aura pulse, drifting light, rising embers
  * deterministic, random-access rendering with a seamless final loop

Only numpy + Pillow + ffmpeg are required.  ``--bg auto`` additionally uses
rembg; image orientation, fitting, caching and transactional encoding are
provided by :mod:`studio_common`.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import functools
import inspect
import math
import os
import re
import sys
import time
from dataclasses import dataclass
from numbers import Integral
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import atmosphere as atmosphere_mod
import beat as beat_mod
import frame as frame_mod
import glyphsets
import look as look_mod
import motion
import postfx
import qa
import depth as depth_mod
import overlay as overlay_mod
import texture as texture_mod
from look import (
    DEFAULT_LOOK,
    Look,
    add_look_arguments,
    format_look_list,
    look_from_values,
)
from render_preset import apply_preset
from studio_common import (
    CUTOUT_CACHE_VERSION,
    CUTOUT_MODEL_NAME,
    ENGINE_VERSION,
    FPS,
    H,
    SAFE_BOTTOM,
    SAFE_TOP,
    StudioError,
    W,
    CutoutCache,
    cutout_cache_signature,
    dependency_versions,
    encode_video,
    file_sha256,
    fit_subject,
    font_descriptor,
    load_font,
    load_rgba,
    normalize_luminance,
    refine_cutout,
    require_ffmpeg,
    resolve_frame_count,
    source_descriptor,
    subject_percentiles,
    unique_output_path,
    validate_render_args,
    write_json_atomic,
    write_png_atomic,
)


# ----------------------------------------------------------------------------
# Canvas / grid
# ----------------------------------------------------------------------------

CW, CH = 7, 12             # one glyph cell in pixels
COLS, ROWS = W // CW, H // CH
GW, GH = COLS * CW, ROWS * CH

# Own brightness ramp, dark -> dense.  These are immutable authoring constants,
# not renderer state; all resolved, image-dependent values live in RenderContext.
RAMP = " .'`:;~=+*#%@"
EDGE = "|/\\-_"
CHARSET = RAMP + EDGE
RAMP_N = len(RAMP)
FONT_NAMES = ("consola.ttf", "DejaVuSansMono.ttf", "LiberationMono-Regular.ttf")

# Normalized tone at or below this is paper (black), not ink.  The glyph ramp and
# the braille halftone share it so neither invents dots out of an empty field.
EMPTY_TONE = 0.06

SHIMMER_CYCLES = 2

# Minimum gap between "frame i/n" progress lines.  The first frame always
# reports, so a GUI sees motion immediately without a pipe write per frame.
PROGRESS_SECONDS = 0.1

# Frames are a pure function of (index, context), so they can be rendered
# concurrently.  One core is left for the encoder and the desktop.
MAX_FRAME_WORKERS = 6


def default_frame_workers(frame_count=None):
    """Pick a conservative worker count: enough to help, never more than frames."""

    cpu = os.cpu_count() or 1
    workers = max(1, min(MAX_FRAME_WORKERS, cpu - 1))
    if frame_count is not None:
        workers = max(1, min(workers, int(frame_count)))
    return workers


# ----------------------------------------------------------------------------
# Resolved render context
# ----------------------------------------------------------------------------

@dataclass(frozen=True)
class Grid:
    cols: int
    rows: int
    cell_width: int
    cell_height: int
    glyph_width: int
    glyph_height: int
    offset_y: int


@dataclass(frozen=True)
class Normalization:
    lo: float
    hi: float
    sample_count: int
    minimum: float
    maximum: float
    mean: float
    std: float
    sample_source: str


@dataclass(frozen=True)
class Coordinates:
    aura: np.ndarray
    band_position: np.ndarray
    vignette: np.ndarray
    haze: np.ndarray
    camera_zooms: np.ndarray
    camera_pans_x: np.ndarray
    camera_pans_y: np.ndarray
    grain_x: np.ndarray
    grain_y: np.ndarray


@dataclass(frozen=True)
class Colours:
    aura: np.ndarray
    band: np.ndarray
    spark: np.ndarray


@dataclass(frozen=True)
class Reveal:
    """One-shot glyph reveal: edge ink first, then colour, from a focus point."""

    seconds: float
    focus: tuple[float, float]
    distance: np.ndarray
    frame_count: int


@dataclass(frozen=True)
class Particles:
    ember_phase: np.ndarray
    ember_travel_cycles: np.ndarray
    ember_wobble_cycles: np.ndarray
    ember_x0: np.ndarray
    shimmer_phase: np.ndarray
    grain_keys: np.ndarray
    glyph_variation: np.ndarray


@dataclass(frozen=True)
class Timing:
    frame_count: int
    fps: int
    duration: float


@dataclass(frozen=True)
class Settings:
    bg: str
    margin: float
    safe_area: bool
    placement: Mapping[str, object]


@dataclass(frozen=True)
class RenderContext:
    source: Image.Image
    grid: Grid
    atlas: np.ndarray
    normalization: Normalization
    coordinates: Coordinates
    colours: Colours
    particles: Particles
    timing: Timing
    seed: int
    settings: Settings
    font: Mapping[str, object] | None
    look: Look
    reveal: Reveal | None
    braille_atlas: np.ndarray | None
    glyph_pack: glyphsets.GlyphPack | None
    silhouette: np.ndarray | None
    beat: beat_mod.Beat | None
    atmosphere: atmosphere_mod.Atmosphere | None
    depth: depth_mod.DepthField | None
    depth_cells: np.ndarray | None
    depth_cache: str | None
    overlay: overlay_mod.OverlayAssets | None


def _readonly(array: np.ndarray) -> np.ndarray:
    """Make precomputed arrays read-only so frame rendering cannot mutate them."""
    array.setflags(write=False)
    return array


def _grid(cell_width: int = CW, cell_height: int = CH) -> Grid:
    cell_width, cell_height = int(cell_width), int(cell_height)
    if not (1 <= cell_width <= W and 1 <= cell_height <= H):
        raise StudioError("glyph cell size is outside the canvas")
    cols, rows = W // cell_width, H // cell_height
    glyph_width, glyph_height = cols * cell_width, rows * cell_height
    return Grid(
        cols, rows, cell_width, cell_height,
        glyph_width, glyph_height, (H - glyph_height) // 2,
    )


# ----------------------------------------------------------------------------
# Glyph atlas
# ----------------------------------------------------------------------------

def build_atlas(font=None, *, cell_width: int = CW, cell_height: int = CH):
    if font is None:
        font = load_font(FONT_NAMES, cell_height)
    atlas = []
    for ch in CHARSET:
        img = Image.new("L", (cell_width, cell_height), 0)
        if ch != " ":
            draw = ImageDraw.Draw(img)
            draw.text((cell_width / 2, cell_height / 2), ch, font=font,
                      fill=255, anchor="mm")
        atlas.append(np.asarray(img, dtype=np.float32) / 255.0)
    return _readonly(np.stack(atlas))          # (n, cell_height, cell_width)


# Braille dot order per Unicode: left column rows 0-3, then right column rows 0-3.
_BRAILLE_BITS = ((0, 1, 2, 6), (3, 4, 5, 7))

#: Absolute subcell luminance that inks a Braille dot.  Paper and near-black
#: fields stay empty, so the dots follow the subject's own silhouette instead of
#: a per-cell average that would moss the whole frame with grey speckle.
BRAILLE_TONE_CUTOFF = 0.22


def build_braille_atlas(*, cell_width: int = CW, cell_height: int = CH):
    """256 braille glyphs drawn as 2x4 dots inside one cell."""
    atlas = np.zeros((256, cell_height, cell_width), dtype=np.float32)
    radius = max(0.6, min(cell_width / 6.0, cell_height / 8.0))
    xs = ((0.5 / 2.0) * cell_width, (1.5 / 2.0) * cell_width)
    ys = tuple((row + 0.5) * (cell_height / 4.0) for row in range(4))
    for value in range(256):
        img = Image.new("L", (cell_width, cell_height), 0)
        draw = ImageDraw.Draw(img)
        for column in range(2):
            for row in range(4):
                if value & (1 << _BRAILLE_BITS[column][row]):
                    x, y = xs[column], ys[row]
                    draw.ellipse(
                        (x - radius, y - radius, x + radius, y + radius),
                        fill=255,
                    )
        atlas[value] = np.asarray(img, dtype=np.float32) / 255.0
    return _readonly(atlas)


# ----------------------------------------------------------------------------
# Source sampling and glyph selection
# ----------------------------------------------------------------------------

def sample_cells(src, zoom, pan_y=0.0, pan_x=0.0, *, grid: Grid | None = None):
    """Crop a zoomed window and area-average it to the glyph grid."""
    grid = grid or _grid()
    cw, ch = W / zoom, H / zoom
    cx, cy = W / 2 + pan_x, H / 2 + pan_y
    left, top = cx - cw / 2, cy - ch / 2
    left = min(max(left, 0), W - cw)
    top = min(max(top, 0), H - ch)
    box = (left, top, left + cw, top + ch)
    small = src.crop(box).resize((grid.cols, grid.rows), Image.Resampling.BOX)
    return np.asarray(small, dtype=np.float32) / 255.0     # (ROWS, COLS, 3)


def luminance(rgb):
    return np.asarray(
        0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2],
        dtype=np.float32,
    )


def sobel(lum):
    p = np.pad(lum, 1, mode="edge")
    gx = (p[:-2, 2:] + 2 * p[1:-1, 2:] + p[2:, 2:]
          - p[:-2, :-2] - 2 * p[1:-1, :-2] - p[2:, :-2])
    gy = (p[2:, :-2] + 2 * p[2:, 1:-1] + p[2:, 2:]
          - p[:-2, :-2] - 2 * p[:-2, 1:-1] - p[:-2, 2:])
    return gx, gy


def unsharp(a, k=0.5):
    """Crisp up the cell luminance so facial detail survives the grid."""
    p = np.pad(a, 1, mode="edge")
    b = (p[:-2, :-2] + p[:-2, 1:-1] + p[:-2, 2:]
         + p[1:-1, :-2] + p[1:-1, 1:-1] + p[1:-1, 2:]
         + p[2:, :-2] + p[2:, 1:-1] + p[2:, 2:]) / 9.0
    return np.clip(a + k * (a - b), 0.0, 1.0)


def edge_chars(gx, gy, magn, lum, thr=0.30, lum_min=0.05, base=RAMP_N):
    """-1 = no edge, else an index offset from ``base``."""
    ax, ay = np.abs(gx), np.abs(gy)
    out = np.full(lum.shape, -1, dtype=np.int16)
    use = (magn > thr) & (lum > lum_min)
    out[use & (ax > 2 * ay)] = base + 0            #  |
    out[use & (ay > 2 * ax)] = base + 3            #  -
    diag = use & ~((ax > 2 * ay) | (ay > 2 * ax))
    out[diag & (gx * gy > 0)] = base + 1           #  /
    out[diag & (gx * gy <= 0)] = base + 2          #  \
    return out


def _normalization_from_source(source, mask, grid: Grid) -> Normalization:
    """Resolve robust tonal limits once, retaining every available subject sample."""
    base_rgb = np.clip(sample_cells(source, 1.0, 0.0, grid=grid), 0, 1) ** 0.75
    base_l = luminance(base_rgb)

    if mask is not None:
        mask_image = mask if isinstance(mask, Image.Image) else Image.fromarray(mask)
        mask_cells = np.asarray(
            mask_image.resize((grid.cols, grid.rows), Image.Resampling.BOX),
            dtype=np.float32,
        ) / 255.0
        samples = base_l[mask_cells > 0.02]
        sample_source = "subject_mask"
    else:
        # Do not require a minimum sample count: a tiny subject is still the
        # best description of the image's intended tonal range.
        samples = base_l[base_l > 0.02]
        sample_source = "luminance_threshold"

    if samples.size == 0:
        samples = base_l.ravel()
        sample_source = "full_grid_fallback"

    samples = np.asarray(samples, dtype=np.float32)
    lo, hi = subject_percentiles(samples)
    lo, hi = float(lo), float(hi)
    if not (np.isfinite(lo) and np.isfinite(hi)):
        lo, hi = 0.0, 1.0
    lo, hi = float(np.clip(lo, 0.0, 1.0)), float(np.clip(hi, 0.0, 1.0))
    if hi < lo:
        lo, hi = hi, lo

    # A flat non-black subject has lo == hi.  Give the shared normalizer a
    # finite, truthful effective interval instead of letting division by zero
    # turn the whole glyph field blank.  Exact black remains black.
    if hi - lo < 1e-4:
        center = (lo + hi) * 0.5
        if center <= 1e-8:
            lo, hi = 0.0, 1.0
        else:
            span = max(0.01, min(0.25, max(center * 2.0, 0.002)))
            lo = max(0.0, center - span)
            hi = min(1.0, center + span)
            if hi - lo < 1e-4:
                lo = max(0.0, center - 0.01)
                hi = min(1.0, center + 0.01)

    return Normalization(
        lo=lo,
        hi=hi,
        sample_count=int(samples.size),
        minimum=float(samples.min()),
        maximum=float(samples.max()),
        mean=float(samples.mean(dtype=np.float64)),
        std=float(samples.std(dtype=np.float64)),
        sample_source=sample_source,
    )


# ----------------------------------------------------------------------------
# Precomputed coordinates and particles
# ----------------------------------------------------------------------------

def make_vignette(strength=1.0):
    yy, xx = np.ogrid[0:H, 0:W]
    nx = (xx.astype(np.float32) - W / 2) / (W / 2)
    ny = (yy.astype(np.float32) - H / 2) / (H / 2)
    r = np.sqrt(nx * nx + ny * ny)
    base = np.clip(1.05 - 0.30 * r * r, 0.45, 1.0)
    if strength != 1.0:
        base = base * strength + (1.0 - strength)
    return _readonly(base[..., None])


def make_haze():
    yy, xx = np.ogrid[0:H, 0:W]
    nx = (xx.astype(np.float32) - W / 2) / (W * 0.55)
    ny = (yy.astype(np.float32) - H * 0.55) / (H * 0.60)
    return _readonly(np.exp(-1.2 * (nx * nx + ny * ny))[..., None])


def _make_coordinates(grid: Grid, frame_count: int, look: Look) -> Coordinates:
    yy, xx = np.mgrid[0:grid.rows, 0:grid.cols].astype(np.float32)
    cx, cy = grid.cols * 0.5, grid.rows * 0.38
    r2 = ((xx - cx) / (grid.cols * 0.55)) ** 2 + ((yy - cy) / (grid.rows * 0.55)) ** 2
    aura = np.exp(-1.6 * r2)
    band_position = (xx / grid.cols) * 0.55 + (yy / grid.rows) * 0.45

    phases = np.arange(frame_count, dtype=np.float64) / float(frame_count)
    if look.camera in ("breath", "both"):
        breath = 0.5 - 0.5 * np.cos(2.0 * np.pi * phases)
        camera_zooms = 1.0 + look.zoom * breath
    else:
        camera_zooms = np.ones(frame_count, dtype=np.float64)

    # A pan needs a crop smaller than the canvas; without it the clamped window
    # would freeze at the breath's endpoints.  The tiny margin absorbs the
    # float32 conversion of the zoom track.  Pan settings are ignored unless the
    # camera mode actually pans.
    pan_x = abs(look.pan_x)
    pan_y = abs(look.pan_y)
    panning = look.camera in ("pan", "both") and (look.pan_x or look.pan_y)
    if panning:
        needed = max(
            1.0 / (1.0 - 2.0 * pan_x) if pan_x else 1.0,
            1.0 / (1.0 - 2.0 * pan_y) if pan_y else 1.0,
        )
        camera_zooms = np.maximum(camera_zooms, needed * (1.0 + 1e-6))

    if panning:
        swing = np.sin(2.0 * np.pi * look.pan_cycles * phases)
        camera_pans_x = (look.pan_x * W) * swing
        camera_pans_y = (look.pan_y * H) * swing
    else:
        camera_pans_x = np.zeros(frame_count, dtype=np.float64)
        camera_pans_y = np.zeros(frame_count, dtype=np.float64)

    grain_x = np.arange(W, dtype=np.uint32) * np.uint32(0x9E3779B1)
    grain_y = np.arange(H, dtype=np.uint32) * np.uint32(0x85EBCA77)
    return Coordinates(
        aura=_readonly(aura.astype(np.float32)),
        band_position=_readonly(band_position.astype(np.float32)),
        vignette=make_vignette(look.vignette),
        haze=make_haze(),
        camera_zooms=_readonly(camera_zooms.astype(np.float32)),
        camera_pans_x=_readonly(camera_pans_x.astype(np.float32)),
        camera_pans_y=_readonly(camera_pans_y.astype(np.float32)),
        grain_x=_readonly(grain_x),
        grain_y=_readonly(grain_y),
    )


def _smoothstep(value):
    value = float(np.clip(value, 0.0, 1.0))
    return value * value * (3.0 - 2.0 * value)


def _make_reveal(grid: Grid, seconds: float, focus: tuple[float, float],
                 fps: int) -> Reveal | None:
    """Resolve the one-shot reveal front; ``None`` when disabled."""
    if seconds <= 0:
        return None
    yy, xx = np.mgrid[0:grid.rows, 0:grid.cols].astype(np.float32)
    px = (xx + 0.5) * np.float32(grid.cell_width)
    py = (yy + 0.5) * np.float32(grid.cell_height)
    fx = float(focus[0]) * grid.glyph_width
    fy = float(focus[1]) * grid.glyph_height
    distance = np.sqrt((px - fx) ** 2 + (py - fy) ** 2)
    farthest = float(distance.max())
    if not math.isfinite(farthest) or farthest <= 0.0:
        farthest = 1.0
    distance = (distance / farthest).astype(np.float32)
    frames = max(1, int(round(seconds * fps)))
    return Reveal(
        seconds=float(seconds),
        focus=(float(focus[0]), float(focus[1])),
        distance=_readonly(distance),
        frame_count=frames,
    )


def _mix64(value: int) -> int:
    value = (value ^ (value >> 30)) * 0xBF58476D1CE4E5B9 & 0xFFFFFFFFFFFFFFFF
    value = (value ^ (value >> 27)) * 0x94D049BB133111EB & 0xFFFFFFFFFFFFFFFF
    return value ^ (value >> 31)


def _make_particles(grid: Grid, seed: int, frame_count: int,
                    ember_count: int = DEFAULT_LOOK.spark_count) -> Particles:
    # One RNG setup per resolved render.  Frame rendering only evaluates these
    # descriptors, so backward/random access is identical to forward playback.
    rng = np.random.default_rng(seed)
    ember_phase = rng.random(ember_count, dtype=np.float32)
    ember_travel_cycles = rng.integers(1, 4, size=ember_count, dtype=np.int16)
    ember_wobble_cycles = rng.integers(1, 5, size=ember_count, dtype=np.int16)
    ember_x0 = rng.random(ember_count, dtype=np.float32) * np.float32(1.1) - np.float32(0.05)
    shimmer_phase = rng.random((grid.rows, grid.cols), dtype=np.float32)
    glyph_variation = rng.random((grid.rows, grid.cols), dtype=np.float32) - 0.5

    # Counter-based grain keys use the complete Python integer seed and need no
    # per-frame RNG allocation.  The final field itself is generated as float32.
    grain_keys = np.empty(frame_count, dtype=np.uint32)
    for index in range(frame_count):
        mixed = _mix64(seed + index * 0x9E3779B97F4A7C15)
        grain_keys[index] = np.uint32((mixed & 0xFFFFFFFF) ^ (mixed >> 32))

    return Particles(
        ember_phase=_readonly(ember_phase),
        ember_travel_cycles=_readonly(ember_travel_cycles),
        ember_wobble_cycles=_readonly(ember_wobble_cycles),
        ember_x0=_readonly(ember_x0),
        shimmer_phase=_readonly(shimmer_phase),
        grain_keys=_readonly(grain_keys),
        glyph_variation=_readonly(glyph_variation),
    )


def _depth_cells(values, grid: Grid):
    """Area-resize the depth map to the glyph grid once per render."""
    image = Image.fromarray(
        (np.clip(values, 0.0, 1.0) * 255).astype(np.uint8)
    )
    return _readonly(np.asarray(
        image.resize((grid.cols, grid.rows), Image.Resampling.BOX),
        dtype=np.float32,
    ) / 255.0)


def _clahe(cells: np.ndarray) -> np.ndarray:
    """Local-contrast equalisation on the cell luminance grid."""
    data = (np.clip(cells, 0.0, 1.0) * 255.0).astype(np.uint8)
    equalised = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(data)
    return equalised.astype(np.float32) / 255.0


def _silhouette_chars(mask, grid: Grid, seed: int, strength: float):
    """Directional glyphs on the cutout boundary, with seeded dropout."""
    if mask is None or strength <= 0.0:
        return None
    mask_image = mask if isinstance(mask, Image.Image) else Image.fromarray(mask)
    cells = np.asarray(
        mask_image.resize((grid.cols, grid.rows), Image.Resampling.BOX),
        dtype=np.float32,
    ) / 255.0
    gx, gy = sobel(cells)
    magnitude = np.hypot(gx, gy)
    chars = edge_chars(gx, gy, magnitude, cells, thr=0.06, lum_min=0.04)
    band = (cells > 0.02) & (cells < 0.98)
    chars[~band] = -1
    rng = np.random.default_rng(int(seed) ^ 0x5EED)
    dropout = rng.random((grid.rows, grid.cols)) < (0.12 + 0.55 * (1.0 - strength))
    chars[dropout] = -1
    return _readonly(chars)


def _braille_from_sub_rgb(sub_rgb, grid: Grid, dither: float = 0.0,
                          normalization=None) -> np.ndarray:
    """Pack a (rows*4, cols*2, 3) 0..1 subcell image into Braille bitmasks.

    Each 2x4 subcell owns one dot and is inked when its luminance clears
    :data:`BRAILLE_TONE_CUTOFF`, so dot placement follows the subject pixel by
    pixel.  Judging tone on absolute luminance keeps paper and black fields
    empty; a per-cell density ladder used to lift every faint cell into a dot
    and turned the whole frame into grey speckle that swallowed the subject.

    ``normalization`` is accepted for API symmetry with the glyph ramp, and
    ``dither`` adds a Bayer jitter around the cut-off (0 = hard cut).
    """
    lum = np.clip(luminance(np.asarray(sub_rgb, dtype=np.float32)), 0.0, 1.0)
    lum = lum.reshape(grid.rows, 4, grid.cols, 2)
    cutoff = np.float32(BRAILLE_TONE_CUTOFF)
    if dither:
        bayer = texture_mod.bayer_matrix(4)
        cell_tile = bayer[
            np.arange(grid.rows)[:, None] % bayer.shape[0],
            np.arange(grid.cols)[None, :] % bayer.shape[1],
        ]
        jitter = (cell_tile - np.float32(0.5)) * np.float32(dither)
        cutoff = np.clip(cutoff + jitter[:, None, :, None], 0.0, 1.0)
    on = lum >= cutoff
    bits = np.zeros((grid.rows, grid.cols), dtype=np.uint16)
    for column in range(2):
        for row in range(4):
            bits |= on[:, row, :, column].astype(np.uint16) << _BRAILLE_BITS[column][row]
    return bits


def _braille_indices(source, zoom, pan_x, pan_y, grid: Grid, dither: float = 0.0,
                     normalization=None) -> np.ndarray:
    """Sample a 2x4 dot grid per glyph cell and pack the Braille bitmask."""
    crop_w, crop_h = W / zoom, H / zoom
    center_x, center_y = W / 2 + pan_x, H / 2 + pan_y
    left = min(max(center_x - crop_w / 2, 0), W - crop_w)
    top = min(max(center_y - crop_h / 2, 0), H - crop_h)
    box = (left, top, left + crop_w, top + crop_h)
    small = source.crop(box).resize(
        (grid.cols * 2, grid.rows * 4), Image.Resampling.BOX
    )
    return _braille_from_sub_rgb(
        np.asarray(small, dtype=np.float32) / 255.0, grid, dither, normalization
    )


def _braille_indices_depth(context, zoom, pan_x, pan_y, phase, dither: float = 0.0):
    """Braille dots sampled at subcell resolution through the depth field."""
    grid = context.grid
    sub_grid = Grid(
        grid.cols * 2, grid.rows * 4, 1, 1,
        grid.cols * 2, grid.rows * 4, 0,
    )
    shift_x, shift_y = depth_mod.depth_motion(
        phase,
        strength=context.look.depth_strength * 60.0,
        cycles=context.look.depth_cycles,
    )
    sub_rgb = depth_mod.sample_depth_cells(
        context.source,
        context.depth.values,
        zoom,
        pan_x,
        pan_y,
        grid=sub_grid,
        strength=1.0,
        focus=context.depth.focus,
        shift_x=shift_x,
        shift_y=shift_y,
    )
    depth_image = Image.fromarray(
        (np.clip(context.depth.values, 0.0, 1.0) * 255).astype(np.uint8)
    )
    depth_sub = np.asarray(
        depth_image.resize(
            (grid.cols * 2, grid.rows * 4), Image.Resampling.BOX
        ),
        dtype=np.float32,
    ) / 255.0
    sub_rgb = depth_mod.defocus(
        sub_rgb, depth_sub,
        focus=context.depth.focus, strength=context.look.depth_defocus,
    )
    return _braille_from_sub_rgb(sub_rgb, grid, dither, context.normalization)


def build_context(
    source,
    *,
    frame_count,
    seed=1234,
    fps=FPS,
    bg="key",
    margin=0.06,
    safe_area=True,
    placement=None,
    mask=None,
    look=None,
    reveal_seconds=0.0,
    focus=None,
    overlay=None,
    audio_beats=None,
    depth_map=None,
    depth_cache=None,
):
    """Resolve all static work into an immutable, random-access render context."""
    frame_count = int(frame_count)
    seed = _resolve_seed(seed)
    if frame_count <= 0:
        raise StudioError("resolved frame count must be positive")
    if source.mode != "RGB" or source.size != (W, H):
        raise StudioError("render source must be an RGB image at the output size")
    look = DEFAULT_LOOK if look is None else look
    if not isinstance(look, Look):
        raise StudioError("look must be a resolved Look")
    if overlay is not None and not isinstance(overlay, overlay_mod.OverlayConfig):
        raise StudioError("overlay must be a resolved OverlayConfig")
    reveal_seconds = float(reveal_seconds)
    if not math.isfinite(reveal_seconds) or not 0.0 <= reveal_seconds <= 60.0:
        raise StudioError("reveal seconds must be a finite number from 0 to 60")
    resolved_focus = (0.5, 0.36) if focus is None else (float(focus[0]), float(focus[1]))
    for coordinate in resolved_focus:
        if not math.isfinite(coordinate) or not 0.0 <= coordinate <= 1.0:
            raise StudioError("reveal focus coordinates must be finite and in [0, 1]")

    grid = _grid(look.cell_width, look.cell_height)
    normalization = _normalization_from_source(source, mask, grid)
    font = load_font(FONT_NAMES, grid.cell_height)
    font_info = font_descriptor(font)
    glyph_pack = None
    if look.glyph_set != "braille":
        glyph_pack = glyphsets.build_glyph_pack(
            look.glyph_set,
            font=font,
            cell_width=grid.cell_width,
            cell_height=grid.cell_height,
            custom_path=look.custom_charset or None,
        )
    palette = atmosphere_mod.resolve_palette(look.palette)
    aura_color = look.aura_color
    light_color = look.light_color
    spark_color = look.spark_color
    if palette is not None:
        # A palette is a base tint; explicit look colours still win.
        if tuple(look.aura_color) == tuple(DEFAULT_LOOK.aura_color):
            aura_color = palette.aura
        if tuple(look.light_color) == tuple(DEFAULT_LOOK.light_color):
            light_color = palette.light
        if tuple(look.spark_color) == tuple(DEFAULT_LOOK.spark_color):
            spark_color = palette.spark
    colours = Colours(
        aura=_readonly(np.asarray(aura_color, np.float32)
                       * np.float32(look.aura_strength)),
        band=_readonly(np.asarray(light_color, np.float32)
                       * np.float32(look.light_strength)),
        spark=_readonly(np.asarray(spark_color, np.float32)),
    )
    depth_field = None
    depth_cells = None
    if look.depth == "on":
        depth_values = (
            depth_map if depth_map is not None else
            depth_mod.estimate_depth(
                source, look.depth_model or None,
                preprocess=look.depth_preprocess,
            )
        )
        depth_field = depth_mod.make_depth_field(
            depth_values, focus=look.depth_focus, strength=look.depth_strength
        )
        depth_cells = _depth_cells(depth_field.values, grid)
    beat = beat_mod.build_beat(
        frame_count,
        int(fps),
        bpm=look.bpm,
        beats_per_bar=look.beats_per_bar,
        accent=look.beat_accent,
        audio_beats=audio_beats,
    )
    atmosphere = atmosphere_mod.build_atmosphere(
        W, H, frame_count, int(seed),
        rays=look.rays,
        smoke=look.smoke,
        petals=look.petals,
        mandala=look.mandala,
        palette=palette,
    )
    return RenderContext(
        source=source.copy(),
        grid=grid,
        atlas=build_atlas(
            font, cell_width=grid.cell_width, cell_height=grid.cell_height
        ),
        normalization=normalization,
        coordinates=_make_coordinates(grid, frame_count, look),
        colours=colours,
        particles=_make_particles(grid, int(seed), frame_count, look.spark_count),
        timing=Timing(frame_count=frame_count, fps=int(fps), duration=frame_count / float(fps)),
        seed=int(seed),
        settings=Settings(
            bg=bg,
            margin=float(margin),
            safe_area=bool(safe_area),
            placement=MappingProxyType(dict(placement or {})),
        ),
        font=MappingProxyType(dict(font_info)) if font_info is not None else None,
        look=look,
        reveal=_make_reveal(grid, reveal_seconds, resolved_focus, int(fps)),
        braille_atlas=(
            build_braille_atlas(
                cell_width=grid.cell_width, cell_height=grid.cell_height
            )
            if look.mode == "braille" and look.glyph_set == "braille" else None
        ),
        glyph_pack=glyph_pack,
        silhouette=_silhouette_chars(mask, grid, int(seed), look.silhouette),
        beat=beat,
        atmosphere=atmosphere,
        depth=depth_field,
        depth_cells=depth_cells,
        depth_cache=str(depth_cache) if depth_cache else None,
        overlay=overlay_mod.build_overlay_assets(
            overlay, **frame_mod.typography_style(look.typography)
        ),
    )


# ----------------------------------------------------------------------------
# Effects
# ----------------------------------------------------------------------------

def bloom(img_u8, base=0.55, wide=0.35):
    p = Image.fromarray(img_u8)
    b1 = p.filter(ImageFilter.GaussianBlur(4))
    half = p.resize((W // 2, H // 2), Image.Resampling.BILINEAR).filter(
        ImageFilter.GaussianBlur(10)).resize((W, H), Image.Resampling.BILINEAR)
    a = np.asarray(p, np.float32)
    g1 = np.asarray(b1, np.float32)
    g2 = np.asarray(half, np.float32)
    del p, b1, half
    # Reuse the three float32 planes as scratch.  This is the same operation
    # order as the original expression, without full-canvas arithmetic temps.
    full = np.float32(255.0)
    g1 *= np.float32(base)
    np.subtract(full, g1, out=g1)
    np.subtract(full, a, out=a)
    a *= g1
    a /= full
    np.subtract(full, a, out=a)

    g2 *= np.float32(wide)
    np.subtract(full, g2, out=g2)
    np.subtract(full, a, out=a)
    a *= g2
    a /= full
    np.subtract(full, a, out=a)
    return a


def _add_embers(frame, phase, particles: Particles, spark):
    """Rising sparks with integer travel and wobble cycles over the final loop."""
    layer = np.zeros((H, W), np.float32)
    tau = 2.0 * np.pi
    for i in range(int(particles.ember_phase.size)):
        travel = float(particles.ember_travel_cycles[i])
        wobble = float(particles.ember_wobble_cycles[i])
        offset = float(particles.ember_phase[i])
        progress = (travel * phase + offset) % 1.0
        x = float(particles.ember_x0[i]) + 0.03 * np.sin(
            tau * (wobble * phase + offset)
        )
        y = -0.10 + 1.20 * progress
        px, py = int(x * W), int(y * H)
        if not (2 <= px < W - 2 and 2 <= py < H - 2):
            continue
        life = np.sin(np.pi * progress)
        radius = max(1, int(1.5 * life + 0.5))
        value = 0.85 * life ** 1.5
        ys, ye = max(0, py - radius), min(H, py + radius + 1)
        xs, xe = max(0, px - radius), min(W, px + radius + 1)
        layer[ys:ye, xs:xe] += value
    frame += layer[..., None] * spark * 255 * 0.9
    return frame


def _grain(context: RenderContext, frame_index: int) -> np.ndarray:
    """One float32 noise field, broadcast over RGB; no float64 HxWx3 allocation."""
    phase_index = int(frame_index) % context.timing.frame_count
    coordinates = context.coordinates
    grain = np.empty((H, W), np.float32)
    scale = np.float32(2.0 * (3.0 ** 0.5) / 4294967295.0)
    if context.look.grain != 1.0:
        scale = scale * np.float32(context.look.grain)
    key = context.particles.grain_keys[phase_index]

    # Hash in row blocks so the uint32 scratch field never spans the full
    # canvas.  The only full-canvas grain allocation is the float32 result.
    for y0 in range(0, H, 64):
        y1 = min(H, y0 + 64)
        hashed = np.bitwise_xor(
            coordinates.grain_y[y0:y1, None], coordinates.grain_x[None, :]
        )
        hashed ^= key
        hashed ^= hashed >> np.uint32(16)
        hashed *= np.uint32(0x7FEB352D)
        hashed ^= hashed >> np.uint32(15)
        hashed *= np.uint32(0x846CA68B)
        hashed ^= hashed >> np.uint32(16)
        block = hashed.astype(np.float32)
        block *= scale
        block -= np.float32(1.0)
        grain[y0:y1] = block
    return grain[..., None]


# ----------------------------------------------------------------------------
# One frame -- pure function of (frame_index, context)
# ----------------------------------------------------------------------------

def _compose_glyphs(atlas, chars, tint, grid: Grid):
    """Tint glyphs directly into their final pixel layout without a product copy."""
    glyphs = atlas[chars]
    composed = np.empty(
        (grid.rows, grid.cell_height, grid.cols, grid.cell_width, 3),
        dtype=np.float32,
    )
    # The output view has the broadcast shape (R,C,CH,CW,3) but writes into
    # the contiguous final layout (R,CH,C,CW,3), avoiding both a full product
    # temporary and the subsequent transpose/reshape copy.
    np.multiply(
        glyphs[..., None],
        tint[:, :, None, None, :],
        out=composed.transpose(0, 2, 1, 3, 4),
    )
    return composed.reshape(grid.glyph_height, grid.glyph_width, 3)


def render_frame(frame_index, context: RenderContext):
    if int(frame_index) != frame_index:
        raise ValueError("frame_index must be an integer")
    frame_index = int(frame_index)
    phase_index = frame_index % context.timing.frame_count
    phase = phase_index / float(context.timing.frame_count)
    tau = 2.0 * np.pi

    look = context.look

    # Breathing camera: one cosine cycle over the resolved final duration.
    zoom = float(context.coordinates.camera_zooms[phase_index])
    pan_x = float(context.coordinates.camera_pans_x[phase_index])
    pan_y = float(context.coordinates.camera_pans_y[phase_index])
    if context.depth is not None:
        shift_x, shift_y = depth_mod.depth_motion(
            phase,
            strength=look.depth_strength * 60.0,
            cycles=look.depth_cycles,
        )
        rgb = depth_mod.sample_depth_cells(
            context.source,
            context.depth.values,
            zoom,
            pan_x,
            pan_y,
            grid=context.grid,
            strength=1.0,
            focus=context.depth.focus,
            shift_x=shift_x,
            shift_y=shift_y,
        )
        if context.depth_cells is not None:
            rgb = depth_mod.defocus(
                rgb,
                context.depth_cells,
                focus=context.depth.focus,
                strength=context.look.depth_defocus,
            )
    else:
        rgb = sample_cells(context.source, zoom, pan_y=pan_y, pan_x=pan_x,
                           grid=context.grid)
    rgb = np.clip(rgb, 0, 1) ** 0.75

    lum = luminance(rgb)
    normalized = normalize_luminance(
        lum, context.normalization.lo, context.normalization.hi
    )
    Ln = np.asarray(normalized, dtype=np.float32) ** 0.85
    Ln = unsharp(Ln, 0.75)
    base_ln = Ln
    if look.contrast:
        equalised = _clahe(Ln)
        Ln = np.clip(Ln + (equalised - Ln) * look.contrast, 0.0, 1.0)

    gx, gy = sobel(Ln)
    mag = np.sqrt(gx * gx + gy * gy)
    mag_n = mag / (np.percentile(mag, 99) + 1e-6)
    glyph_pack = context.glyph_pack
    if glyph_pack is not None:
        edges = edge_chars(gx, gy, mag_n, Ln, base=0)
        if look.glyph_edges <= 0.0:
            edges[:] = -1
        elif look.glyph_edges < 1.0:
            keep = (context.particles.glyph_variation + 0.5) < look.glyph_edges
            edges[~keep] = -1
        ramp_count = glyph_pack.ramp_count
        edge_start = glyph_pack.edge_start
    else:
        edges = edge_chars(gx, gy, mag_n, Ln)
        ramp_count = RAMP_N
        edge_start = 0
        if context.silhouette is not None:
            edges = np.where(context.silhouette >= 0, context.silhouette, edges)

    varied = Ln + context.particles.glyph_variation * (0.12 * look.variation)
    bright_idx = np.clip(
        np.round(varied * (ramp_count - 1)).astype(np.int16), 0, ramp_count - 1
    )
    if glyph_pack is not None:
        chars = np.where(edges >= 0, edges + edge_start, bright_idx)
    else:
        chars = np.where(edges >= 0, edges, bright_idx)
    # Contrast must not invent glyphs out of an empty black field.
    chars[base_ln < EMPTY_TONE] = 0

    # Colour grade: saturation + tone lift so dark stone still carries colour.
    gray = rgb.mean(axis=2, keepdims=True)
    col = np.clip(gray + (rgb - gray) * look.saturation, 0, 1)
    if look.duotone != "off":
        dark, light = look_mod.DUOTONE_PALETTES[look.duotone]
        tone = np.clip(gray[..., 0], 0.0, 1.0)[..., None]
        col = np.asarray(dark, np.float32) + tone * (
            np.asarray(light, np.float32) - np.asarray(dark, np.float32)
        )
    col = np.clip(col ** 0.72, 0, 1)

    reveal = context.reveal
    reveal_progress = 1.0
    reveal_active = reveal is not None and frame_index < reveal.frame_count
    if reveal_active:
        reveal_progress = min(
            1.0,
            (frame_index / float(context.timing.fps)) / reveal.seconds,
        )

    # Aura uses an integer number of pulses for every resolved duration.
    if look.aura_strength:
        beat = (0.5 + 0.5 * np.cos(tau * look.aura_cycles * phase)) ** 4
        col *= (1.0 + 0.35 * look.aura_strength * beat * context.coordinates.aura)[..., None]
    else:
        beat = 0.0

    # Periodized Gaussian: the band crosses the seam continuously instead of
    # jumping when a modulo position wraps from 1 back to 0.
    if look.light_strength:
        delta = context.coordinates.band_position - phase
        band = np.exp(-(delta * delta) / 0.006)
        band += np.exp(-((delta - 1.0) ** 2) / 0.006)
        band += np.exp(-((delta + 1.0) ** 2) / 0.006)
        col += band[..., None] * context.colours.band

    # Precomputed phases, integer shimmer cycles; no per-frame RNG setup.
    flick = 0.97 + (0.06 * look.flicker) * np.cos(
        tau * SHIMMER_CYCLES * phase + context.particles.shimmer_phase
    )
    light = np.clip(
        (0.60 + 0.40 * Ln) * flick * (1.0 + 0.35 * np.clip(mag_n, 0, 1)),
        0,
        2,
    )

    tint = np.clip(col * light[..., None], 0, 1)
    edge_vis = None
    fill_vis = None
    if reveal_active:
        trace = _smoothstep(min(1.0, reveal_progress / 0.65))
        fill = _smoothstep(max(0.0, (reveal_progress - 0.35) / 0.65))
        edge_vis = np.clip((1.12 * trace - reveal.distance) / 0.10, 0.0, 1.0)
        edge_vis = edge_vis * edge_vis * (3.0 - 2.0 * edge_vis)
        fill_vis = np.clip((1.12 * fill - reveal.distance) / 0.12, 0.0, 1.0)
        fill_vis = fill_vis * fill_vis * (3.0 - 2.0 * fill_vis)

    if look.texture != "ramp":
        ink = texture_mod.render_texture(
            look.texture, Ln, gx, gy,
            rows=context.grid.rows, cols=context.grid.cols,
            cell_w=context.grid.cell_width, cell_h=context.grid.cell_height,
            seed=context.seed,
        )
        if fill_vis is not None:
            visibility = np.repeat(
                np.repeat(fill_vis, context.grid.cell_height, axis=0),
                context.grid.cell_width, axis=1,
            )
            ink = ink * visibility
        if look.texture == "glyph+hatch":
            glyph_atlas = (
                glyph_pack.atlas if glyph_pack is not None else context.atlas
            )
            base = _compose_glyphs(glyph_atlas, chars, tint, context.grid)
            if fill_vis is not None:
                base = base * visibility[..., None]
            img = texture_mod.blend(base, ink, look.texture_amount)
        else:
            img = texture_mod.duotone(
                np.clip(ink * look.texture_amount, 0.0, 1.0),
                dark=(0.0, 0.0, 0.0),
            )
    elif glyph_pack is not None:
        glyph_atlas = glyph_pack.atlas
        if reveal_active:
            edge_alpha = edge_vis * (1.0 - fill_vis)
            edge_indices = np.where(edges >= 0, edges + edge_start, 0)
            edge_tint = np.clip(
                light[..., None] * np.array([0.95, 0.90, 0.80], np.float32) * 0.9,
                0.0,
                1.0,
            )
            edge_img = _compose_glyphs(
                glyph_atlas, edge_indices, edge_tint * edge_alpha[..., None],
                context.grid,
            )
            full_img = _compose_glyphs(
                glyph_atlas, chars, tint * fill_vis[..., None], context.grid
            )
            img = edge_img + full_img
        else:
            img = _compose_glyphs(glyph_atlas, chars, tint, context.grid)
    elif look.mode == "braille":
        if context.depth is not None:
            indices = _braille_indices_depth(
                context, zoom, pan_x, pan_y, phase, look.braille_dither
            )
        else:
            indices = _braille_indices(
                context.source, zoom, pan_x, pan_y, context.grid,
                look.braille_dither, context.normalization,
            )
        img = _compose_glyphs(
            context.braille_atlas, indices.astype(np.int16), tint, context.grid
        )
        if fill_vis is not None:
            visibility = np.repeat(
                np.repeat(fill_vis, context.grid.cell_height, axis=0),
                context.grid.cell_width, axis=1,
            )
            img = img * visibility[..., None]
    elif reveal_active:
        edge_alpha = edge_vis * (1.0 - fill_vis)
        edge_indices = np.where(edges >= 0, edges, 0)
        edge_tint = np.clip(
            light[..., None] * np.array([0.95, 0.90, 0.80], np.float32) * 0.9,
            0.0,
            1.0,
        )
        edge_img = _compose_glyphs(
            context.atlas, edge_indices, edge_tint * edge_alpha[..., None],
            context.grid,
        )
        full_img = _compose_glyphs(
            context.atlas, chars, tint * fill_vis[..., None], context.grid
        )
        img = edge_img + full_img
    else:
        img = _compose_glyphs(context.atlas, chars, tint, context.grid)
    img *= 255.0

    frame = np.zeros((H, W, 3), np.float32)
    oy = context.grid.offset_y
    frame[
        oy:oy + context.grid.glyph_height, :context.grid.glyph_width
    ] = img
    del img

    # Deep-red aura behind the deity, breathing with the beat.
    if look.aura_strength:
        frame += context.coordinates.haze * (
            context.colours.aura * (14 + 30 * beat)
        ) * reveal_progress

    # A reveal opening starts black and atmosphere/beat light fade in with it:
    # frame 0 stays empty, the completion frame matches a normal render, and no
    # layer switches on in a single frame at the end of the reveal.
    if context.atmosphere is not None or context.beat is not None:
        reveal_fade = reveal_progress if reveal_active else 1.0
        faded = frame.copy() if reveal_fade < 1.0 else None
        if context.atmosphere is not None:
            frame = atmosphere_mod.apply_atmosphere(frame, phase, context.atmosphere)
        if context.beat is not None:
            frame = beat_mod.apply_beat(
                frame, phase_index, context.beat,
                front=look.front, flash=look.beat_flash,
            )
        if faded is not None:
            frame = faded + (frame - faded) * reveal_fade

    np.clip(frame, 0, 255, out=frame)
    if look.bloom:
        frame = bloom(frame.astype(np.uint8), 0.55 * look.bloom, 0.35 * look.bloom)
    if look.spark_count:
        frame = _add_embers(frame, phase, context.particles, context.colours.spark)
    frame *= context.coordinates.vignette
    if look.grain:
        frame += _grain(context, phase_index) * reveal_progress
    np.clip(frame, 0, 255, out=frame)
    output = frame.astype(np.uint8)

    if look.plate != "none":
        output = frame_mod.apply_plate(output, look.plate, seed=context.seed)
    if (look.print_mode != "off" or look.print_edges
            or look.print_double_line or look.gold_leaf):
        output = postfx.apply_print(
            output,
            mode=look.print_mode,
            paper=look.paper,
            inks=look.inks,
            screen_period=look.screen_period,
            screen_angles=look.screen_angles,
            misregistration=look.misregistration,
            grain=look.print_grain,
            boil=look.print_boil,
            background=look.print_background,
            invert=look.print_invert,
            edges=look.print_edges,
            double_line=look.print_double_line,
            gold_leaf=look.gold_leaf,
            thermal_width=look.thermal_width,
            thermal_length=look.thermal_length,
            thermal_dither=look.thermal_dither,
            thermal_fade=look.thermal_fade,
            thermal_stamp=look.thermal_stamp,
            seed=context.seed,
            frame_index=phase_index,
            frame_count=context.timing.frame_count,
            fps=context.timing.fps,
        )
    if look.textmode != "off":
        output = postfx.apply_textmode(
            output, mode=look.textmode, cols=look.textmode_cols,
            palette=look.textmode_palette,
        )
    if look.signal != "off":
        output = postfx.apply_signal(
            output, mode=look.signal, strength=look.signal_strength,
            seed=context.seed, frame_index=phase_index,
            frame_count=context.timing.frame_count, fps=context.timing.fps,
        )
    if look.accent != "off":
        if look.accent_position == "ambient":
            accent_progress = phase
            accent_one_shot = False
        else:
            duration = look.accent_seconds or 1.0
            span = max(1, int(round(duration * context.timing.fps)))
            if look.accent_position == "outro":
                start = max(0, context.timing.frame_count - span)
                accent_progress = (frame_index - start) / float(span)
            else:
                accent_progress = frame_index / float(span)
            accent_progress = min(max(accent_progress, 0.0), 1.0)
            accent_one_shot = True
        output = motion.apply_accent(
            output, look.accent, progress=accent_progress,
            seed=context.seed, strength=1.0, one_shot=accent_one_shot,
        )
    if look.frame != "none":
        output = frame_mod.apply_frame(output, look.frame, seed=context.seed)
    if context.overlay is not None:
        output = overlay_mod.compose(
            output, frame_index, context.overlay,
            fps=context.timing.fps, frame_count=context.timing.frame_count,
        )
    return output


# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------

class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise StudioError(message)


def _seed_arg(value):
    if re.fullmatch(r"\+?[0-9]+", value) is None:
        raise argparse.ArgumentTypeError("seed must be a nonnegative integer")
    try:
        return int(value, 10)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("seed must be a nonnegative integer") from exc


def _workers_arg(value):
    if re.fullmatch(r"[0-9]+", value) is None:
        raise argparse.ArgumentTypeError("workers must be a nonnegative integer")
    try:
        return int(value, 10)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("workers must be a nonnegative integer") from exc


def _focus_arg(value):
    parts = value.split(",")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError("focus must contain two coordinates FX,FY")
    try:
        fx, fy = (float(part) for part in parts)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("focus must contain two coordinates FX,FY") from exc
    if not (math.isfinite(fx) and math.isfinite(fy) and 0.0 <= fx <= 1.0 and 0.0 <= fy <= 1.0):
        raise argparse.ArgumentTypeError("focus coordinates must be in [0, 1]")
    return (fx, fy)


def _resolve_seed(value):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, Integral):
        raise StudioError("seed must be a nonnegative integer")
    seed = int(value)
    if seed < 0:
        raise StudioError("seed must be a nonnegative integer")
    return seed


@functools.lru_cache(maxsize=1)
def _rembg_session():
    """Build the rembg model session once per process."""

    from rembg import new_session

    return new_session(CUTOUT_MODEL_NAME)


def _supports_rembg_session(remove_fn):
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


def _remove_background(source):
    """rembg callback for the shared content-addressed cutout cache.

    The session is built once per process from ``CUTOUT_MODEL_NAME`` and passed
    explicitly.  A ``session_name`` keyword is not part of rembg's ``remove``
    API: it lands in ``**kwargs`` and silently runs rembg's default model
    (bria-rmbg, ~1 GB) instead of the u2net session the cache signature names.
    """

    try:
        from rembg import remove
    except ImportError as exc:
        detail = str(exc).strip() or exc.__class__.__name__
        raise StudioError(f"--bg auto requires rembg: {detail}") from exc
    print(f"  cutting out background ({CUTOUT_MODEL_NAME})", flush=True)
    if _supports_rembg_session(remove):
        cut = remove(source, session=_rembg_session())
    else:
        # Ancient rembg releases without a session argument use their default.
        cut = remove(source)
    if not isinstance(cut, Image.Image):
        cut = Image.fromarray(np.asarray(cut))
    return refine_cutout(cut.convert("RGBA"), source)


def _parse_args(argv):
    parser = _ArgumentParser(allow_abbrev=False)
    parser.add_argument("image", nargs="?")
    parser.add_argument("-o", "--out", default=None,
                        help="output .mp4, or .png with --still/--sheet")
    parser.add_argument("--preset", default=None,
                        help="render preset name from presets/ or a JSON file")
    parser.add_argument("--still", type=float, default=None,
                        help="write one PNG frame at SECONDS instead of a video")
    parser.add_argument("--sheet", action="store_true",
                        help="write a three-up PNG contact sheet instead of a video")
    parser.add_argument("--seconds", type=float, default=10.0,
                        help="requested duration in seconds (default: 10)")
    parser.add_argument("--frames", type=int, default=0,
                        help="0 = full loop; other counts are previews unless they equal the full loop")
    parser.add_argument("--workers", type=_workers_arg, default=0,
                        help="frame render threads: 0 = pick automatically, 1 = serial")
    parser.add_argument("--seed", type=_seed_arg, default=1234,
                        help="deterministic particle/shimmer/grain seed (default: 1234)")
    parser.add_argument("--margin", type=float, default=0.06,
                        help="subject fit margin, 0 <= margin < 1 (default: 0.06)")
    parser.add_argument("--safe-area", choices=["on", "off"], default="on",
                        help="fit inside the asymmetric Instagram safe area (default: on)")
    parser.add_argument("--crf", type=int, default=18,
                        help="H.264 constant rate factor, 0..51 (default: 18)")
    parser.add_argument("--preview", default="", help="write PNG previews here")
    parser.add_argument("--bg", choices=["key", "auto"], default="key",
                        help="key = assume black background; auto = remove background (rembg)")
    parser.add_argument("--reveal", type=float, default=0.0,
                        help="one-shot reveal intro in seconds; 0 = off (default: 0)")
    parser.add_argument("--focus", type=_focus_arg, default=(0.5, 0.36),
                        help="reveal origin FX,FY in [0, 1] (default: 0.5,0.36)")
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
    add_look_arguments(parser)
    preset_source = apply_preset(parser, argv, style="glyph")
    args = parser.parse_args(argv)
    args.preset_source = preset_source
    return args


def _resolve_output(args) -> Path:
    if args.out:
        return Path(args.out)
    if args.still is not None:
        return Path("out/still.png")
    if args.sheet:
        return Path("out/sheet.png")
    return Path("out/reel.mp4")


def _validate_local_args(args):
    seed = _resolve_seed(args.seed)
    reveal = float(args.reveal)
    if not math.isfinite(reveal) or not 0.0 <= reveal <= 60.0:
        raise StudioError("--reveal must be a finite number from 0 to 60")
    if args.still is not None:
        still = float(args.still)
        if not math.isfinite(still) or still < 0.0:
            raise StudioError("--still must be a finite number of seconds >= 0")
    if args.still is not None and args.sheet:
        raise StudioError("--still and --sheet are mutually exclusive")
    png_mode = args.still is not None or args.sheet
    if png_mode and args.preview:
        raise StudioError("--preview cannot be combined with --still or --sheet")
    if png_mode and getattr(args, "draft", False):
        raise StudioError("--draft is video-only")
    if args.preview:
        preview = Path(args.preview)
        if preview.exists() and not preview.is_dir():
            raise StudioError("preview path is not a directory")
    cover = str(getattr(args, "cover", "") or "").strip().lower()
    if cover not in {"", "off", "auto"}:
        try:
            cover_seconds = float(cover)
        except ValueError as exc:
            raise StudioError("--cover must be auto or a nonnegative number of seconds") from exc
        if not math.isfinite(cover_seconds) or cover_seconds < 0:
            raise StudioError("--cover must be auto or a nonnegative number of seconds")
    output = _resolve_output(args)
    suffix = ".png" if png_mode else ".mp4"
    if output.suffix.lower() != suffix:
        raise StudioError(f"output must have a {suffix} suffix")
    if output.exists() and output.is_dir():
        raise StudioError("output path is a directory")
    output = unique_output_path(
        output,
        overwrite=bool(getattr(args, "overwrite", False)),
        caption=bool(args.caption),
    )
    if not args.image:
        raise StudioError("image not found: choose a photo")
    source = Path(args.image)
    if not source.is_file():
        raise StudioError(f"image not found: {source}")
    args.out = str(output)
    return seed


def _look_source(value):
    """Describe where a look came from without leaking an absolute path."""
    if not value:
        return {"preset": None, "file": None}
    candidate = Path(value)
    if candidate.suffix.lower() == ".json" or candidate.exists():
        return {"preset": None, "file": candidate.name}
    return {"preset": str(value), "file": None}


def _parallel_frames(context, frame_count, workers):
    """Yield frames in index order, rendering up to ``workers`` of them at once.

    Rendering is a pure function of (index, context): no effect module keeps
    module-level state and every random generator is seeded locally, so the pool
    only changes scheduling.  At most ``workers`` frames are in flight, which
    bounds the finished-frame backlog instead of materialising the whole video.
    """

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
    in_flight = collections.deque()
    try:
        remaining = iter(range(frame_count))
        for index in remaining:
            in_flight.append(pool.submit(render_frame, index, context))
            if len(in_flight) >= workers:
                break
        while in_flight:
            frame = in_flight.popleft().result()
            following = next(remaining, None)
            if following is not None:
                in_flight.append(pool.submit(render_frame, following, context))
            yield frame
    finally:
        # A consumer that stops early (cancel, ffmpeg failure) must not leave
        # render threads running behind the error path.
        pool.shutdown(wait=True, cancel_futures=True)


def _frame_iterator(
    context, frame_count, preview_dir, performance=None, prefix="",
    draft_size=None, workers=1,
):
    preview_dir = Path(preview_dir) if preview_dir else None
    if preview_dir is not None:
        preview_dir.mkdir(parents=True, exist_ok=True)
    preview_frames = {
        int(frame_count * 0.2),
        int(frame_count * 0.5),
        int(frame_count * 0.8),
    }
    workers = max(1, int(workers or 1))
    frames = (
        _parallel_frames(context, frame_count, workers)
        if workers > 1 and frame_count > 1
        else (render_frame(index, context) for index in range(frame_count))
    )
    started = time.perf_counter()
    # Report the first frame immediately, then at most every PROGRESS_SECONDS so
    # a fast render does not pay a pipe write per frame while a slow one still
    # moves the progress bar continuously instead of every tenth frame.
    last_report = started - PROGRESS_SECONDS
    for index, frame in enumerate(frames):
        if draft_size is not None:
            frame = np.asarray(
                Image.fromarray(frame).resize(draft_size, Image.Resampling.LANCZOS)
            )
        if preview_dir is not None and index in preview_frames:
            name = f"frame_{prefix}_{index:04d}.png" if prefix else f"frame_{index:04d}.png"
            Image.fromarray(frame).save(preview_dir / name)
        now = time.perf_counter()
        if now - last_report >= PROGRESS_SECONDS or index + 1 == frame_count:
            print(f"  frame {index}/{frame_count}", flush=True)
            last_report = now
        yield frame
    if performance is not None:
        elapsed = time.perf_counter() - started
        performance["render_seconds"] = round(elapsed, 3)
        performance["frames_per_second"] = (
            round(frame_count / elapsed, 3) if elapsed > 0 else None
        )


def _still_frame_index(seconds_value, frame_count, fps, *, loop):
    """Map a still time onto a frame; loops wrap, one-shots clamp to the last frame."""
    index = int(round(float(seconds_value) * int(fps)))
    if loop:
        return index % int(frame_count)
    return min(max(index, 0), int(frame_count) - 1)


def _write_still_outputs(args, context):
    """Render the PNG still or three-up sheet and describe it for the sidecar."""
    frame_count = context.timing.frame_count
    loop = context.reveal is None
    if args.still is not None:
        index = _still_frame_index(
            args.still, frame_count, context.timing.fps, loop=loop
        )
        write_png_atomic(Image.fromarray(render_frame(index, context)), args.out)
        return {
            "kind": "still",
            "seconds": float(args.still),
            "frame": index,
            "width": W,
            "height": H,
        }

    times = [context.timing.duration * part for part in (0.2, 0.5, 0.8)]
    indices = [
        _still_frame_index(value, frame_count, context.timing.fps, loop=loop)
        for value in times
    ]
    sheet = Image.new("RGB", (W * len(indices), H))
    for slot, index in enumerate(indices):
        sheet.paste(Image.fromarray(render_frame(index, context)), (slot * W, 0))
    write_png_atomic(sheet, args.out)
    return {
        "kind": "contact_sheet",
        "times": times,
        "frames": indices,
        "width": W * len(indices),
        "height": H,
    }


def _prepare_source(source_path, out, bg, margin, safe_area):
    """Load/cache, orient and fit a source without retaining full-size inputs."""
    cache_key = None
    if bg == "auto":
        cache = CutoutCache(out.parent / "cut_cache")
        rgba, cache_key = cache.get_or_create(source_path, _remove_background)
    else:
        rgba = load_rgba(source_path)
    oriented_size = rgba.size
    rgb, mask, placement = fit_subject(rgba, margin=margin, safe_area=safe_area)
    # Key mode never uses the full-canvas alpha mask for normalization.
    if bg != "auto":
        mask = None
    return rgb, mask, placement, oriented_size, cache_key


def _sidecar(source_info, oriented_size, resolution, context, cache_key, crf,
             requested_frames, look_source=None):
    descriptor = dict(source_info)
    # source_descriptor is portable by contract; defensively remove path aliases
    # so a future implementation cannot leak an absolute local source path.
    for key in ("path", "absolute_path", "source_path"):
        descriptor.pop(key, None)
    descriptor["oriented_size"] = [int(oriented_size[0]), int(oriented_size[1])]
    normalization = context.normalization
    look = context.look
    reveal = context.reveal
    engine_path = Path(__file__)
    shared_path = engine_path.with_name("studio_common.py")
    return {
        "engine": "ascii_reel",
        "style": "glyph",
        "version": ENGINE_VERSION,
        "engine_version": ENGINE_VERSION,
        "engine_sha256": file_sha256(engine_path),
        "shared_sha256": file_sha256(shared_path),
        "font": dict(context.font) if context.font is not None else None,
        "source": descriptor,
        "seed": context.seed,
        "resolved_seed": context.seed,
        "seed_use": {
            "particles": "numpy.default_rng(seed), resolved once",
            "shimmer": "precomputed seed phases with integer cycles",
            "grain": "SplitMix64(seed + frame_index), float32 field",
        },
        "requested_seconds": resolution["requested_seconds"],
        "resolved_seconds": resolution["resolved_seconds"],
        "requested_frames": int(requested_frames),
        "frames": int(resolution["frames"]),
        "resolved_frames": resolution["frames"],
        "is_full": resolution["is_full"],
        "render_kind": resolution["render_kind"],
        "fps": context.timing.fps,
        "width": W,
        "height": H,
        "bg": context.settings.bg,
        "margin": context.settings.margin,
        "safe_area": context.settings.safe_area,
        "safe_area_bounds": {
            "top_fraction": SAFE_TOP,
            "bottom_fraction": 1.0 - SAFE_BOTTOM,
            "y0": round(SAFE_TOP * H),
            "y1": round(SAFE_BOTTOM * H),
        },
        "placement": dict(context.settings.placement),
        "normalization": {
            "lo": normalization.lo,
            "hi": normalization.hi,
            "sample_count": normalization.sample_count,
            "sample_source": normalization.sample_source,
            "min": normalization.minimum,
            "max": normalization.maximum,
            "mean": normalization.mean,
            "std": normalization.std,
        },
        "cache_key": cache_key,
        "cache_version": CUTOUT_CACHE_VERSION if cache_key is not None else None,
        "cache_algorithm_version": (
            cutout_cache_signature() if cache_key is not None else None
        ),
        "crf": int(crf),
        "dependencies": dependency_versions(),
        "look": look.as_dict(),
        "look_source": dict(look_source or {}),
        "beat": (
            {
                "bpm": context.beat.bpm,
                "beats": context.beat.beats,
                "beats_per_bar": context.beat.beats_per_bar,
                "audio": context.beat.audio,
                "front": look.front,
                "flash": look.beat_flash,
            }
            if context.beat is not None else None
        ),
        "depth": (
            {
                "focus": context.depth.focus,
                "strength": context.depth.strength,
                "motion_cycles": look.depth_cycles,
                "preprocess": look.depth_preprocess,
                "defocus": look.depth_defocus,
                "model": Path(look.depth_model).name if look.depth_model else None,
                "env": bool(not look.depth_model and os.environ.get(depth_mod.DEPTH_MODEL_ENV)),
                "cache": context.depth_cache,
            }
            if context.depth is not None else None
        ),
        "texture": {"mode": look.texture, "amount": look.texture_amount},
        "print": (
            {
                "mode": look.print_mode, "paper": list(look.paper),
                "ink_order": [list(ink) for ink in look.inks],
                "inks": [list(ink) for ink in look.inks],
                "screen_period": look.screen_period,
                "screen_angles": list(look.screen_angles),
                "misregistration": look.misregistration,
                "grain": look.print_grain, "boil": look.print_boil,
                "edges": look.print_edges,
                "double_line": look.print_double_line,
                "gold_leaf": look.gold_leaf,
                "frame": look.frame,
                "gold_leaf_seed": (
                    postfx.gold_leaf_seed(context.seed)
                    if look.gold_leaf else None
                ),
                "gold_leaf_seed_derivation": (
                    postfx.GOLD_LEAF_SEED_DERIVATION
                    if look.gold_leaf else None
                ),
                "thermal": (
                    postfx.thermal_record(
                        W, H, context.seed,
                        thermal_width=look.thermal_width,
                        thermal_length=look.thermal_length,
                        thermal_dither=look.thermal_dither,
                        thermal_fade=look.thermal_fade,
                        thermal_stamp=look.thermal_stamp,
                        boil=look.print_boil,
                        frame_count=context.timing.frame_count,
                        fps=context.timing.fps,
                    )
                    if look.print_mode == "thermal" else None
                ),
            }
            if (look.print_mode != "off" or look.print_edges
                or look.print_double_line or look.gold_leaf) else None
        ),
        "textmode": (
            {
                "mode": look.textmode,
                "cols": look.textmode_cols,
                "rows": postfx.textmode_grid(
                    look.textmode, look.textmode_cols, W, H
                )[0],
                "palette": postfx.resolve_textmode_palette(
                    look.textmode, look.textmode_palette
                ),
                "resolution": [W, H],
                "grid": list(postfx.textmode_grid(
                    look.textmode, look.textmode_cols, W, H
                )[1:]),
            }
            if look.textmode != "off" else None
        ),
        "signal": (
            {"mode": look.signal, "strength": look.signal_strength}
            if look.signal != "off" else None
        ),
        "glyph_set": {
            "name": look.glyph_set,
            "fallback": (
                context.glyph_pack.fallback
                if context.glyph_pack is not None else None
            ),
            "warning": (
                context.glyph_pack.warning
                if context.glyph_pack is not None else None
            ),
            "braille_dither": look.braille_dither,
        },
        "frame": {
            "style": look.frame, "plate": look.plate,
            "typography": look.typography, "cover": look.cover,
        },
        "accent": (
            {
                "name": look.accent, "seconds": look.accent_seconds,
                "position": look.accent_position,
            }
            if look.accent != "off" else None
        ),
        "atmosphere": (
            atmosphere_mod.describe_atmosphere(context.atmosphere)
            if context.atmosphere is not None else None
        ),
        "palette": context.look.palette or None,
        "overlay": (
            {
                "title": context.overlay.config.title,
                "end_card": context.overlay.config.end_card,
                "mantra": list(context.overlay.config.mantra),
                "hud": context.overlay.config.hud,
                "guides": context.overlay.config.guides,
                "caption": bool(context.overlay.config.caption),
                "caption_path": context.overlay.config.caption_path or None,
                "title_font": (
                    overlay_mod.overlay_font_descriptor(context.overlay.title_font)
                    if context.overlay.title_font is not None else None
                ),
                "mantra_font": (
                    overlay_mod.overlay_font_descriptor(
                        context.overlay.mantra_font, devanagari=True
                    )
                    if context.overlay.mantra_font is not None else None
                ),
                "hud_font": (
                    overlay_mod.overlay_font_descriptor(context.overlay.hud_font)
                    if context.overlay.hud_font is not None else None
                ),
            }
            if context.overlay is not None else None
        ),
        "reveal": {
            "seconds": reveal.seconds if reveal is not None else 0.0,
            "focus": list(reveal.focus) if reveal is not None else None,
            "frames": reveal.frame_count if reveal is not None else 0,
            "seamless_loop": reveal is None and not (
                context.overlay is not None
                and (context.overlay.config.title or context.overlay.config.end_card)
            ),
        },
        "parameters": {
            "aura_cycles": look.aura_cycles,
            "shimmer_cycles": SHIMMER_CYCLES,
            "ember_count": look.spark_count,
            "ember_travel_cycles": "integer per descriptor",
            "ember_wobble_cycles": "integer per descriptor",
            "light_band": "periodized gaussian",
            "camera": {
                "mode": look.camera,
                "zoom": look.zoom,
                "pan_x": look.pan_x,
                "pan_y": look.pan_y,
                "pan_cycles": look.pan_cycles,
            },
            "grid": {
                "cols": context.grid.cols,
                "rows": context.grid.rows,
                "cell_width": context.grid.cell_width,
                "cell_height": context.grid.cell_height,
            },
            "focus": None,
            "levels": None,
        },
    }


def _write_cover(context, out: Path, *, overwrite: bool) -> Path | None:
    """Write the requested cover still; auto picks the sharpest sampled frame."""
    value = str(getattr(context.look, "cover", "off") or "off").strip().lower()
    if value in {"", "off", "none", "false"}:
        return None
    frame_count = context.timing.frame_count
    if value == "auto":
        indexes = sorted({
            max(0, min(frame_count - 1, frame_count // 5)),
            max(0, min(frame_count - 1, frame_count // 2)),
            max(0, min(frame_count - 1, (4 * frame_count) // 5)),
        })
        candidates = [(index, render_frame(index, context)) for index in indexes]
        index = frame_mod.choose_cover(candidates)
    else:
        try:
            seconds = float(value)
        except (TypeError, ValueError) as exc:
            raise StudioError("--cover must be auto or a number of seconds") from exc
        if not math.isfinite(seconds) or seconds < 0:
            raise StudioError("--cover must be auto or a nonnegative number of seconds")
        index = _still_frame_index(
            seconds, frame_count, context.timing.fps,
            loop=context.reveal is None,
        )
    target = unique_output_path(
        out.with_name(f"{out.stem}_cover.png"),
        overwrite=overwrite,
    )
    write_png_atomic(Image.fromarray(render_frame(index, context)), target)
    print("wrote", target)
    return target


def _write_caption(args, out: Path) -> None:
    """Write the optional caption block beside a successful output."""
    if not args.caption:
        return
    text = overlay_mod.caption_block(
        title=args.title, caption=args.caption,
        mantra=args.mantra, source=Path(args.image).name,
    )
    overlay_mod.write_caption(out.with_suffix(".caption.txt"), text)


def main(argv=None):
    try:
        args = _parse_args(argv)
        if args.list_looks:
            print(format_look_list())
            return 0
        look = look_from_values(vars(args))
        seed = _validate_local_args(args)
        out = Path(args.out)
        if look.depth == "on":
            model = look.depth_model or os.environ.get(depth_mod.DEPTH_MODEL_ENV, "")
            if not model:
                raise StudioError(
                    "depth model not configured: pass --depth-model PATH "
                    f"or set {depth_mod.DEPTH_MODEL_ENV}"
                )
            if not Path(model).is_file():
                raise StudioError(f"depth model not found: {Path(model).name}")
        audio_beats = None
        if look.audio:
            if float(args.reveal) <= 0:
                raise StudioError(
                    "--audio requires --reveal SECONDS so the beat timeline is one-shot"
                )
            audio_beats = beat_mod.beats_from_audio(look.audio)
        overlay_cfg = overlay_mod.overlay_config(
            title=args.title,
            end_card=args.end_card,
            mantra=args.mantra,
            hud=args.hud,
            guides=args.guides,
            caption=args.caption,
            caption_path=(
                str(out.with_suffix(".caption.txt")) if args.caption else ""
            ),
        )
        safe_area = args.safe_area == "on"
        png_mode = args.still is not None or args.sheet
        mode = "still" if args.still is not None else "sheet" if args.sheet else "video"
        draft_size = qa.draft_dimensions(W, H) if args.draft else None
        preset_source = getattr(args, "preset_source", None)
        preset_label = "-"
        if preset_source:
            preset_label = preset_source.get("preset") or preset_source.get("file") or "-"
        validate_render_args(
            seconds=args.seconds,
            frames=args.frames,
            margin=args.margin,
            focus=args.focus,
            levels=None,
            crf=args.crf,
            output=args.out,
            output_suffix=".png" if png_mode else ".mp4",
        )
        resolution = resolve_frame_count(seconds=args.seconds, frames=args.frames)
        frame_count = int(resolution["frames"])
        if frame_count <= 0:
            raise StudioError("resolved frame count must be positive")
        workers = (
            default_frame_workers(frame_count) if args.workers == 0
            else max(1, min(args.workers, frame_count))
        )

        # Preflight before opening/processing the image or importing rembg.
        # PNG stills never touch the encoder, so they do not need ffmpeg.
        ffmpeg = ffprobe = None
        if not png_mode:
            ffmpeg, ffprobe = require_ffmpeg()

        print(
            "config: "
            f"engine=ascii_reel style=glyph mode={mode} frames={frame_count} "
            f"seconds={float(resolution['resolved_seconds']):.6f} "
            f"render={resolution['render_kind']} full={resolution['is_full']} "
            f"size={W}x{H} fps={FPS} seed={seed} bg={args.bg} "
            f"margin={args.margin:g} safe_area={args.safe_area} crf={args.crf} "
            f"look={look.glow} camera={look.camera} reveal={float(args.reveal):g} "
            f"depth={look.depth} texture={look.texture} beat={look.bpm:g} "
            f"preset={preset_label}",
            flush=True,
        )

        out.parent.mkdir(parents=True, exist_ok=True)

        # Key mode enters through load_rgba; auto mode delegates oriented loading
        # to CutoutCache.  Both paths feed full-resolution RGBA directly to the
        # shared safe-area fit without a duplicate fitted-image cache file.
        rgb, mask, placement, oriented_size, cache_key = _prepare_source(
            args.image, out, args.bg, args.margin, safe_area
        )
        # Hash/decode source metadata before allocating the static render arrays,
        # so the descriptor's temporary full-size image cannot overlap them.
        source_info = source_descriptor(args.image)
        depth_map = None
        depth_cache = None
        if look.depth == "on":
            model = look.depth_model or os.environ.get(depth_mod.DEPTH_MODEL_ENV, "")
            model_hash = file_sha256(Path(model))
            depth_cache = depth_mod.depth_cache_key(
                source_info["sha256"], model_hash, look.depth_preprocess
            )
            depth_map = depth_mod.cached_depth(
                rgb, model, out.parent / "depth_cache",
                source_hash=source_info["sha256"], model_hash=model_hash,
                preprocess=look.depth_preprocess,
            )
        context = build_context(
            rgb,
            frame_count=frame_count,
            seed=seed,
            fps=FPS,
            bg=args.bg,
            margin=args.margin,
            safe_area=safe_area,
            placement=placement,
            mask=mask,
            look=look,
            reveal_seconds=args.reveal,
            focus=args.focus,
            overlay=overlay_cfg,
            audio_beats=audio_beats,
            depth_map=depth_map,
            depth_cache=depth_cache,
        )
        warnings = qa.collect_warnings(
            metrics={
                "mean": context.normalization.mean,
                "contrast": context.normalization.std,
                "black_fraction": 0.0,
                "safe_area_brightness": context.normalization.mean,
            },
            font=context.font,
            placement=context.settings.placement,
            preset=preset_source,
        )
        for warning in warnings:
            print(f"warning: {warning}", flush=True)
        # RenderContext owns a detached source copy and resolved metadata.  Drop
        # all full-canvas/source/cache working references before frame iteration.
        rgb = None
        mask = None
        placement = None

        if png_mode:
            still_started = time.perf_counter()
            still_info = _write_still_outputs(args, context)
            still_elapsed = time.perf_counter() - still_started
            still_resolution = dict(resolution)
            still_resolution["render_kind"] = (
                "still" if mode == "still" else "contact_sheet"
            )
            still_resolution["is_full"] = False
            sidecar = _sidecar(
                source_info, oriented_size, still_resolution, context, cache_key,
                args.crf, args.frames, _look_source(args.look),
            )
            sidecar["preset"] = dict(preset_source) if preset_source else None
            sidecar["warnings"] = warnings
            sidecar["output"] = still_info
            sidecar["performance"] = {
                "render_seconds": round(still_elapsed, 3),
                "frames_per_second": (
                    round(1.0 / still_elapsed, 3) if still_elapsed > 0 else None
                ),
            }
            write_json_atomic(out.with_suffix(".json"), sidecar)
            _write_caption(args, out)
            print("wrote", out)
            return 0

        sidecar = _sidecar(
            source_info, oriented_size, resolution, context, cache_key, args.crf,
            args.frames, _look_source(args.look),
        )
        sidecar["preset"] = dict(preset_source) if preset_source else None
        sidecar["warnings"] = warnings
        sidecar["draft"] = bool(args.draft)
        if draft_size is not None:
            sidecar["output_size"] = list(draft_size)
        performance: dict[str, object] = {}
        sidecar["performance"] = performance

        # The shared encoder owns temporary files, process cleanup, verification
        # and the transactional MP4/sidecar pair commit.
        output_width, output_height = draft_size or (W, H)
        encode_video(
            out,
            _frame_iterator(
                context, frame_count, args.preview, performance, prefix=out.stem,
                draft_size=draft_size, workers=workers,
            ),
            frame_count,
            fps=FPS,
            width=output_width,
            height=output_height,
            crf=args.crf,
            ffmpeg=ffmpeg,
            ffprobe=ffprobe,
            sidecar_path=out.with_suffix(".json"),
            sidecar_data=sidecar,
        )
        _write_caption(args, out)
        _write_cover(context, out, overwrite=bool(args.overwrite))
        print("wrote", out)
        return 0
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        return 130
    except Exception as exc:
        message = str(exc).strip() or exc.__class__.__name__
        print(f"error: {message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
