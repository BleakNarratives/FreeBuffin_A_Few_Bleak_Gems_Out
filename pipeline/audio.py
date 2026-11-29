"""Audio decode + energy/tempo analysis.

One job: turn an audio file into facts the rest of the pipeline can trust —
duration, an RMS energy curve, tempo, and a bar grid.

Decoders are tried in order, whichever is installed:
    1. miniaudio  (pip install miniaudio)  -- in-process mp3/wav/flac/ogg
    2. ffmpeg     (ffmpeg CLI on PATH)     -- anything ffmpeg reads
numpy is required (all of the maths below is vectorised).

Swap this file out for a version that uses librosa/aubio/essentia and every
other stage keeps working, as long as `analyze()` keeps returning `Analysis`.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field

TARGET_SR = 22050
FRAME = 2048
HOP = 512


class AudioError(RuntimeError):
    """Raised when a file cannot be decoded or is too short to analyse."""


def _numpy():
    try:
        import numpy as np
    except ImportError as exc:  # pragma: no cover - environment problem
        raise AudioError(
            "numpy is required for audio analysis: pip install -r requirements.txt"
        ) from exc
    return np


# --------------------------------------------------------------------------- #
# decoding
# --------------------------------------------------------------------------- #
def load_mono(path: str, sr: int = TARGET_SR):
    """Decode `path` to mono float32 at `sr`. Returns (samples, sr, backend)."""
    np = _numpy()

    try:
        import miniaudio
    except ImportError:
        miniaudio = None

    if miniaudio is not None:
        try:
            dec = miniaudio.decode_file(
                path,
                output_format=miniaudio.SampleFormat.SIGNED16,
                nchannels=1,
                sample_rate=sr,
            )
            samples = np.frombuffer(dec.samples, dtype=np.int16).astype(np.float32) / 32768.0
            if samples.size:
                return samples, int(dec.sample_rate), "miniaudio"
        except Exception:
            pass  # fall through to ffmpeg

    try:
        proc = subprocess.run(
            [
                "ffmpeg", "-v", "error", "-nostdin", "-i", path,
                "-ac", "1", "-ar", str(sr), "-f", "f32le", "-",
            ],
            capture_output=True,
            check=True,
        )
        samples = np.frombuffer(proc.stdout, dtype="<f4").astype(np.float32)
        if samples.size:
            return samples, sr, "ffmpeg"
    except (OSError, subprocess.CalledProcessError):
        pass

    raise AudioError(
        f"could not decode {path!r}. Install one decoder:\n"
        "    pip install miniaudio      (no system packages needed)\n"
        "    or install ffmpeg and put it on PATH"
    )


def load_stereo(path: str, sr: int = 44100):
    """Decode `path` to a (2, n) float32 array at `sr`.

    Separation needs the stereo field: a centre voice and a panned instrument
    look identical in mono. Keeping this separate from `load_mono` is the
    point — analysis throws the field away on purpose, separation cannot.
    """
    np = _numpy()

    try:
        import miniaudio
    except ImportError:
        miniaudio = None

    if miniaudio is not None:
        try:
            dec = miniaudio.decode_file(
                path,
                output_format=miniaudio.SampleFormat.SIGNED16,
                nchannels=2,
                sample_rate=sr,
            )
            flat = np.frombuffer(dec.samples, dtype=np.int16).astype(np.float32) / 32768.0
            if flat.size >= 2:
                return flat[: flat.size - flat.size % 2].reshape(-1, 2).T.copy(), int(dec.sample_rate), "miniaudio"
        except Exception:
            pass  # fall through to ffmpeg

    try:
        proc = subprocess.run(
            [
                "ffmpeg", "-v", "error", "-nostdin", "-i", path,
                "-ac", "2", "-ar", str(sr), "-f", "f32le", "-",
            ],
            capture_output=True,
            check=True,
        )
        flat = np.frombuffer(proc.stdout, dtype="<f4").astype(np.float32)
        if flat.size >= 2:
            return flat[: flat.size - flat.size % 2].reshape(-1, 2).T.copy(), sr, "ffmpeg"
    except (OSError, subprocess.CalledProcessError):
        pass

    raise AudioError(
        f"could not decode {path!r} as stereo. Install one decoder:\n"
        "    pip install miniaudio      (no system packages needed)\n"
        "    or install ffmpeg and put it on PATH"
    )


# --------------------------------------------------------------------------- #
# analysis
# --------------------------------------------------------------------------- #
def _scale(value: float, lo: float, hi: float) -> float:
    if hi - lo < 1e-6:
        return 50.0
    return max(0.0, min(100.0, (value - lo) / (hi - lo) * 100.0))


@dataclass
class Analysis:
    """Everything the planner and renderer need to know about a track."""

    path: str
    duration_s: float
    sample_rate: int
    backend: str
    fps: float                 # analysis frames per second (hop rate)
    energy_lo_db: float        # 5th percentile of RMS, mapped to energy 0
    energy_hi_db: float        # 99th percentile of RMS, mapped to energy 100
    bpm: float                 # canonical tempo: the octave we actually cut on
    tempo_confidence: float
    first_downbeat_s: float
    beats_per_bar: int
    bpm_raw: float = 0.0       # what raw autocorrelation reported
    bpm_fold: dict = field(default_factory=dict)
    bpm_candidates: list = field(default_factory=list)
    _db: object = None         # np.ndarray, per-frame RMS in dBFS
    _onset: object = None      # np.ndarray, normalised onset strength

    # --- grid ------------------------------------------------------------- #
    @property
    def beat_s(self) -> float:
        return 60.0 / self.bpm

    @property
    def bar_s(self) -> float:
        return self.beat_s * self.beats_per_bar

    # --- energy queries (0..100) ------------------------------------------ #
    def energy(self, t0: float, t1: float) -> float:
        np = _numpy()
        i0 = max(0, int(t0 * self.fps))
        i1 = min(len(self._db), int(t1 * self.fps) + 1)
        if i1 <= i0:
            i1 = min(len(self._db), i0 + 1)
        if i1 <= i0:
            return 50.0
        return round(_scale(float(self._db[i0:i1].mean()), self.energy_lo_db, self.energy_hi_db), 1)

    def peak_energy(self, t0: float, t1: float) -> float:
        np = _numpy()
        i0 = max(0, int(t0 * self.fps))
        i1 = min(len(self._db), int(t1 * self.fps) + 1)
        if i1 <= i0:
            return self.energy(t0, t1)
        return round(_scale(float(self._db[i0:i1].max()), self.energy_lo_db, self.energy_hi_db), 1)

    def curve(self, step: float = 0.5):
        """Energy sampled on a fixed grid: (times, energies), both plain lists."""
        times, energies = [], []
        t = 0.0
        while t < self.duration_s - 1e-6:
            times.append(round(t, 2))
            energies.append(self.energy(t, t + step))
            t += step
        return times, energies

    def rms_db(self, t0: float, t1: float) -> float:
        np = _numpy()
        i0 = max(0, int(t0 * self.fps))
        i1 = min(len(self._db), int(t1 * self.fps) + 1)
        if i1 <= i0:
            return -60.0
        return round(float(self._db[i0:i1].mean()), 2)


def _onset_envelope(db, np):
    """Positive energy flux, high-passed so sustained loudness does not count."""
    flux = np.diff(db, prepend=db[0])
    flux = np.maximum(flux, 0.0)
    if flux.size > 8:
        window = max(3, int(round(1.0 * 43.0)))  # ~1 s of frames
        base = np.convolve(flux, np.ones(window) / window, mode="same")
        flux = np.maximum(flux - base, 0.0)
    peak = float(flux.max()) if flux.size else 0.0
    return flux / peak if peak > 0 else flux


def estimate_tempo(onset, fps: float, bpm_min: float = 65.0, bpm_max: float = 185.0):
    """Autocorrelation tempo with 2x/3x/4x harmonic reinforcement."""
    np = _numpy()
    x = onset - onset.mean()
    if not np.any(x) or x.size < 64:
        return 90.0, 0.0

    ac = np.correlate(x, x, mode="full")[x.size - 1:]
    ac = ac / (ac[0] if ac[0] else 1.0)

    lag_min = max(1, int(round(fps * 60.0 / bpm_max)))
    lag_max = min(ac.size - 1, int(round(fps * 60.0 / bpm_min)))
    if lag_max <= lag_min:
        return 90.0, 0.0

    lags = np.arange(lag_min, lag_max + 1)
    score = ac[lags].copy()
    for mult, weight in ((2, 0.5), (3, 0.3), (4, 0.2)):
        idx = lags * mult
        valid = idx < ac.size
        score[valid] += weight * ac[idx[valid]]

    best = int(lags[int(np.argmax(score))])
    bpm = 60.0 * fps / best
    while bpm < bpm_min and bpm * 2.0 < bpm_max:
        bpm *= 2.0
    while bpm > bpm_max and bpm / 2.0 >= bpm_min:
        bpm /= 2.0

    # Confidence = how far the winning peak stands above the best of the
    # *unrelated* lags (ignoring the winner's own 2x/3x/4x neighbourhood).
    peak_value = float(score.max())
    keep = np.ones(lags.size, dtype=bool)
    for mult in (1, 2, 3, 4):
        centre = best * mult
        keep &= ~((lags > centre * 0.93) & (lags < centre * 1.07))
    rest = score[keep]
    if rest.size < 4 or peak_value <= 0:
        confidence = 0.0
    else:
        background = float(np.percentile(rest, 95))
        confidence = float(np.clip((peak_value - background) / abs(peak_value), 0.0, 1.0))

    return round(bpm, 2), round(confidence, 3)


def fold_tempo(raw_bpm: float, bpm_range=(85.0, 150.0)):
    """Canonicalise the tempo octave — a stated policy, not a measurement.

    A single-track autocorrelation cannot tell 92 from 184 or 66 from 132: the
    pulse is the same, only the subdivision differs. An earlier version of this
    module tried to settle it from onset density on the beat grid; that scored
    0.29-0.48 for *every* octave of *every* track, i.e. noise, so it was thrown
    away rather than dressed up as evidence.

    What happens instead is deterministic and visible:

        fold `raw_bpm` into `bpm_range` with the smallest doubling/halving that
        lands inside it, and record the factor in `timeline.json["tempo"]["fold"]`.

    85-150 BPM keeps a whole catalogue cut-compatible (bar lengths in one
    family, sections comparable track to track). The fold never moves the
    pulse, only which pulse counts as the beat, so cuts still land on onsets.

    `--bpm` bypasses all of this and is always authoritative.
    """
    lo, hi = bpm_range
    chosen = None
    for mult in (1.0, 2.0, 0.5, 4.0, 0.25, 8.0, 0.125):
        candidate = raw_bpm * mult
        if lo <= candidate <= hi:
            chosen = candidate
            break
    if chosen is None:
        midpoint = (lo + hi) / 2.0
        chosen = min(
            (raw_bpm * mult for mult in (0.25, 0.5, 1.0, 2.0, 4.0, 8.0)),
            key=lambda value: abs(value - midpoint),
        )

    factor = chosen / raw_bpm if raw_bpm else 1.0
    fold = {
        "applied": abs(factor - 1.0) > 1e-6,
        "factor": round(factor, 4),
        "from": round(raw_bpm, 2),
        "range": [lo, hi],
    }
    return round(chosen, 2), fold


def find_bar_phase(onset, fps: float, bpm: float, beats_per_bar: int):
    """Return (first downbeat in seconds, phase strength) for a constant grid."""
    np = _numpy()
    period = fps * 60.0 / bpm
    if period < 2 or onset.size < 8:
        return 0.0, 0.0

    xs = np.arange(onset.size)
    best_off, best_beat = 0.0, -1.0
    for off in np.arange(0.0, period, 0.25):
        idx = np.arange(off, onset.size - 1, period)
        if idx.size == 0:
            continue
        strength = float(np.interp(idx, xs, onset).mean())
        if strength > best_beat:
            best_beat, best_off = strength, float(off)

    bar = period * beats_per_bar
    best_beat_of_bar, best_bar = 0, -1.0
    for k in range(beats_per_bar):
        idx = np.arange(best_off + k * period, onset.size - 1, bar)
        if idx.size == 0:
            continue
        strength = float(np.interp(idx, xs, onset).mean())
        if strength > best_bar:
            best_bar, best_beat_of_bar = strength, k

    first = (best_off + best_beat_of_bar * period) / fps
    return round(first, 3), round(best_beat, 4)


def analyze(path: str, sr: int = TARGET_SR, beats_per_bar: int = 4,
            bpm_override: float | None = None,
            bpm_range=(85.0, 150.0)) -> Analysis:
    """Decode + measure a track. Deterministic: same file -> same numbers."""
    np = _numpy()
    samples, sr, backend = load_mono(path, sr)
    duration = len(samples) / float(sr)
    if duration < 1.0:
        raise AudioError(f"{path!r} is only {duration:.2f}s long; need at least 1s")

    if samples.size < FRAME:
        samples = np.pad(samples, (0, FRAME - samples.size))

    view = np.lib.stride_tricks.sliding_window_view(samples, FRAME)[::HOP]
    power = np.einsum("ij,ij->i", view, view, dtype=np.float64) / FRAME
    db = 20.0 * np.log10(np.sqrt(power) + 1e-9)

    fps = sr / float(HOP)
    lo = float(np.percentile(db, 5))
    hi = float(np.percentile(db, 99))
    if hi - lo < 1.0:
        lo, hi = lo - 1.0, hi + 6.0

    onset = _onset_envelope(db, np)
    if bpm_override:
        bpm_raw, confidence = float(bpm_override), 1.0
        bpm = bpm_raw
        candidates = []
        fold = {"applied": False, "factor": 1.0, "from": round(bpm_raw, 2),
                "range": [bpm_range[0], bpm_range[1]]}
    else:
        bpm_raw, confidence = estimate_tempo(onset, fps)
        bpm, fold = fold_tempo(bpm_raw, bpm_range)
        candidates = sorted({round(bpm_raw * mult, 2)
                             for mult in (0.25, 0.5, 1.0, 2.0, 4.0)
                             if 50.0 <= bpm_raw * mult <= 200.0})

    first_downbeat, _strength = find_bar_phase(onset, fps, bpm, beats_per_bar)

    return Analysis(
        path=path,
        duration_s=round(duration, 3),
        sample_rate=int(sr),
        backend=backend,
        fps=fps,
        energy_lo_db=round(lo, 2),
        energy_hi_db=round(hi, 2),
        bpm=bpm,
        tempo_confidence=confidence,
        first_downbeat_s=first_downbeat,
        beats_per_bar=beats_per_bar,
        bpm_raw=bpm_raw,
        bpm_fold=fold,
        bpm_candidates=candidates,
        _db=db,
        _onset=onset,
    )
