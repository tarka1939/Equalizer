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

Clock drift
-----------
When the output and the microphone are two devices, they run on two clocks,
and the recording is the played signal stretched by their ratio. A few
hundred ppm is normal: an iBasso DC04U into a laptop's own microphone array
measured -70 ppm (TEST_RESULTS run 16). The sweep hardly notices (a
frequency shift of the same ppm). MLS does: circular correlation assumes each
recorded period is exactly L samples, and at -70 ppm a 65535-sample period
comes back 4.6 samples short, which smears the IR over those samples -- a
low-pass. In that room MLS read 16-23 dB low from 4 to 16 kHz against the
sweep, and H1 noise 6-13 dB (its Welch segments are misaligned the same
way); compensated, MLS agreed with the sweep to 0.47 dB above 100 Hz.
`clock_drift` measures the ratio from the take
itself and `undrift` stretches the recording back, band-limited, before
either method's analysis; tools/capture.py does both and reports the ppm.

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


# -- Clock drift -------------------------------------------------------------

DRIFT_WINDOW = 8192         # samples per window: a longer one is stretched by the
                            # drift itself (4 samples per 16384 at 255 ppm), which
                            # biased the estimate 0.7 ppm; 4096 lost the real room
DRIFT_WINDOWS = 32          # windows across the take, fitted with a line
DRIFT_SEARCH = 4096         # how far a window's lag may stray from the first's
MAX_DRIFT_PPM = 1000.0      # beyond this the estimate is not a clock (refused)
MIN_DRIFT_PPM = 0.05        # below this the recording is left as it is
MAX_JUMP_SAMPLES = 64.0     # a window this far off the (robust) line is a
                            # dropped or repeated buffer (480 samples on the
                            # rig), not drift; an early reflection competing
                            # with the direct sound moves a window 15-20
                            # (TEST_RESULTS run 16, the room5 series)
DRIFT_TRACK = 6             # second pass: each window re-found within this
                            # many samples of the robust line


def _lag_of(window: np.ndarray, recorded: np.ndarray, lo: int, hi: int,
            phat: bool = True, check: bool = True) -> Optional[float]:
    """Sub-sample lag of `window` in `recorded`, searched in [lo, hi). The
    sub-sample part is a parabola through the signed correlation around its
    peak (the magnitude's parabola is biased by a band-limited peak's shape)."""
    lo, hi = max(0, int(lo)), min(int(hi), recorded.size - window.size)
    if hi <= lo:
        return None
    seg = recorded[lo: hi + window.size]
    n = 1
    while n < seg.size + window.size:
        n *= 2
    # PHAT weighting (the cross-spectrum's magnitude divided out): a pink
    # noise window correlates into a peak broad as its bass, which stood only
    # 9x above the median in a real room; whitened, every colour gives a
    # sharp one.
    cross = np.fft.rfft(seg, n) * np.conj(np.fft.rfft(window, n))
    if phat:
        cross /= np.abs(cross) + 1e-12 * np.max(np.abs(cross))
    xc = np.fft.irfft(cross, n)[: hi - lo]
    a = np.abs(xc)
    k = int(np.argmax(a))
    # A real match stands far out of the correlation's own spread.
    if check and a[k] < 8.0 * (np.median(a) + 1e-30):
        return None
    frac = 0.0
    if 0 < k < xc.size - 1:
        y0, y1, y2 = np.sign(xc[k]) * xc[k - 1: k + 2]
        den = y0 - 2 * y1 + y2
        frac = 0.5 * (y0 - y2) / den if den != 0 else 0.0
    return lo + k + frac


