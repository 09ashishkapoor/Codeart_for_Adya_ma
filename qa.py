"""Pre-flight checks for rendered frames, drafts, presets, and batch manifests.

Everything here is pure: frames are in-memory uint8 arrays, presets are plain
mappings, and no function reads a file, spawns a process, or talks to ffmpeg.
Warnings are short, deterministic strings suitable for a GUI warning panel or
a CLI "checking..." line.
"""

from __future__ import annotations

import math
import numbers
from collections.abc import Mapping, Sequence

import numpy as np

from studio_common import SAFE_BOTTOM, SAFE_TOP

# A pixel at or below this luminance counts as black (about 5/255).
BLACK_LEVEL = 0.02
# A frame this dark is blank even if a few pixels are lit.
BLANK_MEAN = 0.03
# Luminance standard deviation below this reads as flat/empty.
LOW_CONTRAST_STD = 0.02
# Black coverage above this is effectively an empty frame.
BLANK_BLACK_FRACTION = 0.985
# A bright frame whose safe rectangle is this dark has a misplaced subject.
DARK_SAFE_AREA = 0.005

_SAFE_FRACTION_TOLERANCE = 0.002
_SAFE_PIXEL_TOLERANCE = 1.0


def _as_frame_array(frame):
    """Return ``frame`` as a 2-D float luminance array in the 0..1 range."""

    array = np.asarray(frame)
    if array.ndim == 2:
        values = array
    elif array.ndim == 3 and array.shape[2] in (3, 4):
        values = array[..., :3]
    else:
        raise ValueError("frame must have shape (H, W), (H, W, 3), or (H, W, 4)")
    if values.size == 0:
        raise ValueError("frame must not be empty")

    if values.dtype == np.bool_:
        values = values.astype(np.float64)
    else:
        values = values.astype(np.float64, copy=False)

    if array.ndim == 3:
        luminance = (0.2126 * values[..., 0]
                     + 0.7152 * values[..., 1]
                     + 0.0722 * values[..., 2])
    else:
        luminance = values

    if not np.all(np.isfinite(luminance)):
        raise ValueError("frame values must be finite")
    if luminance.max() > 1.0:
        luminance = luminance / 255.0
    return np.clip(luminance, 0.0, 1.0)


def _laplacian(luminance):
    """Four-neighbour Laplacian with edge padding (no scipy dependency)."""

    padded = np.pad(luminance, 1, mode="edge")
    center = padded[1:-1, 1:-1]
    return (padded[:-2, 1:-1] + padded[2:, 1:-1]
            + padded[1:-1, :-2] + padded[1:-1, 2:] - 4.0 * center)


def analyze_frame(frame) -> dict:
    """Measure a frame for blank/low-contrast pre-flight warnings.

    Accepts an RGB(A) or grayscale array in 0..255 or 0..1.  Returns luminance
    statistics in the 0..1 range plus the safe-area row window that produced
    ``safe_area_brightness``.
    """

    luminance = _as_frame_array(frame)
    height, width = luminance.shape

    safe_y0 = max(0, min(height - 1, int(round(SAFE_TOP * height))))
    safe_y1 = max(safe_y0 + 1, min(height, int(round(SAFE_BOTTOM * height))))
    safe = luminance[safe_y0:safe_y1]

    laplacian = _laplacian(luminance)
    return {
        "mean": float(luminance.mean()),
        "contrast": float(luminance.std()),
        "std": float(luminance.std()),
        "laplacian_variance": float(laplacian.var()),
        "black_fraction": float(np.count_nonzero(luminance <= BLACK_LEVEL)
                                / luminance.size),
        "safe_area_brightness": float(safe.mean()),
        "safe_area_rows": [safe_y0, safe_y1],
        "width": int(width),
        "height": int(height),
    }


