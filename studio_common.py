"""Shared, dependency-light infrastructure for the ASCII reel engines.

Only NumPy and Pillow are imported here.  OpenCV, rembg, ffmpeg, and font
packages remain optional until the operation that needs them is requested.
"""

from __future__ import annotations

import datetime
import errno
import hashlib
import importlib.metadata
import io
import json
import math
import numbers
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps


W = 1080
H = 1920
FPS = 30
SAFE_TOP = 0.15
SAFE_BOTTOM = 0.80

# v4 un-premultiplies rembg's colour and hardens the alpha matte: rembg 2.x
# returns premultiplied RGB (rgb ~= source * alpha) and the renderer composites
# with alpha again, which squared semi-transparent subject regions (garlands,
# statue bases) to near black.  v3 entries are premultiplied and not reusable.
CUTOUT_CACHE_VERSION = 4

# Low-alpha cut that separates a rembg subject from its soft fringe when the
# matte is hardened.  Below this the pixel is background; above it the true
# source colour is kept and the pixel becomes opaque subject.
CUTOUT_ALPHA_FLOOR = 3 / 255.0
CUTOUT_OPEN_SIZE = 5
CUTOUT_CLOSE_SIZE = 9

# The one model both engines request, so the pixel producer and the cache
# identity can never drift apart again.
CUTOUT_MODEL_NAME = "u2net"
ENGINE_VERSION = "shared-1"

GUI_MIN_SECONDS = 4.0
GUI_MAX_SECONDS = 30.0
FOCUS_MIN = 0.0
FOCUS_MAX = 1.0
MIN_CONTOUR_LEVELS = 2
MAX_CONTOUR_LEVELS = 12

# Alpha value (0-255) that counts as decisive cutout subject when fitting.
# rembg output carries soft, near-transparent fringes: any-nonzero alpha counts
# the whole source rectangle as subject, so the real subject is fitted small
# with dead space around it (and stray border pixels keep the full frame).
ALPHA_FIT_CUTOFF = 32
MIN_CRF = 0
MAX_CRF = 51

_CACHE_LOCK_TIMEOUT = 15.0
_CACHE_LOCK_POLL_SECONDS = 0.05
_CACHE_SIGNATURE_RETRIES = 4
_STDERR_TAIL_BYTES = 8192
_CACHE_NAME_RE = re.compile(r"^(cutout_[0-9a-f]{64}_v[^.]+)\.(png|json)$")


class StudioError(Exception):
    """A concise, user-facing studio failure."""


def _is_integer(value) -> bool:
    return isinstance(value, numbers.Integral) and not isinstance(value, bool)


def _finite_number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _output_path(output, suffix=".mp4") -> Path:
    try:
        path = Path(output)
    except (TypeError, ValueError) as exc:
        raise StudioError(f"output must be a path ending in {suffix}") from exc
    if path.suffix.lower() != suffix:
        raise StudioError(f"output must have a {suffix} suffix")
    return path


def output_artifact_paths(path, *, caption=False) -> tuple[Path, ...]:
    """Return every file a render may write beside its primary output."""
    destination = Path(path)
    paths = [destination, destination.with_suffix(".json")]
    if caption:
        paths.append(destination.with_suffix(".caption.txt"))
    return tuple(paths)


