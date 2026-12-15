"""Procedural engraving textures: hatch, ordered dither, stipple, duotone.

Pure numpy layers for the glyph engine.  Every generator takes the glyph grid
geometry explicitly (``rows``/``cols`` of cells and their pixel size) and
returns a full-resolution float32 ink field clipped to 0..1.  Nothing here
imports the engine, OpenCV, or Tk.

The ``ramp`` mode deliberately returns a quantized reference grayscale derived
from cell luminance rather than procedural ink: it is the tonal baseline that
the other modes are compared against.  ``glyph+hatch`` modulates cross-hatch by
that reference ramp so the texture tracks glyph brightness.
"""

from __future__ import annotations

import numbers

import numpy as np

from studio_common import StudioError


TEXTURES = ("ramp", "hatch", "dither", "stipple", "glyph+hatch")

_RAMP_LEVELS = 10
_BAYER_ORDER = 4
_CROSS_LUMINANCE = 0.5


# ----------------------------------------------------------------------------
# Ordered threshold fields
# ----------------------------------------------------------------------------

def bayer_matrix(order: int = 4) -> np.ndarray:
    """Return a normalized ordered Bayer threshold matrix (float32, 0..1).

    Entry ``i`` of the ``2**order`` square is ``(i + 0.5) / n**2`` so a full
    tile turns on exactly ``i`` thresholds and each tile covers the range
    evenly without touching 0 or 1.  The recursion is deterministic.
    """
    if not _is_int(order) or not 1 <= int(order) <= 8:
        raise StudioError("bayer order must be an integer from 1 to 8")
    order = int(order)
    matrix = np.zeros((1, 1), dtype=np.int32)
    for _ in range(order):
        matrix = np.block(
            [
                [4 * matrix, 4 * matrix + 2],
                [4 * matrix + 3, 4 * matrix + 1],
            ]
        )
    size = 1 << order
    return np.asarray((matrix + 0.5) / (size * size), dtype=np.float32)


def blue_noise_field(shape: tuple[int, int], seed: int = 0) -> np.ndarray:
    """Return a deterministic decorrelated hash-noise threshold field (0..1).

    The value at each pixel is a pure integer hash of ``(x, y, seed)``; there
    is no RNG object or per-call state, so repeated calls and worker processes
    produce identical fields.
    """
    if not isinstance(shape, (tuple, list)) or len(shape) != 2:
        raise StudioError("blue noise shape must be two positive integers")
    if not all(_is_int(value) and int(value) > 0 for value in shape):
        raise StudioError("blue noise shape must be two positive integers")
    if not _is_int(seed):
        raise StudioError("seed must be an integer")

    height, width = int(shape[0]), int(shape[1])
    xs = np.arange(width, dtype=np.uint32)[None, :]
    ys = np.arange(height, dtype=np.uint32)[:, None]
    # Fold the whole integer seed (including high bits) into a 32-bit salt so
    # seeds that differ only above bit 31 still produce different fields.
    folded = int(seed) & 0xFFFFFFFFFFFFFFFF
    folded ^= folded >> 33
    folded = (folded * 0xFF51AFD7ED558CCD) & 0xFFFFFFFFFFFFFFFF
    folded ^= folded >> 33
    salt = np.uint32(folded & 0xFFFFFFFF)
    hashed = xs * np.uint32(0x9E3779B1) ^ ys * np.uint32(0x85EBCA77) ^ salt
    hashed ^= hashed >> np.uint32(16)
    hashed *= np.uint32(0x7FEB352D)
    hashed ^= hashed >> np.uint32(15)
    hashed *= np.uint32(0x846CA68B)
    hashed ^= hashed >> np.uint32(16)
    # Keep the top 24 bits so the float32 result is strictly below 1.
    return np.asarray(hashed >> np.uint32(8), dtype=np.float32) * np.float32(
        1.0 / 16777216.0
    )


# ----------------------------------------------------------------------------
# Ink layers
# ----------------------------------------------------------------------------

