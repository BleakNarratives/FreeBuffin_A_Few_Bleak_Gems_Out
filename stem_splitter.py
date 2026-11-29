#!/usr/bin/env python3
"""Split a mix into an acapella and an instrumental.

One file in, three files out, no state anywhere else:

    vocals.wav        the centre voice, pulled out so you can hear the pocket
    instrumental.wav  the same mix with that voice subtracted — your bed
    stems.json        method, parameters, hashes, peaks, reconstruct check

Then record over `instrumental.wav`, drop the take in `splices/`, and let the
planner's `splice_slots[]` carry the fade-in/duck/fade-out (increment 3).

Examples
--------
    # numpy-only centre split, instant, works on a phone under Termux
    python3 stem_splitter.py START_HERE_uproot_bootstrap_handshake.mp3

    # push harder: less vocal bleed, more damage to the bed
    python3 stem_splitter.py track.mp3 --strength 0.85

    # release-grade, if demucs is installed (torch + first-run model download)
    python3 stem_splitter.py track.mp3 --method demucs

    # somewhere else
    python3 stem_splitter.py track.mp3 --out /sdcard/Music/stems
"""

from __future__ import annotations

import argparse
import os
import sys

from pipeline import separate, timeline

LOG = "[stems]"


def log(message: str, quiet: bool = False) -> None:
    if not quiet:
        print(f"{LOG} {message}", flush=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stem_splitter.py",
        description="Split one track into vocals.wav + instrumental.wav + stems.json.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("Examples\n--------\n", 1)[-1],
    )
    parser.add_argument("audio", help="input mix (MP3/WAV/anything the decoder reads)")
    parser.add_argument("--out", help="output directory (default: stems/<slug>/)")
    parser.add_argument("--method", choices=("center", "demucs"), default="center",
                        help="center = numpy mid/side mask (default); demucs = htdemucs")
    parser.add_argument("--strength", type=float, default=0.6,
                        help="0-1: how hard the centre mask bites (default 0.6)")
    parser.add_argument("--sr", type=int, default=separate.DEFAULT_SR,
                        help=f"output sample rate (default {separate.DEFAULT_SR})")
    parser.add_argument("--quiet", action="store_true", help="only the summary")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    if not 0.0 <= args.strength <= 1.0:
        print(f"{LOG} error: --strength must be between 0 and 1", file=sys.stderr)
        return 2
    if args.sr < 8000:
        print(f"{LOG} error: --sr must be at least 8000", file=sys.stderr)
        return 2

    log(f"split  {args.audio}  ({args.method})", args.quiet)
    try:
        manifest = separate.split(
            args.audio,
            out_dir=args.out,
            method=args.method,
            sr=args.sr,
            strength=args.strength,
        )
    except separate.SeparationError as exc:
        print(f"{LOG} error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # decoder backends raise their own errors
        print(f"{LOG} error: {exc}", file=sys.stderr)
        return 2

    source = manifest["source"]
    vocals = manifest["outputs"]["vocals"]
    bed = manifest["outputs"]["instrumental"]
    out_dir = manifest["out_dir"]

    log(f"decode {source['decode_backend']}  {timeline.format_clock(source['duration_s'])}  "
        f"{source['sample_rate']} Hz  {source['channels']} ch", args.quiet)
    log(f"vocals {os.path.join(out_dir, vocals['file'])}  peak {vocals['peak_dbfs']} dBFS", args.quiet)
    log(f"bed    {os.path.join(out_dir, bed['file'])}  peak {bed['peak_dbfs']} dBFS", args.quiet)

    blend = manifest["blend"]
    if blend["complementary"]:
        state = "ok" if blend["reconstructed"] else "CHECK"
        log(f"blend  vocals + bed = source  max error {blend['reconstruct_max_abs_error']:g}  {state}",
            args.quiet)
    else:
        log(f"blend  vocals + bed ~ source  rms error {blend['reconstruct_rms_error']:.4f}  "
            f"corr {blend['reconstruct_correlation']:.5f}  (independent estimates)", args.quiet)
    if blend.get("output_gain_db"):
        log(f"gain   {blend['output_gain_db']:+.2f} dB applied to both stems to stop clipping", args.quiet)

    print()
    print(f"{'stem':<14}{'peak':>10}{'rms':>10}  file")
    print("-" * 62)
    print(f"{'vocals':<14}{vocals['peak_dbfs']:>9.1f} {vocals['rms_dbfs']:>9.1f}  {vocals['file']}")
    print(f"{'instrumental':<14}{bed['peak_dbfs']:>9.1f} {bed['rms_dbfs']:>9.1f}  {bed['file']}")
    print()
    log(f"wrote  {os.path.join(out_dir, 'stems.json')}", args.quiet)
    log(f"next   record over {os.path.join(out_dir, bed['file'])}; slots live in manifests/timeline.json", args.quiet)

    if blend["complementary"] and not blend["reconstructed"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
