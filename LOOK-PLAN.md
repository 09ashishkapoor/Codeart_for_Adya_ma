# Glyph look controls — implementation plan

Working plan for making the glyph engine's atmosphere and camera configurable.
Phases **A/B/C** here correspond to the P1/P2/P3 phasing agreed in chat; they are not
the ROADMAP milestones (those are separate feature tracks).

Status: **implemented 2026-11-24** · Engine: `ascii_reel.py` · UI: `ascii_gui.py`
Open: one manual GUI display check (C6).

---

## 0. Decision summary

| # | Decision |
|---|---|
| D1 | New dependency-free module `look.py` holds the `Look` dataclass, colour parsing, presets, and CLI/GUI mapping. Both the engine and the GUI use it; no look logic is duplicated. |
| D2 | `Look` is frozen, scalar-only, and lives on `RenderContext`. All derived arrays (camera tracks, scaled vignette, colour triples) are built in `build_context` and stay read-only. |
| D3 | Defaults are the exact current float literals, so an unchanged render is **pixel-identical** to today. Colour flags accept 0–255, `#RRGGBB`, or `p%` percentages; defaults are documented as percentages. |
| D4 | `--glow off` is a master switch that zeroes aura haze, aura pulse, light band, sparks, and bloom. It wins over individual glow flags. |
| D5 | Camera is precomputed per frame like `camera_zooms`; pan uses whole `sin` cycles, and a minimum crop zoom guarantees pan head-room at every phase. |
| D6 | Zero means off, and expensive blocks are skipped entirely at zero (bloom, sparks, grain, band). |
| D7 | The sidecar gains an additive `look` object and `look_source`; no existing key moves. |
| D8 | Presets: five built-ins in `look.py`; `--look NAME|FILE`; GUI can save/load JSON looks in `looks/`. |

---

## 1. Outcome

```bash
# today, only via source edits
# after this work
python ascii_reel.py photo.jpg -o out/mono.mp4 --glow off --vignette 0 --grain 0
python ascii_reel.py photo.jpg -o out/pan.mp4 --camera both --zoom 0.12 --pan-y 0.04 --pan-cycles 2
python ascii_reel.py photo.jpg -o out/cool.mp4 --aura 70,170,255 --light 40,120,200 --look cool
python ascii_reel.py photo.jpg -o out/warm.mp4 --look warm      # saved look in looks/warm.json
```

The GUI gains a glyph-only **Look** row (preset dropdown, summary, “Edit look…” dialog) and
builds the same flags. Line reveal is untouched.

Non-goals: no new effects, no change to the glyph ramp, no reveal palette work, no batch,
no audio, no depth/parallax (ROADMAP P4–P5).

---

## 2. Current look inventory

Everything below is a literal inside `ascii_reel.py`; nothing is reachable from CLI or GUI.

| Element | Code | Value |
|---|---|---|
| Aura haze colour | 594–596 | `[0.90, 0.10, 0.07]`, gain `14 + 30·beat` |
| Aura pulse on glyphs | 562–564 | `+35% · beat · aura` falloff |
| Aura pulse count | 76, 563 | `AURA_CYCLES = 8` |
| Light band colour | 567–572 | `[0.22, 0.06, 0.05]`, σ² `0.006` |
| Sparks | 78, 450–473 | `EMBER_COUNT = 55`, colour `[1.0, 0.55, 0.25]`, `×255×0.9` |
| Flicker | 77, 575–577 | `0.97 + 0.06·cos(2·SHIMMER_CYCLES… )` |
| Bloom | 422–447, 599 | `base=0.55`, `wide=0.35` |
| Vignette | 304–309, 601 | `clip(1.05 − 0.30r², 0.45, 1)` |
| Grain | 476–501, 602 | ±1 LSB field, added |
| Camera | 327, 536 | `1 + 0.10·(0.5 − 0.5cos)`, pan always `0.0` |
| Colour grade | 557–560 | sat `×1.35`, gamma `0.72` |

