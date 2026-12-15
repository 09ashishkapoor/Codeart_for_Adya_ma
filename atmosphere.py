"""Devotional atmosphere layers: god rays, incense smoke, petals, mandala.

Pure numpy/OpenCV lighting for the glyph engine.  Setup happens once in
:func:`build_atmosphere` (the only place an RNG is created); per-frame work is
:func:`apply_atmosphere`, an additive-light function of ``(frame, phase, atm)``.
Every periodic motion completes an integer number of cycles per loop, so the
first and last frames meet exactly.

``apply_atmosphere(frame, phase, None)`` is the exact identity and allocates
nothing.  The engine composites its own subject; these layers are meant to sit
under or over it according to the caller's compositing order.
"""

from __future__ import annotations

import math
import numbers
from dataclasses import dataclass

import cv2
import numpy as np

from studio_common import StudioError

__all__ = [
    "Atmosphere",
    "PALETTES",
    "Palette",
    "apply_atmosphere",
    "build_atmosphere",
    "describe_atmosphere",
    "resolve_palette",
]

TAU = 2.0 * math.pi

# Light gains: the stored multiplier arrays are normalized to 0..1 and these
# constants convert them to 0..255 additive levels at the frame stage.
_RAY_GAIN = 52.0
_MANDALA_GAIN = 34.0
_SMOKE_GAIN = 12.0
_PETAL_GAIN = 118.0
_DUST_GAIN = 120.0

_MANDALA_CENTER_Y = 0.40      # background rings sit around the head, not the feet
_MANDALA_HOLE = 0.13          # fraction of width left clear for the subject
_MANDALA_OUTER = 0.42         # outer radius as a fraction of width


@dataclass(frozen=True, slots=True)
class Palette:
    """Colour roles for atmosphere layers.  Components are 0..1 floats."""

    name: str
    aura: tuple[float, float, float]
    light: tuple[float, float, float]
    spark: tuple[float, float, float]
    smoke: tuple[float, float, float]
    petal: tuple[float, float, float]
    mandala: tuple[float, float, float]


PALETTES: dict[str, Palette] = {
    "sindoor": Palette(
        "sindoor",
        aura=(0.72, 0.10, 0.05),
        light=(1.00, 0.62, 0.18),
        spark=(1.00, 0.78, 0.36),
        smoke=(0.86, 0.64, 0.48),
        petal=(0.96, 0.44, 0.10),
        mandala=(0.66, 0.16, 0.08),
    ),
    "marigold": Palette(
        "marigold",
        aura=(0.76, 0.42, 0.06),
        light=(1.00, 0.80, 0.24),
        spark=(1.00, 0.90, 0.48),
        smoke=(0.88, 0.76, 0.54),
        petal=(1.00, 0.62, 0.08),
        mandala=(0.74, 0.44, 0.08),
    ),
    "ash": Palette(
        "ash",
        aura=(0.56, 0.57, 0.60),
        light=(0.92, 0.92, 0.90),
        spark=(1.00, 0.98, 0.90),
        smoke=(0.74, 0.74, 0.74),
        petal=(0.90, 0.88, 0.82),
        mandala=(0.62, 0.62, 0.64),
    ),
    "duotone": Palette(
        "duotone",
        aura=(0.20, 0.56, 0.62),
        light=(0.96, 0.80, 0.30),
        spark=(0.62, 0.96, 0.90),
        smoke=(0.54, 0.76, 0.74),
        petal=(0.98, 0.74, 0.22),
        mandala=(0.34, 0.72, 0.70),
    ),
}

_DEFAULT_PALETTE = Palette(
    "neutral",
    aura=(0.46, 0.32, 0.24),
    light=(0.96, 0.86, 0.70),
    spark=(1.00, 0.92, 0.72),
    smoke=(0.72, 0.68, 0.64),
    petal=(0.96, 0.80, 0.46),
    mandala=(0.62, 0.56, 0.50),
)


