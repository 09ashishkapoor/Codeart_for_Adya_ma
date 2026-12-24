# Kali ASCII Studio — Roadmap

> Forward plan: **[ROADMAP-V2.md](ROADMAP-V2.md)** (updated 2026-12-03: P20–P25 shipped). This file
> remains the shipped-history record and working agreement.

Photo → animated ASCII reel (1080×1920 · 30 fps) for Kali / deity imagery.
Working document: update it as milestones land. One milestone = one small project.

---

## 1. North star

A repeatable studio: pick a deity photo, pick a look, get an Instagram-ready reel whose
ASCII rendering feels deliberate (devotional, not "cyber"), and that can be batch-produced
across a whole image library.

Not a general-purpose video editor. Not a 3D scene builder. One photograph in, one finished
reel out: a seamless loop for glyph art, an explicit one-shot arc for line reveal.

---

## 2. Current state (v0)

| File | Role |
| --- | --- |
| `ascii_reel.py` | Photo → ASCII frames → H.264 mp4. Duration, loop, effects. |
| `reveal_reel.py` | Photo → contour line art, plotted stroke by stroke, then colour floods in → mp4. |
| `ascii_gui.py` | Tkinter front-end: image, output folder, bg mode, style, length, render, log. |
| `studio_common.py` | Shared EXIF/source handling, safe-area fitting, content-addressed cutout cache, validation, transactional FFmpeg encoding, atomic PNG/JSON writers, and sidecar utilities. |
| `render_preset.py` + `presets/` | Versioned JSON render presets applied as CLI defaults; explicit flags always win. |
| `atmosphere.py` | P2 god rays, smoke, petals, mandala, and four palettes. |
| `beat.py` | P3 loop-safe BPM clock, travelling front, tip flash, optional librosa beats. |
| `depth.py` | P4 optional ONNX depth map, parallax sampling, orbit/tilt, defocus. |
| `texture.py` | P5 hatch, dither, stipple, glyph+hatch, duotone. |
| `overlay.py` | P6 Devanagari/mantra, guides, HUD, title/end card, caption files. |
| `batch.py` + `studio_settings.py` | P7 batch runner with JSON/CSV manifests and GUI preference storage. |
| `preset_lab.py` | P12 preset audition sheets and source × preset matrix exports. |
| `postfx.py` | P14/P15 halftone, riso, xerox, paper, and signal stages. |
| `glyphsets.py` | P16 sextant/blocks/shade/dense/runes/Devanagari/custom glyph packs. |
| `frame.py` | P17 frames, plates, typography sizing, and cover scoring. |
| `motion.py` | P18 beam, ember, decrypt, burn, drift, scan, pulse accents. |
| `qa.py` | P19 draft sizing, frame warnings, and manifest summaries. |
| `ASCII Reel Studio.bat` | Double-click launcher with interpreter/dependency preflight. |
| `requirements.txt` / `requirements-optional.txt` | Required runtime dependencies and optional `rembg`. |
| `STUDIO.md` | Install, launch, CLI, output, cache, and troubleshooting guide. |

Working today:

- 1080×1920, 30 fps; 10 s default for glyph art, 7 s default for line reveal. Custom durations resolve to whole frames.
- Glyph art is a seamless loop over its resolved duration; line reveal is an explicit one-shot arc.
- Grid 154×160 cells, 7×12 px cells, brightness ramp + Sobel edge glyphs.
- Per-image palette from the photo; tone stretch from the subject's own histogram.
- `--bg key` (black background) and `--bg auto` (rembg/u2net cutout, cached in `out/cut_cache/`).
- EXIF-aware sources and content-addressed, atomic, validated cutout caches.
- Default asymmetric Instagram safe-area fit (top 15 %, bottom 20 %); `--safe-area off` opts out.
- Transactional FFmpeg encoding with FFprobe verification and atomic final replacement.
- Aura pulse, drifting light band, embers, bloom, vignette, grain.
- Glyph look controls: aura/light/spark colours, spark count, bloom, vignette, grain,
  flicker, camera zoom and two-way pan; built-in and saved looks (`look.py`).
  Defaults reproduce the pre-configuration render pixel for pixel.
- Glyph reveal intro: `--reveal SECONDS` + `--focus FX,FY` draws edge glyphs outward
  from the face, then fills the full coloured field. Reveal length is independent of
  clip length; it turns the clip into a one-shot.
- GUI detects light/dark borders, preselects bg mode, shows aspect fit.
- Second style (`reveal_reel.py`): tonal contours read as pen strokes and plotted in
  order from the face outward, then a radial colour front (gold → mint → blue) floods
  through the drawing; shimmer, halo, bloom, bottom fade. No text overlay.
- Sidecar `<output>.json` after every successful render, with resolved settings and source hash.
- Render presets: `--preset NAME|FILE` applies versioned JSON defaults; explicit flags win.
  Shipped `presets/glyph.json` and `presets/reveal.json` reproduce current defaults.
- `--still SECONDS -o x.png` writes one full-resolution frame; `--sheet` writes a three-up
  contact sheet. Both bypass FFmpeg and write a sidecar with an `output` block.
- Real-encoder smoke test: 1 frame, 6 frames, and a full resolved render, with FFprobe spec checks.
- Devotional atmosphere (`--palette`, `--rays`, `--smoke`, `--petals`, `--mandala`) and
  the `temple` look/render presets.
- Loop-safe beat clock (`--bpm`), travelling front, tip flash, and optional librosa
  audio beats for one-shot reveals.
- Optional depth parallax/defocus (`--depth on` with a local ONNX model), texture
  languages (`--texture`, `--texture-amount`), and the `engraving` identity.
