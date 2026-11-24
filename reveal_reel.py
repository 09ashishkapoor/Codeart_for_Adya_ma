#!/usr/bin/env python3
"""
Reveal reel generator -- picture drawn in line, then filled with colour.

Image -> contour line art -> animated reel:
    1. ink   the contours are plotted as pale strokes, spreading out from the face
    2. fill  colour floods through the drawing from the face outward
    3. light a slow band of light crosses the finished picture

Output: 1080x1920 H.264, 30 fps, ready for a reel.

    python reveal_reel.py portrait.jpg
    python reveal_reel.py portrait.jpg --seconds 18 --margin 0.10 --preview out/preview_line

Only numpy + OpenCV + Pillow + ffmpeg (+ rembg for --bg auto) are required.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

# ----------------------------------------------------------------------------
# Canvas
# ----------------------------------------------------------------------------
W, H = 1080, 1920
FPS = 30
SS = 2                                    # strokes are plotted oversampled

# palette the ink takes once colour arrives: gold -> mint -> teal -> blue
STOPS = [(255, 214, 150), (176, 232, 206), (110, 186, 240), (120, 140, 245)]
STOPS = np.array(STOPS, np.float32) / 255.0

IVORY = np.array([1.00, 0.95, 0.86], np.float32)

SERIF_SIZE = 47
FONT_DIR = Path("C:/Windows/Fonts")


def pick_font(names, size):
    for name in names:
        p = FONT_DIR / name
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default(size)


SERIF = pick_font(["georgiai.ttf", "cambriai.ttf", "timesi.ttf", "constania.ttf"], SERIF_SIZE)

# ----------------------------------------------------------------------------
# Timeline
# ----------------------------------------------------------------------------
TRACE_START, TRACE_DUR = 0.35, 2.50
FILL_START, FILL_DUR = 2.95, 2.05
SHIMMER_START, SHIMMER_DUR = 5.20, 1.50
QUOTE_START, QUOTE_STEP, QUOTE_FADE = 5.10, 0.28, 0.55


def smoothstep(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3.0 - 2.0 * x)


def lerp(a, b, k):
    return a + (b - a) * k


def lerp_stops(stops, k):
    k = min(max(k, 0.0), 1.0) * (len(stops) - 1)
    i = min(int(k), len(stops) - 2)
    f = k - i
    return tuple(round(float(lerp(stops[i][c], stops[i + 1][c], f)) * 255) for c in range(3))


# ----------------------------------------------------------------------------
# Source
# ----------------------------------------------------------------------------
def cut_subject(path, cache_dir):
    """RGBA cutout, cached next to the output."""
    src = Image.open(path).convert("RGB")
    if cache_dir is None:
        return src.convert("RGBA")

    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / (Path(path).stem + "_rgba.png")
    if cached.exists():
        return Image.open(cached).convert("RGBA")

    from rembg import remove
    cut = remove(src)
    cut.save(cached)
    return cut


def key_alpha(rgb):
    """Subject mask for photos that already sit on black."""
    lum = np.asarray(rgb.convert("L"), np.float32) / 255.0
    a = (lum > 0.035).astype(np.uint8)
    a = cv2.morphologyEx(a, cv2.MORPH_CLOSE, np.ones((17, 17), np.uint8))
    a = cv2.GaussianBlur(a.astype(np.float32), (0, 0), 3.0)
    return Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8))


def fit_contain(rgba, margin):
    scale = min(W * (1 - margin) / rgba.width, H * (1 - margin) / rgba.height)
    nw, nh = max(1, round(rgba.width * scale)), max(1, round(rgba.height * scale))
    rgba = rgba.resize((nw, nh), Image.LANCZOS)
    off = ((W - nw) // 2, (H - nh) // 2)
    canvas = Image.new("RGB", (W, H), (0, 0, 0))
    canvas.paste(rgba, off, rgba)
    mask = Image.new("L", (W, H), 0)
    mask.paste(rgba.getchannel("A"), off)
    return canvas, mask


# ----------------------------------------------------------------------------
# Line art
# ----------------------------------------------------------------------------
def line_art(rgb, mask, levels=5):
    """Contour strokes over a smoothed, contrast-lifted greyscale."""
    gray = np.asarray(rgb.convert("L"), np.float32) / 255.0
    sil_u8 = (np.asarray(mask, np.float32) / 255.0 > 0.5).astype(np.uint8)
    sil = sil_u8.astype(np.float32)

    clean = cv2.medianBlur((gray * 255).astype(np.uint8), 3)
    smooth = cv2.bilateralFilter(clean, 9, 55, 9)
    smooth = cv2.GaussianBlur(smooth.astype(np.float32) / 255.0, (0, 0), 2.8)
    lift = cv2.createCLAHE(2.0, (8, 8)).apply(
        np.clip(smooth * 255, 0, 255).astype(np.uint8)).astype(np.float32) / 255.0

    # fine hatch that arrives with the colour, like shading on the drawing
    shade = np.abs(cv2.GaussianBlur(lift, (0, 0), 0.9) - cv2.GaussianBlur(lift, (0, 0), 2.0))
    shade = np.clip(shade * 16.0, 0, 1) * sil

    groups = []                                  # list of contours per tonal level

    cnts, _ = cv2.findContours(sil_u8 * 255, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    groups.append([c.reshape(-1, 2).astype(np.float32) for c in cnts if len(c) > 2])

    for k in range(1, levels):
        band = (((lift >= k / levels) & (sil_u8 > 0)) * 255).astype(np.uint8)
        band = cv2.morphologyEx(band, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        cnts, _ = cv2.findContours(band, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        keep = [c.reshape(-1, 2).astype(np.float32)
                for c in cnts if cv2.arcLength(c, True) > 40]
        if keep:
            groups.append(keep)

    # each contour is one pen stroke; weight the outer edge of the drawing
    strokes = []
    for gi, group in enumerate(groups):
        weight = 1.0 if gi == 0 else 0.85
        for pts in group:
            if len(pts) < 2:
                continue
            seg = np.diff(pts, axis=0)
            strokes.append((pts, float(np.hypot(seg[:, 0], seg[:, 1]).sum()) + 1.0, weight))
    return strokes, sil, shade


def rasterize(strokes, width_scale=1.0):
    """Pale ink line layer from the stroke list (drawn the normal, fast way)."""
    canvas = np.zeros((H, W), np.uint8)
    for pts, _, weight in strokes:
        poly = np.round(pts).astype(np.int32).reshape(-1, 1, 2)
        cv2.polylines(canvas, [poly], False, 255, 1, lineType=cv2.LINE_AA)
    line = canvas.astype(np.float32) / 255.0
    return cv2.GaussianBlur(line, (0, 0), 0.7)


# ----------------------------------------------------------------------------
# Palette
# ----------------------------------------------------------------------------
COLOR = None
RADIAL = None
PIX_X = None
PIX_Y = None


def build_palette(focus):
    global COLOR, RADIAL, PIX_X, PIX_Y
    PIX_X = np.arange(W, dtype=np.float32)[None, :]
    PIX_Y = np.arange(H, dtype=np.float32)[:, None]

    yy = np.linspace(0, 1, H, dtype=np.float32)[:, None]
    xx = np.linspace(0, 1, W, dtype=np.float32)[None, :]
    grad = np.clip(yy * 1.08 - 0.06 + (xx - 0.5) * 0.10, 0, 1)

    k = grad * (len(STOPS) - 1)
    i = np.clip(k.astype(int), 0, len(STOPS) - 2)
    f = (k - i)[..., None]
    COLOR = (STOPS[i] * (1 - f) + STOPS[i + 1] * f) * 255.0

    fx, fy = focus
    RADIAL = np.sqrt(((PIX_X - fx * W) / (W * 0.55)) ** 2 +
                     ((PIX_Y - fy * H) / (H * 0.55)) ** 2)


# ----------------------------------------------------------------------------
# The pen
# ----------------------------------------------------------------------------
class Pen:
    """Plots strokes in order, keeping what it already drew."""

    def __init__(self, strokes, focus):
        fx, fy = focus[0] * W, focus[1] * H
        ordered = []
        for pts, length, weight in strokes:
            c = pts.mean(axis=0)
            d = float(np.hypot(c[0] - fx, c[1] - fy))
            ordered.append((d, pts, length, weight))
        ordered.sort(key=lambda s: s[0])

        total = sum(s[2] for s in ordered) or 1.0
        self.strokes, acc = [], 0.0
        for d, pts, length, weight in ordered:
            t0 = TRACE_START + TRACE_DUR * acc / total
            acc += length
            self.strokes.append((pts, length, weight, t0,
                                 TRACE_START + TRACE_DUR * acc / total))

        self.img = Image.new("L", (W * SS, H * SS), 0)
        self.draw = ImageDraw.Draw(self.img)
        self.done = 0

    def _pts(self, pts):
        return [(float(x) * SS, float(y) * SS) for x, y in pts]

    def layer(self, t):
        while self.done < len(self.strokes):
            pts, length, weight, t0, t1 = self.strokes[self.done]
            if t < t1:
                break
            self.draw.line(self._pts(pts), fill=255, width=3 if weight > 0.9 else 2)
            self.done += 1

        frame = self.img.copy()
        tip = None
        if self.done < len(self.strokes):
            pts, length, weight, t0, t1 = self.strokes[self.done]
            if t > t0:
                frac = min(1.0, (t - t0) / max(1e-6, t1 - t0))
                part, tip = self._partial(pts, length, frac)
                if len(part) > 1:
                    ImageDraw.Draw(frame).line(self._pts(part), fill=255, width=2)

        small = frame.resize((W, H), Image.LANCZOS)
        return np.asarray(small, np.float32) / 255.0, tip

    @staticmethod
    def _partial(pts, length, frac):
        target = length * frac
        out = [pts[0]]
        walked = 0.0
        for a, b in zip(pts[:-1], pts[1:]):
            seg = float(np.hypot(*(b - a)))
            if walked + seg >= target:
                f = 0.0 if seg <= 1e-6 else (target - walked) / seg
                out.append(a + (b - a) * f)
                return out, out[-1]
            walked += seg
            out.append(b)
        return out, out[-1]


# ----------------------------------------------------------------------------
# Static layers
# ----------------------------------------------------------------------------
VIGNETTE = None
NOISE = None


def build_static():
    global VIGNETTE, NOISE
    gx = (np.arange(W, dtype=np.float32) - W / 2) / (W / 2)
    gy = (np.arange(H, dtype=np.float32) - H / 2) / (H / 2)
    r = np.sqrt(gx[None, :] ** 2 + gy[:, None] ** 2)

    # the picture sinks into the black at the bottom, so a cropped subject
    # never shows a straight cut edge
    y = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None]
    sink = np.clip((0.94 - y) / 0.24, 0, 1)
    sink = 0.10 + 0.90 * (sink * sink * (3 - 2 * sink))

    VIGNETTE = (np.clip(1.03 - 0.30 * r ** 2, 0.42, 1.0)[..., None] * sink[..., None]).astype(np.float32)

    rng = np.random.default_rng(7)
    NOISE = [(rng.standard_normal((H, W), dtype=np.float32) * 1.5).astype(np.int8)
             for _ in range(8)]


# ----------------------------------------------------------------------------
# Quote (optional, off by default)
# ----------------------------------------------------------------------------
def render_quote(t, lines):
    words = [w for line in lines for w in line.split()]
    total = max(1, len(words))
    layer = Image.new("RGBA", (W, 360), (0, 0, 0, 0))
    idx = 0
    for li, line in enumerate(lines):
        ws = line.split()
        space = SERIF.getlength(" ") * 0.9
        widths = [SERIF.getlength(w) for w in ws]
        tw = sum(widths) + space * max(0, len(ws) - 1)
        x = (W - tw) / 2.0
        y = 118 + li * int(SERIF_SIZE * 1.30)
        for w, wd in zip(ws, widths):
            a = smoothstep((t - (QUOTE_START + idx * QUOTE_STEP)) / QUOTE_FADE)
            if a > 0.01:
                col = lerp_stops([tuple(c * 255 for c in s) for s in STOPS], idx / max(1, total - 1))
                tmp = Image.new("RGBA", (int(wd) + 14, int(SERIF_SIZE * 1.9)), (0, 0, 0, 0))
                ImageDraw.Draw(tmp).text((7, 2), w, font=SERIF, fill=col + (int(255 * a),))
                layer.alpha_composite(tmp, (int(x) - 7, int(y - 2 + (1 - a) * 14)))
            x += wd + space
            idx += 1
    return layer


def composite_quote(canvas, layer):
    glow = layer.filter(ImageFilter.GaussianBlur(10))
    glow.putalpha(glow.getchannel("A").point(lambda v: int(v * 0.55)))
    for src, additive in ((glow, True), (layer, False)):
        a = np.asarray(src, np.float32)
        rgb, alpha = a[..., :3], a[..., 3:4] / 255.0
        region = canvas[:src.height]
        if additive:
            region += rgb * alpha * 0.65
        else:
            region *= 1.0 - alpha
            region += rgb * alpha


# ----------------------------------------------------------------------------
# One frame
# ----------------------------------------------------------------------------
def render_frame(i, ctx):
    t = i / FPS
    # the timeline is authored for 7 s; stretch it to whatever was asked for
    tt = t * (7.0 / max(1e-3, ctx["seconds"]))

    drawn, tip = ctx["pen"].layer(tt)
    fade_in = smoothstep(t / 0.55)

    # the drawing as it is before colour: pale ink on black
    ink = drawn[..., None] * IVORY * 0.92 * 255.0
    glow = ctx["line_glow"][..., None] * drawn[..., None] * IVORY * 255.0

    canvas = (ink * 0.95 + glow * 0.45) * fade_in

    # colour floods out from the face
    k = smoothstep((tt - FILL_START) / FILL_DUR)
    front = k * 1.55
    fill = np.clip((front - RADIAL * 1.05) / 0.22, 0.0, 1.0)
    fill *= smoothstep((tt - FILL_START) / 0.45)

    coloured = COLOR * drawn[..., None] * 1.10
    canvas = canvas * (1.0 - fill[..., None]) + coloured * fill[..., None]
    canvas += (ctx["line_glow"] * fill)[..., None] * COLOR * 0.62
    canvas += (ctx["wide_glow"] * fill)[..., None] * COLOR * 0.16
    canvas += (ctx["shade"] * fill * 0.36)[..., None] * COLOR
    canvas += (ctx["halo"] * fill * 0.10)[..., None] * COLOR

    # the silhouette holds a dark wash of colour so the lines sit in something
    canvas += (ctx["sil"] * fill * 0.12)[..., None] * COLOR

    # rim of the rising colour, and a pen tip while drawing
    rim = np.exp(-((RADIAL * 1.05 - front) / 0.05) ** 2) * (1.0 - k) * (tt > FILL_START)
    canvas += (rim * 52.0)[..., None] * np.array([1.0, 0.90, 0.72], np.float32)
    if tip is not None:
        x, y = tip
        r = np.sqrt((PIX_X - x) ** 2 + (PIX_Y - y) ** 2)
        canvas += (np.exp(-(r / 6.0) ** 2) * 210.0)[..., None] * IVORY
        canvas += (np.exp(-(r / 40.0) ** 2) * 34.0)[..., None] * np.array([1.0, 0.78, 0.48], np.float32)

    # the figure breathes a little light at the face
    fx, fy = ctx["focus"]
    face = np.exp(-(((PIX_X - fx * W) / (W * 0.16)) ** 2 +
                    ((PIX_Y - fy * H) / (H * 0.12)) ** 2))
    beat = (0.5 + 0.5 * np.cos(2 * np.pi * 6.0 * t / max(1e-3, ctx["seconds"]))) ** 3
    alive = smoothstep((tt - FILL_START) / 1.8)
    canvas += (face * fill)[..., None] * (alive * (6.0 + 26.0 * beat)) * np.array([1.0, 0.86, 0.66], np.float32)

    # slow band of light across the finished picture
    ks = (tt - SHIMMER_START) / SHIMMER_DUR
    if 0.0 < ks < 1.0:
        s = PIX_X / W * 0.72 + PIX_Y / H * 0.28
        band = np.exp(-((s - (-0.15 + ks * 1.35)) ** 2) / 0.0045)
        canvas += (band * np.sin(np.pi * ks) * 40.0)[..., None] * np.array([0.92, 0.96, 1.0], np.float32)

    canvas *= VIGNETTE

    if ctx["quote"]:
        composite_quote(canvas, render_quote(tt, ctx["quote"]))

    canvas += NOISE[i % len(NOISE)][..., None]
    return np.clip(canvas, 0, 255).astype(np.uint8)


# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("-o", "--out", default="out/reveal_reel.mp4")
    ap.add_argument("--seconds", type=float, default=7.0)
    ap.add_argument("--frames", type=int, default=0, help="0 = full length")
    ap.add_argument("--preview", default="", help="write PNG previews here")
    ap.add_argument("--bg", choices=["auto", "key"], default="auto")
    ap.add_argument("--margin", type=float, default=0.12, help="black air around the subject")
    ap.add_argument("--levels", type=int, default=5, help="tonal contour levels")
    ap.add_argument("--focus", default="0.5,0.40", help="where the reveal starts fx,fy")
    ap.add_argument("--quote", default="", help="optional line, '|' splits lines")
    ap.add_argument("--crf", type=int, default=18)
    args = ap.parse_args()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    focus = tuple(float(v) for v in args.focus.split(","))

    if args.bg == "auto":
        rgba = cut_subject(args.image, out.parent / "cut_cache")
    else:
        base = Image.open(args.image).convert("RGB")
        rgba = base.convert("RGBA")
        rgba.putalpha(key_alpha(base))
    rgb, mask = fit_contain(rgba, args.margin)

    strokes, sil, shade = line_art(rgb, mask, args.levels)
    line = rasterize(strokes)
    line_glow = cv2.GaussianBlur(line, (0, 0), 6)
    wide_glow = cv2.GaussianBlur(line, (0, 0), 22)

    build_palette(focus)
    build_static()

    print(f"  {len(strokes)} strokes, {sum(s[1] for s in strokes):,.0f} px of ink")

    ctx = {
        "pen": Pen(strokes, focus),
        "line_glow": line_glow,
        "wide_glow": wide_glow,
        "shade": cv2.GaussianBlur(shade, (0, 0), 0.6),
        "halo": cv2.GaussianBlur(sil, (0, 0), 55),
        "sil": cv2.GaussianBlur(sil, (0, 0), 3),
        "focus": focus,
        "seconds": args.seconds,
        "quote": [s.strip() for s in args.quote.split("|") if s.strip()],
    }

    n = args.frames or int(args.seconds * FPS)
    if args.preview:
        Path(args.preview).mkdir(parents=True, exist_ok=True)

    out.with_suffix(".json").write_text(json.dumps({
        "engine": "reveal_reel.py",
        "style": "line_reveal",
        "image": str(Path(args.image).resolve()),
        "size": [W, H],
        "fps": FPS,
        "seconds": round(n / FPS, 3),
        "frames": n,
        "bg": args.bg,
        "margin": args.margin,
        "levels": args.levels,
        "focus": list(focus),
        "strokes": len(strokes),
        "ink_px": round(sum(s[1] for s in strokes)),
        "seed": 11,
        "crf": args.crf,
    }, indent=2), encoding="utf-8")

    cmd = [
        "ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        "-an", "-c:v", "libx264", "-preset", "fast", "-crf", str(args.crf),
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    marks = {int(n * f) for f in (0.05, 0.15, 0.28, 0.40, 0.48, 0.56, 0.66, 0.78, 0.90, 0.99)}
    for i in range(n):
        fr = render_frame(i, ctx)
        proc.stdin.write(fr.tobytes())
        if args.preview and i in marks:
            Image.fromarray(fr).save(Path(args.preview) / f"frame_{i:04d}.png")
        if i % 10 == 0:
            print(f"  frame {i}/{n}", flush=True)
    proc.stdin.close()
    proc.wait()
    print("wrote", out)


if __name__ == "__main__":
    sys.exit(main())
