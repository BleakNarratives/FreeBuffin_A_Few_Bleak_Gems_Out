"""Stem separation — vocals out, instrumental out, and back again.

Two backends behind one contract. Both read one audio file and write audio
files; neither knows anything about timelines, clips or video.

    center   numpy only. A mid/side soft mask: content that is identical in
             both channels (the centre voice) is estimated and subtracted,
             everything panned keeps its stereo position. Instant,
             deterministic, runs under Termux on a phone. Scratch-grade on
             dense mixes — expect a vocal ghost in the instrumental and some
             cymbal wash in the acapella.
    demucs   Meta's htdemucs, if `pip install demucs` was run. Slower, needs a
             model download the first time, and is the one for a release.

Output, per track, under `--out`:

    vocals.wav        the extracted centre voice (mono for `center`)
    instrumental.wav  the mix with that voice subtracted, stereo preserved
    stems.json        method, parameters, hashes and peaks — reproducible

Stitching a take back in is increment 3. The planner already reserves its bars
(`splice_slots[]` with `audio_mode`, `duck_db`, `crossfade_ms`); this stage only
makes the bed and the voice you record it against.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import wave

from pipeline import audio

SCHEMA_VERSION = "1.0"
DEFAULT_SR = 44100
WIN = 4096          # ~93 ms at 44.1 kHz: long enough to resolve a voice
HOP = 1024          # 75% overlap, so the mask does not chatter
BLOCK = 128         # frames per FFT batch; keeps peak memory tens of MB


class SeparationError(RuntimeError):
    """Raised when a track cannot be split."""


def _np():
    try:
        import numpy as np
    except ImportError as exc:  # pragma: no cover - environment problem
        raise SeparationError(
            "numpy is required for separation: pip install -r requirements.txt"
        ) from exc
    return np


def sha1_file(path: str) -> str:
    digest = hashlib.sha1()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def slugify(name: str) -> str:
    out = "".join(ch if ch.isalnum() else "-" for ch in name.lower())
    while "--" in out:
        out = out.replace("--", "-")
    return out.strip("-") or "track"


def _window(n: int):
    np = _np()
    return 0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(n) / n)


def _band(freqs, lo: float, hi: float, soft: float = 0.5):
    """Soft band gate: 1 inside [lo, hi], 0 outside, cosine-ish shoulders."""
    np = _np()
    low0 = max(lo * (1.0 - soft), 1.0)
    high0 = hi * (1.0 + soft)
    up = (freqs - low0) / max(lo - low0, 1e-9)
    down = (high0 - freqs) / max(high0 - hi, 1e-9)
    gate = np.clip(up, 0.0, 1.0) * np.clip(down, 0.0, 1.0)
    return gate * gate * (3.0 - 2.0 * gate)


def _centre_voice(left, right, sr: int, strength: float,
                  vocal_lo: float, vocal_hi: float):
    """Estimate the centre-panned voice with a mid/side soft mask.

    For every time-frequency bin, `ratio` is how much of the energy lives in
    the side channel. Dead centre -> 0, hard panned -> 1. The mask keeps the
    middle and rolls off fast; `strength` sets how fast. Band-limiting keeps
    kick and bass out of the estimate so subtracting the voice does not gut
    the low end of the instrumental.
    """
    np = _np()
    win = _window(WIN)
    w2 = win * win

    n_samples = left.size
    # Pad both ends by one window so every real sample is covered by the full
    # set of overlapping windows. Without this, the first and last hop divide
    # by a near-zero window sum and turn noise into spikes.
    pad_l = np.concatenate([np.zeros(WIN), left.astype(np.float64), np.zeros(WIN)])
    pad_r = np.concatenate([np.zeros(WIN), right.astype(np.float64), np.zeros(WIN)])
    n_frames = 1 + max(0, (pad_l.size - WIN) // HOP)
    total = (n_frames - 1) * HOP + WIN

    freqs = np.fft.rfftfreq(WIN, 1.0 / sr)
    band = _band(freqs, vocal_lo, vocal_hi)[None, :]
    gamma = 1.0 + 3.0 * strength

    vocal = np.zeros(total, dtype=np.float64)
    wsum = np.zeros(total, dtype=np.float64)

    for start in range(0, n_frames, BLOCK):
        stop = min(n_frames, start + BLOCK)
        idx = np.arange(WIN)[None, :] + HOP * np.arange(start, stop)[:, None]

        L = np.fft.rfft(pad_l[idx] * win, axis=1)
        R = np.fft.rfft(pad_r[idx] * win, axis=1)
        mid = 0.5 * (L + R)
        side = 0.5 * (L - R)

        mag_mid = np.abs(mid)
        mag_side = np.abs(side)
        ratio = mag_side / (mag_mid + mag_side + 1e-12)
        mask = np.clip(1.0 - 2.0 * ratio, 0.0, 1.0) ** gamma * band

        frames = np.fft.irfft(mid * mask, n=WIN, axis=1) * win
        for k in range(frames.shape[0]):
            at = (start + k) * HOP
            vocal[at:at + WIN] += frames[k]
            wsum[at:at + WIN] += w2

    vocal = vocal / np.maximum(wsum, 1e-9)
    vocal = vocal[WIN:WIN + n_samples]
    if vocal.size < n_samples:  # the last partial hop never got a frame
        vocal = np.pad(vocal, (0, n_samples - vocal.size))
    return vocal.astype(np.float32)


def _measure(x) -> dict:
    np = _np()
    data = x.astype(np.float64)
    peak = float(np.max(np.abs(data))) if data.size else 0.0
    rms = float(np.sqrt(np.mean(data * data))) if data.size else 0.0
    return {
        "peak_dbfs": round(20.0 * float(np.log10(peak + 1e-12)), 2),
        "rms_dbfs": round(20.0 * float(np.log10(rms + 1e-12)), 2),
    }


def _write_wav(path: str, data, sr: int) -> None:
    """Write float samples (channels, n) or (n,) as 16-bit PCM."""
    np = _np()
    array = data if data.ndim == 2 else data[None, :]
    pcm = (np.clip(array.T, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(path, "wb") as handle:
        handle.setnchannels(array.shape[0])
        handle.setsampwidth(2)
        handle.setframerate(sr)
        handle.writeframes(pcm.tobytes())


# --------------------------------------------------------------------------- #
# backends
# --------------------------------------------------------------------------- #
def separate_center(path: str, sr: int = DEFAULT_SR, strength: float = 0.6,
                    vocal_lo: float = 110.0, vocal_hi: float = 12000.0) -> dict:
    np = _np()
    stereo, sr, backend = audio.load_stereo(path, sr)
    left, right = stereo[0], stereo[1]

    vocal = _centre_voice(left, right, sr, strength, vocal_lo, vocal_hi)
    instrumental = np.stack([left - vocal, right - vocal])

    return {
        "vocals": vocal[None, :],
        "instrumental": instrumental,
        "sample_rate": sr,
        "decode_backend": backend,
        "method": {
            "name": "center",
            "strength": round(strength, 3),
            "window": WIN,
            "hop": HOP,
            "vocal_band_hz": [vocal_lo, vocal_hi],
        },
    }


def separate_demucs(path: str, sr: int = DEFAULT_SR, model: str = "htdemucs") -> dict:
    if importlib.util.find_spec("demucs") is None:
        raise SeparationError(
            "demucs is not installed. Either:\n"
            "    pip install demucs        (torch + a model download, slow)\n"
            "    or run without --method demucs for the numpy centre split"
        )

    workdir = tempfile.mkdtemp(prefix="demucs-")
    try:
        # --float32: a hot master can push a stem over full scale, and demucs'
        # 16-bit writer would clip it before we ever see it.
        cmd = [sys.executable, "-m", "demucs", "--two-stems=vocals", "--float32",
               "-n", model, "-o", workdir, path]
        proc = subprocess.run(cmd, capture_output=True)
        if proc.returncode != 0:
            tail = (proc.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-12:]
            raise SeparationError(
                f"demucs failed (exit {proc.returncode}):\n  "
                + ("\n  ".join(tail) or "(no stderr)")
            )
        stem_dir = os.path.join(workdir, model, os.path.splitext(os.path.basename(path))[0])
        vocals_path = os.path.join(stem_dir, "vocals.wav")
        bed_path = os.path.join(stem_dir, "no_vocals.wav")
        if not (os.path.isfile(vocals_path) and os.path.isfile(bed_path)):
            raise SeparationError(f"demucs produced no stems in {stem_dir}")
        vocals, sr, backend = audio.load_stereo(vocals_path, sr)
        bed, _, _ = audio.load_stereo(bed_path, sr)
    finally:
        import shutil
        shutil.rmtree(workdir, ignore_errors=True)

    return {
        "vocals": vocals,
        "instrumental": bed,
        "sample_rate": sr,
        "decode_backend": backend,
        "method": {"name": "demucs", "model": model},
    }


# --------------------------------------------------------------------------- #
# public entry point
# --------------------------------------------------------------------------- #
def split(path: str, out_dir: str | None = None, method: str = "center",
          sr: int = DEFAULT_SR, strength: float = 0.6) -> dict:
    """Split one track and return its `stems.json` document."""
    np = _np()
    if not os.path.isfile(path):
        raise SeparationError(f"no such audio file: {path}")

    out_dir = out_dir or os.path.join("stems", slugify(os.path.splitext(os.path.basename(path))[0]))
    os.makedirs(out_dir, exist_ok=True)

    if method == "center":
        result = separate_center(path, sr=sr, strength=strength)
    elif method == "demucs":
        result = separate_demucs(path, sr=sr)
    else:
        raise SeparationError(f"unknown method {method!r} (use center or demucs)")

    vocals = result["vocals"]
    bed = result["instrumental"]
    sr = result["sample_rate"]

    # A subtracted centre voice is not always in phase, so a stem can peak
    # above full scale. Scale both stems by one gain rather than let the WAV
    # writer clip: the blend relation survives and the gain is recorded.
    peak = float(max(np.max(np.abs(vocals)), np.max(np.abs(bed))))
    gain = 0.999 / peak if peak > 0.999 else 1.0
    if gain != 1.0:
        vocals = vocals * gain
        bed = bed * gain

    vocals_path = os.path.join(out_dir, "vocals.wav")
    bed_path = os.path.join(out_dir, "instrumental.wav")
    _write_wav(vocals_path, vocals, sr)
    _write_wav(bed_path, bed, sr)

    # Blend sanity. A stereo vocal is added channel for channel; a mono centre
    # extraction is added to both channels.
    source, _, _ = audio.load_stereo(path, sr)
    if vocals.shape[0] == bed.shape[0]:
        reconstructed = bed + vocals
    else:
        reconstructed = bed + vocals[0][None, :]
    n = min(reconstructed.shape[1], source.shape[1])
    expected = source[:, :n] * gain
    error = reconstructed[:, :n] - expected if n else np.zeros(1)
    residual = float(np.max(np.abs(error))) if n else 0.0
    rms_error = float(np.sqrt(np.mean(error.astype(np.float64) ** 2))) if n else 0.0
    if n > 1:
        left = reconstructed.mean(axis=0)[:n].astype(np.float64)
        right = expected.mean(axis=0).astype(np.float64)
        denom = float(np.std(left) * np.std(right))
        correlation = float(np.mean((left - left.mean()) * (right - right.mean())) / denom) if denom else 0.0
    else:
        correlation = 0.0

    # `center` is an analytic complement, so it must reconstruct exactly.
    # `demucs` estimates the stems independently: correlated, not exact.
    complementary = method == "center"
    reconstructed_ok = residual <= 2.0 / 32768.0

    manifest = {
        "_readme": (
            "Generated by stem_splitter.py. Derived, not source: stems/ is "
            "gitignored. Re-run the same command to reproduce byte-identical "
            "stems; edit nothing here by hand."
        ),
        "schema_version": SCHEMA_VERSION,
        "source": {
            "path": path.replace(os.sep, "/"),
            "sha1": sha1_file(path),
            "sample_rate": sr,
            "channels": int(source.shape[0]),
            "duration_s": round(source.shape[1] / float(sr), 3),
            "decode_backend": result["decode_backend"],
        },
        "method": result["method"],
        "outputs": {
            "vocals": {"file": "vocals.wav", "sha1": sha1_file(vocals_path), **_measure(vocals)},
            "instrumental": {"file": "instrumental.wav", "sha1": sha1_file(bed_path), **_measure(bed)},
        },
        "blend": {
            "note": (
                "center is an analytic complement: vocals + instrumental must "
                "reconstruct the mix. demucs estimates stems independently, so "
                "it reconstructs approximately; correlation is the useful number."
            ),
            "complementary": complementary,
            "reconstruct_max_abs_error": round(residual, 8),
            "reconstruct_rms_error": round(rms_error, 8),
            "reconstruct_correlation": round(correlation, 6),
            "reconstructed": reconstructed_ok,
            "output_gain_db": round(20.0 * float(np.log10(gain)), 3) if gain != 1.0 else 0.0,
            "suggested_slot_audio_mode": "overlay-duck",
            "suggested_duck_db": -9.0,
            "suggested_crossfade_ms": 120,
        },
    }

    with open(os.path.join(out_dir, "stems.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, ensure_ascii=False)
        handle.write("\n")

    return manifest | {"out_dir": out_dir}