def _path_key(path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _output_is_free(path: Path, *, caption: bool, reserved: set[str]) -> bool:
    for candidate in output_artifact_paths(path, caption=caption):
        if os.path.lexists(candidate) or _path_key(candidate) in reserved:
            return False
    return True


def unique_output_path(
    path,
    *,
    overwrite=False,
    scheme="timestamp",
    caption=False,
    reserved=(),
    now=None,
) -> Path:
    """Return a path whose primary output, sidecar, and caption are all free.

    ``scheme='timestamp'`` appends ``_YYYYMMDD-HHMMSS`` on collision (the GUI
    and single renders). ``scheme='sequence'`` appends ``_002``, ``_003``, ...
    (batch queues, where ordinal names are easier to scan). ``overwrite=True``
    returns the requested path untouched: the caller explicitly accepted
    replacement.
    """
    destination = Path(path)
    if overwrite:
        return destination
    if scheme not in {"timestamp", "sequence"}:
        raise StudioError("unique output scheme must be 'timestamp' or 'sequence'")
    reserved_keys = {_path_key(item) for item in reserved}
    if _output_is_free(destination, caption=caption, reserved=reserved_keys):
        return destination

    if scheme == "sequence":
        index = 2
        while True:
            candidate = destination.with_name(
                f"{destination.stem}_{index:03d}{destination.suffix}"
            )
            if _output_is_free(candidate, caption=caption, reserved=reserved_keys):
                return candidate
            index += 1

    stamp_source = now if now is not None else datetime.datetime.now()
    stamp = stamp_source.strftime("%Y%m%d-%H%M%S")
    candidate = destination.with_name(
        f"{destination.stem}_{stamp}{destination.suffix}"
    )
    if _output_is_free(candidate, caption=caption, reserved=reserved_keys):
        return candidate
    index = 2
    while True:
        candidate = destination.with_name(
            f"{destination.stem}_{stamp}-{index:03d}{destination.suffix}"
        )
        if _output_is_free(candidate, caption=caption, reserved=reserved_keys):
            return candidate
        index += 1


def validate_render_args(
    *, seconds, frames, margin, focus, levels, crf, output, output_suffix=".mp4"
) -> None:
    """Validate render inputs before image analysis, model loading, or encoding."""

    seconds_value = _finite_number(seconds)
    if seconds_value is None or seconds_value <= 0:
        raise StudioError("seconds must be a finite number greater than 0")

    if not _is_integer(frames) or frames < 0:
        raise StudioError("frames must be an integer >= 0")

    margin_value = _finite_number(margin)
    if margin_value is None or not 0 <= margin_value < 1:
        raise StudioError("margin must be finite and satisfy 0 <= margin < 1")

    if focus is not None:
        if isinstance(focus, (str, bytes)):
            raise StudioError("focus must contain exactly two coordinates in [0, 1]")
        try:
            coordinates = tuple(focus)
        except TypeError as exc:
            raise StudioError(
                "focus must contain exactly two coordinates in [0, 1]"
            ) from exc
        if len(coordinates) != 2:
            raise StudioError("focus must contain exactly two coordinates in [0, 1]")
        for coordinate in coordinates:
            value = _finite_number(coordinate)
            if value is None or not FOCUS_MIN <= value <= FOCUS_MAX:
                raise StudioError(
                    f"focus coordinates must be finite and in [{FOCUS_MIN:g}, {FOCUS_MAX:g}]"
                )

    if levels is not None and (
        not _is_integer(levels) or not MIN_CONTOUR_LEVELS <= levels <= MAX_CONTOUR_LEVELS
    ):
        raise StudioError(
            f"levels must be an integer from {MIN_CONTOUR_LEVELS} to {MAX_CONTOUR_LEVELS}"
        )
    if not _is_integer(crf) or not MIN_CRF <= crf <= MAX_CRF:
        raise StudioError(f"crf must be an integer from {MIN_CRF} to {MAX_CRF}")

    _output_path(output, output_suffix)


def resolve_frame_count(seconds, frames) -> dict:
    """Resolve the one-frame/loop contract shared by CLI and GUI callers.

    ``frames=0`` requests the rounded duration.  Explicit frame counts are
    previews unless they equal that rounded full duration.  Very short positive
    durations resolve to one frame rather than an invalid zero-frame video.
    """

    seconds_value = _finite_number(seconds)
    if seconds_value is None or seconds_value <= 0:
        raise StudioError("seconds must be a finite number greater than 0")
    if not _is_integer(frames) or frames < 0:
        raise StudioError("frames must be an integer >= 0")

    try:
        rounded = int(round(seconds_value * FPS))
    except (OverflowError, ValueError) as exc:
        raise StudioError("seconds is too large to resolve a frame count") from exc

    default_frames = max(1, rounded)
    resolved_frames = default_frames if frames == 0 else int(frames)
    is_full = frames == 0 or int(frames) == default_frames
    return {
        "frames": resolved_frames,
        "requested_seconds": seconds_value,
        "resolved_seconds": resolved_frames / FPS,
        "is_full": is_full,
        "render_kind": "full" if is_full else "preview",
    }


def _creationflags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _concise_detail(text, limit: int = 400) -> str:
    cleaned = " ".join(str(text or "").replace("\x00", " ").split())
    if len(cleaned) > limit:
        return cleaned[-limit:].rstrip()
    return cleaned


def require_ffmpeg() -> tuple[str, str]:
    """Locate ffmpeg/ffprobe and verify a usable libx264 encoder."""

    ffmpeg_path = shutil.which("ffmpeg")
    if not ffmpeg_path:
        raise StudioError("ffmpeg was not found on PATH")
    ffprobe_path = shutil.which("ffprobe")
    if not ffprobe_path:
        raise StudioError("ffprobe was not found on PATH")

    command = [ffmpeg_path, "-hide_banner", "-encoders"]
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=_creationflags(),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise StudioError("ffmpeg preflight timed out") from exc
    except OSError as exc:
        raise StudioError(f"could not run ffmpeg: {_concise_detail(exc)}") from exc

    if result.returncode != 0:
        detail = _concise_detail(getattr(result, "stdout", ""))
        suffix = f": {detail}" if detail else ""
        raise StudioError(f"ffmpeg preflight failed (exit {result.returncode}){suffix}")
    if not re.search(r"(?:^|\s)libx264(?:\s|$)", result.stdout or "", re.MULTILINE):
        raise StudioError("ffmpeg does not advertise the libx264 encoder")
    return ffmpeg_path, ffprobe_path


def _image_path(path) -> Path:
    try:
        return Path(path)
    except (TypeError, ValueError) as exc:
        raise StudioError("image path is invalid") from exc


def _read_source_bytes(path) -> bytes:
    source = _image_path(path)
    if not source.is_file():
        raise StudioError(f"image not found: {source.name or 'source'}")
    try:
        return source.read_bytes()
    except OSError as exc:
        raise StudioError(
            f"cannot read image {source.name!r}: {_concise_detail(exc)}"
        ) from exc


def file_sha256(path) -> str:
    """Stream a file through SHA-256 without loading it into memory."""

    try:
        source = Path(path)
    except (TypeError, ValueError) as exc:
        raise StudioError("file path is invalid") from exc
    if not source.is_file():
        raise StudioError(f"file not found: {source.name or 'file'}")
    digest = hashlib.sha256()
    try:
        with source.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise StudioError(
            f"cannot hash file {source.name!r}: {_concise_detail(exc)}"
        ) from exc
    return digest.hexdigest()


def _decode_source_bytes(data: bytes, name: str = "image") -> tuple[Image.Image, int | None]:
    try:
        with Image.open(io.BytesIO(data)) as source:
            orientation = None
            try:
                raw_orientation = source.getexif().get(274)
                if _is_integer(raw_orientation) and 1 <= raw_orientation <= 8:
                    orientation = int(raw_orientation)
            except (AttributeError, OSError, TypeError, ValueError):
                pass
            oriented = ImageOps.exif_transpose(source)
            oriented.load()
            rgba = oriented.convert("RGBA")
            rgba.load()
            return rgba, orientation
    except Exception as exc:
        raise StudioError(
            f"cannot decode image {name!r}: {_concise_detail(exc)}"
        ) from exc


def load_rgba(path) -> Image.Image:
    """Fully decode an image, apply EXIF orientation, and return detached RGBA."""

    source = _image_path(path)
    data = _read_source_bytes(source)
    rgba, _ = _decode_source_bytes(data, source.name)
    return rgba


def source_descriptor(path) -> dict:
    """Return portable source metadata, never an absolute local path."""

    source = _image_path(path)
    data = _read_source_bytes(source)
    rgba, orientation = _decode_source_bytes(data, source.name)
    descriptor = {
        "basename": source.name,
        "sha256": hashlib.sha256(data).hexdigest(),
        "width": rgba.width,
        "height": rgba.height,
    }
    if orientation is not None:
        descriptor["exif_orientation"] = orientation
    return descriptor


def _new_temp_file(directory: Path, suffix: str) -> Path:
    descriptor, name = tempfile.mkstemp(
        prefix=f".{directory.name}.", suffix=suffix, dir=str(directory)
    )
    os.close(descriptor)
    return Path(name)


def _unlink_if_present(path: Path | None) -> None:
    if path is None:
        return
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        # Cleanup is best effort; callers still receive the original failure.
        pass


@contextmanager
def _cache_lock(lock_path: Path, timeout: float = _CACHE_LOCK_TIMEOUT):
    """Cross-process advisory lock with kernel recovery after process death.

    The lock file may survive a crash, but its OS lock cannot.  On acquisition
    stale metadata in that file is replaced, so leftover files never deadlock a
    later render.  Windows uses msvcrt; POSIX systems use flock.
    """

    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle = open(lock_path, "a+b")
    except OSError as exc:
        raise StudioError(f"cannot open cache lock: {_concise_detail(exc)}") from exc

    acquired = False
    lock_api = None
    deadline = time.monotonic() + max(0.0, timeout)
    try:
        if os.name == "nt":
            import msvcrt

            lock_api = msvcrt
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
        else:
            import fcntl

            lock_api = fcntl

        while True:
            try:
                if os.name == "nt":
                    handle.seek(0)
                    lock_api.locking(handle.fileno(), lock_api.LK_NBLCK, 1)
                else:
                    lock_api.flock(handle.fileno(), lock_api.LOCK_EX | lock_api.LOCK_NB)
                acquired = True
                break
            except OSError as exc:
                contended = (
                    exc.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK)
                    or getattr(exc, "winerror", None) in (33, 36)
                )
                if not contended:
                    raise StudioError(
                        f"cannot lock cache: {_concise_detail(exc)}"
                    ) from exc
                if time.monotonic() >= deadline:
                    raise StudioError("timed out waiting for a cutout cache lock")
                time.sleep(min(_CACHE_LOCK_POLL_SECONDS, max(0.0, deadline - time.monotonic())))

        try:
            handle.seek(0)
            handle.truncate(0)
            handle.write(
                json.dumps(
                    {"pid": os.getpid(), "token": uuid.uuid4().hex, "time": time.time()}
                ).encode("utf-8")
            )
            handle.flush()
        except OSError as exc:
            raise StudioError(f"cannot update cache lock: {_concise_detail(exc)}") from exc
        yield
    finally:
        if acquired:
            try:
                if os.name == "nt":
                    handle.seek(0)
                    lock_api.locking(handle.fileno(), lock_api.LK_UNLCK, 1)
                else:
                    lock_api.flock(handle.fileno(), lock_api.LOCK_UN)
            except OSError:
                pass
        try:
            handle.close()
        except OSError:
            pass


def _distribution_version(distributions) -> str | None:
    for distribution in distributions:
        try:
            return importlib.metadata.version(distribution)
        except Exception:
            continue
    return None