def hatch_layer(
    lum,
    gx,
    gy,
    *,
    rows,
    cols,
    cell_w,
    cell_h,
    spacing=4.0,
    threshold=0.04,
) -> np.ndarray:
    """Cross-hatch ink whose density follows luminance and angle the gradient.

    Lines run along the dominant gradient direction quantized to 0/45/90/135
    degrees; flat cells (gradient magnitude ``<= threshold``) use horizontal
    lines.  A second, perpendicular family fades in above mid luminance to
    make a true cross-hatch.  Ink is returned at pixel scale and increases
    monotonically with luminance when the gradient is flat.
    """
    rows, cols, cell_w, cell_h = _validate_grid(rows, cols, cell_w, cell_h)
    lum = np.clip(_field("lum", lum, rows, cols), 0.0, 1.0)
    gx = _field("gx", gx, rows, cols)
    gy = _field("gy", gy, rows, cols)
    spacing = _positive_float("spacing", spacing)
    threshold = _nonnegative_float("threshold", threshold)

    magnitude = np.hypot(gx, gy)
    octant = np.rint(np.arctan2(gy, gx) / (np.pi * 0.25)).astype(np.int32) % 4
    cos = np.asarray([1.0, np.sqrt(0.5), 0.0, -np.sqrt(0.5)], dtype=np.float32)[octant]
    sin = np.asarray([0.0, np.sqrt(0.5), 1.0, np.sqrt(0.5)], dtype=np.float32)[octant]
    flat = magnitude <= threshold
    cos = np.where(flat, np.float32(1.0), cos)
    sin = np.where(flat, np.float32(0.0), sin)

    duty = _expand(lum, cell_w, cell_h)
    ink = _line_ink(
        _project(cos, sin, rows, cols, cell_w, cell_h), duty, spacing
    )

    cross = np.clip(2.0 * (lum - _CROSS_LUMINANCE), 0.0, 1.0)
    if float(cross.max()) > 0.0:
        second = _line_ink(
            _project(-sin, cos, rows, cols, cell_w, cell_h),
            _expand(cross, cell_w, cell_h),
            spacing,
        )
        ink = 1.0 - (1.0 - ink) * (1.0 - second)
    return np.asarray(np.clip(ink, 0.0, 1.0), dtype=np.float32)


def dither_layer(lum, *, rows, cols, cell_w, cell_h, levels=2) -> np.ndarray:
    """Ordered Bayer dithering of cell luminance, returned as 0..1 ink."""
    rows, cols, cell_w, cell_h = _validate_grid(rows, cols, cell_w, cell_h)
    if not _is_int(levels) or not 2 <= int(levels) <= 32:
        raise StudioError("levels must be an integer from 2 to 32")
    lum = np.clip(_field("lum", lum, rows, cols), 0.0, 1.0)

    height, width = rows * cell_h, cols * cell_w
    threshold = _bayer_tile(height, width)
    step = int(levels) - 1
    target = _expand(lum, cell_w, cell_h) * step
    base = np.floor(target)
    fraction = target - base
    out = (base + (fraction > threshold)) / step
    np.clip(out, 0.0, 1.0, out=out)
    return np.asarray(out, dtype=np.float32)


