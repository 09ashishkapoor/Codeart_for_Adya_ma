"""Depth estimation, parallax sampling, and depth-of-field for the glyph engine.

Depth inference is optional: it only runs when a model path is supplied or
``ASCII_STUDIO_DEPTH_MODEL`` is set, and requires ``onnxruntime``.  Everything
else here is NumPy/OpenCV/Pillow and never touches the network.

Typical use::

    field = depth.make_depth_field(depth.estimate_depth(image), focus=0.45)
    cells = depth.sample_depth_cells(source, field.values, zoom, pan_x, pan_y,
                                     grid=grid, focus=field.focus,
                                     strength=field.strength, **motion)
    cells = depth.defocus(cells, depth_cells, focus=field.focus,
                          strength=field.strength)
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from studio_common import StudioError

DEPTH_MODEL_ENV = "ASCII_STUDIO_DEPTH_MODEL"
DEPTH_PREPROCESS_MODES = ("auto", "imagenet-rgb", "imagenet-bgr", "none")
_IMAGENET_MEAN = np.asarray((0.485, 0.456, 0.406), dtype=np.float32)
_IMAGENET_STD = np.asarray((0.229, 0.224, 0.225), dtype=np.float32)
DEFAULT_MODEL_INPUT = 518
_CELL_OFFSETS = 3          # sub-samples per axis for cell area averaging
_STRETCH_PERCENTILES = (1.0, 99.0)
_DEGENERATE_SPAN = 1e-6


@dataclass(frozen=True)
class DepthField:
    """A normalised depth map plus the focus plane and effect strength."""

    values: np.ndarray
    focus: float
    strength: float


def _unit(name: str, value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise StudioError(f"{name} must be a number in [0, 1]") from exc
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        raise StudioError(f"{name} must be in [0, 1]")
    return number


def _finite(name: str, value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise StudioError(f"{name} must be a finite number") from exc
    if not math.isfinite(number):
        raise StudioError(f"{name} must be a finite number")
    return number


def _positive(name: str, value) -> float:
    number = _finite(name, value)
    if number <= 0.0:
        raise StudioError(f"{name} must be greater than 0")
    return number


def _detail(exc: BaseException) -> str:
    text = " ".join(str(exc).split())
    return text[:240] if text else type(exc).__name__


def normalise_depth(values) -> np.ndarray:
    """Return a finite float32 HxW depth map stretched to 0..1.

    Percentiles 1..99 define the interval so isolated outliers do not flatten
    the field.  A flat field falls back to the finite min/max span and then, if
    still flat, to a neutral 0.5 everywhere.  Non-finite samples become the
    lower percentile and are never propagated.
    """
    array = np.asarray(values, dtype=np.float32)
    if array.ndim != 2:
        raise StudioError("depth values must be a 2-D array")
    if array.size == 0:
        raise StudioError("depth values must not be empty")

    finite = np.isfinite(array)
    if not finite.any():
        return np.zeros(array.shape, dtype=np.float32)

    samples = array[finite]
    lo, hi = (float(v) for v in np.percentile(samples, _STRETCH_PERCENTILES))
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi - lo < _DEGENERATE_SPAN:
        lo, hi = float(samples.min()), float(samples.max())
    span = hi - lo
    if span < _DEGENERATE_SPAN:
        return np.full(array.shape, 0.5, dtype=np.float32)

    filled = np.where(finite, array, lo)
    out = (filled - lo) / span
    return np.clip(out, 0.0, 1.0).astype(np.float32, copy=False)


def make_depth_field(depth, *, focus=0.5, strength=1.0) -> DepthField:
    """Validate focus/strength and freeze a normalised :class:`DepthField`."""
    focus = _unit("focus", focus)
    strength = _unit("strength", strength)
    values = normalise_depth(depth)
    values.setflags(write=False)
    return DepthField(values=values, focus=focus, strength=strength)


def _model_input_size(shape) -> tuple[int, int]:
    """Read (height, width) from an ONNX input shape, falling back to 518."""
    dims = list(shape or [])
    if len(dims) >= 2:
        try:
            height, width = int(dims[-2]), int(dims[-1])
        except (TypeError, ValueError):
            height = width = 0
        if height > 0 and width > 0:
            return height, width
    return DEFAULT_MODEL_INPUT, DEFAULT_MODEL_INPUT


def resolve_preprocess(mode: str, model_name: str = "") -> str:
    """Resolve ``auto`` to the model family's expected colour/normalisation."""
    if mode not in DEPTH_PREPROCESS_MODES:
        raise StudioError(
            "depth preprocess must be one of " + ", ".join(DEPTH_PREPROCESS_MODES)
        )
    if mode != "auto":
        return mode
    name = str(model_name).lower()
    return "imagenet-bgr" if "midas" in name else "imagenet-rgb"


