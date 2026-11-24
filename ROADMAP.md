# Kali ASCII Studio — Roadmap

Photo → animated ASCII reel (1080×1920 · 30 fps · seamless loop) for Kali / deity imagery.
Working document: update it as milestones land. One milestone = one small project.

---

## 1. North star

A repeatable studio: pick a deity photo, pick a look, get an Instagram-ready reel whose
ASCII rendering feels deliberate (devotional, not "cyber"), and that can be batch-produced
across a whole image library.

Not a general-purpose video editor. Not a 3D scene builder. One photograph in, one loop out.

---

## 2. Current state (v0)

| File | Role |
| --- | --- |
| `ascii_reel.py` | Photo → ASCII frames → H.264 mp4. Duration, loop, effects. |
| `reveal_reel.py` | Photo → contour line art, plotted stroke by stroke, then colour floods in → mp4. |
| `ascii_gui.py` | Tkinter front-end: image, output folder, bg mode, style, length, render, log. |
| `ASCII Reel Studio.bat` | Double-click launcher. |

Working today:

- 1080×1920, 30 fps; 10 s default for glyph art, 7 s for line reveal.
- Grid 154×160 cells, 7×12 px cells, brightness ramp + Sobel edge glyphs.
- Per-image palette from the photo; tone stretch from the subject's own histogram.
- `--bg key` (black background) and `--bg auto` (rembg/u2net cutout, cached in `out/cut_cache/`).
- Aura pulse, drifting light band, embers, bloom, vignette, grain.
- GUI detects light/dark borders, preselects bg mode, shows aspect fit.
- Second style (`reveal_reel.py`): tonal contours read as pen strokes and plotted in
  order from the face outward, then a radial colour front (gold → mint → blue) floods
  through the drawing; shimmer, halo, bloom, bottom fade. No text overlay.
- Sidecar `<output>.json` for line-reveal renders.

Known limits:

- Edge glyphs are Sobel-on-luminance only; no silhouette pass from the matte.
- Flat 2D: no depth, no parallax.
- Two styles, no presets yet; no texture languages.
- Single image per run; no batch.
- No overlay text, no audio sync, no intro/outro.
- Renderer is one 400-line file; harder to extend safely.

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
8. **Every render writes a sidecar** `<output>.json` with preset, seed, and resolved params.
9. **Respect third-party rights.** Do not copy external code, artwork, or assets without permission.
10. **Definition of done per milestone:** stills + 6 s clip + GUI path + ROADMAP checkbox + one line in the decisions log.

Sizes: **S** ≤ ~2 h · **M** ≈ half day · **L** ≥ a day.

---

## 4. Milestones

### P0 — Foundations & tidy  · S · no dependency

Goal: make the codebase safe to grow before adding effects.

- [ ] Move our code into `studio/` (`cli.py`, `gui.py`, `config.py`, `source.py`, `sample.py`,
      `glyphs.py`, `effects.py`, `render.py`, `encode.py`). Keep entry points working.
- [ ] Config dataclass + `--preset` (JSON) + `--seed`; print resolved config at start.
- [ ] Sidecar JSON per render.
- [ ] `--still <t> --out x.png` and `--sheet` (3-up contact sheet).
- [ ] Smoke test: render 1 frame, 6 frames, full; mp4 spec check.
- [ ] `requirements.txt` (numpy, pillow, rembg optional, opencv optional).

Done when: an existing preset produces output visually identical to the current one, and
CLI + GUI still work through the new structure.

### P1 — Edge & glyph quality  · S–M · needs P0

Goal: the idol reads at a glance, especially face and jewellery.

- [ ] Silhouette outline pass from the cutout/alpha: neighbour test → `| - / \ _`,
      ~10–15 % dropout, picks the edge glyph only where it beats the Sobel choice.
- [ ] Stable hashed per-cell glyph variation (kills banding without flicker).
- [ ] Local contrast pass (CLAHE-like) on the cell luminance before glyph choice.
- [ ] Experiment: **braille subcells** (2×4 dots per char) behind `--mode braille`;
      compare face detail against the default ramp.
- [ ] Experiment: anisotropic cell (wider than tall) vs current.