def stipple_layer(lum, *, rows, cols, cell_w, cell_h, seed=0) -> np.ndarray:
    """Stipple dots whose density follows luminance, deterministic per seed."""
    rows, cols, cell_w, cell_h = _validate_grid(rows, cols, cell_w, cell_h)
    if not _is_int(seed):
        raise StudioError("seed must be an integer")
    lum = np.clip(_field("lum", lum, rows, cols), 0.0, 1.0)

    height, width = rows * cell_h, cols * cell_w
    block = max(1, min(cell_w, cell_h) // 3)
    dot_h = (height + block - 1) // block
    dot_w = (width + block - 1) // block
    dots = (
        _upsample_nearest(lum, dot_h, dot_w)
        > blue_noise_field((dot_h, dot_w), int(seed))
    ).astype(np.float32)
    ys = np.arange(height) // block
    xs = np.arange(width) // block
    return np.asarray(dots[np.ix_(ys, xs)], dtype=np.float32)


def render_texture(
    mode, lum, gx, gy, *, rows, cols, cell_w, cell_h, seed=0
) -> np.ndarray:
    """Dispatch one full-canvas ink layer for a named texture mode.

    ``ramp`` returns the quantized reference grayscale (glyph tone with no
    procedural ink).  ``hatch`` and ``glyph+hatch`` use ``gx``/``gy``; the
    latter modulates cross-hatch by the reference ramp.  ``dither`` and
    ``stipple`` use luminance only and ignore gradients.  Unknown modes raise
    :class:`studio_common.StudioError`.
    """
    if not isinstance(mode, str) or mode not in TEXTURES:
        raise StudioError(f"unknown texture mode: {mode!r}")
    rows, cols, cell_w, cell_h = _validate_grid(rows, cols, cell_w, cell_h)
    lum = np.clip(_field("lum", lum, rows, cols), 0.0, 1.0)

    if mode == "ramp":
        return _ramp_field(lum, rows, cols, cell_w, cell_h)
    if mode == "dither":
        return dither_layer(
            lum, rows=rows, cols=cols, cell_w=cell_w, cell_h=cell_h
        )
    if mode == "stipple":
        return stipple_layer(
            lum, rows=rows, cols=cols, cell_w=cell_w, cell_h=cell_h, seed=seed
        )

    gx = _field("gx", gx, rows, cols)
    gy = _field("gy", gy, rows, cols)
    ink = hatch_layer(
        lum,
        gx,
        gy,
        rows=rows,
        cols=cols,
        cell_w=cell_w,
        cell_h=cell_h,
    )
    if mode == "hatch":
        return ink
    ramp = _ramp_field(lum, rows, cols, cell_w, cell_h)
    return np.asarray(np.clip(ink * (0.5 + 0.5 * ramp), 0.0, 1.0), dtype=np.float32)


# ----------------------------------------------------------------------------
# Colour
# ----------------------------------------------------------------------------

def duotone(
    ink: np.ndarray,
    dark=(0.05, 0.04, 0.04),
    light=(1.0, 0.93, 0.80),
) -> np.ndarray:
    """Map an ink field 0..1 to an engraving duotone RGB image (H, W, 3)."""
    ink = np.asarray(ink, dtype=np.float32)
    if ink.ndim != 2:
        raise StudioError("ink must be a 2D array")
    if not np.all(np.isfinite(ink)):
        raise StudioError("ink must contain only finite values")
    dark = _colour("dark", dark)
    light = _colour("light", light)
    amount = np.clip(ink, 0.0, 1.0)[..., None]
    out = dark + amount * (light - dark)
    return np.asarray(np.clip(out, 0.0, 1.0), dtype=np.float32)


def blend(glyph_rgb: np.ndarray, ink: np.ndarray, amount: float) -> np.ndarray:
    """Add ink-scaled light over glyph RGB (0..1); amount 0 is an identity.

    ``amount`` is clipped to 0..1.  The combination is ``glyph + amount *
    ink * (1 - glyph)``: ink 0 leaves the glyph pixel untouched, ink 1 lifts it
    fully to white.  Only the output and one light temporary are allocated at
    full canvas size.
    """
    glyph = np.asarray(glyph_rgb, dtype=np.float32)
    if glyph.ndim != 3 or glyph.shape[2] != 3:
        raise StudioError("glyph_rgb must be an (H, W, 3) array")
    if not np.all(np.isfinite(glyph)):
        raise StudioError("glyph_rgb must contain only finite values")
    ink = np.asarray(ink, dtype=np.float32)
    if ink.shape != glyph.shape[:2]:
        raise StudioError("ink must match the glyph height and width")
    if not np.all(np.isfinite(ink)):
        raise StudioError("ink must contain only finite values")
    amount = _finite_float("amount", amount)
    amount = min(max(amount, 0.0), 1.0)

    out = np.array(glyph, dtype=np.float32, copy=True)
    if amount > 0.0:
        light = 1.0 - out
        light *= np.clip(ink, 0.0, 1.0)[..., None]
        light *= np.float32(amount)
        out += light
        np.clip(out, 0.0, 1.0, out=out)
    return out


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------

def _is_int(value) -> bool:
    return isinstance(value, numbers.Integral) and not isinstance(value, bool)


def _validate_grid(rows, cols, cell_w, cell_h):
    for name, value in (
        ("rows", rows),
        ("cols", cols),
        ("cell_w", cell_w),
        ("cell_h", cell_h),
    ):
        if not _is_int(value) or int(value) < 1:
            raise StudioError(f"{name} must be a positive integer")
    return int(rows), int(cols), int(cell_w), int(cell_h)


def _field(name, value, rows, cols):
    array = np.asarray(value, dtype=np.float32)
    if array.shape != (rows, cols):
        raise StudioError(f"{name} must be a ({rows}, {cols}) float array")
    if not np.all(np.isfinite(array)):
        raise StudioError(f"{name} must contain only finite values")
    return array


def _positive_float(name, value):
    value = _nonnegative_float(name, value)
    if value <= 0.0:
        raise StudioError(f"{name} must be greater than zero")
    return value


def _finite_float(name, value):
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise StudioError(f"{name} must be a finite number")
    value = float(value)
    if not np.isfinite(value):
        raise StudioError(f"{name} must be a finite number")
    return value


def _nonnegative_float(name, value):
    value = _finite_float(name, value)
    if value < 0.0:
        raise StudioError(f"{name} must be a non-negative number")
    return value


def _colour(name, value):
    colour = np.asarray(value, dtype=np.float32).reshape(-1)
    if colour.size != 3 or not np.all(np.isfinite(colour)):
        raise StudioError(f"{name} must be three finite components")
    return colour


def _expand(field, cell_w, cell_h):
    """Repeat each cell value to its pixel block."""
    return np.repeat(np.repeat(field, cell_h, axis=0), cell_w, axis=1)


def _upsample_nearest(field, out_h, out_w):
    rows, cols = field.shape
    ys = (np.arange(out_h, dtype=np.int64) * rows) // out_h
    xs = (np.arange(out_w, dtype=np.int64) * cols) // out_w
    return field[np.ix_(ys, xs)]


def _project(cos, sin, rows, cols, cell_w, cell_h):
    """Projection of global pixel coordinates onto per-cell line directions."""
    height, width = rows * cell_h, cols * cell_w
    x = np.arange(width, dtype=np.float32)[None, :]
    y = np.arange(height, dtype=np.float32)[:, None]
    cos = _expand(cos, cell_w, cell_h)
    sin = _expand(sin, cell_w, cell_h)
    return x * cos + y * sin


def _line_ink(projection, duty, spacing):
    """Pixel-area line coverage; mean coverage tracks ``duty`` monotonically."""
    period = np.remainder(projection, spacing)
    distance = np.abs(period - spacing * 0.5)
    half = duty * (spacing * 0.5)
    low = np.maximum(distance - 0.5, -half)
    high = np.minimum(distance + 0.5, half)
    return np.clip(high - low, 0.0, 1.0)


def _bayer_tile(height, width):
    matrix = bayer_matrix(_BAYER_ORDER)
    size = matrix.shape[0]
    ys = np.arange(height) % size
    xs = np.arange(width) % size
    return matrix[np.ix_(ys, xs)]


def _ramp_field(lum, rows, cols, cell_w, cell_h):
    """Quantized glyph-tone reference grayscale on the pixel canvas."""
    levels = np.float32(_RAMP_LEVELS - 1)
    expanded = _expand(lum, cell_w, cell_h)
    return np.asarray(np.rint(expanded * levels) / levels, dtype=np.float32)


__all__ = [
    "TEXTURES",
    "bayer_matrix",
    "blue_noise_field",
    "hatch_layer",
    "dither_layer",
    "stipple_layer",
    "render_texture",
    "duotone",
    "blend",
]