def estimate_depth(image: Image.Image, model_path: str | None = None,
                   *, preprocess: str = "auto") -> np.ndarray:
    """Estimate a normalised depth map for one image with a local ONNX model.

    The model is resolved from ``model_path`` or ``ASCII_STUDIO_DEPTH_MODEL``;
    nothing is downloaded and the file must already exist.  ``preprocess`` is
    ``auto`` (MiDaS -> BGR, Depth Anything -> RGB), ``imagenet-rgb``,
    ``imagenet-bgr``, or ``none`` (plain 0..1 RGB).  The first output is resized
    back to the source size and normalised.
    """
    resolved = model_path or os.environ.get(DEPTH_MODEL_ENV)
    if not resolved:
        raise StudioError(
            "depth model not configured: pass --depth-model PATH or set "
            "ASCII_STUDIO_DEPTH_MODEL"
        )

    path = Path(resolved).expanduser()
    if not path.is_file():
        raise StudioError(f"depth model not found: {path}")

    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise StudioError(
            "depth estimation requires onnxruntime (pip install onnxruntime)"
        ) from exc

    if not isinstance(image, Image.Image):
        raise StudioError("depth estimation requires a PIL image")
    rgb = image.convert("RGB")
    src_w, src_h = rgb.size

    try:
        session = ort.InferenceSession(
            str(path), providers=["CPUExecutionProvider"]
        )
    except Exception as exc:
        raise StudioError(f"could not load depth model: {_detail(exc)}") from exc

    inputs = session.get_inputs()
    if not inputs:
        raise StudioError("depth model has no inputs")
    model_input = inputs[0]
    in_h, in_w = _model_input_size(getattr(model_input, "shape", None))

    resized = rgb.resize((in_w, in_h), Image.Resampling.BILINEAR)
    pixels = np.asarray(resized, dtype=np.float32) / 255.0
    resolved = resolve_preprocess(preprocess, path.name)
    if resolved == "imagenet-bgr":
        pixels = pixels[..., ::-1]
    if resolved != "none":
        pixels = (pixels - _IMAGENET_MEAN) / _IMAGENET_STD
    tensor = np.ascontiguousarray(pixels.transpose(2, 0, 1)[None, ...])

    try:
        outputs = session.run(None, {model_input.name: tensor})
    except Exception as exc:
        raise StudioError(f"depth model failed: {_detail(exc)}") from exc
    if not outputs:
        raise StudioError("depth model returned no output")

    prediction = np.squeeze(np.asarray(outputs[0], dtype=np.float32))
    if prediction.ndim == 3 and prediction.shape[0] <= 4:
        prediction = prediction.mean(axis=0)
    if prediction.ndim != 2 or prediction.size == 0:
        raise StudioError("depth model output has an unsupported shape")

    resized_depth = cv2.resize(
        prediction, (src_w, src_h), interpolation=cv2.INTER_LINEAR
    )
    return normalise_depth(resized_depth)


