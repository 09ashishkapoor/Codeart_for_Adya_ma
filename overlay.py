"""Reel packaging overlays: text, safe-area guides, HUD, end card, captions.

Pure Pillow/numpy helpers applied to finished ``uint8`` RGB frames (H, W, 3).
Frames are never mutated in place: every helper returns an array, and inputs
that would draw nothing are returned unchanged.  Alpha blending happens in
float32 and is quantised to uint8 once, so untouched pixels stay bit-identical.

The module contains no Tk and no rendering loop; the engines decide *when* a
helper is applied and the GUI only edits an :class:`OverlayConfig`.
"""

from __future__ import annotations

import math
import os
import tempfile
from dataclasses import dataclass, fields
from numbers import Integral
from pathlib import Path
from typing import Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from studio_common import StudioError, font_descriptor, load_font


#: Devanagari-capable candidates, best first.  ``load_font`` also accepts
#: stems, so ``Nirmala.ttc`` matches ``Nirmala.ttf``.
DEVANAGARI_FONT_NAMES = (
    "NotoSansDevanagari-Regular.ttf",
    "NotoSansDevanagari.ttf",
    "Nirmala.ttf",
    "mangal.ttf",
    "DejaVuSans.ttf",
)

#: Latin italic serif candidates, matching reveal's quote face.
LATIN_FONT_NAMES = (
    "georgiai.ttf",
    "cambriai.ttf",
    "timesi.ttf",
    "constancia.ttf",
    "DejaVuSerif.ttf",
)

#: Small monospace-ish candidates for the optional HUD strip.
HUD_FONT_NAMES = (
    "consola.ttf",
    "DejaVuSansMono.ttf",
    "LiberationMono-Regular.ttf",
    "cour.ttf",
)

TEXT_COLOUR = (245, 240, 230)
END_CARD_COLOUR = (248, 240, 220)

TITLE_LIMIT = 120
END_CARD_LIMIT = 160
HUD_LIMIT = 80
CAPTION_LIMIT = 1000
CAPTION_PATH_LIMIT = 260
MANTRA_LINES = 4
MANTRA_LINE_LIMIT = 120


# --------------------------------------------------------------------------
# Validation helpers
# --------------------------------------------------------------------------

def _detail(exc: BaseException, limit: int = 400) -> str:
    return " ".join(str(exc).split())[:limit] or exc.__class__.__name__


def _frame(frame) -> np.ndarray:
    array = np.asarray(frame)
    if (
        array.ndim != 3
        or array.shape[2] != 3
        or array.dtype != np.uint8
        or 0 in array.shape
    ):
        raise StudioError("overlay frame must be a non-empty uint8 RGB array")
    return array


def _colour(value, name: str = "colour") -> tuple[int, int, int]:
    try:
        channels = tuple(value)
    except TypeError as exc:
        raise StudioError(f"{name} must be three channel values") from exc
    if len(channels) != 3:
        raise StudioError(f"{name} must be three channel values")
    result = []
    for channel in channels:
        try:
            number = float(channel)
        except (TypeError, ValueError) as exc:
            raise StudioError(f"{name} channels must be numbers 0..255") from exc
        if not math.isfinite(number) or not 0.0 <= number <= 255.0:
            raise StudioError(f"{name} channels must be numbers 0..255")
        result.append(int(round(number)))
    return tuple(result)  # type: ignore[return-value]


