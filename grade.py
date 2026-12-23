"""Photo preparation for looks that must read on a phone screen.

Glyphs are only as good as the photo underneath them.  A black stone murti is
mostly darker than the braille ink cut-off, so without help its limbs and face
simply vanish.  This module holds the opt-in steps that fix that before any
glyph is drawn:

* :func:`fill_subject` frames the cutout large, for a 9:16 feed;
* :func:`lift_subject` opens the shadows inside the subject only;
* :func:`invert_subject` flips subject tone, so dark stone becomes dense ink in
  the paper looks while the empty background stays paper.

Everything is a pure function of its inputs and runs once per render.
"""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

from studio_common import H, StudioError, W, subject_bbox

#: Subject width may exceed the canvas by this much before it is limited.
FILL_OVERSCAN = 1.08
#: Tallest subject, as a fraction of the canvas height.
FILL_HEIGHT = 0.90
#: Islands smaller than this fraction of the main subject are cutout debris.
ISLAND_FRACTION = 0.02
#: Exact-black regions larger than this canvas fraction are cutout holes.
HOLE_FRACTION = 0.0006
#: Pixels trimmed from the matte, removing the bright rim of the old background.
RIM_TRIM = 5
#: Soft fade where the photo itself ended, as a fraction of the canvas height.
CROP_FADE = 0.06
#: Median subject luminance a full lift aims for.
LIFT_TARGET = 0.44

_LUMA = np.array([0.299, 0.587, 0.114], dtype=np.float32)


def _drop_islands(alpha: np.ndarray) -> np.ndarray:
    """Zero every matte component that is tiny next to the largest one."""
    solid = (alpha >= 32).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(solid, connectivity=8)
    if count <= 2:
        return alpha
    areas = stats[:, cv2.CC_STAT_AREA].copy()
    areas[0] = 0
    keep = areas >= areas.max() * ISLAND_FRACTION
    keep[0] = True  # soft edge pixels around kept components stay untouched
    return np.where(keep[labels], alpha, 0).astype(np.uint8)


