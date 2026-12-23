"""Print and signal post effects for the reel pipeline.

Two pure stages run after the glyph/reveal composite and before overlays:

``apply_print`` turns a frame into printed ink on paper -- one-ink halftone,
risograph separations, xerox toner, or posterized flat ink bands -- with
deterministic seeded paper grain and an optional loop-safe paper boil.  It can
also add a luminance-derived contour (optionally double), and a seeded
procedural gold-leaf finish.

``apply_signal`` adds display artifacts -- CRT scanlines, VHS RGB split and a
tracking band, or a green phosphor glow.

Both functions take a uint8 ``(H, W, 3)`` RGB array and return one.  Every
effect is vectorized NumPy: no per-pixel Python loops.  ``"off"`` returns the
input array itself so an unchanged render stays byte-identical.
"""

from __future__ import annotations

import datetime
import hashlib
import math
import numbers

import cv2
import numpy as np

from studio_common import StudioError


PRINT_MODES = ("off", "halftone", "riso", "xerox", "flat", "thermal", "ink")
SIGNAL_MODES = ("off", "scanlines", "vhs", "phosphor")

_LUMA = np.array([0.299, 0.587, 0.114], dtype=np.float32)

# Normalized halftone dot radius that encloses 25 % of a square cell; a disc
# of coverage ``c`` has radius ``sqrt(4c / pi)`` in cell-normalized units.
_HALFTONE_RADIUS = 2.0 / math.sqrt(math.pi)

# A rotated cell-local radius field runs from 0 at the centre to sqrt(2) at a
# corner, so thresholding ``radius / _HALFTONE_RADIUS`` (clipped to 1) grows a
# round dot from the cell centre.

_RISO_OPACITY = 0.88

_XEROX_CONTRAST = 1.85
_XEROX_ROUGHNESS = 0.16
_XEROX_DROPOUT = 0.05

_BAYER4 = (
    np.array(
        [
            [0, 8, 2, 10],
            [12, 4, 14, 6],
            [3, 11, 1, 9],
            [15, 7, 13, 5],
        ],
        dtype=np.float32,
    )
    + 0.5
) / 16.0

#: Minimum paper texture when boiling, so a boil is visible even at ``grain=0``.
_BOIL_FLOOR = 0.018

_PHOSPHOR_TINT = np.array([0.32, 1.0, 0.46], dtype=np.float32)

# ---------------------------------------------------------------------------
# Thermal receipt spike
# ---------------------------------------------------------------------------

THERMAL_DITHERS = ("atkinson", "stucki", "bayer")
_THERMAL_FIELD = np.array([0.045, 0.045, 0.05], dtype=np.float32)
_THERMAL_DOT_COLUMNS = 384
_THERMAL_STAMP_ROWS = 150
_THERMAL_BARCODE = "procedural-60-module"
THERMAL_STAMP_DERIVATION = (
    "date = 2026-01-01 + (seed mod 365) days; "
    "minute = (seed * 0x9E3779B1) mod 1440"
)

#: Minimal 5×7 bitmap font for the receipt stamp (digits, separators, KALI).
_FONT_5X7 = {
    "0": (0b01110, 0b10001, 0b10011, 0b10101, 0b11001, 0b10001, 0b01110),
    "1": (0b00100, 0b01100, 0b00100, 0b00100, 0b00100, 0b00100, 0b01110),
    "2": (0b01110, 0b10001, 0b00001, 0b00010, 0b00100, 0b01000, 0b11111),
    "3": (0b11111, 0b00010, 0b00100, 0b00010, 0b00001, 0b10001, 0b01110),
    "4": (0b00010, 0b00110, 0b01010, 0b10010, 0b11111, 0b00010, 0b00010),
    "5": (0b11111, 0b10000, 0b11110, 0b00001, 0b00001, 0b10001, 0b01110),
    "6": (0b00110, 0b01000, 0b10000, 0b11110, 0b10001, 0b10001, 0b01110),
    "7": (0b11111, 0b00001, 0b00010, 0b00100, 0b01000, 0b01000, 0b01000),
    "8": (0b01110, 0b10001, 0b10001, 0b01110, 0b10001, 0b10001, 0b01110),
    "9": (0b01110, 0b10001, 0b10001, 0b01111, 0b00001, 0b00010, 0b01100),
    ":": (0b00000, 0b00100, 0b00100, 0b00000, 0b00100, 0b00100, 0b00000),
    "/": (0b00001, 0b00010, 0b00010, 0b00100, 0b01000, 0b01000, 0b10000),
    ".": (0b00000, 0b00000, 0b00000, 0b00000, 0b00000, 0b00110, 0b00110),
    " ": (0b00000, 0b00000, 0b00000, 0b00000, 0b00000, 0b00000, 0b00000),
    "K": (0b10001, 0b10010, 0b10100, 0b11000, 0b10100, 0b10010, 0b10001),
    "A": (0b01110, 0b10001, 0b10001, 0b11111, 0b10001, 0b10001, 0b10001),
    "L": (0b10000, 0b10000, 0b10000, 0b10000, 0b10000, 0b10000, 0b11111),
    "I": (0b11111, 0b00100, 0b00100, 0b00100, 0b00100, 0b00100, 0b11111),
}

# ---------------------------------------------------------------------------
# Textmode palettes and grid
# ---------------------------------------------------------------------------

TEXTMODE_MODES = ("off", "teletext", "led")
TEXTMODE_PALETTES = ("auto", "teletext", "amber", "red", "green", "ice")

#: Fixed eight-colour teletext-inspired palette.  Three neutral steps are
#: included so the 8-colour mosaic can carry facial structure; the five
#: saturated entries keep the teletext colour-bar identity.  Exactly eight
#: entries; the stage never invents a ninth colour.
_TELETEXT_PALETTE = np.array(
    [
        [0.0, 0.0, 0.0],
        [0.22, 0.22, 0.22],
        [0.45, 0.45, 0.45],
        [1.0, 1.0, 1.0],
        [1.0, 0.10, 0.05],
        [1.0, 0.85, 0.08],
        [0.10, 0.70, 1.0],
        [0.75, 0.10, 0.70],
    ],
    dtype=np.float32,
)


def _ramp_palette(tint) -> np.ndarray:
    """Black plus seven fixed intensity steps of one LED tint."""
    levels = np.linspace(0.14, 1.0, 7, dtype=np.float32)
    ramp = np.outer(levels, np.asarray(tint, dtype=np.float32))
    return np.vstack([np.zeros((1, 3), dtype=np.float32), ramp]).astype(np.float32)


_TEXTMODE_PALETTES = {
    "teletext": _TELETEXT_PALETTE,
    "amber": _ramp_palette((1.0, 0.68, 0.16)),
    "red": _ramp_palette((1.0, 0.14, 0.06)),
    "green": _ramp_palette((0.36, 1.0, 0.50)),
    "ice": _ramp_palette((0.72, 0.95, 1.0)),
}

#: Teletext uses a 2×3 mosaic inside each 80×50 cell.  The sub-cell grid is
#: what actually gets quantized, so face detail survives the coarse cell grid.
_TELETEXT_SUBCOLS = 2
_TELETEXT_SUBROWS = 3
_TELETEXT_ROWS_AT_80 = 50
_TEXTMODE_DITHER = 0.55
_LED_DOT_RADIUS = 0.56

