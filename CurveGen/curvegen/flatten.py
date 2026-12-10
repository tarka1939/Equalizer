"""
flatten.py — Compute a correction EQ curve that "flattens" a measured
             frequency response.

Algorithm
---------
1. Build the *target* correction curve: invert the measured response,
   reference it to 0 dB at 1 kHz, and optionally blend toward a
   psychoacoustic target (the "Harman" in-room curve: Olive et al. 2013,
   see `_HARMAN_DB`).
2. Solve for the band gains that make the **cascade** of peaking filters
   match that target as closely as possible, subject to |gain| <= max_gain_db
   (`solve_cascade_gains`).
3. Optionally compute a preamp so the cascade's real worst-case boost does
   not clip.

Why step 2 is a solve and not an inversion
------------------------------------------
The obvious implementation -- and what this module did until the cascade
solver landed -- is `gain[i] = -measured(band_hz[i])`: read the measured
response at each band centre and invert it, one band at a time. That is only
correct if the bands are independent, and they are not. They are a *cascade*
of peaking biquads, and at the default Q of 1.0 each is roughly an octave
wide while the centres sit an octave apart, so every band's correction leaks
into its neighbours. The gain a band asks for is not the gain the chain
delivers.

Measured on a real room (see `TEST_RESULTS.md`): a -6.85 dB correction at
62 Hz pulled 125 Hz down an extra 2 dB, so a band that measured +1.40 dB
before correction came out at -3.16 dB after it -- an already-flat band made
worse by its neighbour. Iterating relocated the error rather than removing
it. On the closed-form synthetic room of `TEST_PLAN.md` Phase 2, pointwise
inversion leaves 2.27 dB RMS residual where the solver leaves 0.11 dB.

The fix is to solve for the whole gain vector at once against the cascade's
actual response. See `solve_cascade_gains`.

The auto-preamp calculation was already cascade-aware
(`response.cascade_peak_db`); this brings the gain solver into line with it.
"""
from __future__ import annotations

import math
import warnings

import numpy as np
from scipy.optimize import lsq_linear
from typing import Optional, Sequence, Tuple

from .response import DEFAULT_SAMPLE_RATE, cascade_peak_db, evaluate_eq_response_db

# ── Constants ─────────────────────────────────────────────────────────────────

DEFAULT_BAND_HZ: list[float] = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
MAX_GAIN_DB: float = 12.0    # hard per-band limit
MIN_FREQ_HZ: float = 20.0    # ignore below this (unreliable measurements)

# Solver defaults. GRID_POINTS is the log-spaced frequency grid the cascade is
# fitted on; REFINE_ITERATIONS is the Gauss-Newton refinement count (see
# solve_cascade_gains). Both were chosen empirically: the fit is converged by
# 4 iterations (a 5th changes the result by <0.001 dB) and denser grids do not
# improve it.
GRID_POINTS: int = 256
REFINE_ITERATIONS: int = 4

# Tikhonov damping on the least-squares solve. Irrelevant for the default
# 10 bands, which are well conditioned; it matters for denser band sets, where
# heavily overlapping filters make the basis near-singular and an undamped
# solve can return a pair of huge opposing gains that happen to cancel.
SOLVER_DAMPING: float = 1e-3

# The "Harman" in-room target (deviation from flat in dB, referenced to 1 kHz),
# at 20, 40, 80, 160, 315, 630, 1250, 2500, 5000, 10000, 20000 Hz.
#
# Source. These eleven numbers came into the code labelled "Harman 2018" with
# no reference, and no 2018 Harman publication with them was found. What
# they do match is the "trained listeners" curve of Olive, Welti and
# McMullin, "Listener Preference for In-Room Loudspeaker and Headphone
# Target Responses", AES 135th Convention, 2013, paper 8994: the steady-state
# room curve trained listeners chose with bass and treble controls, as
# reproduced in Toole, Sound Reproduction, 3rd ed., 2018, fig. 12.7 (and
# 12.4f). Neither publishes a table; read off fig. 12.7 at 300 dpi and
# referenced to 1 kHz, that curve is about +4.2, +3.3, +1.8, +0.8, +0.6,
# -0.2, -1.6, -3.0, -4.2 dB from 40 Hz to 10 kHz, within 0.8 dB of the values
# below (`tests/test_target_sources.py` holds them to it). Two points are not
# the figure's: 20 Hz (+3 here; the figure falls to about +1 there, where its
# loudspeaker rolls off) and 20 kHz (-9 here; the figure ends at about -7).
# The "all listeners" curve has more bass (about +6.5 dB at 40 Hz) and less
# treble cut (about -2 dB at 10 kHz); Toole's idealised room curve (fig.
# 12.4d) is a gentle tilt, about -0.5 dB per octave to 10 kHz and steeper
# above. The values are kept as they were; the label is what changed.
_HARMAN_HZ  = np.array([20,  40,  80, 160, 315, 630, 1250, 2500, 5000, 10000, 20000], dtype=float)
_HARMAN_DB  = np.array([3.0, 4.0, 3.5, 2.0, 1.0, 0.5,  0.0, -1.0, -3.0, -5.0,  -9.0])