def _unit(value, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise StudioError(f"{name} must be a number between 0 and 1") from exc
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        raise StudioError(f"{name} must be a number between 0 and 1")
    return number


def _margin(value, name: str = "pad") -> int:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise StudioError(f"{name} must be a non-negative number") from exc
    if not math.isfinite(number) or number < 0:
        raise StudioError(f"{name} must be a non-negative number")
    return int(round(number))


def _choice(value, name: str, options: Sequence[str]) -> str:
    text = str(value).strip().lower()
    if text == "centre":
        text = "center"
    if text not in options:
        raise StudioError(f"{name} must be one of {', '.join(options)}")
    return text


# --------------------------------------------------------------------------
# Fonts
# --------------------------------------------------------------------------

def _font_size(font) -> float:
    size = getattr(font, "size", None)
    try:
        number = float(size)
    except (TypeError, ValueError):
        number = 0.0
    if math.isfinite(number) and number > 0:
        return number
    try:
        ascent, descent = font.getmetrics()
    except (AttributeError, OSError, TypeError, ValueError):
        return 32.0
    return float(max(1, ascent + descent))


def find_overlay_font(size: int, *, devanagari: bool = False):
    """Return a Pillow font at ``size``, preferring a Devanagari or serif face.

    Discovery is ``studio_common.load_font`` (so ``ASCII_STUDIO_FONT`` applies);
    when no requested face exists Pillow's scalable default is returned rather
    than raising.  Use :func:`overlay_font_descriptor` with the same
    ``devanagari`` flag to record whether a fallback was used.
    """

    if isinstance(size, bool) or not isinstance(size, Integral):
        raise StudioError("font size must be a positive integer")
    pixels = int(size)
    if pixels <= 0:
        raise StudioError("font size must be a positive integer")
    names = DEVANAGARI_FONT_NAMES if devanagari else LATIN_FONT_NAMES
    return load_font(names, pixels)


def _matches_requested(basename: str | None, names: Sequence[str]) -> bool:
    if not basename:
        return False
    leaf = Path(basename).name.casefold()
    stem = Path(basename).stem.casefold()
    for name in names:
        if leaf == Path(name).name.casefold() or stem == Path(name).stem.casefold():
            return True
    return False


def overlay_font_descriptor(font, *, devanagari: bool | None = None) -> dict:
    """Portable descriptor for a font, noting a Devanagari fallback.

    ``devanagari=True`` means the caller asked :func:`find_overlay_font` for a
    Devanagari face; the result then carries ``fallback`` and a human-readable
    ``note`` when the loaded font is not one of :data:`DEVANAGARI_FONT_NAMES`.
    ``devanagari=False`` behaves the same for :data:`LATIN_FONT_NAMES`.  ``None``
    only reports whether the loaded face is Devanagari-capable.
    """

    base = font_descriptor(font)
    if base is None:
        base = {"family": "Pillow default", "style": "Regular", "basename": None}
    descriptor = dict(base)
    basename = descriptor.get("basename")
    if isinstance(basename, bytes):
        basename = os.fsdecode(basename)
        descriptor["basename"] = basename
    descriptor["devanagari"] = _matches_requested(basename, DEVANAGARI_FONT_NAMES)
    if devanagari is not None:
        names = DEVANAGARI_FONT_NAMES if devanagari else LATIN_FONT_NAMES
        fallback = not _matches_requested(basename, names)
        descriptor["requested"] = "devanagari" if devanagari else "latin"
        descriptor["fallback"] = fallback
        if fallback:
            descriptor["note"] = (
                "requested Devanagari font unavailable; using fallback face"
                if devanagari
                else "requested Latin font unavailable; using fallback face"
            )
    return descriptor


def _has_devanagari(text: str) -> bool:
    for char in text:
        code = ord(char)
        if 0x0900 <= code <= 0x097F or 0xA8E0 <= code <= 0xA8FF:
            return True
    return False


# --------------------------------------------------------------------------
# Text layout and float32 blending
# --------------------------------------------------------------------------

def _text_width(font, text: str) -> float:
    try:
        return float(font.getlength(text))
    except (AttributeError, OSError, TypeError, ValueError):
        try:
            return float(font.getbbox(text)[2])
        except (AttributeError, OSError, TypeError, ValueError):
            return float(len(text) * 8)


def _clean_lines(lines) -> tuple[str, ...]:
    if isinstance(lines, str):
        lines = (lines,)
    if lines is None:
        return ()
    try:
        raw = tuple(lines)
    except TypeError as exc:
        raise StudioError("lines must be text or a sequence of text lines") from exc
    cleaned = []
    for line in raw:
        text = line if isinstance(line, str) else str(line)
        text = text.strip()
        if text:
            cleaned.append(text)
    return tuple(cleaned)


def _text_block(
    lines: Sequence[str],
    font,
    *,
    colour: tuple[int, int, int],
    align: str,
) -> Image.Image:
    """Render lines onto a transparent RGBA layer with a soft shadow."""

    size = _font_size(font)
    ascent, descent = font.getmetrics()
    line_height = max(1, ascent + descent)
    gap = max(2, int(round(line_height * 0.18)))
    widths = [_text_width(font, line) for line in lines]
    block_width = max(widths) if widths else 0.0
    text_height = line_height * len(lines) + gap * (len(lines) - 1)

    blur = max(1, int(round(size * 0.09)))
    shadow_dy = max(1, int(round(size * 0.035)))
    shadow_dx = max(0, int(round(size * 0.012)))
    margin_x = int(round(blur * 2.0 + size * 0.10)) + 2
    margin_y = int(round(blur * 2.0 + shadow_dy)) + 2
    width = int(math.ceil(block_width)) + 2 * margin_x
    height = int(math.ceil(text_height)) + 2 * margin_y
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))

    def indent(line_width: float) -> float:
        spare = block_width - line_width
        if align == "right":
            return margin_x + spare
        if align == "center":
            return margin_x + spare / 2.0
        return float(margin_x)

    shadow_draw = ImageDraw.Draw(shadow)
    for index, line in enumerate(lines):
        x = indent(widths[index])
        y = margin_y + index * (line_height + gap)
        shadow_draw.text(
            (x + shadow_dx, y + shadow_dy),
            line,
            font=font,
            fill=(0, 0, 0, int(round(255 * 0.58))),
            anchor="la",
        )
    layer.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(blur)))

    draw = ImageDraw.Draw(layer)
    for index, line in enumerate(lines):
        x = indent(widths[index])
        y = margin_y + index * (line_height + gap)
        draw.text(
            (x, y),
            line,
            font=font,
            fill=colour + (255,),
            anchor="la",
        )
    return layer