- Packaging overlays (`--title`, `--end-card`, `--mantra`, `--hud`, `--guides`,
  `--caption`) shared by both engines, with fonts and settings in the sidecar.
- P1 glyph quality: **braille 7×12 default** (ASCII ramp via `--mode ramp`),
  Auto-cut silhouette outline, stable hashed variation, CLAHE local contrast,
  and configurable cell geometry.
- GUI batch queue with presets, recent images/folders, per-item progress, cancellation,
  and JSON/CSV manifests.
- Unique outputs: single/GUI collisions get a timestamp suffix; batch collisions get
  `_002`, `_003`; `--overwrite`/GUI **Overwrite existing** is the only way to replace.
- Preset v2: full look snapshots, strict validation, v1 compatibility, and a
  `preset_lab.py` preset sheet / matrix exporter.
- Devotional Pack I: `kali-yantra` (black/gold), `sindoor-night` (deep red),
  `cremation-ash` (grey), `marigold-dawn` (copper-gold), `copper-plate`.
- Print/paper and signal: halftone, riso, xerox, scanlines, VHS, phosphor.
  `xerox`, `newsprint`, and `riso-kali` use automatic print inversion/background
  detection; `blueprint` stays a light-paper technical plate.
- Glyph packs: `shade-soft` (ash shade blocks) and `block-poster` (solid gold/black).
  The `sextant` glyph set remains available in code but has no shipped preset.
- Frames/type: `tarot-ink`, `film-strip`; typography sizing and cover stills.
- Motion: `darshan-open` (beam intro), `signal-cut` (short decrypt),
  `ash-close` (steady ash with burn outro). 6 s clips reviewed.
- Draft 360×640 previews and QA warnings in the sidecar.

Known limits:

- Braille is the glyph default; `--mode ramp` keeps the character identity, and
  non-7×12 cells remain an opt-in experiment.
- Depth requires a user-supplied ONNX model; none is bundled or downloaded.
- Audio beat analysis requires optional `librosa` and a one-shot `--reveal`.
- Two styles; presets cover renderer settings and glyph identity, not per-deity tuning.
- The GUI gallery covers family/tag filtering, still preview, 6 s audition,
  Save current, and Import; `preset_lab.py` remains the batch/review surface.
- P17's optional 3-up story export and P15's per-preset 6 s review clips are
  deferred (2026-12-02). Motion clips were reviewed; print/glyph packs were
  approved from stills.
- Print auto-inversion detects dark frame edges. A light photo with a dark
  border can still invert; use `--print-invert off` for those.
- Batch watch folders are not implemented; Add folder queues current contents.
- Python/Tk GUI on Windows is the primary path; CLI works everywhere.

---

## 3. How we work (agreement)

1. **One milestone at a time.** No milestone starts before the previous one passes its
   "done when" check.
2. **Stills first.** Every visual idea is prototyped on 1–2 still frames and reviewed
   before it goes into the video path.
3. **Then a 6 s clip.** Only after the still is approved.
4. **Then GUI wiring.** The GUI stays a thin wrapper over the CLI; it never contains render logic.
5. **Main stays runnable.** New work lives in `experiments/pN_*/` until it is promoted.
6. **Loop-safe or explicitly intro/outro.** Any periodic motion must complete an integer
   number of cycles per loop, or fade to zero at both ends.
7. **Deterministic.** Same image + same preset + same seed → same frames.
8. **Every successful render writes a sidecar** `<output stem>.json` with style/preset (when available), seed, source hash, and resolved params.
9. **Respect third-party rights.** Do not copy external code, artwork, or assets without permission.
10. **Definition of done per milestone:** stills + 6 s clip + GUI path + ROADMAP checkbox + one line in the decisions log.

Sizes: **S** ≤ ~2 h · **M** ≈ half day · **L** ≥ a day.

---

## 4. Milestones

### P0 — Foundations & tidy  · S · shipped 2026-11-30

Goal: make the codebase safe to grow before adding effects.

- [x] ~~Move our code into `studio/`~~ — retired 2026-11-30. P10/P11 already built the
      intended modular core: `studio_common.py` for shared infrastructure, `look.py` for
      config, a frozen `RenderContext` per engine, and a 4k-line regression suite. Moving
      those modules now is churn with no user-visible gain.
- [x] Render config: frozen `RenderContext` per engine + `--preset` (versioned JSON) +
      `--seed`; the resolved config is printed at start and recorded in the sidecar.
- [x] Sidecar JSON per render (video, still, and contact sheet).
- [x] `--still <t> --out x.png` and `--sheet` (3-up contact sheet).
- [x] Smoke test: render 1 frame, 6 frames, full; mp4 spec check.
- [x] `requirements.txt` (numpy, Pillow, OpenCV; rembg optional).

Done when: an existing preset produces output visually identical to the current one, and
CLI + GUI still work. **Met.** `presets/glyph.json` renders a pixel-identical still
(tested), `presets/reveal.json` resolves the current reveal defaults, and the GUI still
builds the same commands.

### P1 — Edge & glyph quality  · S–M · shipped 2026-11-30

Goal: the idol reads at a glance, especially face and jewellery.

- [x] Silhouette outline pass from the Auto-cut matte: neighbour/edge test ->
      `| - / \ _`, seeded 12 % dropout, wins over the Sobel choice on the boundary.
- [x] Stable hashed per-cell glyph variation (fixed per cell, no flicker).
- [x] Local contrast (CLAHE) on cell luminance before glyph choice, gated so an
      empty black field stays empty.
- [x] Experiment: **braille subcells** (2×4 dots per char) behind `--mode braille`;
      compare face detail against the default ramp.
- [x] Experiment: anisotropic cells via `--cell-width` / `--cell-height`
      (7×12 default; 9×9, 10×9, and 6×14 rendered for review).

