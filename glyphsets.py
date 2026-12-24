"""Glyph packs for the non-braille text ramp modes.

Each pack is a greyscale glyph atlas: one ``(cell_height, cell_width)`` tile per
glyph in 0..1 luminance.  A ramp pack then appends four directional edge glyphs
(``|``, ``/``, ``\\``, ``-``) so the renderer can draw contours from the same
atlas that supplies the density ramp.

Braille is intentionally not built here: the braille engine already packs dots
into 256 Unicode cells, and rebuilding them as font glyphs would lose that
detail.  Callers that want braille must use the existing braille path.
"""

from __future__ import annotations

import io
import numbers
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from studio_common import StudioError, load_font


GLYPH_SETS = (
    "braille",
    "sextant",
    "blocks",
    "shade",
    "dense",
    "runes",
    "devanagari",
    "mantra",
    "custom",
)

# Edge glyph order is fixed: vertical, forward slash, backslash, horizontal.
EDGE_CHARS = ("|", "/", "\\", "-")

# Sextant uses seven canonical 2x3 density steps, not every permutation: the
# smoother ramp is what the "soft" preset needs. Four line edges follow.
SEXTANT_RAMP = 7
SEXTANT_SUPERSAMPLE = 4

# Ordered light-to-dark fonts ramps.  A leading space is an intentional blank
# cell; spaces elsewhere are not used.
_RAMPS = {
    "blocks": " █",
    "shade": " ░▒▓█",
    "dense": (
        " .'`^\",:;Il!i~+_?][}{1)(tfjrxnuvczXYUJCLQ0OZmwqpdbkhao*#MW&8%B@$"
    ),
    "runes": " ᚠᚢᚦᚨᚱᚲᚷᚹᚺᚾᛁᛃᛇᛈᛉᛊᛏᛒᛖᛗᛚᛜᛞᛟ",
    "devanagari": " अआइईउऊऋएऐओऔकखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसह",
}

#: "जय माँ आद्या" drawn once in Noto Sans Devanagari and sliced into cells, so it
#: reads across each row.  Pillow on Windows cannot join letters: drawn from a
#: font here, द्या would fall apart into द् and या.
MANTRA_STRIP = Path(__file__).resolve().parent / "glyphs" / "salutation.png"
MANTRA_CELLS = 6

#: The studio's monospace font has no glyphs for these scripts.
SCRIPT_FONTS = {
    "devanagari": ("Nirmala.ttc", "Nirmala.ttf", "NotoSansDevanagari-Regular.ttf",
                   "Kohinoor.ttc", "mangal.ttf"),
    "runes": ("seguihis.ttf", "seguisym.ttf", "NotoSansRunic-Regular.ttf",
              "DejaVuSans.ttf"),
}

#: Alphabets have no natural dark-to-light order; sort them by drawn ink.
_SORT_BY_INK = {"runes", "devanagari"}

_MAX_CELL = 8192


@dataclass(frozen=True)
class GlyphPack:
    """An immutable glyph atlas plus the metadata a renderer needs.

    ``chars`` holds the Unicode characters for font-drawn packs (ramp first,
    then the four edge glyphs).  Procedural packs such as ``sextant`` carry an
    empty tuple because their tiles have no font characters.
    """

    name: str
    atlas: np.ndarray
    ramp_count: int
    edge_start: int
    chars: tuple[str, ...]
    fallback: str | None
    warning: str


def _cell(value, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, numbers.Integral):
        raise StudioError(f"{label} must be an integer pixel count")
    result = int(value)
    if not 1 <= result <= _MAX_CELL:
        raise StudioError(f"{label} must be in 1..{_MAX_CELL}")
    return result


def _resolve_font(font):
    if font is None:
        return ImageFont.load_default()
    if not hasattr(font, "getmask"):
        raise StudioError("font must be a Pillow ImageFont")
    return font


