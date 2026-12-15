"""Deterministic motion accents for the glyph engine.

``apply_accent`` layers one authored motion idea over a finished uint8 RGB
frame.  Ambient accents (``drift``, ``scan``, ``pulse``) loop exactly: progress
0 and 1 produce bit-identical output.  ``one_shot=True`` turns any accent into
an envelope that contributes nothing at progress 0, peaks, and settles back to
the untouched frame at progress 1.

No I/O, no OpenCV, and no per-frame RNG state: every random field is drawn from
a generator seeded per call, so repeated frames are reproducible.
"""

from __future__ import annotations

import math

import numpy as np

from studio_common import StudioError

__all__ = ["ACCENTS", "apply_accent"]

ACCENTS = (
    "off",
    "beam-sweep",
    "ember-burst",
    "decrypt",
    "burn",
    "drift",
    "scan",
    "pulse",
)

_TAU = 2.0 * math.pi
_SEED_MASK = 0xFFFFFFFFFFFFFFFF


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _rng(seed, salt: int) -> np.random.Generator:
    """Return a generator that depends only on the integer seed and salt."""
    return np.random.default_rng((int(seed) & _SEED_MASK) ^ salt)


def _one_shot_env(progress: float, rise: float = 0.2) -> float:
    """Zero at both ends, peaking after ``rise``; used by one-shot accents."""
    if progress <= 0.0 or progress >= 1.0:
        return 0.0
    rise = min(max(float(rise), 1e-3), 1.0)
    return min(progress / rise, 1.0) * (1.0 - progress)


def _upsample(field: np.ndarray, height: int, width: int) -> np.ndarray:
    """Nearest-neighbour expand a coarse field to ``height`` x ``width``."""
    rows, cols = field.shape[:2]
    step_y = max(1, int(math.ceil(height / rows)))
    step_x = max(1, int(math.ceil(width / cols)))
    grown = np.repeat(np.repeat(field, step_y, axis=0), step_x, axis=1)
    return grown[:height, :width]


def _finish(frame: np.ndarray) -> np.ndarray:
    """Clip a float frame to byte range and return uint8."""
    return np.clip(frame, 0.0, 255.0).astype(np.uint8)


def _coarse_shape(height: int, width: int, cell: int) -> tuple[int, int]:
    return max(1, int(math.ceil(height / cell))), max(1, int(math.ceil(width / cell)))


# ---------------------------------------------------------------------------
# Accents
# ---------------------------------------------------------------------------

def _beam_sweep(frame, progress, seed, strength, one_shot):
    """A soft diagonal band of light travelling across the stage."""
    height, width = frame.shape[:2]
    if width > 1:
        xs = np.arange(width, dtype=np.float32) / (width - 1)
    else:
        xs = np.zeros(width, dtype=np.float32)
    if height > 1:
        ys = np.arange(height, dtype=np.float32) / (height - 1)
    else:
        ys = np.zeros(height, dtype=np.float32)
    diagonal = 0.5 * (xs[None, :] + ys[:, None])

    if one_shot:
        phase = float(progress)
        center = phase
        envelope = _one_shot_env(phase, 0.15)
    else:
        phase = float(progress) % 1.0
        center = 0.5 - 0.5 * math.cos(_TAU * phase)
        envelope = 1.0

    sigma = 0.075
    band = np.exp(-0.5 * ((diagonal - center) / sigma) ** 2)
    band += 0.35 * np.exp(-0.5 * ((diagonal - center) / (sigma * 2.4)) ** 2)

    tint = np.array([1.0, 0.93, 0.74], dtype=np.float32)
    light = band[..., None] * tint * (85.0 * strength * envelope)
    return _finish(frame.astype(np.float32) + light)