def harman_target_db(freqs) -> np.ndarray:
    """The Harman target at `freqs`, in dB re 1 kHz: linear in log-frequency
    between the eleven points, held at the end values outside them.

    Log-frequency, like every other curve here (a target file, `fir.curve_db`,
    Equalizer APO's GraphicEQ): the points are an octave apart, and
    interpolating them linearly in Hz bent each segment, most between 10 and
    20 kHz (-6.66 dB instead of -7.0 at 14.1 kHz). Fixed 2026-12-05,
    tests/test_target_sources.py.
    """
    f = np.log10(np.maximum(np.asarray(freqs, dtype=float), 1e-6))
    return np.interp(f, np.log10(_HARMAN_HZ), _HARMAN_DB)


# ── Target curve and cascade solver ───────────────────────────────────────────

# A measured end this far below the mid band (200 Hz - 2 kHz) is the speaker's
# roll-off, and is left alone (see passband). 10 dB rather than the -6 dB of a
# speaker spec, so a room dip near the ends is still corrected.
ROLLOFF_DB: float = 10.0
#: A stretch below the roll-off level shorter than this, with the level back
#: up after it, is a dip and does not end the passband (see passband).
PASSBAND_MIN_RUN_OCT: float = 1 / 3
# Inside a passband edge the correction fades in over this many octaves, so
# the slope of the roll-off itself is not boosted either.
ROLLOFF_TAPER_OCT: float = 1 / 3


def _target_curve(
    at_hz: np.ndarray,
    freqs: np.ndarray,
    magnitude_db: np.ndarray,
    use_harman_target: bool,
    harman_blend: float,
    target=None,
    rolloff_db: Optional[float] = ROLLOFF_DB,
    max_boost_db: Optional[float] = None,
    valid_hz: Optional[Tuple[float, float]] = None,
) -> np.ndarray:
    """
    The correction curve we *want* the EQ to produce, in dB, evaluated at
    `at_hz`. Independent of how many filters exist or what shape they are --
    that is the solver's problem, not this function's.

        target(f) = level(1 kHz) - level(f) + blend * harman(f)

    Referencing to 1 kHz is a convention, not a measurement: `measurement.py`
    reports an uncalibrated scale (Welch PSD units or raw FFT magnitude, not
    dBFS or SPL), so "0 dB" is only meaningful relative to some chosen anchor.
    1 kHz is the standard one. The cost is that a defect located exactly at
    1 kHz is invisible by construction -- see ARCHITECTURE.md section 7.4 and
    `test_boost_at_reference_frequency_is_self_cancelling`.

    The Harman term folds out of the original blend algebra exactly:
    `(1-b)*(-m + r) + b*(-m + r + h)` == `-m + r + b*h`.

    `target` is a `target.TargetCurve` (your own target or house curve): the
    response wanted after correction, used in place of flat as
    `+ T(f) - T(1 kHz)`. It and the Harman blend are alternatives; asking for
    both raises ValueError rather than guessing how to combine them.

    Past the speaker's own passband (`passband`, `rolloff_db` below the mid
    band; None or 0 = the whole range) the wanted correction fades to 0, and
    no point asks for more than `max_boost_db` of boost. `valid_hz` (from
    the noise recorded before the measurement, measurement.snr_range) narrows
    that range further: outside it the speaker was not heard above the room.
    """
    if target is None:
        log_freqs = np.log10(np.maximum(freqs, 1e-6))
        ref_1khz_db = np.interp(np.log10(1000.0), log_freqs, magnitude_db)
        want = ref_1khz_db - np.interp(np.log10(at_hz), log_freqs, magnitude_db)
        if use_harman_target:
            blend = float(np.clip(harman_blend, 0.0, 1.0))
            want = want + blend * harman_target_db(at_hz)
    else:
        if use_harman_target:
            raise ValueError("choose either a target curve or the Harman target, not both")
        from .target import correction_target_db
        want = correction_target_db(at_hz, freqs, magnitude_db, target)

    # Only correct what the speaker plays. Its natural roll-off at either end
    # is not a dip to fill: a live run asked for +33 dB at 20 Hz and +60 dB at
    # 20 kHz, the parametric solver stacked +12 dB bells there, and the
    # auto-preamp came out at -56 dB -- a muted speaker.
    if rolloff_db or valid_hz:
        want = want * passband_weight(at_hz, freqs, magnitude_db, rolloff_db, valid_hz)
    # And never ask the EQ for more boost than one filter may give: stacked
    # bells add up, and the preamp has to pay for their sum.
    if max_boost_db is not None:
        want = np.minimum(want, float(max_boost_db))
    return want


