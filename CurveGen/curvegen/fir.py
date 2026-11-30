"""
fir.py -- An arbitrary curve given as frequency / gain points, and the
minimum-phase FIR that realises it in this project's own engine.

The curve
---------
A list of ``[hz, db]`` points, frequencies strictly increasing. Between two
points the gain is interpolated linearly in log-frequency; below the first
point and above the last it is held at the end value. That is how
Equalizer APO's ``GraphicEQ:`` command reads the same list (its
GraphicEQFilter), so one list means the same thing on both paths.

The FIR
-------
``minimum_phase_fir`` designs taps whose magnitude follows the curve, for
the daemon's ``set_fir`` (DSP::EqPipeline's FIR stage, which runs before the
IIR filters). Minimum phase, not linear phase: the delay is as short as
the curve allows instead of half the filter length (16384 taps at 48 kHz
would be 171 ms of latency), and room correction does not need the phase of
the bass to be untouched. Method: real cepstrum of the log magnitude on an
oversampled FFT grid, folded to its causal part (the homomorphic method),
then truncated to ``taps`` with a short raised-cosine fade at the end.

What a finite FIR cannot do: follow detail narrower than about
``sample_rate / taps`` Hz (2.9 Hz at 48 kHz and the default 16384 taps),
which matters only in the low bass. ``fir_response_db`` gives the delivered
response so that can be checked rather than assumed.

Length: the engine takes up to MAX_FIR_TAPS (65536) since its FIR stage is
a partitioned convolver (DSP/PartitionedConvolver.h), whose cost grows with
the taps actually sent and whose latency does not grow at all. The design
default is DEFAULT_FIR_TAPS: 16384 resolves room modes (a Q of 5 at 30 Hz is
6 Hz wide) and keeps a preset near 270 KB of JSON.

The taps are designed for one sample rate, so a preset carries that rate
and ``eq-curvegen send`` refuses a daemon running at another. Taps do not
know their rate: when the PipeWire graph changes rate later, the backend
replays the same taps after its re-Prepare (EqPipeline::Prepare drops
them), and the curve's frequencies then scale by new/old rate (+8.8% for
44.1 -> 48 kHz) until the preset is designed and sent again.
"""
from __future__ import annotations

import math
from typing import List, Sequence

import numpy as np

#: Longest FIR the engine takes: EqState::kMaxFirTaps (daemon/eq_state.h),
#: and the same number in four other places (CLAUDE.md lists them).
MAX_FIR_TAPS = 65536
#: Length ``minimum_phase_fir`` designs when not told otherwise.
DEFAULT_FIR_TAPS = 16384
#: Largest |gain| a curve point may have, in dB.
CURVE_LIMIT_DB = 30.0
#: Most points a curve may have (an imported measurement-style file is thinned to this).
MAX_CURVE_POINTS = 2000


def validate_points(points: Sequence[Sequence[float]]) -> List[List[float]]:
    """Check a curve's points; returns them as a list of [hz, db] floats."""
    out: List[List[float]] = []
    if len(points) > MAX_CURVE_POINTS:
        raise ValueError(f"a curve holds at most {MAX_CURVE_POINTS} points, got {len(points)}")
    for p in points:
        if len(p) != 2:
            raise ValueError(f"a curve point is [hz, db], got {p!r}")
        hz, db = float(p[0]), float(p[1])
        if not (math.isfinite(hz) and math.isfinite(db)):
            raise ValueError(f"curve point {p!r} is not finite")
        if hz <= 0:
            raise ValueError(f"curve frequencies must be > 0 Hz, got {hz:g}")
        if abs(db) > CURVE_LIMIT_DB:
            raise ValueError(f"curve gains must be within +/-{CURVE_LIMIT_DB:g} dB, got {db:g}")
        if out and hz <= out[-1][0]:
            raise ValueError(f"curve frequencies must increase: {hz:g} Hz after {out[-1][0]:g} Hz")
        out.append([hz, db])
    return out


