#!/usr/bin/env python3
"""
ASCII devotion reel generator (original implementation).

Image -> animated ASCII artwork -> vertical H.264 mp4 for Instagram reels.

Design goals:
  * black-background imagery (a cutout) is keyed by luminance
  * brightness -> glyph density, strong edges -> directional glyphs
  * slow breathing camera, aura pulse, drifting light, rising embers
  * seamless loop, 1080x1920, 30 fps

Only numpy + Pillow + ffmpeg are required.
"""

import argparse
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter, ImageFont

# ----------------------------------------------------------------------------
# Canvas / grid
# ----------------------------------------------------------------------------
W, H = 1080, 1920          # output size
CW, CH = 7, 12             # one glyph cell in pixels
COLS, ROWS = W // CW, H // CH
GW, GH = COLS * CW, ROWS * CH

FPS = 30
DUR = 10.0                 # seconds per loop

# own brightness ramp, dark -> dense
RAMP = " .'`:;~=+*#%@"
EDGE = "|/\\-_"            # directional glyphs
CHARSET = RAMP + EDGE
RAMP_N = len(RAMP)

FONT_PATH = "C:/Windows/Fonts/consola.ttf"


# ----------------------------------------------------------------------------
# Glyph atlas
# ----------------------------------------------------------------------------
def build_atlas():
    font = ImageFont.truetype(FONT_PATH, CH)
    atlas = []
    for ch in CHARSET:
        img = Image.new("L", (CW, CH), 0)
        if ch != " ":
            from PIL import ImageDraw
            d = ImageDraw.Draw(img)
            d.text((CW / 2, CH / 2), ch, font=font, fill=255, anchor="mm")
        atlas.append(np.asarray(img, dtype=np.float32) / 255.0)
    return np.stack(atlas)          # (n, CH, CW)


