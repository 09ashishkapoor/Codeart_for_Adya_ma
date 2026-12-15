"""Framing, background plates, typography and cover selection.

Pure-numpy packaging for rendered reels.  Every helper accepts a finished
``uint8`` RGB frame ``(H, W, 3)`` and returns a new ``uint8`` array (the
``"none"`` styles return the input object untouched).  There is no I/O, no
ffmpeg, and no external asset: plates and frame edges are procedural and
seeded, so repeated calls with the same seed are bit-identical.

Plates only replace *very dark* pixels, which keeps a bright cutout subject
intact.  Frames live in the edge margins and are explicitly prohibited from
inking the central face box.
"""

from __future__ import annotations

import math
import numbers

import numpy as np

from studio_common import StudioError


FRAME_STYLES = ("none", "yantra", "film", "deco", "torn-paper", "gold-leaf", "floral-border")
PLATE_STYLES = ("none", "paper", "temple", "void")

#: Fractional (x0, y0, x1, y1) box that frame ink must never touch.  It covers
#: the face/torso of a centred portrait and stays inside Instagram's safe area.
_FACE_BOX = (0.28, 0.20, 0.72, 0.62)

#: Tonal threshold below which a plate may paint; brighter pixels (subject,
#: highlights, skin) are left bit-identical.
_PLATE_DARK = 64.0

_TYPOGRAPHY = {
    "default": {"title_size": 56, "mantra_size": 54, "hud_size": 28},
    "display": {"title_size": 104, "mantra_size": 58, "hud_size": 26},
    "editorial": {"title_size": 80, "mantra_size": 40, "hud_size": 24},
    "devanagari": {"title_size": 88, "mantra_size": 56, "hud_size": 28},
    "mono": {"title_size": 60, "mantra_size": 36, "hud_size": 22},
}

_TWO_PI = 2.0 * math.pi


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

def _frame_array(frame, label="frame"):
    if not isinstance(frame, np.ndarray):
        raise StudioError(f"{label} must be a numpy array")
    if frame.ndim != 3 or frame.shape[2] != 3:
        raise StudioError(f"{label} must have shape (H, W, 3)")
    if frame.shape[0] < 1 or frame.shape[1] < 1:
        raise StudioError(f"{label} must be non-empty")
    if frame.dtype != np.uint8:
        raise StudioError(f"{label} must be uint8")
    return frame


def _choice(value, allowed, label):
    if not isinstance(value, str) or value not in allowed:
        raise StudioError(f"{label} must be one of {', '.join(allowed)}")
    return value


def _seed(value):
    if isinstance(value, bool) or not isinstance(value, numbers.Integral):
        raise StudioError("seed must be an integer")
    return int(value)


# ---------------------------------------------------------------------------
# Deterministic procedural fields
# ---------------------------------------------------------------------------

def _hash_xy(yy, xx, seed):
    """Integer hash of pixel coordinates, normalized to float32 0..1."""
    h = xx * np.uint32(0x9E3779B1)
    h = h ^ (yy * np.uint32(0x85EBCA77))
    h = h ^ np.uint32(int(seed) & 0xFFFFFFFF)
    h = h ^ (h >> np.uint32(16))
    h = h * np.uint32(0x7FEB352D)
    h = h ^ (h >> np.uint32(15))
    h = h * np.uint32(0x846CA68B)
    h = h ^ (h >> np.uint32(16))
    return (h & np.uint32(0xFFFFFF)).astype(np.float32) / np.float32(0xFFFFFF)


def _hash_field(height, width, seed, block=1):
    """Tileable hash noise; ``block`` coarsens it into blotches."""
    block = max(1, int(block))
    yy = np.arange(height, dtype=np.uint32)[:, None] // np.uint32(block)
    xx = np.arange(width, dtype=np.uint32)[None, :] // np.uint32(block)
    return _hash_xy(yy, xx, seed)


def _luma(frame):
    data = frame.astype(np.float32)
    return data[..., 0] * np.float32(0.299) + data[..., 1] * np.float32(0.587) + data[..., 2] * np.float32(0.114)


def _coords(height, width):
    return np.arange(height)[:, None], np.arange(width)[None, :]


def _rect(yy, xx, y0, y1, x0, x1):
    return (yy >= y0) & (yy < y1) & (xx >= x0) & (xx < x1)