# Per-plate registration directions; multiplied by the rounded pixel offset.
_REGISTRATION_SIGNS = ((1, 0), (-1, 1), (1, -1))

#: Contour threshold band: high threshold keeps only strong edges, low accepts
#: softer glyph boundaries.  The threshold is a fixed fraction of luminance
#: gradient, never frame-adaptive, so a contour does not jitter between frames.
_EDGE_THRESHOLD_HIGH = 0.10
_EDGE_THRESHOLD_LOW = 0.02

#: Fixed coverage cut points for flat separation.  Paper sits below the first
#: cut; the inks follow in the supplied order up to the darkest.  Fixed values
#: (never per-frame percentiles) keep the posterization stable across frames.
_FLAT_CUTOFFS = {
    1: (0.55,),
    2: (0.55, 0.92),
    3: (0.55, 0.78, 0.92),
}

#: Gold-leaf procedural palette and the seed derivation recorded in sidecars.
_GOLD_DARK = np.array([0.55, 0.38, 0.10], dtype=np.float32)
_GOLD_BRIGHT = np.array([0.98, 0.83, 0.40], dtype=np.float32)
_GOLD_SEED_MULTIPLIER = 0x9E3779B1
_GOLD_SEED_SALT = 0x47C0A11
GOLD_LEAF_SEED_DERIVATION = "gold_seed = (seed * 0x9E3779B1 + 0x47C0A11) mod 2**32"


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _check_frame(frame) -> np.ndarray:
    if not isinstance(frame, np.ndarray):
        raise StudioError("frame must be a uint8 (H, W, 3) RGB array")
    if frame.ndim != 3 or frame.shape[2] != 3:
        raise StudioError("frame must be a uint8 (H, W, 3) RGB array")
    if frame.dtype != np.uint8:
        raise StudioError("frame must have dtype uint8")
    if frame.shape[0] == 0 or frame.shape[1] == 0:
        raise StudioError("frame must have a non-zero height and width")
    return frame


