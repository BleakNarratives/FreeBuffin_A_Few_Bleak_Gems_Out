#!/usr/bin/env python3
"""Increment 1 — Timeline & Beat/Cue Planner.

Reads one audio track (and optionally a lyrics/cues file) and writes an
editable `timeline.json`: bar-quantised sections, measured energy, visual mood
tags, and explicit call-and-response `splice_slots` where your live takes go.

It plans. It does not render, download, or touch the audio. Re-running is
cheap and idempotent: same track + same flags -> byte-identical JSON.

Examples
--------
    # plan the start-here track
    python3 timeline_planner.py START_HERE_uproot_bootstrap_handshake.mp3 \\
        --title "Uproot Bootstrap Handshake" --artist Damian

    # plan with your own lyric timings
    python3 timeline_planner.py track.mp3 --cues cues/track.cues.json

    # fixed tempo (bar grid straight from the DAW)
    python3 timeline_planner.py track.mp3 --bpm 87.5 --out manifests/track_b.json

    # check a hand-edited timeline before rendering
    python3 timeline_planner.py --validate manifests/timeline.json
"""

from __future__ import annotations

import argparse
import os
import sys

from pipeline import audio, cues, timeline

LOG = "[plan]"


def log(message: str, quiet: bool = False) -> None:
    if not quiet:
        print(f"{LOG} {message}", flush=True)


def fail(message: str, code: int = 2) -> int:
    print(f"{LOG} error: {message}", file=sys.stderr, flush=True)
    return code


def find_cues(audio_path: str):
    """Look for a sibling cue file. No hidden state: found paths get printed."""
    stem = os.path.splitext(os.path.basename(audio_path))[0]
    candidates = [
        f"{stem}.cues.json",
        f"{stem}.cues.txt",
        f"{stem}.lrc",
        os.path.join("cues", f"{stem}.cues.json"),
        os.path.join("cues", f"{stem}.cues.txt"),
        os.path.join("cues", f"{stem}.lrc"),
    ]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return None


def cmd_validate(path: str) -> int:
    if not os.path.isfile(path):
        return fail(f"no such timeline: {path}")

    doc = timeline.read(path)
    errors, warnings = timeline.validate(doc)

    segments = doc.get("segments") or []
    slots = doc.get("splice_slots") or []
    print(f"{LOG} validate {path}")
    print(f"{LOG} {len(segments)} segments, {len(slots)} splice slots, "
          f"duration {timeline.format_clock(doc.get('project', {}).get('duration_s', 0))}")

    for warning in warnings:
        print(f"{LOG} warning: {warning}")
    for error in errors:
        print(f"{LOG} ERROR: {error}")

    if errors:
        print(f"{LOG} invalid: {len(errors)} error(s), {len(warnings)} warning(s)")
        return 1
    print(f"{LOG} ok: 0 errors, {len(warnings)} warning(s)")
    return 0