Camera has **no pan today**: `sample_cells(source, zoom, 0.0, grid)` hardcodes the vertical
pan, and `sample_cells` only pans vertically at all.

---

## 3. Architecture

### 3.1 `look.py` (new, ~220 lines, no third-party imports)

```python
from dataclasses import dataclass, fields, replace

@dataclass(frozen=True, slots=True)
class Look:
    aura_color: tuple[float, float, float] = (0.90, 0.10, 0.07)
    aura_strength: float = 1.0
    aura_cycles: int = 8
    light_color: tuple[float, float, float] = (0.22, 0.06, 0.05)
    light_strength: float = 1.0
    spark_count: int = 55
    spark_color: tuple[float, float, float] = (1.0, 0.55, 0.25)
    bloom: float = 1.0
    flicker: float = 1.0
    vignette: float = 1.0
    grain: float = 1.0
    camera: str = "breath"          # breath | pan | both | still
    zoom: float = 0.10
    pan_x: float = 0.0              # fraction of frame width
    pan_y: float = 0.0              # fraction of frame height
    pan_cycles: int = 1
```

Public API:

- `DEFAULT_LOOK` — the instance above.
- `parse_color(text) -> tuple[float, float, float] | None` — `None` for `off`/`none`.
- `look_from_values(values: Mapping[str, object]) -> Look` — validates every field,
  fills defaults, applies the glow master switch.
- `look_cli_args(values) -> list[str]` — GUI/CLI helper: emits **only non-default** flags.
- `PRESETS: dict[str, dict]` — `default`, `warm`, `cool`, `mono`, `glowless`.
- `load_look_file(path) -> dict` / `save_look_file(path, values)` — versioned JSON.
- `LOOK_FLAGS` — one declarative table (flag, field, kind, bounds, help) used by
  `ascii_reel._parse_args`, the GUI dialog, tests, and STUDIO.md generation.

Colour grammar (all three accepted, whitespace stripped, case-insensitive):

| Form | Example | Meaning |
|---|---|---|
| `#RRGGBB` | `#E61A12` | sRGB bytes |
| `R,G,B` | `230,26,18` | sRGB bytes, 0–255 |
| `R%,G%,B%` | `90%,10%,7%` | exact fractions 0–1 |

Defaults are documented as percentages because that expresses the current floats exactly;
`230,26,18` is the nearest byte equivalent and may differ from the default by < 1/255.

`look_from_values` rules:

1. Start from `DEFAULT_LOOK`.
2. If `preset` is set, overlay that preset (built-in, then `looks/NAME.json`, then a path).
3. Overlay every explicitly supplied flag (`None` means “not supplied”).
4. If `glow == "off"`: `aura_strength = light_strength = 0`, `spark_count = 0`,
   `bloom = 0` (vignette/grain/flicker are finishing, not glow).
5. Validate bounds and finiteness; raise `StudioError` before any image work.

### 3.2 Field → effect map

| Field | Flag | Range | Engine use |
|---|---|---|---|
| `aura_color` | `--aura` | colour/off | haze tint (596) |
| `aura_strength` | `--aura-strength` | 0–2 | scales haze gain + glyph pulse |
| `aura_cycles` | `--aura-cycles` | 0–24 | `beat` frequency; 0 = steady |
| `light_color` | `--light` | colour/off | moving band (572) |
| `light_strength` | `--light-strength` | 0–2 | band gain |
| `spark_count` | `--sparks` | 0–200 | particle array size |
| `spark_color` | `--spark-color` | colour | ember tint (472) |
| `bloom` | `--bloom` | 0–2 | scales `0.55/0.35` |
| `flicker` | `--flicker` | 0–1 | `0.06 · flicker` amplitude |
| `vignette` | `--vignette` | 0–1 | pre-scaled vignette array |
| `grain` | `--grain` | 0–2 | grain amplitude |
| `camera` | `--camera` | breath/pan/both/still | selects tracks |
| `zoom` | `--zoom` | 0–0.30 | breath amplitude |
| `pan_x` | `--pan-x` | −0.20–0.20 | horizontal pan amplitude |
| `pan_y` | `--pan-y` | −0.20–0.20 | vertical pan amplitude |
| `pan_cycles` | `--pan-cycles` | 1–6 | integer cycles per loop |
| — | `--glow` | auto/off | master switch |
| — | `--look` | name/path | preset overlay |
| — | `--list-looks` | — | print presets and exit |