Done when: side-by-side stills on two photos show a clear legibility gain and a default is chosen.

### P2 — Atmosphere "Temple"  · M · needs P1

Goal: devotional mood instead of generic sci-fi.

- [ ] God rays: slanted gaussian beams, parallax, depth falloff, dust glyphs inside beams.
- [ ] Incense smoke: curl-noise particle ribbon rising behind the idol.
- [ ] Marigold petals: falling, rotating, z-buffered.
- [ ] Mandala backdrop: procedural rings/petals drawn in glyphs, slow rotation.
- [ ] Palette presets: `sindoor`, `marigold`, `ash`, `duotone`.
- [ ] Preset `temple` wiring all of the above.

Done when: three stills (one per image type) + a 6 s clip read as devotional, not cyber.

### P3 — Light & beat  · S–M · needs P2

Goal: the loop has a pulse the eye can follow.

- [ ] Beat clock from BPM (default 60–80) with accent on the first beat of each bar.
- [ ] Travelling light front: brightness wave up the body / along the trident / across the base.
- [ ] Tip flash + short bloom spike at the wave end.
- [ ] Optional audio mode: analyse a track (librosa) → beat times; fall back to fixed BPM.
- [ ] All effects driven by the same beat object.

Done when: in a muted 6 s clip you can point at the pulse without being told.

### P4 — 2.5D camera  · M–L · needs P1

Goal: stop feeling like a flat jpeg; feel filmed.

- [ ] Depth estimation (Depth Anything / MiDaS, ONNX Runtime), cached per image.
- [ ] Layered parallax: depth-banded shifts during camera move.
- [ ] Slight orbit/tilt via depth warp (small angles only; no holes).
- [ ] Depth-of-field: blur by depth, focused on the face.
- [ ] Config: `--depth on|off`, strength, focus plane.

Done when: A/B against flat shows convincing depth without halos, and render time stays acceptable.

### P5 — Texture languages "Engraving"  · M · needs P1

Goal: a second, very different identity — temple woodcut/etching.

- [ ] Hatch mode: cross-hatch density by luminance, angle by gradient.
- [ ] Dither mode: ordered Bayer / blue-noise threshold.
- [ ] Stipple mode: dot density for stone, solid for gold/jewellery.
- [ ] Blend modes (glyph + hatch) and a `--texture` flag.
- [ ] Duotone/engraving palette.
- [ ] Preset `engraving`.

Done when: three texture variants on one photo, reviewed as a set; at least one is good enough to ship.

### P6 — Reel packaging  · S–M · needs P2

Goal: export-ready without editing in another app.

- [ ] Devanagari/mantra overlay: `काली`, `ॐ`, or one line of the Sahasranama
      (Nirmala UI / Noto Sans Devanagari), fade or assemble-in.
