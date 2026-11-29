"""Lyric / cue file parsing.

Accepts, in order of preference, any of:

  cues.json   {"title": "...", "artist": "...", "bpm": 87,
               "lines": [{"start": 12.5, "end": 15.0, "text": "line one"}, ...]}
              also accepts a bare list of {start,end,text} rows

  *.lrc       [00:12.50]line one          (end time inferred from next line)
  *.txt/*.tsv 00:12.50 - 00:15.00  line one
              00:12.50 | line one
              00:12.50 line one
              plain lyrics with no timestamps at all (evenly distributed later)

Lines starting with '#' are comments. Blank lines ignored.

Output is always:  {"title": str|None, "artist": str|None, "bpm": float|None,
                    "timed": bool, "lines": [{"start", "end", "text"}, ...]}

Swappable: as long as load() returns that shape, the planner does not care
where the lyrics came from (Whisper alignment, a DAW export, hand typing).
"""

from __future__ import annotations

import json
import os
import re

RANGE_RE = re.compile(
    r"^\[?\s*(\d{1,3}):(\d{2}(?:\.\d{1,3})?)\s*\]?"
    r"\s*(?:-|–|—|~|to)\s*"
    r"\[?\s*(\d{1,3}):(\d{2}(?:\.\d{1,3})?)\s*\]?\s*[|:]?\s*(.*)$"
)
STAMP_RE = re.compile(r"^\[?\s*(\d{1,3}):(\d{2}(?:\.\d{1,3})?)\s*\]?\s*[|:]?\s*(.*)$")


def _mmss(minutes: str, seconds: str) -> float:
    return int(minutes) * 60.0 + float(seconds)


def _clean(rows):
    out = []
    for row in rows:
        text = str(row.get("text", "")).strip()
        if not text:
            continue
        start = row.get("start")
        end = row.get("end")
        out.append(
            {
                "start": None if start is None else round(float(start), 3),
                "end": None if end is None else round(float(end), 3),
                "text": text,
            }
        )
    out.sort(key=lambda r: (r["start"] is None, r["start"] or 0.0))
    return out


def parse_text(raw: str):
    rows, untimed = [], []
    for line in raw.splitlines():
        line = line.strip().lstrip("\ufeff")
        if not line or line.startswith("#"):
            continue
        match = RANGE_RE.match(line)
        if match:
            rows.append(
                {
                    "start": _mmss(match.group(1), match.group(2)),
                    "end": _mmss(match.group(3), match.group(4)),
                    "text": match.group(5),
                }
            )
            continue
        match = STAMP_RE.match(line)
        if match:
            rows.append(
                {
                    "start": _mmss(match.group(1), match.group(2)),
                    "end": None,
                    "text": match.group(3),
                }
            )
            continue
        untimed.append(line)

    if not rows:
        return [{"start": None, "end": None, "text": t} for t in untimed]

    # infer end times for single-stamp lines
    for i, row in enumerate(rows):
        if row["end"] is None:
            nxt = rows[i + 1]["start"] if i + 1 < len(rows) else None
            row["end"] = round(nxt, 3) if nxt is not None else round(row["start"] + 4.0, 3)
    return rows


def load(path: str) -> dict:
    """Read a cue file. Returns the normalised dict described in the docstring."""
    with open(path, "r", encoding="utf-8-sig") as fh:
        raw = fh.read()

    meta = {"title": None, "artist": None, "bpm": None}

    if path.lower().endswith(".json") or raw.lstrip().startswith(("{", "[")):
        data = json.loads(raw)
        if isinstance(data, list):
            rows = data
        else:
            rows = data.get("lines") or data.get("cues") or data.get("lyrics") or []
            meta["title"] = data.get("title")
            meta["artist"] = data.get("artist")
            meta["bpm"] = data.get("bpm")
    else:
        rows = parse_text(raw)

    lines = _clean(rows)
    return {
        **meta,
        "timed": any(row["start"] is not None for row in lines),
        "lines": lines,
    }
