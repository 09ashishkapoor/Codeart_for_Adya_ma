#!/usr/bin/env python3
"""
ASCII Reel Studio — headless GUI logic shared by the Qt front-end.

Everything here is toolkit-free (no Tkinter, no Qt): command building,
photo analysis, subprocess lifecycle, batch planning.  ``ascii_gui.py``
re-exports these names so existing imports (``batch.py``, tests) keep working.
Renders run ascii_reel.py (glyph) or reveal_reel.py (line) in a subprocess.
"""

import json
import os
import math
import queue
import re
import signal
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path



import look
import preset_lab
import render_preset
import studio_settings
import studio_runtime
from publish import check_music_start
from studio_common import (
    FOCUS_MAX,
    FOCUS_MIN,
    FPS,
    GUI_MAX_SECONDS,
    GUI_MIN_SECONDS,
    H,
    MAX_CONTOUR_LEVELS,
    MAX_CRF,
    MIN_CONTOUR_LEVELS,
    MIN_CRF,
    StudioError,
    W,
    cleanup_temporary_videos,
    output_artifact_paths,
    resolve_frame_count,
    unique_output_path,
    validate_render_args,
)

try:
    from PIL import Image, ImageOps
except Exception:  # pragma: no cover
    Image = ImageOps = None

BASE = Path(__file__).resolve().parent
SCRIPT = (BASE / "ascii_reel.py").resolve()
REVEAL = (BASE / "reveal_reel.py").resolve()
STYLES = {
    "glyph": {"script": SCRIPT, "suffix": "_ascii", "label": "Glyph art"},
    "line": {"script": REVEAL, "suffix": "_reveal", "label": "Line reveal"},
}
STYLE_SECONDS = {"glyph": 10, "line": 7}
STYLE_MARGINS = {"glyph": 0.06, "line": 0.12}
DEFAULT_PRESET = "default"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".avif", ".bmp", ".tif", ".tiff"}


# Renderer chatter is kept as a bounded tail, and one poll tick only consumes
# so many queued messages before yielding back to Tk.
LOG_MAX_LINES = 2000
LOG_MAX_PENDING = 500
POLL_BATCH = 250


def discover_presets(directory=None):
    """Return ``default`` plus every ``presets/*.json`` stem, sorted by name."""
    names = [DEFAULT_PRESET]
    try:
        entries = sorted(
            Path(directory or render_preset.PRESET_DIR).glob("*.json"),
            key=lambda entry: entry.stem.lower(),
        )
    except OSError:
        return names
    for entry in entries:
        try:
            is_file = entry.is_file()
        except OSError:
            continue
        if is_file and entry.stem not in names:
            names.append(entry.stem)
    return names


def _preset_value(value):
    """Map the GUI's ``default`` label (and blanks) to no ``--preset`` flag."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text == DEFAULT_PRESET:
        return None
    return text

# These are engine defaults used only to validate the settings this thin GUI
# exposes.  The engines remain responsible for all rendering and encoding.
DEFAULT_LEVELS = max(MIN_CONTOUR_LEVELS, min(5, MAX_CONTOUR_LEVELS))
DEFAULT_CRF = max(MIN_CRF, min(18, MAX_CRF))
DEFAULT_FOCUS = "0.5,0.36"
PROCESS_TERMINATE_TIMEOUT = 5.0
_PROCESS_CLEANUP_LOCK = threading.Lock()


# --- headless helpers --------------------------------------------------------
def resolve_path(value):
    """Resolve a user path once, before it is validated or passed to a child."""
    return Path(value).expanduser().resolve()


def validate_output_directory(directory):
    """Reject file ancestors before analysis, mkdir, or subprocess launch."""
    try:
        directory = resolve_path(directory)
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        raise StudioError(f"invalid output folder: {exc}") from exc

    candidate = directory
    while True:
        try:
            exists = candidate.exists()
        except OSError as exc:
            raise StudioError(f"cannot inspect output folder: {exc}") from exc
        if exists:
            if not candidate.is_dir():
                raise StudioError(f"output folder is not a directory: {candidate}")
            return directory
        parent = candidate.parent
        if parent == candidate:
            raise StudioError(f"output folder has no existing ancestor: {directory}")
        candidate = parent


def parse_focus(value):
    """Parse the GUI's fx,fy text; shared validation checks count and bounds."""
    if isinstance(value, str):
        parts = value.split(",")
    else:
        try:
            parts = tuple(value)
        except TypeError as exc:
            raise StudioError("focus must contain exactly two coordinates") from exc
    try:
        coordinates = tuple(float(part) for part in parts)
    except (TypeError, ValueError, OverflowError) as exc:
        raise StudioError(
            f"focus must contain exactly two coordinates in [{FOCUS_MIN:g}, {FOCUS_MAX:g}]"
        ) from exc
    return coordinates