Done when: side-by-side stills on two photos show a clear legibility gain and a
default is chosen. **Met:** operator chose **braille, 7×12, all quality passes on**
after reviewing `out/p1cmp/`. `--mode ramp` keeps the ASCII-character identity.
Comparison sheets: `p1_glyph_quality.png`, `p1_subcells.png`, `p1_second_photos.png`.

### P2 — Atmosphere "Temple"  · M · shipped 2026-11-30

Goal: devotional mood instead of generic sci-fi.

- [x] God rays: slanted gaussian beams, parallax, depth falloff, dust motes inside beams.
- [x] Incense smoke: braided particle ribbon rising behind the idol.
- [x] Marigold petals: falling, rotating, depth-sorted.
- [x] Mandala backdrop: procedural rings/spokes, one slow rotation per loop.
- [x] Palette presets: `sindoor`, `marigold`, `ash`, `duotone`.
- [x] Preset `temple` (`look` + `presets/temple.json`) wiring all of the above.

Done when: three stills (one per image type) + a 6 s clip read as devotional, not cyber.
**Met mechanically:** `atmosphere.py` is unit-tested (identity, palette, loop seams,
timing), the engine integration is covered, and `presets/temple.json` renders. Final
devotional judgement remains the operator's review.

### P3 — Light & beat  · S–M · shipped 2026-11-30

Goal: the loop has a pulse the eye can follow.

- [x] Beat clock from BPM with accent on the first beat of each bar.
- [x] Travelling light front across the frame.
- [x] Tip flash + beat brightness spike.
- [x] Optional audio mode: `librosa` beat times; clear install error when absent.
- [x] All effects driven by one resolved `Beat` object on the render context.

Fixed BPM rounds to whole beats per clip, so the seam closes. Audio beat maps need a
one-shot `--reveal` and are rejected on a loop. **Met mechanically:** see `beat.py` and
`tests/test_beat.py`; the pulse is visible in the rendered verification clips.

### P4 — 2.5D camera  · M–L · shipped 2026-11-30 (model required)

Goal: stop feeling like a flat jpeg; feel filmed.

- [x] Depth estimation via ONNX Runtime (Depth Anything / MiDaS), cached per
      source-content + model hash in `depth_cache/`.
- [x] Layered parallax: per-cell depth offsets during camera moves.
- [x] Slight loop-safe orbit/tilt via depth warp.
- [x] Depth-of-field: cell blur by distance from the focus plane, behind a
      separate `--depth-defocus` gain (default 0 = sharp).
- [x] Config: `--depth on|off`, `--depth-strength` (default 0.25),
      `--depth-focus` (default 0.4), `--depth-defocus` (default 0 = sharp),
      `--depth-model`.

No model is bundled and nothing is downloaded: `--depth on` without a local ONNX model
is a concise pre-image error. A real-model A/B (`out/p4_ab/`) found the combined
parallax+defocus softer than flat; defocus is now separate and defaults to 0, and
depth stays opt-in. Measured cost ~13 ms/frame at 1080×1920 for sampling.

### P5 — Texture languages "Engraving"  · M · shipped 2026-11-30

Goal: a second, very different identity — temple woodcut/etching.

- [x] Hatch mode: cross-hatch density by luminance, angle by gradient.
- [x] Dither mode: ordered Bayer threshold.
- [x] Stipple mode: deterministic dot density.
- [x] Blend mode `glyph+hatch` and `--texture` / `--texture-amount`.
- [x] Duotone palettes (`duotone`, `ash`).
- [x] Preset `engraving` (`look` + `presets/engraving.json`).

**Met mechanically:** `texture.py` + tests; hatch/dither/stipple/glyph+hatch stills and a
6 s engraving clip were rendered for review.

### P6 — Reel packaging  · S–M · shipped 2026-11-30

Goal: export-ready without editing in another app.

- [x] Devanagari/mantra overlay with Noto/Nirmala/Mangal/DejaVu fallback.
- [x] Safe-area guides for IG (top 15 %, bottom 20 %), optional `--guides`.
- [x] Optional HUD/code strip (`--hud`), off by default.
- [x] Title fade and end-card variant (`--title`, `--end-card`).
- [x] Caption block `<stem>.caption.txt` (`--caption`).

Both styles share `overlay.py`; sidecars record the overlay settings and resolved fonts.
**Met:** packaged stills and clips render, and the caption file is written atomically.

### P7 — Batch & library  · M · shipped 2026-11-30

Goal: process the whole image set unattended.

- [x] GUI queue: add images/folder, remove, reorder, clear.
- [x] Render-preset dropdown in the main window and the batch dialog; per-run override.
- [x] Sequential batch with per-item progress, cancel, and JSON + CSV manifests.
- [x] Remember last output folder and recent images (`studio_settings.py`).
- [ ] Optional watch folder — not implemented; use **Add folder…** to queue the
      current contents.

Done when: five images render unattended and produce five valid mp4s + manifest.
**Met:** `tests/test_batch.py` renders five synthetic images through one `run_batch`
call and asserts five MP4s plus both manifests; the GUI dialog uses the same runner.

### P8 — Quality & robustness  · S · shipped 2026-11-30

- [x] Golden-frame tests (hash of a fixed frame per preset).
- [x] Friendly errors: missing ffmpeg / rembg / font / depth model / librosa; bad image.
- [x] Performance profile recorded per render (`performance` block: seconds, fps).
- [x] Output spec check (1080×1920, yuv420p, faststart, 30 fps) in the encoder.
- [x] Cutout-cache pruning/cleanup and transactional temporary-file cleanup.