def _font_coverage(font) -> frozenset[int] | None:
    """Return the font's Unicode cmap keys when fontTools can read it.

    Pillow exposes no glyph lookup, so an unsupported character can render as a
    ``.notdef`` box with ink rather than as a blank cell.  fontTools is optional:
    without it validation falls back to the required nonzero-ink check.
    """
    path = getattr(font, "path", None)
    if path is None:
        return None
    try:
        from fontTools.ttLib import TTFont
    except Exception:
        return None

    face = None
    try:
        if isinstance(path, (str, bytes, os.PathLike)):
            face = TTFont(
                os.fspath(path), fontNumber=getattr(font, "index", 0) or 0, lazy=True
            )
        elif hasattr(path, "getvalue"):
            face = TTFont(io.BytesIO(path.getvalue()), fontNumber=0, lazy=True)
        else:
            return None
        cmap = face.getBestCmap()
    except Exception:
        return None
    finally:
        if face is not None:
            try:
                face.close()
            except Exception:
                pass
    if not cmap:
        return None
    return frozenset(cmap)


def script_font(name, cell_width, cell_height, default):
    """Return a font that covers ``name``'s script, sized to fill one cell."""
    names = SCRIPT_FONTS.get(name)
    if names is None:
        return default
    size = max(6, round(min(cell_width * 1.12, cell_height * 0.95)))
    return load_font(names, size)


def _readonly(array: np.ndarray) -> np.ndarray:
    array.setflags(write=False)
    return array


def _render_text(font, char: str, cell_width: int, cell_height: int) -> np.ndarray:
    image = Image.new("L", (cell_width, cell_height), 0)
    if char == "█":
        ImageDraw.Draw(image).rectangle(
            (0, 0, cell_width - 1, cell_height - 1), fill=255
        )
    elif char != " ":
        ImageDraw.Draw(image).text(
            (cell_width / 2.0, cell_height / 2.0),
            char,
            font=font,
            fill=255,
            anchor="mm",
        )
    return np.asarray(image, dtype=np.float32) / 255.0


def _sextant_masks() -> tuple[int, ...]:
    """Seven canonical 2x3 masks, filled top-left to bottom-right."""
    masks = [0]
    mask = 0
    for bit in range(6):
        mask |= 1 << bit
        masks.append(mask)
    return tuple(masks)


def _sextant_tile(mask: int, cell_width: int, cell_height: int) -> np.ndarray:
    scale = SEXTANT_SUPERSAMPLE
    image = Image.new("L", (cell_width * scale, cell_height * scale), 0)
    draw = ImageDraw.Draw(image)
    for row in range(3):
        for column in range(2):
            if not mask & (1 << (row * 2 + column)):
                continue
            left = column * cell_width * scale // 2
            right = (column + 1) * cell_width * scale // 2
            top = row * cell_height * scale // 3
            bottom = (row + 1) * cell_height * scale // 3
            draw.rectangle((left, top, right - 1, bottom - 1), fill=255)
    image = image.resize((cell_width, cell_height), Image.Resampling.BOX)
    return np.asarray(image, dtype=np.float32) / 255.0


def _sextant_edge(char: str, cell_width: int, cell_height: int) -> np.ndarray:
    scale = SEXTANT_SUPERSAMPLE
    width = max(1, int(round(scale * 0.75)))
    image = Image.new("L", (cell_width * scale, cell_height * scale), 0)
    draw = ImageDraw.Draw(image)
    x0, x1 = 0.5 * scale, (cell_width - 0.5) * scale
    y0, y1 = 0.5 * scale, (cell_height - 0.5) * scale
    middle_x, middle_y = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    if char == "|":
        start, end = (middle_x, y0), (middle_x, y1)
    elif char == "-":
        start, end = (x0, middle_y), (x1, middle_y)
    elif char == "/":
        start, end = (x0, y1), (x1, y0)
    elif char == "\\":
        start, end = (x0, y0), (x1, y1)
    else:  # pragma: no cover - EDGE_CHARS is fixed
        raise StudioError(f"unknown sextant edge {char!r}")
    draw.line((start, end), fill=255, width=width)
    image = image.resize((cell_width, cell_height), Image.Resampling.BOX)
    return np.asarray(image, dtype=np.float32) / 255.0


