# HANDOFF — where this build stands

**Read this first if you are picking the project up cold (human or model).**
Last updated: increment 1 shipped; visual identity added.

One sentence: `timeline_planner.py` turns a track + optional lyrics into a
hand-editable `manifests/timeline.json` full of bar-accurate segments and
call-and-response `splice_slots`; increments 2–4 (render / stitch / CLI) are
specified in `docs/ROADMAP.md` and not built yet.

## Quick start

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

.venv/bin/python timeline_planner.py START_HERE_uproot_bootstrap_handshake.mp3 \
    --title "Uproot Bootstrap Handshake" --artist Damian

.venv/bin/python timeline_planner.py --validate manifests/timeline.json
```

Expected: 10 segments, 15 splice slots, 99.38 BPM (confidence 0.812), 2:36.26,
`ok: 0 errors, 0 warning(s)`.

## What exists

| path | status | responsibility |
|------|--------|----------------|
| `timeline_planner.py` | shipped | increment 1 CLI: `AUDIO` or `--validate PATH` |
| `stem_splitter.py` | shipped | split a mix into `vocals.wav` + `instrumental.wav` + `stems.json` |
| `pipeline/separate.py` | shipped | centre mid/side mask (numpy) or htdemucs (optional) |
| `pipeline/audio.py` | shipped | decode (miniaudio → ffmpeg), RMS energy, tempo, bar grid, octave fold |
| `pipeline/cues.py` | shipped | `.json` / `.lrc` / `.txt` cue parsing; timed or untimed |
| `pipeline/timeline.py` | shipped | schema, section planning, splice grammar, validation, summary table |
| `manifests/timeline.json` | generated | the artifact humans edit |
| `cues/_template.txt` | shipped | cue format reference |
| `docs/ART_DIRECTION.md` | shipped | palette, frame grammar, `visual{}` → render mapping for increment 2 |
| `docs/assets/*.jpg` | shipped | three wordless editorial plates; README cover, never composited |
| `stems/` | generated, gitignored | per-track splits from `stem_splitter.py`; only `stems/README.md` tracked |
| `renders/clips/` | empty, tracked | increment 2 cache target |
| `splices/` | empty, tracked | drop live takes here |
| `renders/final/` | not created | increment 3 output target |
| `clip_renderer.py`, `stitch_video.py`, `run_pipeline.py` | not created | increments 2–4, see `docs/ROADMAP.md` |

Catalogue: 11 unique tracks in the repo root. A byte-identical duplicate
(`tensor_rain_dance (1).mp3`) was removed — verified by sha1 before deleting.

## Data contract

`timeline.json` top level, in this order:

| key | meaning |
|-----|---------|
| `_readme`, `_field_guide` | human editing instructions, safe to ignore in code |
| `schema_version` | `"1.0"` — bump on any breaking change |
| `project` | title, artist, audio path, audio sha1, duration |
| `source` | decoder, sample rate, energy dB mapping, `bpm_override` |
| `tempo` | `bpm`, `confidence`, `bpm_raw`, `fold`, `candidates`, `beats_per_bar`, `first_downbeat_s` |
| `grid` | `beat_s`, `bar_s`, `bars_total` |
| `settings` | every planner flag that changed the output (reproducibility) |
| `cues` | path, timed?, lines total/placed |
| `play_order` | segment ids in playback order |
| `segments[]` | see below |
| `splice_slots[]` | see below |
| `energy_curve` | parallel `t` / `e` arrays, `step_s` |

`segments[]`: `id`, `type` (intro/verse/hook/bridge/outro), `label`, `start`,
`end`, `duration_s`, `start_bar`, `end_bar`, `bars`, `energy`,
`peak_energy`, `mood[]`, `vocal_focus`, `lyric_lines[]`, `splice_ids[]`,
`visual{grade, contrast, saturation, grain, vignette, motion, cut_on_beat,
cut_every_beats, lyric_style, overlay}`, `notes`.

`splice_slots[]`: `id`, `enabled`, `pattern` (trade-bars/drop-in/full-take),
`turn`, `visual_state` (call/response), `host_segment`, `host_section`,
`start`, `end`, `duration_s`, `start_bar`, `end_bar`, `bars`, `audio_mode`
(replace/overlay-duck/overlay-full), `duck_db`, `crossfade_ms`, `layout`,
`gain_db`, `expected{media,min_s,max_s}`, `cue_hint`, `file` (null until
filled), `notes`.

## Invariants — do not break these

1. **Determinism.** Same inputs + flags → byte-identical JSON. No clocks, no
   randomness, no dict-order drift in the plan. (Increment 2 inherits this for
   hashes: clip identity must depend on content, not on time.)
2. **Bar accuracy.** Splice and segment edges come from real bar boundaries in
   `pipeline/timeline.py::build_splices` (it takes the `bars` list, not
   `duration / bars`). Never reintroduce proportional maths.
3. **No hidden state.** Every input is a file path, every output is a file
   path, and the CLI prints what it read and wrote.
4. **Module boundaries.** `audio.py` knows nothing about video; `cues.py` knows
   nothing about sections; `timeline.py` knows nothing about rendering. Honour
   that when adding stages.
5. **The JSON is the human's file.** Keep key order stable, `indent=2`, and
   keep `_readme` / `_field_guide` current when adding fields.

## Decisions log

- **Sections are energy-driven, not ML.** Bars are classified against the
  midpoint of their 25th/75th energy percentile, short runs merge, long runs
  split. Predictable and explainable; the correction path is hand-editing.
- **Splitting uses letter suffixes** (`hook_1a`, `hook_1b`) so a chunk is never
  mistaken for a separate hook. `notes` says "part 2/4 of one hook".
- **Splice grammar is sized to the section**: `trade-bars` needs 3×`splice_bars`
  (you / track / you), otherwise `drop-in`, otherwise `full-take`.
  Default `--splice-bars 2` (~5s at 100 BPM) so 7–8 bar hooks still trade.
- **Tempo octave is a policy, not a measurement.** `fold_tempo()` folds the raw
  autocorrelation tempo into 85–150 BPM with the smallest doubling/halving and
  records it in `tempo.fold`. Rationale: an onset-density heuristic was tried
  and thrown away — every octave of every track scored 0.29–0.48, i.e. noise,
  and it flipped 112→56 and 136→68. Do not "improve" this without real
  evidence (annotated beats or a proper tracker); `--bpm` always wins.
  Resulting catalogue: 89.10–136.00 BPM, 2 folded tracks (184.57→92.28,
  66.26→132.52), 9 untouched.
- **miniaudio before ffmpeg** in `load_mono()`: no system packages needed, which
  matters on Android/Termux. ffmpeg remains the fallback.
- **`--max-section-bars 8`** by default: keeps re-render units near 12–20s
  instead of one 60s hook.
- **Stems are derived, not source.** Acapella/instrumental/drum splits can be
  regenerated from the mix, nothing in the pipeline reads them, and they are
  large. `stems/` is therefore a gitignored local workbench with a tracked
  `README.md` explaining the rule. If a stem ever becomes a real input, move it
  to `splices/` and document that — do not silently un-ignore the folder.
- **Art direction precedes the renderer.** Palette and frame grammar were fixed
  before `clip_renderer.py` exists so the first render cannot invent a look.
- **Centre split is a mask, not a model.** Mid/side cancellation is instant,
  dependency-free and deterministic, which is why it is the default — but it
  removes *everything* centred, not just the voice, and leaves artefacts. It is
  the scratch bed for recording takes, not a release stem. `--method demucs` is
  the release path; do not pretend the numpy path is equivalent.
- **Stems never rewrite the mix.** For `center`, `vocals + instrumental`
  reconstructs the source to 16-bit precision and `stems.json` proves it. For
  `demucs` it only approximates, which the manifest states rather than hides;
  the master audio is never replaced by a stem in either case.
- **demucs is the release path, center is the scratch path.** Measured on the
  hook: demucs pulls 5.1 dB out of the 300–3k vocal band with no low-end loss;
  center pulls 3.4 dB and costs 1.0 dB of low end. Both are useful; they are
  not interchangeable.

## Environment notes

- Python 3.12, venv at `.venv/` (gitignored). `numpy`, `miniaudio` installed;
  `imageio-ffmpeg` installed **only as an ffmpeg source for increments 2–3**.
- This cloud VM has no sudo/apt. `imageio_ffmpeg.get_ffmpeg_exe()` returns a
  working static ffmpeg (n9.0.2) — use it, or a real ffmpeg on PATH.
- `.venv`, `renders/clips/*.mp4` and `renders/clips/*.json` are gitignored;
  everything else in the repo is tracked.

## Verification log (increment 1)

- `py_compile` clean on `timeline_planner.py` + `pipeline/*.py`.
- Plan on `START_HERE_uproot_bootstrap_handshake.mp3`: 10 segments, 15 slots,
  99.38 BPM @ 0.812 confidence, first downbeat 0.534s, 29.6 KB JSON, exit 0.
- `--validate`: 0 errors, 0 warnings.
- Determinism: two identical runs → identical sha1.
- Cues: timed `.lrc` → 3/3 placed by timestamp; untimed `.txt` → 8/8 spread
  across verse/hook by duration.
- Corrupted timeline (segment overlap, slot outside host, ghost host) →
  4 errors, exit 1.
- Catalogue sweep across all 12 files (before dedupe): every track 2:36–3:02,
  hook-dominant, same intro→hook→break→hook→outro family.
- Duplicate `tensor_rain_dance (1).mp3` verified identical
  (`dbe297063c8f7af9793a77a8eba3c9f55e03421b`) then removed.

## Verification log (stem split)

- `.venv` + numpy 2.5.5 + miniaudio (PEP 668: the system pip is managed, use
  the venv; there is no system ffmpeg here, miniaudio decodes).
- `python3 stem_splitter.py START_HERE_uproot_bootstrap_handshake.mp3`:
  2:36.26, 44.1 kHz stereo, 2.3 s wall clock, vocals peak −1.82 dBFS / bed
  −1.65 dBFS, `vocals + bed = mix` max abs error 3e-08.
- Determinism: two runs to different `--out` dirs → identical WAV sha1s.
- Edge guard: first/last second peak bounded. Before zero-padding both ends of
  the signal, the first and last hop divided by a near-zero window sum and
  produced 15× spikes (peak read +23 dBFS); fixed in `_centre_voice`.
- `--method demucs` verified: demucs 4.1.0 + torch 2.15.0+cpu, htdemucs on 2
  cores, 1m37s for a 2:36 track (faster than realtime). Vocals peak −4.81 dBFS,
  bed −0.41 dBFS, output `stems/<slug>-demucs/`.
- demucs is **not** a complement: its two stems are independent estimates, so
  `vocals + bed` reconstructs approximately (rms error 0.0211 ≈ −31 dBFS,
  correlation 0.99981). `blend.complementary` is false for demucs and the CLI
  only fails hard on reconstruction for `center`, which is analytic (3e-08).
- Two real bugs found only by running demucs: the reconstruct check mono-summed
  a stereo vocal, and demucs' default 16-bit writer clipped a full-scale master
  (fixed with `--float32` plus a common output-gain guard).
- A/B listening set: `docs/assets/ab/` — 20s of the first hook, 96 kbps, both
  methods × vocals/instrumental (948 KB total). Not committed stems: derived.
- Still not verified: the split by ear. The numbers say which is cleaner; a
  human has to say which is usable.

## TODO (ordered)

- [ ] **Increment 2 — `clip_renderer.py`**: ffmpeg discovery, per-segment hash
      cache (`renders/clips/index.json`), base visual pass from `visual{}`.
- [ ] Decide frame size/aspect (1920×1080 vs 1080×1920) and bundle one font.
- [ ] Kinetic lyric overlay from `segments[].lyric_lines` + `visual.lyric_style`.
- [ ] `call`/`response` framing states at `splice_slots[].visual_state`, honouring
      `layout`.
- [ ] `--only / --force / --dry-run / --jobs`, and a log line proving cache hits.
- [ ] Prove: second run on an unchanged timeline renders zero clips.
- [ ] **Increment 3 — `stitch_video.py`**: concat on grid, splice placement,
      ducking, loudness normalise, `manifests/<title>.project.json`.
- [ ] **Increment 4 — `run_pipeline.py`**: `plan|render|stitch|all`.
- [ ] Fill two real splice slots in `splices/` and produce the first end-to-end
      video (this is the demo that proves the thesis, not the docs).
- [ ] Per-track timelines for the other 10 tracks
      (`manifests/<slug>/timeline.json`).
- [ ] Optional: word-level lyric timing (Whisper align) → `lyric_lines[].words`.
- [ ] Optional: swap the energy heuristic for librosa/aubio behind the same
      `Analysis` API, with the octave policy retained.

## Notes for another agent/model

- Read `docs/ROADMAP.md`, then `pipeline/timeline.py`'s module docstring. The
  schema is the contract; a new stage reads `timeline.json` and adds files, it
  does not redefine fields.
- Read `docs/ART_DIRECTION.md` before writing `clip_renderer.py`. The look is
  specified there as numbers (`visual{}` → filter values), not adjectives; the
  plates in `docs/assets/` are editorial identity and are never composited.
- Test against `START_HERE_uproot_bootstrap_handshake.mp3` first — its numbers
  are recorded above, so a regression shows up immediately.
- Keep the human in the loop: `timeline.json` is meant to be edited by hand
  between runs. Anything that makes it harder to diff is a bug.
- Do not add network calls, model downloads, or hidden caches at render time.
- If you change the schema: bump `SCHEMA_VERSION` in `pipeline/timeline.py` and
  `pipeline/__init__.py`, update `FIELD_GUIDE`, and note it here.

## Glossary

- **Bicameral** — two voices composing one piece: the generated track and the
  human take, each with its own role in the structure.
- **Splice slot** — a bar-accurate window reserved for a live audio/video take.
- **call / response** — which side of the trade the frame favours during a slot.
- **trade-bars** — you(2) → track(2) → you(2) inside one hook.
- **drop-in** — one take riding the tail of a section, music ducked under it.
- **fold** — the documented octave change applied to land in 85–150 BPM.