def passband(freqs: np.ndarray, magnitude_db: np.ndarray,
             rolloff_db: Optional[float] = ROLLOFF_DB,
             valid_hz: Optional[Tuple[float, float]] = None) -> Tuple[float, float]:
    """(low, high) edges of what the measured speaker plays, found by walking
    outward from the mid band (200 Hz - 2 kHz, whose median is the reference)
    until the 1/3-octave level first falls `rolloff_db` below it. Whatever
    comes back up beyond that point is not the speaker: on a live run
    (2026-11-30) the noise floor rose again to -7.5 dB at 25 Hz, below a
    speaker that ends at 45 Hz, and taking the *lowest* frequency within
    `rolloff_db` put the edge at 3 Hz, so the auto-EQ boosted the roll-off by
    12 dB. A dip inside the mid band never ends the passband.

    Nor does a narrow dip outside it: the level must stay `rolloff_db` down
    for more than PASSBAND_MIN_RUN_OCT (or to the end of the data) to end
    the passband. On a 1/24-octave response (the inverse fit's) a narrow
    4-5 kHz dip reached 10 dB below the mid band and ended the passband at
    3.8 kHz, so nothing above 4.5 kHz was corrected, while the same take at
    1/12 octave gave 16 kHz (TEST_RESULTS run 16, room5). Smoothing the
    level to 1/3 octave instead blurred a real roll-off in the last third of
    an octave before the data ends.

    `valid_hz` is where the measurement is above the background noise
    (measurement.snr_range, from the silence recorded before the take); the
    passband never reaches past it. `rolloff_db` None or 0 turns the level
    rule off, leaving only `valid_hz` (or the whole range)."""
    lo, hi = _level_passband(freqs, magnitude_db, rolloff_db)
    if valid_hz:
        v_lo, v_hi = float(valid_hz[0]), float(valid_hz[1])
        if v_lo < hi and v_hi > lo:          # disjoint: the noise data is wrong; ignore it
            lo, hi = max(lo, v_lo), min(hi, v_hi)
    return lo, hi


def _level_passband(freqs, magnitude_db, rolloff_db) -> Tuple[float, float]:
    f = np.asarray(freqs, dtype=float)
    m = np.asarray(magnitude_db, dtype=float)
    ok = f > 0
    f, m = f[ok], m[ok]
    if f.size < 2:
        return (float(f.min()) if f.size else 0.0, float(f.max()) if f.size else 0.0)
    grid = np.geomspace(max(f.min(), 1.0), f.max(), int(np.log2(f.max() / max(f.min(), 1.0)) * 12) + 2)
    lvl = np.interp(np.log10(grid), np.log10(f), m)
    lvl = np.convolve(np.pad(lvl, 2, mode="edge"), np.ones(5) / 5, mode="valid")  # ~1/3 octave
    if not rolloff_db:
        return float(grid[0]), float(grid[-1])
    mid = (grid >= 200) & (grid <= 2000)
    ref = float(np.median(lvl[mid])) if np.any(mid) else float(np.median(lvl))
    ok_lvl = lvl >= ref - float(rolloff_db)
    mid_idx = np.nonzero(mid)[0]
    if mid_idx.size == 0:
        inside = np.nonzero(ok_lvl)[0]
        if inside.size == 0:
            return float(grid[0]), float(grid[-1])
        return float(grid[inside[0]]), float(grid[inside[-1]])
    lo_i, hi_i = int(mid_idx[0]), int(mid_idx[-1])
    steps = np.log2(grid[-1] / grid[0]) / max(grid.size - 1, 1)     # octaves per grid step
    run = max(1, int(round(PASSBAND_MIN_RUN_OCT / steps)))

    def walk(i, d):
        while 0 <= i + d < grid.size:
            if ok_lvl[i + d]:
                i += d
                continue
            # below: a dip if the level is back up within `run` steps
            j = i + d
            for _ in range(run):
                j += d
                if not 0 <= j < grid.size:
                    return i                        # down to the end: a roll-off
                if ok_lvl[j]:
                    break
            else:
                return i                            # down for longer: a roll-off
            i = j
        return i
    return float(grid[walk(lo_i, -1)]), float(grid[walk(hi_i, 1)])