def sample_depth_cells(
    source,
    depth,
    zoom,
    pan_x=0.0,
    pan_y=0.0,
    *,
    grid,
    strength=1.0,
    focus=0.5,
    shift_x=0.0,
    shift_y=0.0,
) -> np.ndarray:
    """Sample ``source`` to the glyph grid with per-cell depth parallax.

    Each cell reads the source at its normal zoom/pan position plus
    ``(depth - focus) * strength * (shift_x, shift_y)`` pixels.  A small
    sub-cell offsets grid is averaged so the result matches
    :func:`ascii_reel.sample_cells` at zero strength and shift, while staying
    vectorised through ``cv2.remap``.

    Returns ``(rows, cols, 3)`` float32 in 0..1 like ``sample_cells``.
    """
    zoom = _positive("zoom", zoom)
    pan_x = _finite("pan_x", pan_x)
    pan_y = _finite("pan_y", pan_y)
    strength = _unit("strength", strength)
    focus = _unit("focus", focus)
    shift_x = _finite("shift_x", shift_x)
    shift_y = _finite("shift_y", shift_y)

    if grid is None:
        raise StudioError("grid is required")
    try:
        cols, rows = int(grid.cols), int(grid.rows)
    except (AttributeError, TypeError, ValueError) as exc:
        raise StudioError("grid must expose positive cols and rows") from exc
    if cols <= 0 or rows <= 0:
        raise StudioError("grid must expose positive cols and rows")

    if not isinstance(source, Image.Image):
        raise StudioError("source must be a PIL image")
    pixels = np.asarray(source.convert("RGB"), dtype=np.uint8)
    height, width = pixels.shape[:2]
    if height == 0 or width == 0:
        raise StudioError("source image is empty")

    depth_array = np.asarray(depth, dtype=np.float32)
    if depth_array.ndim != 2 or depth_array.size == 0:
        raise StudioError("depth must be a non-empty 2-D array")
    depth_cells = cv2.resize(
        depth_array, (cols, rows), interpolation=cv2.INTER_AREA
    )
    depth_cells = np.nan_to_num(depth_cells, nan=focus, posinf=1.0, neginf=0.0)

    crop_w, crop_h = width / zoom, height / zoom
    center_x, center_y = width / 2.0 + pan_x, height / 2.0 + pan_y
    left = min(max(center_x - crop_w / 2.0, 0.0), width - crop_w)
    top = min(max(center_y - crop_h / 2.0, 0.0), height - crop_h)

    cell_w, cell_h = crop_w / cols, crop_h / rows
    xs = left + (np.arange(cols, dtype=np.float32) + 0.5) * cell_w
    ys = top + (np.arange(rows, dtype=np.float32) + 0.5) * cell_h

    offset = (depth_cells - focus) * strength
    base_x = xs[None, :] + offset * shift_x
    base_y = ys[:, None] + offset * shift_y

    k = _CELL_OFFSETS
    sub = (np.arange(k, dtype=np.float32) + 0.5) / k - 0.5
    sub_x = sub * cell_w
    sub_y = sub * cell_h

    # For each cell, its k x k sub-samples form one contiguous block, so the
    # remap output is reduced below by an exact integer-ratio INTER_AREA pass.
    x = base_x[:, :, None, None] + sub_x[None, None, None, :]
    y = base_y[:, :, None, None] + sub_y[None, None, :, None]
    shape = (rows, cols, k, k)
    map_x = np.ascontiguousarray(
        np.broadcast_to(x, shape).transpose(0, 2, 1, 3).reshape(rows * k, cols * k)
    )
    map_y = np.ascontiguousarray(
        np.broadcast_to(y, shape).transpose(0, 2, 1, 3).reshape(rows * k, cols * k)
    )

    sampled = cv2.remap(
        pixels,
        map_x,
        map_y,
        interpolation=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )
    # Each cell's k x k sub-samples are an exact integer block, so INTER_AREA
    # reduces them in one optimised pass (≤ 1/255 rounding at cell resolution).
    block = sampled.reshape(rows * k, cols * k, 3)
    averaged = (
        cv2.resize(block, (cols, rows), interpolation=cv2.INTER_AREA).astype(
            np.float32
        )
        / 255.0
    )
    return np.clip(averaged, 0.0, 1.0).astype(np.float32, copy=False)


def defocus(cells, depth_cells, *, focus=0.5, strength=1.0, sigma=6.0) -> np.ndarray:
    """Blur cell RGB by distance from the focus plane.

    ``strength`` 0 returns the input unchanged; larger strengths blend further
    toward a Gaussian-blurred copy for cells whose depth is far from ``focus``.
    ``sigma`` is in cells; non-positive sigma disables the blur.
    """
    rgb = np.asarray(cells, dtype=np.float32)
    if rgb.ndim != 3 or rgb.shape[-1] != 3:
        raise StudioError("cells must be a (rows, cols, 3) array")
    focus = _unit("focus", focus)
    strength = _unit("strength", strength)
    sigma = _finite("sigma", sigma)

    depth_values = np.asarray(depth_cells, dtype=np.float32)
    if depth_values.shape != rgb.shape[:2]:
        raise StudioError("depth_cells must match the cell grid shape")
    if strength == 0.0 or sigma <= 0.0:
        return rgb

    span = max(focus, 1.0 - focus)
    if span < _DEGENERATE_SPAN:
        span = 1.0
    amount = np.clip(np.abs(depth_values - focus) / span, 0.0, 1.0)
    alpha = (strength * amount)[..., None].astype(np.float32)
    blurred = cv2.GaussianBlur(rgb, (0, 0), float(sigma))
    return np.clip(rgb * (1.0 - alpha) + blurred * alpha, 0.0, 1.0).astype(
        np.float32, copy=False
    )