@dataclass(frozen=True, slots=True)
class Atmosphere:
    """Immutable, precomputed atmosphere descriptors.

    ``rays`` and ``mandala`` are full-frame multipliers in 0..1.  The particle
    arrays hold normalized coordinates and per-particle loop parameters:

    - ``dust``   ``(x0, y0, phase, size)``
    - ``smoke``  ``(x0, phase, rise_cycles, sway, size)``
    - ``petals`` ``(x0, phase, fall_cycles, sway, size, depth)``
    """

    rays: np.ndarray | None = None
    dust: np.ndarray | None = None
    smoke: np.ndarray | None = None
    petals: np.ndarray | None = None
    mandala: np.ndarray | None = None
    palette: Palette | None = None


# ---------------------------------------------------------------------------
# Palette resolution
# ---------------------------------------------------------------------------

def resolve_palette(name: str | None) -> Palette | None:
    """Resolve a palette name; ``None``/empty means no tint override."""

    if name is None:
        return None
    if isinstance(name, Palette):
        return name
    if not isinstance(name, str):
        raise StudioError("palette must be a name or None")
    text = name.strip().lower()
    if not text:
        return None
    palette = PALETTES.get(text)
    if palette is None:
        choices = ", ".join(sorted(PALETTES))
        raise StudioError(f"unknown palette: {name!r} (choose from {choices})")
    return palette


# ---------------------------------------------------------------------------
# Small numeric helpers
# ---------------------------------------------------------------------------

def _readonly(array: np.ndarray) -> np.ndarray:
    array.setflags(write=False)
    return array


def _strength(value, name: str, high: float = 2.0) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise StudioError(f"{name} must be a number in 0..{high:g}")
    number = float(value)
    if not math.isfinite(number):
        raise StudioError(f"{name} must be finite")
    return float(np.clip(number, 0.0, high))