def build_render_command(image_path, output_path, *, style, seconds, bg="auto",
                         focus=DEFAULT_FOCUS, python_path=None, look_values=None,
                         fx_values=None, reveal=0.0, reveal_focus=DEFAULT_FOCUS,
                         preset=None, overwrite=False, title="", mantra="",
                         end_card="", hud="", caption="", guides=False,
                         music="", music_start=0.0, post_images=False):
    """Validate a full GUI render and build an absolute, cwd-independent CLI.

    ``overwrite=True`` asks the renderer to replace an existing output instead
    of failing; the GUI only sets it when the user opts in explicitly.
    Overlay text (title/mantra/end_card/hud/caption/guides) maps 1:1 to the
    engine flags both scripts already expose.
    """
    image_path = resolve_path(image_path)
    output_path = resolve_path(output_path)
    python_path = resolve_path(python_path or sys.executable)
    try:
        style_spec = STYLES[style]
    except KeyError as exc:
        raise StudioError(f"Unknown render style: {style}") from exc
    script = None if studio_runtime.is_frozen() else resolve_path(style_spec["script"])

    if output_path.is_dir():
        raise StudioError(f"output path is a directory: {output_path}")
    validate_output_directory(output_path.parent)
    margin = STYLE_MARGINS[style]

    seconds = float(seconds)
    reveal = float(reveal)
    if not math.isfinite(reveal) or not 0.0 <= reveal <= 60.0:
        raise StudioError("reveal must be a finite number from 0 to 60 seconds")
    coordinates = parse_focus(focus)
    validate_render_args(
        seconds=seconds,
        frames=0,
        margin=margin,
        focus=coordinates,
        levels=DEFAULT_LEVELS,
        crf=DEFAULT_CRF,
        output=output_path,
    )
    if not GUI_MIN_SECONDS <= seconds <= GUI_MAX_SECONDS:
        raise StudioError(
            f"seconds must be between {GUI_MIN_SECONDS:g} and {GUI_MAX_SECONDS:g}"
        )
    preset_value = _preset_value(preset)
    if preset_value is not None:
        # Raises StudioError for an unknown file, invalid JSON, or a style
        # mismatch, before any process is spawned.
        render_preset.load_render_preset(
            preset_value, style=("reveal" if style == "line" else "glyph"),
        )

    cmd = [
        *studio_runtime.renderer_command(style, python_path=python_path, script=script),
        str(image_path),
        "--bg", bg,
        "--margin", f"{margin:g}",
        "--seconds", format(seconds, ".17g"),
        "-o", str(output_path),
    ]
    if style == "line":
        cmd.extend(["--focus", ",".join(f"{coordinate:g}" for coordinate in coordinates)])
    else:
        if reveal > 0:
            cmd.extend([
                "--reveal", format(reveal, ".17g"),
                "--focus", reveal_focus,
            ])
        # look_cli_args validates the look and emits nothing for pure defaults.
        cmd.extend(look.look_cli_args(look_values or {}))
        # Glyph FX (mode/depth) are explicit flags, so they also override a
        # render preset's look values.
        cmd.extend(look.look_cli_args(fx_values or {}))
    if preset_value is not None:
        cmd.extend(["--preset", preset_value])
    if overwrite:
        cmd.append("--overwrite")
    for flag, value in (("--title", title), ("--mantra", mantra),
                        ("--end-card", end_card), ("--hud", hud),
                        ("--caption", caption)):
        if value:
            cmd.extend([flag, str(value)])
    if guides:
        cmd.append("--guides")
    if music:
        music = resolve_path(music)
        if not music.is_file():
            raise StudioError(f"music file not found: {music}")
        cmd.extend(["--music", str(music)])
        if music_start:
            cmd.extend(["--music-start", f"{check_music_start(music_start):g}"])
    if post_images:
        cmd.append("--post-images")
    return cmd