### 3.3 Camera math (loop-safe, clamp-free)

For `n` frames, `p = arange(n)/n`, `k = pan_cycles`:

```text
breath  = 0.5 − 0.5·cos(2πp)                  # camera ∈ {breath, both}
zoom    = 1 + look.zoom·breath                # camera ∈ {breath, both}, else 1
need    = max(1/(1 − 2|pan_x|), 1/(1 − 2|pan_y|))   # 1 when no pan
zoom    = max(zoom, need)                     # guarantee crop room
pan_px  = pan_x·W·sin(2πkp)                   # camera ∈ {pan, both}, else 0
pan_py  = pan_y·H·sin(2πkp)
```

- `sin`/`cos` complete whole cycles, so frame `0` and frame `n` are identical; the existing
  endpoint tests (`test_analytic_endpoint_equality…`, `test_custom_duration_loop_behavior`)
  extend to pan modes unchanged.
- `need` is derived from the crop requirement: panning `a` of the frame needs
  `1/(1 − 2a)`. With the 0.20 limit, `need ≤ 1.67`; `sample_cells` never clamps.
- `camera=pan` is `zoom = need` constant; `camera=still` is `1.0` with zero pan.
- `sample_cells(src, zoom, pan_y=0.0, pan_x=0.0, *, grid=None)` takes **pixel** offsets
  (today `pan_y` is already pixels, but always 0.0). `grid` must become keyword-only:
  `_normalization_from_source` calls `sample_cells(source, 1.0, 0.0, grid)` positionally at
  line 243, and would otherwise pass `grid` as `pan_x`. Crop clamping stays as the safety net.
  The two test calls (`sample_cells(source, 1.0)`) keep working via defaults.

### 3.4 Zero semantics

| Value | Effect |
|---|---|
| `aura_strength = 0` | no haze and no glyph pulse |
| `aura_cycles = 0` | steady haze (cos 0 → beat 1), pulse term still scaled |
| `light_strength = 0` | band skipped |
| `spark_count = 0` | empty particle arrays, loop no-ops |
| `bloom = 0` | `bloom()` skipped (verified identity, but skipping saves time) |
| `vignette = 0` | `v·0 + 1 = 1`, no change |
| `grain = 0` | grain add skipped |
| `flicker = 0` | steady light at the current mean (`0.97×`) |
| `camera = still` | no zoom, no pan |

---

## 4. `ascii_reel.py` changes (function by function)

Imports: `from look import DEFAULT_LOOK, Look, LOOK_FLAGS, look_from_values, ...`.

1. **Constants (64–78).** Keep `AURA_CYCLES`, `SHIMMER_CYCLES`, `EMBER_COUNT` as the default
   values used to construct `DEFAULT_LOOK` in `look.py`; the sidecar keeps reporting them
   from the resolved look. Add `SPARK_COLOR` only if it reads better; otherwise leave the
   literals in `look.py`.
2. **`Settings` (136–142) / `RenderContext` (144–155).** Add `look: Look` to `RenderContext`
   (not `Settings`, which is composition-only). No mutable default.
3. **`sample_cells` (189).** Add `pan_x=0.0` and make `grid` keyword-only; `cx = W/2 + pan_x`,
   `cy = H/2 + pan_y`. Update the internal caller at 243 to
   `sample_cells(source, 1.0, 0.0, grid=grid)`. The two tests that call
   `sample_cells(source, 1.0)` are unaffected.