def _build_sextant(*, cell_width: int, cell_height: int) -> GlyphPack:
    masks = _sextant_masks()
    atlas = np.empty(
        (SEXTANT_RAMP + len(EDGE_CHARS), cell_height, cell_width), dtype=np.float32
    )
    for index, mask in enumerate(masks):
        atlas[index] = _sextant_tile(mask, cell_width, cell_height)
    for offset, char in enumerate(EDGE_CHARS):
        atlas[SEXTANT_RAMP + offset] = _sextant_edge(char, cell_width, cell_height)
    return GlyphPack(
        name="sextant",
        atlas=_readonly(atlas),
        ramp_count=SEXTANT_RAMP,
        edge_start=SEXTANT_RAMP,
        chars=(),
        fallback=None,
        warning="",
    )


def _parse_custom_glyphs(text: str) -> tuple[str, ...]:
    lines = [line.rstrip("\r") for line in text.splitlines() if line.strip()]
    if not lines:
        raise StudioError("custom glyph file is empty or whitespace-only")

    if len(lines) == 1:
        line = lines[0]
        tokens = line.split()
        if len(tokens) >= 2 and all(len(token) == 1 for token in tokens):
            glyphs = list(tokens)
        else:
            # A single line is a character ramp; a leading space is a blank cell.
            glyphs = list(line)
    else:
        glyphs = []
        for line in lines:
            tokens = line.split()
            for token in tokens:
                if len(token) != 1:
                    raise StudioError(
                        f"custom glyph {token!r} must be a single character"
                    )
                glyphs.append(token)

    if not glyphs:
        raise StudioError("custom glyph file is empty or whitespace-only")
    if all(glyph.isspace() for glyph in glyphs):
        raise StudioError("custom glyph list contains only whitespace")

    seen: set[str] = set()
    for glyph in glyphs:
        if glyph in seen:
            raise StudioError(f"duplicate custom glyph {glyph!r}")
        seen.add(glyph)
    return tuple(glyphs)


def _read_custom(custom_path) -> tuple[str, ...]:
    if custom_path is None:
        raise StudioError("the 'custom' glyph set requires custom_path")
    try:
        raw = Path(custom_path).read_bytes()
    except (OSError, TypeError, ValueError) as exc:
        raise StudioError(f"could not read custom glyph file {custom_path!s}") from exc
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise StudioError(
            f"custom glyph file {custom_path!s} must be UTF-8 text"
        ) from exc
    return _parse_custom_glyphs(text)