def cutout_cache_signature() -> dict:
    """Return the real cutout algorithm/model identity without importing rembg.

    ``U2NET_HOME`` may name the default model directory or the ONNX file itself.
    Lookup order is override, rembg 2.x's ``~/.rembg/models/u2net`` location,
    then the legacy ``~/.u2net`` location.  The first existing readable file
    wins; an absent/unreadable model is represented by a null digest.
    """

    home = Path.home()
    candidates = []
    configured_home = os.environ.get("U2NET_HOME")
    if configured_home:
        override = Path(configured_home).expanduser()
        candidates.append(override)
        if override.is_dir():
            candidates.append(override / f"{CUTOUT_MODEL_NAME}.onnx")
    model_file = f"{CUTOUT_MODEL_NAME}.onnx"
    candidates.extend(
        (
            home / ".rembg" / "models" / CUTOUT_MODEL_NAME / model_file,
            home / ".u2net" / model_file,
        )
    )

    model_sha256 = None
    for model_path in candidates:
        try:
            if model_path.is_file():
                model_sha256 = file_sha256(model_path)
                break
        except (OSError, StudioError):
            continue
    return {
        "format_version": CUTOUT_CACHE_VERSION,
        "rembg_version": _distribution_version(("rembg",)),
        "onnxruntime_version": _distribution_version(("onnxruntime",)),
        "model_name": CUTOUT_MODEL_NAME,
        "model_sha256": model_sha256,
    }