def _blend(
    frame: np.ndarray,
    layer: Image.Image,
    x: int,
    y: int,
    opacity: float = 1.0,
) -> np.ndarray:
    """Alpha-blend an RGBA layer at ``(x, y)`` with clipped bounds."""

    height, width = frame.shape[:2]
    layer_width, layer_height = layer.size
    x0, y0 = max(0, x), max(0, y)
    x1 = min(width, x + layer_width)
    y1 = min(height, y + layer_height)
    if x1 <= x0 or y1 <= y0:
        return frame
    pixels = np.asarray(
        layer.crop((x0 - x, y0 - y, x1 - x, y1 - y)), dtype=np.float32
    )
    source_alpha = pixels[..., 3:4] * np.float32(opacity / 255.0)
    region = frame[y0:y1, x0:x1].astype(np.float32)
    blended = region * (1.0 - source_alpha) + pixels[..., :3] * source_alpha
    output = frame.copy()
    output[y0:y1, x0:x1] = np.clip(np.rint(blended), 0.0, 255.0).astype(np.uint8)
    return output


def _automatic_font(frame: np.ndarray, lines: Sequence[str], ratio: float):
    size = max(16, int(round(frame.shape[1] * ratio)))
    return find_overlay_font(size, devanagari=_has_devanagari(" ".join(lines)))


# --------------------------------------------------------------------------
# Public overlays
# --------------------------------------------------------------------------

def apply_text(
    frame,
    lines,
    *,
    font=None,
    position: str = "bottom",
    align: str = "center",
    alpha: float = 1.0,
    pad: int = 90,
    colour=TEXT_COLOUR,
) -> np.ndarray:
    """Draw multi-line text over ``frame`` with a soft shadow.

    ``position`` is ``bottom`` (default; the block sits entirely above 80 % of
    the height), ``top`` (entirely below 15 %), or ``center``.  ``align`` controls
    horizontal alignment within ``pad``.  ``font=None`` loads a face sized from
    the frame width, using Devanagari candidates when the text needs them.

    Returns the input frame unchanged when there is nothing to draw or
    ``alpha`` is zero.
    """

    array = _frame(frame)
    text = _clean_lines(lines)
    opacity = _unit(alpha, "alpha")
    margin = _margin(pad)
    position = _choice(position, "position", ("top", "center", "bottom"))
    align = _choice(align, "align", ("left", "center", "right"))
    if not text or opacity <= 0.0:
        return array
    if font is None:
        font = _automatic_font(array, text, 0.045)

    layer = _text_block(text, font, colour=_colour(colour), align=align)
    height, width = array.shape[:2]
    layer_width, layer_height = layer.size
    if align == "left":
        x = margin
    elif align == "right":
        x = width - margin - layer_width
    else:
        x = (width - layer_width) // 2
    if position == "top":
        y = int(round(height * 0.15))
    elif position == "center":
        y = (height - layer_height) // 2
    else:
        y = int(round(height * 0.80)) - layer_height
    if layer_width > width:
        x = (width - layer_width) // 2
    else:
        x = max(0, min(x, width - layer_width))
    if layer_height > height:
        y = (height - layer_height) // 2
    else:
        y = max(0, min(y, height - layer_height))
    return _blend(array, layer, x, y, opacity)