def passband_fit(at_hz: np.ndarray, freqs: np.ndarray, magnitude_db: np.ndarray,
                 want_db: np.ndarray, rolloff_db: Optional[float] = ROLLOFF_DB,
                 valid_hz: Optional[Tuple[float, float]] = None):
    """(target, weight) for a solver that takes weights (the auto-EQ):
    `want_db` inside `passband`, 0 dB outside it, and a weight that is 0 at
    each edge and 1 from ROLLOFF_TAPER_OCT away on either side. The fit holds
    the EQ flat well outside the speaker's range and matches the target well
    inside it, and does not care how it gets from one to the other. Fading
    the target itself to 0 (passband_weight) leaves a cliff to chase: live
    run 14 had +5.6 dB wanted at 15 kHz and 0 at 18 kHz, and the solver spent
    a +9.5 / -8.3 dB pair on it (F23)."""
    lo, hi = passband(freqs, magnitude_db, rolloff_db, valid_hz)
    at = np.maximum(np.asarray(at_hz, dtype=float), 1e-6)
    inside = (at >= lo) & (at <= hi)
    target = np.where(inside, np.asarray(want_db, dtype=float), 0.0)
    # Only a real roll-off gets a don't-care zone: an edge that is just the
    # end of the data (or of the audible range) is not one.
    f = np.asarray(freqs, dtype=float)
    f = f[f > 0]
    far = np.full_like(at, np.inf)
    d_lo = np.abs(np.log2(at / lo)) if lo > max(f.min() * 1.2, 22.0) else far
    d_hi = np.abs(np.log2(at / hi)) if hi < min(f.max() / 1.2, 18500.0) else far
    dist = np.minimum(d_lo, d_hi)
    weight = np.clip(dist / ROLLOFF_TAPER_OCT, 0.0, 1.0)
    return target, weight


def passband_weight(at_hz: np.ndarray, freqs: np.ndarray, magnitude_db: np.ndarray,
                    rolloff_db: Optional[float] = ROLLOFF_DB,
                    valid_hz: Optional[Tuple[float, float]] = None) -> np.ndarray:
    """0 outside `passband`, 1 from ROLLOFF_TAPER_OCT inside each edge on,
    a raised cosine in log-f between."""
    lo, hi = passband(freqs, magnitude_db, rolloff_db, valid_hz)
    at = np.maximum(np.asarray(at_hz, dtype=float), 1e-6)
    margin = np.minimum(np.log2(at / lo), np.log2(hi / at))   # octaves inside
    x = np.clip(margin / ROLLOFF_TAPER_OCT, 0.0, 1.0)
    return 0.5 * (1.0 - np.cos(np.pi * x))


# ── Narrow notches ────────────────────────────────────────────────────────────