def _font_pack(
    name: str,
    glyphs: tuple[str, ...],
    *,
    font,
    cell_width: int,
    cell_height: int,
    custom: bool,
) -> GlyphPack:
    ramp_count = len(glyphs)
    atlas = np.empty((ramp_count + len(EDGE_CHARS), cell_height, cell_width), dtype=np.float32)
    missing: list[str] = []
    coverage = _font_coverage(font)
    # Without fontTools a missing character still draws ink: the font's
    # "no glyph" box.  U+FFFF is never assigned, so it always draws that box.
    notdef = _render_text(font, "\uffff", cell_width, cell_height)

    def renders(char: str, tile: np.ndarray) -> bool:
        if char == " ":
            return True
        if coverage is not None and any(ord(part) not in coverage for part in char):
            return False
        return bool(np.any(tile)) and not (
            char != "█" and np.any(notdef) and np.array_equal(tile, notdef))

    for index, char in enumerate(glyphs):
        tile = _render_text(font, char, cell_width, cell_height)
        if not renders(char, tile):
            if custom:
                raise StudioError(
                    f"custom glyph {char!r} (U+{ord(char):04X}) does not render "
                    "with the supplied font"
                )
            missing.append(char)
        atlas[index] = tile

    if name in _SORT_BY_INK:
        order = np.argsort(atlas[:ramp_count].mean(axis=(1, 2)), kind="stable")
        atlas[:ramp_count] = atlas[order]
        glyphs = tuple(glyphs[index] for index in order)

    for offset, char in enumerate(EDGE_CHARS):
        tile = _render_text(font, char, cell_width, cell_height)
        if not renders(char, tile):
            missing.append(char)
        atlas[ramp_count + offset] = tile

    if custom or not missing:
        fallback = None
        warning = ""
    else:
        first = ", ".join(repr(char) for char in missing[:4])
        if len(missing) > 4:
            first += ", ..."
        fallback = "braille"
        warning = (
            f"{name} is missing {len(missing)} glyph(s) in the supplied font "
            f"({first}); braille is the safe fallback"
        )

    return GlyphPack(
        name=name,
        atlas=_readonly(atlas),
        ramp_count=ramp_count,
        edge_start=ramp_count,
        chars=tuple(glyphs) + EDGE_CHARS,
        fallback=fallback,
        warning=warning,
    )


def _build_mantra(*, cell_width: int, cell_height: int) -> GlyphPack:
    """An empty tile, the slices of the salutation, then unused edge tiles."""
    try:
        with Image.open(MANTRA_STRIP) as image:
            strip = image.convert("L").resize(
                (cell_width * MANTRA_CELLS, cell_height), Image.Resampling.LANCZOS)
    except OSError as exc:
        raise StudioError(f"could not read {MANTRA_STRIP}: {exc}") from exc
    ramp_count = MANTRA_CELLS + 1
    atlas = np.zeros((ramp_count + len(EDGE_CHARS), cell_height, cell_width), np.float32)
    atlas[1:ramp_count] = np.stack(np.split(
        np.asarray(strip, dtype=np.float32) / 255.0, MANTRA_CELLS, axis=1))
    return GlyphPack(name="mantra", atlas=_readonly(atlas), ramp_count=ramp_count,
                     edge_start=ramp_count, chars=(), fallback=None, warning="")


def build_glyph_pack(
    name,
    *,
    font,
    cell_width,
    cell_height,
    custom_path=None,
) -> GlyphPack:
    """Build the atlas for a named glyph set.

    ``braille`` is rejected because the existing braille engine owns that path.
    Font-drawn sets keep their ramp order and append ``EDGE_CHARS``; ``custom``
    reads a UTF-8 file (BOM ignored) containing either one character ramp line
    or single-character tokens separated by whitespace.
    """
    if not isinstance(name, str) or name not in GLYPH_SETS:
        raise StudioError(
            f"unknown glyph set {name!r}; choose from {', '.join(GLYPH_SETS)}"
        )
    if name == "braille":
        raise StudioError(
            "braille glyphs are built by the existing braille path "
            "(ascii_reel.build_braille_atlas); build_glyph_pack does not draw braille"
        )
    if name != "custom" and custom_path is not None:
        raise StudioError("custom_path is only valid for the 'custom' glyph set")

    cell_width = _cell(cell_width, "cell_width")
    cell_height = _cell(cell_height, "cell_height")

    if name == "sextant":
        return _build_sextant(cell_width=cell_width, cell_height=cell_height)

    if name == "mantra":
        return _build_mantra(cell_width=cell_width, cell_height=cell_height)

    if name == "custom":
        glyphs = _read_custom(custom_path)
    else:
        glyphs = tuple(_RAMPS[name])

    return _font_pack(
        name,
        glyphs,
        font=_resolve_font(font),
        cell_width=cell_width,
        cell_height=cell_height,
        custom=name == "custom",
    )