def _signature_digest(signature: dict) -> str:
    payload = json.dumps(
        signature, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class CutoutCache:
    """Content-addressed, failure-safe cache of oriented full-resolution RGBA."""

    def __init__(self, cache_dir, max_bytes=2 * 1024**3):
        try:
            self.cache_dir = Path(cache_dir)
        except (TypeError, ValueError) as exc:
            raise StudioError("cache_dir must be a directory path") from exc
        if not _is_integer(max_bytes) or max_bytes < 0:
            raise StudioError("max_bytes must be an integer >= 0")
        self.max_bytes = int(max_bytes)
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StudioError(
                f"cannot create cache directory: {_concise_detail(exc)}"
            ) from exc

    def _paths(self, cache_key: str) -> tuple[Path, Path, Path]:
        stem = f"cutout_{cache_key}"
        return (
            self.cache_dir / f"{stem}.png",
            self.cache_dir / f"{stem}.json",
            self.cache_dir / f"{stem}.lock",
        )

    @staticmethod
    def _read_valid(
        png_path: Path,
        meta_path: Path,
        source_hash: str,
        size: tuple[int, int],
        signature: dict,
        signature_sha256: str,
    ):
        try:
            metadata = json.loads(meta_path.read_text(encoding="utf-8"))
            if not isinstance(metadata, dict):
                return None
            if metadata.get("source_sha256") != source_hash:
                return None
            if metadata.get("cache_version") != CUTOUT_CACHE_VERSION:
                return None
            if metadata.get("signature") != signature:
                return None
            if metadata.get("signature_sha256") != signature_sha256:
                return None
            if metadata.get("format") != "rgba-png":
                return None
            width, height = metadata.get("width"), metadata.get("height")
            if not _is_integer(width) or not _is_integer(height):
                return None
            if (int(width), int(height)) != size:
                return None
            pixel_hash = metadata.get("pixel_sha256")
            if not isinstance(pixel_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", pixel_hash):
                return None
            with Image.open(png_path) as cached:
                if cached.format != "PNG" or cached.size != size:
                    return None
                cached.load()
                rgba = cached.convert("RGBA")
                rgba.load()
            if hashlib.sha256(rgba.tobytes()).hexdigest() != pixel_hash:
                return None
            return rgba
        except Exception:
            # Missing, truncated, corrupt, or incompatible entries all regenerate.
            return None

    @staticmethod
    def _save_pair(
        rgba: Image.Image,
        png_path: Path,
        meta_path: Path,
        source_hash: str,
        signature: dict,
        signature_sha256: str,
    ) -> None:
        png_temp = _new_temp_file(png_path.parent, ".png")
        meta_temp = _new_temp_file(meta_path.parent, ".json")
        png_installed = False
        try:
            rgba.save(png_temp, format="PNG")
            metadata = {
                "format": "rgba-png",
                "source_sha256": source_hash,
                "cache_version": CUTOUT_CACHE_VERSION,
                "signature": signature,
                "signature_sha256": signature_sha256,
                "width": rgba.width,
                "height": rgba.height,
                "pixel_sha256": hashlib.sha256(rgba.tobytes()).hexdigest(),
            }
            with open(meta_temp, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(metadata, handle, ensure_ascii=False, indent=2, allow_nan=False)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(png_temp, png_path)
            png_installed = True
            os.replace(meta_temp, meta_path)
        except BaseException:
            # A PNG without its matching metadata is never a cache hit.  Remove
            # the newly installed half on ordinary write failures as well.
            if png_installed:
                _unlink_if_present(png_path)
            raise
        finally:
            _unlink_if_present(png_temp)
            _unlink_if_present(meta_temp)

    def get_or_create(self, path, remove_fn) -> tuple[Image.Image, str]:
        """Return ``(oriented_rgba, cache_key)``, creating the cutout if needed.

        ``remove_fn`` receives an oriented RGB PIL image and must return an RGBA
        image of the same dimensions.  Cache metadata and PNG pixels are checked
        before every hit; no filename or size-only match is trusted.  Removal is
        attempted at most once, and a model downloaded/changed by ``remove_fn``
        causes a bounded retry under the post-removal signature before saving.
        """

        source = _image_path(path)
        data = _read_source_bytes(source)
        source_hash = hashlib.sha256(data).hexdigest()
        rgba, _ = _decode_source_bytes(data, source.name)
        oriented_rgb = rgba.convert("RGB")
        version = re.sub(r"[^A-Za-z0-9_-]", "_", str(CUTOUT_CACHE_VERSION))

        def make_key(signature_value: dict) -> str:
            digest = _signature_digest(signature_value)
            return f"{source_hash}_v{version}_{digest}"

        def save_result(result_image: Image.Image, signature_value: dict, key: str) -> None:
            signature_sha256 = _signature_digest(signature_value)
            png_path, meta_path, _ = self._paths(key)
            try:
                self._save_pair(
                    result_image, png_path, meta_path, source_hash,
                    signature_value, signature_sha256,
                )
            except StudioError:
                raise
            except Exception as exc:
                raise StudioError(
                    f"cannot write cutout cache: {_concise_detail(exc)}"
                ) from exc

        pending_result = None
        signature = cutout_cache_signature()
        for _ in range(_CACHE_SIGNATURE_RETRIES):
            signature_sha256 = _signature_digest(signature)
            cache_key = make_key(signature)
            _, _, lock_path = self._paths(cache_key)
            retry = False

            with _cache_lock(lock_path):
                # The model may have changed while this key's lock was awaited.
                locked_signature = cutout_cache_signature()
                if locked_signature != signature:
                    signature = locked_signature
                    retry = True
                else:
                    png_path, meta_path, _ = self._paths(cache_key)
                    cached = self._read_valid(
                        png_path, meta_path, source_hash, oriented_rgb.size,
                        signature, signature_sha256,
                    )
                    if cached is not None:
                        result = cached
                        final_key = cache_key
                    elif pending_result is None:
                        if not callable(remove_fn):
                            raise StudioError("remove_fn must be callable")
                        try:
                            removed = remove_fn(oriented_rgb.copy())
                            if not isinstance(removed, Image.Image):
                                raise StudioError("cutout callback must return a PIL image")
                            removed.load()
                            result = removed.convert("RGBA")
                            result.load()
                        except StudioError:
                            raise
                        except Exception as exc:
                            raise StudioError(
                                f"background removal failed: {_concise_detail(exc)}"
                            ) from exc
                        if result.size != oriented_rgb.size:
                            raise StudioError(
                                "cutout callback must preserve the oriented source dimensions"
                            )
                        pending_result = result

                        # First-run rembg may download u2net during removal.  Do
                        # not write that result under the pre-download identity.
                        actual_signature = cutout_cache_signature()
                        if actual_signature != signature:
                            signature = actual_signature
                            retry = True
                        else:
                            save_result(result, actual_signature, cache_key)
                            final_key = cache_key
                    else:
                        # Another process may have populated the new key while
                        # we retried.  Re-check immediately before saving the one
                        # carried removal result so metadata can never be stale.
                        result = pending_result
                        actual_signature = cutout_cache_signature()
                        if actual_signature != signature:
                            signature = actual_signature
                            retry = True
                        else:
                            save_result(pending_result, actual_signature, cache_key)
                            final_key = cache_key

            if not retry:
                self.cleanup()
                return result, final_key

        raise StudioError("cutout cache signature changed repeatedly; please retry")

    def cleanup(self) -> int:
        """Prune oldest cache pairs to ``max_bytes``; return bytes removed.

        Only files matching this cache's content-addressed naming scheme are
        touched.  Each pair is locked while removed, and unrelated files and lock
        files are preserved.  A partially removed pair is a cache miss, never a
        valid-but-wrong image.
        """

        groups: dict[str, dict[str, Path]] = {}
        try:
            entries = list(self.cache_dir.iterdir())
        except OSError:
            return 0
        for entry in entries:
            match = _CACHE_NAME_RE.match(entry.name)
            if match:
                groups.setdefault(match.group(1), {})[match.group(2)] = entry

        records = []
        total = 0
        for key, files in groups.items():
            size = 0
            mtimes = []
            for path in files.values():
                try:
                    stat = path.stat()
                    size += stat.st_size
                    mtimes.append(stat.st_mtime)
                except OSError:
                    pass
            total += size
            records.append((min(mtimes) if mtimes else 0.0, key, files, size))
        records.sort(key=lambda record: record[0])

        removed = 0
        for _, key, files, recorded_size in records:
            if total <= self.max_bytes:
                break
            lock_path = self.cache_dir / f"{key}.lock"
            try:
                with _cache_lock(lock_path, timeout=0.0):
                    before = 0
                    for path in files.values():
                        try:
                            before += path.stat().st_size
                        except OSError:
                            pass
                    total = max(0, total - recorded_size) + before
                    for suffix in ("png", "json"):
                        path = files.get(suffix)
                        if path is None:
                            continue
                        try:
                            size = path.stat().st_size
                            path.unlink()
                            total = max(0, total - size)
                            removed += size
                        except FileNotFoundError:
                            continue
                        except OSError:
                            continue
            except StudioError:
                # A live render owns this key; prune other entries instead.
                continue
        return removed

    # A descriptive alias for callers that use pruning terminology.
    prune = cleanup


def _binary_matte(alpha, floor):
    """Hard 0/255 subject matte with specks removed and interior holes filled."""

    image = alpha
    if floor > 0.0:
        image = image.point(
            [0 if value < floor * 255.0 else 255 for value in range(256)]
        )
    opened = image.filter(ImageFilter.MinFilter(CUTOUT_OPEN_SIZE)).filter(
        ImageFilter.MaxFilter(CUTOUT_OPEN_SIZE)
    )
    closed = opened.filter(ImageFilter.MaxFilter(CUTOUT_CLOSE_SIZE)).filter(
        ImageFilter.MinFilter(CUTOUT_CLOSE_SIZE)
    )
    return _fill_holes(closed)


def _fill_holes(mask):
    """Fill background regions that do not reach the frame border."""

    filled = mask.copy()
    width, height = filled.size
    xs = range(0, width, max(1, width // 16))
    ys = range(0, height, max(1, height // 16))
    seeds = [(x, 0) for x in xs] + [(x, height - 1) for x in xs]
    seeds += [(0, y) for y in ys] + [(width - 1, y) for y in ys]
    for seed in seeds:
        if filled.getpixel(seed) == 0:
            ImageDraw.floodfill(filled, seed, 128)
    values = np.asarray(filled)
    holes = np.where(values == 0, 255, 0).astype(np.uint8)
    return Image.fromarray(np.maximum(np.asarray(mask), holes))


def refine_cutout(rgba, source=None):
    """Recover true subject colour and an opaque matte from a raw rembg cutout.

    ``rembg`` 2.x returns premultiplied colour (``rgb ≈ source * alpha``).  The
    renderer composites that RGBA on black with its alpha again, so every
    semi-transparent subject region (garland edges, a statue's lower body) is
    multiplied twice and lands near black — it simply disappears from a glyph
    render.  This function:

    1. detects premultiplication against ``source`` when possible and undoes it,
    2. builds a hard matte at :data:`CUTOUT_ALPHA_FLOOR` with specks removed and
       interior holes filled, so the whole subject keeps its real luminance.

    A cutout with no pixel above the floor keeps its original soft alpha.
    """

    if not isinstance(rgba, Image.Image) or rgba.mode != "RGBA":
        raise StudioError("rgba must be a PIL RGBA image")
    values = np.asarray(rgba, dtype=np.float32)
    alpha = values[..., 3:4] / 255.0
    rgb = values[..., :3]

    straight = rgb
    premultiplied = True
    if source is not None and isinstance(source, Image.Image):
        reference = np.asarray(source.convert("RGB"), dtype=np.float32)
        if reference.shape[:2] == rgb.shape[:2]:
            band = (alpha[..., 0] > 0.05) & (alpha[..., 0] < 0.95)
            if int(band.sum()) >= 100:
                honest = np.abs(rgb[band] - reference[band]).mean()
                premult = np.abs(rgb[band] - reference[band] * alpha[band]).mean()
                premultiplied = bool(premult * 2.0 < honest)
    if premultiplied:
        safe = np.maximum(alpha, 1.0 / 255.0)
        straight = np.clip(rgb / safe, 0.0, 255.0)
    straight = np.where(alpha > 0.0, straight, 0.0)

    matte = _binary_matte(rgba.getchannel("A"), CUTOUT_ALPHA_FLOOR)
    matte_values = np.asarray(matte, dtype=np.float32)
    if float(matte_values.max()) <= 0.0:
        matte_values = values[..., 3]
    out = np.dstack([
        np.where(matte_values[..., None] > 0.0, straight, 0.0),
        matte_values,
    ]).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


def subject_bbox(alpha) -> tuple[int, int, int, int] | None:
    """Bounding box of the *decisive* subject in an alpha channel.

    Uses :data:`ALPHA_FIT_CUTOFF` so a soft rembg fringe cannot inflate the box
    to the whole source rectangle.  Falls back to the any-nonzero box when no
    pixel clears the cut-off, so a genuinely faint cutout still fits.
    """

    if not isinstance(alpha, Image.Image) or alpha.mode != "L":
        raise StudioError("alpha must be a PIL L image")
    decisive = alpha.point(
        [0 if value < ALPHA_FIT_CUTOFF else 255 for value in range(256)]
    )
    return decisive.getbbox() or alpha.getbbox()


def fit_subject(rgba, margin=0.06, safe_area=True):
    """Crop, fit, and center an RGBA subject on the shared 1080x1920 canvas.

    ``margin`` is the *total* fractional air inside the available rectangle, so
    each side receives ``margin / 2``.  With ``safe_area=True`` that rectangle is
    x=[0, W], y=[SAFE_TOP*H, SAFE_BOTTOM*H]; otherwise it is the full canvas.
    Returns ``(rgb_canvas, alpha_mask, placement)`` with pixel and safe-rectangle
    metadata suitable for a render sidecar.
    """

    if not isinstance(rgba, Image.Image) or rgba.mode != "RGBA":
        raise StudioError("rgba must be a PIL RGBA image")
    margin_value = _finite_number(margin)
    if margin_value is None or not 0 <= margin_value < 1:
        raise StudioError("margin must be finite and satisfy 0 <= margin < 1")
    if not isinstance(safe_area, (bool, np.bool_)):
        raise StudioError("safe_area must be a boolean")

    alpha = rgba.getchannel("A")
    bbox = subject_bbox(alpha)
    if bbox is None:
        raise StudioError("image has no visible subject (alpha is empty)")
    subject = rgba.crop(bbox)
    subject_alpha = subject.getchannel("A")

    safe_x0, safe_x1 = 0, W
    if safe_area:
        safe_y0 = int(round(SAFE_TOP * H))
        safe_y1 = int(round(SAFE_BOTTOM * H))
    else:
        safe_y0, safe_y1 = 0, H
    safe_width = safe_x1 - safe_x0
    safe_height = safe_y1 - safe_y0

    # Keep at least one usable pixel on each axis when margin is arbitrarily
    # close to one; integer rounding must never move the fit outside the canvas.
    air_x = min(int(round(margin_value * safe_width)), (safe_width - 1) // 2)
    air_y = min(int(round(margin_value * safe_height)), (safe_height - 1) // 2)
    available_x0 = safe_x0 + air_x
    available_y0 = safe_y0 + air_y
    available_x1 = safe_x1 - air_x
    available_y1 = safe_y1 - air_y
    available_width = max(1, available_x1 - available_x0)
    available_height = max(1, available_y1 - available_y0)

    scale = min(available_width / subject.width, available_height / subject.height)
    width = max(1, min(available_width, int(round(subject.width * scale))))
    height = max(1, min(available_height, int(round(subject.height * scale))))
    resampling = getattr(Image, "Resampling", Image).LANCZOS
    fitted = subject.resize((width, height), resampling)
    fitted_alpha = subject_alpha.resize((width, height), resampling)

    x = available_x0 + (available_width - width) // 2
    y = available_y0 + (available_height - height) // 2
    canvas = Image.new("RGB", (W, H), (0, 0, 0))
    canvas.paste(fitted, (x, y), fitted)
    mask = Image.new("L", (W, H), 0)
    mask.paste(fitted_alpha, (x, y))

    placement = {
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "safe_area": bool(safe_area),
        "margin": margin_value,
        "safe_rect": [safe_x0, safe_y0, safe_x1, safe_y1],
        "available_rect": [available_x0, available_y0, available_x1, available_y1],
        "safe_left": safe_x0,
        "safe_top": safe_y0,
        "safe_right": safe_x1,
        "safe_bottom": safe_y1,
        "safe_top_fraction": SAFE_TOP,
        "safe_bottom_fraction": SAFE_BOTTOM,
        "source_bbox": list(bbox),
        "alpha_bbox_cutoff": ALPHA_FIT_CUTOFF,
    }
    return canvas, mask, placement


def subject_percentiles(samples) -> tuple[float, float]:
    """Return robust luminance bounds without discarding a tiny subject.

    Prefer samples above 0.02 whenever any exist, even a tiny handful.  Only
    when none pass, retain all nonzero samples; an all-zero field then falls
    back to all samples.  Empty input uses the full normal range.
    """

    try:
        values = np.asarray(samples, dtype=np.float64).ravel()
    except (TypeError, ValueError) as exc:
        raise StudioError("samples must be numeric luminance values") from exc
    values = values[np.isfinite(values)]
    if values.size == 0:
        return 0.0, 1.0

    subject = values[values > 0.02]
    if subject.size == 0:
        nonzero = values[values != 0]
        subject = nonzero if nonzero.size else values
    lo, hi = np.percentile(subject, [1.0, 99.0])
    return float(lo), float(hi)


def normalize_luminance(lum, lo, hi):
    """Normalize luminance explicitly while preserving tiny subject variation.

    A genuinely near-constant non-black field maps to visible mid-gray.  Zeros
    outside that uniform field remain black, so a uniform subject on a black
    background does not turn the whole canvas gray.
    """

    lo_value = _finite_number(lo)
    hi_value = _finite_number(hi)
    if lo_value is None or hi_value is None:
        raise StudioError("normalization bounds must be finite")
    if lo_value > hi_value:
        lo_value, hi_value = hi_value, lo_value
    try:
        values = np.asarray(lum, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise StudioError("lum must be a numeric array") from exc

    spread = hi_value - lo_value
    tolerance = np.finfo(np.float64).eps * max(1.0, abs(lo_value), abs(hi_value)) * 8
    if spread <= tolerance:
        # Preserve the distinction between a black background and a uniform
        # non-black subject, including fields with almost no representable range.
        result = np.where(values <= lo_value, 0.0, np.where(values >= hi_value, 1.0, 0.5))
        relevant = (
            np.isfinite(values)
            & (values >= lo_value - tolerance)
            & (values <= hi_value + tolerance)
            & (values != 0 if lo_value == 0 and hi_value == 0 else True)
        )
        result = np.where(relevant, 0.5, result)
        result = np.where(np.isfinite(values), result, 0.0)
        return np.nan_to_num(result, nan=0.0, posinf=1.0, neginf=0.0)

    result = (values - lo_value) / spread
    return np.clip(
        np.nan_to_num(result, nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0
    )


_FONT_DIRS = (
    Path(r"C:\Windows\Fonts"),
    Path("/System/Library/Fonts"),
    Path("/Library/Fonts"),
    Path("/usr/share/fonts"),
    Path("/usr/local/share/fonts"),
    Path.home() / ".fonts",
    Path.home() / ".local" / "share" / "fonts",
    Path.home() / "Library" / "Fonts",
)


def _font_directories() -> tuple[Path, ...]:
    directories = list(_FONT_DIRS)
    for variable in ("WINDIR", "LOCALAPPDATA"):
        value = os.environ.get(variable)
        if value:
            directories.append(Path(value) / "Fonts" if variable == "WINDIR"
                               else Path(value) / "Microsoft" / "Windows" / "Fonts")
    override = os.environ.get("ASCII_STUDIO_FONT")
    if override:
        override_path = Path(override).expanduser()
        directories.insert(0, override_path if override_path.is_dir() else override_path.parent)
    return tuple(directories)


def load_font(names, size):
    """Discover a requested font across supported platforms, then fall back.

    ``ASCII_STUDIO_FONT`` may name a font file or a directory to search first.
    Requested names may be filenames, relative paths, absolute paths, or font
    stems.  Invalid/missing candidates never prevent Pillow's default fallback.
    """

    if isinstance(names, (str, bytes, os.PathLike)):
        names = [os.fsdecode(names)]
    requested = [os.fsdecode(name) for name in names]
    directories = _font_directories()
    override = os.environ.get("ASCII_STUDIO_FONT")

    # Normal requests (for example C:/Windows/Fonts/consola.ttf) must not walk
    # the whole font tree.  Try every direct path first, including overrides and
    # absolute names, before considering any recursive discovery.
    direct_candidates: list[Path] = []
    if override:
        override_path = Path(override).expanduser()
        if override_path.is_dir():
            direct_candidates.extend(override_path / name for name in requested)
        else:
            direct_candidates.append(override_path)
    for name in requested:
        name_path = Path(name).expanduser()
        if name_path.is_absolute():
            direct_candidates.append(name_path)
    for directory in directories:
        try:
            if directory.is_dir():
                direct_candidates.extend(directory / name for name in requested)
        except OSError:
            continue

    seen = set()

    def try_candidate(candidate: Path):
        try:
            key = str(candidate.absolute())
            if key in seen or not candidate.is_file():
                return None
            seen.add(key)
            return ImageFont.truetype(str(candidate), size)
        except (OSError, ValueError):
            return None

    for candidate in direct_candidates:
        font = try_candidate(candidate)
        if font is not None:
            return font

    # Recursive, case-insensitive filename/stem discovery is only a fallback for
    # nested layouts (such as Linux truetype/dejavu/DejaVuSans.ttf).
    if requested:
        for directory in directories:
            try:
                if not directory.is_dir():
                    continue
                available = list(directory.rglob("*"))
                by_name = {path.name.casefold(): path for path in available if path.is_file()}
                by_stem = {path.stem.casefold(): path for path in available if path.is_file()}
            except OSError:
                continue
            for name in requested:
                leaf = Path(name).name
                match = by_name.get(leaf.casefold()) or by_stem.get(Path(leaf).stem.casefold())
                if match is not None:
                    font = try_candidate(match)
                    if font is not None:
                        return font

    try:
        return ImageFont.load_default(size)
    except TypeError:  # Pillow versions before sized default-font support.
        return ImageFont.load_default()


def font_descriptor(font) -> dict | None:
    """Return portable PIL font family/style/basename metadata.

    ``None`` and Pillow's built-in bitmap default font return ``None``.  Font
    paths are reduced to a basename so sidecars never leak local absolute paths.
    """

    if font is None or isinstance(font, ImageFont.ImageFont):
        return None
    font_path = getattr(font, "path", None)
    if font_path is not None and not isinstance(font_path, (str, bytes, os.PathLike)):
        # Newer Pillow versions implement sized load_default() with an embedded
        # in-memory FreeType font rather than ImageFont.ImageFont.
        return None
    try:
        family, style = font.getname()
    except (AttributeError, OSError, TypeError, ValueError):
        return None
    basename = None
    if font_path:
        try:
            basename = Path(os.fsdecode(font_path).replace("\\", "/")).name or None
        except (TypeError, ValueError):
            basename = None
    return {"family": str(family), "style": str(style), "basename": basename}


def cleanup_temporary_videos(output_path) -> int:
    """Remove only UUID-named encoder temps for ``output_path``; return a count.

    The accepted name is exactly ``.<output.stem>.<32 lowercase hex>.tmp.mp4``
    in the destination directory.  Final videos, JSON sidecars, unrelated
    outputs, other stems, and similarly named directories are never removed.
    This is safe for the GUI to call after cancellation or an interrupted render.
    """

    destination = Path(output_path)
    pattern = re.compile(
        rf"^\.{re.escape(destination.stem)}\.[0-9a-f]{{32}}\.tmp\.mp4$",
        re.IGNORECASE if os.name == "nt" else 0,
    )
    removed = 0
    try:
        entries = list(destination.parent.iterdir())
    except OSError:
        return 0
    for entry in entries:
        if not pattern.fullmatch(entry.name):
            continue
        try:
            if entry.is_file() or entry.is_symlink():
                entry.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def write_json_atomic(path, data) -> None:
    """Write UTF-8 JSON through a same-directory temporary file and replace."""

    destination = Path(path)
    temporary = None
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            data, ensure_ascii=False, indent=2, allow_nan=False
        ) + "\n"
        temporary = _new_temp_file(destination.parent, ".json")
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
        temporary = None
    except StudioError:
        raise
    except (OSError, TypeError, ValueError) as exc:
        raise StudioError(f"cannot write JSON {destination.name!r}: {_concise_detail(exc)}") from exc
    finally:
        _unlink_if_present(temporary)


def write_png_atomic(image, path) -> None:
    """Write a PNG through a same-directory temporary file and replace."""

    destination = Path(path)
    temporary = None
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = _new_temp_file(destination.parent, ".png")
        image.save(temporary, format="PNG")
        os.replace(temporary, destination)
        temporary = None
    except StudioError:
        raise
    except (OSError, ValueError) as exc:
        raise StudioError(f"cannot write PNG {destination.name!r}: {_concise_detail(exc)}") from exc
    finally:
        _unlink_if_present(temporary)


def _tool_version(tool_name: str) -> str | None:
    executable = shutil.which(tool_name)
    if not executable:
        return None
    try:
        result = subprocess.run(
            [executable, "-version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=_creationflags(),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    output = getattr(result, "stdout", "") or ""
    if isinstance(output, bytes):
        output = output.decode("utf-8", errors="replace")
    first_line = next((line.strip() for line in output.splitlines() if line.strip()), "")
    match = re.search(r"\bversion\s+([^\s]+)", first_line, re.IGNORECASE)
    return match.group(1) if match else (first_line[:200] or None)


def dependency_versions() -> dict:
    """Return package/tool versions without importing optional packages.

    OpenCV and rembg can be expensive to import, so they are never imported just
    to populate a sidecar.  If distribution metadata is unavailable, only
    already-loaded module attributes are consulted as a fallback.  FFmpeg and
    FFprobe are queried with ``-version`` when present; missing tools are omitted.
    """

    specifications = (
        ("numpy", ("numpy",), "numpy", np),
        ("Pillow", ("Pillow", "pillow"), "PIL", Image),
        (
            "opencv",
            (
                "opencv-python",
                "opencv-contrib-python",
                "opencv-python-headless",
                "opencv-contrib-python-headless",
            ),
            "cv2",
            None,
        ),
        ("rembg", ("rembg",), "rembg", None),
    )
    versions = {"python": platform.python_version()}
    for key, distributions, module_name, loaded_module in specifications:
        version = _distribution_version(distributions)
        if version is None:
            for module in (loaded_module, sys.modules.get(module_name)):
                if module is None:
                    continue
                version = getattr(module, "__version__", None)
                if version is None:
                    version = getattr(getattr(module, "VERSION", None), "__version__", None)
                if version is not None:
                    break
        if version is not None:
            versions[key] = str(version)
    for tool_name in ("ffmpeg", "ffprobe"):
        version = _tool_version(tool_name)
        if version is not None:
            versions[tool_name] = version
    return versions


def close_stdin(proc) -> None:
    """Close a child's stdin once, ignoring an already-closed/broken pipe."""

    if proc is None:
        return
    stream = getattr(proc, "stdin", None)
    if stream is None:
        return
    try:
        stream.close()
    except (BrokenPipeError, OSError, ValueError):
        pass
    try:
        proc.stdin = None
    except Exception:
        pass


def terminate_process(proc, timeout: float = 5.0):
    """Terminate (then kill if necessary) and reap a child; return its code."""

    if proc is None:
        return None
    try:
        if proc.poll() is None:
            try:
                proc.terminate()
            except (ProcessLookupError, OSError):
                pass
    except (OSError, ValueError):
        pass
    try:
        return proc.wait(timeout=max(0.0, timeout))
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except (ProcessLookupError, OSError):
            pass
        return proc.wait()


def _drain_stderr(stream, tail: bytearray) -> None:
    if stream is None:
        return
    try:
        while True:
            chunk = stream.read(4096)
            if not chunk:
                break
            tail.extend(chunk)
            if len(tail) > _STDERR_TAIL_BYTES:
                del tail[:-_STDERR_TAIL_BYTES]
    except (OSError, ValueError):
        pass


def _finish_stderr(proc, thread) -> None:
    if thread is not None:
        thread.join(timeout=2.0)
    stream = getattr(proc, "stderr", None) if proc is not None else None
    if stream is not None:
        try:
            stream.close()
        except (OSError, ValueError):
            pass
    if thread is not None and thread.is_alive():
        thread.join(timeout=0.2)


def _stderr_summary(tail: bytearray) -> str:
    return _concise_detail(bytes(tail).decode("utf-8", errors="replace"))


def _write_all(stream, payload: bytes) -> None:
    view = memoryview(payload)
    while view:
        written = stream.write(view)
        if written is None:
            return
        if written <= 0:
            raise OSError("ffmpeg input pipe accepted no data")
        view = view[written:]


def _rate_text(fps: float) -> str:
    return format(fps, ".12g")


def _probe_rate(value) -> float | None:
    try:
        rate = float(Fraction(str(value)))
        return rate if math.isfinite(rate) and rate > 0 else None
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None


def _mp4_has_faststart(path: Path) -> bool:
    """Check that the top-level MP4 ``moov`` atom precedes the first ``mdat``."""

    try:
        with path.open("rb") as handle:
            file_size = os.fstat(handle.fileno()).st_size
            moov_seen = False
            while handle.tell() < file_size:
                offset = handle.tell()
                header = handle.read(8)
                if len(header) != 8:
                    return False
                atom_size, atom_type = struct.unpack(">I4s", header)
                header_size = 8
                if atom_size == 1:
                    extended = handle.read(8)
                    if len(extended) != 8:
                        return False
                    atom_size = struct.unpack(">Q", extended)[0]
                    header_size = 16
                elif atom_size == 0:
                    atom_size = file_size - offset
                if atom_size < header_size or atom_size > file_size - offset:
                    return False
                if atom_type == b"mdat":
                    return moov_seen
                if atom_type == b"moov":
                    moov_seen = True
                handle.seek(offset + atom_size)
    except OSError:
        return False
    return False


def _verify_video(
    path: Path,
    ffprobe_path: str,
    *,
    width: int,
    height: int,
    fps: float,
    frame_count: int,
) -> None:
    try:
        if path.stat().st_size <= 0:
            raise StudioError("encoded video is empty")
    except OSError as exc:
        raise StudioError(f"cannot inspect encoded video: {_concise_detail(exc)}") from exc

    command = [
        ffprobe_path,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=codec_name,width,height,pix_fmt,r_frame_rate,avg_frame_rate,nb_frames,nb_read_frames,duration:format=duration,size",
        "-of",
        "json",
        str(path),
    ]
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            creationflags=_creationflags(),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise StudioError("ffprobe verification timed out") from exc
    except OSError as exc:
        raise StudioError(f"could not run ffprobe: {_concise_detail(exc)}") from exc
    if result.returncode != 0:
        detail = _concise_detail(getattr(result, "stderr", ""))
        suffix = f": {detail}" if detail else ""
        raise StudioError(f"ffprobe verification failed (exit {result.returncode}){suffix}")
    try:
        probe = json.loads(result.stdout)
        stream = probe["streams"][0]
        if not isinstance(stream, dict):
            raise TypeError("stream is not an object")
    except (KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise StudioError("ffprobe returned invalid video metadata") from exc

    if str(stream.get("codec_name", "")).lower() != "h264":
        raise StudioError("encoded video is not H.264")
    try:
        actual_width = int(stream["width"])
        actual_height = int(stream["height"])
    except (KeyError, TypeError, ValueError) as exc:
        raise StudioError("encoded video dimensions are missing") from exc
    if (actual_width, actual_height) != (width, height):
        raise StudioError(
            f"encoded dimensions are {actual_width}x{actual_height}, expected {width}x{height}"
        )
    if str(stream.get("pix_fmt", "")).lower() != "yuv420p":
        raise StudioError("encoded video is not yuv420p")

    rate = _probe_rate(stream.get("avg_frame_rate")) or _probe_rate(stream.get("r_frame_rate"))
    if rate is None:
        raise StudioError("encoded video frame rate is missing")
    if not math.isclose(rate, fps, rel_tol=1e-6, abs_tol=1e-6):
        raise StudioError(f"encoded frame rate is {rate:g}, expected {fps:g}")

    for field in ("nb_frames", "nb_read_frames"):
        raw_count = stream.get(field)
        if raw_count in (None, "", "N/A"):
            continue
        try:
            actual_count = int(raw_count)
        except (TypeError, ValueError) as exc:
            raise StudioError("encoded video frame count is invalid") from exc
        if actual_count <= 0:
            raise StudioError("encoded video contains no frames")
        if actual_count != frame_count:
            raise StudioError(
                f"encoded frame count is {actual_count}, expected {frame_count}"
            )
        break

    format_info = probe.get("format")
    if isinstance(format_info, dict):
        raw_size = format_info.get("size")
        if raw_size not in (None, "", "N/A"):
            try:
                if int(raw_size) <= 0:
                    raise StudioError("encoded video is empty")
            except (TypeError, ValueError) as exc:
                raise StudioError("encoded video size is invalid") from exc

    expected_duration = frame_count / fps
    duration_tolerance = 0.5 / fps + 1e-9
    duration_checked = False
    duration_values = (
        ("stream", stream.get("duration")),
        ("container", format_info.get("duration") if isinstance(format_info, dict) else None),
    )
    for label, raw_duration in duration_values:
        if raw_duration in (None, "", "N/A"):
            continue
        try:
            actual_duration = float(raw_duration)
        except (TypeError, ValueError) as exc:
            raise StudioError(f"encoded {label} duration is invalid") from exc
        if not math.isfinite(actual_duration) or actual_duration <= 0:
            raise StudioError(f"encoded {label} duration is empty")
        if abs(actual_duration - expected_duration) > duration_tolerance:
            raise StudioError(
                f"encoded {label} duration is {actual_duration:g}s, "
                f"expected {expected_duration:g}s"
            )
        duration_checked = True
    if not duration_checked:
        raise StudioError("encoded video duration is missing")
    # A matching duration is mandatory above, so absent frame-count metadata is
    # tolerated only after the frame_count/fps duration check succeeds.

    if not _mp4_has_faststart(path):
        raise StudioError("encoded MP4 is not faststart (moov must precede mdat)")


def _stage_json_sidecar(path: Path, data) -> Path:
    try:
        payload = json.dumps(
            data, ensure_ascii=False, indent=2, allow_nan=False
        ) + "\n"
    except (TypeError, ValueError) as exc:
        raise StudioError(f"cannot serialize sidecar JSON: {_concise_detail(exc)}") from exc
    temporary = path.parent / f".{path.stem}.{uuid.uuid4().hex}.tmp.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(temporary, "x", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as exc:
        _unlink_if_present(temporary)
        raise StudioError(f"cannot stage sidecar JSON: {_concise_detail(exc)}") from exc
    return temporary


def _backup_existing(path: Path) -> Path | None:
    if not os.path.lexists(path):
        return None
    backup = path.parent / f".{path.name}.{uuid.uuid4().hex}.bak"
    try:
        shutil.copy2(path, backup)
    except OSError as exc:
        _unlink_if_present(backup)
        raise StudioError(f"cannot back up {path.name!r}: {_concise_detail(exc)}") from exc
    return backup


def _commit_video_and_sidecar(
    temporary: Path,
    destination: Path,
    sidecar_temporary: Path,
    sidecar: Path,
) -> None:
    """Commit a verified MP4/JSON pair, restoring both on any replace failure."""

    backups: dict[Path, Path] = {}
    preserve_backups: set[Path] = set()
    installed: set[Path] = set()
    backups_ready = False
    try:
        for final_path in (destination, sidecar):
            backup = _backup_existing(final_path)
            if backup is not None:
                backups[final_path] = backup
        backups_ready = True
        try:
            os.replace(temporary, destination)
        except OSError as exc:
            raise StudioError(
                f"cannot replace output {destination.name!r}: {_concise_detail(exc)}"
            ) from exc
        installed.add(destination)
        try:
            os.replace(sidecar_temporary, sidecar)
        except OSError as exc:
            raise StudioError(
                f"cannot replace sidecar {sidecar.name!r}: {_concise_detail(exc)}"
            ) from exc
        installed.add(sidecar)
    except BaseException as exc:
        rollback_errors = []
        if backups_ready:
            for final_path in (destination, sidecar):
                backup = backups.get(final_path)
                if backup is not None:
                    # Preserve this copy unless restoration actually succeeds.
                    preserve_backups.add(backup)
                try:
                    if backup is not None:
                        os.replace(backup, final_path)
                    elif final_path in installed:
                        final_path.unlink()
                except FileNotFoundError as rollback_exc:
                    if backup is not None:
                        backup_note = f" (backup {backup.name})"
                        rollback_errors.append(
                            f"{final_path.name}{backup_note}: {_concise_detail(rollback_exc)}"
                        )
                except Exception as rollback_exc:
                    backup_note = f" (backup {backup.name})" if backup is not None else ""
                    rollback_errors.append(
                        f"{final_path.name}{backup_note}: {_concise_detail(rollback_exc)}"
                    )
                else:
                    if backup is not None:
                        preserve_backups.discard(backup)
        if rollback_errors:
            raise StudioError(
                "output rollback failed: " + "; ".join(rollback_errors)
            ) from exc
        if isinstance(exc, StudioError):
            raise
        if isinstance(exc, Exception):
            raise StudioError(f"cannot commit output: {_concise_detail(exc)}") from exc
        raise
    finally:
        for backup in backups.values():
            if backup not in preserve_backups:
                _unlink_if_present(backup)


def encode_video(
    output_path,
    frames,
    frame_count,
    *,
    fps=FPS,
    width=W,
    height=H,
    crf=18,
    ffmpeg=None,
    ffprobe=None,
    sidecar_path=None,
    sidecar_data=None,
):
    """Transactionally stream raw RGB24 frames into a verified H.264 MP4.

    Preflight happens before the frame iterable is consumed.  Encoding targets a
    unique temporary .mp4 beside the destination; only successful ffprobe
    verification permits ``os.replace`` onto the final path.  Any failure leaves
    an existing final MP4 untouched and removes the temporary file.  When both
    sidecar kwargs are supplied, JSON is staged before ffmpeg starts and the
    verified MP4/JSON pair is committed with rollback.
    """

    destination = _output_path(output_path)
    if not _is_integer(frame_count) or frame_count <= 0:
        raise StudioError("frame_count must be an integer > 0")
    frame_count = int(frame_count)
    fps_value = _finite_number(fps)
    if fps_value is None or fps_value <= 0:
        raise StudioError("fps must be a finite number greater than 0")
    if not _is_integer(width) or not _is_integer(height) or width <= 0 or height <= 0:
        raise StudioError("width and height must be positive integers")
    width, height = int(width), int(height)
    if width % 2 or height % 2:
        raise StudioError("width and height must be even for yuv420p")
    if not _is_integer(crf) or not MIN_CRF <= crf <= MAX_CRF:
        raise StudioError(f"crf must be an integer from {MIN_CRF} to {MAX_CRF}")
    if (sidecar_path is None) != (sidecar_data is None):
        raise StudioError("sidecar_path and sidecar_data must be supplied together")
    if destination.is_dir():
        raise StudioError(f"output path is a directory: {destination.name}")

    sidecar = None
    if sidecar_path is not None:
        try:
            sidecar = Path(sidecar_path)
        except (TypeError, ValueError) as exc:
            raise StudioError("sidecar_path must be a filesystem path") from exc
        if sidecar.is_dir():
            raise StudioError(f"sidecar path is a directory: {sidecar.name}")
        if os.path.normcase(os.path.abspath(destination)) == os.path.normcase(os.path.abspath(sidecar)):
            raise StudioError("sidecar_path must differ from output_path")

    started = time.perf_counter()
    sidecar_temporary = None
    try:
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            if sidecar is not None:
                sidecar.parent.mkdir(parents=True, exist_ok=True)
                sidecar_temporary = _stage_json_sidecar(sidecar, sidecar_data)
        except OSError as exc:
            raise StudioError(
                f"cannot create output directory: {_concise_detail(exc)}"
            ) from exc

        if ffmpeg is None or ffprobe is None:
            discovered_ffmpeg, discovered_ffprobe = require_ffmpeg()
            ffmpeg = discovered_ffmpeg if ffmpeg is None else ffmpeg
            ffprobe = discovered_ffprobe if ffprobe is None else ffprobe
        ffmpeg_path = os.fsdecode(os.fspath(ffmpeg))
        ffprobe_path = os.fsdecode(os.fspath(ffprobe))
    except BaseException:
        _unlink_if_present(sidecar_temporary)
        raise

    temporary = None
    proc = None
    stderr_thread = None
    stderr_tail = bytearray()
    committed = False
    stderr_finished = False
    try:
        temporary = destination.parent / (
            f".{destination.stem}.{uuid.uuid4().hex}.tmp.mp4"
        )
        command = [
            ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s:v",
            f"{width}x{height}",
            "-r",
            _rate_text(fps_value),
            "-i",
            "pipe:0",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            str(int(crf)),
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(temporary),
        ]
        try:
            proc = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                bufsize=0,
                creationflags=_creationflags(),
            )
        except OSError as exc:
            raise StudioError(f"could not start ffmpeg: {_concise_detail(exc)}") from exc

        stderr_thread = threading.Thread(
            target=_drain_stderr,
            args=(getattr(proc, "stderr", None), stderr_tail),
            daemon=True,
        )
        stderr_thread.start()

        produced = 0
        for index, frame in enumerate(frames):
            if index >= frame_count:
                raise StudioError(f"frames yielded more than the expected {frame_count}")
            if not isinstance(frame, np.ndarray):
                raise StudioError(f"frame {index} must be a NumPy array")
            if frame.dtype != np.uint8:
                raise StudioError(f"frame {index} must have dtype uint8")
            if frame.shape != (height, width, 3):
                raise StudioError(
                    f"frame {index} must have shape ({height}, {width}, 3)"
                )
            _write_all(proc.stdin, frame.tobytes(order="C"))
            produced += 1
        if produced != frame_count:
            raise StudioError(
                f"frames yielded {produced}, expected {frame_count}"
            )

        close_stdin(proc)
        returncode = proc.wait()
        _finish_stderr(proc, stderr_thread)
        stderr_finished = True
        if returncode != 0:
            detail = _stderr_summary(stderr_tail)
            suffix = f": {detail}" if detail else ""
            raise StudioError(f"ffmpeg encoding failed (exit {returncode}){suffix}")

        _verify_video(
            temporary,
            ffprobe_path,
            width=width,
            height=height,
            fps=fps_value,
            frame_count=frame_count,
        )
        if sidecar is not None and isinstance(sidecar_data, dict):
            # The frame generator updates its performance dict while encoding;
            # re-stage now so the committed sidecar includes frame + encode time.
            elapsed = time.perf_counter() - started
            performance = sidecar_data.setdefault("performance", {})
            if isinstance(performance, dict):
                performance["encode_seconds"] = round(elapsed, 3)
                performance["encoder_frames_per_second"] = (
                    round(frame_count / elapsed, 3) if elapsed > 0 else None
                )
            updated = _stage_json_sidecar(sidecar, sidecar_data)
            _unlink_if_present(sidecar_temporary)
            sidecar_temporary = updated
        if sidecar is None:
            try:
                os.replace(temporary, destination)
            except OSError as exc:
                raise StudioError(
                    f"cannot replace output {destination.name!r}: {_concise_detail(exc)}"
                ) from exc
        else:
            _commit_video_and_sidecar(temporary, destination, sidecar_temporary, sidecar)
        committed = True
        return destination
    except BaseException as exc:
        close_stdin(proc)
        terminate_process(proc)
        if not stderr_finished:
            _finish_stderr(proc, stderr_thread)
            stderr_finished = True
        if isinstance(exc, StudioError):
            raise
        if isinstance(exc, Exception):
            detail = _stderr_summary(stderr_tail)
            message = f"video encoding failed: {_concise_detail(exc)}"
            if detail:
                message += f": {detail}"
            raise StudioError(message) from exc
        raise
    finally:
        if not stderr_finished:
            _finish_stderr(proc, stderr_thread)
        if not committed:
            _unlink_if_present(temporary)
        _unlink_if_present(sidecar_temporary)


__all__ = [
    "W", "H", "FPS", "SAFE_TOP", "SAFE_BOTTOM", "CUTOUT_CACHE_VERSION",
    "CUTOUT_MODEL_NAME",
    "ENGINE_VERSION", "GUI_MIN_SECONDS", "GUI_MAX_SECONDS", "FOCUS_MIN", "FOCUS_MAX",
    "MIN_CONTOUR_LEVELS", "MAX_CONTOUR_LEVELS", "MIN_CRF", "MAX_CRF",
    "StudioError", "validate_render_args", "resolve_frame_count", "require_ffmpeg",
    "load_rgba", "source_descriptor", "file_sha256", "cutout_cache_signature",
    "CutoutCache", "fit_subject", "subject_percentiles", "normalize_luminance",
    "load_font", "font_descriptor", "encode_video", "cleanup_temporary_videos",
    "output_artifact_paths", "unique_output_path",
    "write_json_atomic", "dependency_versions",
    "close_stdin", "terminate_process",
]