# ----------------------------------------------------------------------------
# Load and fit image
# ----------------------------------------------------------------------------
def fit_image(path):
    im = Image.open(path).convert("RGB")
    scale = min(W / im.width, H / im.height)
    nw, nh = max(1, round(im.width * scale)), max(1, round(im.height * scale))
    im = im.resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("RGB", (W, H), (0, 0, 0))
    canvas.paste(im, ((W - nw) // 2, (H - nh) // 2))
    return canvas


def cut_background(path, cache_dir=None):
    """Subject -> black background using rembg (u2net). Cached per image."""
    im = Image.open(path).convert("RGB")
    if cache_dir:
        cache_dir = Path(cache_dir)
        cache_dir.mkdir(parents=True, exist_ok=True)
        cached = cache_dir / (Path(path).stem + "_cut.png")
        if cached.exists():
            return Image.open(cached).convert("RGB")
    from rembg import remove
    cut = remove(im)
    out = Image.new("RGB", im.size, (0, 0, 0))
    out.paste(cut, (0, 0), cut)
    if cache_dir:
        out.save(cached)
    return out


# ----------------------------------------------------------------------------
# Per-frame cell sampling
# ----------------------------------------------------------------------------
def sample_cells(src, zoom, pan_y):
    """Crop a zoomed window and area-average it to the glyph grid."""
    cw, ch = W / zoom, H / zoom
    cx, cy = W / 2, H / 2 + pan_y
    left, top = cx - cw / 2, cy - ch / 2
    left = min(max(left, 0), W - cw)
    top = min(max(top, 0), H - ch)
    box = (left, top, left + cw, top + ch)
    small = src.crop(box).resize((COLS, ROWS), Image.BOX)
    return np.asarray(small, dtype=np.float32) / 255.0     # (ROWS, COLS, 3)


def luminance(rgb):
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def sobel(lum):
    p = np.pad(lum, 1, mode="edge")
    gx = (p[:-2, 2:] + 2 * p[1:-1, 2:] + p[2:, 2:]
          - p[:-2, :-2] - 2 * p[1:-1, :-2] - p[2:, :-2])
    gy = (p[2:, :-2] + 2 * p[2:, 1:-1] + p[2:, 2:]
          - p[:-2, :-2] - 2 * p[:-2, 1:-1] - p[:-2, 2:])
    return gx, gy


def unsharp(a, k=0.5):
    """Crisp up the cell luminance so facial detail survives the grid."""
    p = np.pad(a, 1, mode="edge")
    b = (p[:-2, :-2] + p[:-2, 1:-1] + p[:-2, 2:]
         + p[1:-1, :-2] + p[1:-1, 1:-1] + p[1:-1, 2:]
         + p[2:, :-2] + p[2:, 1:-1] + p[2:, 2:]) / 9.0
    return np.clip(a + k * (a - b), 0.0, 1.0)


def edge_chars(gx, gy, magn, lum, thr=0.30, lum_min=0.05):
    """-1 = no edge, else index into CHARSET."""
    ax, ay = np.abs(gx), np.abs(gy)
    out = np.full(lum.shape, -1, dtype=np.int16)
    use = (magn > thr) & (lum > lum_min)
    base = RAMP_N
    out[use & (ax > 2 * ay)] = base + 0            #  |
    out[use & (ay > 2 * ax)] = base + 3            #  -
    diag = use & ~((ax > 2 * ay) | (ay > 2 * ax))
    out[diag & (gx * gy > 0)] = base + 1           #  /
    out[diag & (gx * gy <= 0)] = base + 2          #  \
    return out


# ----------------------------------------------------------------------------
# Effects
# ----------------------------------------------------------------------------
def make_vignette():
    yy, xx = np.mgrid[0:H, 0:W]
    nx = (xx - W / 2) / (W / 2)
    ny = (yy - H / 2) / (H / 2)
    r = np.sqrt(nx ** 2 + ny ** 2)
    return np.clip(1.05 - 0.30 * r ** 2, 0.45, 1.0)[..., None].astype(np.float32)


VIGNETTE = None
HAZE = None
NORM = (0.0, 1.0)


def make_haze():
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    nx = (xx - W / 2) / (W * 0.55)
    ny = (yy - H * 0.55) / (H * 0.60)
    return np.exp(-1.2 * (nx * nx + ny * ny))[..., None]


def bloom(img_u8, base=0.55, wide=0.35):
    p = Image.fromarray(img_u8)
    b1 = p.filter(ImageFilter.GaussianBlur(4))
    half = p.resize((W // 2, H // 2), Image.BILINEAR).filter(
        ImageFilter.GaussianBlur(10)).resize((W, H), Image.BILINEAR)
    a = np.asarray(p, np.float32)
    g1 = np.asarray(b1, np.float32)
    g2 = np.asarray(half, np.float32)
    out = 255 - (255 - a) * (255 - g1 * base) / 255
    out = 255 - (255 - out) * (255 - g2 * wide) / 255
    return out


def add_embers(frame, t, rng):
    """Rising sparks; deterministic over the loop for seamless video."""
    T = DUR
    n = 55
    layer = np.zeros((H, W), np.float32)
    for i in range(n):
        phase = rng.random()
        speed = 0.7 + 0.6 * rng.random()
        x0 = (rng.random() * 1.1 - 0.05)
        x = x0 + 0.03 * np.sin(2 * np.pi * (t / T * (1 + i % 3) + phase))
        yfrac = 1.0 - ((t / T * speed + phase) % 1.0)
        y = 1.10 - yfrac * 1.20
        px, py = int(x * W), int(y * H)
        if not (2 <= px < W - 2 and 2 <= py < H - 2):
            continue
        life = np.sin(np.pi * ((t / T * speed + phase) % 1.0))
        r = max(1, int(1.5 * life + 0.5))
        val = 0.85 * life ** 1.5
        ys, ye = max(0, py - r), min(H, py + r + 1)
        xs, xe = max(0, px - r), min(W, px + r + 1)
        layer[ys:ye, xs:xe] += val
    frame += layer[..., None] * np.array([1.0, 0.55, 0.25], np.float32) * 255 * 0.9
    return frame


# ----------------------------------------------------------------------------
# One frame
# ----------------------------------------------------------------------------
def render_frame(src, atlas, frame_idx):
    t = frame_idx / FPS
    T = DUR
    rng = np.random.default_rng(1234)

    # breathing camera, returns to start for a seamless loop
    z = 1.0 + 0.10 * (0.5 - 0.5 * np.cos(2 * np.pi * t / T))
    pan = 0.0
    rgb = sample_cells(src, z, pan)                       # (R,C,3)
    rgb = np.clip(rgb, 0, 1) ** 0.75                      # exposure lift for dark idols

    lum = luminance(rgb)
    lo, hi = NORM
    Ln = np.clip((lum - lo) / max(hi - lo, 1e-4), 0.0, 1.0)
    Ln = Ln ** 0.85                      # lift shadow detail (dark idols on black)
    Ln = unsharp(Ln, 0.75)               # crisper features at the finer grid

    gx, gy = sobel(Ln)
    mag = np.sqrt(gx * gx + gy * gy)
    mag_n = mag / (np.percentile(mag, 99) + 1e-6)
    edges = edge_chars(gx, gy, mag_n, Ln)

    # glyph index
    bright_idx = np.clip(np.round(Ln * (RAMP_N - 1)).astype(np.int16), 0, RAMP_N - 1)
    chars = np.where(edges >= 0, edges, bright_idx)
    chars[Ln < 0.045] = 0                                  # near-black -> space

    # colour grade: saturation + tone lift so dark stone still carries colour
    gray = rgb.mean(axis=2, keepdims=True)
    col = np.clip(gray + (rgb - gray) * 1.35, 0, 1)
    col = np.clip(col ** 0.72, 0, 1)

    # aura pulse from the chest/face
    yy, xx = np.mgrid[0:ROWS, 0:COLS]
    cx, cy = COLS * 0.5, ROWS * 0.38
    r2 = ((xx - cx) / (COLS * 0.55)) ** 2 + ((yy - cy) / (ROWS * 0.55)) ** 2
    aura = np.exp(-1.6 * r2)
    beat = (0.5 + 0.5 * np.cos(2 * np.pi * 8 * t / T)) ** 4
    col *= (1.0 + 0.35 * beat * aura)[..., None]

    # drifting light band
    s = (xx / COLS) * 0.55 + (yy / ROWS) * 0.45
    pos = (t / T) % 1.0
    band = np.exp(-((s - pos) ** 2) / 0.006)
    col += band[..., None] * np.array([0.22, 0.06, 0.05], np.float32)

    # subtle per-cell shimmer so it reads as "alive"
    flick = 0.97 + 0.06 * rng.random((ROWS, COLS))
    light = np.clip((0.60 + 0.40 * Ln) * flick * (1.0 + 0.35 * np.clip(mag_n, 0, 1)), 0, 2)

    # compose glyphs
    sel = atlas[chars]                                    # (R,C,CH,CW)
    tint = np.clip(col * light[..., None], 0, 1)
    img = sel[..., None] * tint[:, :, None, None, :]       # (R,C,CH,CW,3)
    img = img.transpose(0, 2, 1, 3, 4).reshape(GH, GW, 3) * 255.0

    frame = np.zeros((H, W, 3), np.float32)
    oy = (H - GH) // 2
    frame[oy:oy + GH, :GW] = img

    # deep-red aura behind the deity, breathing with the beat
    frame += HAZE * (np.array([0.90, 0.10, 0.07], np.float32) * (14 + 30 * beat))

    frame = bloom(np.clip(frame, 0, 255).astype(np.uint8))
    frame = add_embers(frame, t, rng)
    frame *= VIGNETTE
    frame += np.random.default_rng(frame_idx).normal(0, 1.0, frame.shape)
    return np.clip(frame, 0, 255).astype(np.uint8)


# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------
def main():
    global VIGNETTE, HAZE, NORM
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("-o", "--out", default="out/reel.mp4")
    ap.add_argument("--frames", type=int, default=0, help="0 = full loop")
    ap.add_argument("--preview", default="", help="write PNG previews here")
    ap.add_argument("--bg", choices=["key", "auto"], default="key",
                    help="key = assume black background; auto = remove background (rembg)")
    args = ap.parse_args()

    if args.bg == "auto":
        cut = cut_background(args.image, cache_dir=Path(args.out).parent / "cut_cache")
        tmp = Path(args.out).parent / "cut_cache" / (Path(args.image).stem + "_fit.png")
        tmp.parent.mkdir(parents=True, exist_ok=True)
        cut.save(tmp)
        src = fit_image(str(tmp))
    else:
        src = fit_image(args.image)
    atlas = build_atlas()
    VIGNETTE = make_vignette()
    HAZE = make_haze()
    base_rgb = np.clip(sample_cells(src, 1.0, 0.0), 0, 1) ** 0.75
    base_l = luminance(base_rgb)
    subject = base_l[base_l > 0.02]
    if subject.size < 200:
        subject = base_l.ravel()
    NORM = (float(np.percentile(subject, 1)), float(np.percentile(subject, 99)))

    n = args.frames or int(DUR * FPS)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    if args.preview:
        Path(args.preview).mkdir(parents=True, exist_ok=True)

    cmd = [
        "ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for i in range(n):
        fr = render_frame(src, atlas, i)
        proc.stdin.write(fr.tobytes())
        if args.preview and i in (int(n * 0.2), int(n * 0.5), int(n * 0.8)):
            Image.fromarray(fr).save(Path(args.preview) / f"frame_{i:04d}.png")
        if i % 10 == 0:
            print(f"  frame {i}/{n}", flush=True)
    proc.stdin.close()
    proc.wait()
    print("wrote", out)


if __name__ == "__main__":
    sys.exit(main())