def _number(value):
    if isinstance(value, (bool, np.bool_)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _unit_fraction(value):
    return value is not None and 0.0 <= value <= 1.0


def _placement_warning(placement):
    """Return one safe-area warning, or ``None`` when placement is fine."""

    if not isinstance(placement, Mapping):
        return None

    safe_top_fraction = _number(placement.get("safe_top_fraction"))
    safe_bottom_fraction = _number(placement.get("safe_bottom_fraction"))
    if safe_top_fraction is None:
        safe_top_fraction = SAFE_TOP
    if safe_bottom_fraction is None:
        safe_bottom_fraction = SAFE_BOTTOM

    safe_top_px = _number(placement.get("safe_top"))
    safe_bottom_px = _number(placement.get("safe_bottom"))
    safe_rect = placement.get("safe_rect")
    if (safe_top_px is None or safe_bottom_px is None) and isinstance(safe_rect, Sequence) \
            and not isinstance(safe_rect, (str, bytes)) and len(safe_rect) == 4:
        y0, y1 = _number(safe_rect[1]), _number(safe_rect[3])
        if y0 is not None and y1 is not None and y1 > y0:
            safe_top_px, safe_bottom_px = y0, y1

    top = _number(placement.get("top"))
    bottom = _number(placement.get("bottom"))
    bounds = placement.get("bounds")
    if top is None and bottom is None:
        if isinstance(bounds, Mapping):
            top = _number(bounds.get("top"))
            bottom = _number(bounds.get("bottom"))
        elif isinstance(bounds, Sequence) and not isinstance(bounds, (str, bytes)) \
                and len(bounds) == 2:
            top, bottom = _number(bounds[0]), _number(bounds[1])
    if top is None and bottom is None:
        top = _number(placement.get("y"))
        height = _number(placement.get("height"))
        if top is not None and height is not None:
            bottom = top + height
    if top is None:
        return None

    if bottom is not None and _unit_fraction(top) and _unit_fraction(bottom):
        if top < safe_top_fraction - _SAFE_FRACTION_TOLERANCE \
                or bottom > safe_bottom_fraction + _SAFE_FRACTION_TOLERANCE:
            return (
                "subject leaves the safe area "
                f"(top {top:.3f}, bottom {bottom:.3f}; "
                f"safe {safe_top_fraction:.2f}-{safe_bottom_fraction:.2f})"
            )
        return None

    if safe_top_px is None or safe_bottom_px is None:
        frame_height = _number(placement.get("frame_height"))
        if frame_height is None:
            frame_height = _number(placement.get("canvas_height"))
        if frame_height is not None and frame_height > 0:
            safe_top_px = safe_top_fraction * frame_height
            safe_bottom_px = safe_bottom_fraction * frame_height
    if safe_top_px is None or safe_bottom_px is None or bottom is None:
        return None

    if bottom + _SAFE_PIXEL_TOLERANCE < safe_top_px \
            or top > safe_bottom_px + _SAFE_PIXEL_TOLERANCE:
        return "subject is above the safe area"
    if top < safe_top_px - _SAFE_PIXEL_TOLERANCE \
            or bottom > safe_bottom_px + _SAFE_PIXEL_TOLERANCE:
        return (
            "subject leaves the safe area "
            f"(y {top:.0f}-{bottom:.0f}; safe {safe_top_px:.0f}-{safe_bottom_px:.0f})"
        )
    return None


def _truthy_requirement(value):
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "none", "off")
    return bool(value)


def _preset_depth_warning(preset):
    requires = preset.get("requires")
    if isinstance(requires, Mapping) and _truthy_requirement(requires.get("depth_model")):
        return "preset needs a depth model; install one or pick a preset without depth"

    look = preset.get("look")
    sources = [preset] if isinstance(preset, Mapping) else []
    if isinstance(look, Mapping):
        sources.append(look)
    for source in sources:
        depth = source.get("depth")
        if isinstance(depth, str) and depth.strip().lower() in ("", "off", "none", "false"):
            depth = None
        if _truthy_requirement(depth) or _truthy_requirement(source.get("depth_model")):
            return "preset needs a depth model; install one or pick a preset without depth"
    return None


def _preset_hash_warning(preset):
    expected = preset.get("expected_sha256")
    actual = preset.get("sha256")
    if not isinstance(expected, str) or not isinstance(actual, str):
        return None
    expected, actual = expected.strip().lower(), actual.strip().lower()
    if not expected or not actual or expected == actual:
        return None
    return "preset hash mismatch: expected sha256 does not match the preset"