def _ember_burst(frame, progress, seed, strength, one_shot):
    """Deterministic warm embers rising from the lower edge."""
    height, width = frame.shape[:2]
    rng = _rng(seed, 0xE3B3)
    count = 160
    base_x = rng.random(count)
    base_y = rng.random(count)
    cycles = rng.integers(1, 4, count).astype(np.float32)
    phase = rng.random(count)
    size = rng.uniform(1.5, 3.5, count)
    bright = rng.uniform(0.35, 1.0, count)

    if one_shot:
        time = float(progress)
        envelope = _one_shot_env(time, 0.2)
        rise = time * (0.8 + 0.2 * cycles) + 0.1 * base_y
        y = (1.0 - rise) * (height + 1) - 1.0
        sway = np.sin(_TAU * (time * 2.0 + phase)) * (width * 0.015)
    else:
        time = float(progress) % 1.0
        envelope = 1.0
        rise = (base_y + cycles * time) % 1.0
        y = (1.0 - rise) * (height + 1) - 1.0
        sway = np.sin(_TAU * (time * 2.0 + phase)) * (width * 0.02)

    flicker = 0.6 + 0.4 * np.sin(_TAU * (2.0 * time + phase))
    x = base_x * width + sway

    glow = np.zeros((height, width), dtype=np.float32)
    for index in range(count):
        cx = float(x[index])
        cy = float(y[index])
        radius = float(size[index])
        if cx < -radius or cx > width - 1 + radius:
            continue
        if cy < -radius or cy > height - 1 + radius:
            continue
        x0 = max(0, int(math.floor(cx - radius)))
        x1 = min(width, int(math.ceil(cx + radius)) + 1)
        y0 = max(0, int(math.floor(cy - radius)))
        y1 = min(height, int(math.ceil(cy + radius)) + 1)
        if x1 <= x0 or y1 <= y0:
            continue
        dx = np.arange(x0, x1, dtype=np.float32)[None, :] - cx
        dy = np.arange(y0, y1, dtype=np.float32)[:, None] - cy
        patch = np.exp(-(dx * dx + dy * dy) / (2.0 * (radius * 0.75) ** 2))
        patch *= float(bright[index] * flicker[index])
        window = glow[y0:y1, x0:x1]
        glow[y0:y1, x0:x1] = np.maximum(window, patch)

    tint = np.array([1.0, 0.52, 0.16], dtype=np.float32)
    light = glow[..., None] * tint * (150.0 * strength * envelope)
    return _finish(frame.astype(np.float32) + light)


