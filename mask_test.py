import sys
from pathlib import Path
import numpy as np
import cv2

src = sys.argv[1]
outdir = Path(sys.argv[2] if len(sys.argv) > 2 else "out/mask_test")
outdir.mkdir(parents=True, exist_ok=True)

img = cv2.imread(src, cv2.IMREAD_COLOR)
h, w = img.shape[:2]
hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
V, S = hsv[..., 2], hsv[..., 1]

wall = ((V > 130) & (S < 75)).astype(np.uint8) * 255

# flood fill background from the border through wall-like pixels
ff = wall.copy()
ffmask = np.zeros((h + 2, w + 2), np.uint8)
seeds = []
step = max(4, w // 60)
for x in range(0, w, step):
    seeds += [(x, 0), (x, h - 1)]
for y in range(0, h, step):
    seeds += [(0, y), (w - 1, y)]
for s in seeds:
    if ff[s[1], s[0]] == 255:
        cv2.floodFill(ff, ffmask, s, 128)

bg = (ff == 128)
fg = (~bg).astype(np.uint8) * 255

k = np.ones((5, 5), np.uint8)
fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, k, iterations=2)
fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, k, iterations=1)

# keep components above a small area, so the little side statue survives
num, labels, stats, _ = cv2.connectedComponentsWithStats(fg, 8)
keep = np.zeros_like(fg)
min_area = 0.0015 * h * w
for i in range(1, num):
    if stats[i, cv2.CC_STAT_AREA] >= min_area:
        keep[labels == i] = 255
fg = keep

# fill holes enclosed by the subject (keeps white garland / flowers)
inv = cv2.bitwise_not(fg)
ff2 = inv.copy()
m2 = np.zeros((h + 2, w + 2), np.uint8)
for s in seeds:
    if ff2[s[1], s[0]] == 255:
        cv2.floodFill(ff2, m2, s, 128)
holes = (ff2 != 128) & (inv > 0)
fg[holes] = 255

alpha = cv2.GaussianBlur(fg.astype(np.float32) / 255.0, (7, 7), 0)[..., None]
cut = (img.astype(np.float32) * alpha).astype(np.uint8)

cv2.imwrite(str(outdir / "mask.png"), fg)
cv2.imwrite(str(outdir / "cut.png"), cut)
print("wrote", outdir / "cut.png")