The golden baseline is font/Pillow/NumPy-recorded and skips with a clear message on a
different environment instead of producing a false failure. **Met:** suite green.

### P9 — Package  · S · shipped 2026-11-30

- [x] `requirements.txt` / `requirements-optional.txt`, install notes, README.
- [x] Presets documented: `glyph`, `reveal`, `temple`, `engraving`, `neon`.
- [x] One-page workflow: `MAKE-A-REEL.md`.
- [x] Portable launcher: `ASCII Reel Studio.bat` with preflight.

Done when: a fresh machine can go from clone to first reel following the README. **Met:**
the one-pager plus `STUDIO.md` cover install, stills, previews, presets, packaging,
batch, and verification.

### P10 — Glyph look controls  · M · shipped 2026-11-24

Goal: make the glyph atmosphere and camera configurable without forking the engine.

- [x] Frozen `Look` config shared by engine, GUI, and tests (`look.py`).
- [x] Colour grammar (`#RRGGBB`, bytes, fractions, percentages, `off`).
- [x] Aura haze/pulse, light band, sparks, bloom, vignette, grain, flicker flags.
- [x] Camera `breath`/`pan`/`both`/`still`, zoom, pan x/y, integer pan cycles.
- [x] Loop-safe pan with automatic crop head-room; seamless at every duration.
- [x] `--glow off` master switch; built-in and saved looks (`--look`, `--list-looks`).
- [x] Sidecar `look` + `look_source`; defaults recorded truthfully.
- [x] GUI look row + edit dialog; glyph-only, thin over the CLI.
- [x] Tests: 182 passed, 183 run (1 headless-Tk skip); default frames byte-identical to the
      pre-change baseline (frames 0/5/11/17/22, seed 1234).
- [x] `STUDIO.md` flag reference and examples.

Done when: `--glow off`, pan, custom colours, and every preset render valid MP4s, and
a render with no look flags matches the old output exactly. **Met.**

### P11 — Glyph reveal intro  · M · shipped 2026-11-25

Goal: give glyph art the drawn-then-filled opening the line reveal has, with a reveal
whose duration is independent of the clip length.

- [x] `--reveal SECONDS` (0 = off) and `--focus FX,FY` on the glyph engine.
- [x] Radially resolved distance field from the focus; no per-frame random access cost.
- [x] Two-stage front: edge glyphs draw first, full coloured glyphs fill behind them.
- [x] Reveal completes in exactly `SECONDS`; frame `SECONDS*FPS` matches the normal frame.
- [x] Haze and grain ramp in with the reveal, so the opening starts black.
- [x] GUI **REVEAL INTRO** spinbox, glyph only, with early validation.
- [x] Sidecar `reveal` block (`seconds`, `focus`, `frames`, `seamless_loop`).
- [x] Tests: default reveal off, completion, focus order, invalid values, GUI flags.
- [x] `STUDIO.md` documentation and examples.

Done when: a 0.5 s reveal completes by 0.5 s in a clip of any length, the finish matches
the normal glyph frame exactly, and a render without `--reveal` is unchanged. **Met.**

---

## 5. Pattern parking lot (not scheduled)

- CRT scanlines / glitch bars / RGB split on beat.
- Matrix-rain background columns.
- Chromatic aberration pulse.
- Point-cloud billboard from a single photo (fake volume).
- Depth-based ambient occlusion / rim light.
- Braille *and* sextant subcell modes (if P1 keeps only one).
- Rune / Devanagari glyph ramps.
- Per-deity presets (Kali, Durga, Shiva, Ganesha).
- 3-up story format (motion / still / close-up).
- Auto thumbnail + cover frame selection.
- Music library + beat maps.

---

## 6. Technique notes

General rendering directions explored by the studio:

- Z-sorted per-cell composition with depth buffering.
- Alpha-mask silhouette outlines and directional edge glyphs.
- Two-scale bloom and vertical light streaks.
- Slanted light shafts with parallax, depth falloff, and dust.
- Depth-gated particles and travelling beat fronts.
- Optional source-code panels and palette skins.

These notes describe implementation directions only; the studio implementation remains original.

---

## 7. Decisions log

- 2026-11-23 — Photo-driven pipeline, not procedural 3D. Reels are photo → ASCII → mp4.
- 2026-11-23 — Baseline deps: numpy + Pillow + ffmpeg/ffprobe. OpenCV is required for line reveal;
  `rembg` remains optional (auto cut).
- 2026-11-23 — Default output: 1080×1920, 30 fps, 10 s, H.264 yuv420p, faststart.
- 2026-11-23 — `ascii_reel.py` is the engine; the GUI is a thin wrapper.
- 2026-11-23 — Second identity ships as a separate engine, `reveal_reel.py` (contour plot, then
  colour fill), not a mode inside `ascii_reel.py`; the GUI switches between the two scripts.
  Default line-reveal reels carry no text overlay; `--quote` is opt-in.
- 2026-11-24 — Line reveal is authored for a 7 s arc (trace 2.5 s, colour 2 s, shimmer 1.5 s);
  other lengths stretch that timeline proportionally. Glyph art keeps its 10 s loop.
- 2026-11-24 — Item 10 closed: shared transactional MP4+sidecar commits, versioned content-addressed
  EXIF-aware caches, duration-aware glyph loops, explicit one-shot reveal, seekable resolved contexts,
  GUI process-tree cancellation, safe-area fitting, complete reproducibility sidecars, and verified
  synthetic regression/performance baselines.
- 2026-11-24 — Glyph look is configuration, not code: `look.py` resolves a frozen `Look`; the engine
  reads it from `RenderContext`, the GUI emits only non-default flags, and the sidecar records the
  resolved values. Defaults stay the original float literals (A/B max pixel diff 0), pan uses whole
  `sin` cycles with an automatic crop zoom, and `--glow off` wins over individual glow flags.
