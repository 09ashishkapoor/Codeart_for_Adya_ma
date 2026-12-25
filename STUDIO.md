# ASCII Reel Studio guide

ASCII Reel Studio turns a photo into a vertical H.264 reel at 1080 × 1920 and 30 fps, silent unless you add music. It offers two styles:

- **Glyph art** maps brightness and edges to animated characters. It is designed as a seamless loop.
- **Line reveal** draws contour strokes, floods them with colour, and finishes on the completed picture. It is an explicit one-shot, not a seamless loop.

The GUI needs Python and PySide6 (Qt, pip-installed via requirements.txt); both renderers need NumPy, Pillow, OpenCV, FFmpeg with libx264, and FFprobe. Background removal with `rembg` is optional.

## Fresh-machine setup

Run the commands below from the repository root. Python **3.10 or newer** is required.

**Windows installer:** the packaged build includes everything: Python, FFmpeg,
and the cut-out and depth models. It is tested on Windows 11 only. Download it from the
[releases page](https://github.com/09ashishkapoor/Codeart_for_Adya_ma/releases)
and skip the rest of this section. To build it yourself, see
[packaging/windows](packaging/windows/README.md).

### 1. Install Python and external tools

Install Python 3.10+ and FFmpeg/FFprobe. Check the Python version with `py -3 --version` on Windows or `python3 --version` on macOS/Linux, then make sure these commands work in a new terminal:

```text
ffmpeg -version
ffprobe -version
ffmpeg -hide_banner -encoders
```

The encoder list must include `libx264`. The studio uses `yuv420p` H.264 output with `+faststart`; a custom FFmpeg build without libx264 is not sufficient.

Typical installation options:

- **Windows:** install Python from [python.org](https://www.python.org/downloads/) and an FFmpeg build that includes both `ffmpeg` and `ffprobe`. Add FFmpeg's `bin` directory to `PATH`.
- **macOS:** install FFmpeg with `brew install ffmpeg` or another distribution that provides FFprobe.
- **Fedora Linux:** install `ffmpeg` as well as Python 3.10+.
- **Debian/Ubuntu Linux:** install `python3`, `python3-venv`, and `ffmpeg` with the system package manager.

A headless Python build can import NumPy and OpenCV but cannot open the GUI; use a desktop session or the command-line renderers.

### 2. Create and activate a virtual environment

**Windows (PowerShell):**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If PowerShell blocks activation, either use Command Prompt with `.venv\Scripts\activate.bat`, or invoke `.venv\Scripts\python.exe` directly in the commands shown in this guide.

**macOS/Linux:**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

`requirements.txt` contains the runtime dependencies for both styles:

- NumPy for frame arrays and deterministic random effects.
- Pillow for image loading, resizing, compositing, and text.
- `opencv-python-headless` for reveal masks, contours, filtering, and `mask_test.py`. The headless package is enough because the studio does not use OpenCV GUI windows.

OpenCV is **required**, including for a glyph-only installation, because the reveal renderer imports `cv2` unconditionally. PySide6 (Qt) is pip-installed from requirements.txt and provides the GUI toolkit on all platforms.

Verify the environment:

```bash
python -c "import numpy, PIL, cv2, PySide6; print('Python dependencies OK')"
```

### 3. Optional: background removal, audio beats, and depth

`requirements-optional.txt` contains three independent optional features; none is
required to launch the studio or render glyph/line defaults:

- **rembg** for Cut out (`--bg auto`).
- **librosa** for `--audio FILE` beat detection (glyph, with `--reveal`).
- **onnxruntime** for `--depth on`; you still supply a Depth Anything/MiDaS ONNX
  model. The studio never downloads a depth model.

```bash
python -m pip install -r requirements-optional.txt
```

The first `--bg auto` render without a usable cached cutout downloads the default **u2net** model. That first run needs internet access, enough disk space, and possibly several minutes. Model files are cached outside the repository: current rembg versions use `~/.rembg/models/u2net/u2net.onnx` (`%USERPROFILE%\.rembg\models\u2net\u2net.onnx` on Windows); older versions or configurations may use `~/.u2net`.

For an offline first run, use `--bg key` with a photo that already has a black background. A missing `rembg` package or failed model download does not affect Keep photo rendering or GUI startup.

## Launch the GUI

On Windows, activate your virtual environment and double-click **`ASCII Reel Studio.bat`**. The launcher resolves paths relative to itself, so it can be started from any working directory. It:

1. Finds a working Python 3.10+ interpreter, preferring `python` on `PATH` so an activated virtual environment is honoured, then trying `py -3`.
2. Imports NumPy, Pillow, OpenCV, PySide6, and the repository's `studio_common.py` without depending on the current directory.
3. Checks for FFmpeg, its libx264 encoder, and FFprobe.
4. Starts the GUI with the checked interpreter's sibling `pythonw.exe` when present, otherwise with that same interpreter's console executable. It waits for the GUI and reports startup or exit failures.

Failures print an actionable message and pause before closing. Optional `rembg` is deliberately not part of the preflight.

On any supported desktop platform, you can also launch from the activated environment:

```bash
python ascii_gui.py
```

Choose a source image and output folder, select **Keep photo** or **Cut out**, pick **Glyph art** or **Line reveal**, set the duration and reveal focus, then press **Render reel**. Use Keep photo for photos already isolated on black; Cut out is usually better for ordinary light-background photos but needs the optional package and first-run model download.

**Glyph FX** (glyph only; turn on **Advanced** to see it) controls the glyph language and depth:

- **Mode** — `braille` (default) or `ramp` for ASCII characters.
- **Depth** — when checked, the strength, focus, defocus (default 0 = sharp),
  ONNX model, and preprocessing controls become active. The model picker defaults to
  `models/depth_anything_v2_small.onnx` when that file exists; use **Model…** to
  choose another local ONNX file.
- The same FX settings are inherited by **Batch queue** for the queued run.
- Line reveal ignores these controls and uses its own palette.

**Output** and **Music** apply to single renders and to the batch queue:

- **Also save images for a post** writes `<reel>_cover.png` (9:16) and two 4:5 images, `<reel>_post_1.jpg` (the subject) and `<reel>_post_2.jpg` (a close-up).
- **Music** puts an audio file in the reel and fades it out at the end.
  **Start the song at** skips the opening of the song.
  A song shorter than the reel fades out where it ends.

### Batch queue

1. Add photos or a folder.
2. Click one or more looks.
   They are numbered in the order you click them, and a second click removes one.
3. Choose how to share them out.
   **In turn** gives photo 1 the first look, photo 2 the second, and so on.
   **Every look on every photo** makes one reel for each combination.
4. Press **Check cut-outs…** to see every cut-out first.
   Choose **Keep photo** where one lost a part you want.
   The batch reuses these cut-outs, so the check costs no extra time.
5. Press **Start batch**.

- To give some photos their own look or background, select them and use the two lists under the queue.
- **Mixes** saves the chosen looks under a name, loads them again, or deletes them.
- **Retry unfinished** renders only what failed or was cancelled, and is available until you close the window or start another batch.
- When the looks differ, each file name ends with its look, such as `photo_ascii_neon.mp4`.
  Changes made in the look editor then apply only to **Basic**.

The GUI names outputs `<source>_ascii.mp4` and `<source>_reveal.mp4`. For direct control over seed, margins, safe areas, and CRF, use the CLI below.

## Command-line usage

Use `python` from the same activated environment. Quote paths containing spaces. Output paths must end in `.mp4`.

```bash
python ascii_reel.py --help
python reveal_reel.py --help
```

A glyph render with deterministic noise, a 12-second duration, composition insets, safe-area fitting, and a chosen quality setting:

```bash
python ascii_reel.py "path/to/photo.jpg" -o "out/glyph.mp4" --bg key --seconds 12 --seed 42 --margin 0.10 --safe-area on --crf 18
```

A 9-second line reveal, starting from a normalized focus position:

```bash
python reveal_reel.py "path/to/photo.jpg" -o "out/reveal.mp4" --bg auto --seconds 9 --seed 42 --margin 0.10 --safe-area on --focus 0.5,0.36 --levels 5 --crf 20
```

Key options:

- `--seconds` sets the requested duration. At 30 fps, the actual frame count is derived from it and shown in the starting config line.
- `--seed` controls render randomness. The same source, options, and seed produce the same animation.
- `--margin` is the total fractional black air inside the available fit rectangle, split evenly around the subject. It must satisfy `0 <= margin < 1`.
- `--safe-area on` fits the subject inside the fixed asymmetric social-UI safe rectangle, reserving the top 15% and bottom 20% of the canvas. It is the default. `--safe-area off` fits against the full canvas; the requested margin still applies.
- `--crf` is the H.264 quality setting, from 0 to 51. Lower values look better and make larger files; 18 is the default.
- `--bg key` uses the existing black background. `--bg auto` uses rembg. Glyph defaults to `key`; reveal defaults to `auto`.
- `--focus FX,FY` sets the reveal origin using normalized coordinates from 0 to 1. For example, `0.5,0.36` starts near the upper centre.
- `--levels` controls the number of tonal contour bands in a reveal.
- `--quote "first line|second line"` adds optional reveal text.
- `--preset NAME|FILE` applies versioned JSON defaults from `presets/` or a file; explicit flags win.
- `--workers N` sets how many frames render at once. `0` (the default) picks a conservative count from the CPU count, `1` renders serially. Frames are a pure function of their index and the resolved context, so the encoded video is byte-identical at any worker count; the only cost is memory, roughly 85 MB per extra worker.
- `--overwrite` replaces the named output and caption. Without it, an existing target gets a unique name.
- `--draft` renders a 360×640 video preview; stills/sheets reject it. Final renders stay 1080×1920.
- `--still SECONDS` writes one PNG frame instead of a video. `--sheet` writes a three-up contact sheet. Both need a `.png` output and skip FFmpeg.

### Look controls (glyph)

Glyph atmosphere and camera are configurable. Every default equals the original
hardcoded value, so a render without look flags is pixel-identical to earlier versions.
Line reveal keeps its own photo-derived palette; these flags apply to Glyph art only.

| Option | Default | Meaning |
| --- | --- | --- |
| `--glow auto\|off` | `auto` | `off` zeroes aura, light band, sparks, and bloom (master switch) |
| `--aura COLOR\|off` | `90%,10%,7%` | deep haze behind the subject |
| `--aura-strength F` | `1` | haze and glyph-pulse gain, 0–2 |
| `--aura-cycles N` | `8` | pulses per loop; 0 = steady |
| `--light COLOR\|off` | `22%,6%,5%` | moving light-band colour |
| `--light-strength F` | `1` | band gain, 0–2 |
| `--sparks N` | `55` | rising spark count, 0–200 |
| `--spark-color COLOR` | `100%,55%,25%` | spark colour; `off` sets the count to 0 |
| `--bloom F` | `1` | soft glow, 0 = off |
| `--flicker F` | `1` | glyph shimmer amount, 0–1 |
| `--vignette F` | `1` | edge darkening, 0 = off |
| `--grain F` | `1` | film grain, 0 = off |
| `--camera MODE` | `breath` | `breath`, `pan`, `both`, or `still` |
| `--zoom F` | `0.10` | breathing zoom amount, 0–0.30 |
| `--pan-x F` / `--pan-y F` | `0` | pan amplitude as a fraction of width/height, −0.20–0.20 |
| `--pan-cycles N` | `1` | pan cycles per loop, 1–6 |
| `--palette NAME` | — | `sindoor`, `marigold`, `ash`, or `duotone` base tint |
| `--rays F` | `0` | slanted god-ray strength, 0–2 |
| `--smoke F` | `0` | incense-smoke strength, 0–2 |
| `--petals N` | `0` | falling marigold petals, 0–80 |
| `--mandala F` | `0` | mandala backdrop strength, 0–2 |
| `--bpm BPM` | `0` | beat clock; 0 = off |
| `--beats-per-bar N` | `4` | beats per bar for the accent |
| `--front F` | `0` | travelling light-front gain, 0–2 |
| `--beat-flash F` | `0` | tip-flash gain on beats, 0–2 |
| `--beat-accent F` | `0` | first-beat accent gain, 0–1 |
| `--audio FILE` | — | optional librosa beat detection (needs `--reveal`) |
| `--depth off\|on` | `off` | depth parallax and defocus |
| `--depth-strength F` | `0.25` | parallax strength, 0–1 |
| `--depth-focus F` | `0.4` | in-focus depth plane, 0–1 |
| `--depth-defocus F` | `0` | depth-of-field blur, 0 = sharp (default) |
| `--depth-model FILE` | — | Depth Anything/MiDaS ONNX file (or `ASCII_STUDIO_DEPTH_MODEL`) |
| `--depth-preprocess MODE` | `auto` | `auto`, `imagenet-rgb`, `imagenet-bgr`, or `none` |
| `--depth-cycles N` | `1` | orbit/tilt cycles per loop, 1–6 |
| `--texture MODE` | `ramp` | `ramp`, `hatch`, `dither`, `stipple`, `glyph+hatch` |
| `--texture-amount F` | `1` | texture blend amount, 0–2 |
| `--mode ramp\|braille` | `braille` | 2×4 braille subcells (default) or ASCII ramp |
| `--silhouette F` | `1` | cutout-boundary outline gain (Cut out only) |
| `--variation F` | `1` | stable hashed per-cell glyph variation, 0–1 |
| `--contrast F` | `1` | local contrast (CLAHE) blend, 0–1 |
| `--saturation F` | `1.35` | colour saturation gain; 0 = monochrome |
| `--duotone NAME` | `off` | map glyph colour to `sindoor`, `ash`, `copper`, `gold`, `cyan`, `temple-gold`, `blood-gold`, `bone`, `indigo`, or `jade` |
| `--framing MODE` | `safe` | `fill` frames the subject large and ignores `--margin` and `--safe-area` |
| `--lift F` | `0` | open the subject's shadows so dark stone is not lost, 0..1 |
| `--underlay F` | `0` | dim photo behind the glyphs, 0..1 |
| `--tone-invert MODE` | `off` | negative subject tone, for dark ink on paper (`--print ink`) |
| `--glyph-lock MODE` | `off` | `on` pins glyphs to the subject while the camera moves; smoother and about half the file size |
| `--cell-width PX` | `7` | glyph cell width, 5–16 |
| `--cell-height PX` | `12` | glyph cell height, 5–16 |
| `--look NAME\|FILE` | — | built-in preset or a saved look JSON |
| `--list-looks` | — | print built-in and saved looks and exit |
| `--print MODE` | `off` | `halftone`, `riso`, or `xerox` paper/ink stage |
| `--paper COLOR` | `96%,94%,88%` | paper colour for print modes |
| `--inks COLORS` | `#000000` | 1–3 comma-separated ink colours (hex recommended) |
| `--screen-period PX` | `8` | halftone screen period, 4–16 px |
| `--screen-angles DEG` | `15,75,0` | 1–4 screen angles |
| `--misregistration PX` | `2` | riso plate offset, 0–6 px |
| `--print-grain F` | `0` | paper grain, 0–2 |
| `--print-boil FPS` | `0` | loop-safe paper boil rate; 0 = static |
| `--print-invert MODE` | `off` | `on`, `off`, or `auto` density inversion |
| `--print-background F` | `0.02` | luminance treated as paper background, 0–0.5 |
| `--signal MODE` | `off` | `scanlines`, `vhs`, or `phosphor` |
| `--signal-strength F` | `1` | signal gain, 0–2 |
| `--glyph-set NAME` | `braille` | `sextant`, `blocks`, `shade`, `dense`, `runes`, `devanagari`, `mantra`, `custom` |
| `--custom-charset FILE` | — | custom glyph ramp, dark to light |
| `--braille-dither F` | `0` | Bayer jitter around the braille tone cut-off, 0–1 |
| `--glyph-edges F` | `1` | directional edge glyphs for glyph packs, 0–1 |
| `--frame STYLE` | `none` | `yantra`, `film`, `deco`, or `torn-paper` |
| `--plate STYLE` | `none` | `paper`, `temple`, or `void` background plate |
| `--typography NAME` | `default` | `display`, `editorial`, `devanagari`, or `mono` overlay sizes |
| `--cover auto\|SECONDS` | `off` | write `<stem>_cover.png` with the selected frame |
| `--accent NAME` | `off` | `beam-sweep`, `ember-burst`, `decrypt`, `burn`, `drift`, `scan`, `pulse` |
| `--accent-seconds SEC` | `0` | accent duration; 0 = 1 s default |
| `--accent-position POS` | `intro` | `outro` or `ambient` |

Colours accept `#RRGGBB`, `R,G,B` bytes, `0.9,0.1,0.07` fractions, `90%,10%,7%`,
or `off`/`none`. All motion completes whole cycles, so the loop seam stays exact.
Panning needs a slightly tighter crop; the engine applies the minimum zoom
automatically, so the camera never freezes at the breath endpoints.

Built-in looks: `default`, `temple`, `engraving`, `beat`, `neon`, `warm`, `cool`,
`mono`, `glowless`. The GUI can save a custom look to `looks/` and select it
again; `--look` resolves a built-in name, a saved name, or an explicit `.json` path.

The palette supplies a base tint for aura, band, sparks, smoke, petals, and
mandala; explicit `--aura`/`--light`/`--spark-color` flags still win.

### Temple atmosphere (glyph)

```bash
python ascii_reel.py "photo.jpg" --preset temple -o "out/temple.mp4"
python ascii_reel.py "photo.jpg" --palette sindoor --rays 1.2 --smoke 1 \
  --petals 30 --mandala 0.9 -o "out/temple_custom.mp4"
```

- **God rays** are slanted gaussian beams with depth falloff; dust motes live
  inside the beams.
- **Smoke** is a braided ribbon rising behind the idol.
- **Petals** fall and rotate with per-petal depth, sorted before compositing.
- **Mandala** is a procedural ring/spoke backdrop rotating once per loop.
- All motion uses whole cycles, so the loop seam stays exact.
- Atmospheric layers are additive light and start with the reveal; `--reveal`
  openings stay black until the glyph field begins.

### Beat and audio (glyph)

`--bpm` builds a loop-safe beat clock: beats are rounded to a whole number per
clip, the first beat of each bar gets the accent, and the travelling `--front`
returns to the start at the seam. `--audio FILE` instead analyses a track with
`librosa` and uses its beat times; because an analysed beat map generally does
not loop, that mode requires a one-shot `--reveal` clip.

```bash
python ascii_reel.py "photo.jpg" --look beat --seconds 8 -o "out/beat.mp4"
python ascii_reel.py "photo.jpg" --reveal 0.5 --audio "track.wav" \
  --front 1 --beat-flash 0.8 -o "out/audio_beat.mp4"
```

### Edge and glyph quality (glyph)

```bash
# all P1 defaults
python ascii_reel.py "photo.jpg" --bg auto -o "out/quality.mp4"
# isolate one experiment for A/B review
python ascii_reel.py "photo.jpg" --bg auto --silhouette 0 --variation 0 --contrast 0 \
  --still 3 -o "out/plain.png"
python ascii_reel.py "photo.jpg" --bg auto --mode braille --still 3 -o "out/braille.png"
python ascii_reel.py "photo.jpg" --bg auto --cell-width 10 --cell-height 9 \
  --still 3 -o "out/wide.png"
```

- **Silhouette** uses the Auto-cut matte to choose `| - / \ _` on the subject
  boundary with seeded 12 % dropout. It needs `--bg auto`; Keep photo has no matte.
- **Variation** is a fixed per-cell hash offset, so it breaks glyph banding
  without adding flicker.
- **Contrast** is a CLAHE blend on cell luminance; it is gated so empty black
  areas stay empty.
- **Braille is the default.** It samples a 2×4 luminance sub-grid per cell and
  renders Unicode braille dots; it gives much finer face detail at the cost of the
  ASCII-character identity. Each 2×4 subcell owns one dot and is inked when its
  luminance clears `BRAILLE_TONE_CUTOFF` (0.22), so dot placement follows the
  subject pixel by pixel: paper and black fields stay empty, edges stay sharp,
  and a dark subject keeps whatever silhouette its highlights carry.
  `--braille-dither` adds a Bayer jitter around that cut-off (0 = hard cut).
  Use `--mode ramp` for the character look.
  `--texture` overrides braille, and the silhouette outline is a ramp-mode feature
  (the braille dots carry their own boundaries).
- **Cell size** changes the grid and therefore every preset/still; the default is
  still 7×12. Wider cells (10×9) or square cells (9×9) are available for A/B.

### Engraving textures (glyph)

`--texture hatch` cross-hatches by luminance with the angle taken from the
gradient; `dither` uses ordered Bayer; `stipple` uses deterministic dots;
`glyph+hatch` blends glyph art with hatch ink. `--texture-amount` controls the
blend. `--palette duotone` or `ash` completes the engraving look.

```bash
python ascii_reel.py "photo.jpg" --preset engraving -o "out/engraving.mp4"
python ascii_reel.py "photo.jpg" --texture dither --palette ash \
  -o "out/dither.mp4"
```

### Depth camera (glyph)

Depth inference is opt-in and needs a local ONNX model; the studio never
downloads one. The Windows installer already includes it, so the steps below are
only for running from source. Recommended: **Depth Anything V2 Small**
(Apache-2.0, ~99 MB ONNX, 518×518, ImageNet RGB). Install
`requirements-optional.txt`, then download the model once:

```bash
mkdir -p models
curl -L -o models/depth_anything_v2_small.onnx \
  https://huggingface.co/onnx-community/depth-anything-v2-small/resolve/main/onnx/model.onnx
```

`models/` is git-ignored. Point to it (or use any local Depth Anything/MiDaS
ONNX file):

```bash
python ascii_reel.py "photo.jpg" --depth on \
  --depth-model "models/depth_anything.onnx" \
  --depth-strength 0.25 --depth-focus 0.4 -o "out/depth.mp4"
# or once per shell:
ASCII_STUDIO_DEPTH_MODEL=models/depth_anything.onnx python ascii_reel.py ... --depth on
```

Depth is **off by default**. When enabled, the chosen defaults are parallax
**0.25** with focus **0.4** (face plane); depth drives layered parallax and a
small loop-safe orbit/tilt. Depth-of-field is a separate `--depth-defocus`
control and defaults to **0 (sharp)**: the A/B review showed that the blur
softened face and jewellery detail, so defocus is optional only. Enable defocus only when you deliberately want the
filmed look. No model configured is a concise error before image processing,
not a silent flat render.

`--depth-preprocess` defaults to `auto`: models whose filename contains `midas`
get ImageNet-normalised BGR input; everything else gets ImageNet-normalised RGB,
which matches Depth Anything V2. Use `--depth-preprocess none` only for a model
that was exported to take plain 0–1 RGB.

### Packaging overlays (both styles)

```bash
python ascii_reel.py "photo.jpg" --title "KALI" --end-card "जय माँ" \
  --mantra "काली" --hud "OM 108" --guides --caption "जय माँ" \
  -o "out/packaged.mp4"
```

- `--title TEXT` fades a title over the opening ~2 s.
- `--end-card TEXT` darkens and centres a title over the final second.
- `--mantra TEXT` draws Devanagari/mantra lines at the bottom (safe area aware);
  `|` splits lines. Noto Sans Devanagari, Nirmala, Mangal, then DejaVu are tried.
- `--hud TEXT` draws an optional bottom code strip (off by default).
- `--guides` draws the Instagram top-15 %/bottom-20 % boundaries.
- `--caption TEXT` writes `<output stem>.caption.txt` beside the MP4 with the
  caption, title, mantra, and source name.
- A title or end card on glyph art makes that clip intentionally non-seamless.

```bash
# no atmosphere at all
python ascii_reel.py "path/to/photo.jpg" -o "out/glowless.mp4" --glow off --vignette 0 --grain 0
# slow two-way pan while breathing
python ascii_reel.py "path/to/photo.jpg" -o "out/pan.mp4" --camera both --zoom 0.12 --pan-y 0.04 --pan-cycles 2
# cool aura and band, then a named preset
python ascii_reel.py "path/to/photo.jpg" -o "out/cool.mp4" --aura 70,170,255 --light 40,120,200
python ascii_reel.py "path/to/photo.jpg" -o "out/warm.mp4" --look warm
python ascii_reel.py --list-looks
```

The resolved look is printed in the starting config line, so a render stays
reproducible without re-reading the flags.

Text in Devanagari, Bengali, and other joined scripts is shaped by Qt, so conjuncts and vowel signs are drawn correctly.

### Music and post images (both styles)

| Option | Default | Meaning |
| --- | --- | --- |
| `--music FILE` | none | put this audio file in the video, with a 1.5 s fade-out |
| `--music-start SECONDS` | `0` | where in the audio file to start |
| `--post-images` | off | also write a cover and two 4:5 JPEGs |

`--music` only adds sound.
To make the picture follow the beat, see `--audio` or `--bpm`.

### Glyph reveal intro

Glyph art can open with a one-shot reveal: edge glyphs draw outward from a focus point,
then the full coloured glyph field fills in behind them. The reveal lasts exactly the
number of seconds you set, independent of the clip length.

```bash
python ascii_reel.py "path/to/photo.jpg" -o "out/reveal05.mp4" --reveal 0.5 --focus 0.5,0.36
```

- `--reveal SECONDS` — `0` (default, off) to 60. `0.5` means the reveal completes in half a second.
- `--focus FX,FY` — reveal origin as frame fractions (default `0.5,0.36`, the face).
- The GUI exposes this as **Reveal intro** under **Advanced** (glyph only).
- A reveal makes the clip a one-shot: it starts black and ends on the finished glyph art, so
  it no longer returns to the opening frame. Without `--reveal`, glyph art stays a seamless loop.
- Preview renders use real reveal time, so a clip shorter than the reveal ends mid-reveal.

### Render presets, stills, and contact sheets

`--preset NAME|FILE` applies a versioned JSON file of renderer arguments before the
command line is parsed, so any explicit flag overrides the preset. A bare name resolves
to `presets/NAME.json`; anything else must be an existing `.json` file. Presets cannot
set the source image, output path, or preview directory.

Version 1 keeps the original `settings` object and references a look by name. Version 2
splits the file into `render`, a full `look` snapshot, and `overlay` metadata. Existing
v1 presets remain loadable.

```json
{
  "version": 2,
  "style": "glyph",
  "name": "kali-yantra",
  "family": "devotional",
  "tags": ["kali", "mandala"],
  "intent": "signature devotional reel",
  "requires": {"fonts": [], "depth_model": false},
  "render": {
    "seconds": 6, "seed": 1234, "margin": 0.06, "safe_area": true,
    "bg": "key", "crf": 18, "reveal": 0, "focus": [0.5, 0.36]
  },
  "look": {"mode": "braille", "palette": "sindoor", "mandala": 0.7},
  "overlay": {"title": "", "mantra": "", "guides": false}
}
```

| Section | Allowed keys |
| --- | --- |
| `render` glyph | `seconds`, `frames`, `seed`, `margin`, `safe_area`, `bg`, `crf`, `reveal`, `focus` |
| `render` reveal | `seconds`, `frames`, `seed`, `margin`, `safe_area`, `bg`, `crf`, `levels`, `focus`, `quote` |
| `look` | any look field, including `glow`; no `audio` or `depth_model` paths |
| `overlay` | `title`, `end_card`, `mantra`, `hud`, `guides` |
| metadata | `name`, `description`, `family`, `tags`, `intent`, `requires` |

Unknown keys, wrong value types, a missing `render` object, and a `style` that does not
match the renderer are errors. A v2 `look` snapshot is expanded to explicit values, so
future default changes do not alter a shipped preset. An explicit `--look` overrides
the snapshot. The starting config line reports the preset name or file.

Shipped looks, by the filter chip that shows them in the GUI:

- **Best**: `living-color`, `sacred-script`, `blood-moon`, `temple-glow`, `bone-white`, `midnight-blue`, `ink-scroll`, `sindoor-press`, `marigold-poster`, `red-poster`.
- **Devotional**: `sacred-script` (written in जय माँ आद्या), `blood-moon`, `temple-glow`, `ember-braille`, `marigold-rain`, `kali-yantra`, `sindoor-night`, `marigold-dawn`, `temple`, `kalighat`.
- **Colour**: `living-color`, `midnight-blue`, `neon`.
- **Mono**: `bone-white`, `rune-stone`, `copper-plate`.
- **Paper**: `ink-scroll`, `script-scroll`, `sindoor-press`, `indigo-press`, `marigold-poster`, `red-poster`, `riso-kali`, `xerox`, `newsprint`, `blueprint`, `tarot-ink`.
- **Screen**: `jade-terminal`, `phosphor`, `vhs-darshan`.
- **Motion**: `aarti`, `parikrama`, `darshan-open`, `signal-cut`.
- `reveal` holds the line-reveal defaults.

Looks that did not hold up on a phone live in `presets/retired/`.
They are no longer listed, but `--preset teletext` and similar commands still work.

```bash
python ascii_reel.py "path/to/photo.jpg" --preset living-color -o "out/reel.mp4"
python ascii_reel.py "path/to/photo.jpg" --preset kali-yantra --seconds 6 -o "out/kali.mp4"
python reveal_reel.py "path/to/photo.jpg" --preset reveal -o "out/reveal.mp4"
python ascii_reel.py "path/to/photo.jpg" --preset riso-kali --seconds 6 -o "out/riso.mp4"
python ascii_reel.py "path/to/photo.jpg" --preset sacred-script --still 3 -o "out/script.png"
```

### Preset audition sheets and matrices

`preset_lab.py` is the review surface for the preset catalog. It keeps rendering in the
normal CLI; the sheet is three labeled 360×640 panels per row, and the matrix writes one
MP4 per source × preset plus `matrix.json` and `matrix.csv`.

```bash
python preset_lab.py "photo.jpg" --preset-sheet kali-yantra,sindoor-night,marigold-dawn -o "out/looks.png"
python preset_lab.py "photo.jpg" --preset-sheet all
python preset_lab.py "photo1.jpg" "photo2.jpg" --matrix "out/matrix" --presets kali-yantra,sindoor-night --seconds 6
```

`--preset-sheet all` includes every glyph-style preset. `--overwrite` replaces the sheet
path; otherwise the sheet gets the same timestamped collision suffix as a render.

In the GUI, the look gallery renders every look on your own photo in the background.
Click a card to see it at once, followed by a full-size still.
**Render 6 s test** makes a short clip, **Save as my look…** stores the look on screen, and **Import…** copies and validates a preset file.
**Instagram zones** shades where Instagram draws its own interface; it is a preview aid only.

`--still SECONDS` writes one full-resolution PNG instead of a video; `--sheet` writes a
three-up contact sheet (3240 × 1920) at 20 %, 50 %, and 80 % of the resolved timeline.
Both bypass FFmpeg, require a `.png` output, and reject `--preview`. Glyph still
times wrap around its seamless loop; when `--reveal`
makes the clip a one-shot, they clamp to the last frame. Line reveal always clamps.
`--frames N` retimes the timeline for a still or sheet exactly as it does for a video.

```bash
python ascii_reel.py "path/to/photo.jpg" --still 3 -o "out/still.png"
python ascii_reel.py "path/to/photo.jpg" --sheet -o "out/sheet.png"
python reveal_reel.py "path/to/photo.jpg" --bg key --still 4.5 -o "out/line.png"
```

### Duration, loops, previews, and `--frames`

`--frames 0` derives the full frame count from the requested `--seconds` duration. `--frames N` instead encodes an **N-frame smoke preview** whose resolved duration is `N / FPS`; it retimes the animation to that duration rather than encoding a prefix of the originally requested timeline. At 30 fps, six frames make a 0.2-second preview. An explicit `N` equal to the full resolved frame count is marked full; any other positive `N` is a preview.

```bash
python ascii_reel.py "path/to/photo.jpg" -o "out/glyph_smoke.mp4" --frames 6 --preview "out/glyph_preview" --seed 42
python reveal_reel.py "path/to/photo.jpg" -o "out/reveal_smoke.mp4" --bg key --frames 6 --preview "out/reveal_preview" --seed 42
```

`--preview DIR` writes selected PNG frames during that same render. The renderer still writes the preview or full MP4. Use `--frames 0` or an explicit full frame count for publication:

- **Glyph art** is a seamless loop over its resolved duration, with the endpoint returning to the start. Explicit `--frames N` previews are shortened loop-safe clips, not truncated prefixes of the requested loop. With `--reveal`, the glyph clip becomes a one-shot opening instead (see above).
- **Line reveal** is a one-shot arc from black to line drawing to colour and finally a completed still. An `--frames N` preview retimes/stretches that one-shot arc over `N / FPS`; custom `--seconds` values stretch the authored 7-second timeline proportionally. It intentionally does not return to the black opening frame.

## Outputs and caches

With no `-o`, glyph writes `out/reel.mp4` and reveal writes `out/reveal_reel.mp4`. A still defaults to `out/still.png` (reveal: `out/reveal_still.png`) and a sheet to `out/sheet.png` (reveal: `out/reveal_sheet.png`). The output folder's parent must be writable; missing output folders are created.

Outputs are collision-safe by default. If the requested MP4/PNG or its
`.caption.txt` already exists, the renderer appends `_YYYYMMDD-HHMMSS`; a batch queue
uses `_002`, `_003` for duplicate stems and existing files. The GUI shows the resolved
name before rendering and has an **Overwrite existing** checkbox. The only way to replace
a file is `--overwrite` (CLI) or that checkbox (GUI).

`--draft` writes a 360×640 H.264 preview; it does not change the final 1080×1920
path. `--cover auto|SECONDS` writes
`<stem>_cover.png` after a successful video, choosing a sharp non-blank sample for
`auto`. `preset_lab.py --matrix ... --cover` adds a cover still per matrix cell and
records it in `matrix.json`.

Encoding is transactional: frames go to a temporary MP4 in the destination folder, FFprobe validates the encoded result, and only then does the studio atomically replace the final file. On an encoder, pipe, or validation failure, the command exits nonzero, does not print a success message, and preserves a previous final MP4.

Renders write only the media output (plus captions and covers when requested); no JSON sidecar is written. Keep the source image and the exact flags or preset together when reproducing or sharing a render.

Depth maps are cached in `depth_cache/` beside the output, keyed by source
content and model-file hash; deleting it only costs one re-estimation. Cut out
caches are stored in `cut_cache/` beside the output. Cache entries are content-addressed using source content plus the cutout algorithm/model version, so changed sources do not reuse a stale subject. Deleting `cut_cache/` is safe and forces cutouts to be regenerated. The separate u2net model cache remains in the user's profile.

The repository ignores `out/`, cutout caches, transactional temporary MP4s, and test output. Prefer `out/` for local renders so generated media stays out of version control.

## Fonts and portability

The renderers discover suitable installed fonts in Windows, macOS, and Linux font locations and fall back to Pillow's built-in font. They do not require a Windows font directory or a bundled font. Set `ASCII_STUDIO_FONT` to a font file or a directory to search first when you want a consistent choice. Typography can vary with installed fonts; no external font or artwork is downloaded or copied by these examples.

## Troubleshooting

Expected setup and input failures are reported concisely and return a nonzero exit code.

| Symptom | Fix |
| --- | --- |
| Launcher reports no Python 3.10+ | Install Python 3.10+, enable the `python` command or `py` launcher, and reopen the terminal. Activate the intended virtual environment before launching. |
| Launcher reports NumPy, Pillow, OpenCV, or PySide6 missing | Activate the environment and run `python -m pip install -r requirements.txt`.  |
| `ffmpeg` or `ffprobe` not found | Install both executables, add FFmpeg's `bin` directory to `PATH`, and open a new terminal. The GUI checks `PATH`, not just files installed somewhere on disk. |
| FFmpeg has no libx264 encoder | Install a standard FFmpeg build with H.264/libx264 support. |
| `No module named rembg` | Install `requirements-optional.txt`, or select Keep photo/`--bg key`. |
| Cut out fails while downloading u2net | Check the network connection and available disk space, then retry. For offline work, use a black-background photo with `--bg key`. |
| Image cannot be opened | Check that the path exists, the file is a supported uncorrupted image, and it is not a directory. Phone JPEG EXIF orientation is applied by the renderers. |
| Output cannot be written / disk full | Free disk space, choose a writable folder and an output filename ending in `.mp4`, and close programs locking the destination file before retrying. |
| `--still` / `--sheet` reports a suffix error | Use a `.png` output; stills and sheets never write MP4. Remove `--preview`, which is video-only. |
| `--preset` reports an unknown setting or bad type | Match the settings table above; presets take real JSON numbers and booleans, not CLI strings. |
| `--depth on` reports no model configured | Install `onnxruntime`, then pass `--depth-model PATH` or set `ASCII_STUDIO_DEPTH_MODEL` to a local ONNX file. |
| `--audio` reports librosa missing | Install `librosa`; audio beat maps also require a one-shot `--reveal`. |
| Batch manifest missing | The batch runner writes `manifest.json`/`manifest.csv` into the chosen output folder even when some items fail. |
| GUI cannot open a display / Qt platform plugin error | Run in a desktop session. Over SSH or on a headless machine, use the CLI renderers. |
| A render fails after starting | Read the final concise error. Fix the input, disk-space, permission, or FFmpeg problem; the transactional encoder leaves the previous final MP4 intact. |

## Tests

Run the synthetic regression suite from the repository root. It uses Python's built-in `unittest` runner and does not require private photos, rembg, or network model downloads:

```bash
python -m unittest discover -s tests -v
```

The suite covers the engines, the GUI command builder, batch manifests, presets,
stills/sheets, golden frames, and the pure effect modules (`atmosphere.py`,
`beat.py`, `depth.py`, `texture.py`, `overlay.py`). Depth inference is tested with
synthetic fields; no ONNX model or network download is used by tests.

Quick syntax and import checks that need no source photo:

```bash
python -m py_compile ascii_gui.py ascii_reel.py reveal_reel.py studio_common.py mask_test.py
python -c "import mask_test; print('mask_test import OK')"
```

`mask_test.py` is an experimental image-mask utility, not a required render dependency. Its guarded CLI is:

```bash
python mask_test.py "path/to/photo.jpg" "out/mask_test"
```