def _drift_once(x: np.ndarray, y: np.ndarray, max_lag: Optional[int] = None):
    """clock_drift's fit: (ppm, jump) -- the slope of the lags and the
    largest distance of a window from the fitted line, in samples -- or
    None."""
    w = min(DRIFT_WINDOW, x.size // 8)
    if w < 1024:
        return None
    starts = np.linspace(w, x.size - 2 * w, DRIFT_WINDOWS).astype(int)
    # The bulk delay, from the first window. A window shorter than an MLS
    # period matches every period equally, so it is searched only over lags
    # 0..max_lag (the period: mls_ir already assumes the latency is shorter),
    # where there is exactly one. Both obvious alternatives failed on real
    # takes: the earliest strong match was three periods late on a 12 dB
    # SNR take, and the whole excitation's correlation one period late (the
    # laptop microphone's processing weakens the first period).
    s0 = int(starts[0])
    hi = s0 + (int(max_lag) if max_lag else y.size)
    first = _lag_of(x[s0: s0 + w], y, s0, hi)
    if first is None:
        return None
    lag0 = first - s0
    pos, lags = [], []
    for s0 in starts:
        got = _lag_of(x[s0: s0 + w], y, s0 + lag0 - DRIFT_SEARCH, s0 + lag0 + DRIFT_SEARCH)
        if got is not None:
            pos.append(s0)
            lags.append(got - s0)
    if len(pos) < max(3, DRIFT_WINDOWS // 2):
        return None
    pos, lags = np.asarray(pos, float), np.asarray(lags, float)
    # A robust line first (Theil-Sen: the median of the slopes between every
    # pair of windows). With the laptop in a new place an early reflection
    # about 16 samples behind the direct sound was as strong as it, and the
    # windows' peaks flipped between the two paths; a least-squares line
    # through them read -78 to -83 ppm instead of -70, and the IR came out
    # up to 15 dB wrong at 16 kHz. `jump` is measured from this line, so a
    # dropped buffer (half the windows a whole buffer off) still shows.
    i, j = np.triu_indices(pos.size, 1)
    slope = float(np.median((lags[j] - lags[i]) / (pos[j] - pos[i])))
    icpt = float(np.median(lags - slope * pos))
    jump = float(np.max(np.abs(lags - (icpt + slope * pos))))
    # Then every window again, only within DRIFT_TRACK of that line, so all
    # follow the same path, and the slope from a least-squares fit of those.
    tp, tl = [], []
    for s0 in pos.astype(int):
        mid = int(round(s0 + icpt + slope * s0))
        got = _lag_of(x[s0: s0 + w], y, mid - DRIFT_TRACK, mid + DRIFT_TRACK + 1, check=False)
        if got is not None:
            tp.append(s0)
            tl.append(got - s0)
    if len(tp) < max(3, DRIFT_WINDOWS // 2):
        return slope * 1e6, jump
    return float(np.polyfit(np.asarray(tp, float), np.asarray(tl, float), 1)[0] * 1e6), jump


def timing(reference: np.ndarray, recorded: np.ndarray,
           max_lag: Optional[int] = None) -> Dict:
    """clock_drift plus the check that the recording is continuous.

    Returns {"ppm": float or None, "jump": samples or None}. `jump` is the
    largest distance of a window's lag from the fitted line. A dropped or
    repeated buffer anywhere in the recording or playback shows as a step
    in the lags: 480 samples (one 10 ms buffer) half way through a real MLS
    take (TEST_RESULTS run 16), which the line fit read as +1939 ppm and
    the IR came out 5 dB wrong at 500 Hz. Over MAX_JUMP_SAMPLES the take is
    broken (ppm None): retake it, there is nothing to correct.
    """
    x = np.asarray(reference, dtype=np.float64)
    y = np.asarray(recorded, dtype=np.float64)
    if y.ndim > 1:
        y = y[:, 0]
    got = _drift_once(x, y, max_lag)
    if got is None:
        return {"ppm": None, "jump": None}
    ppm, jump = got
    if jump > MAX_JUMP_SAMPLES or abs(ppm) > MAX_DRIFT_PPM:
        return {"ppm": None, "jump": jump}
    return {"ppm": ppm, "jump": jump}


def clock_drift(reference: np.ndarray, recorded: np.ndarray,
                max_lag: Optional[int] = None) -> Optional[float]:
    """The recording's clock against the player's, in ppm (positive: the
    recording is longer), or None if it cannot be measured.

    DRIFT_WINDOWS windows spread over `reference` (the played excitation,
    from the sample playback started) are found in `recorded`: the first at
    a lag of 0..`max_lag` (give the MLS period; None = anywhere, for a
    signal that does not repeat), each other one only within DRIFT_SEARCH of
    where the first puts it. That restriction is what makes it work for
    MLS, whose periods repeat: another period correlates as well, but lies
    a whole period away. The ppm is the slope of a line fitted through
    the lags. H1 needs the precision: 0.35 ppm off cost it 1.4 dB at 15 kHz
    on a 10 s synthetic take; this is within 0.1 ppm there.
    """
    # One pass, deliberately. Measuring the residual again on the recording
    # undrifted by this estimate looked like a refinement but was not: on a
    # real MLS take the residual swung between -17 and +13 ppm for
    # corrections 3 ppm apart (reflections compete with the direct peak once
    # the lags hardly move), while one pass agreed with the pink noise take
    # to 1 ppm (-70.7 / -69.7, TEST_RESULTS run 16). None also when the
    # recording jumps (see timing).
    return timing(reference, recorded, max_lag)["ppm"]


UNDRIFT_HALF = 64            # windowed-sinc half length, samples
UNDRIFT_BETA = 9.0           # its Kaiser window
UNDRIFT_CHUNK = 32768        # output samples interpolated per block


def undrift(recorded: np.ndarray, ppm: Optional[float]) -> np.ndarray:
    """`recorded` resampled back onto the player's clock: output sample k is
    the recording at time k * (1 + ppm/1e6), interpolated by a Kaiser-windowed
    sinc (128 taps; flat within 0.01 dB to 0.42 fs, where linear or spline
    interpolation would cost several dB near 16 kHz). The ratio is exact. An
    FFT resample (scipy.signal.resample) can only map a whole length to a
    whole length, a ratio step of 1/len -- 2 ppm on a 10 s take at 48 kHz,
    against the 0.35 ppm that already costs H1 1.4 dB at 15 kHz. Unchanged
    when `ppm` is None or below MIN_DRIFT_PPM."""
    y = np.asarray(recorded, dtype=np.float64)
    if y.ndim > 1:
        y = y[:, 0]
    if ppm is None or abs(ppm) < MIN_DRIFT_PPM:
        return y
    r = 1.0 + ppm * 1e-6
    n_out = int(np.floor((y.size - 1) / r)) + 1
    H = UNDRIFT_HALF
    pad = np.concatenate([np.zeros(H), y, np.zeros(H + 1)])
    offs = np.arange(-H + 1, H + 1)
    table = _undrift_table()
    P = table.shape[0] - 1
    out = np.empty(n_out)
    for a in range(0, n_out, UNDRIFT_CHUNK):
        t = np.arange(a, min(n_out, a + UNDRIFT_CHUNK)) * r
        i0 = np.floor(t).astype(np.int64)
        ph = (t - i0) * P
        k = np.minimum(ph.astype(np.int64), P - 1)
        w = (ph - k)[:, None]
        h = table[k] * (1.0 - w) + table[k + 1] * w
        out[a: a + t.size] = np.einsum("ij,ij->i", h, pad[i0[:, None] + offs[None, :] + H])
    return out


_TABLE: Optional[np.ndarray] = None


def _undrift_table(phases: int = 1024) -> np.ndarray:
    """The windowed sinc at `phases` + 1 fractional delays 0..1, each row
    normalised to unity at DC; undrift interpolates linearly between rows
    (the error is below 1e-6 of full scale at 1024 phases)."""
    global _TABLE
    if _TABLE is None:
        H = UNDRIFT_HALF
        offs = np.arange(-H + 1, H + 1)
        d = (np.arange(phases + 1) / phases)[:, None] - offs[None, :]
        win = np.i0(UNDRIFT_BETA * np.sqrt(np.clip(1.0 - (d / H) ** 2, 0.0, None))) / np.i0(UNDRIFT_BETA)
        h = np.sinc(d) * win
        _TABLE = h / h.sum(axis=1, keepdims=True)
    return _TABLE


# -- Levels ------------------------------------------------------------------

def pick_level(kind: str) -> float:
    """Amplitude multiplier that gives `kind` the RMS of a sweep at the same peak.

    Capped at 1: the peak never goes above what the caller asked for, so the
    caller's cap (-3 dBFS in livetest.py) still holds. A sweep has RMS = peak/sqrt(2). MLS has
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