def _protected_mask(height, width):
    """Boolean mask of the central face box that frames may not ink."""
    x0 = min(width - 1, max(0, int(round(width * _FACE_BOX[0]))))
    y0 = min(height - 1, max(0, int(round(height * _FACE_BOX[1]))))
    x1 = min(width, max(x0 + 1, int(round(width * _FACE_BOX[2]))))
    y1 = min(height, max(y0 + 1, int(round(height * _FACE_BOX[3]))))
    mask = np.zeros((height, width), dtype=bool)
    mask[y0:y1, x0:x1] = True
    return mask


def _compose(frame, layers):
    """Blend ``(mask, colour, opacity)`` layers in order, quantising once."""
    output = frame.astype(np.float32)
    for mask, colour, opacity in layers:
        alpha = mask.astype(np.float32) * np.float32(opacity)
        if not np.any(alpha):
            continue
        alpha = np.clip(alpha, 0.0, 1.0)[..., None]
        paint = np.asarray(colour, dtype=np.float32)
        if paint.ndim == 1:
            paint = paint.reshape((1, 1, 3))
        output = output * (1.0 - alpha) + paint * alpha
    return np.clip(np.rint(output), 0, 255).astype(np.uint8)


def _tint(seed, spread=6):
    """Small deterministic colour shift so every style honours ``seed``."""
    folded = _seed(seed) & 0xFFFFFFFF
    return np.array(
        [
            (folded % (2 * spread + 1)) - spread,
            ((folded >> 8) % (2 * spread + 1)) - spread,
            ((folded >> 16) % (2 * spread + 1)) - spread,
        ],
        dtype=np.float32,
    )


# ---------------------------------------------------------------------------
# Background plates
# ---------------------------------------------------------------------------

def _plate_texture(style, height, width, seed):
    yy, xx = _coords(height, width)
    xf = xx.astype(np.float32)
    yf = yy.astype(np.float32)
    grain = (_hash_field(height, width, seed ^ 0x2C1B3C6D) - 0.5) * 2.0
    block = max(2, int(round(min(height, width) * 0.12)))
    blotch = _hash_field(height, width, seed ^ 0x68E31DA4, block=block) - 0.5

    if style == "paper":
        base = np.array([234.0, 224.0, 201.0], dtype=np.float32).reshape((1, 1, 3))
        fibre = np.sin(yf * (0.9 + (seed % 5) * 0.15) + xf * 0.002) * 3.5
        texture = (
            base
            + grain[..., None] * 9.0
            + blotch[..., None] * 18.0
            + fibre[..., None]
        )
        return texture

    if style == "temple":
        base = np.array([78.0, 60.0, 43.0], dtype=np.float32).reshape((1, 1, 3))
        pillar_period = max(6.0, width * 0.11)
        phase = (abs(int(seed)) % 31) * 0.2
        pillars = np.cos(xf / pillar_period * _TWO_PI + phase)
        texture = (
            base
            + pillars[..., None] * 11.0
            + grain[..., None] * 14.0
            + blotch[..., None] * 17.0
        )
        return texture

    # void: near-black with a deterministic starfield and faint nebula.
    base = np.array([5.0, 7.0, 13.0], dtype=np.float32).reshape((1, 1, 3))
    stars = _hash_field(height, width, seed ^ 0x7F4A7C15)
    star_brightness = np.clip((stars - 0.9965) / 0.0035, 0.0, 1.0) ** 2
    stars_rgb = star_brightness[..., None] * np.array([46.0, 50.0, 62.0], dtype=np.float32)
    texture = base + stars_rgb + blotch[..., None] * 5.0 + grain[..., None] * 2.5
    return texture


def apply_plate(frame, style="none", *, seed=0):
    """Underlay a procedural plate behind the subject.

    Only pixels darker than :data:`_PLATE_DARK` are painted, with a soft ramp
    that reaches zero at the threshold.  Bright subject pixels therefore keep
    their exact input values.
    """
    frame = _frame_array(frame)
    style = _choice(style, PLATE_STYLES, "plate style")
    seed = _seed(seed)
    if style == "none":
        return frame

    height, width = frame.shape[:2]
    gray = _luma(frame)
    weight = np.clip((np.float32(_PLATE_DARK) - gray) / np.float32(_PLATE_DARK), 0.0, 1.0)
    weight = weight ** np.float32(0.85)
    if not np.any(weight > 0.0):
        return frame.copy()

    texture = _plate_texture(style, height, width, seed)
    output = frame.astype(np.float32) * (1.0 - weight[..., None]) + texture * weight[..., None]
    return np.clip(np.rint(output), 0, 255).astype(np.uint8)