4. **`_make_coordinates` (319).** Take `look: Look`; compute `camera_zooms`, plus new
   `camera_pans_x`, `camera_pans_y` float32 arrays. Pre-scale vignette:
   `v = v0 * vignette + (1 − vignette)` (`vignette=1` is exact).
   Add fields to `Coordinates` (108–117) and `_readonly(...)`.
5. **`_make_particles` (348).** Take `ember_count: int = EMBER_COUNT`; size the three
   arrays with it (`rng.random(0)` is valid).
6. **`build_context` (375).** Add `look: Look | None = None` → `look = look or DEFAULT_LOOK`;
   pass to `_make_coordinates`, `_make_particles`, and store on the context.
7. **`bloom` call (599).** `bloom(frame.astype(np.uint8), 0.55*look.bloom, 0.35*look.bloom)`;
   skip the call when `look.bloom == 0`.
8. **`_add_embers` (450).** Take the resolved colour array; loop
   `for i in range(particles.ember_phase.size)` instead of the module constant.
   Preserve the arithmetic order `… · 255 · 0.9` so the default stays identical.
9. **`_grain` (476).** Multiply the block by `look.grain` only when it is not 1.0;
   `render_frame` skips the add at 0.
10. **`render_frame` (526).**
    - `zoom = camera_zooms[i]`, `pan_x = camera_pans_x[i]`, `pan_y = camera_pans_y[i]`.
    - Aura pulse: `if look.aura_strength: col *= 1 + 0.35*look.aura_strength*beat*aura`.
    - Haze: `if look.aura_strength: frame += haze * (color * (14 + 30*beat)) * look.aura_strength`.
    - Band: `if look.light_strength: col += band[...,None] * band_rgb` where `band_rgb` is
      the colour tuple times strength (default identical).
    - Flicker: `flick = 0.97 + (0.06*look.flicker)*cos(...)`.
    - Sparks/vignette/grain guarded as in §3.4.
    - Keep every float32/`_readonly` invariant; no `global`.
11. **`_parse_args` (660).** Add the flags from the `LOOK_FLAGS` table, all with
    `default=None` for look fields (important: argparse defaults must not mask presets).
    `--glow {auto,off}`, `--look NAME|PATH`, `--list-looks` (`action="store_true"`).
    Make the `image` positional `nargs="?"` so `--list-looks` works without a photo; require
    it in `_validate_local_args` when listing is not requested. Set
    `allow_abbrev=False` on `_ArgumentParser` so `--spark`/`--pan` cannot silently resolve to
    the wrong new flag (`--sparks` vs `--spark-color`, `--pan-x` vs `--pan-y` vs `--pan-cycles`).
    Existing exact-name CLI usage is unaffected.
12. **`_validate_local_args` (682).** If `args.image` is missing and `--list-looks` is not
    set, raise the existing “image not found” `StudioError`. Build the `Look` via
    `look_from_values(vars(args))` before `require_ffmpeg()` runs, so bad values fail as
    cheaply as other invalid input. `--list-looks` prints presets and returns before any
    validation or ffmpeg preflight.
13. **`_sidecar` (733).** Add `"look": look.as_sidecar()` and
    `"look_source": {"preset": …, "file": …, "glow": …}`.
14. **`main` (816).** Print the resolved look summary in the existing `config:` line
    (e.g. `look=default glow=on camera=breath pan=0,0`), and pass `look=…` into
    `build_context`.

---

## 5. `ascii_gui.py` changes

Keep the GUI a thin wrapper: it collects values and `look.py` converts them.

1. **Import** `look` helpers (no numpy needed at GUI import).
2. **State.** `self.look_values = look.default_values()` (strings, exactly what the flags
   expect) and `self.look_var = tk.StringVar(value="default")`.