#: A narrow notch (find_notches; inverse mode always, parametric mode on
#: request) is left alone: a dip at least NOTCH_DEPTH_DB
#: below the response's NOTCH_BROAD_OCT-octave average and no wider than
#: NOTCH_MAX_WIDTH_OCT is usually a cancellation (a reflection arriving out
#: of phase, a crossover null). Boost does not fill it -- the cancelling path
#: is boosted too -- it only spends headroom, so inside it the fit sees the
#: broad level instead. 0 dB depth = off. Toole (Sound Reproduction, 3rd ed.,
#: 2018, 13.1) adds why it matters beyond headroom: the dip is local to the
#: microphone, so the boost is a resonance heard everywhere else; and he
#: advises against filling modal nulls below the transition frequency too
#: (8.2.9, on equalising a measured room's modes).
NOTCH_DEPTH_DB = 6.0
NOTCH_MAX_WIDTH_OCT = 1.0 / 3.0
NOTCH_BROAD_OCT = 1.0
#: Where a dip is considered to start and end: this far below the broad level.
NOTCH_EDGE_DB = 1.0


def find_notches(freqs: np.ndarray, magnitude_db: np.ndarray, depth_db: float = NOTCH_DEPTH_DB,
                 max_width_oct: float = NOTCH_MAX_WIDTH_OCT, band=None):
    """Narrow deep dips of a response: [(lo_hz, hi_hz, depth_db)], and the
    response with each of them replaced by the broad level.

    The broad level is the response averaged over NOTCH_BROAD_OCT octave. A
    dip is a run of bins more than NOTCH_EDGE_DB below it; it is a notch if
    its deepest point is at least `depth_db` below and it spans at most
    `max_width_oct`. Wider dips are the speaker's or the room's shape and are
    corrected as usual. `depth_db` 0 (or None) finds nothing. Only dips
    wholly inside `band` (lo_hz, hi_hz; default: the whole data, minus its
    ends) count: a roll-off or a dead zone is not a notch.
    """
    f = np.asarray(freqs, dtype=float)
    m = np.asarray(magnitude_db, dtype=float)
    if not depth_db or depth_db <= 0 or f.size < 3:
        return [], m.copy()
    from .measurement import smooth_octave
    _, broad = smooth_octave(f, m, fraction=NOTCH_BROAD_OCT)
    lo_b, hi_b = band if band is not None else (0.0, np.inf)
    below = (m < broad - NOTCH_EDGE_DB) & (f > 0)
    out, filled = [], m.copy()
    edges = np.flatnonzero(np.diff(np.concatenate([[0], below.astype(np.int8), [0]])))
    for a, b in zip(edges[::2], edges[1::2]):           # bins a .. b-1
        if a == 0 or b == f.size:
            continue                                    # runs off the data: an edge, not a dip
        lo, hi = f[a], f[b - 1]
        if lo < lo_b or hi > hi_b:
            continue
        deepest = float(np.max(broad[a:b] - m[a:b]))
        if deepest >= depth_db and math.log2(hi / lo) <= max_width_oct:
            filled[a:b] = broad[a:b]
            out.append((float(lo), float(hi), round(deepest, 2)))
    return out, filled