- 2026-11-25 — Glyph reveal is a one-shot intro, not part of the loop: `--reveal 0.5` always completes
  in 0.5 s regardless of clip length (the line reveal's mistake was stretching its arc over the clip).
  It draws edge glyphs first, then fills colour behind them; `--reveal 0` keeps the seamless loop.
- 2026-11-25 — Glyph reveal with the `glowless` preset stays intentionally dim. Do not boost reveal
  brightness to compensate for `--glow off`; the preset is meant to look flat and unlit.
- 2026-11-30 — P0 shipped. Render presets are a separate versioned JSON layer
  (`render_preset.py`, `presets/`) applied as argparse defaults, so explicit flags win and a
  preset cannot choose the source, output, or preview path. `--still`/`--sheet` reuse the same
  resolved context, bypass FFmpeg, and write their own sidecar rather than pretending to be a
  video. Glyph still times wrap the seamless loop; one-shots clamp.
- 2026-11-30 — P1 shipped against the Auto-cut matte only (Black key has no matte).
  Defaults chosen after review: **braille 7×12** with silhouette, stable variation,
  and CLAHE all on. `--mode ramp` restores the ASCII-character identity, and
  `--cell-width`/`--cell-height` keep the anisotropic experiment available. CLAHE
  is gated so an empty black field never gains glyphs. Braille takes precedence
  over texture; texture flags override it.
- 2026-11-30 — Depth preprocessing is now model-aware: `auto` picks ImageNet-BGR
  for MiDaS filenames and ImageNet-RGB for Depth Anything; `--depth-preprocess`
  overrides it. Depth cache keys include the preprocessing mode.
- 2026-11-30 — Depth-of-field is no longer tied to parallax strength. The P4 A/B
  review found depth-on-with-defocus softer than depth-off, so `--depth-defocus`
  is separate and defaults to 0 (sharp). Operator decision: depth stays **off by
  default**; when enabled, parallax **0.25** and focus **0.4**; defocus is optional
  only. Depth remains opt-in in the GUI and CLI.
- 2026-11-30 — P2–P9 shipped as pure modules plus engine wiring: `atmosphere.py`,
  `beat.py`, `depth.py`, `texture.py`, `overlay.py`, `batch.py`, `studio_settings.py`.
  Defaults stay off, so a render with no new flags is unchanged; the new look fields live
  in the frozen `Look`, and the sidecar records every enabled effect.
- 2026-11-30 — Atmosphere and beat light are suppressed while a glyph reveal is active, so
  frame 0 stays black and the completion frame still matches a normal render exactly.
  Texture modes use a black duotone base for the same reason.
- 2026-11-30 — Depth is opt-in and model-driven only: no model means a clear error before
  image work. No depth model is bundled or downloaded. Audio beats require `librosa` and a
  one-shot `--reveal`; fixed BPM is the loop-safe path.
- 2026-11-30 — P7's optional watch folder is deliberately not implemented; "Add folder"
  queues the current contents, which keeps the batch runner deterministic. Five-image
  batch + manifest is covered by `tests/test_batch.py`.
- 2026-11-30 — P8 golden frames are keyed to the recorded font/Pillow/NumPy environment
  and skip elsewhere, avoiding false cross-machine failures. Each render sidecar now has
  a `performance` block.
- 2026-11-30 — P11.1 shipped. `studio_common.unique_output_path` protects the
  primary file, JSON sidecar, and caption. Single/GUI collisions use a
  `_YYYYMMDD-HHMMSS` suffix; batch queues reserve numbered `_002` names for
  duplicate stems. `--overwrite` and the GUI **Overwrite existing** checkbox are
  the only replacement paths, and preview frames include the reserved stem.
- 2026-11-30 — P12 shipped. `render_preset.py` v2 separates `render`, an
  explicit `look` snapshot, and `overlay`; v1 stays loadable. `preset_lab.py`
  renders labeled preset sheets and source × preset matrices with JSON/CSV
  manifests. The GUI **Gallery…** adds family/tag filtering, still preview,
  6 s audition, Save current, and Import.
- 2026-11-30 — P14/P15 shipped. `postfx.py` owns print (halftone/riso/xerox)
  and signal (scanlines/VHS/phosphor) stages. Print defaults off, so the
  canonical render is unchanged; `riso-kali`, `xerox`, `newsprint`, `blueprint`,
  `vhs-darshan`, and `phosphor` are v2 presets.
- 2026-11-30 — P16 shipped. `glyphsets.py` builds font ramps, procedural sextant
  tiles, and validated custom charsets; braille remains the default. Directional
  edges use the same atlas. `shade-soft` and `block-poster` ship.
- 2026-11-30 — P17 shipped core. `frame.py` adds plates, frames, typography
  sizing, and cover scoring; `--cover auto|SECONDS` writes `<stem>_cover.png`.
  `tarot-ink` and `film-strip` ship. The 3-up story export remains optional.
- 2026-11-30 — P18 shipped. `motion.py` adds loop-safe ambient and one-shot
  intro/outro accents; `darshan-open`, `signal-cut`, and `ash-close` ship.
- 2026-11-30 — P19 shipped core. `qa.py` adds frame warnings, draft sizing, and
  manifest summaries; `--draft` writes 360×640 video and matrix `--cover` writes
  per-cell cover stills. No multiprocessing.
- 2026-11-30 — P13 shipped as five v2 devotional presets using existing fields:
  `kali-yantra`, `sindoor-night`, `cremation-ash`, `marigold-dawn`,
  `copper-plate`. All keep depth off; `copper-plate` is the hatch/etching
  counterpoint.
- 2026-12-01 — P13 curation accepted. `kali-yantra` is black/gold geometry,
  `sindoor-night` deep sindoor duotone, `cremation-ash` ash duotone, and
  `marigold-dawn` copper-gold. `--saturation` and `--duotone` were added; both
  default off/1.35 so existing renders are unchanged.
- 2026-12-01 — P15 print curation accepted. `xerox`, `newsprint`, and
  `riso-kali` use `--print-invert auto`; `--print-background` controls paper
  masking. `riso-kali` uses red/gold plates, 9 px screens, 1.5 px registration.
  `blueprint` stays light-paper/dark-ink.
- 2026-12-01 — P16 curation accepted. `block-poster` uses solid `█` tiles,
  12×16 cells, gold/black duotone, no edge glyphs. `sextant-soft` was replaced
  by `shade-soft` (Unicode shade ramp, 16×16 cells, ash duotone). The sextant
  glyph set stays in code but is not shipped as a preset. `--glyph-edges`
  controls edge glyphs for packs.
- 2026-12-01 — P18 clip review accepted. `darshan-open` stays as-is;
  `signal-cut` shortened decrypt to 0.45 s; `ash-close` uses a steady aura,
  lower flicker, more grain/smoke, and a burn that settles. No shared code
  changes from those preset reviews.
- 2026-11-30 — The `studio/` package move is retired. The safety it aimed at already exists:
  shared infrastructure in `studio_common.py`, configuration in `look.py`, immutable
  `RenderContext` per engine, and a 4k-line suite. Renaming modules now would churn every import
  for no user-visible gain.
- 2026-12-02 — Preset snapshot close-out. Every v2 preset now stores all look
  fields explicitly; `tests/test_preset_lab.py` guards the invariant. P15
  per-preset review clips and P17's 3-up story export are deferred, and the
  former open decisions in `ROADMAP-V2.md` are resolved.
- 2026-12-03 — P20–P25 shipped. Catalog is **26 presets**: the original 18 plus
  `kalighat`, `tanjore`, `madhubani` (P21), `teletext`, `led-matrix` (P23),
  `aarti`, `parikrama` (P24), and `thermal-darshan` (P25). `pattachitra` was
  skipped as not distinct from Madhubani; `oscilloscope` was skipped as a
  duplicate of phosphor; cross-stitch/stained-glass were not attempted because
  thermal passed. P25 is a **GO with caveat**: the 0.52×1.00 Atkinson receipt
  reads at 360, but face and jewellery detail are small and benefit from zoom.
  P24's `aarti` thali/mandala ring is present but subtle at 360. P20/P21 were
  reviewed on the available Kali source only, not three deity photos. Final
  suite: **598 passed, 1 skipped** in 302.40 s.

---

## 8. Open questions

- Final palette: keep photo-derived, or adopt a fixed Kali palette with slight per-photo variation?
- Is there music? If yes, which tracks, and do we sync to them (P3)?
- Devanagari overlay: Sanskrit text in Sanskrit script, transliteration, or both?
- How many images in the eventual library, and do they all have clean/dark backgrounds?
- Target render time per reel (GPU available, or CPU-only)?
- Do we want a second identity (`engraving`) or one strong `temple` look?

---

## 9. Reel acceptance checklist

- [x] 1080×1920, 30 fps, H.264 yuv420p, `+faststart`.
- [x] **Glyph:** 8–15 s seamless loop (`t=0` matches `t=T`), unless `--reveal` turns the clip into a one-shot opening.
- [x] **Line reveal:** explicit one-shot arc (7 s default); no seamless-loop requirement.
- [ ] Subject readable in a still, without motion.
- [ ] Face and primary weapon legible at phone size.
- [x] Subject clear of the bottom 20 % (IG UI) and top 15 % with safe-area fitting enabled (the default).
- [x] File under ~30 MB.
- [x] Sidecar JSON written.

---

## 10. Code review action backlog · 2026-11-24

Added from the studio code review. Closed on 2026-11-24 after automated, real-render, failure-path,
cache-recovery, process-cleanup, performance, and independent audit verification.

Review baseline:

- Python compilation passed for both engines, the GUI, and `mask_test.py`.
- Six-frame smoke renders from both engines produced valid 1080×1920, 30 fps, H.264/yuv420p MP4s.
- Existing 10 s glyph and 7 s reveal outputs have the expected frame counts and `+faststart` layout.
- A forced ffmpeg output failure exposed a critical bug: both renderers exited 0 and printed `wrote`.

### P0 — Render correctness and data safety

- [x] **Make encoding transactional and propagate ffmpeg failures.**
  - [x] Centralize raw-frame encoding in a shared helper; check ffmpeg availability before rendering.
  - [x] Write to a temporary `.mp4` in the destination directory instead of overwriting the final file.
  - [x] Always close stdin and terminate/reap the child on exceptions or broken pipes.
  - [x] Check the encoder return code and exit nonzero with a concise error on failure.
  - [x] Verify the encoded output before atomically replacing the final MP4.
  - [x] Write sidecar JSON only after successful encoding.
  - References: `ascii_reel.py:315-331`, `reveal_reel.py:461-495`, `ascii_gui.py:496-508`.
  - Done when: a fake/real ffmpeg failure returns nonzero, prints no success message, preserves any
    previous MP4, leaves no success sidecar, and the GUI reports failure.

- [x] **Make cutout caches content-addressed and failure-safe.**
  - [x] Key cache files by source-content hash plus cutout algorithm/model version, not filename stem.
  - [x] Write cache images atomically and regenerate missing, corrupt, or incompatible entries.
  - [x] Avoid duplicate full-resolution fit images where the cached cutout can be reused directly.
  - [x] Add cache cleanup/size limits and consider locking for concurrent renders.
  - References: `ascii_reel.py:73-88`, `reveal_reel.py:83-98`, `ROADMAP.md:185`.
  - Done when: same-basename images, modified sources, and corrupt cache files cannot silently return
    the wrong subject or permanently break later renders.

- [x] **Define one duration and loop contract for each style.**
  - [x] Add real duration support to glyph rendering, or lock GUI glyph renders to whole 10 s loops.
  - [x] Drive camera, aura, light band, embers, and grain from the resolved duration.
  - [x] Make ember travel use integer cycles per loop and make the light band wrap or fade smoothly.
  - [x] Decide whether line reveal is a seamless loop or an explicit one-shot arc.
  - [x] Loop outro not required: line reveal is an explicit one-shot arc.
  - [x] Stretch the reveal intro with the authored timeline (`tt`), not real time (`t`).
  - [x] Update the acceptance checklist to be style-specific instead of requiring every reel to be an
        8–15 s seamless loop.
  - References: `ascii_reel.py:33,178-199,206-214,246-250`, `ascii_gui.py:226,395-431`,
    `reveal_reel.py:58-61,342-402`, `ROADMAP.md:246-265`.
  - Done when: default and custom final durations have no unintended animation jump, and arbitrary
    `--frames` values are treated only as smoke/preview renders unless they form complete loops.

- [x] **Harden GUI cancellation, window close, and subprocess cleanup.**
  - [x] Track pending cancellation so a click before `Popen()` cannot be lost.
  - [x] Terminate the entire renderer/ffmpeg process tree, wait with a timeout, and clean partial files.
  - [x] Add a close-while-rendering confirmation and cleanup handler.
  - [x] Distinguish user cancellation from renderer failure in status and logging.
  - References: `ascii_gui.py:441-469,554-556`.
  - Done when: cancelling or closing during render leaves no renderer/ffmpeg process or partial final MP4.

### P1 — Visual correctness and input handling

- [x] **Close reveal contours correctly.**
  - [x] Include the final-to-first segment in contour length, static rasterization, completed strokes,
        and partial-stroke plotting.
  - References: `reveal_reel.py:143-172,235-269`.
  - Done when: silhouette and tonal contours have no missing closing segment, including in partial draws.

- [x] **Guarantee the reveal colour front reaches the whole subject.**
  - [x] Derive the maximum front from the actual mask/canvas radial extent instead of fixed `1.55`.
  - [x] Test top, centre, bottom, and corner focus positions with subjects extending toward each edge.
  - References: `reveal_reel.py:357-360,418,425`.
  - Done when: every masked subject pixel reaches full colour for all allowed focus positions.

- [x] **Fix degenerate luminance normalization.**
  - [x] Keep available subject samples even when fewer than 200 cells pass the threshold.
  - [x] Handle `hi == lo` and near-zero ranges explicitly instead of relying on the denominator clamp.
  - [x] Add tests for tiny subjects, mostly black grids, uniform non-black images, and normal portraits.
  - References: `ascii_reel.py:218-220,301-306`.
  - Done when: tiny subjects retain tonal variation and uniform non-black images do not become blank glyph art.

- [x] **Apply EXIF orientation at every source entry point.**
  - [x] Use `ImageOps.exif_transpose` before conversion, resizing, background removal, preview analysis,
        or caching in both engines and the GUI.
  - [x] Bump the cutout cache-key version when orientation handling changes.
  - References: `ascii_reel.py:63-75`, `reveal_reel.py:83-85,429-432`, `ascii_gui.py:331-342`.
  - Done when: oriented phone JPEGs render and preview upright with focus coordinates applied to the
        displayed orientation.

- [x] **Validate CLI inputs and resolve GUI paths consistently.**
  - [x] Require finite values, positive duration, nonnegative frames, exactly two focus coordinates,
        `0 <= margin < 1`, valid contour levels, and ffmpeg's valid CRF range.
  - [x] Validate the output extension before starting the encoder.
  - [x] Resolve GUI input/output paths before validation, directory creation, command construction,
        and subprocess launch; do not rely on different working directories.
  - [x] Decode/validate the image before rendering and clear stale preview/metadata after analysis errors.
  - [x] Share GUI spinbox ranges with render validation constants.
  - References: `ascii_reel.py:279-288`, `reveal_reel.py:408-425`, `ascii_gui.py:211-226,331-410,451-454`.
  - Done when: invalid input produces a concise user-facing error before expensive processing, and the
    GUI reads/writes exactly the paths it validated.

### P2 — Reproducibility, performance, tests, and packaging

- [x] **Replace mutable renderer globals with a resolved render context.**
  - [x] Introduce a config/context dataclass containing static arrays, normalization, timing, seed, and
        all frame-affecting settings.
  - [x] Make frame rendering a pure function of `(frame_index, context)`.
  - [x] Add reset/seek support to `Pen`, or make its layer calculation stateless/random-access.
  - References: `ascii_reel.py:153-155,206-219`, `reveal_reel.py:180-183,208-254,342-345`.
  - Done when: stills and golden frames can be rendered at arbitrary times without replaying earlier frames.

- [x] **Make sidecars complete and truthful for both engines.**
  - [x] Add `--seed` and use the resolved seed everywhere; reveal now defaults to and records 7.
  - [x] Record requested timeline duration, derived frame count/duration, quote, normalization, cache/key
        versions, engine version, and relevant dependency versions.
  - [x] Write sidecars for glyph renders as well as reveal renders, only after successful output.
  - [x] Prefer a source hash/basename over an absolute local path where portability or sharing matters.
  - References: `reveal_reel.py:293-295,412-477`, `ascii_reel.py:279-335`, `ROADMAP.md:63-64`.
  - Done when: a sidecar plus source hash is sufficient to reproduce the render and matches actual settings.

- [x] **Reduce avoidable per-frame memory and CPU costs.**
  - [x] Generate ASCII grain directly as float32 instead of allocating a full float64 array per frame.
  - [x] Cache the final downsampled pen layer after tracing completes and reuse it during fill/shimmer.
  - [x] Precompute static aura/band coordinates and particle descriptors; avoid repeated RNG setup.
  - [x] Record render-time and peak-memory baselines before adding heavier effects.
  - References: `ascii_reel.py:206-272`, `reveal_reel.py:228-254`.
  - Done when: 1-frame, 6-frame, and full renders complete with lower peak memory and no visual regression.

- [x] **Add an automated regression suite.**
  - [x] Test encoder nonzero exits, early pipe closure, preserved previous output, and sidecar timing.
  - [x] Test cache collisions, source changes, corrupt cache entries, and EXIF orientation.
  - [x] Test analytic loop behaviour at `t=0` and `t=T`, plus arbitrary final durations.
  - [x] Test tiny/uniform images, reveal focus extremes, invalid arguments, and deterministic frame hashes.
  - [x] Test backward/random-access pen rendering once seek support exists.
  - [x] Rename `mask_test.py` or add a `main()` guard; importing it currently raises `IndexError`.
  - References: `mask_test.py:6-11`, `ROADMAP.md:83-84,179-187`.
  - Done when: the suite runs cleanly from a fresh checkout without command-line arguments or private images.

- [x] **Finish setup documentation, portability, and repository hygiene.**
  - [x] Add a root `requirements.txt` or `pyproject.toml`; separate required and optional dependencies.
  - [x] Document Python, ffmpeg/libx264, Tkinter, OpenCV for reveal, optional rembg, and first-run model download.
  - [x] Correct the roadmap statement that OpenCV is optional; reveal imports it unconditionally.
  - [x] Add studio install/launch/CLI instructions to the README or a linked `STUDIO.md`.
  - [x] Replace hardcoded Windows font paths with discovery/fallback or a bundled licensed font; otherwise
        state that the studio is Windows-only.
  - [x] Add `/out/`, virtualenv, test-cache, and build-output entries to `.gitignore`.
  - [x] Add launcher dependency/interpreter preflight with visible failure messages.
  - References: `.gitignore:1-2`, `README.md:31-33`, `ascii_reel.py:41-49`, `reveal_reel.py:24,42-50`,
    `ASCII Reel Studio.bat:2`, `ROADMAP.md:85,189-196,239`.
  - Done when: a fresh supported machine can install dependencies and produce a valid reel using only
    documented commands, without generated files being accidentally committed.

- [x] **Enforce or explicitly defer Instagram safe-area fitting.**
  - [x] Fit subjects inside an asymmetric content rectangle when safe-area compliance is required
        (currently top 15 %, bottom 20 %), rather than using the full canvas or one scalar margin.
  - [x] Expose safe-area/margin settings in the resolved config and sidecar.
  - References: `ascii_reel.py:63-70`, `reveal_reel.py:110-119`, `ROADMAP.md:268`.
  - Done when: rendered subjects satisfy the documented safe-area checklist or the checklist explicitly
    marks safe-area fitting as deferred.

### Item 10 performance record · 2026-11-24

Measured on the same 1236×1600 source photo, Python 3.11.9, NumPy 2.4.6, Pillow 13.0.0,
OpenCV 5.1.0, and FFmpeg 9.0.2/libx264. Peak RSS is sampled across the renderer/FFmpeg process tree;
full-render after values also record Windows peak working set where available.

| Style / frames | Before time | Before peak RSS | After time | After peak RSS |
| --- | ---: | ---: | ---: | ---: |
| Glyph / 1 | 1.25 s | 359 MB | 1.33 s | 200 MB |
| Glyph / 6 | 4.40 s | 393 MB | 3.61 s | 253 MB |
| Glyph / 300 | 240.71 s | 917 MB | 200.90 s | 780 MB (789 MB WS) |
| Reveal / 1 | 2.04 s | 484 MB | 2.32 s | 401 MB |
| Reveal / 6 | 6.30 s | 536 MB | 7.87 s | 461 MB |
| Reveal / 210 | 292.14 s | 1016 MB | 265.96 s | 931 MB (937 MB WS) |

The optimized full glyph MP4 is byte-identical to the pre-optimization full render
(SHA-256 `3d618704d526092fa1f2c5d073e6dd2a52d3d81d7ea825fde834e9521a590463`).
Reveal stills were reviewed after the contour-closing, front-extent, and safe-area fixes.

Final verification:

- `python -m unittest discover -s tests -q`: **150 run, 149 passed, 1 intentional headless-Tk skip**.
- Real FFmpeg integration: 1/6/custom-full/default-full renders; H.264, 1080×1920, yuv420p, 30 fps,
  frame counts, duration, and `+faststart` verified for both styles.
- Forced late encoder failure and early broken pipe: nonzero exit, no `wrote`, previous MP4/sidecar
  preserved, no new success sidecar or temporary MP4.
- Real rembg: same-basename separation, model/ONNX identity in the key, corrupt-cache regeneration,
  and post-download re-keying covered by synthetic regression plus real cache recovery.
- Real Windows GUI cancellation: renderer and child process terminated/reaped, partial temp removed,
  previous final MP4/sidecar preserved.
- EXIF-oriented, tiny-subject, uniform-image, invalid-argument, safe-area, deterministic/random-access,
  closed-contour, and reveal-focus-extreme checks passed.
- Launcher preflight passed with the validated interpreter; `mask_test.py` imports without arguments.