3. **`build_render_command` (111).** Add `look_values=None`; for `style == "glyph"` append
   `look.look_cli_args(look_values or {})` after the existing flags. Line style ignores it.
   Default values emit **no** flags, so current GUI tests stay green.
4. **Look row** in the left card, between STYLE and REVEAL STARTS:
   - `LOOK · GLYPH` label
   - preset `ttk.Combobox` (built-ins + `Saved…`)
   - one-line summary label (`warm · glow on · pan 0.04`)
   - “Edit look…” button
   - Disabled/greyed for Line reveal, same pattern as `face_spin` in `_sync_style` (631).
5. **`LookDialog(tk.Toplevel)`** (new class, ~180 lines). Groups:
   - **Glow**: colour swatches (`tkinter.colorchooser`) for aura/light/spark; strength and
     cycle spinboxes; sparks count; bloom.
   - **Motion**: camera radios; zoom, pan-x, pan-y, pan-cycles.
   - **Finish**: vignette, grain, flicker.
   - Footer: Reset to default · Load… · Save as… · Cancel · Apply.
   Values stay strings; Apply validates through `look.look_from_values` and shows a
   `messagebox` error without closing on failure.
6. **Presets.** `Load…`/`Save as…` use `filedialog` and `look.save_look_file`; default
   directory `<repo>/looks/` (created on first save, git-ignored).
7. **`_sync_style` (631).** Enable/disable the whole look row; update summary.
8. **Render start (730).** Pass `look_values=self.look_values` to
   `build_render_command` in both call sites (the pre-check at 778 and the real build at 792).

---

## 6. Sidecar

Additive only:

```json
"look": {
  "aura_color": [0.9, 0.1, 0.07],
  "aura_strength": 1.0,
  "aura_cycles": 8,
  "light_color": [0.22, 0.06, 0.05],
  "light_strength": 1.0,
  "spark_count": 55,
  "spark_color": [1.0, 0.55, 0.25],
  "bloom": 1.0, "flicker": 1.0, "vignette": 1.0, "grain": 1.0,
  "camera": "breath", "zoom": 0.1,
  "pan_x": 0.0, "pan_y": 0.0, "pan_cycles": 1,
  "glow": "auto"
},
"look_source": {"preset": "warm", "file": null}
```

`parameters` keeps its existing keys (now sourced from the resolved look) for compatibility.

---

## 7. Tests

`tests/test_look.py` (new):

- colour grammar: hex, bytes, percent, `off`/`none`, whitespace, invalid/out-of-range/NaN.
- `Look` defaults equal the documented literals.
- preset overlay + explicit-flag override order; `--glow off` wins; unknown preset fails.
- JSON round-trip and version mismatch handling.
- `look_cli_args` emits nothing for defaults.

`tests/test_ascii_reel.py`:

- **Default identity**: a test compares `build_context(look=Look())` with `build_context()` and
  asserts the documented default literals. A committed golden frame hash was dropped because
  glyph rasterisation depends on the installed font; the byte-identity A/B was performed once
  during implementation (see §15).
- `bloom(a, 0, 0)` is value-identity with `a` (`assert_array_equal` passes across dtype;
  note the result is `float32`, so compare values, not `tobytes()`). The engine must still
  skip the call at `bloom == 0` to save the two blur passes.
- Extend `test_context_is_resolved_frozen_and_has_no_mutable_globals` (157–195) to cover
  `context.look` (frozen, defaults) and the new read-only float32 `camera_pans_x/y`, and to
  assert `context.particles.ember_phase.size == context.look.spark_count`.
- Zero-look test: `aura_strength=0, light_strength=0, spark_count=0, bloom=0, vignette=0,
  grain=0` renders glyphs on pure black — every pixel equals the unlit glyph composite
  except glyph tint (assert no aura/band contribution by checking max channel ≤ 255 and
  that disabling tint alone yields black margins).
