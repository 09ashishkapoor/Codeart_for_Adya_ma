"""Draw text whose letters join or reorder, such as Devanagari and Bengali.

Pillow's Windows build has no text shaping, so it draws these scripts one code
point at a time: conjuncts fall apart and vowel signs land on the wrong side.
Qt ships with the studio and shapes them correctly, so complex text is drawn by
Qt and everything else still goes through Pillow, pixel for pixel as before.
"""

from __future__ import annotations

import functools
import math
import os
import threading
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from studio_common import load_font

#: Devanagari-capable candidates, best first.  ``load_font`` also accepts
#: stems, so ``Nirmala.ttc`` matches ``Nirmala.ttf``.
DEVANAGARI_FONT_NAMES = (
    "NotoSansDevanagari-Regular.ttf",
    "NotoSansDevanagari.ttf",
    "Nirmala.ttf",
    "mangal.ttf",
    "DejaVuSans.ttf",
)

_LOCK = threading.RLock()
_app = None  # keeps the QGuiApplication this module created alive


def is_complex(text) -> bool:
    """True when ``text`` needs shaping: Indic, Arabic, Hebrew, Thai, Tibetan."""
    return any(0x0590 <= ord(char) <= 0x0FFF or 0xA8E0 <= ord(char) <= 0xA8FF
               for char in str(text))


def _file(font) -> str:
    path = getattr(font, "path", None)
    if isinstance(path, bytes):
        path = os.fsdecode(path)
    return path if isinstance(path, str) else ""


@functools.lru_cache(maxsize=16)
def _complex_font(size):
    return load_font(DEVANAGARI_FONT_NAMES, size)


def font_for(font, text):
    """Return ``font``, or an Indic face of the same size when ``text`` needs one."""
    if not is_complex(text):
        return font
    stems = {Path(name).stem.casefold() for name in DEVANAGARI_FONT_NAMES}
    if Path(_file(font)).stem.casefold() in stems:
        return font
    return _complex_font(max(1, int(round(float(getattr(font, "size", 32))))))


@functools.lru_cache(maxsize=16)
def _qt_family(path) -> str:
    from PySide6.QtGui import QFontDatabase

    families = QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(path))
    return families[0] if families else ""


def _start_qt() -> bool:
    """Make sure Qt can draw text; no window or display is needed."""
    global _app
    try:
        from PySide6.QtGui import QGuiApplication
    except ImportError:
        return False
    if QGuiApplication.instance() is None:
        _app = QGuiApplication(["textshape", "-platform", "offscreen"])
    return True


def prepare(*texts) -> None:
    """Start Qt now when any text needs it; do this before using worker threads."""
    if any(is_complex(text) for text in texts):
        with _LOCK:
            _start_qt()


@functools.lru_cache(maxsize=64)
def _shape(text, path, size):
    """Return ``(mask, left, baseline, advance)``, or None when Qt is missing.

    ``left`` and ``baseline`` locate the pen origin inside the mask.
    """
    with _LOCK:
        if not _start_qt():
            return None
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QFont, QFontMetricsF, QImage, QPainter

        font = QFont()
        family = _qt_family(path) if path else ""
        if family:
            font.setFamily(family)
        font.setPixelSize(size)
        font.setHintingPreference(QFont.PreferNoHinting)
        metrics = QFontMetricsF(font)
        advance = metrics.horizontalAdvance(text)
        pad = max(4, size // 2)  # marks may overhang the advance box
        baseline = pad + int(math.ceil(metrics.ascent()))
        width = int(math.ceil(advance)) + 2 * pad
        height = baseline + int(math.ceil(metrics.descent())) + pad
        image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.setFont(font)
        painter.setPen(Qt.white)
        painter.drawText(QPointF(pad, baseline), text)
        painter.end()
        image = image.convertToFormat(QImage.Format_Alpha8)
        pixels = np.frombuffer(image.constBits(), np.uint8).reshape(
            height, image.bytesPerLine())[:, :width]
        return Image.fromarray(pixels.copy()), pad, baseline, float(advance)


def _shaped(text, font):
    if not is_complex(text):
        return None
    return _shape(text, _file(font), max(1, int(round(float(getattr(font, "size", 32))))))


def text_width(font, text) -> float:
    """Advance width of ``text`` as :func:`draw_text` will draw it."""
    shaped = _shaped(text, font)
    if shaped is not None:
        return shaped[3]
    try:
        return float(font.getlength(text))
    except (AttributeError, OSError, TypeError, ValueError):
        try:
            return float(font.getbbox(text)[2])
        except (AttributeError, OSError, TypeError, ValueError):
            return float(len(text) * 8)


def draw_text(image, position, text, font, fill) -> None:
    """Draw ``text`` on an RGBA ``image`` with its ascender line at ``position``."""
    shaped = _shaped(text, font)
    if shaped is None:
        ImageDraw.Draw(image).text(position, text, font=font, fill=fill, anchor="la")
        return
    mask, left, baseline, _ = shaped
    x = int(round(position[0])) - left
    y = int(round(position[1])) + font.getmetrics()[0] - baseline
    alpha = fill[3] if len(fill) > 3 else 255
    ink = Image.new("RGBA", mask.size, tuple(fill[:3]) + (0,))
    ink.putalpha(mask.point(lambda value: value * alpha // 255))
    # alpha_composite rejects negative destinations, so crop the overhang.
    ink = ink.crop((max(0, -x), max(0, -y), *mask.size))
    image.alpha_composite(ink, (max(0, x), max(0, y)))


__all__ = ["DEVANAGARI_FONT_NAMES", "draw_text", "font_for", "is_complex", "prepare",
           "text_width"]
