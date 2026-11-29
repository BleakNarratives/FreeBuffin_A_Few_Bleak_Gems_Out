"""timeline.json — schema, section planning, splice slots, validation.

This module owns the contract every stage reads:

    segments[]      time-ranged structural blocks (intro / verse / hook / ...)
    splice_slots[]  where a live take can drop in and trade bars
    play_order      segment ids in playback order
    tempo/grid      bar-accurate numbers so every stage cuts on the same grid

Everything below produces plain dicts with a fixed key order, so the JSON is
stable, diff-friendly and safe to hand-edit. No state is stored anywhere else.

Swap-out points: replace `plan_sections()` to try a different structural
heuristic; replace `build_splices()` to change the call-and-response grammar.
The rest of the pipeline only needs the shapes defined here.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field

SCHEMA_VERSION = "1.0"

SECTION_TYPES = ("intro", "verse", "hook", "bridge", "outro")

MOODS = {
    "intro": ["cold-open", "grain-heavy", "monochrome", "smoke-haze"],
    "verse": ["gritty", "tight-framing", "handheld-drift", "shadow-split"],
    "hook": ["strobe-cut", "high-contrast", "burn-orange", "push-in"],
    "bridge": ["hollow-wide", "blowout-backlight", "slow-drift"],
    "outro": ["ember-fade", "slow-zoom", "grain-crawl"],
}

# The hand-editable per-segment look. clip_renderer.py (increment 2) reads this
# verbatim, so tweaking a number here re-renders just that one segment.
VISUALS = {
    "intro": {
        "grade": "bleach-bypass", "contrast": 1.45, "saturation": 0.25,
        "grain": 0.65, "vignette": 0.55, "motion": "slow-drift",
        "cut_on_beat": True, "cut_every_beats": 4,
        "lyric_style": "lower-third-scratch", "overlay": "timecode-burn",
    },
    "verse": {
        "grade": "cold-steel", "contrast": 1.55, "saturation": 0.20,
        "grain": 0.55, "vignette": 0.45, "motion": "handheld-drift",
        "cut_on_beat": True, "cut_every_beats": 2,
        "lyric_style": "lower-third-scratch", "overlay": "sprocket-roll",
    },
    "hook": {
        "grade": "burn-orange", "contrast": 1.70, "saturation": 0.45,
        "grain": 0.50, "vignette": 0.35, "motion": "push-in",
        "cut_on_beat": True, "cut_every_beats": 1,
        "lyric_style": "kinetic-stack", "overlay": "strobe-slits",
    },
    "bridge": {
        "grade": "sodium-haze", "contrast": 1.35, "saturation": 0.15,
        "grain": 0.70, "vignette": 0.60, "motion": "slow-drift",
        "cut_on_beat": True, "cut_every_beats": 4,
        "lyric_style": "centered-bare", "overlay": "none",
    },
    "outro": {
        "grade": "ember-fade", "contrast": 1.30, "saturation": 0.30,
        "grain": 0.70, "vignette": 0.50, "motion": "slow-zoom",
        "cut_on_beat": False, "cut_every_beats": 4,
        "lyric_style": "lower-third-scratch", "overlay": "grain-crawl",
    },
}

VOCAL_FOCUS = {
    "intro": "ambient", "verse": "lead", "hook": "lead+stack",
    "bridge": "bare-lead", "outro": "fading-lead",
}

# How the frame behaves while two voices trade — cycled per splice turn.
SPLICE_LAYOUTS = ("split-vertical", "split-horizontal", "pip-corner", "push-out")

FIELD_GUIDE = {
    "segments[].start / end": "seconds, bar-quantised. Edit freely; keep them ordered and non-overlapping.",
    "segments[].type": "intro | verse | hook | bridge | outro — drives the visual preset.",
    "segments[].mood": "free-form tags for searching/clip matching; add your own.",
    "segments[].energy": "0-100 measured loudness. Hand-edit to steer the look.",
    "segments[].visual": "read verbatim by clip_renderer.py; change any value to re-render only this segment.",
    "segments[].lyric_lines": "timestamped text inside this segment. Edit text/timing directly.",
    "splice_slots[].start / end": "the window your live take occupies. Must sit inside host_segment.",
    "splice_slots[].file": "null = slot waits for you. Set a path under splices/ to fill it.",
    "splice_slots[].enabled": "false keeps the slot in the plan but skips it at stitch time.",
    "splice_slots[].audio_mode": "replace (you take the bars) | overlay-duck (you ride on top) | overlay-full.",
    "splice_slots[].visual_state": "call | response — which side of the trade the frame favours.",
}


def _r3(value) -> float:
    return round(float(value), 3)


def _pct(values, q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    pos = (len(ordered) - 1) * (q / 100.0)
    lower = int(pos)
    upper = min(lower + 1, len(ordered) - 1)
    frac = pos - lower
    return ordered[lower] * (1 - frac) + ordered[upper] * frac


@dataclass
class PlannerOptions:
    """Everything that changes the plan. Echoed into timeline.json["settings"]."""

    beats_per_bar: int = 4
    bpm_range: tuple = (85.0, 150.0)
    min_section_bars: int = 2
    max_section_bars: int = 8
    splices: bool = True
    splice_bars: int = 2
    splice_on: tuple = ("verse", "hook")
    energy_step_s: float = 0.5


# --------------------------------------------------------------------------- #
# bars -> sections
# --------------------------------------------------------------------------- #
def build_bars(analysis, opts: PlannerOptions):
    """Quantise the track to bars, with measured energy per bar."""
    bar_s = analysis.bar_s
    bars = []
    start = analysis.first_downbeat_s

    if start > 0.15 * bar_s:
        bars.append(
            {"i": 0, "start": 0.0, "end": _r3(start),
             "energy": analysis.energy(0.0, start)}
        )
        cursor = start
    else:
        cursor = 0.0

    while cursor < analysis.duration_s - 0.05:
        end = min(cursor + bar_s, analysis.duration_s)
        bars.append(
            {"i": len(bars), "start": _r3(cursor), "end": _r3(end),
             "energy": analysis.energy(cursor, end)}
        )
        cursor = end

    # fold a sliver of a final bar back into its neighbour
    if len(bars) >= 2 and (bars[-1]["end"] - bars[-1]["start"]) < 0.45 * bar_s:
        bars[-2]["end"] = bars[-1]["end"]
        bars.pop()
    for idx, bar in enumerate(bars):
        bar["i"] = idx
    return bars


def _runs(bars, threshold: float):
    runs = []
    for bar in bars:
        loud = bar["energy"] >= threshold
        if runs and runs[-1]["loud"] == loud:
            runs[-1]["bars"].append(bar)
        else:
            runs.append({"loud": loud, "bars": [bar]})
    return runs


def _merge_short(runs, min_bars: int):
    while len(runs) > 1:
        victim = next((i for i, run in enumerate(runs) if len(run["bars"]) < min_bars), None)
        if victim is None:
            break
        if victim > 0:
            runs[victim - 1]["bars"].extend(runs[victim]["bars"])
        else:
            runs[1]["bars"] = runs[0]["bars"] + runs[1]["bars"]
        del runs[victim]

    merged = [runs[0]]
    for run in runs[1:]:
        if run["loud"] == merged[-1]["loud"]:
            merged[-1]["bars"].extend(run["bars"])
        else:
            merged.append(run)
    return merged


def _chunks(bars, max_bars: int):
    """Split one musical run into even chunks no longer than `max_bars`."""
    count = len(bars)
    if count <= max_bars:
        return [bars]
    parts = -(-count // max_bars)
    size = -(-count // parts)
    return [bars[i:i + size] for i in range(0, count, size)]


def _labels(runs):
    labels = []
    counts = {"hook": 0, "verse": 0, "bridge": 0}
    total = len(runs)
    for i, run in enumerate(runs):
        kind = "hook" if run["loud"] else "verse"
        if i == 0 and not run["loud"]:
            kind = "intro"
        if i == total - 1 and i > 0 and not run["loud"]:
            kind = "outro"
        elif 0 < i < total - 1 and not run["loud"] and len(run["bars"]) >= 8 and counts["hook"] >= 1:
            kind = "bridge"
        if kind in counts:
            counts[kind] += 1
        labels.append(kind)
    return labels


def _visual(kind: str, energy: float) -> dict:
    visual = dict(VISUALS[kind])
    if energy >= 85:
        visual["contrast"] = round(visual["contrast"] + 0.15, 2)
        visual["grain"] = round(visual["grain"] + 0.05, 2)
    elif energy <= 35:
        visual["grain"] = round(visual["grain"] + 0.15, 2)
        visual["cut_on_beat"] = False
    return visual


def _moods(kind: str, energy: float):
    tags = list(MOODS[kind])
    if energy >= 85:
        tags.append("peak-clipping")
    elif energy <= 35:
        tags.append("hollow-mix")
    return tags


def plan_sections(analysis, opts: PlannerOptions):
    """Energy-based structural plan, snapped to the bar grid.

    Returns (segments, bars) — the bar list is handed to build_splices so that
    slot edges land on real bar boundaries, including a short lead-in bar.
    """
    bars = build_bars(analysis, opts)
    if not bars:
        return [], []

    body = [bar["energy"] for bar in bars[1:-1]] or [bar["energy"] for bar in bars]
    threshold = (_pct(body, 25) + _pct(body, 75)) / 2.0

    runs = _merge_short(_runs(bars, threshold), opts.min_section_bars)
    kinds = _labels(runs)

    segments = []
    counters = {"verse": 0, "hook": 0, "bridge": 0}
    for run, kind in zip(runs, kinds):
        if kind in counters:
            counters[kind] += 1
            base_id = f"{kind}_{counters[kind]}"
            base_label = f"{kind.title()} {counters[kind]}"
        else:
            base_id = kind
            base_label = kind.title()

        parts = _chunks(run["bars"], opts.max_section_bars)
        for index, run_bars in enumerate(parts):
            letter = chr(ord("a") + index) if len(parts) > 1 else ""
            start = run_bars[0]["start"]
            end = run_bars[-1]["end"]
            bar_energies = [bar["energy"] for bar in run_bars]
            energy = round(sum(bar_energies) / len(bar_energies), 1)

            notes = []
            if letter:
                notes.append(
                    f"part {index + 1}/{len(parts)} of one {kind} — auto-split for "
                    "chunked rendering; retime or relabel freely"
                )
            if analysis.tempo_confidence < 0.25:
                notes.append("low tempo confidence — check bar alignment by ear")

            segments.append(
                {
                    "id": base_id + letter,
                    "type": kind,
                    "label": base_label + (f" {letter.upper()}" if letter else ""),
                    "start": _r3(start),
                    "end": _r3(end),
                    "duration_s": _r3(end - start),
                    "start_bar": run_bars[0]["i"],
                    "end_bar": run_bars[-1]["i"] + 1,
                    "bars": len(run_bars),
                    "energy": energy,
                    "peak_energy": max(bar_energies),
                    "mood": _moods(kind, energy),
                    "vocal_focus": VOCAL_FOCUS[kind],
                    "lyric_lines": [],
                    "splice_ids": [],
                    "visual": _visual(kind, energy),
                    "notes": "; ".join(notes),
                }
            )
    return segments, bars


# --------------------------------------------------------------------------- #
# lyrics
# --------------------------------------------------------------------------- #
def attach_lyrics(segments, cues: dict) -> int:
    """Place cue lines onto segments. Returns how many lines landed."""
    lines = list(cues.get("lines") or [])
    if not lines or not segments:
        return 0

    if cues.get("timed"):
        placed = 0
        for line in lines:
            start = line.get("start")
            if start is None:
                continue
            host = None
            for seg in segments:
                if seg["start"] <= start < seg["end"]:
                    host = seg
                    break
            if host is None:
                host = segments[0] if start < segments[0]["start"] else segments[-1]
            host["lyric_lines"].append(
                {"start": line["start"], "end": line.get("end"), "text": line["text"]}
            )
            placed += 1
        return placed

    # untimed: distribute across the vocal sections, weighted by duration
    targets = [seg for seg in segments if seg["type"] in ("verse", "hook", "bridge")]
    if not targets:
        return 0
    weights = [seg["duration_s"] for seg in targets]
    total = sum(weights) or 1.0
    count = len(lines)

    counts = [0] * len(targets)
    for i in range(count):
        position = (i + 0.5) / count * total
        walked = 0.0
        for j, weight in enumerate(weights):
            if position < walked + weight:
                counts[j] += 1
                break
            walked += weight

    cursor = 0
    for seg, share in zip(targets, counts):
        if share <= 0:
            continue
        span = (seg["end"] - seg["start"]) / share
        for k in range(share):
            start = seg["start"] + k * span
            seg["lyric_lines"].append(
                {"start": _r3(start), "end": _r3(start + span), "text": lines[cursor]["text"]}
            )
            cursor += 1
    return cursor


# --------------------------------------------------------------------------- #
# call-and-response splice slots
# --------------------------------------------------------------------------- #
def build_splices(segments, bars, opts: PlannerOptions):
    slots = []
    turn = 0

    for seg in segments:
        if seg["type"] not in opts.splice_on:
            continue

        seg_bars = bars[seg["start_bar"]:seg["end_bar"]]
        bar_count = len(seg_bars)
        if bar_count < 2:
            continue
        span = opts.splice_bars

        # Grammar, sized to whatever the segment actually is:
        #   trade-bars  you(sb) / track(sb) / you(sb)   -- needs 3 bars of room
        #   drop-in     one take riding the tail of the section
        #   full-take   the section is too short to split, you take all of it
        if bar_count >= 3 * span:
            base = bar_count - 3 * span
            placements = [(base, base + span), (base + 2 * span, base + 3 * span)]
            pattern = "trade-bars"
        elif bar_count >= 2 * span:
            placements = [(bar_count - span, bar_count)]
            pattern = "drop-in"
        else:
            placements = [(0, bar_count)]
            pattern = "full-take"

        for bar_from, bar_to in placements:
            if bar_to > bar_count:
                continue
            turn += 1
            start = seg_bars[bar_from]["start"]
            end = seg_bars[bar_to - 1]["end"]
            replace = pattern == "trade-bars"
            slots.append(
                {
                    "id": f"splice_{turn:03d}",
                    "enabled": True,
                    "pattern": pattern,
                    "turn": turn,
                    "visual_state": "call" if turn % 2 else "response",
                    "host_segment": seg["id"],
                    "host_section": seg["type"],
                    "start": _r3(start),
                    "end": _r3(end),
                    "duration_s": _r3(end - start),
                    "start_bar": seg["start_bar"] + bar_from,
                    "end_bar": seg["start_bar"] + bar_to,
                    "bars": bar_to - bar_from,
                    "audio_mode": "replace" if replace else "overlay-duck",
                    "duck_db": 0.0 if replace else -9.0,
                    "crossfade_ms": 140,
                    "layout": SPLICE_LAYOUTS[(turn - 1) % len(SPLICE_LAYOUTS)],
                    "gain_db": 0.0,
                    "expected": {
                        "media": "audio_or_video",
                        "min_s": _r3(min(2.0, end - start)),
                        "max_s": _r3(max(12.0, end - start)),
                    },
                    "cue_hint": (
                        f"{seg['label']} · bars {bar_from + 1}-{bar_to} · "
                        + {
                            "trade-bars": "your take; the track answers in the gap between your slots",
                            "drop-in": "your take rides the tail of this section",
                            "full-take": "short section — you own all of it",
                        }[pattern]
                    ),
                    "file": None,
                    "notes": "",
                }
            )
    return slots


def link_splices(segments, slots):
    by_segment = {}
    for slot in slots:
        by_segment.setdefault(slot["host_segment"], []).append(slot["id"])
    for seg in segments:
        seg["splice_ids"] = by_segment.get(seg["id"], [])


# --------------------------------------------------------------------------- #
# document
# --------------------------------------------------------------------------- #
def _sha1(path: str) -> str:
    digest = hashlib.sha1()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def build_document(analysis, audio_path: str, opts: PlannerOptions, *,
                   cues: dict | None = None, cues_path: str | None = None,
                   title: str | None = None, artist: str | None = None,
                   bpm_override: float | None = None) -> dict:
    segments, bars = plan_sections(analysis, opts)
    placed = attach_lyrics(segments, cues or {})

    slots = build_splices(segments, bars, opts) if opts.splices else []
    link_splices(segments, slots)

    times, energies = analysis.curve(step=opts.energy_step_s)
    tempo_conf = analysis.tempo_confidence if not bpm_override else 1.0

    return {
        "_readme": [
            "Hand-editable plan. Every timestamp is seconds, snapped to the bar grid in `grid`.",
            "Same track + same settings -> identical file, so git diffs show only your edits.",
            "Change a segment's start/end/mood/visual, or fill in splice_slots[].file, then re-run the stage you need.",
            "Validate after editing:  python3 timeline_planner.py --validate manifests/timeline.json",
            "tempo.fold records any octave change made to land inside settings.bpm_range;"
            " --bpm forces the exact number instead.",
            "Field reference: see `_field_guide` below.",
        ],
        "_field_guide": FIELD_GUIDE,
        "schema_version": SCHEMA_VERSION,
        "generated_by": "timeline_planner.py (increment 1)",
        "project": {
            "title": title or os.path.splitext(os.path.basename(audio_path))[0],
            "artist": artist or "",
            "audio": audio_path,
            "audio_sha1": _sha1(audio_path),
            "audio_bytes": os.path.getsize(audio_path),
            "duration_s": analysis.duration_s,
        },
        "source": {
            "sample_rate": analysis.sample_rate,
            "decoder": analysis.backend,
            "analysis_frame_s": round(1.0 / analysis.fps, 4),
            "energy_map_db": [analysis.energy_lo_db, analysis.energy_hi_db],
            "bpm_override": bpm_override,
        },
        "tempo": {
            "bpm": analysis.bpm,
            "confidence": round(tempo_conf, 3),
            "bpm_raw": analysis.bpm_raw,
            "fold": analysis.bpm_fold,
            "candidates": analysis.bpm_candidates,
            "beats_per_bar": analysis.beats_per_bar,
            "first_downbeat_s": analysis.first_downbeat_s,
        },
        "grid": {
            "beat_s": _r3(analysis.beat_s),
            "bar_s": _r3(analysis.bar_s),
            "bars_total": (segments[-1]["end_bar"] if segments else 0),
        },
        "settings": {
            "beats_per_bar": opts.beats_per_bar,
            "bpm_range": list(opts.bpm_range),
            "min_section_bars": opts.min_section_bars,
            "max_section_bars": opts.max_section_bars,
            "splices": opts.splices,
            "splice_bars": opts.splice_bars,
            "splice_on": list(opts.splice_on),
            "energy_step_s": opts.energy_step_s,
        },
        "cues": {
            "path": cues_path,
            "timed": bool((cues or {}).get("timed")),
            "lines_total": len((cues or {}).get("lines") or []),
            "lines_placed": placed,
        },
        "play_order": [seg["id"] for seg in segments],
        "segments": segments,
        "splice_slots": slots,
        "energy_curve": {
            "step_s": opts.energy_step_s,
            "t": times,
            "e": energies,
        },
    }


# --------------------------------------------------------------------------- #
# validation + reporting
# --------------------------------------------------------------------------- #
def validate(doc: dict):
    """Return (errors, warnings) for a possibly hand-edited timeline."""
    errors, warnings = [], []
    duration = float(doc.get("project", {}).get("duration_s") or 0.0)

    segments = doc.get("segments") or []
    if not segments:
        errors.append("no segments")
        return errors, warnings

    seen = set()
    previous_end = 0.0
    for i, seg in enumerate(segments):
        sid = seg.get("id") or f"#{i}"
        if sid in seen:
            errors.append(f"duplicate segment id {sid!r}")
        seen.add(sid)

        for key in ("start", "end"):
            if not isinstance(seg.get(key), (int, float)):
                errors.append(f"{sid}: {key} missing or not a number")
        if not isinstance(seg.get("start"), (int, float)) or not isinstance(seg.get("end"), (int, float)):
            continue

        if seg["end"] <= seg["start"]:
            errors.append(f"{sid}: end <= start")
        if seg["start"] < previous_end - 1e-3:
            errors.append(f"{sid}: overlaps or precedes previous segment ({previous_end:.3f}s)")
        if duration and seg["end"] > duration + 1e-3:
            errors.append(f"{sid}: ends after track duration ({duration:.3f}s)")
        if seg.get("type") not in SECTION_TYPES:
            warnings.append(f"{sid}: unknown type {seg.get('type')!r}")
        if seg.get("bars", 0) < 1:
            warnings.append(f"{sid}: fewer than one bar")
        previous_end = max(previous_end, seg["end"])

    if duration and previous_end < duration - 0.5:
        warnings.append(f"last segment ends {duration - previous_end:.2f}s before the track does")

    slot_spans = []
    for slot in doc.get("splice_slots") or []:
        sid = slot.get("id", "?")
        host = next((s for s in segments if s.get("id") == slot.get("host_segment")), None)
        if host is None:
            errors.append(f"{sid}: host_segment {slot.get('host_segment')!r} not found")
            continue
        if not isinstance(slot.get("start"), (int, float)) or not isinstance(slot.get("end"), (int, float)):
            errors.append(f"{sid}: start/end must be numbers")
            continue
        if slot["end"] <= slot["start"]:
            errors.append(f"{sid}: end <= start")
        if slot["start"] < host["start"] - 1e-3 or slot["end"] > host["end"] + 1e-3:
            errors.append(f"{sid}: sits outside host {host['id']} ({host['start']}-{host['end']}s)")
        slot_spans.append((slot["start"], slot["end"], sid))

        target = slot.get("file")
        if target and not os.path.exists(target):
            warnings.append(f"{sid}: file {target!r} does not exist yet")
        if not slot.get("enabled", True):
            warnings.append(f"{sid}: disabled — the track plays through this slot")

    slot_spans.sort()
    for (a_start, a_end, a_id), (b_start, b_end, b_id) in zip(slot_spans, slot_spans[1:]):
        if b_start < a_end - 1e-3:
            errors.append(f"{a_id} overlaps {b_id}")

    return errors, warnings


def write(doc: dict, path: str):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def read(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def format_clock(seconds: float) -> str:
    minutes, rest = divmod(max(0.0, float(seconds)), 60.0)
    return f"{int(minutes)}:{rest:05.2f}"


def summary(doc: dict) -> str:
    tempo = doc.get("tempo", {})
    segments = doc.get("segments") or []
    slots = doc.get("splice_slots") or []
    lines = [
        f"  bpm {tempo.get('bpm')}  conf {tempo.get('confidence')}  "
        f"{tempo.get('beats_per_bar')}/4  bar {doc.get('grid', {}).get('bar_s')}s",
        f"  {len(segments)} segments, {len(slots)} splice slots",
        "",
        f"  {'id':<10}{'type':<8}{'bars':>5}  {'time':<20}{'energy':>7}  mood",
    ]
    for seg in segments:
        window = f"{format_clock(seg['start'])}-{format_clock(seg['end'])}"
        moods = ",".join(seg.get("mood", [])[:3])
        lines.append(
            f"  {seg['id']:<10}{seg['type']:<8}{seg['bars']:>5}  {window:<20}"
            f"{seg['energy']:>7}  {moods}"
        )
    if slots:
        lines.append("")
        lines.append(f"  {'slot':<12}{'host':<10}{'bars':>5}  {'mode':<13}{'layout':<17}{'state'}")
        for slot in slots:
            lines.append(
                f"  {slot['id']:<12}{slot['host_segment']:<10}{slot['bars']:>5}  "
                f"{slot['audio_mode']:<13}{slot['layout']:<17}{slot['visual_state']}"
            )
    return "\n".join(lines)
