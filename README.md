![Damian — a bicameral music-video pipeline](docs/assets/hero-bicameral.jpg)

<h1 align="center">DAMIAN</h1>

<p align="center"><strong>Two voices. One bar grid. Zero hidden state.</strong><br>
An audio → timeline → film pipeline where the human take is a structural element, not a garnish.</p>

---

Every music-video tool I could find makes the same assumption: the song is
finished, the human performs it, the video is a skin stretched over the audio.

Damian assumes the opposite. The vocal take is planned **before a single frame
exists**. It gets bars, a host section, an audio duck curve, a frame state, a
name. The machine reserves room on the grid and refuses to fill it. That
reservation is the product.

It is also why this is four scripts instead of one: plan, render, stitch, run.
Each stage reads files and writes files. Delete any stage and the others still
make sense. Swap the tempo detector, the lyric parser, the renderer — the
contract holds, because the contract is `timeline.json`: a document a human can
open, read, and disagree with.

### The three plates

![Two profiles rendered as waveform and celluloid](docs/assets/plate-two-voices.jpg)

The machine and the human, drawn in the same gesture. Amber is the measured
signal — `pipeline/audio.py`, RMS energy, the folded tempo, the bar grid. Cyan
is the recorded body — the take that lands in `splices/`. They meet at a seam
that is not a fade. It is a splice: bar-accurate, named, editable.

![A magnetic tape splice on an editing bench](docs/assets/plate-tape-splice.jpg)

Increment 2's thesis in one object. You do not re-render the song to change one
hook; you cut at the join. `renders/clips/<segment_id>__<hash>.mp4` + a hash
cache means the loop is seconds, not minutes. The blade is the cache key.

![Waveform and filmstrip interlocking](docs/assets/hero-bicameral.jpg)

The plan and the picture, interlocked. Nothing here is decoration added after
the fact — every visual property below is already a field in `timeline.json`,
waiting for a renderer that reads it instead of guessing.

> The art direction is a spec, not a mood board: `docs/ART_DIRECTION.md` maps
> palette, grain, and frame states onto the `visual{}` block the planner already
> emits.

---

## What this repo is

Working repo for the bicameral pipeline: eleven full mixes, the planner that
cuts them into a bar grid, and the art direction that decides how they get
filmed. Stem splits are local-only — see `stems/README.md`.

## Layout
- `*.mp3` (repo root) — the catalogue: eleven full mixes, the only audio in
  version control
- `pipeline/` — stage modules (`audio`, `cues`, `timeline`), each swappable
- `cues/` — lyric/cue files: `.json`, `.lrc`, `.txt`
- `splices/` — live spoken/vocal takes; these are inputs, so they are tracked
- `manifests/` — timelines, notes, and transfer logs
- `renders/` — modular clip chunks and stitched outputs (mp4s gitignored)
- `docs/` — roadmap, art direction, and the plates in `docs/assets/`
- `stems/` — **local only**: acapella/instrumental/drum splits are derived
  artifacts, gitignored, and read by no stage

## Increment 1 — plan (`timeline_planner.py`)

    pip install -r requirements.txt          # numpy + optional miniaudio decoder
    python3 timeline_planner.py START_HERE_uproot_bootstrap_handshake.mp3 \
        --title "Uproot Bootstrap Handshake" --artist Damian

Writes `manifests/timeline.json`: bar-quantised sections (intro / verse / hook /
bridge / outro), measured energy, visual mood tags, timestamped lyric lines and
`splice_slots` where live takes drop in. Edit that file by hand, then:

    python3 timeline_planner.py --validate manifests/timeline.json

Useful flags: `--cues FILE`, `--bpm N`, `--splice-bars N`, `--no-splice`,
`--max-section-bars N`, `--out PATH`.

Code split (each file swappable on its own):

    pipeline/audio.py      decode + energy/tempo analysis
    pipeline/cues.py       .json / .lrc / .txt cue parsing
    pipeline/timeline.py   schema, section planning, splice slots, validation
    timeline_planner.py    CLI wrapper (increment 1)

Tempo: beats are canonicalised into 85–150 BPM so every track in the catalogue
cuts alike; `tempo.fold` in the JSON records any octave change. `--bpm` wins.

## Docs
- `docs/ROADMAP.md` — the four increments, acceptance criteria, non-goals
- `docs/ART_DIRECTION.md` — palette, frame grammar, and the `visual{}` → render mapping
- `HANDOFF.md` — current state, invariants, TODO list, notes for another agent