def collect_warnings(*, metrics=None, font=None, placement=None, preset=None,
                     draft=False) -> list:
    """Collect concise pre-flight warnings for one prospective render.

    ``metrics`` is a :func:`analyze_frame` result; ``font`` is a resolved PIL
    font (``None`` means font discovery failed); ``placement`` is a
    ``fit_subject`` placement or a mapping with ``top``/``bottom`` or ``y`` and
    ``height`` bounds; ``preset`` is a parsed preset mapping.  Passing
    ``draft=True`` notes that the frame is only a scaled preview.
    """

    warnings = []

    if isinstance(metrics, Mapping):
        mean = _number(metrics.get("mean"))
        contrast = _number(metrics.get("contrast"))
        black_fraction = _number(metrics.get("black_fraction"))
        safe_brightness = _number(metrics.get("safe_area_brightness"))

        blank = (
            (black_fraction is not None and black_fraction >= BLANK_BLACK_FRACTION)
            or (mean is not None and mean <= BLANK_MEAN
                and (contrast is None or contrast <= LOW_CONTRAST_STD))
        )
        if blank:
            coverage = black_fraction if black_fraction is not None else 0.0
            warnings.append(
                f"frame is nearly blank ({coverage * 100:.0f}% black pixels)"
            )
        elif contrast is not None and contrast < LOW_CONTRAST_STD:
            warnings.append(
                f"frame has very low contrast (luminance std {contrast:.3f})"
            )

        if (not blank and safe_brightness is not None
                and safe_brightness < DARK_SAFE_AREA
                and mean is not None and mean > 0.05):
            warnings.append("frame is bright but the safe area is nearly black; "
                            "check the subject placement")

    if font is None:
        warnings.append("font is missing; set --font or ASCII_STUDIO_FONT "
                        "(the fallback font will be used)")

    placement_warning = _placement_warning(placement)
    if placement_warning is not None:
        warnings.append(placement_warning)

    if isinstance(preset, Mapping):
        depth_warning = _preset_depth_warning(preset)
        if depth_warning is not None:
            warnings.append(depth_warning)
        hash_warning = _preset_hash_warning(preset)
        if hash_warning is not None:
            warnings.append(hash_warning)

    if draft:
        warnings.append("draft preview: output is scaled down; warnings describe "
                        "the draft frame")

    return warnings


def _positive_dimension(value, name):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, numbers.Integral):
        raise ValueError(f"{name} must be a positive integer")
    value = int(value)
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _positive_scale(scale):
    if isinstance(scale, (bool, np.bool_)) or not isinstance(scale, numbers.Real):
        raise ValueError("scale must be a positive finite number")
    scale = float(scale)
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("scale must be a positive finite number")
    return scale


def _even(value):
    result = int(math.floor(value))
    result -= result % 2
    return max(2, result)


def draft_dimensions(width, height, scale=3) -> tuple:
    """Return the even draft size for a full-size frame at ``scale``."""

    width = _positive_dimension(width, "width")
    height = _positive_dimension(height, "height")
    scale = _positive_scale(scale)
    scaled_width, scaled_height = width / scale, height / scale
    if scaled_width < 1.0 or scaled_height < 1.0:
        raise ValueError("scale is too large for the requested frame size")
    return _even(scaled_width), _even(scaled_height)


_COVER_OFF = {"", "off", "none", "false", "0"}


def _is_cover(record):
    cover = record.get("cover")
    if isinstance(cover, str):
        return cover.strip().lower() not in _COVER_OFF
    if cover is not None:
        return bool(cover)
    if _truthy_requirement(record.get("is_cover")):
        return True
    role = record.get("role") or record.get("kind")
    return isinstance(role, str) and role.strip().lower() == "cover"


def manifest_summary(records) -> dict:
    """Summarise batch manifest records.

    Always returns ``total``/``ok``/``failed``/``skipped``; adds ``cancelled``
    when present and ``covers`` when records carry cover information.
    """

    records = [] if records is None else list(records)
    summary = {"total": len(records), "ok": 0, "failed": 0, "skipped": 0}
    cancelled = 0
    covers = 0
    has_cover_info = False
    for record in records:
        if not isinstance(record, Mapping):
            continue
        status = record.get("status")
        if status == "ok":
            summary["ok"] += 1
        elif status == "failed":
            summary["failed"] += 1
        elif status == "skipped":
            summary["skipped"] += 1
        elif status == "cancelled":
            cancelled += 1
        if any(key in record for key in ("cover", "is_cover", "role", "kind")):
            has_cover_info = True
            if _is_cover(record):
                covers += 1
    if cancelled:
        summary["cancelled"] = cancelled
    if has_cover_info:
        summary["covers"] = covers
    return summary