def pair_looks(photos, looks, *, every=False):
    """Return ``(path, look, background)`` for each reel a queue will render.

    ``photos`` holds ``(path, own_look, own_background)``; None means no choice
    of its own.  Looks are dealt over the photos in turn (1, 2, 3, 1, ...), or
    with ``every`` each photo gets all of them.  A photo with its own look gets
    only that one, and the photos after it keep their turn.
    """
    pairs = []
    for index, (path, own_look, background) in enumerate(photos):
        if own_look is not None:
            chosen = [own_look]
        elif every:
            chosen = looks
        else:
            chosen = [looks[index % len(looks)]] if looks else []
        pairs.extend((path, name, background) for name in chosen)
    return pairs


def plan_batch_items(images, outdir, *, style, seconds, bg, focus,
                     look_values=None, fx_values=None, reveal=0.0, preset=None,
                     python_path=None, overlay=None, overwrite=False,
                     looks=None, backgrounds=None):
    """Validate a queue and return ordered ``batch.BatchItem`` records.

    Every image must already be a file; the first invalid entry raises
    StudioError.  Output names mirror the single-render GUI:
    ``<stem><style suffix>.mp4`` in ``outdir``.  Duplicate stems and existing
    outputs are numbered ``_002``, ``_003``, ... against one queue-wide
    reserved set, so no two items share a path.  Existing files are only
    replaced when ``overwrite`` is true.  ``overlay`` holds the text/guide
    keyword arguments of :func:`build_render_command`, applied to every item.

    ``looks`` and ``backgrounds`` give each image its own preset and ``bg``;
    a background of None keeps ``bg``.  When the looks differ, each output name
    carries its look, and ``look_values`` belongs to the ``default`` look alone:
    as explicit flags it would override the others and make them all the same.
    """

    import batch as batch_module  # lazy: batch imports ascii_gui lazily too

    try:
        suffix = STYLES[style]["suffix"]
    except KeyError as exc:
        raise StudioError(f"Unknown render style: {style}") from exc
    outdir = validate_output_directory(outdir)
    images = list(images)
    looks = [_preset_value(name) for name in looks or [preset] * len(images)]
    backgrounds = list(backgrounds or [None] * len(images))
    if not len(images) == len(looks) == len(backgrounds):
        raise StudioError("every photo needs one look and one background")
    mixed = len(set(looks)) > 1
    seconds = float(seconds)
    overlay = dict(overlay or {})
    caption = bool(overlay.get("caption"))

    items = []
    reserved = set()
    for image, preset_value, own_bg in zip(images, looks, backgrounds):
        source = resolve_path(image)
        if not source.is_file():
            raise StudioError(f"image not found: {source}")
        look_name = preset_value or DEFAULT_PRESET
        label = f"_{look_name}" if mixed else ""
        base = (outdir / (source.stem + suffix + label + ".mp4")).resolve()
        if overwrite:
            # Files on disk may be replaced; names taken by this queue may not.
            output, index = base, 2
            while output in reserved:
                output = base.with_name(f"{base.stem}_{index:03d}{base.suffix}")
                index += 1
            reserved.add(output)
        else:
            output = unique_output_path(
                base, scheme="sequence", caption=caption, reserved=reserved)
            reserved.update(output_artifact_paths(output, caption=caption))
        command = build_render_command(
            source, output, style=style, seconds=seconds, bg=own_bg or bg,
            focus=focus, python_path=python_path,
            look_values=None if mixed and preset_value else look_values,
            fx_values=fx_values, reveal=reveal, preset=preset_value,
            overwrite=overwrite, **overlay,
        )
        items.append(batch_module.BatchItem(
            image=source,
            output=output,
            command=tuple(command),
            style=style,
            seconds=seconds,
            look=look_name,
        ))
    return items


def _analysis_key(path):
    """Identify a photo's on-disk state without decoding it again."""
    resolved = resolve_path(path)
    stat = resolved.stat()
    return (str(resolved), stat.st_mtime_ns, stat.st_size)