def thin_points(points: Sequence[Sequence[float]], limit: int = MAX_CURVE_POINTS) -> List[List[float]]:
    """At most `limit` points, resampled on a log grid over the same span (for imports)."""
    pts = [[float(h), float(d)] for h, d in points]
    if len(pts) <= limit:
        return pts
    hz = np.array([p[0] for p in pts])
    grid = np.logspace(np.log10(hz[0]), np.log10(hz[-1]), limit)
    db = curve_db(pts, grid)
    return [[float(h), float(d)] for h, d in zip(grid, db)]


def curve_db(points: Sequence[Sequence[float]], freqs: Sequence[float]) -> np.ndarray:
    """The curve's gain (dB) at `freqs`: log-f linear interpolation, ends held. 0 if empty."""
    freqs = np.asarray(freqs, dtype=float)
    if len(points) == 0:
        return np.zeros_like(freqs)
    hz = np.array([float(p[0]) for p in points])
    db = np.array([float(p[1]) for p in points])
    if len(hz) == 1:
        return np.full_like(freqs, db[0])
    # np.interp holds the end values outside the range, which is what we want;
    # f = 0 (the DC bin) is mapped below the first point and so takes its gain.
    lf = np.log(np.maximum(freqs, hz[0] * 1e-3))
    return np.interp(lf, np.log(hz), db)


def sum_points(*curves: Sequence[Sequence[float]]) -> List[List[float]]:
    """Several curves added in dB, as one curve.

    Each curve is piecewise linear in log-f with its ends held, so the sum
    is exactly such a curve on the union of their frequencies (thinned to
    MAX_CURVE_POINTS if the union is longer). Empty curves are skipped; no
    curves give []. This is how Equalizer APO adds two ``GraphicEQ:`` lines.
    """
    curves = [validate_points(c) for c in curves if c]
    if not curves:
        return []
    if len(curves) == 1:
        return curves[0]
    hz = np.unique(np.concatenate([np.asarray([p[0] for p in c]) for c in curves]))
    db = sum(curve_db(c, hz) for c in curves)
    pts = [[float(h), float(d)] for h, d in zip(hz, db)]
    return validate_points(thin_points(pts) if len(pts) > MAX_CURVE_POINTS else pts)


def minimum_phase_fir(points: Sequence[Sequence[float]], sample_rate: float,
                      taps: int = DEFAULT_FIR_TAPS, oversample: int = 16) -> np.ndarray:
    """Minimum-phase FIR taps whose magnitude follows the curve at `sample_rate`."""
    if not 16 <= taps <= MAX_FIR_TAPS:
        raise ValueError(f"taps must be between 16 and {MAX_FIR_TAPS}, got {taps}")
    n = 1 << int(math.ceil(math.log2(taps * oversample)))
    bins = np.arange(n // 2 + 1) * (sample_rate / n)
    log_mag = curve_db(validate_points(points), bins) * (math.log(10.0) / 20.0)   # ln |H|
    cep = np.fft.irfft(log_mag, n)            # real cepstrum (even, real)
    fold = np.zeros(n)
    fold[0] = cep[0]
    fold[1:n // 2] = 2.0 * cep[1:n // 2]
    fold[n // 2] = cep[n // 2]
    h = np.fft.irfft(np.exp(np.fft.rfft(fold)), n)[:taps]
    fade = max(16, taps // 16)
    h[-fade:] *= 0.5 * (1.0 + np.cos(np.linspace(0.0, math.pi, fade)))
    return h


def fir_response_db(taps: Sequence[float], freqs: Sequence[float], sample_rate: float) -> np.ndarray:
    """Magnitude (dB) of FIR `taps` at `freqs`."""
    taps = np.asarray(taps, dtype=float)
    freqs = np.asarray(freqs, dtype=float)
    k = np.arange(len(taps))
    # The DFT at arbitrary frequencies, a block of them at a time: one
    # freqs x taps matrix at 65536 taps and 2000 points would be 2 GB.
    step = max(1, (1 << 22) // max(1, len(taps)))
    h = np.empty(len(freqs), dtype=complex)
    for i in range(0, len(freqs), step):
        f = freqs[i:i + step] / sample_rate
        h[i:i + step] = np.exp(-2j * np.pi * np.outer(f, k)) @ taps
    return 20 * np.log10(np.maximum(np.abs(h), 1e-12))
