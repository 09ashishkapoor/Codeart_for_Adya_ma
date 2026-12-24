# Kali ASCII Studio — Roadmap v2 (plan)

Status: **personal-use plan; P11.1 through P19 core shipped 2026-11-30, preset curation accepted 2026-12-01, preset snapshot close-out 2026-12-02; P20–P25 shipped 2026-12-03. Shipped catalog: 26 presets.**
This is the forward-looking plan for a single-operator local studio. There is no
publication or licensing plan. `ROADMAP.md` remains the shipped-history record
and the working agreement.

---

## 1. Why this plan

The current app is a repeatable photo → reel pipeline with one strong identity:
braille glyphs, temple atmosphere, depth/beat/texture, packaging, and batch.
This is a personal tool, not a product. The next risk is not competition; it is
**running out of distinct, art-directed looks for your own photo library**.

Research points the same way:

- General ASCII tools compete on *modes and live editing*: 15 render modes and
  13 post-FX in `sick-af-ascii-art`; 12 themes and six glyph modes in
  `Atelier ASCII`; a frame timeline and custom palettes in `ASCII Motion`.
- The strongest visual differentiators are **print/analog identities**:
  risograph spot inks, halftone screens, xerox toner, paper grain, and
  registration error. `halftone.tools` ships exactly this stack; the Risograph
  style guide gives concrete 1080p parameters.
- Motion vocabulary is rich in `TerminalTextEffects` (37 effects, easing,
  ordering), but most of it is text-entry animation, not a reel identity.
- Braille is now table stakes: `ascii-image-converter` (3.6k stars) and `chafa`
  (5.4k stars) both ship braille and dithering; `chafa` also exposes symbol
  maps. Braille alone will not differentiate.
- The community repeatedly asks for **themes, palettes, effects, and export**,
  not a new renderer. The 134-point `ASCII Motion` launch is the clearest signal.

**Conclusion:** focus on curated design presets, print/analog post-processing,
and batch audition — not on becoming a timeline editor.

---

## 2. Stance: personal studio

Built for one operator: your photos, your taste, your machine. No accounts, no
telemetry, no marketplace, no support burden, no publishing checklist.

### Personal-use filter

| Do | Skip |
| --- | --- |
| Fast preset audition on one photo | Onboarding, tours, tutorials |
| Batch the library unattended | Multi-user settings, cloud sync |
| Deterministic, re-runnable renders | Analytics, telemetry, crash reporting |
| Local files and plain JSON | Accounts, database, server |
| Experiments that are fun to try | Marketplace, plugin API, mobile app |
| Small curated preset packs | A 30-filter dropdown |

### Is

- A **preset-driven reel studio** for devotional/deity imagery.
- A deterministic, batchable pipeline: one photo in, one finished reel out.
- An art-directed system: 2–3 inks, one dominant texture, one motion idea.
- A tool that can show six looks on one photo before committing to a render.

### Is not

- A frame-by-frame ASCII editor or timeline (ASCII Motion, Durdraw own that).
- A webcam/live terminal toy.
- A 3D voxel/point-cloud scene builder.
- A 20-filter app. Presets are curated packs, not a filter dump.
- A cloud/account product.

### Success test

For any new preset: **at phone size, the face and primary weapon are legible,
the reel reads as deliberate, and the loop seam is invisible.** If not, it does
not become a preset.

---

## 3. Research findings