def _drop_holes(rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Reopen background holes that the cutout filled with exact black.

    ``refine_cutout`` makes enclosed gaps (between an arm and the body) opaque
    but has no colour for them.  That is invisible on a black field and wrong
    everywhere else.  Real shadows are noisy, so a large run of exact black is
    a hole, not stone.
    """
    black = ((rgb.max(axis=2) == 0) & (alpha > 0)).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(black, connectivity=4)
    if count <= 1:
        return alpha
    large = stats[:, cv2.CC_STAT_AREA] >= alpha.size * HOLE_FRACTION
    large[0] = False
    return np.where(large[labels], 0, alpha).astype(np.uint8)


def clean_matte(rgba: Image.Image) -> Image.Image:
    """Remove islands, filled holes, and the bright rim from a cutout."""
    values = np.asarray(rgba)
    alpha = values[..., 3]
    if int(alpha.min()) == 255:
        return rgba  # a photo without a cutout has no matte to clean
    alpha = _drop_islands(_drop_holes(values[..., :3], alpha))
    # Trim in proportion to the photo so the rim goes at every resolution.
    radius = max(1, round(RIM_TRIM * max(rgba.size) / H))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1,) * 2)
    # Outside the photo is not background: the subject may continue there.
    trimmed = cv2.erode(alpha, kernel, borderType=cv2.BORDER_CONSTANT, borderValue=255)
    trimmed = cv2.GaussianBlur(trimmed, (3, 3), 0)
    if int(trimmed.max()) < 32:
        return rgba  # a hairline subject must not be trimmed away
    out = values.copy()
    out[..., 3] = trimmed
    return Image.fromarray(out, "RGBA")


def _crop_fade(size, touches, placed) -> np.ndarray:
    """1.0 inside, easing to 0 along edges where the photo cut the subject."""
    width, height = size
    x, y, scaled_w, scaled_h = placed
    fade = np.ones((height, width), dtype=np.float32)
    band = CROP_FADE * H

    def ramp(distance):
        t = np.clip(distance / band, 0.0, 1.0)
        return t * t * (3.0 - 2.0 * t)

    xs = np.arange(width, dtype=np.float32)[None, :]
    ys = np.arange(height, dtype=np.float32)[:, None]
    left, top, right, bottom = touches
    # An edge that runs off the canvas needs no fade: the screen crops it.
    if left and x > 0:
        fade = fade * ramp(xs - x)
    if right and x + scaled_w < width:
        fade = fade * ramp(x + scaled_w - xs)
    if top and y > 0:
        fade = fade * ramp(ys - y)
    if bottom and y + scaled_h < height:
        fade = fade * ramp(y + scaled_h - ys)
    return fade


def fill_subject(rgba: Image.Image):
    """Frame a subject large on the 1080x1920 canvas.

    Same return shape as :func:`studio_common.fit_subject`.  A cutout is scaled
    until it is nearly as wide as the canvas (or :data:`FILL_HEIGHT` tall); an
    uncut photo covers the whole canvas.
    """
    if not isinstance(rgba, Image.Image) or rgba.mode != "RGBA":
        raise StudioError("rgba must be a PIL RGBA image")
    rgba = clean_matte(rgba)
    bbox = subject_bbox(rgba.getchannel("A"))
    if bbox is None:
        raise StudioError("image has no visible subject (alpha is empty)")
    subject = rgba.crop(bbox)
    full_photo = int(np.asarray(subject.getchannel("A")).min()) == 255
    if full_photo:
        scale = max(W / subject.width, H / subject.height)
    else:
        scale = min(FILL_OVERSCAN * W / subject.width, FILL_HEIGHT * H / subject.height)
    width = max(1, round(subject.width * scale))
    height = max(1, round(subject.height * scale))
    fitted = subject.resize((width, height), Image.Resampling.LANCZOS)
    x, y = (W - width) // 2, (H - height) // 2

    canvas = Image.new("RGB", (W, H), (0, 0, 0))
    canvas.paste(fitted, (x, y), fitted)
    mask = Image.new("L", (W, H), 0)
    mask.paste(fitted.getchannel("A"), (x, y))
    if not full_photo:
        touches = (bbox[0] <= 2, bbox[1] <= 2,
                   bbox[2] >= rgba.width - 2, bbox[3] >= rgba.height - 2)
        fade = _crop_fade((W, H), touches, (x, y, width, height))
        canvas = Image.fromarray(
            (np.asarray(canvas, np.float32) * fade[..., None]).astype(np.uint8))
        mask = Image.fromarray((np.asarray(mask, np.float32) * fade).astype(np.uint8))

    left, top = max(0, x), max(0, y)
    placement = {
        "x": left, "y": top,
        "width": min(W, x + width) - left, "height": min(H, y + height) - top,
        "safe_area": False, "margin": 0.0,
        "safe_rect": [0, 0, W, H], "available_rect": [0, 0, W, H],
        "safe_left": 0, "safe_top": 0, "safe_right": W, "safe_bottom": H,
        "source_bbox": list(bbox), "framing": "fill",
    }
    return canvas, mask, placement


def _weights(rgb: np.ndarray, mask) -> np.ndarray:
    """Subject weight per pixel; without a matte the visible photo is the subject."""
    if mask is not None:
        return np.asarray(mask, dtype=np.float32) / 255.0
    return (rgb.max(axis=2) > 0.02).astype(np.float32)


def _retone(rgb: np.ndarray, old: np.ndarray, new: np.ndarray) -> np.ndarray:
    """Move luminance ``old`` to ``new`` keeping hue, without neon shadows."""
    gain = np.minimum(new / np.maximum(old, 0.02), 7.0)
    out = rgb * gain[..., None]
    # Whatever the gain cap or clipping loses comes back as neutral light.
    out = np.clip(out, 0.0, 1.0)
    out += np.maximum(new - out @ _LUMA, 0.0)[..., None]
    return np.clip(out, 0.0, 1.0)


def lift_subject(image: Image.Image, mask, amount: float) -> Image.Image:
    """Open shadows and even out local contrast inside the subject.

    ``amount`` blends from the untouched photo (0) to the full grade (1).
    """
    if amount <= 0.0:
        return image
    rgb = np.asarray(image, dtype=np.float32) / 255.0
    weight = _weights(rgb, mask)
    inside = weight > 0.5
    if int(inside.sum()) < 64:
        return image
    lum = rgb @ _LUMA
    lo, hi = np.percentile(lum[inside], [1.0, 99.5])
    if hi - lo < 1e-3:
        return image
    tone = np.clip((lum - lo) / (hi - lo), 0.0, 1.0)

    # The background would drag the local histograms down, so park it at the
    # subject's median while equalising.
    median = float(np.median(tone[inside]))
    field = np.where(inside, tone, median)
    clahe = cv2.createCLAHE(clipLimit=2.6, tileGridSize=(8, 5))
    field = clahe.apply((field * 255.0).astype(np.uint8)).astype(np.float32) / 255.0
    middle = float(np.clip(np.median(field[inside]), 0.02, 0.98))
    gamma = float(np.clip(np.log(LIFT_TARGET) / np.log(middle), 0.35, 1.6))
    field = field ** gamma
    # Fine detail (eyes, jewellery) is what survives the glyph grid least.
    field = np.clip(field + 0.6 * (field - cv2.GaussianBlur(field, (0, 0), 6)), 0.0, 1.0)

    target = lum + (field - lum) * float(amount)
    out = _retone(rgb, lum, target)
    out = rgb + (out - rgb) * weight[..., None]
    return Image.fromarray((np.clip(out, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8))


def invert_subject(image: Image.Image, mask) -> Image.Image:
    """Negative of the subject's luminance; hue and the background are kept."""
    rgb = np.asarray(image, dtype=np.float32) / 255.0
    weight = _weights(rgb, mask)
    lum = rgb @ _LUMA
    out = _retone(rgb, lum, 1.0 - lum) * weight[..., None]
    return Image.fromarray((np.clip(out, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8))


__all__ = ["clean_matte", "fill_subject", "invert_subject", "lift_subject"]