def _decrypt(frame, progress, seed, strength, one_shot):
    """Block static that reveals the frame as progress advances."""
    height, width = frame.shape[:2]
    cell = max(4, min(height, width) // 10)
    rows, cols = _coarse_shape(height, width, cell)
    rng = _rng(seed, 0xDEC0)
    noise = rng.random((rows, cols, 3), dtype=np.float32)
    gate = rng.random((rows, cols), dtype=np.float32)

    if one_shot:
        visible_fraction = _one_shot_env(progress, 0.08)
    else:
        phase = float(progress) % 1.0
        visible_fraction = 0.30 + 0.70 * math.cos(math.pi * phase) ** 2

    mask = _upsample((gate < visible_fraction).astype(np.float32), height, width)
    static = _upsample(noise, height, width)
    alpha = mask * min(1.0, 0.85 * strength)
    tint = np.array([0.72, 1.0, 0.78], dtype=np.float32)
    base = frame.astype(np.float32)
    out = base * (1.0 - alpha[..., None]) + static * 255.0 * tint * alpha[..., None]
    return _finish(out)


def _burn(frame, progress, seed, strength, one_shot):
    """Warm edge erosion with a flickering ember light."""
    height, width = frame.shape[:2]
    base = frame.astype(np.float32)
    lum = base[..., 0] * 0.299 + base[..., 1] * 0.587 + base[..., 2] * 0.114

    gx = np.zeros_like(lum)
    gy = np.zeros_like(lum)
    if width > 1:
        gx[:, 1:-1] = lum[:, 2:] - lum[:, :-2]
    if height > 1:
        gy[1:-1, :] = lum[2:, :] - lum[:-2, :]
    edge = np.abs(gx) + np.abs(gy)
    peak = float(edge.max())
    if peak > 1e-6:
        edge /= peak

    cell = max(4, min(height, width) // 8)
    rows, cols = _coarse_shape(height, width, cell)
    rng = _rng(seed, 0xB064)
    coarse = rng.random((rows, cols), dtype=np.float32)
    coarse = (
        coarse
        + np.roll(coarse, 1, axis=0)
        + np.roll(coarse, -1, axis=0)
        + np.roll(coarse, 1, axis=1)
        + np.roll(coarse, -1, axis=1)
    ) / 5.0
    texture = _upsample(coarse, height, width)

    if one_shot:
        time = float(progress)
        envelope = _one_shot_env(time, 0.25)
    else:
        time = float(progress) % 1.0
        envelope = 1.0

    flicker = 0.5 + 0.5 * np.sin(_TAU * (2.0 * time + texture))
    erosion = np.clip(edge * (0.25 + 0.55 * flicker), 0.0, 1.0) * envelope
    glow = edge * (0.35 + 0.65 * flicker) * envelope

    warm = np.array([1.0, 0.46, 0.12], dtype=np.float32)
    out = base * (1.0 - 0.55 * erosion[..., None] * min(1.0, strength))
    light = glow + 0.05 * flicker * envelope
    out += warm * light[..., None] * (110.0 * strength)
    return _finish(out)


def _drift(frame, progress, seed, strength, one_shot):
    """Loop-safe whole-frame roll; a background drift with no seam."""
    height, width = frame.shape[:2]
    if one_shot:
        wave = _one_shot_env(progress, 0.25)
    else:
        wave = 0.5 - 0.5 * math.cos(_TAU * (float(progress) % 1.0))

    dx = int(round(width * 0.05 * strength * wave))
    dy = int(round(height * 0.035 * strength * wave))
    rolled = np.roll(frame, shift=(dy, dx), axis=(0, 1))
    return rolled.astype(np.uint8, copy=False)


def _scan(frame, progress, seed, strength, one_shot):
    """A horizontal scan band travelling over the frame."""
    height, width = frame.shape[:2]
    if height > 1:
        ys = np.arange(height, dtype=np.float32) / (height - 1)
    else:
        ys = np.zeros(height, dtype=np.float32)

    if one_shot:
        center = float(progress)
        envelope = _one_shot_env(progress, 0.15)
    else:
        phase = float(progress) % 1.0
        center = 0.5 - 0.5 * math.cos(_TAU * phase)
        envelope = 1.0

    core = np.exp(-0.5 * ((ys - center) / 0.012) ** 2)
    halo = np.exp(-0.5 * ((ys - center) / 0.075) ** 2)
    band = 0.75 * core + 0.45 * halo

    tint = np.array([0.62, 0.82, 1.0], dtype=np.float32)
    light = band[:, None, None] * tint * (105.0 * strength * envelope)
    return _finish(frame.astype(np.float32) + light)


def _pulse(frame, progress, seed, strength, one_shot):
    """Whole-frame brightness swell."""
    if one_shot:
        envelope = _one_shot_env(progress, 0.2)
    else:
        envelope = 0.5 - 0.5 * math.cos(_TAU * (float(progress) % 1.0))

    gain = 0.45 * strength * envelope
    base = frame.astype(np.float32)
    return _finish(base * (1.0 + gain) + 8.0 * gain)


_ACCENT_FUNCTIONS = {
    "beam-sweep": _beam_sweep,
    "ember-burst": _ember_burst,
    "decrypt": _decrypt,
    "burn": _burn,
    "drift": _drift,
    "scan": _scan,
    "pulse": _pulse,
}


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def apply_accent(
    frame: np.ndarray,
    accent: str = "off",
    *,
    progress: float = 0.0,
    seed: int = 0,
    strength: float = 1.0,
    one_shot: bool = False,
) -> np.ndarray:
    """Apply one motion accent to an RGB uint8 frame.

    ``off`` returns ``frame`` itself.  Every other accent returns a new uint8
    image of the same shape.  With ``one_shot=True`` the accent contributes
    nothing at progress 0 and 1, so an intro/outro can settle back onto the
    normal frame.  Without it, motion is periodic and progress 0 equals 1.
    """
    if accent not in ACCENTS:
        raise StudioError(f"unknown motion accent: {accent}")
    if accent == "off":
        return frame

    try:
        phase = float(progress)
        gain = float(strength)
        seed_value = int(seed)
    except (TypeError, ValueError) as exc:
        raise StudioError("progress, strength, and seed must be numeric") from exc
    if not (math.isfinite(phase) and math.isfinite(gain)):
        raise StudioError("progress and strength must be finite")
    if gain <= 0.0:
        return frame

    phase = min(max(phase, 0.0), 1.0)
    if one_shot and (phase <= 0.0 or phase >= 1.0):
        return frame

    image = np.asarray(frame)
    if image.ndim != 3 or image.shape[2] != 3:
        raise StudioError("frame must be an HxWx3 RGB image")

    accent_function = _ACCENT_FUNCTIONS[accent]
    return accent_function(image, phase, seed_value, gain, bool(one_shot))
