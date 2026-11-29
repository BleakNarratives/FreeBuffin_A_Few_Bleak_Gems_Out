"""FreeBuffin pipeline — small, swappable stage modules.

Every file here is meant to be replaceable on its own:

    pipeline/audio.py      decode + energy/tempo analysis (no video knowledge)
    pipeline/cues.py       lyric / cue file parsing (json, lrc, txt)
    pipeline/timeline.py   timeline.json schema, section planning, splice slots

Stage scripts sit one level up and only wire these together:

    timeline_planner.py    increment 1 — plan
    clip_renderer.py       increment 2 — render (per segment, hash-cached)
    stitch_video.py        increment 3 — stitch
    run_pipeline.py        increment 4 — CLI

Nothing here holds state between runs. Inputs are files, outputs are files.
"""

__version__ = "0.1.0"
SCHEMA_VERSION = "1.0"