- Aura/light/spark colour changes actually change the frame; aura off changes less than aura on.
- Pan seam: `render_frame(0) == render_frame(n)` for `n ∈ {1, 6, 23}` with `pan_x/pan_y`
  non-zero and `camera ∈ {pan, both}`.
- Pan has head-room: no frozen frames — `render_frame(0) != render_frame(n//4)` for pan.
- `sample_cells` accepts `pan_x` and clamps at the edges.
- CLI: invalid colour/range/flags fail before `require_ffmpeg`/`load_rgba`
  (extend the existing case table at 449).
- Sidecar contains `look`; `parameters` keys unchanged.

`tests/test_gui.py`:

- default look emits no look flags (existing command assertions unchanged);
- non-default values emit the expected flags; line style never emits them;
- invalid look values rejected before `Popen` (via `look.look_from_values`);
- preset selection emits `--look NAME`;
- extend the `StartRenderHost` fixture (73–89) with the look preset/value vars, since
  `start_render` reads them before building the command.

Full gate: `python -m unittest discover -s tests -v`.

---

## 8. Implementation order

### Phase A — engine + CLI (P1) · done

- [x] A1. Create `look.py` with `Look`, `DEFAULT_LOOK`, `parse_color`, `look_from_values`,
      `LOOK_FIELDS`, `Look.as_dict`.
- [x] A2. `ascii_reel.py`: import look; extend `Coordinates`, `sample_cells`,
      `_make_coordinates`, `_make_particles`, `build_context`, `render_frame`.
- [x] A3. Camera pan tracks + `need` zoom rule.
- [x] A4. Glow controls (aura colour/strength/cycles, light colour/strength, sparks,
      spark colour, bloom) and guards.
- [x] A5. CLI flags, `--glow`, `--look`, `--list-looks`; resolve before ffmpeg preflight.
- [x] A6. Sidecar `look` + `look_source`; print look in the config line.
- [x] A7. Tests: default identity, zero-look, colour/pan/behaviour, CLI validation.
- [x] A8. A/B check: default frames byte-identical to the pre-change baseline
      (0/5/11/17/22 at 23 frames, seed 1234).

### Phase B — finishing knobs (P2) · done

- [x] B1. Vignette and grain multipliers (pre-scaled array / guarded add).
- [x] B2. Flicker amplitude.
- [x] B3. Wire flags, tests, sidecar values (already in `Look` after A1).
- [x] B4. Extend `--glow off` documentation: it does not touch vignette/grain/flicker.

### Phase C — GUI + presets (P3) · done

- [x] C1. `look.py` presets `default/warm/cool/mono/glowless`, `load/save_look_file`.
- [x] C2. `build_render_command(..., look_values=None)` + summary formatting.
- [x] C3. Look row and `LookDialog`; enable only for glyph.
- [x] C4. Save/load JSON under `looks/`; git-ignore `looks/`.
- [x] C5. GUI tests; headless-safe (dialog construction stays behind the existing Tk skip).
- [ ] C6. Manual check on Windows with a display: pick colours, render 6 frames,
      reopen the dialog, save/load a look, confirm the sidecar matches.
      Window construction, preset selection, dialog reset/apply, and style disablement were
      smoke-tested with a real Tk display; the native colour picker and file dialogs still
      need a human click-through.

### Phase D — docs · done

- [x] D1. `STUDIO.md`: “Look controls (glyph)” — reference table, examples
      (glowless, pan, cool), saved-look JSON, note that line reveal has its own palette.
- [x] D2. `ROADMAP.md`: milestone “P10 — Glyph look controls”, decisions-log entry, and a
      note that it absorbs the glyph part of P0’s “config + preset” item.
- [x] D3. `README.md` tech line unchanged; no new dependencies to list.

---

## 9. A/B verification recipe

No photos are committed, so use a deterministic synthetic source generated by the test
helper, or any local photo:

