"""
parametric.py — Fit a correction curve using filters whose centre frequency,
                Q and gain are all chosen by the solver.

Relationship to `flatten.py`
----------------------------
`flatten.py` solves a **graphic** EQ: a fixed grid of centre frequencies at one
shared Q, where the only free parameters are the gains. That matches
`DSP::Equalizer10Band` exactly (ten bands, shared Q) and stays the default.

This module solves a **parametric** EQ: N filters, each with its own
(Fc, Q, gain). Rooms do not put their defects on ISO band centres, and the two
common defect shapes pull in opposite directions:

  - A **narrow room mode** -- the dominant low-frequency problem -- needs a
    high-Q filter placed on it. A Q=1 band an octave wide gouges a broad hole
    around the mode while barely denting it. On a synthetic +10 dB Q=6
    resonance at 90 Hz, the fixed ten-band grid leaves 6.7 dB of error; one
    freely-placed filter leaves 0.6 dB.
  - A **broad tilt** is the opposite: fixed Q=1 bands spend several filters on
    it and leave ripple behind (5.1 dB worst-case error on a synthetic tilt,
    against 0.03 dB here).

Where the output can actually go
--------------------------------
Only `eqapo_export` can express this fully. Checked, not assumed:

  - `eqapo_export.render_eqapo_config` already takes per-filter Q and any
    number of filters. It is the intended sink.
  - `response.evaluate_eq_response_db` already models per-band Q, so the
    curve can be evaluated and plotted.
  - `shared/preset_schema.json` pins `bands` to exactly 10 entries
    (`minItems`/`maxItems`), so a JSON preset cannot carry an arbitrary filter
    count -- even though the schema does allow a per-band `q`.
  - `DSP::Equalizer10Band` is `BandCount = 10` with a *single shared* Q
    (`SetBandsPeaking(centres, gains, Q)`), so this project's own DSP cannot
    apply a per-filter-Q curve at all, whatever the file format says.
  - The IPC `set_bands` command carries gains only -- no centres, no Q.

So a parametric curve is realisable today through Equalizer APO, which is
also the only playback path this project has actually validated on hardware
(`TEST_RESULTS.md`). Widening `DSP::Equalizer10Band`, the preset schema and
the IPC protocol is separate work and is deliberately not attempted here.

The algorithm
-------------
1. **Greedy seeding.** Repeatedly find the largest remaining deviation, place
   a filter there, and fit that one filter's (Fc, Q, gain) to the residual.
   Q is seeded from the deviation's own half-height bandwidth rather than a
   constant, which is what lets a narrow mode be matched by a narrow filter
   instead of being approached by a sequence of wide ones.
2. **Stop early.** Adding a filter that does not reduce residual RMS by at
   least `min_improvement` dB is not worth it. Without this the solver spends
   its whole budget every time and produces degenerate stacks of near-identical
   filters that partly cancel -- measured: 10 filters with 36 coincident pairs
   on a problem one filter solves, and 29 s to do it.
3. **Joint refinement.** Re-fit every (Fc, Q, gain) simultaneously against the
   true cascade, seeded from the greedy result.
4. **Merge** filters that ended up on top of one another, and refine again
   from that reduced seed.
5. **Prune** filters whose final gain is negligible.

Two details that matter more than they look:

**Fc is optimised in log10.** Centre frequencies span three decades while Q
spans about one and gain spans ±12 dB. Optimising Fc directly leaves the
problem badly scaled and `least_squares` crawls; in log10 all three parameters
have comparable range.

**The residual is centred (`_centred`).** A constant dB offset across the whole
spectrum is not something a peaking filter can produce -- and not something it
should have to, because a constant is just volume, absorbed by the preamp or
the user's volume knob. Fitting `target - cascade` without removing its mean
makes the solver burn filters chasing that constant. Removing it analytically
(the optimal constant *is* the residual's mean, so this is an exact projection,
not an approximation) is equivalent to treating overall level as a free
parameter. It is worth a large amount: on the synthetic Phase 2 room this alone
took the worst-case error from 0.85 dB to 0.03 dB.

Note a subtlety that pushed an earlier draft the wrong way: an L2 penalty on
gains, added to discourage redundant filters, does the opposite. Splitting one
-4.9 dB filter into three -1.6 dB ones *lowers* the sum of squares
(3 x 1.64^2 = 8.1 versus 4.9^2 = 24), so the penalty actively rewards
duplication. Filter count is controlled by the early stop in step 2 instead.

Above the room's transition frequency (opt-in)
----------------------------------------------
By default every filter has the same freedom everywhere: any Q in `q_range`,
any gain within `max_gain_db`. Below the room's transition (Schroeder)
frequency that is what the physics allows -- a room mode is a minimum-phase
resonance of Q ~ f*T60/2.2 (Garrett, Understanding Acoustics, 2nd ed., 2020,
eq. 13.33: Q ~ 7 for 40 Hz at T60 = 0.4 s), and a matched filter removes the
peak and its ringing. Above it, Toole (Sound Reproduction, 3rd ed., 2018,
12.2.3 and 13.2.3) argues the opposite: a single-microphone steady-state
curve there mixes the loudspeaker's own response with its directivity and
with reflections, which are not minimum-phase and change with every step of
the listener, so narrow corrections fit one point in space and can make a
good loudspeaker worse everywhere else. `transition_hz` (None = off; about
300 Hz in a domestic room, Toole gives 200-400 Hz) limits every peaking
filter centred above it to Q <= `above_max_q` and a boost of at most
`above_max_boost_db`, fading in over TRANSITION_FADE_OCT so there is no
cliff for the optimiser to park filters on. Broad shapes stay correctable.
The fit works in fractions of those ceilings (`_Limits`), so every filter
it tries is one the limit allows. On `tests/test_transition.py`'s synthetic
room -- the same loudspeaker and modes heard at five positions, reflections
different at each, fitted at one -- the limit brought the four other
positions 0.17-0.34 dB RMS closer to flat above 300 Hz (1/6 octave) and the
loudspeaker's own response 0.25-0.45 dB closer, on four rooms, fitted at
`var` smoothing; at the default 1/3 octave most of the reflections are
smoothed away before the fit sees them and the limit changes little. The
cost is time: filters pinned at a ceiling make the refinement run to its
evaluation cap (MAX_NFEV_PER_PARAM), about 15 s instead of 4 on that room.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

import numpy as np
from scipy.optimize import least_squares

from .flatten import (MAX_GAIN_DB, MIN_FREQ_HZ, ROLLOFF_DB, _target_curve, find_notches,
                      passband, passband_fit)
from .response import DEFAULT_SAMPLE_RATE, cascade_peak_db, evaluate_eq_response_db

# ── Defaults ──────────────────────────────────────────────────────────────────

DEFAULT_FILTERS: int = 15
DEFAULT_Q_RANGE: Tuple[float, float] = (0.5, 12.0)
DEFAULT_FREQ_RANGE: Tuple[float, float] = (20.0, 20000.0)

# Log-spaced points the fit is evaluated on. Denser grids did not improve any
# test case; sparser ones under-resolve high-Q filters.
GRID_POINTS: int = 256

# Minimum reduction in residual RMS (dB) a new filter must deliver to be worth
# adding. 0.02 was chosen by sweeping {0.1, 0.05, 0.02, 0.01} across four
# synthetic rooms: it is the largest value that is not beaten by a smaller one
# on any of them, and it keeps the solve under ~2.5 s in the worst case.
MIN_IMPROVEMENT_DB: float = 0.02

# A filter tried at the worst point that does not buy MIN_IMPROVEMENT_DB
# because it hit max_gain_db or the top of q_range (a dip the bounds cannot
# fill) does not end the search: that point and SKIP_OCT around it are set
# aside and the next worst point is tried, up to MAX_MISSES in a row.
# A filter that fills a dip (or flattens a peak) of at least MIN_DIP_DB is
# kept even below MIN_IMPROVEMENT_DB: within DIP_WINDOW_OCT of the point its
# worst error must drop to DIP_FILL_RATIO of what it was. None turns it off.
MIN_DIP_DB: float = 1.0
DIP_WINDOW_OCT: float = 1 / 6
DIP_FILL_RATIO: float = 0.6

SKIP_OCT: float = 1 / 6
SKIP_MIN_DB: float = 1.0      # ... and only where at least this much is left
MAX_MISSES: int = 4

# Filters weaker than this are dropped from the result rather than emitted as
# near-inaudible clutter in the config file.
PRUNE_BELOW_DB: float = 0.1

# Two filters closer together than this (in decades of centre frequency) are
# treated as one and merged before a final refinement pass. ~0.03 decades is
# about 7%, comfortably inside the width of even a Q=12 filter, so filters this
# close are describing the same feature rather than two different ones.
MERGE_DECADES: float = 0.03

# How many merge/refine rounds to attempt. Refinement can re-create a
# coincident pair that the previous merge just removed, so one pass is not
# enough; three is comfortably past the point where any test case still changes.
MAX_MERGE_PASSES: int = 3

# Cap on `least_squares` function evaluations, per free parameter.
#
# This bounds the worst case rather than improving the typical one. When the
# target demands more correction than `max_gain_db` permits, every filter
# saturates at its bound and the solve never satisfies xtol/ftol -- measured:
# a 30-parameter fit ran to scipy's own default cap (100 x parameters = 3000
# evaluations) and took 44 s to return a result no better than the one it had
# after a few dozen. Healthy fits converge in 25-87 evaluations regardless of
# size, so 10 per parameter leaves them untouched with 3x headroom while
# cutting that pathological case to a few seconds.
MAX_NFEV_PER_PARAM: int = 10


def _nfev_cap(n_params: int) -> int:
    return max(50, MAX_NFEV_PER_PARAM * n_params)


# Above the transition frequency (module docstring): the suggested value when
# the limit is on, and what is allowed above it. The limit itself is off by
# default (`transition_hz=None`).
TRANSITION_HZ: float = 300.0
ABOVE_TRANSITION_MAX_Q: float = 2.0
ABOVE_TRANSITION_MAX_BOOST_DB: float = 3.0
# The limits move from the full ones at transition_hz to the ones above it
# over this many octaves (Q in log, boost linearly, both in log-f). Toole
# calls it a transition *region* (3rd ed. 6.1), and a step would be a cliff
# the optimiser parks filters just below.
TRANSITION_FADE_OCT: float = 1.0


class _Limits:
    """Per-filter Q and boost ceilings that depend on the filter's own
    centre frequency. `least_squares` takes box bounds only, so with the
    limit on the fit does not optimise Q and gain themselves but where they
    sit between their bounds at that Fc: s in [0, 1] for Q, log-spaced from
    q_lo to the ceiling, and u in [-1, 1] for the gain, -1 the deepest cut
    and +1 the largest boost allowed there (`decode`; `encode` is the
    inverse). Clamping Q and gain instead left flat gradients behind and
    tripled the solve time. Off (transition_hz None) the parameters are Q
    and gain themselves, so the default fit is exactly what it was."""

    def __init__(self, transition_hz, q_lo, q_hi, max_gain_db, above_q, above_boost):
        self.on = bool(transition_hz) and transition_hz > 0
        self.ft = float(transition_hz) if self.on else 0.0
        self.q_lo, self.q_hi = float(q_lo), float(q_hi)
        self.g_hi = float(max_gain_db)
        self.q_above = max(self.q_lo, min(self.q_hi, float(above_q))) if above_q else self.q_hi
        self.g_above = (min(self.g_hi, float(abs(above_boost)))
                        if above_boost is not None else self.g_hi)
        self.lo = (0.0, -1.0) if self.on else (self.q_lo, -self.g_hi)
        self.hi = (1.0, 1.0) if self.on else (self.q_hi, self.g_hi)

    def _t(self, fc):
        return np.clip(np.log2(np.maximum(np.asarray(fc, dtype=float), 1e-9) / self.ft)
                       / TRANSITION_FADE_OCT, 0.0, 1.0)

    def max_q(self, fc):
        if not self.on:
            return np.full(np.shape(fc), self.q_hi)
        return self.q_hi * (self.q_above / self.q_hi) ** self._t(fc)

    def max_boost(self, fc):
        if not self.on:
            return np.full(np.shape(fc), self.g_hi)
        return self.g_hi + (self.g_above - self.g_hi) * self._t(fc)

    def decode(self, fc, a, b):
        """Optimiser parameters -> (Q, gain dB)."""
        if not self.on:
            return np.asarray(a, dtype=float), np.asarray(b, dtype=float)
        a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
        q = self.q_lo * (self.max_q(fc) / self.q_lo) ** a
        g = np.where(b < 0, b * self.g_hi, b * self.max_boost(fc))
        return q, g

    def encode(self, fc, q, g):
        """(Q, gain dB) -> optimiser parameters, clamped into the box."""
        q, g = np.asarray(q, dtype=float), np.asarray(g, dtype=float)
        if not self.on:
            return (np.clip(q, self.q_lo, self.q_hi), np.clip(g, -self.g_hi, self.g_hi))
        span = np.log(self.max_q(fc) / self.q_lo)
        with np.errstate(divide="ignore", invalid="ignore"):
            a = np.where(span > 1e-12, np.log(np.maximum(q, self.q_lo) / self.q_lo)
                         / np.where(span > 1e-12, span, 1.0), 0.0)
            top = np.maximum(self.max_boost(fc), 1e-12)
            b = np.where(g < 0, g / self.g_hi, g / top)
        return np.clip(a, 0.0, 1.0), np.clip(b, -1.0, 1.0)


@dataclass
class ParametricCurve:
    """A solved parametric correction curve.

    `fc_hz`, `q` and `gains_db` are parallel arrays, ordered by ascending
    centre frequency. `len(fc_hz)` is at most the requested filter count and
    is often less -- see the module docstring on early stopping.
    """

    fc_hz: np.ndarray
    q: np.ndarray
    gains_db: np.ndarray
    preamp_db: float
    #: Constant dB offset between the delivered curve and the requested target.
    #: Informational: it is level, not shape, and is absorbed by the preamp or
    #: the volume control. It is deliberately *not* folded into `preamp_db`,
    #: which exists to prevent clipping and must stay <= 0.
    offset_db: float
    #: Engine filter type per filter: "PK", or "LSC" / "HSC" for the shelves
    #: (see `fit_shelves`). None means every filter is a peaking filter.
    types: Optional[list] = None
    #: Narrow dips left alone (`notch_depth_db`): [(lo_hz, hi_hz, depth_db)].
    notches: Optional[list] = None

    def __len__(self) -> int:
        return len(self.fc_hz)

    def type_list(self) -> list:
        return list(self.types) if self.types is not None else ["PK"] * len(self.fc_hz)


# ── Internals ─────────────────────────────────────────────────────────────────

def _centred(x: np.ndarray) -> np.ndarray:
    """Remove the free constant (see module docstring)."""
    return x - np.mean(x)


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x))))


def _one(grid: np.ndarray, fc: float, q: float, gain: float, sr: float) -> np.ndarray:
    return evaluate_eq_response_db(grid, [fc], [gain], q=q, sample_rate=sr)


def _cascade(grid: np.ndarray, fc, q, gains, sr: float) -> np.ndarray:
    return evaluate_eq_response_db(grid, list(fc), list(gains), q=list(q), sample_rate=sr)


def _seed_q(grid: np.ndarray, resid: np.ndarray, i: int, q_lo: float, q_hi: float) -> float:
    """Estimate a filter's Q from the width of the deviation it will correct.

    Walks outward from the peak at `i` until the deviation falls below half its
    height or changes sign, and reads Q as `fc / bandwidth` -- the textbook
    definition. Seeding a constant Q instead is what made an earlier draft
    approach a narrow mode with a stack of progressively narrower filters
    rather than placing one correct filter immediately.
    """
    peak = resid[i]
    half = abs(peak) / 2.0
    lo = hi = i
    while lo > 0 and abs(resid[lo]) > half and np.sign(resid[lo]) == np.sign(peak):
        lo -= 1
    while hi < len(resid) - 1 and abs(resid[hi]) > half and np.sign(resid[hi]) == np.sign(peak):
        hi += 1
    if grid[hi] <= grid[lo]:
        return float(np.clip(2.0, q_lo, q_hi))
    return float(np.clip(grid[i] / (grid[hi] - grid[lo]), q_lo, q_hi))


def _merge_coincident(fc, q, gains, tol_decades: float = MERGE_DECADES):
    """Collapse filters sitting on top of each other into one.

    The joint refinement is free to park two filters at nearly the same centre
    frequency with opposing gains that largely cancel. The net response is
    fine, but the representation is not: it wastes filters, it reads as
    nonsense in a config file, and -- because auto-preamp is driven by the
    cascade's true peak -- a +12/-12 dB pair costs real headroom for no
    audible benefit. One observed case pushed the preamp to -9.6 dB.

    Cascaded peaking filters add in dB, so co-located filters of equal Q merge
    exactly by summing their gains. Q differs in practice, so the merged Q is
    the |gain|-weighted mean and the result is treated as a *seed* for one more
    refinement rather than as a final answer.
    """
    if len(fc) < 2:
        return fc, q, gains

    order = np.argsort(fc)
    fc, q, gains = fc[order], q[order], gains[order]

    groups: list[list[int]] = [[0]]
    for i in range(1, len(fc)):
        if abs(np.log10(fc[i]) - np.log10(fc[groups[-1][-1]])) <= tol_decades:
            groups[-1].append(i)
        else:
            groups.append([i])

    out_fc, out_q, out_g = [], [], []
    for grp in groups:
        if len(grp) == 1:
            j = grp[0]
            out_fc.append(fc[j]); out_q.append(q[j]); out_g.append(gains[j])
            continue
        w = np.abs(gains[grp])
        if w.sum() <= 0:
            continue
        out_fc.append(float(np.exp(np.average(np.log(fc[grp]), weights=w))))
        out_q.append(float(np.average(q[grp], weights=w)))
        out_g.append(float(np.sum(gains[grp])))

    return np.asarray(out_fc), np.asarray(out_q), np.asarray(out_g)


# ── Shelves ───────────────────────────────────────────────────────────────────

# A broad step or tilt -- a treble roll-off, a bass lift -- is one shelf, but
# peaking filters can only approximate it, spending several and sometimes a
# cancelling pair (live run 14, F23: a -4 dB treble shelf cost a +9.5/-8.3 dB
# pair at 15-16 kHz and lost to the 10-band graphic EQ). The auto-EQ therefore
# also fits one low and one high shelf (RBJ, Equalizer APO's LSC / HSC) to the
# broad shape and places its peaking filters on what they leave.
SHELF_Q: float = 0.707              # slope S = 1 for small gains: no overshoot
LOW_SHELF_HZ: Tuple[float, float] = (30.0, 400.0)
HIGH_SHELF_HZ: Tuple[float, float] = (1500.0, 16000.0)
# A shelf weaker than this is dropped: it is not a broad shape worth a filter.
MIN_SHELF_DB: float = 1.0


def filters_response_db(grid: np.ndarray, fc, q, gains, types, sr: float) -> np.ndarray:
    """Summed dB response of filters of any engine type."""
    from .filters import biquad_response_db
    total = np.zeros_like(np.asarray(grid, dtype=float))
    for f, qq, g, t in zip(fc, q, gains, types):
        total = total + biquad_response_db(grid, t, float(f), float(qq), float(g), sr)
    return total


def fit_shelves(grid: np.ndarray, target: np.ndarray, max_gain_db: float, sr: float,
                weight: Optional[np.ndarray] = None, high_max_boost_db: Optional[float] = None):
    """One low and one high shelf fitted to the broad shape of `target`
    (constant removed). Returns [(type, fc, q, gain)], dropping a shelf whose
    gain is under MIN_SHELF_DB. `high_max_boost_db` caps the high shelf's
    boost (the transition limit: all of it is above the transition)."""
    lo_f = (max(LOW_SHELF_HZ[0], grid[0]), min(LOW_SHELF_HZ[1], grid[-1] / 8))
    hi_f = (max(HIGH_SHELF_HZ[0], grid[0] * 8), min(HIGH_SHELF_HZ[1], grid[-1]))
    shelves = []
    if lo_f[1] > lo_f[0]:
        shelves.append(("LSC", lo_f))
    if hi_f[1] > hi_f[0]:
        shelves.append(("HSC", hi_f))
    if not shelves:
        return []
    from .filters import biquad_response_db
    w = np.ones_like(grid) if weight is None else np.asarray(weight, dtype=float)
    tgt = np.asarray(target, dtype=float)

    def resid(p):
        r = np.zeros_like(grid)
        for k, (t, _) in enumerate(shelves):
            r = r + biquad_response_db(grid, t, 10 ** p[2 * k], SHELF_Q, p[2 * k + 1], sr)
        e = r - tgt
        return (e - np.average(e, weights=w + 1e-12)) * w

    x0, lo, hi = [], [], []
    for t, (a, b) in shelves:
        x0 += [np.log10(np.sqrt(a * b)), 0.0]
        lo += [np.log10(a), -max_gain_db]
        top = max_gain_db
        if t == "HSC" and high_max_boost_db is not None:
            top = max(min(max_gain_db, float(high_max_boost_db)), 1e-6)
        hi += [np.log10(b), top]
        x0[-1] = min(x0[-1], top)
    sol = least_squares(resid, x0, bounds=(lo, hi), max_nfev=_nfev_cap(len(x0)))
    out = []
    for k, (t, _) in enumerate(shelves):
        g = float(sol.x[2 * k + 1])
        if abs(g) >= MIN_SHELF_DB:
            out.append((t, float(10 ** sol.x[2 * k]), SHELF_Q, g))
    return out


# ── Public API ────────────────────────────────────────────────────────────────

def solve_parametric_filters(
    target_hz: np.ndarray,
    target_db: np.ndarray,
    n_filters: int = DEFAULT_FILTERS,
    q_range: Tuple[float, float] = DEFAULT_Q_RANGE,
    freq_range: Tuple[float, float] = DEFAULT_FREQ_RANGE,
    max_gain_db: float = MAX_GAIN_DB,
    sample_rate: float = DEFAULT_SAMPLE_RATE,
    grid_points: int = GRID_POINTS,
    min_improvement_db: float = MIN_IMPROVEMENT_DB,
    prune_below_db: float = PRUNE_BELOW_DB,
    weight: Optional[np.ndarray] = None,
    min_dip_db: Optional[float] = MIN_DIP_DB,
    transition_hz: Optional[float] = None,
    above_max_q: float = ABOVE_TRANSITION_MAX_Q,
    above_max_boost_db: Optional[float] = ABOVE_TRANSITION_MAX_BOOST_DB,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """
    Fit up to `n_filters` peaking filters to `target_db`, choosing each
    filter's centre frequency, Q and gain.

    `target_db` is the correction curve wanted *from the EQ* (not the measured
    room response) sampled at `target_hz` -- the same convention as
    `flatten._target_curve`.

    Returns `(fc_hz, q, gains_db, offset_db)`, the first three ordered by
    ascending centre frequency, and the last the constant dB offset between
    the delivered curve and the target (level, not shape -- see
    `ParametricCurve.offset_db`).

    `weight` (at `target_hz`, >= 0) scales each point's error: 0 is "don't
    care". Used for the speaker's passband edges (`passband_fit`).

    `transition_hz` (None = off) limits filters centred above it to
    Q <= `above_max_q` and a boost of at most `above_max_boost_db` (None =
    `max_gain_db`): see the module docstring.
    """
    n_filters = max(int(n_filters), 0)
    if n_filters == 0:
        return np.array([]), np.array([]), np.array([]), 0.0

    q_lo, q_hi = (float(min(q_range)), float(max(q_range)))
    if q_lo <= 0:
        raise ValueError(f"q_range must be strictly positive, got {q_range!r}")
    max_gain_db = float(abs(max_gain_db))
    sr = sample_rate if sample_rate and sample_rate > 0 else DEFAULT_SAMPLE_RATE

    # Fit only where the measurement has data, and never above Nyquist. np.interp
    # clamps rather than extrapolating, so a grid running past the measured range
    # would let the solver place filters to "correct" a flat extrapolation.
    target_hz = np.asarray(target_hz, dtype=float)
    target_db = np.asarray(target_db, dtype=float)
    f_lo = max(float(min(freq_range)), MIN_FREQ_HZ, float(np.min(target_hz)))
    f_hi = min(float(max(freq_range)), 20000.0, sr / 2.0 * 0.99, float(np.max(target_hz)))
    if not (f_hi > f_lo):
        return np.array([]), np.array([]), np.array([]), 0.0

    grid = np.logspace(np.log10(f_lo), np.log10(f_hi), max(int(grid_points), 32))
    target = np.interp(np.log10(grid), np.log10(target_hz), target_db)
    if weight is None:
        w = np.ones_like(grid)
    else:
        w = np.clip(np.interp(np.log10(grid), np.log10(target_hz), weight), 0.0, None)
        if not np.any(w > 0):
            w = np.ones_like(grid)

    def _centred(x):                      # weighted: the level is free, and
        x = np.asarray(x, dtype=float)    # set where the fit is judged
        return (x - np.average(x, weights=w + 1e-12)) * w

    log_lo, log_hi = np.log10(f_lo), np.log10(f_hi)
    # The optimiser's (Q, gain) parameters: Q and gain themselves, or with
    # the transition limit on where they sit within the ceilings at that Fc.
    lim = _Limits(transition_hz, q_lo, q_hi, max_gain_db, above_max_q, above_max_boost_db)
    lower = [log_lo, lim.lo[0], lim.lo[1]]
    upper = [log_hi, lim.hi[0], lim.hi[1]]

    def one(fc, a, b):
        q, gain = lim.decode(fc, a, b)
        return _one(grid, fc, float(q), float(gain), sr)

    def cascade(fc, a, b):
        q, gains = lim.decode(fc, a, b)
        return _cascade(grid, fc, q, gains, sr)

    def box(n):
        return (np.concatenate([[log_lo] * n, [lim.lo[0]] * n, [lim.lo[1]] * n]),
                np.concatenate([[log_hi] * n, [lim.hi[0]] * n, [lim.hi[1]] * n]))

    # ── 1-2. greedy seeding with an early stop ───────────────────────────────
    found: list[np.ndarray] = []
    resid = _centred(target)
    prev_rms = _rms(resid)
    # Where a filter was tried and did not pay. The seeding always starts at
    # the worst point left, so without this one dip the bounds cannot fill (a
    # notch deeper than max_gain_db, narrower than q_hi) ends the whole search
    # and every other dip goes uncorrected: a live run (2026-11-30, 1/24 oct)
    # stopped at 3 of 50 filters on the side of a -13.7 dB notch at 2.8 kHz.
    skip = np.zeros(grid.size, dtype=bool)
    misses = 0

    while len(found) < n_filters:
        cand = np.where(skip, 0.0, np.abs(resid))
        i = int(np.argmax(cand))
        if cand[i] < 1e-3:
            break
        f_i = grid[i]
        a_i, b_i = lim.encode(f_i, _seed_q(grid, resid, i, q_lo, q_hi), resid[i])
        seed = [float(np.clip(np.log10(f_i), log_lo, log_hi)), float(a_i), float(b_i)]
        sol = least_squares(
            lambda p, r=resid: _centred(r - one(10.0 ** p[0], p[1], p[2])),
            seed, bounds=(lower, upper), method="trf", xtol=1e-10, ftol=1e-10,
            max_nfev=_nfev_cap(3),
        )
        stepped = _centred(resid - one(10.0 ** sol.x[0], sol.x[1], sol.x[2]))
        gain = prev_rms - _rms(stepped)
        # A narrow dip barely moves the RMS over ten octaves, so a filter is
        # also kept when it fills one: at least `min_dip_db` deep, its worst
        # error within DIP_WINDOW_OCT cut to DIP_FILL_RATIO or less, and the
        # RMS no worse (live runs, 2026-11-30: -3 dB at 900 Hz left alone).
        win = np.abs(np.log2(grid / grid[i])) <= DIP_WINDOW_OCT
        fills = (min_dip_db is not None and abs(resid[i]) >= min_dip_db and gain > 0
                 and np.max(np.abs(stepped[win])) <= DIP_FILL_RATIO * np.max(np.abs(resid[win])))
        if found and gain < min_improvement_db and not fills:
            # Only a point the bounds keep from being fixed is set aside;
            # anything else is the ordinary end of the search.
            pinned = (sol.x[1] >= lim.hi[0] - 1e-3 * abs(lim.hi[0])
                      or abs(sol.x[2]) >= lim.hi[1] * 0.999)
            if not pinned or abs(resid[i]) < SKIP_MIN_DB:
                break
            skip |= np.abs(np.log2(grid / grid[i])) <= SKIP_OCT
            misses += 1
            if misses >= MAX_MISSES:
                break
            continue
        misses = 0
        found.append(sol.x)
        resid = stepped
        prev_rms = _rms(resid)

    if not found:
        return np.array([]), np.array([]), np.array([]), 0.0

    # ── 3. joint refinement of every (Fc, Q, gain) at once ───────────────────
    seeds = np.asarray(found)
    n = len(seeds)
    p0 = np.concatenate([seeds[:, 0], seeds[:, 1], seeds[:, 2]])
    lo, hi = box(n)

    sol = least_squares(
        lambda p: _centred(target - cascade(10.0 ** p[:n], p[n:2 * n], p[2 * n:])),
        p0, bounds=(lo, hi), method="trf", xtol=1e-10, ftol=1e-10,
        max_nfev=_nfev_cap(3 * n),
    )
    fc = 10.0 ** sol.x[:n]
    q, gains = lim.decode(fc, sol.x[n:2 * n], sol.x[2 * n:])

    # ── 4. merge co-located filters and re-refine, repeatedly ────────────────
    #
    # This has to loop. Refining after a merge is free to park two filters on
    # top of each other again -- observed directly: a single merge pass cleaned
    # up one cancelling pair and the following refinement created a fresh
    # -6.4/+12.0 dB pair 175 Hz apart. Iterate until a pass changes nothing.
    for _ in range(MAX_MERGE_PASSES):
        merged_fc, merged_q, merged_gains = _merge_coincident(fc, q, gains)
        m = len(merged_fc)
        if m == 0 or m >= len(fc):
            break

        merged_logfc = np.clip(np.log10(merged_fc), log_lo, log_hi)
        p0 = np.concatenate([merged_logfc,
                             *lim.encode(10.0 ** merged_logfc, merged_q, merged_gains)])
        lo, hi = box(m)
        sol2 = least_squares(
            lambda p: _centred(target - cascade(10.0 ** p[:m], p[m:2 * m], p[2 * m:])),
            p0, bounds=(lo, hi), method="trf", xtol=1e-10, ftol=1e-10,
            max_nfev=_nfev_cap(3 * m),
        )

        # Accept the merge on the same terms the forward pass adds filters on:
        # a filter has to buy `min_improvement_db` of residual RMS to be worth
        # keeping, so giving up (k) filters may cost that much per filter.
        #
        # Judging it any more strictly does not work. The pre-merge solution has
        # strictly more free parameters, so in a least-squares sense it almost
        # always fits better; requiring the merged fit to match it rejected
        # every merge that mattered, including ones that removed a cancelling
        # +12/-12 dB pair.
        dropped = len(fc) - m
        before = _rms(_centred(target - _cascade(grid, fc, q, gains, sr)))
        cand_fc = 10.0 ** sol2.x[:m]
        cand_q, cand_gains = lim.decode(cand_fc, sol2.x[m:2 * m], sol2.x[2 * m:])
        after = _rms(_centred(target - _cascade(grid, cand_fc, cand_q, cand_gains, sr)))
        if after > before + min_improvement_db * dropped:
            break
        fc, q, gains = cand_fc, cand_q, cand_gains

    # ── 5. prune ─────────────────────────────────────────────────────────────
    keep = np.abs(gains) >= prune_below_db
    if not keep.any():                       # everything is tiny; keep the largest
        keep = np.abs(gains) >= np.max(np.abs(gains))
    fc, q, gains = fc[keep], q[keep], gains[keep]

    order = np.argsort(fc)
    fc, q, gains = fc[order], q[order], gains[order]

    offset = float(np.average(target - _cascade(grid, fc, q, gains, sr), weights=w + 1e-12))
    return fc, q, gains, offset


def compute_parametric_correction(
    freqs: np.ndarray,
    magnitude_db: np.ndarray,
    n_filters: int = DEFAULT_FILTERS,
    q_range: Tuple[float, float] = DEFAULT_Q_RANGE,
    freq_range: Tuple[float, float] = DEFAULT_FREQ_RANGE,
    max_gain_db: float = MAX_GAIN_DB,
    use_harman_target: bool = False,
    harman_blend: float = 0.5,
    auto_preamp: bool = True,
    sample_rate: float = DEFAULT_SAMPLE_RATE,
    target=None,
    rolloff_db: Optional[float] = ROLLOFF_DB,
    shelves: bool = True,
    min_dip_db: Optional[float] = MIN_DIP_DB,
    valid_hz: Optional[Tuple[float, float]] = None,
    transition_hz: Optional[float] = None,
    above_max_q: float = ABOVE_TRANSITION_MAX_Q,
    above_max_boost_db: Optional[float] = ABOVE_TRANSITION_MAX_BOOST_DB,
    notch_depth_db: Optional[float] = None,
) -> ParametricCurve:
    """
    Parametric counterpart to `flatten.compute_correction`.

    Takes the same measured response and target options, and returns filters
    whose centre frequency and Q were chosen by the solver rather than assumed.
    There is no `band_hz` or `q` parameter, because deciding those is the whole
    point; `freq_range` and `q_range` bound the search instead. `target` is a
    `target.TargetCurve` to aim for instead of flat (see
    `flatten._target_curve`).

    With `shelves` (the default) a second solution is tried: a low and a high
    shelf for the broad shape (`fit_shelves`), peaking filters on the rest,
    within the same `n_filters`. The flatter of the two is returned, so the
    shelves can only help; `types` says which filters are shelves.

    `transition_hz` (None = off) limits what is done above the room's
    transition frequency (`solve_parametric_filters`; the high shelf's boost
    is capped too). `notch_depth_db` (None or 0 = off) leaves narrow dips
    alone as the inverse mode does (`flatten.find_notches`, within the
    speaker's passband): the fit sees the broad level there instead, and
    they are listed in the result's `notches`.
    """
    sr = float(sample_rate) if sample_rate else DEFAULT_SAMPLE_RATE

    usable = np.asarray(freqs, dtype=float) >= MIN_FREQ_HZ
    target_hz = np.asarray(freqs, dtype=float)[usable] if np.any(usable) else np.asarray(freqs, dtype=float)
    if target_hz.size == 0:
        raise ValueError("no usable measurement points above MIN_FREQ_HZ")

    notches = []
    if notch_depth_db and notch_depth_db > 0:
        notches, magnitude_db = find_notches(
            freqs, magnitude_db, float(notch_depth_db),
            band=passband(np.asarray(freqs, dtype=float), np.asarray(magnitude_db, dtype=float),
                          rolloff_db, valid_hz))

    # The speaker's passband is handled with weights here, not by fading the
    # target (see flatten.passband_fit).
    target_db = _target_curve(target_hz, freqs, magnitude_db, use_harman_target, harman_blend,
                              target, rolloff_db=None, max_boost_db=max_gain_db)
    weight = None
    if rolloff_db or valid_hz:
        target_db, weight = passband_fit(target_hz, freqs, magnitude_db, target_db, rolloff_db,
                                         valid_hz)

    limit = dict(transition_hz=transition_hz, above_max_q=above_max_q,
                 above_max_boost_db=above_max_boost_db)
    fc, q, gains, offset = solve_parametric_filters(
        target_hz, target_db,
        n_filters=n_filters, q_range=q_range, freq_range=freq_range,
        max_gain_db=max_gain_db, sample_rate=sr, weight=weight, min_dip_db=min_dip_db,
        **limit,
    )
    types = ["PK"] * len(fc)

    # Shelves stay inside the user's bounds: Fc in freq_range, and none at
    # all if q_range excludes their Q.
    if shelves and n_filters >= 2 and min(q_range) <= SHELF_Q <= max(q_range):
        f_lo = max(float(min(freq_range)), MIN_FREQ_HZ, float(np.min(target_hz)))
        f_hi = min(float(max(freq_range)), 20000.0, sr / 2.0 * 0.99, float(np.max(target_hz)))
        if f_hi > f_lo * 4:
            grid = np.logspace(np.log10(f_lo), np.log10(f_hi), GRID_POINTS)
            want = np.interp(np.log10(grid), np.log10(target_hz), target_db)
            wg = (np.ones_like(grid) if weight is None
                  else np.interp(np.log10(grid), np.log10(target_hz), weight))

            def score(fc_, q_, g_, t_):
                e = want - filters_response_db(grid, fc_, q_, g_, t_, sr)
                e = (e - np.average(e, weights=wg + 1e-12)) * wg
                return _rms(e)

            sh = fit_shelves(grid, want, max_gain_db, sr, wg,
                             high_max_boost_db=(above_max_boost_db if transition_hz else None))
            if sh:
                s_t, s_fc, s_q, s_g = (list(v) for v in zip(*sh))
                rest_db = target_db - np.interp(np.log10(target_hz), np.log10(grid),
                                                filters_response_db(grid, s_fc, s_q, s_g, s_t, sr))
                p_fc, p_q, p_g, p_off = solve_parametric_filters(
                    target_hz, rest_db,
                    n_filters=n_filters - len(sh), q_range=q_range, freq_range=freq_range,
                    max_gain_db=max_gain_db, sample_rate=sr, weight=weight,
                    min_dip_db=min_dip_db, **limit,
                )
                n_fc = np.concatenate([s_fc, p_fc])
                n_q = np.concatenate([s_q, p_q])
                n_g = np.concatenate([s_g, p_g])
                n_t = s_t + ["PK"] * len(p_fc)
                if score(n_fc, n_q, n_g, n_t) < score(fc, q, gains, types):
                    order = np.argsort(n_fc, kind="stable")
                    fc, q, gains = n_fc[order], n_q[order], n_g[order]
                    types = [n_t[i] for i in order]
                    offset = p_off

    if len(fc) == 0:
        warnings.warn(
            "The parametric solver placed no filters -- the measured response is "
            "already flat within the solver's threshold, or the frequency range "
            "excludes all of the measurement.",
            UserWarning, stacklevel=2,
        )

    preamp_db = 0.0
    if auto_preamp and len(fc):
        if all(t == "PK" for t in types):
            peak_db = cascade_peak_db(fc, gains, q=list(q), sample_rate=sr)
        else:
            fmax = min(20000.0, sr / 2.0 * 0.99)
            dense = np.logspace(np.log10(min(10.0, fmax / 2)), np.log10(fmax), 1024)
            peak_db = float(max(0.0, np.max(filters_response_db(dense, fc, q, gains, types, sr))))
        if peak_db > 0:
            preamp_db = -peak_db

    return ParametricCurve(
        fc_hz=fc, q=q, gains_db=gains, preamp_db=preamp_db, offset_db=offset,
        types=None if all(t == "PK" for t in types) else list(types),
        notches=notches,
    )