def _count(value, name: str, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise StudioError(f"{name} must be an integer in 0..{high}")
    number = float(value)
    if not math.isfinite(number):
        raise StudioError(f"{name} must be finite")
    return int(np.clip(round(number), 0, high))


def _smoothstep(value):
    value = np.clip(value, 0.0, 1.0)
    return value * value * (3.0 - 2.0 * value)


# ---------------------------------------------------------------------------
# Build: god rays and dust
# ---------------------------------------------------------------------------

def _build_rays(
    width: int, height: int, strength: float, rng
) -> tuple[np.ndarray, list[tuple[float, float, float, float]]]:
    u = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
    v = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    count = int(rng.integers(3, 6))
    direction = 1.0 if float(rng.random()) < 0.5 else -1.0
    field = np.zeros((height, width), np.float32)
    beams: list[tuple[float, float, float, float]] = []
    for _ in range(count):
        cx = float(rng.uniform(0.08, 0.92))
        slant = direction * float(rng.uniform(0.10, 0.38))
        beam_width = float(rng.uniform(0.020, 0.055))
        depth = float(rng.uniform(0.35, 1.0))
        center = cx + slant * (v - np.float32(0.25))
        beam = np.exp(-((u - center) / np.float32(beam_width)) ** 2)
        # Narrow core plus a soft outer haze; both fade with distance down the
        # frame so the beams read as depth, not a flat overlay.
        beam = beam + np.float32(0.22) * np.exp(
            -((u - center) / np.float32(beam_width * 2.6)) ** 2
        )
        beam *= (np.float32(0.14) + np.float32(0.86) * np.exp(-np.float32(1.7) * v))
        beam *= np.float32(depth)
        field += beam.astype(np.float32)
        beams.append((cx, slant, beam_width, depth))
    peak = float(field.max())
    if peak <= 0.0:
        peak = 1.0
    field *= np.float32(min(1.0, strength * 0.5) * 0.90 / peak)
    np.clip(field, 0.0, 1.0, out=field)
    return _readonly(field[..., None]), beams


def _build_dust(width: int, height: int, strength: float, beams, rng) -> np.ndarray:
    count = max(6, int(round(44.0 * strength)))
    index = rng.integers(0, len(beams), size=count)
    y0 = rng.uniform(0.02, 0.86, size=count)
    x0 = np.empty(count, np.float32)
    for i in range(count):
        cx, slant, beam_width, _depth = beams[int(index[i])]
        offset = float(rng.normal(0.0, beam_width * 0.55))
        x0[i] = np.clip(cx + slant * (y0[i] - 0.25) + offset, 0.0, 1.0)
    dust = np.empty((count, 4), np.float32)
    dust[:, 0] = x0
    dust[:, 1] = y0.astype(np.float32)
    dust[:, 2] = rng.random(count, dtype=np.float32)
    dust[:, 3] = rng.uniform(1.1, 2.7, size=count).astype(np.float32)
    return _readonly(dust)


# ---------------------------------------------------------------------------
# Build: incense smoke, petals, mandala
# ---------------------------------------------------------------------------

def _build_smoke(strength: float, rng) -> np.ndarray:
    base = 8 + int(round(8.0 * strength))
    x0 = np.clip(0.50 + rng.normal(0.0, 0.045, size=base), 0.30, 0.70)
    phase = rng.random(base, dtype=np.float32)
    rise = rng.integers(1, 3, size=base).astype(np.float32)
    sway_mag = rng.uniform(0.010, 0.034, size=base) * (0.55 + 0.45 * strength)
    size = rng.uniform(26.0, 62.0, size=base) * (0.55 + 0.55 * strength)

    # Two strands share a centre and phase but sway in opposite directions,
    # interlacing as they rise: a braid, not one solid column.
    count = base * 2
    smoke = np.empty((count, 5), np.float32)
    smoke[0::2, 0] = x0
    smoke[1::2, 0] = x0
    smoke[0::2, 1] = phase
    smoke[1::2, 1] = phase
    smoke[0::2, 2] = rise
    smoke[1::2, 2] = rise
    smoke[0::2, 3] = sway_mag
    smoke[1::2, 3] = -sway_mag
    smoke[0::2, 4] = size
    smoke[1::2, 4] = size
    return _readonly(smoke)


def _build_petals(count: int, rng) -> np.ndarray:
    depth = rng.uniform(0.15, 1.0, size=count).astype(np.float32)
    petals = np.empty((count, 6), np.float32)
    petals[:, 0] = rng.uniform(-0.05, 1.05, size=count)
    petals[:, 1] = rng.random(count, dtype=np.float32)
    petals[:, 2] = rng.integers(1, 3, size=count).astype(np.float32)
    petals[:, 3] = rng.uniform(0.012, 0.055, size=count)
    petals[:, 4] = (rng.uniform(6.5, 12.0, size=count) * (0.55 + 0.75 * depth)).astype(
        np.float32
    )
    petals[:, 5] = depth
    return _readonly(petals)


def _build_mandala(width: int, height: int, strength: float, rng) -> np.ndarray:
    x = np.arange(width, dtype=np.float32)[None, :] - np.float32(width * 0.5)
    y = np.arange(height, dtype=np.float32)[:, None] - np.float32(
        height * _MANDALA_CENTER_Y
    )
    radius = np.sqrt(x * x + y * y) / np.float32(max(width, 1))
    theta = np.arctan2(y, x)

    rings = 7 + int(rng.integers(0, 4))
    spokes = 18 + int(rng.integers(0, 7))
    offset = float(rng.uniform(0.0, TAU))
    ring_phase = float(rng.uniform(0.0, 1.0))

    # Thin concentric bands, then sharp radial petal spokes gated between them.
    band = np.exp(
        -np.square(np.sin(np.pi * (radius * rings + np.float32(ring_phase)))) / 0.030
    )
    spoke = (0.5 + 0.5 * np.cos(spokes * theta + np.float32(offset))) ** 10
    petal_gate = 0.35 + 0.65 * band
    pattern = np.float32(0.62) * band + np.float32(0.58) * spoke * petal_gate

    inner = _smoothstep((radius - _MANDALA_HOLE) / 0.055)
    outer = 1.0 - _smoothstep((radius - _MANDALA_OUTER) / 0.080)
    field = np.clip(pattern * inner * outer, 0.0, 1.0).astype(np.float32)
    peak = float(field.max())
    if peak <= 0.0:
        peak = 1.0
    field *= np.float32(min(1.0, strength * 0.5) / peak)
    np.clip(field, 0.0, 1.0, out=field)
    return _readonly(field[..., None])


# ---------------------------------------------------------------------------
# Build entry point
# ---------------------------------------------------------------------------

def build_atmosphere(
    width,
    height,
    frame_count,
    seed,
    *,
    rays=0.0,
    smoke=0.0,
    petals=0,
    mandala=0.0,
    palette=None,
) -> Atmosphere | None:
    """Precompute an :class:`Atmosphere`, or ``None`` when nothing is enabled.

    Strengths clamp to 0..2 and the petal count clamps to 0..80.  Invalid or
    non-finite values raise :class:`StudioError`.  The RNG is created only here.

    ``frame_count`` validates the caller's loop contract but does not change the
    descriptors: every motion is expressed as integer cycles per loop.
    """

    if not all(isinstance(value, numbers.Integral) and not isinstance(value, bool)
               for value in (width, height, frame_count, seed)):
        raise StudioError("width, height, frame_count, and seed must be integers")
    width, height = int(width), int(height)
    frame_count, seed = int(frame_count), int(seed)
    if width <= 0 or height <= 0:
        raise StudioError("width and height must be positive")
    if frame_count <= 0:
        raise StudioError("frame_count must be positive")

    ray_strength = _strength(rays, "rays")
    smoke_strength = _strength(smoke, "smoke")
    mandala_strength = _strength(mandala, "mandala")
    petal_count = _count(petals, "petals", 80)

    resolved = palette if isinstance(palette, Palette) else resolve_palette(palette)
    if (
        ray_strength == 0.0
        and smoke_strength == 0.0
        and mandala_strength == 0.0
        and petal_count == 0
    ):
        if resolved is None:
            return None
        return Atmosphere(palette=resolved)

    rng = np.random.default_rng(seed)

    rays_array = None
    dust = None
    if ray_strength > 0.0:
        rays_array, beams = _build_rays(width, height, ray_strength, rng)
        dust = _build_dust(width, height, ray_strength, beams, rng)
    smoke_array = (
        _build_smoke(smoke_strength, rng) if smoke_strength > 0.0 else None
    )
    petals_array = _build_petals(petal_count, rng) if petal_count > 0 else None
    mandala_array = (
        _build_mandala(width, height, mandala_strength, rng)
        if mandala_strength > 0.0
        else None
    )
    return Atmosphere(
        rays=rays_array,
        dust=dust,
        smoke=smoke_array,
        petals=petals_array,
        mandala=mandala_array,
        palette=resolved,
    )


# ---------------------------------------------------------------------------
# Apply: per-frame compositing
# ---------------------------------------------------------------------------

def _blit(frame, patch, cx, cy, colour, gain) -> None:
    """Additively blit one small float32 patch at a possibly off-screen centre."""

    height, width = frame.shape[:2]
    patch_h, patch_w = patch.shape
    left = int(round(float(cx))) - patch_w // 2
    top = int(round(float(cy))) - patch_h // 2
    x0 = max(0, left)
    y0 = max(0, top)
    x1 = min(width, left + patch_w)
    y1 = min(height, top + patch_h)
    if x0 >= x1 or y0 >= y1:
        return
    piece = patch[y0 - top:y1 - top, x0 - left:x1 - left]
    view = frame[y0:y1, x0:x1]
    view[..., 0] += piece * np.float32(gain * colour[0])
    view[..., 1] += piece * np.float32(gain * colour[1])
    view[..., 2] += piece * np.float32(gain * colour[2])


def _gaussian_patch(sigma_x: float, sigma_y: float, amp: float) -> np.ndarray:
    rx = int(math.ceil(2.4 * sigma_x))
    ry = int(math.ceil(2.4 * sigma_y))
    xs = np.arange(-rx, rx + 1, dtype=np.float32)
    ys = np.arange(-ry, ry + 1, dtype=np.float32)
    gx = np.exp(-0.5 * (xs / np.float32(sigma_x)) ** 2)
    gy = np.exp(-0.5 * (ys / np.float32(sigma_y)) ** 2)
    return (gy[:, None] * gx[None, :]) * np.float32(amp)


def _add_mandala(frame, atm, phase, palette, scratch) -> None:
    base = atm.mandala
    if base is None:
        return
    height, width = frame.shape[:2]
    if base.shape[:2] != (height, width):
        raise StudioError("atmosphere arrays do not match the frame size")
    matrix = cv2.getRotationMatrix2D(
        (width * 0.5, height * _MANDALA_CENTER_Y), math.degrees(TAU * phase), 1.0
    )
    rotated = cv2.warpAffine(
        base[..., 0],
        matrix,
        (width, height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    tint = np.asarray(palette.mandala, np.float32) * np.float32(_MANDALA_GAIN)
    np.multiply(rotated[..., None], tint, out=scratch)
    frame += scratch


def _ray_affine(width: int, height: int, phase: float) -> tuple[np.ndarray, float, float]:
    """Return a shear/parallax warp and the base/shear shifts in pixels."""

    base_shift = width * 0.010 * math.sin(TAU * (phase + 0.12))
    shear = width * 0.016 * math.sin(TAU * (phase + 0.37))
    matrix = np.array(
        [[1.0, shear / max(height, 1), base_shift - shear * 0.5], [0.0, 1.0, 0.0]],
        np.float32,
    )
    return matrix, base_shift, shear


def _add_rays(frame, atm, phase, palette, scratch):
    rays = atm.rays
    if rays is None:
        return None, 0.0, 0.0
    height, width = frame.shape[:2]
    if rays.shape[:2] != (height, width):
        raise StudioError("atmosphere arrays do not match the frame size")
    matrix, base_shift, shear = _ray_affine(width, height, phase)
    shifted = cv2.warpAffine(
        rays[..., 0],
        matrix,
        (width, height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    tint = (
        np.asarray(palette.light, np.float32) * np.float32(0.78)
        + np.asarray(palette.aura, np.float32) * np.float32(0.22)
    ) * np.float32(_RAY_GAIN)
    np.multiply(shifted[..., None], tint, out=scratch)
    frame += scratch
    return shifted, base_shift, shear


def _add_dust(frame, atm, phase, palette, ray_field, base_shift, shear) -> None:
    dust = atm.dust
    if dust is None:
        return
    height, width = frame.shape[:2]
    for x0, y0, offset, size in dust:
        y = float(y0) * height + 4.0 * math.sin(TAU * (phase + float(offset)))
        x = (
            float(x0) * width
            + base_shift
            + shear * (float(y0) - 0.5)
            + 6.0 * math.sin(TAU * (phase + 2.0 * float(offset)))
        )
        if not (0.0 <= x < width and 0.0 <= y < height):
            continue
        value = 0.25
        if ray_field is not None:
            row = min(int(y), height - 1)
            column = min(int(x), width - 1)
            value += 0.75 * float(ray_field[row, column])
        sigma = max(1.0, float(size))
        patch = _gaussian_patch(sigma, sigma, value)
        _blit(frame, patch, x, y, palette.spark, _DUST_GAIN)


def _add_smoke(frame, atm, phase, palette) -> None:
    smoke = atm.smoke
    if smoke is None:
        return
    height, width = frame.shape[:2]
    for x0, offset, rise_cycles, sway, size in smoke:
        cycles = float(rise_cycles)
        phase_i = float(offset)
        progress = (cycles * phase + phase_i) % 1.0
        life = math.sin(math.pi * progress)
        if life <= 0.0:
            continue
        alpha = life ** 1.5
        x = (
            float(x0) * width
            + float(sway) * width * math.sin(TAU * (cycles * phase + phase_i))
            + 0.30 * float(sway) * width * math.sin(TAU * (2.0 * phase + phase_i))
        )
        y = height * (0.98 - 1.06 * progress)
        sigma_x = max(1.5, float(size) * (0.55 + 0.45 * progress))
        sigma_y = max(2.0, float(size) * (0.85 + 0.55 * progress))
        patch = _gaussian_patch(sigma_x, sigma_y, alpha)
        _blit(frame, patch, x, y, palette.smoke, _SMOKE_GAIN)


def _petal_patch(size: float, angle: float, amp: float) -> np.ndarray:
    half_w = max(1.0, 0.55 * size)
    half_h = max(1.0, size)
    extent_x = int(math.ceil(half_w)) + 1
    extent_y = int(math.ceil(half_h)) + 1
    ys = np.arange(-extent_y, extent_y + 1, dtype=np.float32)[:, None]
    xs = np.arange(-extent_x, extent_x + 1, dtype=np.float32)[None, :]
    cos_a = np.float32(math.cos(angle))
    sin_a = np.float32(math.sin(angle))
    u = xs * cos_a + ys * sin_a
    v = -xs * sin_a + ys * cos_a
    # A gentle S-curve turns the ellipse into a petal that visibly rotates.
    u = u + np.float32(0.20 * half_w) * np.sin(np.float32(math.pi) * v / half_h)
    r2 = (u / np.float32(half_w)) ** 2 + (v / np.float32(half_h)) ** 2
    shape = np.clip(1.0 - r2, 0.0, 1.0) ** np.float32(0.65)
    return (shape * np.float32(amp)).astype(np.float32)


def _add_petals(frame, atm, phase, palette) -> None:
    petals = atm.petals
    if petals is None:
        return
    height, width = frame.shape[:2]
    order = np.argsort(petals[:, 5], kind="stable")  # far to near
    for index in order:
        x0, offset, fall_cycles, sway, size, depth = petals[index]
        cycles = float(fall_cycles)
        phase_i = float(offset)
        progress = (cycles * phase + phase_i) % 1.0
        y = height * (1.10 * progress - 0.05)
        x = (
            float(x0) * width
            + float(sway) * width * math.sin(TAU * (cycles * phase + phase_i))
        )
        angle = TAU * (cycles * phase + phase_i)
        brightness = 0.45 + 0.55 * float(depth)
        patch = _petal_patch(float(size), angle, brightness)
        _blit(frame, patch, x, y, palette.petal, _PETAL_GAIN)


def apply_atmosphere(frame, phase, atm) -> np.ndarray:
    """Additively layer a built atmosphere onto ``frame`` for one loop phase.

    ``frame`` is RGB float32 ``(H, W, 3)`` in 0..255.  ``phase`` is the loop
    position in ``[0, 1)``.  ``None`` or an effect-free atmosphere is returned
    untouched and unallocated.  Values only ever increase, so the result stays
    non-negative and finite.
    """

    if atm is None:
        return frame
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.shape[2] != 3:
        raise StudioError("frame must be an RGB (H, W, 3) array")
    if (
        atm.mandala is None
        and atm.rays is None
        and atm.smoke is None
        and atm.petals is None
    ):
        return frame
    try:
        phase_value = float(phase)
    except (TypeError, ValueError) as exc:
        raise StudioError("phase must be a number") from exc
    if not math.isfinite(phase_value):
        raise StudioError("phase must be finite")
    phase_value = phase_value % 1.0

    palette = atm.palette if atm.palette is not None else _DEFAULT_PALETTE
    needs_scratch = atm.mandala is not None or atm.rays is not None
    scratch = np.empty_like(frame) if needs_scratch else None

    # 1. Mandala backdrop, then 2. god rays and dust motes.
    if scratch is not None:
        _add_mandala(frame, atm, phase_value, palette, scratch)
        ray_field, base_shift, shear = _add_rays(
            frame, atm, phase_value, palette, scratch
        )
    else:
        ray_field, base_shift, shear = None, 0.0, 0.0
    _add_dust(frame, atm, phase_value, palette, ray_field, base_shift, shear)
    # 3. Incense smoke, then 4. depth-sorted marigold petals.
    _add_smoke(frame, atm, phase_value, palette)
    _add_petals(frame, atm, phase_value, palette)
    return frame


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def describe_atmosphere(atm: Atmosphere | None) -> str:
    """One-line summary for logs and sidecars."""

    if atm is None:
        return "atmosphere: off"
    parts = [f"palette={atm.palette.name if atm.palette is not None else 'none'}"]
    if atm.rays is not None:
        parts.append(f"rays={float(atm.rays.max()):.2f}")
    if atm.dust is not None:
        parts.append(f"dust={len(atm.dust)}")
    if atm.smoke is not None:
        parts.append(f"smoke={len(atm.smoke)}")
    if atm.petals is not None:
        parts.append(f"petals={len(atm.petals)}")
    if atm.mandala is not None:
        parts.append(f"mandala={float(atm.mandala.max()):.2f}")
    return "atmosphere: " + " · ".join(parts)