```bash
# baseline (before Phase A), 6-frame preview
python ascii_reel.py out/look_src.png -o out/ab/before.mp4 --frames 6 --bg key --seed 42 \
    --preview out/ab/before_png
# after Phase A, identical flags
python ascii_reel.py out/look_src.png -o out/ab/after.mp4 --frames 6 --bg key --seed 42 \
    --preview out/ab/after_png
```

Compare `frame_*.png` with `ImageChops.difference` → `getextrema()`; **max must be 0** for
the default look. Then spot-check:

```bash
python ascii_reel.py out/look_src.png -o out/ab/glowless.mp4 --frames 6 --glow off --vignette 0 --grain 0
python ascii_reel.py out/look_src.png -o out/ab/pan.mp4 --frames 6 --camera both --pan-y 0.04 --pan-cycles 2
python ascii_reel.py out/look_src.png -o out/ab/cool.mp4 --frames 6 --aura 70,170,255 --light 40,120,200
```

and decode one frame of each to confirm seam/loop behaviour visually.

---

## 10. Compatibility guardrails

- **Defaults byte-identical** — preserve expression shape and operation order; append
  `* strength` with Python floats (weak scalars) or guard at the default value.
  The A/B step proves it.
- **Resolved context only** — no module-level mutable state, no `global`; every derived
  array `_readonly`; `Look` frozen. `tests/test_ascii_reel.py:157` enforces this.
- **Loop contract** — every periodic term completes integer cycles; endpoint tests extended.
- **Determinism** — new options never touch the RNG; particle arrays are sized from
  `spark_count` using the same `default_rng(seed)` draw order.
- **Early failure** — look validation runs before `require_ffmpeg`, image decoding, cache
  work, or `Popen`, matching `tests/test_ascii_reel.py:449` and GUI tests.
- **Windows paths** — colour/flag values are single tokens; `build_render_command` keeps
  `list2cmdline` compatibility (no commas with spaces).
- **Thin GUI** — the dialog stores strings; `look.py` validates; the engine renders.

---

## 11. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Default render drifts by 1 LSB | Preserve operation order; A/B max-diff gate; golden hash pinned after verification |
| Pan freezes at zoom endpoints | `need` crop zoom (§3.3) + pan head-room test |
| `--glow off` vs explicit flags ambiguity | Master switch applied last; documented “off wins”; sidecar records resolved values |
| argparse defaults masking presets | All look flags default `None`; resolution happens once in `look_from_values` |
| GUI panel overflow | Controls live in a `Toplevel`; main window gains one row only |
| Preset file untrusted input | `load_look_file` accepts only known keys, validates types/ranges, ignores/errors on unknown keys with a clear message |
| Reveal engine scope creep | No changes to `reveal_reel.py`; its palette is a separate future task |
| Sidecar consumers | Additive keys only; `parameters` unchanged |

---

## 12. Definition of done

- [x] `python -m py_compile ascii_reel.py ascii_gui.py look.py studio_common.py reveal_reel.py mask_test.py`
- [x] `python -m unittest discover -s tests -v` — 183 run, 182 passed, 1 intentional skip
- [x] Default look A/B: byte-identical frames (0/5/11/17/22) before vs after
- [x] `--glow off`, pan, custom aura/light, and all five presets produced valid MP4s
- [x] Sidecar contains the resolved `look`; a render is reproducible from sidecar + source
- [ ] GUI manual display pass: colour picker, dialog reopen, save/load (command path is tested;
      dialog construction needs a desktop session)
- [x] `STUDIO.md` documents every flag; `ROADMAP.md` milestone + decisions log updated
- [x] No new runtime dependency; `reveal_reel.py` untouched

---

## 13. Open decisions

1. **Default palette** stays warm (current). If you want a cooler default, say so before A1 —
   it changes the golden hash and every existing reel's mood.