def apply_guides(
    frame,
    *,
    top: float = 0.15,
    bottom: float = 0.80,
    colour=(255, 80, 60),
    alpha: float = 0.55,
) -> np.ndarray:
    """Draw Instagram safe-area boundaries with corner ticks.

    ``top`` and ``bottom`` are vertical fractions of the frame height.  A guide
    at the very frame edge is redundant, so when ``top <= 0`` and ``bottom >= 1``
    the frame is returned unchanged; so is ``alpha == 0``.
    """

    array = _frame(frame)
    top_value = _unit(top, "top")
    bottom_value = _unit(bottom, "bottom")
    if top_value >= bottom_value:
        raise StudioError("guides require top < bottom")
    opacity = _unit(alpha, "alpha")
    if (top_value <= 0.0 and bottom_value >= 1.0) or opacity <= 0.0:
        return array

    height, width = array.shape[:2]
    ink = _colour(colour)
    thickness = max(2, int(round(width * 0.003)))
    tick = max(8, int(round(height * 0.012)))
    draw_colour = ink + (int(round(255 * opacity)),)

    band_height = 2 * tick + thickness
    band = Image.new("RGBA", (width, band_height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(band)
    draw.rectangle([0, tick, width - 1, tick + thickness - 1], fill=draw_colour)
    draw.rectangle([0, 0, thickness - 1, band_height - 1], fill=draw_colour)
    draw.rectangle([width - thickness, 0, width - 1, band_height - 1], fill=draw_colour)

    output = array
    for fraction in (top_value, bottom_value):
        line_y = min(height - 1, max(0, int(round(height * fraction))))
        output = _blend(output, band, 0, line_y - tick - thickness // 2, 1.0)
    return output


def apply_hud(
    frame,
    text,
    *,
    font=None,
    colour=(150, 220, 255),
) -> np.ndarray:
    """Draw an optional bottom HUD strip on a translucent rounded panel.

    Empty text is the engine default and returns the frame unchanged.  The strip
    ends at the 80 % safe-area boundary so Instagram UI never covers it.
    """

    array = _frame(frame)
    if text is None:
        return array
    label = " ".join(str(text).split())
    if not label:
        return array
    height, width = array.shape[:2]
    ink = _colour(colour)
    if font is None:
        font = load_font(
            HUD_FONT_NAMES, max(12, int(round(width * 0.0205)))
        )

    size = _font_size(font)
    ascent, descent = font.getmetrics()
    text_height = ascent + descent
    inner = max(8, int(round(size * 0.55)))
    text_width = int(math.ceil(_text_width(font, label)))
    panel_width = min(width - 2, text_width + 2 * inner)
    panel_height = text_height + 2 * inner
    margin = max(12, int(round(width * 0.045)))

    panel = Image.new("RGBA", (panel_width, panel_height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(panel)
    radius = max(4, panel_height // 2)
    draw.rounded_rectangle(
        [0, 0, panel_width - 1, panel_height - 1],
        radius=radius,
        fill=(6, 10, 14, 170),
        outline=ink + (120,),
        width=1,
    )
    draw.text(
        (inner, inner),
        label,
        font=font,
        fill=ink + (235,),
        anchor="la",
    )
    x = margin
    y = int(round(height * 0.80)) - panel_height
    if panel_width > width:
        x = 0
    else:
        x = max(0, min(x, width - panel_width))
    y = max(0, min(y, height - panel_height))
    return _blend(array, panel, x, y, 1.0)


def apply_end_card(frame, title, *, font=None, fade: float = 1.0) -> np.ndarray:
    """Darken ``frame`` with a vignette and centre ``title`` for an end card.

    ``'|'`` or newlines split multiple title lines.  An empty title (or
    ``fade == 0``) returns the frame unchanged; ``fade`` scales both the
    vignette and the title opacity.
    """

    array = _frame(frame)
    opacity = _unit(fade, "fade")
    if title is None:
        return array
    text = _clean_lines(str(title).replace("\r\n", "\n").replace("\n", "|").split("|"))
    if not text or opacity <= 0.0:
        return array

    height, width = array.shape[:2]
    yy = np.linspace(-1.0, 1.0, height, dtype=np.float32)[:, None]
    xx = np.linspace(-1.0, 1.0, width, dtype=np.float32)[None, :]
    radius = np.sqrt(xx * xx + yy * yy) / np.float32(math.sqrt(2.0))
    darkness = (np.float32(0.50) + np.float32(0.32) * radius * radius) * np.float32(opacity)
    darkened = array.astype(np.float32) * (np.float32(1.0) - darkness)[..., None]
    output = np.clip(np.rint(darkened), 0.0, 255.0).astype(np.uint8)

    if font is None:
        font = _automatic_font(array, text, 0.10)
    return apply_text(
        output,
        text,
        font=font,
        position="center",
        align="center",
        alpha=opacity,
        pad=max(24, int(round(width * 0.08))),
        colour=END_CARD_COLOUR,
    )


# --------------------------------------------------------------------------
# Captions and configuration
# --------------------------------------------------------------------------

def split_quote(value: str) -> tuple[str, ...]:
    """Split ``'|'``-separated text into stripped non-empty lines."""

    if not isinstance(value, str):
        raise StudioError("quote must be a string")
    return tuple(part.strip() for part in value.split("|") if part.strip())


def _single_line(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    return " ".join(value.split())


def _mantra_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        items = (value,)
    else:
        try:
            items = tuple(value)
        except TypeError as exc:
            raise StudioError("mantra must be text or a sequence of lines") from exc
    lines: list[str] = []
    for item in items:
        text = item if isinstance(item, str) else str(item)
        text = text.replace("\r\n", "\n").replace("\n", "|")
        lines.extend(split_quote(text))
    return "\n".join(lines)


def caption_block(*, title: str = "", caption: str = "",
                  mantra: str = "", source: str = "") -> str:
    """Format a newline-terminated caption block for the sidecar ``.txt``.

    Non-empty sections are separated by a blank line: title, caption text,
    mantra lines, then ``Source: ...``.  ``mantra`` may be a string (``'|'``
    or newlines split lines) or a sequence of lines; ``caption`` keeps its
    newlines.  All-empty input returns ``""``.
    """

    sections = []
    title_text = _single_line(title)
    if title_text:
        sections.append(title_text)
    caption_text = str(caption or "").strip()
    if caption_text:
        sections.append(caption_text)
    mantra_text = _mantra_text(mantra)
    if mantra_text:
        sections.append(mantra_text)
    source_text = _single_line(source)
    if source_text:
        sections.append(f"Source: {source_text}")
    if not sections:
        return ""
    return "\n\n".join(sections) + "\n"


def write_caption(path, text) -> Path:
    """Write UTF-8 caption text atomically beside the MP4 and return the path.

    A hidden same-directory temporary is fsynced and moved over the destination
    with :func:`os.replace`, so readers see either the old or the new file.
    ``OSError`` is reported as :class:`StudioError`.
    """

    if not isinstance(text, str):
        raise StudioError("caption text must be a string")
    destination = Path(path)
    temporary = None
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(
            prefix=f".{destination.stem}.", suffix=".txt", dir=str(destination.parent)
        )
        temporary = Path(name)
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
        temporary = None
    except StudioError:
        raise
    except OSError as exc:
        raise StudioError(
            f"cannot write caption {destination.name!r}: {_detail(exc)}"
        ) from exc
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except OSError:
                pass
    return destination


def _config_text(value, name: str, limit: int, *, multiline: bool = False) -> str:
    if value is None:
        value = ""
    if isinstance(value, os.PathLike):
        value = os.fspath(value)
    if not isinstance(value, str):
        raise StudioError(f"{name} must be text")
    text = value.strip() if multiline else " ".join(value.split())
    if len(text) > limit:
        raise StudioError(f"{name} must be at most {limit} characters")
    return text


@dataclass(frozen=True, slots=True)
class OverlayConfig:
    """Resolved packaging settings; all fields are plain, sidecar-safe values."""

    title: str = ""
    end_card: str = ""
    mantra: tuple[str, ...] = ()
    hud: str = ""
    guides: bool = False
    caption: str = ""
    caption_path: str = ""

    def __post_init__(self) -> None:
        title = _config_text(self.title, "title", TITLE_LIMIT)
        end_card = _config_text(self.end_card, "end_card", END_CARD_LIMIT)
        hud = _config_text(self.hud, "hud", HUD_LIMIT)
        caption = _config_text(self.caption, "caption", CAPTION_LIMIT, multiline=True)
        caption_path = _config_text(
            self.caption_path, "caption_path", CAPTION_PATH_LIMIT, multiline=True
        )
        if any(char in caption_path for char in ("\x00", "\n", "\r")):
            raise StudioError("caption_path must be a single-line filesystem path")
        if not isinstance(self.guides, (bool, np.bool_)):
            raise StudioError("guides must be true or false")

        if isinstance(self.mantra, str):
            source = (self.mantra,)
        elif self.mantra is None:
            source = ()
        else:
            try:
                source = tuple(self.mantra)
            except TypeError as exc:
                raise StudioError("mantra must be text or a sequence of lines") from exc
        lines: list[str] = []
        for item in source:
            text = item if isinstance(item, str) else str(item)
            text = text.replace("\r\n", "\n").replace("\n", "|")
            lines.extend(split_quote(text))
        if len(lines) > MANTRA_LINES:
            raise StudioError(f"mantra must have at most {MANTRA_LINES} lines")
        for line in lines:
            if len(line) > MANTRA_LINE_LIMIT:
                raise StudioError(
                    f"mantra lines must be at most {MANTRA_LINE_LIMIT} characters"
                )

        object.__setattr__(self, "title", title)
        object.__setattr__(self, "end_card", end_card)
        object.__setattr__(self, "hud", hud)
        object.__setattr__(self, "caption", caption)
        object.__setattr__(self, "caption_path", caption_path)
        object.__setattr__(self, "guides", bool(self.guides))
        object.__setattr__(self, "mantra", tuple(lines))


@dataclass(frozen=True, slots=True)
class OverlayAssets:
    """Resolved overlay config plus the fonts that will draw it."""

    config: OverlayConfig
    title_font: object | None = None
    mantra_font: object | None = None
    hud_font: object | None = None


def build_overlay_assets(config, *, title_size=56, mantra_size=54,
                         hud_size=28) -> OverlayAssets | None:
    """Load only the fonts an overlay needs; ``None`` for an empty config."""
    if config is None:
        return None
    if not (config.title or config.end_card or config.mantra
            or config.hud or config.guides):
        return None
    if not isinstance(config, OverlayConfig):
        raise StudioError("overlay config must be an OverlayConfig")
    return OverlayAssets(
        config=config,
        title_font=(
            find_overlay_font(title_size)
            if (config.title or config.end_card) else None
        ),
        mantra_font=(
            find_overlay_font(mantra_size, devanagari=True)
            if config.mantra else None
        ),
        hud_font=find_overlay_font(hud_size) if config.hud else None,
    )


def compose(frame, index, assets, *, fps: int, frame_count: int,
            title_seconds: float = 2.2, end_seconds: float = 1.0) -> np.ndarray:
    """Apply a resolved overlay stack to one finished uint8 frame.

    End card first (last ``end_seconds``), then the fading title, persistent
    mantra, HUD, and safe-area guides.  ``None`` assets return the input object.
    """
    if assets is None:
        return frame
    config = assets.config
    index = max(0, int(index))
    fps = max(1, int(fps))
    frame_count = max(1, int(frame_count))
    end_frames = max(1, int(round(end_seconds * fps)))
    end_start = max(0, frame_count - end_frames)
    if config.end_card and index >= end_start:
        span = max(1, frame_count - end_start)
        fade = min(1.0, (index - end_start + 1) / span)
        return apply_end_card(frame, config.end_card,
                              font=assets.title_font, fade=fade)
    if config.title:
        seconds = index / float(fps)
        alpha = min(1.0, seconds / 0.4) * min(
            1.0, max(0.0, (title_seconds - seconds) / 0.6)
        )
        if alpha > 0.0:
            frame = apply_text(frame, [config.title], font=assets.title_font,
                               position="top", alpha=alpha)
    if config.mantra:
        frame = apply_text(frame, config.mantra,
                           font=assets.mantra_font, position="bottom")
    if config.hud:
        frame = apply_hud(frame, config.hud, font=assets.hud_font)
    if config.guides:
        frame = apply_guides(frame)
    return frame


def overlay_config(**kwargs) -> OverlayConfig:
    """Build an :class:`OverlayConfig`, rejecting unknown or invalid settings."""

    known = {field.name for field in fields(OverlayConfig)}
    unknown = sorted(set(kwargs) - known)
    if unknown:
        raise StudioError(
            "unknown overlay setting(s): " + ", ".join(unknown)
        )
    return OverlayConfig(**kwargs)


__all__ = [
    "DEVANAGARI_FONT_NAMES",
    "LATIN_FONT_NAMES",
    "HUD_FONT_NAMES",
    "OverlayConfig",
    "OverlayAssets",
    "build_overlay_assets",
    "compose",
    "apply_end_card",
    "apply_guides",
    "apply_hud",
    "apply_text",
    "caption_block",
    "find_overlay_font",
    "overlay_config",
    "overlay_font_descriptor",
    "split_quote",
    "write_caption",
]
