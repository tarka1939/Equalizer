"""
excitation.py -- Measurement methods other than the log sweep: MLS and
two-channel noise (H1). Each one turns "what was played" and "what the
microphone heard" into an impulse response, the same thing the sweep path
(tools/sweep.py, Farina deconvolution) produces. Everything downstream --
measurement.load_impulse_response, smoothing, the solvers, the plots -- is
therefore method-agnostic.

Why three methods
-----------------
They fail differently, which is the point of comparing them:

  * **Exponential sine sweep (ESS)** -- tools/sweep.py. Best rejection of
    harmonic distortion (the products land *before* the linear IR and are
    cut off) and the best SNR per second. The default.
  * **MLS** (maximum-length sequence) -- `make_mls`, `mls_ir`. A +/-1 binary
    sequence of length 2**order - 1 whose circular autocorrelation is a
    delta, so circular cross-correlation of one steady-state period of the
    recording with the sequence *is* the IR. Fast and exact for a linear,
    time-invariant system, but **distortion turns into spikes spread along
    the whole IR**, not into a separable pre-response, and any clock drift
    between the DAC and the microphone ADC smears it. Its crest factor is 1
    (RMS = peak), 3 dB more energy than a sweep at the same peak, so drive it
    lower (`pick_level`).
  * **Two-channel noise, H1** -- `make_noise`, `h1_ir`. Pink or white noise;
    the transfer function is the cross-spectrum of reference and recording
    divided by the reference's auto-spectrum, H1 = Gxy / Gxx, Welch-averaged.
    Because the *played* signal is the reference, its own spectrum cancels:
    pink noise's -3 dB/octave tilt does not end up in the result (which is
    exactly the defect of the single-channel `measurement.load_wav`, see its
    module docstring). It also yields the **coherence**, a per-frequency
    measure of how much of the recording the system explains: 1 = clean,
    well below 1 = noise, distortion, or a too-short analysis window for the
    room's decay. H1 is biased low by noise on the *output* only, never on
    the reference, which here is the exact digital signal.

Alignment convention
--------------------
Same as the sweep path: ``recorded`` starts at the moment playback started
(or earlier, with silence -- latency is fine). For MLS the latency only has
to be shorter than one period; for H1 the delay is found by cross-correlation
and removed before the spectra are taken, so that Welch segments line up.

Nothing here plays or records audio; that is tools/capture.py's and
tools/livetest.py's job. All of it is tested on synthetic systems in
tests/test_excitation.py.
"""
from __future__ import annotations

from typing import Dict, Optional, Sequence

import numpy as np
from scipy.signal import coherence as _coherence
from scipy.signal import csd, max_len_seq, welch

# Samples kept ahead of the IR peak, as tools/sweep.py does (PRE_PEAK there).
PRE_PEAK = 4096
DEFAULT_IR_LEN = 16384
DEFAULT_MLS_ORDER = 16          # 65535 samples, 1.49 s at 44.1 kHz
NOISE_KINDS = ("pink", "white")
METHODS = ("sweep", "mls", "noise")
H1_MARGIN = 32                  # samples of delay left in, see h1_ir


# -- MLS ---------------------------------------------------------------------

def make_mls(order: int = DEFAULT_MLS_ORDER) -> np.ndarray:
    """A maximum-length sequence of +/-1, length 2**order - 1."""
    if not 4 <= int(order) <= 24:
        raise ValueError(f"MLS order must be 4..24, got {order}")
    bits, _ = max_len_seq(int(order))
    return (1.0 - 2.0 * bits.astype(np.float64))