| Source | What it proves | What to borrow | What not to copy |
| --- | --- | --- | --- |
| [`chafa`](https://github.com/hpjansson/chafa) (5.4k★, LGPL) | Symbol maps and dithering are core terminal-art controls. | Glyph packs beyond braille; dithering before symbol choice. | Terminal/ANSI renderer, C implementation. |
| [`ascii-image-converter`](https://github.com/TheZoraiz/ascii-image-converter) (3.6k★, Apache-2.0) | Braille plus `--dither` is a standard expectation. | Dither-to-braille and threshold control. | Go CLI, GIF pipeline. |
| [`sick-af-ascii-art`](https://github.com/vb-tyagi/sick-af-ascii-art) (MIT) | A feature-rich benchmark: 15 modes, 13 post-FX, color pipeline before glyph selection. | A real post-FX stage and explicit effect stack. | 15 modes and a browser editor. Small project; treat as a feature survey, not a popularity claim. |
| [`Atelier ASCII`](https://github.com/D1R0/Atelier-ASCII) (MIT) | Twelve screen themes (Paper, Sepia, Riso, Phosphor, Terminal, Thermal, Cyberpunk, Synthwave, Rainbow, custom); shape-matched glyphs; hand-edit + export. | Theme-first presets; shape matching; print/signal families. | Editor, accounts, web export. |
| [`TerminalTextEffects`](https://github.com/ChrisBuilds/terminaltexteffects) (4.3k★, MIT) | 37 effects, easing, path/scene animation, ordering by rows/columns/rings/spirals. | A small motion vocabulary for intros/outros and title cards. | Full text-effect engine, per-character editing. |
| [`ASCII Motion`](https://www.reddit.com/r/ASCII/comments/1ocp6bc/a_new_tool_for_animating_asciiansi_art/) (134 points) | Demand for custom palettes, animation, effects, video import/export. | Palette-first preset browsing and a quick audition loop. | Timeline, onion skin, cloud projects. |
| [`GridForm`](https://www.reddit.com/r/generative/comments/1mwo5vo/i_recently_built_gridform_v1_a_tool_that/) (r/generative) | ASCII patterns are being used in graphic/motion design. | Pattern/plate backgrounds and high-quality still export. | Mouse-driven pattern toy. |
| [`halftone.tools`](https://www.reddit.com/r/posterdesign/comments/1u6lflc/i_made_a_free_browserbased_poster_texture_design/) | Print stack: CMYK/ordered/error-diffusion halftone, riso separations with misregistration and paper grain, xerox toner, pixel sorting, chromatic aberration, effect stacking. | Riso/xerox/newsprint/blueprint as first-class looks. | Browser effect-stacking UI. |
| [Risograph style guide](https://github.com/BintzGavin/helios/blob/main/skills/design/motion-styles/references/styles/risograph.md) (MIT adaptation) | Concrete 1080p recipe: 2–3 inks, paper `#F4EEE2`, 7–9 px halftone, 15°/75°/0° screens, 1–3 px misregistration, overprint. | A precise `riso-kali` recipe and test thresholds. | Copying code/assets; write original NumPy/Pillow code. |
| [Dithering trend write-up](https://ohdith.com/blog/the-dithering-renaissance) | Dithering is being used as a deliberate aesthetic, not only a compression workaround. | 1-bit/xerox and halftone families. | Trend-chasing for its own sake. |

### Community signal

- The `ASCII Motion` launch (134 points, 2025-10-21) lists custom palettes,
  animated effects, dithering, distortion, and export as the draws.
- `ASCII Studio` (23 points) and `GridForm` (16 points) show sustained interest
  in accessible ASCII creation and pattern export.
- Real-time/webcam tools exist; they are not our audience. Our audience is a
  batch library of deity photos that must look consistent.

### The gap we can own

None of the surveyed tools ship **curated devotional presets + deterministic
batch + preset audition sheets**. That is the useful edge for this library.
P20/P21 pushes it into Indian devotional print heritage; P22/P23 adds one
controlled textmode guest, not a second renderer.

---

## 4. Preset architecture v2

### Why v1 is not enough

`render_preset.py` v1 can set render arguments and reference a look **by name**
(`"look": "temple"`). A design preset needs to bundle:

- glyph mode and glyph pack,
- texture/print/paper/ink settings,
- atmosphere and beat values,
- overlay/frame/typography,
- duration, seed, background, safe area,
- metadata for the gallery (`family`, `tags`, `intent`).

It also must not silently drift when a default changes.

### Schema sketch

```json
{
  "version": 2,
  "name": "riso-kali",
  "style": "glyph",
  "family": "print",
  "tags": ["riso", "kali", "poster"],
  "intent": "zine cover / carousel still",
  "requires": {"fonts": [], "depth_model": false},
  "render": {
    "seconds": 10,
    "seed": 1234,
    "margin": 0.06,
    "safe_area": true,
    "bg": "auto",
    "crf": 18,
    "focus": [0.5, 0.36]
  },
  "look": {
    "mode": "braille",
    "texture": "ramp",
    "palette": "",
    "glow": "off",
    "camera": "still",
    "bpm": 0,
    "print": "riso",
    "paper": "#F4EEE2",
    "inks": ["#0078BF", "#FF48B0", "#FFE800"],
    "screen_period": 8,
    "screen_angles": [15, 75, 0],
    "misregistration": 2
  },
  "overlay": {
    "title": "",
    "mantra": "",
    "guides": false
  }
}
```

Rules:

1. **v2 shipped presets store an explicit look snapshot**, not a look name.
   Future default changes cannot alter a shipped preset.
2. v1 presets remain loadable; they resolve against current look defaults and
   are recorded as `preset_version: 1`.
3. Unknown keys are an error (same strict behavior as v1).
4. The sidecar records preset name, file hash, schema version, and the resolved
   look/print/overlay values.
5. No preset may set source, output, preview directory, or download a model.

### New commands / GUI

- `--preset-sheet NAME[,NAME...]` — one labeled sheet on one photo, fixed
  `--still 3`, panels at 360×640, 3 columns. `--preset-sheet all` renders every
  shipped preset. This is the primary review artifact.
- `--presets a,b,c` — explicit list for a matrix.
- `--matrix OUTDIR` (batch) — `<stem>__<preset>.mp4` and one manifest with a row
  per source × preset.
- GUI **Preset gallery**: family filter, tags, thumbnail/still, “Audition 6 s”,
  “Save current as preset…”, “Import preset…”.
- “Save current as preset” writes a v2 file with every non-default value made
  explicit; no hidden inheritance.

---

## 5. Preset catalog (proposed)

Names are working titles. Each ships only after a still sheet and a 6 s clip.
Recipes below are proposals. Curation may retune them; the shipped values in `presets/*.json` and the curation entries in `ROADMAP.md` are authoritative.

### Pack I — Devotional (P13, existing fields only)

| Preset | Recipe | Why it exists |
| --- | --- | --- |
| `kali-yantra` | Braille; mandala 0.7; sindoor palette; rays 0.35; smoke 0.2; 66 bpm; slow breath; gold spark accent. | Signature symmetrical Kali look; geometry over glow. |
| `sindoor-night` | Braille; deep sindoor/black; rays 0.5; smoke 0.45; no mandala; high vignette; 58 bpm. | Close portrait, intimate, no set dressing. |
| `cremation-ash` | Braille/ash duotone; heavy smoke; ember sparks; still camera; 0 bpm; high contrast. | Ascetic/ghat mood; motion only from smoke and embers. |
| `marigold-dawn` | Braille; marigold palette; petals 28; rays 0.6; soft bloom; 72 bpm breathe. | Warm, offering-like counterpoint to the dark looks. |
| `copper-plate` | Hatch/engraving; copper duotone via explicit colours; still camera; no glow; heavier grain. | Museum plate / woodcut identity; no neon. |

### Pack II — Print & Signal (P15, after P14)

| Preset | Recipe | Why it exists |
| --- | --- | --- |
| `riso-kali` | Braille or ramp; 3 spot inks on warm paper; 8 px halftone; 15/75/0°; 1–3 px misregistration; overprint; static plates. | Zine/gig-poster identity; hand-made, not digital. |
| `xerox` | 1-bit toner; edge erosion; paper grain; high contrast; black only. | Photocopied devotional pamphlet; cheap and direct. |
| `newsprint` | Mono halftone on warm newsprint; low contrast; no glow. | Editorial/contact-sheet look for carousels. |
| `blueprint` | Cyanotype paper; white/cyan ink; technical grid; small HUD annotation. | Diagram/reliquary look; good for weapon/detail slides. |
| `vhs-darshan` | Braille; scanlines; RGB split; tracking band; timecode HUD; grain. | One signal look, used sparingly. |
| `phosphor` | Green monochrome; scanlines; bloom; terminal HUD. | Terminal/CRT identity without full glitch. |

### Pack III — Glyph & Frame (P16/P17)

| Preset | Recipe | Why it exists |
| --- | --- | --- |
| `shade-soft` | Shade-block ramp; ash duotone; no texture. | Softer, coarse tone than braille without edge wires. |
| `block-poster` | Half/full blocks; two colours; no glow; bold scale. | Poster/carousel cover that reads at thumbnail size. |
| `tarot-ink` | Ramp/hatch; sepia ink; ornamental frame; title; slow zoom. | Devotional card / tarot-adjacent packaging. |
| `film-strip` | Braille/ramp; sprocket frame; timecode HUD; grain. | “Found footage” reel identity. |

### Pack IV — Devotional Print Heritage (P20/P21, shipped 2026-12-03)

The only lane no surveyed tool owns: Indian devotional print translated into
flat inks, contour, and paper. All four are procedural looks, not scanned
artwork; three ship as “inspired by”, and `pattachitra` was skipped because it
was not distinct from Madhubani at thumbnail size.

| Preset | Recipe | Why it exists |
| --- | --- | --- |
| `kalighat` | Black contour; flat vermilion/ochre/indigo on paper; no glow; still or breath; 2 inks + paper. | Kali-temple print lineage; bold outline and plain ground. |
| `tanjore` | Deep red/green field; gold leaf; jewel dots; gold frame; static; 2 inks + gold. | Deity panel/gold-leaf identity; jewellery over glow. |
| `madhubani` | Double-line contour; hatch fill; earth pigments; floral border; flat colour. | Mithila deity painting; dense pattern and no empty space. |
| `pattachitra` | Strong line; brilliant flats; cloth grain; ornate border. | **Skipped** — not distinct from Madhubani at thumbnail size. |

### Pack V — Textmode Heritage (P22/P23, shipped 2026-12-03)

Structured, palette-locked display art — not another glitch preset.

| Preset | Recipe | Why it exists |
| --- | --- | --- |
| `teletext` | 80×50 teletext-inspired cells for portraits; 8 colours; 2×3 mosaics; header/footer; scanlines. | Broadcast textmode identity; 40×24 is title-card only. |
| `led-matrix` | Portrait dot grid (160×284 shipped); amber/red; multiplex scan. | Temple-signage LED panel identity. |
| `oscilloscope` | Green vector traces; grid; beam decay; no raster fill. | **Skipped** — duplicate of `phosphor`. |

### Pack VI — Motion II (P24, shipped 2026-12-03)

| Preset | Recipe | Why it exists |
| --- | --- | --- |
| `aarti` | Warm flame flicker; circular thali light sweep; ember drift; 6 s loop. | Ritual light, one authored motion idea. |
| `parikrama` | Slow orbit/pan; integer cycles; loop-safe. | Circumambulation without a timeline. |

### Pack VII — Craft/paper spike (P25, shipped 2026-12-03, gated GO)

One experiment, not a pack. Thermal ships first; the others are fallbacks.

| Preset | Recipe | Why it exists |
| --- | --- | --- |
| `thermal-darshan` | 1-bit Atkinson; 0.52×1.00 narrow/tall roll; thermal fade; timestamp/barcode; paper texture. | Receipt-printer artefact; still or slow reel. |
| `cross-stitch` | DMC palette; X stitches; Aida grid; hoop frame. | Craft translation; still-first. |
| `stained-glass` | Lead lines; jewel flats; backlit bloom. | Devotional glass; still-first, highest cost. |

### Catalog budget

Current shipped: **26 presets** — the original 18, plus `kalighat`, `tanjore`,
`madhubani` (P21), `teletext`, `led-matrix` (P23), `aarti`, `parikrama` (P24),
and `thermal-darshan` (P25). `pattachitra` and `oscilloscope` were skipped; the
cross-stitch/stained-glass fallbacks were not attempted because thermal passed.
Hard cap: 28. Archive an old experiment before exceeding it; the two remaining
slots stay open for a future curation review.

### Explicit non-goals for the catalog

- Matrix rain, voxel/point-cloud, datamoshing as a preset: they fight the
  devotional identity and repeatability.
- More than one glitch preset. Signal is a guest, not the brand.
- Generic “cyberpunk” colour presets; `neon` already covers that lane.
- Full 40×24 teletext for portraits; use 80×50, or reserve 40×24 for title cards.
- Claiming an authentic reproduction of Kalighat, Tanjore, Madhubani, or
  Pattachitra; these are inspired-by procedural looks.
- More than one craft experiment at a time; P25 is a spike with a go/no-go gate.

---

## 6. Milestones

### P11.1 — Never overwrite an output · S · shipped 2026-11-30

Goal: rendering the same source twice must never destroy the earlier reel.

- [x] One collision-safe output resolver used by CLI, GUI, batch, stills,
      sheets, sidecars, and captions.
- [x] Default collision behavior: append `_YYYYMMDD-HHMMSS` (single renders);
      batch uses `_002`, `_003`, … so a queue scans in order.
- [x] Overwriting is explicit: `--overwrite` in the CLI, **Overwrite existing**
      in the GUI. Without it, existing outputs, sidecars, and captions force a
      unique stem.
- [x] Batch reserves a unique target per queued item before rendering, so
      duplicate stems from different source folders cannot collide.
- [x] The GUI hint shows the resolved unique filename.
- [x] Cover video, `--still`, `--sheet`, caption `.txt`, sidecar `.json`, and
      previews all follow the reserved stem; preview frames include that stem.
- [x] Tests: same source rendered twice yields two files with distinct sidecars;
      duplicate batch stems yield two outputs; explicit overwrite still works;
      no normal-path regression.

**Done when:** two consecutive renders of the same source produce
`cover_ascii.mp4` and `cover_ascii_20261130-153012.mp4` (or a later timestamp),
both sidecars resolve correctly, and no code path silently replaces an existing
reel. **Met.**

### P12 — Preset Lab · M · shipped 2026-11-30

Goal: make presets expressive, reviewable, and batchable before adding looks.

- [x] `render_preset.py` v2: `render`, `look` snapshot, `overlay`, `family`,
      `tags`, `intent`, `requires`; strict validation; v1 compatibility.
- [x] `preset_lab.py --preset-sheet` labeled contact sheet; `--presets` list;
      `--matrix OUTDIR` with `<stem>__<preset>.mp4`, `matrix.json`, and
      `matrix.csv`.
- [x] Sidecar: preset name/file, SHA-256, schema version, resolved look.
- [x] Tests: v1 and v2 load, unknown-key rejection, preset-sheet/matrix
      planning, duplicate stems, default render byte-identical.
- [x] GUI gallery: family/tag filter, still preview, Audition 6 s,
      Save current as preset, Import preset.

**Done when:** one photo renders a 3×2 preset sheet, a 2×3 matrix produces six
valid MP4s, a v2 preset reloads identically, and no preset changes the default
render. **Met.** The GUI gallery provides filtering, still preview, a 6 s audition,
Save current, and Import; `preset_lab.py` remains the batch/review surface.

### P13 — Devotional Pack I · S–M · shipped 2026-11-30

Goal: immediate preset value with no new renderer code.

- [x] Ship `kali-yantra`, `sindoor-night`, `cremation-ash`, `marigold-dawn`,
      `copper-plate` as v2 presets with full look snapshots.
- [x] Still sheet via `preset_lab.py`; 6 s clip path verified with the same
      preset files.
- [x] Tag each preset; document intent and phone-size check.
- [x] No new dependencies; depth remains off in all five.

**Done when:** all five read as distinct at phone size, faces stay legible, and
each loops seamlessly at its chosen BPM. **Met.** Final devotional set:
`out/review/devotional_final_duotone.png`.

### P14 — Print & Paper stage · L · shipped 2026-11-30

Goal: a post-processing stage that turns glyphs into printed ink, not a filter
that replaces glyphs.

- [x] New `postfx.py`, applied after glyph/reveal composite and before overlay.
- [x] Paper/ink model: 1–3 inks, paper colour, overprint, grain.
- [x] Modes: `halftone`, `riso`, `xerox`.
- [x] Riso parameters: 4–16 px screen, per-plate angles, 1–3 px misregistration,
      overprint; deterministic seeded paper.
- [x] Xerox parameters: threshold, toner erosion, edge roughness.
- [x] Loop-safe: static paper by default; optional integer-period boil.
- [x] `--print`, `--paper`, `--inks`, `--screen-period`, `--screen-angles`,
      `--misregistration`, `--print-grain`, `--print-boil`; sidecar records all.
- [x] Tests: plate count ≤ 3 + paper; deterministic twice; no default change;
      loop seam; encoder-compatible output.

**Done when:** a riso still shows distinct angled screens, visible overprint and
1–3 px misregistration; a 6 s clip survives H.264 chroma without mud; the
default render is pixel-identical. **Met.**

### P15 — Design Pack II · M · shipped 2026-11-30 (core)

Goal: ship the print and signal presets on top of P14.

- [x] `riso-kali`, `xerox`, `newsprint`, `blueprint`.
- [x] Signal effects: scanlines, RGB split, tracking band; `vhs-darshan`,
      `phosphor`.
- [x] Still sheets; 6 s clip path through the normal renderer.
- [x] Document ink/paper recipes and the 4:2:0 caveats.
- [ ] Separate 6 s review clip for every print/signal preset (review artifact,
      not code) — **deferred 2026-12-02**; print/signal looks were approved from
      the still sheet.

**Done when:** six presets render, each uses at most three inks plus paper (or
one phosphor signal), and the batch matrix can produce them unattended.
**Met.** Final review sheet: `out/review/print_final2.png`.

### P16 — Glyph packs · M · shipped 2026-11-30

Goal: more than one Unicode texture without losing the braille default.

- [x] `--glyph-set braille|sextant|blocks|shade|dense|runes|devanagari|custom`.
- [x] Directional edge glyphs from the same atlas (vertical/diagonal/horizontal).
- [x] `--braille-dither` / threshold control before dot packing.
- [x] Custom charset file; validate nonempty/duplicate/missing glyphs; clear
      error for missing glyphs.
- [x] Ship `shade-soft`, `block-poster`.
- [x] Braille 7×12 remains the default; no default frame change.

**Done when:** shade and block stills read correctly at 1080×1920, custom
charsets fail cleanly, and the default braille render is unchanged. **Met.**
`shade-soft` replaced the experiment; the sextant glyph set remains available
in code without a shipped preset.

### P17 — Frames, plates & type · M · shipped 2026-11-30 (core)

Goal: reels look composed, not just processed.

- [x] `frame.py` / overlay extension: `none|yantra|film|deco|torn-paper`;
      optional paper/temple/void background plate behind the cutout.
- [x] Typography presets: display, editorial, devanagari, mono sizing.
- [x] Cover-frame selection: `--cover auto|SECONDS` by sharpness/centre score;
      still export for carousel.
- [ ] 3-up story export (motion / still / close-up), optional — **deferred
      2026-12-02**; one reel plus `--cover` is the current format.
- [x] Ship `tarot-ink`, `film-strip`.
- [x] Font fallback: no bundled fonts; resolved fonts recorded.

**Done when:** a framed still survives the IG safe area, the title is legible at
phone size, and cover selection picks a non-blank, sharp frame. **Met.**

### P18 — Motion accents · M · shipped 2026-11-30

Goal: one authored motion idea per preset, loop-safe or explicitly one-shot.

- [x] Intro/outro accents: `beam-sweep`, `ember-burst`, `decrypt`, `burn`.
- [x] Ambient accents: `drift`, `scan`, `pulse`.
- [x] Loop-safety: ambient endpoints equal; one-shot accents zero at 0/1 and
      record position/duration in the sidecar.
- [x] Ship 3 motion presets (`darshan-open`, `signal-cut`, `ash-close`).
- [x] No per-character text editor, no timeline.

**Done when:** each accent completes (or loops) exactly at the declared time,
frame 0 is black for reveals, and the completion frame matches the normal frame.
**Met.** Six-second clips and contact sheets were reviewed; `signal-cut` was
shortened to a 0.45 s decrypt and `ash-close` was stabilised so the burn settles.

### P19 — QA & performance guardrails · S–M · shipped 2026-11-30 (core)

Goal: catch bad outputs before batch, only if the library gets large enough to
make silent failures annoying.

- [x] Draft mode: 360×640 video, `--draft`; final specs unchanged.
- [x] Warnings for blank/low-contrast frame, subject outside safe area, missing
      font, preset hash mismatch, and preset requiring a model.
- [x] Cover/thumbnail export in the matrix manifest; matrix summary.
- [x] Performance block remains per render; no multiprocessing added.
- [x] Tests for warning conditions and draft spec.

**Done when:** a bad preset/source produces a warning instead of a silent bad
reel, and a matrix manifest names every output plus its cover. **Met.**

### Execution order (P20–P25)

| Step | Milestone | Depends on | Gate |
| --- | --- | --- | --- |
| 1 | P20 Devotional print stage | — | default unchanged; flat/gold/contour tests |
| 2 | P21 Devotional Print Pack | P20 | phone-size face/weapon pass |
| 3 | P22 Textmode stage | — | 80×50 beats 40×24; default unchanged |
| 4 | P23 Textmode Pack | P22 | distinct from `vhs-darshan`/`phosphor` |
| 5 | P24 Motion II | — | seam test at t=0 and t=T |
| 6 | P25 Craft/paper spike | P21/P23 | one go/no-go; catalog cap 28 |

All six steps shipped on 2026-12-03; P25 ended GO with the stated 360 face caveat.

P20/P21 and P22/P23 are independent lanes. Run P21 before P23 to protect the
menu budget; P24 can ship while a pack review is pending.

Program gate: after P25, pause for a curation review. Do not start a P26 pack
until a new source breaks an existing preset or the catalog review asks for it.

### P20 — Devotional print stage · M–L · shipped 2026-12-03

Goal: turn glyph art into flat devotional print — 2–3 inks plus paper — without
halftone dots, glow, or a new model.

- [x] Extend `postfx` with a flat print mode: posterized ink separation, paper
      ground, hard edges, optional 1–2 px misregistration.
- [x] Add a contour pass for `kalighat`/`pattachitra`: bold silhouette/edge ink
      from the cutout; no per-frame jitter.
- [x] Add a double-line option for `madhubani`: parallel contour at a preset
      offset, or an edge atlas that produces the same read.
- [x] Add procedural gold-leaf for `tanjore`: deterministic speckle/emboss, no
      image assets; record seed derivation.
- [x] Extend frames with `gold-leaf` and `floral-border` (or extend `deco`);
      keep the IG safe area.
- [x] Flags (names provisional): `--print flat`, `--print-edges`,
      `--print-double-line`, `--gold-leaf`, `--frame gold-leaf|floral-border`.
- [x] Sidecar records ink order, paper, edge/double-line/gold values, frame.
- [x] Off by default; a no-new-flag render is pixel-identical.
- [x] No new dependencies; NumPy/Pillow only.
- [x] Tests: ≤3 inks + paper, deterministic twice, default identity, loop seam,
      4:2:0 decode, contour stable across frames.
- **N/A —** still sheets on three distinct deity photos were not possible; the
  only available Kali source (`out/v3s855sy.jpg`) was used for the face/weapon
  review. This is a review-coverage limit, not a code claim.

**Done when:** a Kalighat still and a Tanjore still show flat ink fields and a
contour/gold finish with no halftone mud; `madhubani` hatching reads as
double-line rather than noise; the default render is unchanged. **Met, with the
single-source review caveat above.**

### P21 — Devotional Print Pack · S–M · shipped 2026-12-03

Goal: ship the heritage presets on P20 without expanding the menu past budget.

- [x] Ship `kalighat`, `tanjore`, `madhubani`.
- **N/A —** `pattachitra` was skipped: not sufficiently distinct from
  `madhubani` at thumbnail/phone size.
- [x] Full v2 look snapshots; `family: devotional`; tags `heritage`, `print`,
      and the style name; depth off.
- [x] Intent/description on each preset; label as “inspired by”, not an
      authentic reproduction.
- [x] Still sheet and 6 s matrix cell per preset; sidecars; phone-size review.
- [x] No new dependencies; no model; 2–3 inks + paper.
- [x] Catalog budget: actual **21 presets** after this pack.

**Done when:** three presets are distinct at thumbnail size, faces/weapons stay
legible, each loops at its chosen BPM, and the default render is unchanged.
**Met for the available Kali source; no three-photo set exists.**

### P22 — Textmode stage · M–L · shipped 2026-12-03

Goal: add a structured palette-locked display transform, not another glitch
filter.

- [x] New textmode stage after glyph/print and before overlay: snap to a cell
      grid, then quantize to a fixed palette.
- [x] Teletext-inspired: 80×50 default for portraits; 40×24 only for title
      cards; 8 colours; 2×3 mosaic/block mapping; header/footer; scanlines.
- [x] LED matrix: dot pitch, amber/red/duotone, multiplex scan.
- **N/A —** oscilloscope was skipped as a duplicate of `phosphor`; no distinct
  vector-display identity was added.
- [x] Flags (names provisional): `--textmode off|teletext|led`,
      `--textmode-cols`, `--textmode-palette`.
- [x] Sidecar records mode, grid, palette, and resolution.
- [x] Off by default; determinism; no model; no new dependencies.
- [x] Tests: palette count, cell grid, default identity, loop seam, 4:2:0
      decode, 80×50 legibility; reject 40×24 portraits.

**Done when:** a teletext portrait at 80×50 passes the phone face/weapon test and
does not read as `vhs-darshan` or `phosphor`; 40×24 is only a title-card option;
the default render is unchanged. **Met; see the teletext/LED deviations below.**

### P23 — Textmode Pack · S–M · shipped 2026-12-03

Goal: ship the textmode presets that survive P22.

- [x] Ship `teletext` and `led-matrix`.
- **N/A —** `oscilloscope` was skipped because it duplicated `phosphor`.
- [x] Full snapshots; `family: signal`; tags `textmode`, `teletext`/`led`;
      depth off.
- [x] 80×50 portrait variants; 40×24 remains documented as title-card-only and
      is not used for portraits.
- [x] Still + 6 s clip; phone-size review; H.264 chroma check.
- [x] Catalog budget: actual **23 presets** after this pack.

**Done when:** both presets read as structured displays at phone size, neither
duplicates `vhs-darshan`/`phosphor`, and the default render is unchanged. **Met.**

### P24 — Motion accents II · S · shipped 2026-12-03

Goal: two authored ritual motions with no new renderer stage.

- [x] `aarti`: warm flame flicker, circular thali light sweep, ember drift;
      integer cycles; 6 s loop.
- [x] `parikrama`: slow orbit/pan; integer cycles; loop seam at 0/T.
- [x] Full snapshots; `family: motion`; tags `ritual`, `loop`.
- [x] Sidecar records accent/position/duration; contact sheet + 6 s clips.
- [x] No per-character editor, no timeline.
- [x] No default render change; presets only.
- [x] Catalog budget: actual **25 presets** after this pack.

**Done when:** both loop at t=0 and t=T, frame 0 matches the normal ambient
frame where declared, and the completion frame matches the normal frame. **Met;
the `aarti` mandala/thali ring is present but subtle at 360.**

### P25 — Craft/paper spike · M–L · shipped 2026-12-03 (gated GO)

Goal: test one craft translation without committing to a pack. This milestone
can end in “archive”, not a preset.

- [x] Spike the thermal receipt look (`thermal-darshan`) first: 1-bit
      Atkinson/Stucki, 58 mm roll, thermal fade, timestamp/barcode, paper
      texture; still + 6 s.
- [x] Compose as a centered 58 mm receipt strip on a dark field; do not stretch
      the roll to fill 9:16. Final preset uses width **0.52**, length **1.00**
      to enlarge the face.
- [x] Gate: ship `thermal-darshan` only if it passes the phone face test and
      is visibly more than `xerox`; otherwise archive it. **GO with caveat:**
      larger face is readable at 360, but jewellery/detail is small and benefits
      from zoom.
- **N/A —** cross-stitch and stained-glass fallbacks were not attempted because
  thermal passed the gate.
- [x] Procedural only; no assets; no model; sidecar records the mode.
- [x] If a spike ships, use a full v2 snapshot and tags (`family: print` for
      thermal, `family: craft` for cross-stitch/stained-glass); otherwise
      archive.
- [x] Any new mode defaults off; a no-new-flag render is pixel-identical.
- [x] Do not add a failed spike to the menu; keep the sheet in `out/review/`.
- [x] Catalog budget: actual **26 presets**; cap 28 leaves two slots open.

**Done when:** one go/no-go decision exists with a still sheet and a 6 s clip
where applicable; no half-shipped experiment remains in `presets/`. **Met;
thermal is the only P25 preset shipped.**

### Implementation notes and deviations (2026-12-03)

- **P20 flat print** posterizes cell-scale luminance after a pre-print contour
  pass, so contour edges are computed from the source frame before ink
  separation and remain stable across frames. Flat mode uses hard bands and
  optional misregistration; no halftone or glow.
- **P22 teletext** uses a neutral image ladder (black/dark grey/mid grey/white)
  for facial detail, while the header/footer bars keep the full saturated
  8-colour teletext palette. This stops hue speckle on the face.
- **P22 LED** uses a **160×284 portrait dot grid**, not a literal 64×64 square
  panel: a square panel cropped the weapon and face at portrait aspect. The
  documented grid is an adaptation, not a claim of a 64×64 physical panel.
- **P25 thermal** ships at **width 0.52 / length 1.00**, Atkinson dither, with
  a soft paper gate rather than a hard midtone cutoff. The 6 s clip measured
  **243–290 s** across the reviewed renders. Face and jewellery are readable
  at 360 but remain small and benefit from zoom.
- **P24 aarti** has the circular thali/light sweep, but the mandala ring is
  subtle at 360; a future pass should use thicker bands or higher gain.
- **P20/P21 review coverage:** only the available Kali source was used, not
  three distinct deity photos. No three-photo test is claimed.

---

## 7. Guardrails

1. **Defaults stay sacred.** New stages default off; a render with no new flags
   is pixel-identical (except intentional default changes with a decisions-log
   entry).
2. **One dominant texture.** Do not stack braille + halftone + scanlines unless
   a specific preset proves it at phone size.
3. **2–3 inks + paper.** More inks turn to mud after 4:2:0.
4. **Static registration per shot.** No per-frame jitter; registration kicks are
   analytic functions of time.
5. **Determinism.** No wall-clock, no unseeded RNG; paper/grain seeds derive
   from source hash + preset hash.
6. **Loop-safe or one-shot.** No ambiguous middle ground.
7. **No model requirement in a preset.** Depth is an explicit per-run override.
8. **No copied assets.** Fonts and textures must be procedural or cleared;
   record resolved fonts in the sidecar.
9. **Preset budget.** Ship a small curated catalog; archive experiments instead
   of growing the menu indefinitely. Hard cap: 28 presets.
10. **Cultural styles are inspired-by.** Use public technique descriptions and
    original procedural code; no scanned motifs or assets. Label heritage
    presets as inspired-by and review them against references at phone size.
11. **Resolution floor.** Portrait presets must keep face and weapon legible;
    teletext portraits start at 80×50. 40×24 is title-card only.
12. **Textmode is a stage, not a filter stack.** Do not combine teletext/LED
    with `vhs` or extra scanline presets; one dominant texture still applies.

---

## 8. Risks

| Risk | Mitigation |
| --- | --- |
| Preset v2 becomes an unreadable config dump. | Store a full look snapshot but expose only family/tags/intent in the GUI; “Save current” writes explicit values, not prose. |
| Print effects slow the render. | Vectorized NumPy dot fields; measure per frame; static paper by default; no per-pixel Python loops. |
| Riso/halftone mud after H.264. | 7–9 px screens at 1080p; limited inks; check a phone-size crop and a decoded frame, not just the PNG. |
| Light paper breaks the dark devotional brand. | Keep print pack opt-in; preserve dark defaults; review on actual phones. |
| Glyph packs break spacing/legibility. | Validate monospace coverage and width; fallback to braille; experimental tag. |
| Frame/type presets need fonts the user lacks. | Font stack + fallback + sidecar warning; bundle only OFL fonts with explicit approval. |
| Preset explosion. | Packs of 4–6; tags; archive instead of endless dropdown. |
| Motion accents break loops. | Integer cycles or one-shot; seam test at t=0 and t=T. |
| Heritage presets become pastiche or misread. | Reference review; “inspired by” labels; procedural only; phone-size face/weapon check. |
| Thermal face/jewellery becomes too small at 360. | Narrower/taller 0.52×1.00 strip and soft tone gate; keep the face/weapon crop in review; accept only with the zoom caveat. |
| `aarti` thali/mandala ring is too subtle at 360. | Present but subtle; future pass needs thicker bands or higher gain; do not claim it as a bold ring yet. |
| Flat/gold print turns to mud after H.264. | 2–3 inks; flat fills; minimum 9–12 px features; decode a phone-size crop. |
| Teletext 40×24 destroys face detail. | 80×50 default for portraits; 40×24 title cards only; reject a failing portrait. |
| Craft spike becomes a gimmick. | Still-first; one experiment; archive if it fails; never add to `presets/` on a failed gate. |
| Catalog grows past 28 presets. | Hard cap; P21/P23/P24 budgets; archive experiments before adding. |

---

## 9. Decisions

1. P13–P18 presets were reviewed and accepted. Keep watching phone-size face
   and weapon legibility on new deity photos; retune only when a new source
   breaks a preset.
2. **Resolved 2026-12-02:** light-paper print presets stay opt-in. The default
   render remains dark; a future print preset ships light only when it proves
   legibility at phone size.
3. **Resolved 2026-12-02:** rely on system fonts with fallback; do not bundle
   OFL fonts. Revisit only if a preset cannot resolve a font on the target
   machine.
4. **Resolved 2026-12-02:** the 3-up story export is deferred. One reel plus
   `--cover` is the current format.
5. **Resolved 2026-12-02:** still preview plus 6 s audition is sufficient; the
   gallery does not need inline video playback.
6. **Resolved 2026-12-02:** all planned packs through P19 are implemented and
   curated. Further work is regression review on new photos; archive
   experiments instead of growing the menu.
7. **Resolved 2026-12-03:** P20/P21 heritage presets are inspired-by procedural
   approximations, reviewed against references and labeled as such; no scanned
   motifs or assets.
8. **Resolved 2026-12-03:** teletext portraits use 80×50 cells; 40×24 is a
   title-card format only. A portrait that fails the phone face test is rejected.
9. **Resolved 2026-12-03:** P25 spikes thermal first; cross-stitch and
   stained-glass are still-only fallbacks. One craft spike at a time, with a
   go/no-go gate and no forced preset.
10. **Resolved 2026-12-03:** textmode uses a neutral-ladder image palette with
   saturated teletext header/footer bars; teletext is 80×50 and LED uses a
   160×284 portrait dot grid rather than a literal 64×64 panel, to keep the
   face and weapon legible.
11. **Resolved 2026-12-03:** thermal ships gated with width 0.52 / length 1.00
   and Atkinson. The face is readable at 360 but jewellery/detail remains small;
   this is a caveat on the GO, not a claim of full facial detail.
12. **Resolved 2026-12-03:** `pattachitra`, `oscilloscope`, `cross-stitch`, and
   `stained-glass` are skipped. Pattachitra was not distinct from Madhubani;
   oscilloscope duplicated phosphor; the craft fallbacks were not attempted
   because thermal passed. Catalog stays at 26, cap 28.

---

## 10. Sources

GitHub:

- chafa — https://github.com/hpjansson/chafa (LGPL-3.0; ideas only)
- ascii-image-converter — https://github.com/TheZoraiz/ascii-image-converter
  (Apache-2.0)
- sick-af-ascii-art — https://github.com/vb-tyagi/sick-af-ascii-art (MIT)
- Atelier ASCII — https://github.com/D1R0/Atelier-ASCII (MIT)
- TerminalTextEffects — https://github.com/ChrisBuilds/terminaltexteffects (MIT)
- python-halftone — https://github.com/philgyford/python-halftone
- dither-art — https://github.com/enk0de/dither-art
- Risograph style reference —
  https://github.com/BintzGavin/helios/blob/main/skills/design/motion-styles/references/styles/risograph.md
- vpype — https://github.com/abey79/vpype (plotter/hatching pipeline)
- teletext-express — https://github.com/8bitkick/teletext-express
  (video → teletext mosaics)
- img2ans — https://github.com/grymmjack/img2ans (textmode palettes)
- CrossStitchApp — https://github.com/Katze-Schwarz/CrossStitchApp
  (image → DMC stitch pattern)
- escpos-thermal — https://github.com/ysalitrynskyi/escpos-thermal
  (1-bit thermal printing)

Reddit / community:

- ASCII Motion launch — https://www.reddit.com/r/ASCII/comments/1ocp6bc/a_new_tool_for_animating_asciiansi_art/
- ASCII Studio — https://www.reddit.com/r/ASCII/comments/1lh1xx4/ascii_studio_i_made_a_new_tool_to_create_ascii/
- GridForm — https://www.reddit.com/r/generative/comments/1mwo5vo/i_recently_built_gridform_v1_a_tool_that/
- halftone.tools — https://www.reddit.com/r/posterdesign/comments/1u6lflc/i_made_a_free_browserbased_poster_texture_design/
- Real-time ASCII generator — https://www.reddit.com/r/ASCII/comments/1m75k06/realtime_ascii_art_generator/
- r/risograph spot-colour thread —
  https://www.reddit.com/r/risograph/comments/1oraclv/my_first_riso_printed_event_poster/
- r/CrossStitch photo-pattern thread —
  https://www.reddit.com/r/CrossStitch/comments/1ootml3/chat_tips_for_cross_stitching_based_on_a_photo/
- Thermal printer art thread —
  https://www.reddit.com/r/hackernews/comments/1oo21ij/gallery_of_wonderful_drawings_our_little_thermal/
- Photo → plottable line art —
  https://www.reddit.com/r/generative/comments/1umd74y/update_gd_studio_can_now_turn_photos_into/

Trend context:

- Dithering Renaissance — https://ohdith.com/blog/the-dithering-renaissance
- Risograph guide — https://retro-print.com/risograph/

Art history / visual references:

- Kalighat painting — V&A — https://www.vam.ac.uk/articles/kalighat-painting
- Madhubani painting — District Madhubani —
  https://madhubani.nic.in/handicraft
- Thanjavur painting — MAP Academy —
  https://www.asiaresearchnews.com/content/gilded-gods-tracing-trajectory-thanjavur-painting-tradition
- Pattachitra — Odisha Tourism —
  https://odisha.gov.in/en/odisha-tourism/patta-chitra
- Teletext art — https://teletext.wiki.zxnet.co.uk/wiki/Teletext_art
- The ASCII Playbook in 2025/26 —
  https://byblnk.substack.com/p/decoding-ascii-20-with-free-ae-file
- Ditherpunk — https://surma.dev/things/ditherpunk/

Method note: sources were used for feature research and public technique
parameters. No source code, artwork, or assets were copied; the implementation
remains original NumPy/Pillow/OpenCV code under this project's conventions.
Heritage presets are procedural interpretations, not reproductions, and carry
an inspired-by tag.