def solve_cascade_gains(
    target_hz: np.ndarray,
    target_db: np.ndarray,
    band_hz: Sequence[float],
    q: float = 1.0,
    sample_rate: float = DEFAULT_SAMPLE_RATE,
    max_gain_db: float = MAX_GAIN_DB,
    grid_points: int = GRID_POINTS,
    refine_iterations: int = REFINE_ITERATIONS,
    damping: float = SOLVER_DAMPING,
) -> np.ndarray:
    """
    Find the per-band gains whose *cascaded* response best matches `target_db`.

    Solves, over a log-spaced frequency grid,

        minimise || A @ g - target ||^2 + damping * ||g||^2
        subject to |g[j]| <= max_gain_db

    where ``A[i][j]`` is the dB contribution at grid frequency ``i`` of band
    ``j`` driven at unit gain. Cascaded biquads multiply in linear magnitude
    and so add in dB (`evaluate_eq_response_db`), which is what makes the
    problem linear in `g` and lets a bounded least-squares solve it directly.

    **The linearity is not quite exact**, which is why this iterates. A
    peaking filter's *skirt* shape depends mildly on its own gain -- ``A`` is
    the derivative at unit gain, not a gain-independent basis -- so a
    single-shot solve is slightly off. Each iteration evaluates the true
    cascade at the current gains and solves for a correction to the residual,
    i.e. Gauss-Newton with a fixed Jacobian. It converges quickly: on a real
    measurement, iteration 1 leaves 0.615 dB RMS, iteration 2 leaves 0.568,
    iteration 4 leaves 0.564, and further iterations change nothing at three
    decimal places. Notably the converged result is *better* than the exact
    unconstrained solve of the single-shot linear system (0.612 dB), which is
    the clearest evidence the refinement is correcting real nonlinearity
    rather than just polishing round-off.

    Bounds are applied per iteration against the accumulated gain, so the
    result satisfies them exactly rather than being clipped at the end
    (clipping a converged solve would silently discard the fit).

    Returns an array of `len(band_hz)` gains in dB.
    """
    bands = np.asarray(band_hz, dtype=float)
    n = len(bands)
    if n == 0:
        return np.zeros(0)

    max_gain_db = float(abs(max_gain_db))
    if max_gain_db == 0.0:
        # Degenerate but legitimate ("apply no correction"). lsq_linear rejects
        # equal lower/upper bounds, so short-circuit rather than fail.
        return np.zeros(n)

    sr = sample_rate if sample_rate and sample_rate > 0 else DEFAULT_SAMPLE_RATE

    # Fit only where the measurement actually has data. np.interp clamps to the
    # endpoint value outside its range, so a grid extending past the measured
    # band would fit the cascade to a flat extrapolation and confidently
    # "correct" it. compute_correction warns separately about band centres in
    # that region; this keeps the fit itself honest.
    target_hz = np.asarray(target_hz, dtype=float)
    f_lo = max(MIN_FREQ_HZ, float(np.min(target_hz)))
    f_hi = min(20000.0, sr / 2.0 * 0.99, float(np.max(target_hz)))
    if not (f_hi > f_lo):
        return np.zeros(n)

    grid = np.logspace(np.log10(f_lo), np.log10(f_hi), max(int(grid_points), n * 4))
    target = np.interp(np.log10(grid), np.log10(target_hz), np.asarray(target_db, dtype=float))

    # Unit-gain basis. Driving at 1 dB and dividing keeps A in "dB of response
    # per dB of band gain", so `damping` is scale-free.
    basis = np.column_stack([
        evaluate_eq_response_db(grid, [fc], [1.0], q=q, sample_rate=sr) for fc in bands
    ])
    reg = np.sqrt(max(damping, 0.0)) * np.eye(n)
    design = np.vstack([basis, reg])

    gains = np.zeros(n)
    for _ in range(max(int(refine_iterations), 1)):
        actual = evaluate_eq_response_db(grid, bands, gains, q=q, sample_rate=sr)
        rhs = np.concatenate([target - actual, np.zeros(n)])
        step = lsq_linear(
            design, rhs,
            bounds=(-max_gain_db - gains, max_gain_db - gains),
            method="trf", tol=1e-10,
        ).x
        gains = np.clip(gains + step, -max_gain_db, max_gain_db)

    return gains


# ── Public API ────────────────────────────────────────────────────────────────