def cmd_plan(args) -> int:
    audio_path = args.audio
    if not os.path.isfile(audio_path):
        return fail(f"no such audio file: {audio_path}")

    cue_path = args.cues or find_cues(audio_path)
    cue_doc = None
    if cue_path:
        if not os.path.isfile(cue_path):
            return fail(f"no such cues file: {cue_path}")
        cue_doc = cues.load(cue_path)
        kind = "timed" if cue_doc.get("timed") else "untimed (distributed by section)"
        log(f"cues   {cue_path}  {len(cue_doc['lines'])} lines, {kind}", args.quiet)
    else:
        log("cues   none (no --cues and no sibling cue file found)", args.quiet)

    opts = timeline.PlannerOptions(
        beats_per_bar=args.beats_per_bar,
        bpm_range=args.bpm_range,
        min_section_bars=args.min_section_bars,
        max_section_bars=args.max_section_bars,
        splices=not args.no_splice,
        splice_bars=args.splice_bars,
        splice_on=tuple(args.splice_on),
        energy_step_s=args.energy_step,
    )

    log(f"decode {audio_path}", args.quiet)
    try:
        analysis = audio.analyze(
            audio_path,
            beats_per_bar=args.beats_per_bar,
            bpm_override=args.bpm,
            bpm_range=opts.bpm_range,
        )
    except audio.AudioError as exc:
        return fail(str(exc))

    log(
        f"audio  {analysis.backend}  {timeline.format_clock(analysis.duration_s)}  "
        f"{analysis.sample_rate} Hz  dur {analysis.duration_s}s",
        args.quiet,
    )
    log(
        f"tempo  {analysis.bpm} BPM (confidence {analysis.tempo_confidence})  "
        f"{analysis.beats_per_bar}/4  bar {analysis.bar_s:.3f}s  "
        f"first downbeat {analysis.first_downbeat_s}s",
        args.quiet,
    )
    if analysis.tempo_confidence < 0.25 and not args.bpm:
        log("warn   low tempo confidence — pass --bpm to lock the grid if it looks off", args.quiet)
    fold = analysis.bpm_fold or {}
    if fold.get("applied"):
        window = fold.get("range") or [0, 0]
        log(
            f"octave folded x{fold['factor']:g}  raw {fold['from']:g} -> {analysis.bpm:g} BPM"
            f"  (window {window[0]:g}-{window[1]:g}; --bpm overrides)",
            args.quiet,
        )
    if analysis.bpm_candidates:
        log("family " + "  ".join(f"{c:g}" for c in analysis.bpm_candidates), args.quiet)

    doc = timeline.build_document(
        analysis,
        audio_path,
        opts,
        cues=cue_doc,
        cues_path=cue_path,
        title=args.title,
        artist=args.artist,
        bpm_override=args.bpm,
    )
    timeline.write(doc, args.out)

    errors, warnings = timeline.validate(doc)
    size_kb = os.path.getsize(args.out) / 1024.0
    log(f"sections {len(doc['segments'])}  splice slots {len(doc['splice_slots'])}", args.quiet)
    for warning in warnings:
        log(f"warn   {warning}", args.quiet)
    for error in errors:
        log(f"ERROR  {error}", args.quiet)

    print()
    print(timeline.summary(doc))
    print()
    log(f"wrote  {args.out}  ({size_kb:.1f} KB)", args.quiet)
    log("next   edit any field by hand, then: python3 timeline_planner.py --validate " + args.out, args.quiet)

    return 1 if errors else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="timeline_planner.py",
        description="Increment 1: plan an editable timeline.json from an audio track.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("Examples\n--------\n", 1)[-1],
    )
    parser.add_argument("audio", nargs="?", help="input track (MP3/WAV/anything ffmpeg reads)")
    parser.add_argument("--out", default=os.path.join("manifests", "timeline.json"),
                        help="output path (default: manifests/timeline.json)")
    parser.add_argument("--cues", help="lyrics/cues file: .json, .lrc or .txt")
    parser.add_argument("--title", help="project title (default: audio filename)")
    parser.add_argument("--artist", default="", help="artist name")

    tempo = parser.add_argument_group("tempo")
    tempo.add_argument("--bpm", type=float, help="override detected BPM (also skips octave folding)")
    tempo.add_argument("--bpm-range", default="85:150",
                       help="octave preference window LO:HI (default 85:150)")
    tempo.add_argument("--beats-per-bar", type=int, default=4, help="default 4")
    tempo.add_argument("--energy-step", type=float, default=0.5,
                       help="energy curve resolution in seconds (default 0.5)")

    structure = parser.add_argument_group("structure")
    structure.add_argument("--min-section-bars", type=int, default=2,
                           help="merge shorter runs into neighbours (default 2)")
    structure.add_argument("--max-section-bars", type=int, default=8,
                           help="max bars per segment before auto-splitting (default 8)")

    splices = parser.add_argument_group("call-and-response splices")
    splices.add_argument("--no-splice", action="store_true", help="emit no splice slots")
    splices.add_argument("--splice-bars", type=int, default=2,
                         help="bars per live take (default 2, ~5s at 100 BPM)")
    splices.add_argument("--splice-on", default="verse,hook",
                         help="comma list of section types that get slots (default verse,hook)")

    parser.add_argument("--validate", metavar="TIMELINE",
                        help="validate an existing timeline.json and exit")
    parser.add_argument("--quiet", action="store_true", help="only print the summary table")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    if args.validate:
        return cmd_validate(args.validate)

    if not args.audio:
        print(f"{LOG} error: give an audio file, or --validate PATH", file=sys.stderr)
        return 2

    try:
        low, high = (float(part) for part in args.bpm_range.split(":"))
    except ValueError:
        return fail(f"--bpm-range must look like 85:150, got {args.bpm_range!r}")
    if not 20 <= low < high <= 400:
        return fail(f"--bpm-range out of bounds: {low}-{high}")
    args.bpm_range = (low, high)

    args.splice_on = [t.strip() for t in args.splice_on.split(",") if t.strip()]
    unknown = [t for t in args.splice_on if t not in timeline.SECTION_TYPES]
    if unknown:
        return fail(f"unknown --splice-on type(s): {', '.join(unknown)}")
    if args.splice_bars < 1:
        return fail("--splice-bars must be >= 1")

    return cmd_plan(args)


if __name__ == "__main__":
    sys.exit(main())