- [ ] Safe-area guides for IG (top 15 %, bottom 20 %), optional.
- [ ] Optional HUD/code strip (from ascii-lab's `panel()`), off by default.
- [ ] End card / title card variants.
- [ ] Caption block text file beside the mp4.

Done when: an export can be posted without opening a second tool.

### P7 — Batch & library  · M · needs P0

Goal: process the whole image set unattended.

- [ ] GUI: queue multiple images (add/remove/reorder).
- [ ] Preset dropdown + per-run preset override.
- [ ] Batch render with per-item progress and a summary manifest (CSV/JSON).
- [ ] Remember last folders; recent images.
- [ ] Optional watch folder.

Done when: five images render unattended and produce five valid mp4s + manifest.

### P8 — Quality & robustness  · S · ongoing

- [ ] Golden-frame tests (hash of a fixed frame per preset).
- [ ] Friendly errors: missing ffmpeg / rembg / font; bad image; full disk.
- [ ] Performance profile; target render time recorded per preset.
- [ ] Output spec check (1080×1920, yuv420p, faststart, 30 fps).
- [ ] Log rotation / cleanup for `cut_cache`.

Done when: tests green and a broken environment produces a clear message, not a traceback.

### P9 — Package  · S · last

- [ ] `requirements.txt`, install notes, short README for the studio.
- [ ] Presets documented (`temple`, `engraving`, `neon`, …).
- [ ] One-page "how to make a reel" for future you.
- [ ] Optional: bundle a portable launcher.

Done when: a fresh machine can go from clone to first reel following the README.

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
- 2026-11-23 — Baseline deps: numpy + Pillow + ffmpeg. `rembg` optional (auto cut), `opencv` optional.
- 2026-11-23 — Default output: 1080×1920, 30 fps, 10 s, H.264 yuv420p, faststart.
- 2026-11-23 — `ascii_reel.py` is the engine; the GUI is a thin wrapper.
- 2026-11-23 — Second identity ships as a separate engine, `reveal_reel.py` (contour plot, then
  colour fill), not a mode inside `ascii_reel.py`; the GUI switches between the two scripts.
  Line-reveal reels carry no text overlay.
- 2026-11-24 — Line reveal is authored for a 7 s arc (trace 2.5 s, colour 2 s, shimmer 1.5 s);
  other lengths stretch that timeline proportionally. Glyph art keeps its 10 s loop.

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

- [ ] 1080×1920, 30 fps, H.264 yuv420p, `+faststart`.
- [ ] 8–15 s, seamless loop (last frame → first frame).
- [ ] Subject readable in a still, without motion.
- [ ] Face and primary weapon legible at phone size.
- [ ] Subject clear of the bottom 20 % (IG UI) and top 15 %.
- [ ] File under ~30 MB.
- [ ] Sidecar JSON written.

---

## 10. Code review action backlog · 2026-11-24

Added from the studio code review. All items are open until fixed and verified.

Review baseline:

- Python compilation passed for both engines, the GUI, and `mask_test.py`.
- Six-frame smoke renders from both engines produced valid 1080×1920, 30 fps, H.264/yuv420p MP4s.
- Existing 10 s glyph and 7 s reveal outputs have the expected frame counts and `+faststart` layout.
- A forced ffmpeg output failure exposed a critical bug: both renderers exited 0 and printed `wrote`.

### P0 — Render correctness and data safety

- [ ] **Make encoding transactional and propagate ffmpeg failures.**
  - [ ] Centralize raw-frame encoding in a shared helper; check ffmpeg availability before rendering.
  - [ ] Write to a temporary `.mp4` in the destination directory instead of overwriting the final file.
  - [ ] Always close stdin and terminate/reap the child on exceptions or broken pipes.
  - [ ] Check the encoder return code and exit nonzero with a concise error on failure.
  - [ ] Verify the encoded output before atomically replacing the final MP4.
  - [ ] Write sidecar JSON only after successful encoding.
  - References: `ascii_reel.py:315-331`, `reveal_reel.py:461-495`, `ascii_gui.py:496-508`.
  - Done when: a fake/real ffmpeg failure returns nonzero, prints no success message, preserves any
    previous MP4, leaves no success sidecar, and the GUI reports failure.

- [ ] **Make cutout caches content-addressed and failure-safe.**
  - [ ] Key cache files by source-content hash plus cutout algorithm/model version, not filename stem.
  - [ ] Write cache images atomically and regenerate missing, corrupt, or incompatible entries.
  - [ ] Avoid duplicate full-resolution fit images where the cached cutout can be reused directly.
  - [ ] Add cache cleanup/size limits and consider locking for concurrent renders.
  - References: `ascii_reel.py:73-88`, `reveal_reel.py:83-98`, `ROADMAP.md:185`.
  - Done when: same-basename images, modified sources, and corrupt cache files cannot silently return
    the wrong subject or permanently break later renders.

- [ ] **Define one duration and loop contract for each style.**
  - [ ] Add real duration support to glyph rendering, or lock GUI glyph renders to whole 10 s loops.
  - [ ] Drive camera, aura, light band, embers, and grain from the resolved duration.
  - [ ] Make ember travel use integer cycles per loop and make the light band wrap or fade smoothly.
  - [ ] Decide whether line reveal is a seamless loop or an explicit one-shot arc.
  - [ ] If reveal must loop, add an outro that returns the final composite to the same black endpoint.
  - [ ] Stretch the reveal intro with the authored timeline (`tt`), not real time (`t`).
  - [ ] Update the acceptance checklist to be style-specific instead of requiring every reel to be an
        8–15 s seamless loop.
  - References: `ascii_reel.py:33,178-199,206-214,246-250`, `ascii_gui.py:226,395-431`,
    `reveal_reel.py:58-61,342-402`, `ROADMAP.md:246-265`.
  - Done when: default and custom final durations have no unintended animation jump, and arbitrary
    `--frames` values are treated only as smoke/preview renders unless they form complete loops.

- [ ] **Harden GUI cancellation, window close, and subprocess cleanup.**
  - [ ] Track pending cancellation so a click before `Popen()` cannot be lost.
  - [ ] Terminate the entire renderer/ffmpeg process tree, wait with a timeout, and clean partial files.
  - [ ] Add a close-while-rendering confirmation and cleanup handler.
  - [ ] Distinguish user cancellation from renderer failure in status and logging.
  - References: `ascii_gui.py:441-469,554-556`.
  - Done when: cancelling or closing during render leaves no renderer/ffmpeg process or partial final MP4.

### P1 — Visual correctness and input handling

- [ ] **Close reveal contours correctly.**
  - [ ] Include the final-to-first segment in contour length, static rasterization, completed strokes,
        and partial-stroke plotting.
  - References: `reveal_reel.py:143-172,235-269`.
  - Done when: silhouette and tonal contours have no missing closing segment, including in partial draws.

- [ ] **Guarantee the reveal colour front reaches the whole subject.**
  - [ ] Derive the maximum front from the actual mask/canvas radial extent instead of fixed `1.55`.
  - [ ] Test top, centre, bottom, and corner focus positions with subjects extending toward each edge.
  - References: `reveal_reel.py:357-360,418,425`.
  - Done when: every masked subject pixel reaches full colour for all allowed focus positions.

- [ ] **Fix degenerate luminance normalization.**
  - [ ] Keep available subject samples even when fewer than 200 cells pass the threshold.
  - [ ] Handle `hi == lo` and near-zero ranges explicitly instead of relying on the denominator clamp.
  - [ ] Add tests for tiny subjects, mostly black grids, uniform non-black images, and normal portraits.
  - References: `ascii_reel.py:218-220,301-306`.
  - Done when: tiny subjects retain tonal variation and uniform non-black images do not become blank glyph art.

- [ ] **Apply EXIF orientation at every source entry point.**
  - [ ] Use `ImageOps.exif_transpose` before conversion, resizing, background removal, preview analysis,
        or caching in both engines and the GUI.
  - [ ] Bump the cutout cache-key version when orientation handling changes.
  - References: `ascii_reel.py:63-75`, `reveal_reel.py:83-85,429-432`, `ascii_gui.py:331-342`.
  - Done when: oriented phone JPEGs render and preview upright with focus coordinates applied to the
        displayed orientation.

- [ ] **Validate CLI inputs and resolve GUI paths consistently.**
  - [ ] Require finite values, positive duration, nonnegative frames, exactly two focus coordinates,
        `0 <= margin < 1`, valid contour levels, and ffmpeg's valid CRF range.
  - [ ] Validate the output extension before starting the encoder.
  - [ ] Resolve GUI input/output paths before validation, directory creation, command construction,
        and subprocess launch; do not rely on different working directories.
  - [ ] Decode/validate the image before rendering and clear stale preview/metadata after analysis errors.
  - [ ] Share GUI spinbox ranges with render validation constants.
  - References: `ascii_reel.py:279-288`, `reveal_reel.py:408-425`, `ascii_gui.py:211-226,331-410,451-454`.
  - Done when: invalid input produces a concise user-facing error before expensive processing, and the
    GUI reads/writes exactly the paths it validated.

### P2 — Reproducibility, performance, tests, and packaging

- [ ] **Replace mutable renderer globals with a resolved render context.**
  - [ ] Introduce a config/context dataclass containing static arrays, normalization, timing, seed, and
        all frame-affecting settings.
  - [ ] Make frame rendering a pure function of `(frame_index, context)`.
  - [ ] Add reset/seek support to `Pen`, or make its layer calculation stateless/random-access.
  - References: `ascii_reel.py:153-155,206-219`, `reveal_reel.py:180-183,208-254,342-345`.
  - Done when: stills and golden frames can be rendered at arbitrary times without replaying earlier frames.

- [ ] **Make sidecars complete and truthful for both engines.**
  - [ ] Add `--seed` and use the resolved seed everywhere; reveal currently records 11 but uses 7.
  - [ ] Record requested timeline duration, derived frame count/duration, quote, normalization, cache/key
        versions, engine version, and relevant dependency versions.
  - [ ] Write sidecars for glyph renders as well as reveal renders, only after successful output.
  - [ ] Prefer a source hash/basename over an absolute local path where portability or sharing matters.
  - References: `reveal_reel.py:293-295,412-477`, `ascii_reel.py:279-335`, `ROADMAP.md:63-64`.
  - Done when: a sidecar plus source hash is sufficient to reproduce the render and matches actual settings.

- [ ] **Reduce avoidable per-frame memory and CPU costs.**
  - [ ] Generate ASCII grain directly as float32 instead of allocating a full float64 array per frame.
  - [ ] Cache the final downsampled pen layer after tracing completes and reuse it during fill/shimmer.
  - [ ] Precompute static aura/band coordinates and particle descriptors; avoid repeated RNG setup.
  - [ ] Record render-time and peak-memory baselines before adding heavier effects.
  - References: `ascii_reel.py:206-272`, `reveal_reel.py:228-254`.
  - Done when: 1-frame, 6-frame, and full renders complete with lower peak memory and no visual regression.

- [ ] **Add an automated regression suite.**
  - [ ] Test encoder nonzero exits, early pipe closure, preserved previous output, and sidecar timing.
  - [ ] Test cache collisions, source changes, corrupt cache entries, and EXIF orientation.
  - [ ] Test analytic loop behaviour at `t=0` and `t=T`, plus arbitrary final durations.
  - [ ] Test tiny/uniform images, reveal focus extremes, invalid arguments, and deterministic frame hashes.
  - [ ] Test backward/random-access pen rendering once seek support exists.
  - [ ] Rename `mask_test.py` or add a `main()` guard; importing it currently raises `IndexError`.
  - References: `mask_test.py:6-11`, `ROADMAP.md:83-84,179-187`.
  - Done when: the suite runs cleanly from a fresh checkout without command-line arguments or private images.

- [ ] **Finish setup documentation, portability, and repository hygiene.**
  - [ ] Add a root `requirements.txt` or `pyproject.toml`; separate required and optional dependencies.
  - [ ] Document Python, ffmpeg/libx264, Tkinter, OpenCV for reveal, optional rembg, and first-run model download.
  - [ ] Correct the roadmap statement that OpenCV is optional; reveal imports it unconditionally.
  - [ ] Add studio install/launch/CLI instructions to the README or a linked `STUDIO.md`.
  - [ ] Replace hardcoded Windows font paths with discovery/fallback or a bundled licensed font; otherwise
        state that the studio is Windows-only.
  - [ ] Add `/out/`, virtualenv, test-cache, and build-output entries to `.gitignore`.
  - [ ] Add launcher dependency/interpreter preflight with visible failure messages.
  - References: `.gitignore:1-2`, `README.md:31-33`, `ascii_reel.py:41-49`, `reveal_reel.py:24,42-50`,
    `ASCII Reel Studio.bat:2`, `ROADMAP.md:85,189-196,239`.
  - Done when: a fresh supported machine can install dependencies and produce a valid reel using only
    documented commands, without generated files being accidentally committed.

- [ ] **Enforce or explicitly defer Instagram safe-area fitting.**
  - [ ] Fit subjects inside an asymmetric content rectangle when safe-area compliance is required
        (currently top 15 %, bottom 20 %), rather than using the full canvas or one scalar margin.
  - [ ] Expose safe-area/margin settings in the resolved config and sidecar.
  - References: `ascii_reel.py:63-70`, `reveal_reel.py:110-119`, `ROADMAP.md:268`.
  - Done when: rendered subjects satisfy the documented safe-area checklist or the checklist explicitly
    marks safe-area fitting as deferred.