def compute_correction(
    freqs: np.ndarray,
    magnitude_db: np.ndarray,
    band_hz: Optional[Sequence[float]] = None,
    max_gain_db: float = MAX_GAIN_DB,
    use_harman_target: bool = False,
    harman_blend: float = 0.5,
    auto_preamp: bool = True,
    q: float = 1.0,
    sample_rate: float = DEFAULT_SAMPLE_RATE,
    solver: str = "cascade",
    target=None,
    rolloff_db: Optional[float] = ROLLOFF_DB,
    valid_hz: Optional[Tuple[float, float]] = None,
) -> Tuple[np.ndarray, float]:
    """
    Compute per-band correction gains that flatten the measured response.

    Parameters
    ----------
    freqs, magnitude_db  : measured frequency response (from measurement.py).
                           Note measurement.py's warning: these are raw
                           spectra of the recording, not deconvolved room
                           transfer functions.
    band_hz              : centre frequencies of the EQ bands (default 10-band)
    max_gain_db          : maximum allowed gain magnitude per band
    use_harman_target    : blend toward the Harman target (`_HARMAN_DB`) instead of flat
    harman_blend         : 0 = pure flat target, 1 = pure Harman target
    target               : a target.TargetCurve to aim for instead of flat
                           (not together with use_harman_target)
    auto_preamp          : if True, return a negative preamp to avoid clipping
    q                    : Q the playback chain will use for every band. It
                           must match what actually gets applied: with
                           solver="cascade" it determines how much each band
                           overlaps its neighbours and therefore the gains
                           themselves, and it feeds the auto-preamp headroom
                           calculation either way.
    sample_rate          : sample rate the filters will run at; used for the
                           same two purposes as `q`.
    solver               : "cascade" (default) solves for all gains at once
                           against the cascade's real response, so overlapping
                           bands are accounted for. "pointwise" is the old
                           per-band inversion, kept for comparison and
                           regression testing only -- it is wrong by up to
                           ~3 dB on real measurements and actively damages
                           already-flat bands next to large corrections. See
                           this module's docstring and `solve_cascade_gains`.

    Returns
    -------
    gains_db   : np.ndarray shape (N,) — one value per band
    preamp_db  : float — suggested global preamp (≤ 0 dB)
    """
    if band_hz is None:
        band_hz = DEFAULT_BAND_HZ
    bands = np.asarray(band_hz, dtype=float)

    # np.interp clamps to the endpoint value outside the measured range rather
    # than extrapolating or erroring. That is silently wrong for bands the
    # measurement never covered -- e.g. the 16 kHz band against a 32 kHz-rate
    # recording gets whatever the response happened to be at Nyquist, and a
    # correction is then confidently generated from it. Warn instead of
    # letting it pass unnoticed.
    usable = freqs[freqs >= MIN_FREQ_HZ]
    f_min = float(usable.min()) if usable.size else MIN_FREQ_HZ
    f_max = float(freqs.max()) if np.size(freqs) else MIN_FREQ_HZ
    out_of_range = bands[(bands < f_min) | (bands > f_max)]
    if out_of_range.size:
        warnings.warn(
            "Band centre(s) "
            + ", ".join(f"{b:g} Hz" for b in out_of_range)
            + f" lie outside the measured range [{f_min:g}, {f_max:g}] Hz; "
              "their correction is extrapolated from the nearest measured bin "
              "and should not be trusted.",
            UserWarning,
            stacklevel=2,
        )

    sr = float(sample_rate) if sample_rate else DEFAULT_SAMPLE_RATE

    if solver == "pointwise":
        # Legacy per-band inversion: read the target at each band centre and
        # ask for exactly that. Wrong whenever the bands overlap -- see this
        # module's docstring. Kept so the defect stays reproducible.
        gains_db = np.clip(
            _target_curve(bands, freqs, magnitude_db, use_harman_target, harman_blend,
                          target, rolloff_db=rolloff_db, valid_hz=valid_hz),
            -max_gain_db, max_gain_db,
        )
    elif solver == "cascade":
        # Solve for the gain vector whose cascaded response matches the target
        # curve, evaluated across the measured range rather than at ten points.
        usable_mask = freqs >= MIN_FREQ_HZ
        target_hz = freqs[usable_mask] if np.any(usable_mask) else freqs
        gains_db = solve_cascade_gains(
            target_hz,
            _target_curve(target_hz, freqs, magnitude_db, use_harman_target, harman_blend,
                          target, rolloff_db=rolloff_db, max_boost_db=max_gain_db,
                          valid_hz=valid_hz),
            bands, q=q, sample_rate=sr, max_gain_db=max_gain_db,
        )
    else:
        raise ValueError(f"unknown solver {solver!r} (expected 'cascade' or 'pointwise')")

    # Preamp: headroom so the filter chain's actual peak doesn't clip.
    #
    # This used to be -max(gains_db), i.e. the largest single band gain. That
    # under-estimates the headroom needed, because the bands are a *cascade*
    # of peaking biquads that overlap: at the default Q of 1.0 each band is
    # roughly an octave wide while the centres are an octave apart, so two
    # adjacent boosts sum and the combined response between them exceeds
    # either one alone. The daemon's output clamp then hard-clips exactly the
    # difference. cascade_peak_db() evaluates the real summed response.
    preamp_db = 0.0
    if auto_preamp:
        peak_db = cascade_peak_db(bands, gains_db, q=q, sample_rate=sr)
        if peak_db > 0:
            preamp_db = -peak_db

    return gains_db, preamp_db


def apply_octave_normalisation(
    band_hz: Sequence[float],
    gains_db: np.ndarray,
) -> np.ndarray:
    """
    Normalise so the median band gain is 0 dB (centres the curve).
    Useful when you want perceptual levelling rather than absolute correction.
    """
    return gains_db - np.median(gains_db)