def mls_ir(recorded: np.ndarray, seq: np.ndarray, periods: int,
           ir_len: int = DEFAULT_IR_LEN):
    """Impulse response from a recording of `seq` played `periods` times.

    Period 0 is discarded: the room has not reached steady state yet, and
    circular correlation is only exact on a periodic input. Periods 1..P-1
    are averaged (coherent averaging: +3 dB SNR per doubling), then
    circularly cross-correlated with the sequence.

    For a +/-1 MLS the circular autocorrelation is L at lag 0 and -1
    elsewhere, so c = (L+1) h - sum(h); summing c over all lags gives
    sum(h), so h = (c + sum(c)) / (L+1) exactly, with no DC error.

    Returns (ir, peak) like tools/sweep.deconvolve: `ir_len` samples starting
    PRE_PEAK before the peak (wrapping circularly), normalised to peak 1, and
    the peak's lag in samples (= the playback-to-recording latency).
    """
    seq = np.asarray(seq, dtype=np.float64)
    L = seq.size
    periods = int(periods)
    if periods < 2:
        raise ValueError("MLS needs at least 2 periods (the first is warm-up)")
    rec = np.asarray(recorded, dtype=np.float64)
    if rec.ndim > 1:
        rec = rec[:, 0]
    need = periods * L
    if rec.size < need:
        rec = np.pad(rec, (0, need - rec.size))
    avg = rec[L:need].reshape(periods - 1, L).mean(axis=0)
    c = np.fft.irfft(np.fft.rfft(avg) * np.conj(np.fft.rfft(seq)), L)
    h = (c + c.sum()) / (L + 1)
    peak = int(np.argmax(np.abs(h)))
    ir_len = min(int(ir_len), L)
    pre = min(PRE_PEAK, ir_len // 2)
    ir = h[(peak - pre + np.arange(ir_len)) % L]
    m = np.max(np.abs(ir))
    return (ir / m if m > 0 else ir), peak


# -- Noise -------------------------------------------------------------------

def make_noise(kind: str, n: int, sr: int, seed: int = 0) -> np.ndarray:
    """White or pink (-3 dB/octave) Gaussian noise, peak-normalised to 1.

    Pink is shaped in the frequency domain (amplitude 1/sqrt(f)) with
    everything below 10 Hz removed, so a speaker is not asked for
    subsonic excursion. The result is deterministic for a given seed, so a
    recording can always be re-analysed against the exact signal played.
    """
    if kind not in NOISE_KINDS:
        raise ValueError(f"noise kind must be one of {NOISE_KINDS}, got {kind!r}")
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(int(n))
    if kind == "pink":
        X = np.fft.rfft(x)
        f = np.fft.rfftfreq(x.size, 1.0 / sr)
        shape = np.zeros_like(f)
        ok = f >= 10.0
        shape[ok] = 1.0 / np.sqrt(f[ok])
        x = np.fft.irfft(X * shape, x.size)
    m = np.max(np.abs(x))
    return x / m if m > 0 else x


def _delay(reference: np.ndarray, recorded: np.ndarray) -> int:
    """Lag (samples) of `recorded` behind `reference`, by FFT cross-correlation."""
    n = 1
    while n < reference.size + recorded.size:
        n *= 2
    xc = np.fft.irfft(np.fft.rfft(recorded, n) * np.conj(np.fft.rfft(reference, n)), n)
    lag = int(np.argmax(np.abs(xc[: recorded.size])))
    return lag


def h1_ir(reference: np.ndarray, recorded: np.ndarray, sr: int,
          nperseg: int = DEFAULT_IR_LEN, ir_len: int = DEFAULT_IR_LEN) -> Dict:
    """Two-channel H1 estimate from the played noise and its recording.

    The bulk delay is removed first (cross-correlation), less H1_MARGIN
    samples. Any delay left in the data is a misalignment *within* each
    Welch segment and biases both H1 and the coherence low, roughly as
    (1 - delay/nperseg)**2: a 1024-sample margin at nperseg 16384 cost 5%
    coherence on a noise-free system. Anything acausal (the IR's onset,
    pre-ringing) wraps to the end of the circular IR, from where the
    PRE_PEAK lead below brings it back. `nperseg` sets
    the frequency resolution (sr/nperseg) and the longest IR the estimate can
    represent: segments shorter than the room's decay bias H1 low and pull
    coherence down -- which the returned coherence then shows.

    Returns a dict:
      ir         -- `ir_len` samples, PRE_PEAK-style lead, peak 1
      freqs      -- Welch frequency axis, Hz
      h_db       -- |H1| in dB (absolute: the system's gain, not normalised)
      coherence  -- magnitude-squared coherence, 0..1, same axis
      delay      -- bulk delay removed, samples
    """
    x = np.asarray(reference, dtype=np.float64)
    y = np.asarray(recorded, dtype=np.float64)
    if y.ndim > 1:
        y = y[:, 0]
    lag = _delay(x, y)
    shift = max(0, lag - H1_MARGIN)
    y = y[shift: shift + x.size]
    if y.size < x.size:
        y = np.pad(y, (0, x.size - y.size))
    nperseg = int(min(nperseg, x.size))
    kw = dict(fs=sr, nperseg=nperseg, noverlap=nperseg // 2, window="hann")
    f, pxy = csd(x, y, **kw)
    _, pxx = welch(x, **kw)
    _, coh = _coherence(x, y, **kw)
    H = pxy / np.maximum(pxx, 1e-30)
    h = np.fft.irfft(H, nperseg)
    peak = int(np.argmax(np.abs(h)))
    ir_len = min(int(ir_len), nperseg)
    pre = min(PRE_PEAK, ir_len // 2)
    ir = h[(peak - pre + np.arange(ir_len)) % nperseg]
    m = np.max(np.abs(ir))
    return {
        "ir": ir / m if m > 0 else ir,
        "freqs": f,
        "h_db": 20.0 * np.log10(np.maximum(np.abs(H), 1e-12)),
        "coherence": coh,
        "delay": int(shift),
    }


# -- Levels ------------------------------------------------------------------

def pick_level(kind: str) -> float:
    """Amplitude multiplier that gives `kind` the RMS of a sweep at the same peak.

    Capped at 1: the peak never goes above what the caller asked for, so the
    caller's -6 dBFS cap still holds. A sweep has RMS = peak/sqrt(2). MLS has
    RMS = peak, so it is scaled by 1/sqrt(2) (-3 dB). Peak-normalised noise
    has a crest factor of ~4-5, so its RMS is already well below a sweep's
    and it gets 1.0 -- it cannot be made as loud without raising the peak.
    """
    if kind == "sweep":
        return 1.0
    if kind == "mls":
        return float(1.0 / np.sqrt(2.0))
    if kind in NOISE_KINDS or kind == "noise":
        return 1.0
    raise ValueError(f"unknown excitation {kind!r}")


# -- Comparison --------------------------------------------------------------

def compare_responses(irs: Dict[str, np.ndarray], sr: int,
                      reference: Optional[str] = None, fraction: float = 1 / 6,
                      ref_hz: float = 1000.0,
                      grid: Optional[Sequence[float]] = None) -> Dict:
    """Overlay the magnitude responses of several IRs of the same system.

    Each IR goes through the same view as everywhere else
    (measurement.load_impulse_response's centred Hann window + fractional-
    octave smoothing), is referenced to 0 dB at `ref_hz` (the IRs are
    peak-normalised, so absolute level means nothing across methods), and is
    sampled on a log grid. With `reference` set (default: "sweep" if present,
    else the first), each other method's difference from it is returned too.
    """
    from .measurement import smooth_octave, spectrum_of_ir

    if not irs:
        raise ValueError("no impulse responses to compare")
    if grid is None:
        grid = np.logspace(np.log10(20.0), np.log10(min(20000.0, sr / 2 * 0.95)), 400)
    grid = np.asarray(grid, dtype=float)
    curves = {}
    for name, ir in irs.items():
        f, mag = spectrum_of_ir(np.asarray(ir, dtype=float), sr)
        _, sm = smooth_octave(f, mag, fraction)
        sm = sm - float(np.interp(ref_hz, f, sm))
        curves[name] = np.interp(grid, f, sm)
    if reference is None:
        reference = "sweep" if "sweep" in curves else next(iter(curves))
    diffs = {k: v - curves[reference] for k, v in curves.items() if k != reference}
    return {"freqs": grid, "curves": curves, "reference": reference, "diff": diffs}