def describe_analysis(width, height, corners):
    """Return the display record for one decoded photo.

    Kept separate from the widgets so a cached record can be re-applied without
    decoding the image a second time.
    """

    ratio = width / height
    if abs(ratio - 9 / 16) < 0.03:
        shape = "9:16, fills the frame"
    elif 0.6 <= ratio <= 0.82:
        shape = "portrait"
    elif ratio < 0.6:
        shape = "very tall"
    elif ratio <= 1.05:
        shape = "nearly square"
    else:
        shape = "wide, the subject may be small"
    meta = f"{width} × {height}   ·   {shape}"
    if corners > 0.30:
        return {
            "meta": meta,
            "bg": "auto",
            "hint": (
                f"Light background detected ({int(corners*100)}% border brightness). "
                f"Cut out is selected; Keep photo fills the frame with the whole picture."
            ),
            "hint_fg": MUTED,
        }
    return {
        "meta": meta,
        "bg": "key",
        "hint": (
            "Dark background detected. Keep photo is clean and faster; "
            "Cut out also works."
        ),
        "hint_fg": MUTED,
    }


def analyze_source_image(path):
    """Fully decode an EXIF-oriented RGB image and measure its displayed border."""
    path = resolve_path(path)
    if Image is None or ImageOps is None:
        raise RuntimeError("Pillow is required to read photos")

    # convert() alone can defer decoding.  Load the transposed image explicitly
    # so truncated/corrupt files fail before a renderer is launched.
    with Image.open(path) as source:
        oriented = ImageOps.exif_transpose(source)
        oriented.load()
        image = oriented.convert("RGB")
        image.load()

    width, height = image.size
    small = image.resize((40, 40))
    import numpy as np
    pixels = np.asarray(small, dtype=np.float32)
    border = np.concatenate([pixels[0], pixels[-1], pixels[:, 0], pixels[:, -1]])
    corners = float(border.mean() / 255.0)
    return image, width, height, corners


def renderer_popen_kwargs(*, cwd=BASE, platform=None):
    """Give the renderer a private process group/session and merged log pipe."""
    platform = platform or sys.platform
    kwargs = {
        "cwd": str(resolve_path(cwd)),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
    }
    if platform == "win32":
        kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    else:
        kwargs["start_new_session"] = True
    return kwargs


def process_tree_command(pid, *, platform=None):
    """Return the Windows tree-kill command; POSIX uses killpg instead."""
    platform = platform or sys.platform
    if platform == "win32":
        return ["taskkill", "/PID", str(pid), "/T", "/F"]
    return None


