# Damian — Audio, Stem, Splice & Clip Pipeline

Unified staging space for AI DAW tracks, vocal/instrumental stems, live call-and-response splices, and Freebuff video renders.

## Layout
- `tracks/` — Full songs, beats, and raw AI music exports
- `stems/` — Isolated vocals, instrumentals, drums, and acapella splits
- `splices/` — Live spoken/vocal call-and-response inserts and raw takes
- `renders/` — Modular Freebuff clip chunks and stitched video outputs
- `manifests/` — Timelines, notes, and transfer logs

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
- `HANDOFF.md` — current state, invariants, TODO list, notes for another agent
