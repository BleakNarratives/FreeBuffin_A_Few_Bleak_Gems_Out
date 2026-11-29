# ROADMAP — FreeBuffin_A_Few_Bleak_Gems_Out

A modular music-video pipeline for **bicameral composition**: an AI-generated
track on one side, a human live vocal/spoken take on the other, trading bars.
The video is not decoration added after the song — the human voice is a
structural element of the plan, with its own bar-accurate slots.

Four increments, each independently runnable, each replaceable without
regenerating the whole video. Files on disk are the only interface between
them. No database, no daemon, no hidden state.

| # | Increment | Script | Status |
|---|-----------|--------|--------|
| 1 | Timeline & beat/cue planner | `timeline_planner.py` | **shipped** |
| 2 | Modular visual & lyric clip generator | `clip_renderer.py` | next |
| 3 | Live splice & final assembly stitcher | `stitch_video.py` | planned |
| 4 | CLI / config entrypoint | `run_pipeline.py` | planned |

---

## Increment 1 — plan (shipped)

**In:** one audio file (MP3/WAV/anything ffmpeg or miniaudio reads), optional
cues/lyrics file (`.json`, `.lrc`, `.txt`).

**Out:** `manifests/timeline.json` — bar-quantised segments, measured energy,
visual mood tags, timestamped lyric lines, explicit `splice_slots`.

**Modules**

| file | job | swap it when |
|------|-----|--------------|
| `pipeline/audio.py` | decode, RMS energy, tempo, bar grid | you want librosa/aubio/essentia instead of the stdlib+numpy heuristic |
| `pipeline/cues.py` | parse `.json` / `.lrc` / `.txt` cues | lyrics come from a Whisper aligner or a DAW export |
| `pipeline/timeline.py` | schema, section planning, splice grammar, validation | you want a different structural heuristic or splice grammar |
| `timeline_planner.py` | CLI wiring only | you want a different command surface |

**Contract:** `pipeline/timeline.py` owns the schema. Nothing else may invent
fields. Bump `SCHEMA_VERSION` for any breaking change and note it in
`HANDOFF.md`.

**Companion (shipped):** `stem_splitter.py` produces `vocals.wav` /
`instrumental.wav` / `stems.json` per track, so a take can be recorded against
the bed before any frame exists. It is not a numbered increment: it is an input
prep stage, and increment 3 consumes its output.

**Acceptance (met):** plan runs on all catalogue tracks; `--validate` clean;
byte-identical output for identical inputs; timed and untimed cues both land;
corrupting the JSON produces errors, not silent breakage.

---

## Increment 2 — render (`clip_renderer.py`)

Render **per segment**, not one monolithic video, so a single verse or hook can
be re-rendered in seconds. This is the increment that makes the loop fast.

**In:** `timeline.json`, the source audio (for energy-driven motion), optional
per-segment overrides.

**Out:** `renders/clips/<segment_id>__<hash>.mp4` plus `renders/clips/index.json`
mapping segment → clip + hash inputs.

**Requirements**

1. **One clip per segment.** 4–12s target chunks: honour `segments[].start/end`;
   if a segment exceeds ~12s, subdivide on `visual.cut_every_beats` but keep the
   subdivision deterministic and named (`hook_1a.02`).
2. **Hash cache.** `sha1(segment payload + style + code version + encoder flags)`.
   Re-running with unchanged input must skip rendering entirely and say so.
   Changing one segment's `visual` re-renders only that segment.
3. **Gritty industrial look.** High contrast, crushed saturation, film grain,
   vignette, chromatic aberration, strobe cuts on the beat. Driven by
   `segments[].visual` (already in the timeline) — never hardcode it in code.
4. **Kinetic lyric/bar overlays.** Cue lines from `segments[].lyric_lines`;
   styles from `visual.lyric_style` (`lower-third-scratch`, `kinetic-stack`,
   `centered-bare`). Word-level timing does not exist yet — split long lines
   across the line's own time window deterministically.