def _signal_process_tree(proc, sig, *, platform=None):
    platform = platform or sys.platform
    command = process_tree_command(proc.pid, platform=platform)
    if command is not None:
        subprocess.run(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    else:
        # start_new_session makes the renderer's PID its process-group ID.
        os.killpg(proc.pid, sig)


def close_process_pipes(proc):
    """Best-effort close for every standard pipe, including exceptional exits."""
    if proc is None:
        return
    for name in ("stdin", "stdout", "stderr"):
        pipe = getattr(proc, name, None)
        if pipe is not None and getattr(pipe, "closed", False) is not True:
            try:
                pipe.close()
            except (OSError, ValueError):
                pass


def terminate_process_tree(proc, *, timeout=PROCESS_TERMINATE_TIMEOUT, platform=None):
    """Terminate renderer descendants, escalate, reap, and always close pipes."""
    if proc is None:
        return
    # The Tk thread and worker can both observe cancellation.  Claim cleanup
    # once per child so they do not race duplicate taskkill/killpg/wait calls.
    with _PROCESS_CLEANUP_LOCK:
        if getattr(proc, "_ascii_gui_cleanup_started", False) is True:
            close_process_pipes(proc)
            return
        try:
            proc._ascii_gui_cleanup_started = True
        except Exception:
            pass
    platform = platform or sys.platform
    try:
        _signal_process_tree(proc, signal.SIGTERM, platform=platform)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.terminate()
        except (ProcessLookupError, OSError):
            pass

    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            _signal_process_tree(
                proc, getattr(signal, "SIGKILL", signal.SIGTERM), platform=platform,
            )
        except (ProcessLookupError, PermissionError, OSError):
            pass
        try:
            if proc.poll() is None:
                proc.kill()
        except (ProcessLookupError, OSError):
            pass
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            # A killed process can still be briefly un-reapable on a busy host.
            # Do not let GUI shutdown hang forever; pipes are still closed below.
            pass
    except Exception:
        pass
    finally:
        close_process_pipes(proc)


def classify_finish(code, output_path, *, cancelled=False, error=None,
                    output_exists=None):
    """Classify a worker result without ever treating cancellation as success."""
    if cancelled:
        return "cancelled"
    if error or code != 0 or not output_path:
        return "failed"
    if output_exists is None:
        output_exists = Path(output_path).is_file()
    return "success" if output_exists else "failed"


def run_renderer(cmd, *, cwd, output_path, cancel_event, messages,
                 on_process=None, popen_factory=None):
    """Own one renderer subprocess; the GUI thread only requests cancellation."""
    proc = None
    code = -1
    error = None
    cancelled = False
    termination_requested = False
    output_path = resolve_path(output_path)
    cwd = resolve_path(cwd)
    popen_factory = popen_factory or subprocess.Popen

    try:
        # Avoid creating a child when cancellation won the startup race.  The
        # second check below is still required: cancellation can arrive while
        # Popen itself is blocked, before the GUI has a process handle.
        if cancel_event.is_set():
            cancelled = True
        else:
            proc = popen_factory(cmd, **renderer_popen_kwargs(cwd=cwd))
            if on_process is not None:
                on_process(proc)
            if cancel_event.is_set():
                cancelled = True
                termination_requested = True
                terminate_process_tree(proc)
            else:
                stdout = getattr(proc, "stdout", None)
                if stdout is not None:
                    for line in stdout:
                        messages.put(("line", line.rstrip()))
            code = proc.wait()
            if code != 0 and not termination_requested:
                # The renderer has exited, but a failed engine could still have
                # left an ffmpeg descendant in the private process group.
                termination_requested = True
                terminate_process_tree(proc)
    except Exception as exc:
        error = str(exc)
        if proc is not None and not termination_requested:
            termination_requested = True
            terminate_process_tree(proc)
        if proc is not None:
            try:
                code = proc.wait()
            except Exception:
                pass
    finally:
        cancelled = cancelled or cancel_event.is_set()
        close_process_pipes(proc)
        success = (
            not cancelled
            and error is None
            and code == 0
            and output_path.is_file()
        )
        if not success:
            if error is None and not cancelled and code == 0:
                error = f"renderer finished without creating {output_path}"
            try:
                cleanup_temporary_videos(output_path)
            except Exception as exc:
                messages.put(("line", f"could not clean temporary video: {exc}"))
        if on_process is not None:
            try:
                on_process(None)
            except Exception:
                pass
        messages.put(("done", {
            "code": code,
            "cancelled": cancelled,
            "error": error,
            "output": output_path,
        }))


# --- look -------------------------------------------------------------------
BG = "#101014"
PANEL = "#17171d"
FIELD = "#1f1f28"
BORDER = "#2b2b36"
TEXT = "#e9e6de"
MUTED = "#8b8794"
ACCENT = "#eaa23c"
ACCENT_HOVER = "#f6b95f"
ACCENT_FG = "#1a1206"
ERROR = "#e0554a"
OK = "#5fbf8f"

FONT_TITLE = ("Segoe UI Semibold", 18)
FONT_UI = ("Segoe UI", 10)
FONT_UI_B = ("Segoe UI Semibold", 10)
FONT_SMALL = ("Segoe UI", 9)
FONT_MONO = ("Consolas", 9)

LOOK_GROUPS = (
    ("SUBJECT", ("framing", "lift", "underlay", "tone_invert",
                 "glyph_lock")),
    ("GLOW", ("aura", "aura_strength", "aura_cycles", "light", "light_strength",
              "sparks", "spark_color", "bloom")),
    ("MOTION", ("camera", "zoom", "pan_x", "pan_y", "pan_cycles")),
    ("FINISH", ("flicker", "vignette", "grain")),
)