def _number(value, name, *, minimum=None, maximum=None) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise StudioError(f"{name} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise StudioError(f"{name} must be a finite number")
    if minimum is not None and number < minimum:
        raise StudioError(f"{name} must be at least {minimum:g}")
    if maximum is not None and number > maximum:
        raise StudioError(f"{name} must be at most {maximum:g}")
    return number


def _positive_number(value, name) -> float:
    number = _number(value, name)
    if number <= 0.0:
        raise StudioError(f"{name} must be greater than zero")
    return number


def _integer(value, name, *, minimum=None) -> int:
    if isinstance(value, bool) or not isinstance(value, numbers.Integral):
        raise StudioError(f"{name} must be an integer")
    number = int(value)
    if minimum is not None and number < minimum:
        raise StudioError(f"{name} must be at least {minimum}")
    return number


def _rgb_param(value, name) -> np.ndarray:
    try:
        components = tuple(value)
    except TypeError as exc:
        raise StudioError(f"{name} must be three numbers in 0..1") from exc
    if len(components) != 3:
        raise StudioError(f"{name} must be three numbers in 0..1")
    result = []
    for component in components:
        number = _number(component, name)
        if not 0.0 <= number <= 1.0:
            raise StudioError(f"{name} must be three numbers in 0..1")
        result.append(number)
    return np.asarray(result, dtype=np.float32)


def _inks_param(value) -> np.ndarray:
    try:
        entries = tuple(value)
    except TypeError as exc:
        raise StudioError("inks must contain 1 to 3 RGB colours") from exc
    if not 1 <= len(entries) <= 3:
        raise StudioError("inks must contain 1 to 3 RGB colours")
    return np.stack([_rgb_param(entry, "ink") for entry in entries]).astype(np.float32)


def _angles_param(value) -> tuple[float, ...]:
    try:
        entries = tuple(value)
    except TypeError as exc:
        raise StudioError("screen_angles must contain 1 to 3 angles") from exc
    if not 1 <= len(entries) <= 3:
        raise StudioError("screen_angles must contain 1 to 3 angles")
    return tuple(_number(entry, "screen_angles") for entry in entries)


# ---------------------------------------------------------------------------
# Deterministic fields
# ---------------------------------------------------------------------------

def _noise(shape: tuple[int, int], seed, salt: int = 0) -> np.ndarray:
    """Deterministic float32 field in 0..1 from ``(seed, salt)``."""
    sequence = np.random.SeedSequence(
        [
            int(seed) & 0xFFFFFFFFFFFFFFFF,
            int(salt) & 0xFFFFFFFFFFFFFFFF,
        ]
    )
    rng = np.random.default_rng(sequence)
    return rng.random(shape, dtype=np.float32)


def _boil_period(boil: int, frame_count: int, fps: float) -> int:
    """Integer frames per paper-boil state, snapped to a divisor of the clip."""
    if boil <= 0:
        return 1
    period = int(round(float(fps) / float(boil)))
    if period < 1:
        period = 1
    if frame_count <= 1:
        return period
    limit = min(period, frame_count)
    for candidate in range(limit, 0, -1):
        if frame_count % candidate == 0:
            return candidate
    return 1


def _paper_base(shape, paper: np.ndarray, amount: float, seed, salt: int) -> np.ndarray:
    height, width = shape
    base = np.empty((height, width, 3), dtype=np.float32)
    base[:] = paper
    if amount > 0.0:
        field = _noise((height, width), seed, salt + 0x6D2B79F5)
        shade = 1.0 + (field - 0.5) * np.float32(0.60 * amount)
        base *= shade[..., None]
        np.clip(base, 0.0, 1.0, out=base)
    return base


def _screen_radius(shape, period: float, angle: float) -> np.ndarray:
    """Cell-local radius (0 centre .. sqrt(2) corner) of a rotated screen."""
    height, width = shape
    ys = np.arange(height, dtype=np.float32)[:, None]
    xs = np.arange(width, dtype=np.float32)[None, :]
    theta = math.radians(angle)
    cos_a = math.cos(theta)
    sin_a = math.sin(theta)
    u = xs * np.float32(cos_a) + ys * np.float32(sin_a)
    v = -xs * np.float32(sin_a) + ys * np.float32(cos_a)
    fu = u / np.float32(period) - np.floor(u / np.float32(period)) - 0.5
    fv = v / np.float32(period) - np.floor(v / np.float32(period)) - 0.5
    radius = np.sqrt(fu * fu + fv * fv) * 2.0
    return radius


def _halftone_threshold(shape, period: float, angle: float) -> np.ndarray:
    radius = _screen_radius(shape, period, angle)
    threshold = np.minimum(radius / np.float32(_HALFTONE_RADIUS), 1.0)
    return threshold * threshold


def _bayer_tile(shape) -> np.ndarray:
    height, width = shape
    reps_y = (height + 3) // 4
    reps_x = (width + 3) // 4
    return np.tile(_BAYER4, (reps_y, reps_x))[:height, :width]


def _shift_mask(mask: np.ndarray, dy: int, dx: int) -> np.ndarray:
    """Translate a boolean mask, leaving zero (paper) at the exposed edge."""
    height, width = mask.shape
    if dy <= -height or dy >= height or dx <= -width or dx >= width:
        return np.zeros_like(mask)
    out = np.zeros_like(mask)
    src_y = slice(max(0, -dy), height - max(0, dy))
    dst_y = slice(max(0, dy), height - max(0, -dy))
    src_x = slice(max(0, -dx), width - max(0, dx))
    dst_x = slice(max(0, dx), width - max(0, -dx))
    out[dst_y, dst_x] = mask[src_y, src_x]
    return out


def _box_blur(field: np.ndarray, radius: int) -> np.ndarray:
    """Separable edge-padded box blur, vectorized with cumulative sums."""
    radius = int(radius)
    if radius <= 0:
        return field
    kernel = 2 * radius + 1
    padded = np.pad(field, ((0, 0), (radius + 1, radius)), mode="edge")
    cumulative = np.cumsum(padded, axis=1, dtype=np.float32)
    blurred = (cumulative[:, kernel:] - cumulative[:, :-kernel]) / np.float32(kernel)
    padded = np.pad(blurred, ((radius + 1, radius), (0, 0)), mode="edge")
    cumulative = np.cumsum(padded, axis=0, dtype=np.float32)
    return (cumulative[kernel:] - cumulative[:-kernel]) / np.float32(kernel)


def _scanline_factor(height: int, strength: float) -> np.ndarray:
    rows = np.arange(height, dtype=np.int64)
    darkest = min(0.55, 0.34 * float(strength))
    dark = ((rows % 3) == 0).astype(np.float32) * np.float32(darkest)
    return (1.0 - dark)[:, None, None]


def _to_uint8(image: np.ndarray) -> np.ndarray:
    return np.clip(np.rint(image * 255.0), 0.0, 255.0).astype(np.uint8)


def _background_is_dark(frame: np.ndarray) -> bool:
    """True for a dark stage behind a bright subject (keyed devotional art)."""
    edge = np.concatenate((
        frame[0, :, :].reshape(-1, 3),
        frame[-1, :, :].reshape(-1, 3),
        frame[:, 0, :].reshape(-1, 3),
        frame[:, -1, :].reshape(-1, 3),
    )).astype(np.float32) / 255.0
    return bool((edge @ _LUMA).mean() < 0.25)


def _resolve_invert(invert, frame: np.ndarray) -> bool:
    if isinstance(invert, str):
        mode = invert.strip().lower()
        if mode == "auto":
            return _background_is_dark(frame)
        if mode in {"on", "true", "1"}:
            return True
        if mode in {"off", "false", "0", ""}:
            return False
        raise StudioError(f"unknown print invert mode: {invert!r}")
    return bool(invert)


def _coverage(frame: np.ndarray) -> np.ndarray:
    rgb = frame.astype(np.float32) / 255.0
    luminance = rgb @ _LUMA
    return np.clip(1.0 - luminance, 0.0, 1.0)


# ---------------------------------------------------------------------------
# Print modes
# ---------------------------------------------------------------------------

def _halftone(frame, paper_base, ink, period, angle, invert=False):
    coverage = _coverage(frame)
    if invert:
        coverage = 1.0 - coverage
    mask = coverage > _halftone_threshold(coverage.shape, period, angle)
    return np.where(mask[..., None], ink, paper_base).astype(np.float32)


def _ink_weights(frame, paper, inks) -> np.ndarray:
    """Least-squares ink proportions that reproduce each pixel over paper."""
    rgb = frame.astype(np.float32) / 255.0
    luminance = rgb @ _LUMA
    target = (rgb - paper).reshape(-1, 3).astype(np.float64)
    basis = (inks - paper).T.astype(np.float64)
    pinv = np.linalg.pinv(basis)  # (n_inks, 3)
    weights = target @ pinv.T
    # Paper is near white: keep clean highlights clean instead of letting the
    # least-squares projection invent ink where the frame is lighter.
    gate = np.clip((1.0 - luminance - 0.02) / 0.10, 0.0, 1.0)
    weights = np.clip(weights, 0.0, 1.0) * gate.reshape(-1, 1)
    return weights.astype(np.float32).reshape(
        frame.shape[0], frame.shape[1], inks.shape[0]
    )


def _riso(frame, paper_base, paper, inks, period, angles, misregistration):
    weights = _ink_weights(frame, paper, inks)
    pixels = int(round(misregistration))
    if misregistration > 0.0 and pixels == 0:
        pixels = 1
    pixels = min(pixels, 3)
    out = paper_base.copy()
    for index, ink in enumerate(inks):
        angle = float(angles[index % len(angles)])
        threshold = _halftone_threshold(paper_base.shape[:2], period, angle)
        mask = weights[:, :, index] > threshold
        if pixels > 0:
            sign_x, sign_y = _REGISTRATION_SIGNS[index % len(_REGISTRATION_SIGNS)]
            mask = _shift_mask(mask, sign_y * pixels, sign_x * pixels)
        # Multiply-blend a translucent ink so overlapping plates overprint.
        out *= 1.0 + mask.astype(np.float32)[..., None] * (ink - 1.0) * np.float32(_RISO_OPACITY)
    return np.clip(out, 0.0, 1.0)


def _xerox(frame, paper_base, toner, seed, salt, invert=False):
    shape = paper_base.shape[:2]
    rgb = frame.astype(np.float32) / 255.0
    luminance = rgb @ _LUMA
    base_value = np.clip(
        (luminance - 0.5) * np.float32(_XEROX_CONTRAST) + 0.5, 0.0, 1.0
    )
    if invert:
        base_value = 1.0 - base_value
    # Toner roughness belongs on edges, not as speckle in clean paper or solid
    # black: weight the noise by the midtone edge response.
    edge = 4.0 * base_value * (1.0 - base_value)
    rough = _noise(shape, seed, salt + 0x51ED270B) - 0.5
    value = np.clip(
        base_value + rough * np.float32(_XEROX_ROUGHNESS) * edge, 0.0, 1.0
    )
    mask = value < _bayer_tile(shape)
    dropout = _noise(shape, seed, salt + 0x77C3A19D)
    mask &= dropout > np.float32(_XEROX_DROPOUT)
    return np.where(mask[..., None], toner, paper_base).astype(np.float32)


def _flat(frame, paper_base, inks, misregistration, invert=False):
    """Posterize coverage into hard ink bands; no dots, no glow.

    The source luminance is averaged over roughly one glyph cell first: glyph
    art encodes tone as dot density, so per-pixel posterization would collapse
    every midtone to paper or the darkest ink.  Averaging restores the flat
    midtone fields while keeping the final edges hard.
    """
    luminance = np.clip((frame.astype(np.float32) / 255.0) @ _LUMA, 0.0, 1.0)
    radius = max(1, int(round(min(luminance.shape) * 0.003)))
    luminance = _box_blur(luminance, radius)
    coverage = 1.0 - luminance
    if invert:
        coverage = 1.0 - coverage
    cutoffs = _FLAT_CUTOFFS[inks.shape[0]]
    index = np.zeros(coverage.shape, dtype=np.int32)
    for plate, cutoff in enumerate(cutoffs):
        index[coverage >= np.float32(cutoff)] = plate + 1
    pixels = int(round(misregistration))
    if misregistration > 0.0 and pixels == 0:
        pixels = 1
    pixels = min(pixels, 3)
    out = paper_base.copy()
    for plate, ink in enumerate(inks):
        mask = index == plate + 1
        if pixels > 0:
            sign_x, sign_y = _REGISTRATION_SIGNS[plate % len(_REGISTRATION_SIGNS)]
            mask = _shift_mask(mask, sign_y * pixels, sign_x * pixels)
        out[mask] = ink
    return out


def _ink(frame, paper_base, inks):
    """Lay bright glyphs on a black field down as ink on paper.

    Glyph brightness is ink coverage, so anti-aliased character edges stay
    smooth.  With a second ink, saturated warm glyphs (sindoor, hibiscus, the
    tongue) take that colour instead of the first one.
    """
    rgb = frame.astype(np.float32) / 255.0
    peak = rgb.max(axis=2)
    coverage = np.clip(peak * 1.45, 0.0, 1.0)[..., None]
    ink = np.broadcast_to(inks[0], rgb.shape)
    if inks.shape[0] > 1:
        warmth = (rgb[..., 0] - np.maximum(rgb[..., 1], rgb[..., 2])) / np.maximum(peak, 0.05)
        accent = np.clip((warmth - 0.28) / 0.22, 0.0, 1.0)[..., None]
        ink = ink + (inks[1] - ink) * accent
    return paper_base + (ink - paper_base) * coverage


def _edge_mask(luminance, strength):
    """Return (mask, gx, gy, magnitude) for contours at a fixed threshold."""
    height, width = luminance.shape
    if height < 3 or width < 3:
        zeros = np.zeros((height, width), dtype=np.float32)
        return zeros.astype(bool), zeros, zeros, zeros
    gy, gx = np.gradient(luminance)
    magnitude = np.hypot(gx, gy)
    threshold = np.float32(
        _EDGE_THRESHOLD_HIGH
        - (_EDGE_THRESHOLD_HIGH - _EDGE_THRESHOLD_LOW) * float(strength)
    )
    return magnitude > threshold, gx, gy, magnitude


def _double_contour(mask, gx, gy, magnitude, offset):
    """Two parallel contour strokes offset along the local gradient normal."""
    if offset <= 0.0 or not np.any(mask):
        return mask
    height, width = mask.shape
    ys, xs = np.nonzero(mask)
    safe = np.maximum(magnitude[ys, xs], 1e-6)
    dy = np.rint(gy[ys, xs] / safe * np.float32(offset)).astype(np.int64)
    dx = np.rint(gx[ys, xs] / safe * np.float32(offset)).astype(np.int64)
    out = np.zeros_like(mask)
    top = np.clip(ys + dy, 0, height - 1)
    right = np.clip(xs + dx, 0, width - 1)
    out[top, right] = True
    bottom = np.clip(ys - dy, 0, height - 1)
    left = np.clip(xs - dx, 0, width - 1)
    out[bottom, left] = True
    return out


def _contour(image, ink, strength, double_line, source=None):
    """Paint a contour into ``image`` using ``source``'s luminance.

    ``source`` is the pre-print frame: deriving edges from the posterized
    output destroys the internal facial and jewellery edges that never survive
    the flat separation.  The source luminance is box-blurred before the
    gradient so the contour follows subject and silhouette boundaries instead
    of every glyph dot edge; the blur radius is a fixed fraction of the short
    side, so it is stable across frames and resolutions.
    """
    if strength <= 0.0:
        return image
    origin = image if source is None else source.astype(np.float32) / 255.0
    luminance = np.clip(origin @ _LUMA, 0.0, 1.0)
    radius = max(1, int(round(min(luminance.shape) * 0.003)))
    luminance = _box_blur(luminance, radius)
    mask, gx, gy, magnitude = _edge_mask(luminance, strength)
    if double_line > 0.0:
        mask = _double_contour(mask, gx, gy, magnitude, double_line)
    if not np.any(mask):
        return image
    out = image.copy()
    out[mask] = np.asarray(ink, dtype=np.float32)
    return out


def gold_leaf_seed(seed=0) -> int:
    """Derived deterministic seed for the procedural gold-leaf texture."""
    value = _integer(seed, "seed")
    return (value * _GOLD_SEED_MULTIPLIER + _GOLD_SEED_SALT) & 0xFFFFFFFF


def _gold_leaf(image, paper, amount, seed):
    """Deterministic speckled/embossed gold leaf over printed ink fields."""
    height, width = image.shape[:2]
    leaf_seed = gold_leaf_seed(seed)
    fine = _noise((height, width), leaf_seed, 0x1F123BB5)
    radius = max(1, min(height, width) // 64)
    coarse = _box_blur(_noise((height, width), leaf_seed, 0x2A9E3C1D), radius)
    gy, gx = np.gradient(coarse)
    relief = np.clip(
        0.5 + (gx - gy) * np.float32(3.0) + (fine - 0.5) * np.float32(0.35),
        0.0,
        1.0,
    )
    gold = _GOLD_DARK + (_GOLD_BRIGHT - _GOLD_DARK) * relief[..., None]

    distance = np.sqrt(((image - paper.reshape((1, 1, 3))) ** 2).sum(axis=-1))
    ink_gate = np.clip((distance - 0.10) / 0.22, 0.0, 1.0)
    highlight = np.clip(((image @ _LUMA) - 0.68) / 0.25, 0.0, 1.0)
    speckle = 0.60 + 0.40 * fine
    relief_weight = 0.35 + 0.55 * relief
    alpha = np.clip(
        np.float32(amount) * ink_gate * (1.0 - highlight) * speckle * relief_weight,
        0.0,
        1.0,
    )
    return image * (1.0 - alpha[..., None]) + gold * alpha[..., None]


# ---------------------------------------------------------------------------
# Textmode stage
# ---------------------------------------------------------------------------

def textmode_palette(name):
    """Return one fixed textmode palette (8 colours including black)."""
    palette = _TEXTMODE_PALETTES.get(str(name))
    if palette is None:
        raise StudioError(
            "textmode_palette must be one of " + ", ".join(TEXTMODE_PALETTES)
        )
    return palette


def resolve_textmode_palette(mode, palette="auto") -> str:
    """Resolve ``auto`` to teletext's fixed palette or LED amber."""
    if mode not in TEXTMODE_MODES:
        raise StudioError(f"unknown textmode: {mode!r}")
    palette = str(palette)
    if palette not in TEXTMODE_PALETTES:
        raise StudioError(
            "textmode_palette must be one of " + ", ".join(TEXTMODE_PALETTES)
        )
    if mode == "off":
        return "off"
    if palette == "auto":
        return "teletext" if mode == "teletext" else "amber"
    return palette


def textmode_grid(mode, cols=80, width=1080, height=1920):
    """Return ``(rows, subcols, subrows)`` for a textmode render.

    Teletext is 80×50 cells at 80 columns and uses a 2×3 mosaic per cell, so
    the quantized grid is 160×150.  LED uses one portrait dot per grid cell;
    at 64 columns a 1080×1920 canvas gives 64×114 square dots rather than a
    cropped square panel.
    """
    if mode not in TEXTMODE_MODES:
        raise StudioError(f"unknown textmode: {mode!r}")
    if mode == "off":
        return 0, 0, 0
    cols = _integer(cols, "textmode_cols", minimum=1)
    width = _integer(width, "width", minimum=1)
    height = _integer(height, "height", minimum=1)
    if mode == "teletext":
        if cols < 80:
            raise StudioError(
                "teletext needs at least 80 columns for a portrait; "
                "40x24 is title-card only and is not implemented here"
            )
        rows = max(24, int(round(cols * _TELETEXT_ROWS_AT_80 / 80.0)))
        return rows, cols * _TELETEXT_SUBCOLS, rows * _TELETEXT_SUBROWS
    rows = max(8, int(round(cols * height / float(width))))
    return rows, cols, rows


def _textmode_luminance(small):
    """Local-contrast luminance on the reduced grid, deterministic."""
    luma = np.clip(small @ _LUMA, 0.0, 1.0)
    if luma.shape[0] < 16 or luma.shape[1] < 16:
        return luma
    clahe = cv2.createCLAHE(clipLimit=4.0, tileGridSize=(8, 8))
    enhanced = clahe.apply((luma * 255.0).astype(np.uint8))
    return enhanced.astype(np.float32) / 255.0


def _quantize_textmode(frame, subcols, subrows, palette, palette_name):
    """Area-average to the sub-cell grid, then ordered-dither to the palette.

    Every textmode palette is ordered by luminance before quantization.  The
    classic teletext eight is not a perceptual ramp, and nearest-RGB mapping
    turns a face into hue noise; local contrast plus a luminance ladder keeps
    eyes, brows and jewellery visible.  The LED ramps are collinear, so this
    is also their natural mapping.
    """
    small = cv2.resize(
        frame.astype(np.float32) / 255.0,
        (subcols, subrows),
        interpolation=cv2.INTER_AREA,
    )
    bayer = _bayer_tile((subrows, subcols))
    if palette_name == "teletext":
        # Image pixels use only the neutral ladder so eyes, brows and jewellery
        # read without hue speckle; header/footer bands still use all eight.
        ladder = palette[:4]
        luma = np.clip(small @ _LUMA, 0.0, 1.0)
        order = np.argsort(ladder @ _LUMA)
        level = luma * (len(ladder) - 1) + (bayer - 0.5) * np.float32(0.12)
        index = np.clip(np.rint(level), 0, len(ladder) - 1).astype(np.int64)
        return ladder[order[index]]
    luma = _textmode_luminance(small)
    luma = np.clip(luma * np.float32(1.25) + np.float32(0.02), 0.0, 1.0)
    order = np.argsort(palette @ _LUMA)
    level = luma * (len(palette) - 1) + (bayer - 0.5) * np.float32(_TEXTMODE_DITHER)
    index = np.clip(np.rint(level), 0, len(palette) - 1).astype(np.int64)
    return palette[order[index]]


def _teletext_bands(colors, palette, cols):
    """Paint deterministic header/footer bands on the sub-cell colour grid."""
    subcols = colors.shape[1]
    if cols <= 0 or subcols % cols:
        return
    cell_width = subcols // cols
    bars = palette[(np.arange(cols, dtype=np.int64) // 8) % len(palette)]
    bars = np.repeat(bars, cell_width, axis=0)[:subcols]
    height = _TELETEXT_SUBROWS
    colors[0:height] = bars
    colors[height:2 * height] = palette[0]
    colors[-2 * height:-height] = palette[0]
    colors[-height:] = bars


def _led_dot_mask(height, width, cols, rows):
    """Rounded-square dot mask with thin seams between LED cells."""
    pitch_x = width / float(cols)
    pitch_y = height / float(rows)
    xs = np.arange(width, dtype=np.float32)
    ys = np.arange(height, dtype=np.float32)
    local_x = (np.mod(xs, pitch_x) / pitch_x) - 0.5
    local_y = (np.mod(ys, pitch_y) / pitch_y) - 0.5
    ax = np.abs(local_x[None, :]) / np.float32(_LED_DOT_RADIUS)
    ay = np.abs(local_y[:, None]) / np.float32(_LED_DOT_RADIUS)
    dots = (ax ** 4 + ay ** 4) <= 1.0
    # A sub-pixel seam keeps the panel visibly dotted even when dot coverage
    # approaches the full cell.
    seam_x = max(0.0, min(1.0, 0.14 * pitch_x))
    seam_y = max(0.0, min(1.0, 0.14 * pitch_y))
    seams = (
        (np.mod(xs, pitch_x) >= np.float32(seam_x))[None, :]
        & (np.mod(ys, pitch_y) >= np.float32(seam_y))[:, None]
    )
    return dots & seams


def apply_textmode(frame: np.ndarray, *, mode: str = "off", cols: int = 80,
                   palette: str = "auto") -> np.ndarray:
    """Snap a frame to a palette-locked textmode grid.

    ``off`` returns the input object unchanged.  ``teletext`` renders an
    80×50 portrait cell grid with a 2×3 mosaic, header/footer bands and
    deterministic scanlines; ``led`` renders a portrait dot matrix with dot
    gaps, multiplex scan rows and an amber/red/green/ice ramp.  Every output
    colour comes from one of the eight fixed palette entries.
    """
    frame = _check_frame(frame)
    if mode not in TEXTMODE_MODES:
        raise StudioError(f"unknown textmode: {mode!r}")
    if mode == "off":
        return frame
    palette_name = resolve_textmode_palette(mode, palette)
    height, width = frame.shape[:2]
    rows, subcols, subrows = textmode_grid(mode, cols, width, height)
    colors = _quantize_textmode(
        frame, subcols, subrows, textmode_palette(palette_name), palette_name
    )
    if mode == "teletext":
        _teletext_bands(colors, textmode_palette(palette_name), int(cols))
        out = cv2.resize(colors, (width, height), interpolation=cv2.INTER_NEAREST)
        # Weakened scanlines: every fourth row is dark gray, not pure black.
        out[3::4] = textmode_palette(palette_name)[1]
    else:
        # Multiplex scan: every third dot row is a dimmer palette entry.
        dim = textmode_palette(palette_name)[0 if palette_name == "teletext" else 2]
        colors[3::4] = dim
        out = cv2.resize(colors, (width, height), interpolation=cv2.INTER_NEAREST)
        out = np.where(
            _led_dot_mask(height, width, int(cols), rows)[..., None],
            out,
            textmode_palette(palette_name)[0],
        )
    return _to_uint8(out)


# ---------------------------------------------------------------------------
# Signal modes
# ---------------------------------------------------------------------------

def _scanlines(frame, strength):
    rgb = frame.astype(np.float32) / 255.0
    return np.clip(rgb * _scanline_factor(frame.shape[0], strength), 0.0, 1.0)


def _vhs(frame, strength, seed, frame_index, frame_count):
    height, width = frame.shape[:2]
    out = np.clip(
        (frame.astype(np.float32) / 255.0) * _scanline_factor(height, strength * 0.85),
        0.0,
        1.0,
    )

    split = max(1, int(round(1.0 + 2.0 * float(strength))))
    shifted = out.copy()
    shifted[..., 0] = np.roll(out[..., 0], split, axis=1)
    shifted[..., 2] = np.roll(out[..., 2], -split, axis=1)
    out = shifted

    band_height = max(2, height // 8)
    phase = (frame_index % frame_count) / frame_count if frame_count > 1 else 0.0
    start = min(max(int(phase * height), 0), height - 1)
    stop = min(height, start + band_height)
    band = np.roll(out[start:stop], max(2, int(round(3.0 + 5.0 * float(strength)))), axis=1)
    salt = (frame_index * 0x9E3779B1 + 0x2C1B3D) & 0xFFFFFFFF
    noise = (_noise((stop - start, width), seed, salt) - 0.5) * np.float32(0.22 * float(strength))
    out[start:stop] = np.clip(band + noise[..., None] + np.float32(0.05 * float(strength)), 0.0, 1.0)
    return out


def _phosphor(frame, strength):
    height, width = frame.shape[:2]
    rgb = frame.astype(np.float32) / 255.0
    luminance = rgb @ _LUMA
    radius = max(1, int(round(min(height, width) * 0.02)))
    glow = _box_blur(luminance, radius)
    core = np.clip(
        luminance * np.float32(0.85) + glow * np.float32(0.55 * float(strength)),
        0.0,
        1.0,
    )
    tinted = core[..., None] * _PHOSPHOR_TINT
    tinted *= _scanline_factor(height, strength * 0.8)
    return np.clip(tinted, 0.0, 1.0)


def thermal_stamp_text(seed: int) -> str:
    """Deterministic receipt timestamp derived from ``seed`` (no wall clock)."""
    seed = int(seed)
    date = datetime.date(2026, 1, 1) + datetime.timedelta(days=seed % 365)
    minute = (seed * 0x9E3779B1) % 1440
    return f"{date:%d/%m/%Y} {minute // 60:02d}:{minute % 60:02d}"


def thermal_geometry(
    canvas_w: int,
    canvas_h: int,
    width: float = 0.62,
    length: float = 0.94,
    stamp: float = 1.0,
) -> dict:
    """Pure geometry for the centered receipt strip on a canvas of this size."""
    canvas_w = _integer(canvas_w, "canvas width", minimum=1)
    canvas_h = _integer(canvas_h, "canvas height", minimum=1)
    width = _number(width, "thermal_width", minimum=0.45, maximum=0.85)
    length = _number(length, "thermal_length", minimum=0.50, maximum=1.00)
    stamp = _number(stamp, "thermal_stamp", minimum=0.0, maximum=1.0)
    paper_w = max(2, int(round(canvas_w * width)))
    paper_h = max(2, int(round(canvas_h * length)))
    x0 = (canvas_w - paper_w) // 2
    y0 = (canvas_h - paper_h) // 2
    side = max(4, int(round(paper_w * 0.07)))
    vpad = max(4, int(round(paper_h * 0.022)))
    usable_w = max(2, paper_w - 2 * side)
    usable_h = max(2, paper_h - 2 * vpad)
    matrix_h = max(64, int(round(_THERMAL_DOT_COLUMNS * usable_h / usable_w)))
    if stamp > 0.0:
        art_rows = max(32, matrix_h - _THERMAL_STAMP_ROWS)
    else:
        art_rows = matrix_h
    stamp_rows = matrix_h - art_rows
    return {
        "canvas": [canvas_w, canvas_h],
        "paper_px": [paper_w, paper_h],
        "paper_origin": [x0, y0],
        "side": side,
        "vpad": vpad,
        "usable": [usable_w, usable_h],
        "dot_matrix": [_THERMAL_DOT_COLUMNS, matrix_h],
        "art_rows": art_rows,
        "stamp_rows": stamp_rows,
        "dot_pitch_px": round(usable_w / _THERMAL_DOT_COLUMNS, 3),
    }


def thermal_record(
    canvas_w: int,
    canvas_h: int,
    seed: int,
    *,
    thermal_width: float = 0.62,
    thermal_length: float = 0.94,
    thermal_dither: str = "atkinson",
    thermal_fade: float = 0.55,
    thermal_stamp: float = 1.0,
    boil: int = 0,
    frame_count: int = 1,
    fps: float = 30,
) -> dict:
    """Sidecar record shared by both engines for ``print.thermal``."""
    geometry = thermal_geometry(
        canvas_w, canvas_h, thermal_width, thermal_length, thermal_stamp
    )
    return {
        "width_fraction": float(thermal_width),
        "length_fraction": float(thermal_length),
        "paper_px": geometry["paper_px"],
        "paper_origin": geometry["paper_origin"],
        "dot_matrix": geometry["dot_matrix"],
        "art_rows": geometry["art_rows"],
        "dot_pitch_px": geometry["dot_pitch_px"],
        "dither": str(thermal_dither),
        "fade": float(thermal_fade),
        "stamp": float(thermal_stamp),
        "stamp_text": thermal_stamp_text(seed),
        "stamp_derivation": THERMAL_STAMP_DERIVATION,
        "barcode": _THERMAL_BARCODE,
        "field_rgb": [float(v) for v in _THERMAL_FIELD],
        "paper_texture": True,
        "tear_edge": True,
        "boil_period_frames": _boil_period(int(boil), int(frame_count), float(fps)),
    }


def _thermal_dither(gray: np.ndarray, mode: str) -> np.ndarray:
    """Deterministic 1-bit dither at the strip's dot-matrix resolution."""
    gray = np.asarray(gray, dtype=np.float32)
    height, width = gray.shape
    if mode == "bayer":
        return gray > _bayer_tile(gray.shape)
    if mode not in ("atkinson", "stucki"):
        raise StudioError(f"unknown thermal dither mode: {mode!r}")
    error = np.zeros((3, width + 4), dtype=np.float32)
    bits = np.zeros((height, width), dtype=bool)
    if mode == "atkinson":
        for y in range(height):
            current = error[y % 3]
            row = gray[y] + current[2:2 + width]
            below1 = error[(y + 1) % 3] if y + 1 < height else None
            below2 = error[(y + 2) % 3] if y + 2 < height else None
            for x in range(width):
                value = float(row[x])
                on = value >= 0.5
                bits[y, x] = on
                delta = value - (1.0 if on else 0.0)
                if delta:
                    step = delta * 0.125
                    if x + 1 < width:
                        row[x + 1] += step
                    if x + 2 < width:
                        row[x + 2] += step
                    if below1 is not None:
                        if x > 0:
                            below1[x + 1] += step
                        below1[x + 2] += step
                        if x + 1 < width:
                            below1[x + 3] += step
                    if below2 is not None:
                        below2[x + 2] += step
            error[y % 3] = 0.0
        return bits

    # Stucki, divisor 42.
    for y in range(height):
        current = error[y % 3]
        row = gray[y] + current[2:2 + width]
        below1 = error[(y + 1) % 3] if y + 1 < height else None
        below2 = error[(y + 2) % 3] if y + 2 < height else None
        for x in range(width):
            value = float(row[x])
            on = value >= 0.5
            bits[y, x] = on
            delta = (value - (1.0 if on else 0.0)) / 42.0
            if delta:
                if x + 1 < width:
                    row[x + 1] += delta * 8.0
                if x + 2 < width:
                    row[x + 2] += delta * 4.0
                if below1 is not None:
                    if x > 1:
                        below1[x] += delta * 2.0
                    if x > 0:
                        below1[x + 1] += delta * 4.0
                    below1[x + 2] += delta * 8.0
                    if x + 1 < width:
                        below1[x + 3] += delta * 4.0
                    if x + 2 < width:
                        below1[x + 4] += delta * 2.0
                if below2 is not None:
                    if x > 1:
                        below2[x] += delta
                    if x > 0:
                        below2[x + 1] += delta * 2.0
                    below2[x + 2] += delta * 4.0
                    if x + 1 < width:
                        below2[x + 3] += delta * 2.0
                    if x + 2 < width:
                        below2[x + 4] += delta
        error[y % 3] = 0.0
    return bits


def _draw_text(mask: np.ndarray, text: str, x: int, y: int, scale: int) -> None:
    """Draw 5×7 bitmap glyphs into a bool matrix, clipping at the edges."""
    height, width = mask.shape
    cursor = x
    for char in text:
        glyph = _FONT_5X7.get(char.upper(), _FONT_5X7[" "])
        for gy, row_bits in enumerate(glyph):
            for gx in range(5):
                if not (row_bits >> (4 - gx)) & 1:
                    continue
                x0 = cursor + gx * scale
                y0 = y + gy * scale
                if x0 < 0 or y0 < 0 or x0 >= width or y0 >= height:
                    continue
                mask[
                    y0:min(height, y0 + scale),
                    x0:min(width, x0 + scale),
                ] = True
        cursor += 6 * scale


def _thermal_stamp_mask(seed: int, stamp_text: str, rows: int, columns: int) -> np.ndarray:
    mask = np.zeros((rows, columns), dtype=bool)
    if rows < 24:
        return mask
    label = "KALI"
    label_x = (columns - len(label) * 12) // 2
    label_y = 6 if rows >= 64 else 2
    _draw_text(mask, label, label_x, label_y, 2)
    time_y = min(rows - 16, label_y + 20)
    time_x = (columns - len(stamp_text) * 12) // 2
    _draw_text(mask, stamp_text, time_x, time_y, 2)

    digest = hashlib.sha256(
        f"thermal:{seed}:{stamp_text}".encode("utf-8")
    ).digest()
    modules = [
        (byte >> (7 - bit)) & 1 for byte in digest for bit in range(8)
    ][:60]
    modules[:3] = [1, 0, 1]
    modules[-3:] = [1, 0, 1]
    module_px = 4
    barcode_w = len(modules) * module_px
    barcode_h = min(54, max(0, rows - time_y - 22))
    if barcode_h >= 8:
        barcode_y = rows - barcode_h - 4
        x = (columns - barcode_w) // 2
        for index, bit in enumerate(modules):
            if bit:
                mask[
                    barcode_y:barcode_y + barcode_h,
                    x + index * module_px:x + (index + 1) * module_px,
                ] = True
    return mask


def _thermal(
    frame: np.ndarray,
    paper: np.ndarray,
    ink: np.ndarray,
    grain: float,
    background: float,
    width: float,
    length: float,
    dither: str,
    fade: float,
    stamp: float,
    seed: int,
    boil: int,
    frame_index: int,
    frame_count: int,
    fps: float,
) -> np.ndarray:
    """Compose a centered 1-bit receipt strip on a dark field."""
    canvas_h, canvas_w = frame.shape[:2]
    geometry = thermal_geometry(canvas_w, canvas_h, width, length, stamp)
    paper_w, paper_h = geometry["paper_px"]
    x0, y0 = geometry["paper_origin"]
    side, vpad = geometry["side"], geometry["vpad"]
    usable_w, usable_h = geometry["usable"]
    art_rows = geometry["art_rows"]
    stamp_rows = geometry["stamp_rows"]
    matrix_h = geometry["dot_matrix"][1]

    stamp_text = thermal_stamp_text(seed)
    period = _boil_period(boil, frame_count, fps)
    state = frame_index // period if boil > 0 else 0
    salt = (state * 0x9E3779B1) & 0xFFFFFFFF

    # Crop to the art region's aspect; never squeeze the source into the strip.
    stamp_h_px = int(round(stamp_rows * usable_h / matrix_h))
    art_h_px = max(1, usable_h - stamp_h_px)
    aspect = usable_w / art_h_px
    crop_h = min(canvas_h, max(1, int(round(canvas_w / aspect))))
    crop_w = min(canvas_w, max(1, int(round(crop_h * aspect))))
    cy, cx = canvas_h // 2, canvas_w // 2
    top = max(0, cy - crop_h // 2)
    left = max(0, cx - crop_w // 2)
    crop = frame[top:top + crop_h, left:left + crop_w]
    gray = crop.astype(np.float32) / 255.0 @ _LUMA
    # Local contrast lifts the face and jewellery away from the dark body
    # without changing the receipt geometry.
    blur = cv2.GaussianBlur(gray, (0, 0), 2.0)
    gray = np.clip(gray + 0.8 * (gray - blur), 0.0, 1.0)
    gray8 = np.clip(gray * 255.0, 0.0, 255.0).astype(np.uint8)
    gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray8).astype(np.float32) / 255.0
    gray = cv2.resize(
        gray, (_THERMAL_DOT_COLUMNS, art_rows), interpolation=cv2.INTER_AREA
    )
    # Ink is dark source; paper is light source.  A keyed stage is paper, not a
    # solid ink block.  Only the dark region connected to the frame border is
    # stage: the deity's own dark body stays enclosed by the bright backdrop.
    dark = gray <= np.float32(max(0.05, background))
    count, labels = cv2.connectedComponents(dark.astype(np.uint8), connectivity=4)
    border = np.concatenate((labels[0], labels[-1], labels[:, 0], labels[:, -1]))
    stage_labels = np.unique(border[border > 0])
    stage = np.isin(labels, stage_labels[stage_labels > 0])
    gray = 1.0 - gray
    if stage.mean() < 0.85:
        gray[stage] = 0.0
    # Soft paper gate: paper is 0, ink ramps up through the midtones, then a
    # mild gamma lift keeps skin, eyes and jewellery from becoming a stencil.
    gate = np.clip((gray - 0.55) / 0.30, 0.0, 1.0)
    gray = gate * gate * (3.0 - 2.0 * gate)
    gray = np.power(gray, np.float32(1.25))
    gray = np.clip((gray - 0.5) * 1.05 + 0.5, 0.0, 1.0)
    bits = _thermal_dither(gray, dither)

    # Fade is a property of the print: solid at the head, sparse at the tear.
    rows = np.arange(art_rows, dtype=np.float32) / max(1, art_rows - 1)
    t = np.clip((rows - 0.30) / 0.70, 0.0, 1.0)
    smooth = t * t * (3.0 - 2.0 * t)
    density = 1.0 - fade * smooth
    ink_mask = np.zeros((matrix_h, _THERMAL_DOT_COLUMNS), dtype=np.float32)
    ink_mask[:art_rows] = bits.astype(np.float32) * density[:, None]
    if stamp_rows > 0 and stamp > 0.0:
        stamp_mask = _thermal_stamp_mask(seed, stamp_text, stamp_rows, _THERMAL_DOT_COLUMNS)
        ink_mask[art_rows:] = stamp_mask.astype(np.float32) * stamp
    ink_mask = cv2.resize(
        ink_mask, (usable_w, usable_h), interpolation=cv2.INTER_LINEAR
    )

    # Paper: cream stock, grain and thermal-head banding.
    paper_img = np.empty((paper_h, paper_w, 3), dtype=np.float32)
    paper_img[:] = paper
    if grain > 0.0:
        noise = _noise((paper_h, paper_w), seed, salt + 0x6D2B79F5)
        paper_img *= (1.0 + (noise - 0.5) * np.float32(0.5 * grain))[..., None]
    phase = (seed % 6283) / 1000.0
    banding = 1.0 + 0.02 * np.sin(
        2.0 * math.pi * np.arange(paper_h, dtype=np.float32) / 7.3 + phase
    )
    paper_img *= banding[:, None, None]
    np.clip(paper_img, 0.0, 1.0, out=paper_img)

    # Straight top, seeded torn bottom.
    columns = np.arange(paper_w, dtype=np.uint64)
    tear = ((columns * 2654435761 + (int(seed) & 0xFFFFFFFF) * 40503) & 0x7FFFFFFF) % 6
    paper_rows = np.arange(paper_h)[:, None]
    paper_mask = paper_rows < (paper_h - tear)[None, :]

    canvas = np.empty((canvas_h, canvas_w, 3), dtype=np.float32)
    canvas[:] = _THERMAL_FIELD
    region = canvas[y0:y0 + paper_h, x0:x0 + paper_w]
    region[paper_mask] = paper_img[paper_mask]

    printable = region[vpad:vpad + usable_h, side:side + usable_w]
    printable_mask = paper_mask[vpad:vpad + usable_h, side:side + usable_w]
    alpha = ink_mask[..., None]
    mix = printable * (1.0 - alpha) + ink * alpha
    printable[printable_mask] = mix[printable_mask]
    return canvas


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------

def apply_print(
    frame: np.ndarray,
    *,
    mode: str = "off",
    paper=(0.96, 0.94, 0.88),
    inks=((0, 0, 0),),
    screen_period: float = 8.0,
    screen_angles=(15, 75, 0),
    misregistration: float = 2.0,
    grain: float = 0.0,
    boil: int = 0,
    background: float = 0.0,
    invert: bool = False,
    edges: float = 0.0,
    double_line: float = 0.0,
    gold_leaf: float = 0.0,
    thermal_width: float = 0.62,
    thermal_length: float = 0.94,
    thermal_dither: str = "atkinson",
    thermal_fade: float = 0.55,
    thermal_stamp: float = 1.0,
    seed: int = 0,
    frame_index: int = 0,
    frame_count: int = 1,
    fps: float = 30,
) -> np.ndarray:
    """Apply a print/paper treatment to a uint8 RGB frame.

    ``mode="off"`` with no contour or gold work returns ``frame`` unchanged
    (the same object).  Other modes validate their parameters and return a new
    uint8 array.  ``flat`` posterizes coverage into hard ink bands; ``edges``
    and ``double_line`` add a deterministic contour; ``gold_leaf`` adds a
    procedural speckled/embossed gold finish.
    """
    frame = _check_frame(frame)
    if mode not in PRINT_MODES:
        raise StudioError(f"unknown print mode: {mode!r}")
    if mode == "off" and edges == 0.0 and double_line == 0.0 and gold_leaf == 0.0:
        return frame

    edge_value = _number(edges, "edges", minimum=0.0, maximum=1.0)
    double_value = _number(double_line, "double_line", minimum=0.0, maximum=4.0)
    gold_value = _number(gold_leaf, "gold_leaf", minimum=0.0, maximum=1.0)
    paper_rgb = _rgb_param(paper, "paper")
    ink_rgb = _inks_param(inks)
    period = _positive_number(screen_period, "screen_period")
    angles = _angles_param(screen_angles)
    registration = _number(misregistration, "misregistration", minimum=0.0)
    grain_value = _number(grain, "grain", minimum=0.0, maximum=1.0)
    background_value = _number(background, "background", minimum=0.0, maximum=1.0)
    invert_value = _resolve_invert(invert, frame)
    boil_value = _integer(boil, "boil", minimum=0)
    frame_index_value = _integer(frame_index, "frame_index", minimum=0)
    frame_count_value = _integer(frame_count, "frame_count", minimum=1)
    fps_value = _positive_number(fps, "fps")
    _integer(seed, "seed")

    if mode == "thermal":
        width_value = _number(
            thermal_width, "thermal_width", minimum=0.45, maximum=0.85
        )
        length_value = _number(
            thermal_length, "thermal_length", minimum=0.50, maximum=1.00
        )
        fade_value = _number(
            thermal_fade, "thermal_fade", minimum=0.0, maximum=1.0
        )
        stamp_value = _number(
            thermal_stamp, "thermal_stamp", minimum=0.0, maximum=1.0
        )
        if not isinstance(thermal_dither, str):
            raise StudioError("thermal_dither must be a string")
        dither_value = thermal_dither.strip().lower()
        if dither_value not in THERMAL_DITHERS:
            raise StudioError(f"unknown thermal dither mode: {thermal_dither!r}")
        return _to_uint8(
            _thermal(
                frame,
                paper_rgb,
                ink_rgb[0],
                grain_value,
                background_value,
                width_value,
                length_value,
                dither_value,
                fade_value,
                stamp_value,
                seed,
                boil_value,
                frame_index_value,
                frame_count_value,
                fps_value,
            )
        )

    period_frames = _boil_period(boil_value, frame_count_value, fps_value)
    state = frame_index_value // period_frames if boil_value > 0 else 0
    salt = (state * 0x9E3779B1) & 0xFFFFFFFF
    amount = grain_value if boil_value <= 0 else max(grain_value, _BOIL_FLOOR)
    paper_base = _paper_base(frame.shape[:2], paper_rgb, amount, seed, salt)

    if mode == "halftone":
        out = _halftone(
            frame, paper_base, ink_rgb[0], period, angles[0], invert=invert_value
        )
    elif mode == "riso":
        riso_frame = frame if not invert_value else 255 - frame
        out = _riso(
            riso_frame, paper_base, paper_rgb, ink_rgb, period, angles, registration
        )
    elif mode == "flat":
        out = _flat(frame, paper_base, ink_rgb, registration, invert=invert_value)
    elif mode == "xerox":
        out = _xerox(
            frame, paper_base, ink_rgb[0], seed, salt, invert=invert_value
        )
    elif mode == "ink":
        out = _ink(frame, paper_base, ink_rgb)
    else:
        out = frame.astype(np.float32) / 255.0

    if mode != "off" and background_value > 0.0:
        luminance = (frame.astype(np.float32) / 255.0) @ _LUMA
        out = np.where(
            (luminance <= np.float32(background_value))[..., None],
            paper_base,
            out,
        )
    if gold_value > 0.0:
        out = _gold_leaf(out, paper_rgb, gold_value, seed)
    if edge_value > 0.0:
        darkest = ink_rgb[int(np.argmin(ink_rgb @ _LUMA))]
        out = _contour(out, darkest, edge_value, double_value, source=frame)
    return _to_uint8(out)


def apply_signal(
    frame: np.ndarray,
    *,
    mode: str = "off",
    strength: float = 1.0,
    seed: int = 0,
    frame_index: int = 0,
    frame_count: int = 1,
    fps: float = 30,
) -> np.ndarray:
    """Apply a display-signal treatment to a uint8 RGB frame.

    ``mode="off"`` (or ``strength=0``) returns ``frame`` unchanged.  Other
    modes validate their parameters and return a new uint8 array.
    """
    frame = _check_frame(frame)
    if mode not in SIGNAL_MODES:
        raise StudioError(f"unknown signal mode: {mode!r}")
    amount = _number(strength, "strength", minimum=0.0)
    _integer(seed, "seed")
    frame_index_value = _integer(frame_index, "frame_index", minimum=0)
    frame_count_value = _integer(frame_count, "frame_count", minimum=1)
    _positive_number(fps, "fps")
    if mode == "off" or amount == 0.0:
        return frame

    if mode == "scanlines":
        out = _scanlines(frame, amount)
    elif mode == "vhs":
        out = _vhs(frame, amount, seed, frame_index_value, frame_count_value)
    else:
        out = _phosphor(frame, amount)
    return _to_uint8(out)