def depth_motion(phase, *, strength=0.35, cycles=1) -> tuple[float, float]:
    """Return loop-safe ``(shift_x, shift_y)`` orbit/tilt pixels for ``phase``.

    Sinusoids at integer ``cycles`` make frame 0 and the wrapped end of the clip
    identical; ``strength`` 0 gives no motion.
    """
    phase = _finite("phase", phase) % 1.0
    if isinstance(cycles, bool) or not isinstance(cycles, (int, np.integer)):
        raise StudioError("cycles must be a positive integer")
    if cycles < 1:
        raise StudioError("cycles must be a positive integer")
    strength = _finite("strength", strength)
    if strength < 0.0:
        raise StudioError("strength must be a finite number >= 0")
    angle = math.tau * int(cycles) * phase
    return (
        float(strength * math.sin(angle)),
        float(strength * 0.5 * math.sin(2.0 * angle)),
    )


def describe_depth(field) -> str:
    """One-line human summary of a :class:`DepthField`."""
    if not isinstance(field, DepthField):
        raise StudioError("describe_depth expects a DepthField")
    values = np.asarray(field.values, dtype=np.float32)
    finite = values[np.isfinite(values)]
    height, width = values.shape[:2]
    if finite.size:
        low, high = float(finite.min()), float(finite.max())
        mean = float(finite.mean(dtype=np.float64))
    else:
        low = high = mean = 0.0
    return (
        f"depth {width}x{height} focus={field.focus:.2f} "
        f"strength={field.strength:.2f} "
        f"range={low:.2f}-{high:.2f} mean={mean:.2f}"
    )


__all__ = [
    "cached_depth",
    "depth_cache_key",
    "DEPTH_MODEL_ENV",
    "DepthField",
    "defocus",
    "depth_motion",
    "describe_depth",
    "estimate_depth",
    "make_depth_field",
    "normalise_depth",
    "sample_depth_cells",
]


def depth_cache_key(source_hash: str, model_hash: str,
                    preprocess: str = "auto") -> str:
    """Stable content-addressed cache stem for a source/model pair."""

    for name, value in (("source_hash", source_hash), ("model_hash", model_hash)):
        if not isinstance(value, str) or not value:
            raise StudioError(f"{name} must be a non-empty string")
    mode = resolve_preprocess(preprocess)
    return f"depth_{source_hash[:16]}_{model_hash[:16]}_{mode}"


def cached_depth(image: Image.Image, model_path, cache_dir, *,
                 source_hash: str, model_hash: str,
                 preprocess: str = "auto") -> np.ndarray:
    """Return a depth map from ``cache_dir`` or estimate and cache it atomically.

    The key covers the source content hash and the model file hash, so a changed
    photo or model can never reuse a stale map.  A missing, unreadable, or
    shape-mismatched cache entry is regenerated.
    """

    import os
    import tempfile
    from pathlib import Path

    if not isinstance(image, Image.Image):
        raise StudioError("image must be a PIL image")
    directory = Path(cache_dir)
    stem = depth_cache_key(source_hash, model_hash, preprocess)
    destination = directory / f"{stem}.npy"
    expected = (image.height, image.width)
    try:
        if destination.is_file():
            cached = np.load(destination, allow_pickle=False)
            if cached.shape == expected and np.all(np.isfinite(cached)):
                return normalise_depth(cached)
    except (OSError, ValueError):
        pass

    values = normalise_depth(
        estimate_depth(image, model_path, preprocess=preprocess)
    )
    if values.shape != expected:
        raise StudioError("depth output does not match the source size")
    temporary = None
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(
            prefix=f".{stem}.", suffix=".tmp.npy", dir=str(directory)
        )
        temporary = Path(name)
        with os.fdopen(handle, "wb") as stream:
            np.save(stream, values.astype(np.float32), allow_pickle=False)
        os.replace(temporary, destination)
        temporary = None
    except OSError as exc:
        raise StudioError(f"cannot cache depth map: {exc}") from exc
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except OSError:
                pass
    return np.asarray(values, dtype=np.float32)