# ---------------------------------------------------------------------------
# Frame artwork
# ---------------------------------------------------------------------------

def _outline(height, width, inset, thickness):
    """Hollow rectangular border band at ``inset`` pixels."""
    yy, xx = _coords(height, width)
    inset = max(0, min(min(height, width) // 2, int(inset)))
    thickness = max(1, int(thickness))
    x1 = width - inset
    y1 = height - inset
    if x1 <= inset or y1 <= inset:
        return np.zeros((height, width), dtype=bool)
    left = (xx >= inset) & (xx < inset + thickness)
    right = (xx >= x1 - thickness) & (xx < x1)
    top = (yy >= inset) & (yy < inset + thickness)
    bottom = (yy >= y1 - thickness) & (yy < y1)
    return (left | right | top | bottom) & (yy >= inset) & (yy < y1) & (xx >= inset) & (xx < x1)


def _yantra_layers(height, width, seed):
    yy, xx = _coords(height, width)
    unit = max(1, int(round(min(height, width) * 0.018)))
    inset = max(1, int(round(min(height, width) * 0.035)))
    tint = _tint(seed, spread=5)
    gold = np.array([198.0, 162.0, 90.0], dtype=np.float32) + tint
    pale = np.array([224.0, 198.0, 136.0], dtype=np.float32) + tint

    grain = _hash_field(height, width, seed ^ 0x1B873593)
    textured = gold.reshape((1, 1, 3)) + (grain[..., None] - 0.5) * 14.0

    layers = [
        (_outline(height, width, inset, unit), textured, 0.92),
        (_outline(height, width, inset + 3 * unit, max(1, unit // 2)), pale, 0.72),
    ]

    # Corner squares.
    size = max(1, 3 * unit)
    corners = np.zeros((height, width), dtype=bool)
    for y0 in (inset, height - inset - size):
        for x0 in (inset, width - inset - size):
            corners |= _rect(yy, xx, y0, y0 + size, x0, x0 + size)
    layers.append((corners, pale, 0.85))

    # Edge diamonds at the cardinal midpoints.
    radius = max(1, 2 * unit)
    diamonds = np.zeros((height, width), dtype=bool)
    points = (
        (width // 2, inset + 2 * unit),
        (width // 2, height - inset - 2 * unit),
        (inset + 2 * unit, height // 2),
        (width - inset - 2 * unit, height // 2),
    )
    for cx, cy in points:
        diamonds |= np.abs(yy - cy) + np.abs(xx - cx) <= radius
    layers.append((diamonds, gold, 0.86))
    return layers


def _film_layers(height, width, seed):
    yy, xx = _coords(height, width)
    strip = max(2, int(round(width * 0.035)))
    tint = _tint(seed, spread=4)
    dark = np.array([16.0, 14.0, 12.0], dtype=np.float32)
    cream = np.array([238.0, 228.0, 205.0], dtype=np.float32) + tint

    left = xx < strip
    right = xx >= width - strip
    bands = left | right

    period = max(4, int(round(height * 0.055)))
    phase = abs(int(seed)) % period
    hole_h = max(2, int(round(period * 0.45)))
    hole_w = max(1, int(round(strip * 0.55)))
    rows = np.mod(yy - phase, period) < hole_h
    left_holes = rows & _rect(yy, xx, 0, height, max(0, strip // 2 - hole_w // 2), strip // 2 - hole_w // 2 + hole_w)
    right_center = width - strip // 2
    right_holes = rows & _rect(yy, xx, 0, height, right_center - hole_w // 2, right_center - hole_w // 2 + hole_w)

    # Timer marks: occasional ticks just inboard of the sprocket strip.
    tick_period = max(8, period * 4)
    tick_rows = np.mod(yy - phase, tick_period) < max(1, period // 5)
    tick_w = max(1, strip // 2)
    left_ticks = tick_rows & _rect(yy, xx, 0, height, strip, strip + tick_w)
    right_ticks = tick_rows & _rect(yy, xx, 0, height, width - strip - tick_w, width - strip)

    edge_y = max(1, int(round(height * 0.018)))
    top_line = _rect(yy, xx, edge_y, edge_y + max(1, edge_y // 2), 0, width)
    bottom_y = height - edge_y - max(1, edge_y // 2)
    bottom_line = _rect(yy, xx, bottom_y, bottom_y + max(1, edge_y // 2), 0, width)

    return [
        (bands, dark, 0.55),
        (left_holes | right_holes, cream, 0.95),
        (left_ticks | right_ticks, cream, 0.62),
        (top_line | bottom_line, cream, 0.45),
    ]


def _deco_layers(height, width, seed):
    yy, xx = _coords(height, width)
    unit = max(1, int(round(min(height, width) * 0.016)))
    inset = max(1, int(round(min(height, width) * 0.035)))
    tint = _tint(seed, spread=6)
    ink = np.array([214.0, 178.0, 112.0], dtype=np.float32) + tint
    bright = np.array([238.0, 214.0, 158.0], dtype=np.float32) + tint

    v_arm = max(4 * unit, int(round(height * 0.15)))
    h_arm = max(4 * unit, int(round(width * 0.20)))

    bands = np.zeros((height, width), dtype=bool)
    for step in range(3):
        off = inset + step * (2 * unit)
        thick = max(1, unit)
        for top in (True, False):
            band_y = off if top else height - off - thick
            vertical_y0 = inset if top else height - off - thick
            vertical_y1 = min(height, v_arm) if top else height - inset
            for right in (True, False):
                band_x = width - off - thick if right else off
                horizontal_x0 = max(0, width - inset - h_arm) if right else inset
                horizontal_x1 = width - inset if right else min(width, inset + h_arm)
                horizontal = _rect(yy, xx, band_y, band_y + thick, horizontal_x0, horizontal_x1)
                vertical = _rect(yy, xx, vertical_y0, vertical_y1, band_x, band_x + thick)
                bands |= vertical | horizontal

    # Diamond finials at the four corners of the inner frame.
    radius = max(1, 2 * unit)
    diamonds = np.zeros((height, width), dtype=bool)
    for cx, cy in (
        (inset + 2 * unit, inset + 2 * unit),
        (width - inset - 2 * unit, inset + 2 * unit),
        (inset + 2 * unit, height - inset - 2 * unit),
        (width - inset - 2 * unit, height - inset - 2 * unit),
    ):
        diamonds |= np.abs(yy - cy) + np.abs(xx - cx) <= radius

    return [(bands, ink, 0.82), (diamonds, bright, 0.9)]


def _torn_layers(height, width, seed):
    yy, xx = _coords(height, width)
    tint = _tint(seed, spread=5)
    paper = np.array([231.0, 219.0, 194.0], dtype=np.float32) + tint
    shadow = np.array([74.0, 60.0, 44.0], dtype=np.float32)

    band = max(2, int(round(height * 0.022)))
    amplitude = max(1, int(round(height * 0.014)))
    rough = _hash_field(1, width, seed ^ 0x4A1D5C2B)[0]
    slow = np.sin(np.arange(width, dtype=np.float32) / max(4.0, width * 0.09) + (abs(int(seed)) % 17) * 0.3)
    edge = band + np.rint(rough * amplitude + (slow * 0.5 + 0.5) * amplitude * 0.5).astype(np.int32)
    edge = np.clip(edge, 1, max(1, height // 3))
    top = yy < edge[None, :]
    bottom = yy >= (height - edge[None, :])

    side_band = max(1, int(round(width * 0.025)))
    side_amp = max(1, int(round(width * 0.015)))
    rough_side = _hash_field(height, 1, seed ^ 0x2F6E2B1A)[:, 0]
    side_edge = side_band + np.rint(rough_side * side_amp).astype(np.int32)
    side_edge = np.clip(side_edge, 1, max(1, width // 3))
    left = xx < side_edge[:, None]
    right = xx >= (width - side_edge[:, None])

    shadow_line = (yy == edge[None, :]) & (yy < height)
    bottom_shadow = (yy == (height - 1 - edge[None, :]))

    grain = (_hash_field(height, width, seed ^ 0x51ED270B) - 0.5) * 12.0
    paper_px = paper.reshape((1, 1, 3)) + grain[..., None]

    return [
        (top | bottom | left | right, paper_px, 0.9),
        (shadow_line | bottom_shadow, shadow, 0.45),
    ]


def _gold_leaf_layers(height, width, seed):
    yy, xx = _coords(height, width)
    unit = max(1, int(round(min(height, width) * 0.018)))
    inset = max(1, int(round(min(height, width) * 0.035)))
    tint = _tint(seed, spread=5)
    gold = np.array([198.0, 164.0, 92.0], dtype=np.float32) + tint
    bright = np.array([240.0, 214.0, 150.0], dtype=np.float32) + tint

    grain = _hash_field(height, width, seed ^ 0x1B873593)
    textured = gold.reshape((1, 1, 3)) + (grain[..., None] - 0.5) * 18.0
    band = _outline(height, width, inset, unit)
    inner = _outline(height, width, inset + 3 * unit, max(1, unit // 2))
    flecks = band & (grain > np.float32(0.82))

    radius = max(1, 2 * unit)
    bosses = np.zeros((height, width), dtype=bool)
    for cx, cy in (
        (inset + 2 * unit, inset + 2 * unit),
        (width - inset - 2 * unit, inset + 2 * unit),
        (inset + 2 * unit, height - inset - 2 * unit),
        (width - inset - 2 * unit, height - inset - 2 * unit),
    ):
        bosses |= np.abs(yy - cy) + np.abs(xx - cx) <= radius

    return [
        (band, textured, 0.94),
        (inner, bright, 0.78),
        (flecks, bright, 0.85),
        (bosses, gold, 0.86),
    ]


def _flower_row_mask(y0, y1, cy, width, inset, radius, period, petals=5):
    rows = np.arange(y0, y1, dtype=np.float32)[:, None]
    cols = np.arange(width, dtype=np.float32)[None, :]
    dx = np.mod(cols - np.float32(inset + radius), np.float32(period)) - np.float32(radius)
    dy = rows - np.float32(cy)
    distance = np.sqrt(dx * dx + dy * dy)
    angle = np.arctan2(dy, dx)
    petal = np.float32(radius) * (
        np.float32(0.58) + np.float32(0.42) * np.cos(np.float32(petals) * angle)
    )
    return distance <= petal


def _flower_column_mask(x0, x1, cx, height, inset, radius, period, petals=5):
    rows = np.arange(height, dtype=np.float32)[:, None]
    cols = np.arange(x0, x1, dtype=np.float32)[None, :]
    dy = np.mod(rows - np.float32(inset + radius), np.float32(period)) - np.float32(radius)
    dx = cols - np.float32(cx)
    distance = np.sqrt(dx * dx + dy * dy)
    angle = np.arctan2(dy, dx)
    petal = np.float32(radius) * (
        np.float32(0.58) + np.float32(0.42) * np.cos(np.float32(petals) * angle)
    )
    return distance <= petal


def _floral_border_layers(height, width, seed):
    tint = _tint(seed, spread=6)
    unit = max(1, int(round(min(height, width) * 0.014)))
    inset = max(2, int(round(min(height, width) * 0.030)))
    radius = max(3, int(round(min(height, width) * 0.026)))
    period = max(6 * radius, 1)
    ink = np.array([170.0, 52.0, 34.0], dtype=np.float32) + tint
    leaf = np.array([62.0, 108.0, 68.0], dtype=np.float32) + tint
    bright = np.array([232.0, 196.0, 120.0], dtype=np.float32) + tint

    bands = _outline(height, width, inset, max(1, unit // 2))
    inner = _outline(height, width, inset + 4 * unit, max(1, unit // 3))
    top_end = min(height, inset + 5 * unit)
    bottom_start = max(0, height - inset - 5 * unit)
    left_end = min(width, inset + 5 * unit)
    right_start = max(0, width - inset - 5 * unit)

    flowers = np.zeros((height, width), dtype=bool)
    if top_end > 0:
        flowers[0:top_end] = _flower_row_mask(
            0, top_end, inset + 2 * unit, width, inset, radius, period
        )
    if bottom_start < height:
        flowers[bottom_start:height] = _flower_row_mask(
            bottom_start, height, height - inset - 2 * unit,
            width, inset, radius, period,
        )
    if left_end > 0:
        flowers[:, 0:left_end] |= _flower_column_mask(
            0, left_end, inset + 2 * unit, height, inset, radius, period
        )
    if right_start < width:
        flowers[:, right_start:width] |= _flower_column_mask(
            right_start, width, width - inset - 2 * unit,
            height, inset, radius, period,
        )

    # Sparse leaf sprigs between flowers, confined to the border bands.
    sprigs = bands & ~flowers & (_hash_field(height, width, seed ^ 0x2F6E2B1A) > np.float32(0.86))

    return [
        (bands, bright, 0.78),
        (inner, bright, 0.42),
        (flowers, ink, 0.88),
        (sprigs, leaf, 0.82),
    ]


def apply_frame(frame, style="none", *, seed=0):
    """Draw a seeded decorative frame in the edge margins.

    Frame ink is masked out of :data:`_FACE_BOX`, so the subject's face and
    torso are never covered.
    """
    frame = _frame_array(frame)
    style = _choice(style, FRAME_STYLES, "frame style")
    seed = _seed(seed)
    if style == "none":
        return frame

    height, width = frame.shape[:2]
    if style == "yantra":
        layers = _yantra_layers(height, width, seed)
    elif style == "film":
        layers = _film_layers(height, width, seed)
    elif style == "deco":
        layers = _deco_layers(height, width, seed)
    elif style == "torn-paper":
        layers = _torn_layers(height, width, seed)
    elif style == "gold-leaf":
        layers = _gold_leaf_layers(height, width, seed)
    else:
        layers = _floral_border_layers(height, width, seed)

    keep = ~_protected_mask(height, width)
    masked = [((mask & keep), colour, opacity) for mask, colour, opacity in layers]
    if not any(np.any(mask) for mask, _, _ in masked):
        return frame.copy()
    return _compose(frame, masked)


# ---------------------------------------------------------------------------
# Typography
# ---------------------------------------------------------------------------

def typography_style(name):
    """Return the size preset ``{title_size, mantra_size, hud_size}``.

    Sizes are pixels for a 1080-wide canvas.  Every preset keeps
    ``title_size > mantra_size > hud_size``.
    """
    if not isinstance(name, str) or name not in _TYPOGRAPHY:
        raise StudioError(
            "typography must be one of " + ", ".join(_TYPOGRAPHY)
        )
    return dict(_TYPOGRAPHY[name])


# ---------------------------------------------------------------------------
# Cover selection
# ---------------------------------------------------------------------------

def frame_score(frame):
    """Score a frame by sharpness, contrast and centred subject energy.

    A blank, flat frame scores 0.  Higher is better; the result is finite and
    fully deterministic.
    """
    frame = _frame_array(frame)
    height, width = frame.shape[:2]
    gray = _luma(frame)

    contrast = float(gray.std()) / 48.0
    if height >= 3 and width >= 3:
        center = gray[1:-1, 1:-1]
        laplacian = (
            np.float32(4.0) * center
            - gray[:-2, 1:-1]
            - gray[2:, 1:-1]
            - gray[1:-1, :-2]
            - gray[1:-1, 2:]
        )
        sharpness = float(np.mean(np.abs(laplacian))) / 24.0
    else:
        sharpness = 0.0

    y0 = min(height - 1, max(0, int(round(height * 0.22))))
    y1 = min(height, max(y0 + 1, int(round(height * 0.66))))
    x0 = min(width - 1, max(0, int(round(width * 0.30))))
    x1 = min(width, max(x0 + 1, int(round(width * 0.70))))
    core = gray[y0:y1, x0:x1]
    overall = float(gray.std())
    if overall < 1e-6:
        centred = 0.0
    else:
        centred = min(1.0, float(core.std()) / (overall * 1.5 + 1e-6))

    score = (
        0.55 * min(1.0, sharpness)
        + 0.25 * min(1.0, max(0.0, contrast))
        + 0.20 * centred
    )
    return float(score)


def _is_blank(frame):
    gray = _luma(frame)
    if gray.size == 0:
        return True
    return float(gray.std()) < 2.0 or float(gray.max() - gray.min()) < 8.0


def choose_cover(candidates):
    """Return the index of the best cover frame.

    ``candidates`` is an iterable of ``(index, frame)``.  Blank frames are
    skipped whenever a non-blank candidate exists; ties on score fall back to
    the smallest index, so selection is deterministic.  An empty iterable (or
    an unusable candidate) raises :class:`StudioError`.
    """
    try:
        items = list(candidates)
    except TypeError as exc:
        raise StudioError("candidates must be an iterable of (index, frame)") from exc
    if not items:
        raise StudioError("cover selection needs at least one candidate frame")

    best = None
    for item in items:
        try:
            index, frame = item
        except (TypeError, ValueError) as exc:
            raise StudioError("each candidate must be an (index, frame) pair") from exc
        if isinstance(index, bool) or not isinstance(index, numbers.Integral):
            raise StudioError("candidate index must be an integer")
        frame = _frame_array(frame, "candidate frame")
        index = int(index)
        nonblank = not _is_blank(frame)
        score = frame_score(frame)
        key = (nonblank, score, -index)
        if best is None or key > best:
            best = key

    # ``best`` always exists; if every candidate is blank the lowest index wins.
    return int(-best[2])