5. **Call-and-response visual states.** For each `splice_slots[].visual_state`:
   - `call` — frame favours the track: full-bleed, your side dark/edge.
   - `response` — frame splits or shifts to your side, per `layout`
     (`split-vertical`, `split-horizontal`, `pip-corner`, `push-out`).
   The slot window is where the cut happens; the clip must carry the right frame
   state at the right second so the stitcher can drop your take straight in.
6. **`--only`, `--force`, `--dry-run`, `--jobs`** — per-segment targeting is the
   whole point of the increment.

**Open questions for this increment**

- Frame size / aspect: 1920×1080 landscape vs 1080×1920 vertical for Shorts.
  Decide once, store it in `renders/clips/index.json` and the stitcher manifest.
- Font for overlays: pick one bundled font (no network fetch at render time).
- ffmpeg: this workspace has no system ffmpeg; use `imageio-ffmpeg`'s static
  binary, or a real `ffmpeg` on PATH when run on the phone/Termux.

**Acceptance:** second run of an unchanged timeline renders zero clips; touching
one segment's `visual.grain` re-renders exactly one clip; clips concat in
`play_order` without A/V drift.

---

## Increment 3 — stitch (`stitch_video.py`)

**In:** `renders/clips/index.json`, your files in `splices/` (audio and/or
video), the master track, `timeline.json`, and — when you recorded against a
split — `stems/<slug>/instrumental.wav` + `vocals.wav` from `stem_splitter.py`.

**Out:** `renders/final/<title>.mp4` **and** `manifests/<title>.project.json` —
the editable assembly manifest (clip order, splice file paths, gains, duck
curves, crossfades) so a single take can be swapped without rebuilding anything.

**Requirements**

1. Concatenate base clips on the timeline grid; never re-encode twice
   (single encode pass, cut-accurate).
2. For each enabled slot with a `file`: place at `start`, honour `audio_mode`
   (`replace`, `overlay-duck`, `overlay-full`), `gain_db`, `crossfade_ms`.
3. Ducking: music dips to `duck_db` for the slot, with equal-power crossfades
   at the edges; nothing pops.
4. Loudness: normalise the master to a target (e.g. -14 LUFS) and give the
   splice takes a measured trim so track and voice sit at the same level.
5. Timebase: resample/retime mismatched takes (44.1k vs 48k, 30 vs 24 fps)
   before assembly, and log any take longer than its slot.
6. Missing slot file → warn and leave the track playing; never fail the render.

**Acceptance:** fill two slots, get a video where those two windows trade bars
cleanly; swap one splice file and re-stitch without touching Increment 2 output.

---

## Increment 4 — CLI (`run_pipeline.py`)

    python3 run_pipeline.py plan   START_HERE_uproot_bootstrap_handshake.mp3
    python3 run_pipeline.py render --timeline manifests/timeline.json --only hook_1a
    python3 run_pipeline.py stitch --timeline manifests/timeline.json
    python3 run_pipeline.py all    START_HERE_uproot_bootstrap_handshake.mp3

Same behaviour as calling the stage scripts, plus: shared `--timeline`,
`--quiet`/`--verbose`, clear per-stage progress, non-zero exit on real failure,
and no state beyond the files each stage writes. `config/default.json` (optional)
holds defaults; command-line flags always win.

---

## Non-goals

- No web UI, no cloud render farm, no database.
- No auto-selection of takes: the human picks what fills a slot.
- No generative video model in Increment 2; procedural ffmpeg filters only.
  (A diffusion pass can be a later, optional per-segment renderer swapped in
  behind the same clip contract.)
- No re-encoding of the master audio unless a splice requires it.

## Known issues / decisions pending

- **Tempo octave** — resolved as policy: fold into 85–150 BPM, record the fold in
  `tempo.fold`, `--bpm` overrides. Not a measurement; see `HANDOFF.md`.
- **Section heuristic** is energy-based, not ML. Hand-editing `timeline.json` is
  the intended correction path, which is why the file is readable.
- Catalogue is 11 unique tracks (one byte-identical duplicate removed).