2. **`--glow off`** also turning off *sparks* is my recommendation; if sparks should count as
   particles rather than glow, split `--sparks` out of the master switch.
3. **Preset names**: `warm`, `cool`, `mono`, `glowless`, plus implicit `default`. Add
   `sindoor`/`marigold` later with the ROADMAP temple work.
4. **Aura pulse coupling**: one `--aura-strength` controls both haze and glyph pulse. Split
   into `--aura-strength` / `--pulse` if the pulse should be tunable independently.

---

## 14. Verification cross-check · 2026-11-24

Independent read of the codebase confirmed the plan’s assumptions and produced these
corrections/additions, now reflected above:

| Finding | Plan change |
|---|---|
| `_normalization_from_source` passes `grid` as the 4th positional arg (`ascii_reel.py:243`) | `grid` becomes keyword-only in `sample_cells`; caller updated (§3.3, §4.3) |
| No test constructs `RenderContext` directly; `build_context` is called without look in 5 tests | `look` must stay optional (`None` → `DEFAULT_LOOK`) (§4.6) |
| Sidecar tests read individual keys only; no exact key-set assertion exists | `look` is safely additive (§6) |
| `bloom(0,0)` is value-identity but returns `float32` and still runs two blurs | Test compares values; engine skips the call at 0 (§7, §3.4) |
| `--sparks` / `--spark-color` and `--pan-*` create argparse prefix ambiguity | `allow_abbrev=False` (§4.11) |
| `--list-looks` cannot work with a required positional `image` | `image` `nargs="?"`, validated after listing (§4.11–12) |
| No flag-name collisions exist in either parser | No renames needed (§4.11) |
| GUI `StartRenderHost` mocks a fixed widget-variable set | Extend the fixture for look vars (§7) |
| `test_context_is_resolved_frozen_and_has_no_mutable_globals` enumerates arrays explicitly | Extend it for `look` + pan arrays + spark count (§7) |
| Renderer tests compare frames to each other, not to stored hashes | The committed suite pins no frame hash; a one-off A/B held defaults byte-identical (§15) |

---

## 15. Implementation record · 2026-11-24

Changed: `look.py` (new), `ascii_reel.py`, `ascii_gui.py`, `tests/test_look.py` (new),
`tests/test_ascii_reel.py`, `tests/test_gui.py`, `STUDIO.md`, `ROADMAP.md`,
`LOOK-PLAN.md`, `.gitignore`.

Deviations from this plan, all deliberate:

- `LOOK_FLAGS` became `LOOK_FIELDS`; `Look.as_sidecar()` became `Look.as_dict()`.
- Saved looks store colour triples as float lists (exact round-trip); the CLI keeps the
  byte form via `color_text`, and GUI values round-trip through fraction strings.
- With a preset selected, `look_cli_args` emits `--look NAME` (plus `--glow off` when set)
  and no redundant per-field flags.
- Skipping bloom keeps the frame `float32` instead of converting to `uint8`, so embers,
  vignette, and grain stay in one dtype.
- The pan crop zoom gets a `1e-6` margin so float32 rounding cannot clamp the window,
  and pan values are ignored unless the camera mode is `pan` or `both`.
- Integer options reject fractional values (no silent truncation).
- `look_source` in the sidecar is `{preset, file}`; `glow` is recorded inside `look`.
- No committed golden hash: glyph rasterisation depends on the installed font. Instead,
  defaults are pinned to their literals in tests and were A/B-verified once by SHA-256.

A/B evidence (23 frames, seed 1234, synthetic portrait): frames 0, 5, 11, 17, 22 had
identical SHA-256 values before and after the engine change.

Test result: **183 run, 182 passed, 1 intentional headless-Tk skip**.

Still open: C6, the human click-through of the native colour picker and save/load dialogs.
Window construction, preset selection, dialog reset/apply, and line-style disabling were
smoke-tested against a real Tk display.

