# Make a reel in ten steps

One page for future you. Full flag reference: [STUDIO.md](STUDIO.md).

1. **Set up once.** Python 3.10+, FFmpeg with libx264, then
   `python -m pip install -r requirements.txt`. Add
   `requirements-optional.txt` only for Auto cut, audio beats, or depth.
2. **Pick one photo.** Black background → `--bg key`; ordinary photo → `--bg auto`
   (needs rembg on the first run).
3. **Pick an identity.** Glyph art loops; line reveal is a one-shot arc.
   Glyph defaults to braille 7×12 for face detail; add `--mode ramp` for ASCII
   characters. Render presets: `glyph`, `temple`, `engraving`, `neon`, `reveal`,
   plus the devotional pack `kali-yantra`, `sindoor-night`, `cremation-ash`,
   `marigold-dawn`, `copper-plate`; print/signal: `riso-kali`, `xerox`,
   `newsprint`, `blueprint`, `vhs-darshan`, `phosphor`; glyph/frame/motion:
   `shade-soft`, `block-poster`, `tarot-ink`, `film-strip`, `darshan-open`,
   `signal-cut`, `ash-close`. Looks: `default`, `temple`, `engraving`, `beat`,
   `neon`, `warm`, `cool`, `mono`, `glowless`.
   In the GUI, the **Glyph FX** block under the preview switches braille/ramp and
   enables depth with a model path. **Gallery…** browses presets by family/tag,
   previews a still, auditions 6 s, saves the current settings, or imports a preset.
4. **Review a still first.** `--still 3 -o out/still.png` writes one full-resolution
   PNG and a sidecar without touching FFmpeg. `--sheet` writes a three-up sheet at
   20/50/80 % of the timeline. To compare looks, use
   `python preset_lab.py photo.jpg --preset-sheet all -o out/looks.png`.
5. **Proof the motion.** Render a six-frame preview:
   `--frames 6 -o out/smoke.mp4`. The sidecar records `render_kind=preview`.
   Use `--draft` for a 360×640 quick look.
6. **Render the reel.** `--seconds 6` for a devotional preset, `10` for the
   glyph default (seamless loop), or `7` for line reveal (one-shot). Omit
   `--frames` for the full timeline. Reusing an output path is safe: the studio
   adds a timestamp instead of replacing the earlier file unless you pass
   `--overwrite` (GUI: **Overwrite existing**).
7. **Package it.** `--title`, `--end-card`, `--mantra`, `--hud`, `--guides`, and
   `--caption "..."` draw overlays and write `<stem>.caption.txt` beside the MP4.
8. **Check the output.** 1080×1920, H.264/yuv420p, 30 fps, `+faststart`, under
   ~30 MB. The encoder verifies all of these before the file is published.
9. **Batch the library.** In the GUI use **Batch queue…** (add images/folder,
   reorder, preset, start). Or drive `batch.run_batch` directly. Every batch
   writes `manifest.json` and `manifest.csv` next to the outputs. Batch mode
   caps the renderer plus its ffmpeg child at 30% of total machine CPU via a
   Windows Job Object from just after the renderer process is spawned (the
   small startup window before assignment is accepted); if the cap cannot be
   applied, the item still renders and a `warning: batch CPU cap ...` line is
   recorded in its manifest log and the batch dialog log.
10. **Reproduce later.** Keep the source photo and `<stem>.json` together. The
    sidecar records the resolved look, preset hash, seed, depth/texture/beat
    settings, overlays, dependency versions, and the files' hashes.

## Copy-paste defaults

```bash
# temple loop with packaging
python ascii_reel.py "photo.jpg" --preset temple --seconds 12 \
  --title "KALI" --mantra "काली" --caption "जय माँ" -o "out/temple.mp4"

# braille + depth (after downloading models/depth_anything_v2_small.onnx)
python ascii_reel.py "photo.jpg" --bg auto --depth on \
  --depth-model models/depth_anything_v2_small.onnx \
  --depth-strength 0.25 --depth-focus 0.4 -o "out/depth.mp4"

# engraving still for review
python ascii_reel.py "photo.jpg" --preset engraving --still 3 -o "out/engraving.png"

# compare six devotional looks before committing
python preset_lab.py "photo.jpg" --preset-sheet all -o "out/looks.png"

# devotional loop
python ascii_reel.py "photo.jpg" --preset kali-yantra --seconds 6 -o "out/kali.mp4"

# print identity and signal identity
python ascii_reel.py "photo.jpg" --preset riso-kali --seconds 6 -o "out/riso.mp4"
python ascii_reel.py "photo.jpg" --preset vhs-darshan --seconds 6 -o "out/vhs.mp4"

# glyph pack / frame / motion
python ascii_reel.py "photo.jpg" --preset shade-soft --still 3 -o "out/shade.png"
python ascii_reel.py "photo.jpg" --preset tarot-ink --still 3 -o "out/tarot.png"
python ascii_reel.py "photo.jpg" --preset darshan-open --draft -o "out/open.mp4"

# line reveal one-shot, with a quote and guides
python reveal_reel.py "photo.jpg" --preset reveal --guides \
  --mantra "जय माँ|काली" -o "out/line.mp4"
```

## Rules that keep it clean

- Glyph loops must complete whole motion cycles; `--reveal`, `--title`, and
  `--end-card` intentionally turn a clip into a one-shot.
- Audio beat maps need a one-shot `--reveal`; fixed `--bpm` stays loop-safe.
- Depth needs a local ONNX model; no model means a clear error, never a fake
  flat fallback.
- Use `out/` for generated media; it is git-ignored.
