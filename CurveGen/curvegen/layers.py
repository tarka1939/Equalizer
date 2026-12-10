"""
layers.py -- A layered EQ project: best-fit auto-EQ, ISO graphic EQ and the
user's own parametric filters, combined into one Equalizer APO config.

The layers, in the order they are applied (order does not change the
magnitude -- cascaded filters add in dB -- but it is the order shown):

  1. ``auto``    -- the best-fit correction from a measurement:
                    parametric.compute_parametric_correction, free Fc, Q and
                    gain per filter. Filters can be switched off one by one.
                    In ``"hybrid"`` mode (``settings.mode``) the filters are
                    only a few wide bells, and the precise rest of the
                    correction is ``auto.residual``: log-f points like the
                    curve layer's, realised the same way (an FIR in the
                    engine, a ``GraphicEQ:`` line in Equalizer APO). In
                    ``"fir"`` and ``"inverse"`` modes there are no filters and
                    the whole correction is the residual. See ``fit_auto``.
  2. ``graphic`` -- an ISO graphic EQ for broad tonal taste: 10 (1/1-octave),
                    15 (2/3-octave) or 31 (1/3-octave) bands, ISO 266 nominal
                    centres, one peaking filter per band at the constant-Q
                    value for that bandwidth (``ISO_Q``). Bands at 0 dB are
                    not written.
  3. ``user``    -- free parametric filters: PK (peaking), LSC / HSC (low /
                    high shelf, RBJ cookbook, with Q -- the form Equalizer APO
                    takes as ``LSC Fc .. Gain .. Q ..``).
  4. ``curve``   -- an arbitrary curve as frequency / gain points (curvegen/
                    fir.py): log-frequency interpolation, ends held. Written
                    to Equalizer APO as one ``GraphicEQ:`` line; in this
                    project's engine it is a minimum-phase FIR (``engine_fir``).

The preamp is ``"auto"`` (the default: minus the largest boost of the *sum*
of all enabled layers, so the combined chain never clips) or a fixed dB
value.

Where it can be applied
-----------------------
* Equalizer APO: ``render_eqapo`` / ``write_eqapo`` -- any number of filters.
* This project's own engine (the Linux daemon's DSP::FilterBank): up to
  128 filters, through a version-2 JSON preset (``engine_filters`` +
  ``export.write_filter_preset``; ``eq-curvegen layers --preset``) sent with
  ``eq-curvegen send``, which uses the daemon's ``set_filters`` command.
  The curve layer rides in the same preset as FIR taps (``"fir"``), sent
  with ``set_fir``; they are designed for the project's sample rate.
  The Windows APO in this repo still carries a compiled-in curve.

Project file (JSON, ``"format": "curvegen-eq-project"``, ``"version": 1``)
------------------------------------------------------------------------
::

    {
      "format": "curvegen-eq-project",
      "version": 1,
      "sample_rate": 48000,                  # the playback chain's rate
      "preamp_db": "auto",                   # or a number (dB, <= 0 advised)
      "measurement": {                       # optional; what "auto" was fitted to
        "ir": "before_L.wav", "channel": 0, "mic_cal": null,
        "freqs": [...], "magnitude_db": [...],  # 1/3-oct smoothed, 1 kHz = 0 dB
        "snr": {"freqs": [...], "snr_db": [...], "min_snr_db": 10},  # optional: the
        "valid_hz": [lo, hi]                    # IR's noise sidecar, and where it is
      },                                        # above min_snr_db (else null)
      "auto":    {"enabled": true,
                  "settings": {"mode": "parametric",   # or "hybrid", "fir", "inverse"
                               "filters": 10, "max_gain": 12.0, "harman": false,
                               "harman_blend": 0.5, "q_range": [0.5, 10],
                               "freq_range": [20, 16000],
                               "target": null},   # or {"name", "hz": [...], "db": [...]}
                  "filters": [FILTER, ...],
                  "residual": {"points": [[hz, db], ...]}},   # "fir" mode only
      "graphic": {"enabled": true, "bands": 31, "gains_db": [0.0, ...]},  # len == bands
      "user":    {"enabled": true, "filters": [FILTER, ...]},
      "curve":   {"enabled": true, "name": "", "points": [[hz, db], ...]}
    }

    FILTER = {"type": "PK" | "LSC" | "HSC", "fc": Hz, "q": Q, "gain_db": dB,
              "enabled": true}

Unknown keys are kept on load and written back, so a GUI can store its own
state alongside.
"""
from __future__ import annotations

import copy
import json
import math
from typing import Dict, List, Optional, Sequence

import numpy as np

from . import filters, fir, measurement, parametric
from .flatten import (  # noqa: F401 -- the NOTCH_* names are re-exported
                      NOTCH_BROAD_OCT, NOTCH_DEPTH_DB, NOTCH_EDGE_DB, NOTCH_MAX_WIDTH_OCT,
                      _target_curve, find_notches)
from .target import TargetCurve, deviation_db
from .eqapo_export import _comment_lines, _format_hz

FORMAT = "curvegen-eq-project"
VERSION = 1
DEFAULT_SAMPLE_RATE = 48000
DEFAULT_ISO_BANDS = 31
GRAPHIC_LIMIT_DB = 12.0

#: ISO 266 nominal centre frequencies (Hz) for each graphic band set.
ISO_BANDS: Dict[int, List[float]] = {
    10: [31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000],
    15: [25, 40, 63, 100, 160, 250, 400, 630, 1000, 1600, 2500, 4000, 6300,
         10000, 16000],
    31: [20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500,
         630, 800, 1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000,
         10000, 12500, 16000, 20000],
}
_BANDWIDTH_OCT = {10: 1.0, 15: 2.0 / 3.0, 31: 1.0 / 3.0}

#: How the auto layer is realised (renamed 2026-12-10; before it, "fir" was
#: today's "hybrid" and "inverse" today's "fir" at 1/24 octave):
#:   parametric -- every correction a biquad;
#:   hybrid     -- a few wide bells for the broad shape, the precise rest as
#:                 an FIR;
#:   fir        -- no filters, the whole correction as one FIR, fitted to a
#:                 1/12-octave response with narrow notches left alone (the
#:                 broad level there, so the dip is partly filled);
#:   inverse    -- no filters, the measured response itself flipped around
#:                 the target as one FIR: 1/24 octave by default, every dip
#:                 filled, or with smoothing "none" the raw response, which
#:                 shows why the others smooth. Like every mode it stays
#:                 within the speaker's range and the gain limits.
AUTO_MODES = ("parametric", "hybrid", "fir", "inverse")
#: The modes whose whole correction is the residual (no filters).
FIR_ONLY_MODES = ("fir", "inverse")
#: The smoothing each mode fits to by default (measurement.parse_smoothing).
#: "inverse" fits at 1/24: on the 2026-11-30 anechoic runs it came within
#: 0.10 dB RMS of flat at 1/24 octave, where "var" (1/3 octave by 10 kHz)
#: left the treble ripple and 0.95 dB.
#: Parametric stays at 1/3 octave although "var" fits room modes far better:
#: on tests/test_transition.py's room (a 42 Hz mode of Q 7 and four more)
#: 1/3 octave fitted the 42 Hz mode with Q 3.5 and left 0.76 dB RMS (3.4 dB
#: worst) between 30 and 250 Hz at 1/48 octave, "var" Q 7.6 and 0.06 dB --
#: the excessive smoothing Toole, Olive and Welti (4th ed., 14.5.9) warn of.
#: But above the transition "var" also shows the fit one seat's reflections
#: and made the other seats worse there (0.87 -> 0.99 dB RMS above 300 Hz,
#: mean of six rooms of that test's model, fitted at one seat, judged at four
#: others); with --transition-hz 300 it did not (0.87), and the seat itself
#: kept most of the gain below 300 Hz (0.89 -> 0.66). That pairing is the
#: candidate default, once a live room correction (L3) has measured it.
MODE_SMOOTHING = {"parametric": "3", "hybrid": "12", "fir": "12", "inverse": "24"}
#: The FIR-only modes cut peaks down to this (boosts stay within max_gain): a
#: peak can be cut in full without costing headroom.
INVERSE_MAX_CUT_DB = 24.0
#: "fir" mode leaves narrow notches alone (flatten.find_notches), and
#: "parametric" and "inverse" do too when asked (`notch_depth`): the depth
#: each mode uses by default, 0 = fill every dip. "hybrid" fits as it is.
MODE_NOTCH_DEPTH = {"parametric": 0.0, "fir": NOTCH_DEPTH_DB, "inverse": 0.0}
#: "hybrid" mode's IIR part: a few wide bells. Q 1.4 is about an octave wide.
HYBRID_FILTERS = 4
HYBRID_Q_RANGE = (0.4, 1.4)
#: Smoothing the "hybrid" mode fits to: a precise FIR fitted to a 1/3-octave
#: smoothed measurement could only be as precise as the smoothing.
HYBRID_SMOOTHING = 1 / 12
#: What the wide bells are fitted to in "hybrid" mode: that measurement smoothed
#: again to 1/3 octave. Fitted to the 1/12-octave data they chase the narrow
#: modes the FIR is there for, as opposing pairs (a -11 dB and a +12 dB bell
#: at the same 120 Hz on test_autoeq_fir's room), spending headroom on
#: nothing.
HYBRID_BROAD_SMOOTHING = 1 / 3
#: Spacing of the residual's points, and the log-f taper (octaves) that
#: brings it to 0 dB at the ends of its range so nothing is held past them.
RESIDUAL_POINTS_PER_OCTAVE = 48
RESIDUAL_TAPER_OCT = 1 / 3


def _q_for_bandwidth(n_oct: float) -> float:
    """Q of a peaking filter whose bandwidth is `n_oct` octaves: sqrt(2^N)/(2^N - 1)."""
    r = 2.0 ** n_oct
    return math.sqrt(r) / (r - 1.0)


#: Q per band set: 1.414 (1/1 octave), 2.145 (2/3), 4.318 (1/3).
ISO_Q: Dict[int, float] = {n: _q_for_bandwidth(b) for n, b in _BANDWIDTH_OCT.items()}


# -- Filters -----------------------------------------------------------------
# The types, their biquads and their Equalizer APO spelling live in
# curvegen/filters.py; these are the names the rest of CurveGen uses.

#: Single biquads: what the engine (DSP::FilterBank, set_filters) runs.
ENGINE_TYPES = filters.ENGINE_TYPES
#: What a project filter may be: the engine types plus corner shelves LS / HS.
FILTER_TYPES = filters.PROJECT_TYPES


def _coeffs(ftype: str, fc: float, q: float, gain_db: float, sr: float):
    """One engine biquad, normalised to a0 = 1 (curvegen.filters.coeffs)."""
    return filters.coeffs(ftype, fc, q, gain_db, sr)


def filter_response_db(freqs: Sequence[float], f: Dict, sr: float) -> np.ndarray:
    """Magnitude (dB) of one FILTER dict at `freqs`; 0 if it is disabled.

    A steep LP / HP or a corner shelf is the cascade it expands to.
    """
    return filters.response_db(freqs, f, sr)


def make_filter(ftype: str, fc: float, q: float = filters.BUTTERWORTH_Q, gain_db: float = 0.0,
                enabled: bool = True, slope_db: Optional[float] = None) -> Dict:
    f = {"type": str(ftype).upper(), "fc": float(fc), "q": float(q),
         "gain_db": float(gain_db), "enabled": bool(enabled)}
    if slope_db is not None:
        f["slope_db"] = float(slope_db)
    validate_filter(f)
    return f


#: Channels a filter's "channels" list can name (0-based; the engine's mask is 32 bits).
MAX_CHANNEL_INDEX = 31


def validate_channels(f: Dict) -> None:
    """An engine filter's optional "channels": the 0-based channels it is
    limited to (Equalizer APO's Channel: scoping), a non-empty list of whole
    numbers 0..MAX_CHANNEL_INDEX. Absent means every channel."""
    if "channels" not in f:
        return
    ch = f["channels"]
    if (not isinstance(ch, (list, tuple)) or not ch
            or not all(isinstance(c, int) and not isinstance(c, bool)
                       and 0 <= c <= MAX_CHANNEL_INDEX for c in ch)):
        raise ValueError(f"filter channels must be a non-empty list of channel indices "
                         f"0..{MAX_CHANNEL_INDEX}, got {ch!r}")


def validate_engine_filter(f: Dict, sr: float = DEFAULT_SAMPLE_RATE) -> None:
    """validate_filter for a single biquad (a preset, set_filters): engine types only."""
    if f.get("type") not in ENGINE_TYPES:
        raise ValueError(f"engine filter type must be one of {ENGINE_TYPES}, got {f.get('type')!r}"
                         f" (LS / HS and steep LP / HP are expanded first: layers.engine_filters)")
    if "slope_db" in f:
        raise ValueError("an engine filter has no slope_db (expand it first: layers.engine_filters)")
    validate_channels(f)
    validate_filter(f, sr)


def validate_filter(f: Dict, sr: float = DEFAULT_SAMPLE_RATE) -> None:
    if f.get("type") not in FILTER_TYPES:
        raise ValueError(f"filter type must be one of {FILTER_TYPES}, got {f.get('type')!r}")
    fc, q, g = float(f["fc"]), float(f["q"]), float(f["gain_db"])
    if not (0 < fc < sr / 2):
        raise ValueError(f"filter Fc {fc:g} Hz must be between 0 and Nyquist ({sr / 2:g} Hz)")
    if not q > 0:
        raise ValueError(f"filter Q must be > 0, got {q:g}")
    if not math.isfinite(g) or abs(g) > 30:
        raise ValueError(f"filter gain must be within +/-30 dB, got {g:g}")
    filters.validate_slope(f)
    for e in filters.expand(f):
        if not e["fc"] < sr / 2:
            raise ValueError(f"{f['type']} at {fc:g} Hz, {g:g} dB has its centre at "
                             f"{e['fc']:.0f} Hz, past Nyquist ({sr / 2:g} Hz)")


# -- Project -----------------------------------------------------------------

def new_project(sample_rate: int = DEFAULT_SAMPLE_RATE, bands: int = DEFAULT_ISO_BANDS) -> Dict:
    if bands not in ISO_BANDS:
        raise ValueError(f"graphic bands must be one of {sorted(ISO_BANDS)}, got {bands}")
    return {
        "format": FORMAT, "version": VERSION, "sample_rate": int(sample_rate),
        "preamp_db": "auto",
        "auto": {"enabled": True, "settings": {}, "filters": []},
        "graphic": {"enabled": True, "bands": bands, "gains_db": [0.0] * bands},
        "user": {"enabled": True, "filters": []},
        "curve": {"enabled": True, "name": "", "points": []},
    }


def validate(project: Dict) -> Dict:
    """Check a project and fill in missing optional parts. Returns it."""
    if project.get("format") != FORMAT:
        raise ValueError(f"not an EQ project (format {project.get('format')!r}, expected {FORMAT!r})")
    if int(project.get("version", 0)) > VERSION:
        raise ValueError(f"EQ project version {project['version']} is newer than this CurveGen ({VERSION})")
    sr = float(project.setdefault("sample_rate", DEFAULT_SAMPLE_RATE))
    project.setdefault("preamp_db", "auto")
    p = project["preamp_db"]
    if p != "auto" and not (isinstance(p, (int, float)) and math.isfinite(p)):
        raise ValueError(f"preamp_db must be \"auto\" or a number, got {p!r}")
    for name in ("auto", "user"):
        layer = project.setdefault(name, {})
        layer.setdefault("enabled", True)
        layer.setdefault("filters", [])
        for f in layer["filters"]:
            f.setdefault("enabled", True)
            validate_filter(f, sr)
    project["auto"].setdefault("settings", {})
    mode = project["auto"]["settings"].get("mode", "parametric")
    if mode not in AUTO_MODES:
        raise ValueError(f"auto.settings.mode must be one of {AUTO_MODES}, got {mode!r}")
    if "residual" in project["auto"]:
        try:
            project["auto"]["residual"]["points"] = fir.validate_points(
                project["auto"]["residual"].get("points") or [])
        except (AttributeError, TypeError, ValueError) as e:
            raise ValueError(f"auto.residual: {e}") from None
    t = project["auto"]["settings"].get("target")
    if t:
        try:
            TargetCurve.from_dict(t)
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(f"auto.settings.target: {e}") from None
    g = project.setdefault("graphic", {"enabled": True, "bands": DEFAULT_ISO_BANDS})
    g.setdefault("enabled", True)
    n = int(g.setdefault("bands", DEFAULT_ISO_BANDS))
    if n not in ISO_BANDS:
        raise ValueError(f"graphic bands must be one of {sorted(ISO_BANDS)}, got {n}")
    gains = g.setdefault("gains_db", [0.0] * n)
    if len(gains) != n:
        raise ValueError(f"graphic gains_db has {len(gains)} values for {n} bands")
    if any(abs(float(v)) > GRAPHIC_LIMIT_DB for v in gains):
        raise ValueError(f"graphic band gains must be within +/-{GRAPHIC_LIMIT_DB:g} dB")
    c = project.setdefault("curve", {})
    c.setdefault("enabled", True)
    c.setdefault("name", "")
    try:
        c["points"] = fir.validate_points(c.setdefault("points", []))
    except (TypeError, ValueError) as e:
        raise ValueError(f"curve: {e}") from None
    return project


def load_project(path: str) -> Dict:
    with open(path, encoding="utf-8") as f:
        return validate(json.load(f))


def save_project(project: Dict, path: str) -> None:
    validate(project)
    text = json.dumps(project, indent=1, ensure_ascii=True, allow_nan=False)
    with open(path, "w", encoding="ascii", newline="\n") as f:
        f.write(text + "\n")


def set_graphic_bands(project: Dict, bands: int) -> Dict:
    """Switch the graphic layer to another band set, carrying the curve over.

    The new bands take the old layer's *response* at their centres (clipped
    to +/-12 dB), so switching 31 -> 10 -> 31 keeps the broad shape rather
    than resetting it. Not exact: a coarser set cannot hold a finer curve.
    """
    if bands not in ISO_BANDS:
        raise ValueError(f"graphic bands must be one of {sorted(ISO_BANDS)}, got {bands}")
    sr = float(project["sample_rate"])
    old = graphic_filters(project, include_zero=True)
    centres = np.asarray(ISO_BANDS[bands], dtype=float)
    if old:
        now = sum(filter_response_db(centres, f, sr) for f in old)
        gains = [float(np.clip(round(v, 1), -GRAPHIC_LIMIT_DB, GRAPHIC_LIMIT_DB)) for v in now]
    else:
        gains = [0.0] * bands
    project["graphic"]["bands"] = bands
    project["graphic"]["gains_db"] = gains
    return project


def graphic_filters(project: Dict, include_zero: bool = False) -> List[Dict]:
    """The graphic layer as PK filters; bands at or above 0.45 * sr are dropped."""
    g = project["graphic"]
    n = int(g["bands"])
    sr = float(project["sample_rate"])
    out = []
    for fc, gain in zip(ISO_BANDS[n], g["gains_db"]):
        if fc >= 0.45 * sr or (not include_zero and float(gain) == 0.0):
            continue
        out.append({"type": "PK", "fc": float(fc), "q": ISO_Q[n], "gain_db": float(gain),
                    "enabled": True})
    return out


def layer_filters(project: Dict, layer: str) -> List[Dict]:
    """Enabled filters of one layer ("auto", "graphic", "user"; "curve" has none)."""
    if layer == "curve" or not project[layer].get("enabled", True):
        return []
    if layer == "graphic":
        return graphic_filters(project)
    return [f for f in project[layer]["filters"] if f.get("enabled", True)]


LAYERS = ("auto", "graphic", "user", "curve")


def curve_points(project: Dict) -> List[List[float]]:
    """The curve layer's points, or [] when it is disabled or empty."""
    c = project.get("curve") or {}
    return list(c.get("points") or []) if c.get("enabled", True) else []


def auto_residual_points(project: Dict) -> List[List[float]]:
    """The auto layer's FIR part (hybrid, fir and inverse modes), or [] when off / absent."""
    a = project.get("auto") or {}
    if not a.get("enabled", True):
        return []
    return list((a.get("residual") or {}).get("points") or [])


def fir_points(project: Dict) -> List[List[float]]:
    """Everything the engine's one FIR carries: the curve layer plus the auto residual."""
    return fir.sum_points(curve_points(project), auto_residual_points(project))


def set_curve_from_file(project: Dict, path: str, name: Optional[str] = None) -> Dict:
    """Fill the curve layer from a 'Hz dB' text file (REW format; target.read_freq_db).

    Measurement-sized files are thinned to fir.MAX_CURVE_POINTS on a log
    grid. The curve's name defaults to the file name without its extension.
    """
    import os
    from .target import read_freq_db

    hz, db = read_freq_db(path, "curve points")
    pts = fir.thin_points(list(zip(hz, db)))
    project["curve"]["points"] = fir.validate_points(pts)
    project["curve"]["name"] = name if name is not None else os.path.splitext(os.path.basename(path))[0]
    project["curve"].setdefault("enabled", True)
    return project


def layer_response_db(project: Dict, layer: str, freqs: Sequence[float]) -> np.ndarray:
    """The modelled response of one layer: the ideal curve, for the curve layer."""
    sr = float(project["sample_rate"])
    freqs = np.asarray(freqs, dtype=float)
    if layer == "curve":
        return fir.curve_db(curve_points(project), freqs)
    total = np.zeros_like(freqs)
    for f in layer_filters(project, layer):
        total += filter_response_db(freqs, f, sr)
    if layer == "auto":
        total += fir.curve_db(auto_residual_points(project), freqs)
    return total


def total_response_db(project: Dict, freqs: Sequence[float], include_preamp: bool = False) -> np.ndarray:
    total = sum(layer_response_db(project, l, freqs) for l in LAYERS)
    if include_preamp:
        total = total + preamp_db(project)
    return total


def _check_grid(sr: float) -> np.ndarray:
    hi = min(20000.0, sr / 2 * 0.99)
    return np.logspace(np.log10(10.0), np.log10(hi), 2048)


def preamp_db(project: Dict) -> float:
    """The preamp to write: fixed, or minus the combined chain's largest boost."""
    p = project.get("preamp_db", "auto")
    if p != "auto":
        return float(p)
    peak = float(np.max(total_response_db(project, _check_grid(float(project["sample_rate"])))))
    return -peak if peak > 0 else 0.0


# -- Auto-EQ -----------------------------------------------------------------

def fit_auto(project: Dict, freqs: np.ndarray, magnitude_db: np.ndarray, **settings) -> Dict:
    """Fill the auto layer with a best-fit correction.

    `freqs` / `magnitude_db` are the smoothed measured response (any level;
    the solver references it to 1 kHz). `settings` go to
    parametric.compute_parametric_correction (filters, max_gain, harman,
    harman_blend, q_range, freq_range) and are stored in the project.

    `target` (a target.TargetCurve, or None for flat / Harman) is what the
    fit aims for; it is stored in the project's auto settings, points
    included, so the project still plots against it without the file.

    `mode` is "parametric" (the default: every correction is a biquad),
    "fir" / "inverse" (no filters: _fit_fir_only) or
    "hybrid": the filters are a few wide bells (HYBRID_FILTERS, Q within
    HYBRID_Q_RANGE unless `filters` / `q_range` say otherwise) fitted to
    the response smoothed again to HYBRID_BROAD_SMOOTHING, the broad
    shape, and what they leave of the unsmoothed one -- the wanted correction minus their
    response, level removed, limited to +/-max_gain, tapered to 0 dB at the
    ends of `freq_range` (or of `fir_max_hz`, when lower) -- becomes
    ``auto.residual``: points 1/48 octave apart that the engine runs as part
    of its FIR and Equalizer APO as a ``GraphicEQ:`` line. The residual is
    fitted to all the filters; switching one off later does not refit it.

    `valid_hz` (lo, hi) is where the measurement is above the background
    noise; by default the project's measurement's (attach_measurement reads
    it from the IR's noise sidecar), None = no limit. Outside it every mode
    treats the response as a dead zone, like the speaker's roll-off.

    `correct_hz` (lo, hi; None = no limit) is the range the user wants
    corrected: it narrows `valid_hz`, so every mode leaves the rest at 0 dB
    exactly as it leaves a dead zone, and the fit is still judged over the
    whole range, so a filter cannot spill past the edges unnoticed (a high
    shelf at 250 Hz would change all of the treble). The GUI's default is
    20-300 Hz: below the transition region, where a single-point
    measurement can be equalised (Toole, 3rd ed. 12.2.3: 200-400 Hz in
    domestic rooms, 13.2.3: about 300-400 Hz; thesis/literatura_analiza.md).

    `transition_hz` (None or 0 = off) limits the filters above the room's
    transition frequency to Q <= `above_max_q` and `above_max_boost` dB of
    boost (parametric.solve_parametric_filters). `notch_depth` (parametric
    mode; MODE_NOTCH_DEPTH, off by default) leaves narrow dips alone as the
    fir mode does; they are listed in ``auto.notches``.
    """
    target = settings.pop("target", None)
    mode = settings.pop("mode", None) or "parametric"
    if mode not in AUTO_MODES:
        raise ValueError(f"mode must be one of {AUTO_MODES}, got {mode!r}")
    valid = settings.pop("valid_hz", "project")
    if valid == "project":
        valid = (project.get("measurement") or {}).get("valid_hz")
    valid = [float(valid[0]), float(valid[1])] if valid else None
    correct = settings.pop("correct_hz", None)
    correct = [float(correct[0]), float(correct[1])] if correct else None
    if correct:
        if not 0 < correct[0] < correct[1]:
            raise ValueError(f"correct_hz must be 0 < lo < hi, got {correct}")
        v = valid or [0.0, float("inf")]
        valid = [max(v[0], correct[0]), min(v[1], correct[1])]
        if not valid[0] < valid[1]:
            raise ValueError(f"correct_hz {correct} is outside the measured range {v}")
    settings["correct_hz"] = correct
    if mode in FIR_ONLY_MODES:
        return _fit_fir_only(project, mode, freqs, magnitude_db, target, settings, valid)
    project["auto"].pop("notches", None)
    fir_mode = mode == "hybrid"
    if fir_mode:
        settings.pop("notch_depth", None)     # the residual is fitted as it is
    s = {"mode": mode,
         "filters": HYBRID_FILTERS if fir_mode else parametric.DEFAULT_FILTERS,
         "max_gain": parametric.MAX_GAIN_DB,
         "harman": False, "harman_blend": 0.5,
         "q_range": list(HYBRID_Q_RANGE if fir_mode else parametric.DEFAULT_Q_RANGE),
         "freq_range": list(parametric.DEFAULT_FREQ_RANGE),
         "fir_max_hz": None, "smoothing": MODE_SMOOTHING[mode],
         "min_dip": parametric.MIN_DIP_DB,
         "transition_hz": None, "above_max_q": parametric.ABOVE_TRANSITION_MAX_Q,
         "above_max_boost": parametric.ABOVE_TRANSITION_MAX_BOOST_DB,
         "correct_hz": None}
    if not fir_mode:
        s["notch_depth"] = MODE_NOTCH_DEPTH[mode]
    s.update({k: v for k, v in settings.items() if v is not None})
    s["target"] = target.to_dict() if target is not None else None
    s["valid_hz"] = valid
    broad_db = magnitude_db
    if fir_mode:
        _, broad_db = measurement.smooth_octave(np.asarray(freqs, dtype=float),
                                                np.asarray(magnitude_db, dtype=float),
                                                fraction=HYBRID_BROAD_SMOOTHING)
    curve = parametric.compute_parametric_correction(
        freqs, broad_db, n_filters=int(s["filters"]),
        q_range=tuple(s["q_range"]), freq_range=tuple(s["freq_range"]),
        max_gain_db=float(s["max_gain"]), use_harman_target=bool(s["harman"]),
        harman_blend=float(s["harman_blend"]), auto_preamp=False,
        sample_rate=float(project["sample_rate"]), target=target,
        min_dip_db=None if s["min_dip"] in (None, 0) else float(s["min_dip"]),
        valid_hz=valid,
        transition_hz=float(s["transition_hz"]) if s["transition_hz"] else None,
        above_max_q=float(s["above_max_q"]), above_max_boost_db=float(s["above_max_boost"]),
        notch_depth_db=float(s.get("notch_depth") or 0))
    project["auto"]["settings"] = s
    if curve.notches:
        project["auto"]["notches"] = [list(n) for n in curve.notches]
    project["auto"]["filters"] = [
        make_filter(t, fc, q, g)
        for fc, q, g, t in zip(curve.fc_hz, curve.q, curve.gains_db, curve.type_list())]
    if fir_mode:
        project["auto"]["residual"] = {"points": _residual_points(
            project["auto"]["filters"], freqs, magnitude_db, s, target,
            float(project["sample_rate"]))}
    else:
        project["auto"].pop("residual", None)
    return project


def _fit_fir_only(project: Dict, mode: str, freqs: np.ndarray, magnitude_db: np.ndarray,
                  target: Optional[TargetCurve], settings: Dict,
                  valid: Optional[List[float]] = None) -> Dict:
    """The "fir" and "inverse" auto layers: no filters, the whole correction
    as the residual (an FIR in the engine, a GraphicEQ line in Equalizer APO).

    It is the measured response (smoothed as `smoothing` says: 1/12 octave
    for "fir", 1/24 for "inverse", or "none", the raw response, which only
    makes sense to show why the others smooth) flipped around the target:
    what `_target_curve` wants, which is
    already faded to 0 outside the speaker's range (flatten.passband) so a
    roll-off or a dead zone is never boosted, with boosts limited to
    `max_gain` and cuts to INVERSE_MAX_CUT_DB. The preamp (layers.preamp_db)
    then takes the largest boost, so nothing clips.

    Narrow notches (find_notches, `notch_depth` dB deep: NOTCH_DEPTH_DB for
    "fir", 0 = off for "inverse") are not filled: the fit sees the broad
    level there, so the dip is filled only as far as its surroundings ask.
    They are listed in ``auto.notches`` as [lo_hz, hi_hz, depth_db].
    """
    s = {"mode": mode, "filters": 0, "max_gain": parametric.MAX_GAIN_DB,
         "max_cut": INVERSE_MAX_CUT_DB, "harman": False, "harman_blend": 0.5,
         "q_range": list(parametric.DEFAULT_Q_RANGE),
         "freq_range": list(parametric.DEFAULT_FREQ_RANGE), "fir_max_hz": None,
         "smoothing": MODE_SMOOTHING[mode], "notch_depth": MODE_NOTCH_DEPTH[mode],
         "correct_hz": None}
    s.update({k: v for k, v in settings.items() if v is not None and k in s})
    s["target"] = target.to_dict() if target is not None else None
    s["valid_hz"] = valid
    from .flatten import passband
    notches, fitted = find_notches(freqs, magnitude_db, float(s["notch_depth"] or 0),
                                   band=passband(np.asarray(freqs, dtype=float),
                                                 np.asarray(magnitude_db, dtype=float),
                                                 valid_hz=valid))
    project["auto"]["settings"] = s
    project["auto"]["filters"] = []
    project["auto"]["notches"] = [list(n) for n in notches]
    project["auto"]["residual"] = {"points": _residual_points(
        [], freqs, fitted, s, target, float(project["sample_rate"]),
        max_cut=float(s["max_cut"]))}
    return project


def _residual_points(broad: List[Dict], freqs: np.ndarray, magnitude_db: np.ndarray,
                     s: Dict, target: Optional[TargetCurve], sr: float,
                     max_cut: Optional[float] = None) -> List[List[float]]:
    """What the broad filters leave of the wanted correction, as curve points."""
    lo, hi = (float(x) for x in s["freq_range"])
    hi = min(hi, float(s["fir_max_hz"] or hi), 0.45 * sr)
    lo = max(lo, measurement_floor_hz(freqs))
    if not hi > lo * 2 ** (2 * RESIDUAL_TAPER_OCT):
        return []
    n = int(math.ceil(math.log2(hi / lo) * RESIDUAL_POINTS_PER_OCTAVE)) + 1
    grid = np.geomspace(lo, hi, n)
    valid = s.get("valid_hz")
    want = _target_curve(grid, np.asarray(freqs, dtype=float), np.asarray(magnitude_db, dtype=float),
                         bool(s["harman"]), float(s["harman_blend"]), target, valid_hz=valid)
    have = np.zeros_like(grid)
    for f in broad:
        have += filter_response_db(grid, f, sr)
    r = want - have
    # Level is not shape; the preamp takes it. Centred over the speaker's own
    # range only: centring over the dead zones too moved them by the mean
    # (-1.8 dB below 46 Hz on a 2026-11-30 inverse fit).
    from .flatten import passband
    p_lo, p_hi = passband(np.asarray(freqs, dtype=float), np.asarray(magnitude_db, dtype=float),
                          valid_hz=valid)
    inside = (grid >= p_lo) & (grid <= p_hi)
    mean = np.mean(r[inside]) if np.any(inside) else np.mean(r)
    # ... and blended out over RESIDUAL_TAPER_OCT past each edge, so a dead
    # zone keeps the 0 dB its target has instead of a step of -mean.
    # At an edge the user chose (correct_hz) the blend runs inside it instead,
    # so nothing outside the chosen range changes, not even the level.
    e_lo, e_hi = p_lo, p_hi
    c = s.get("correct_hz")
    if c:
        if p_lo <= float(c[0]) * 1.0001:
            e_lo = p_lo * 2 ** RESIDUAL_TAPER_OCT
        if p_hi >= float(c[1]) * 0.9999:
            e_hi = p_hi / 2 ** RESIDUAL_TAPER_OCT
    past = np.maximum(np.log2(e_lo / grid), np.log2(grid / e_hi))
    r -= mean * np.clip(1.0 - np.maximum(past, 0.0) / RESIDUAL_TAPER_OCT, 0.0, 1.0)
    m = float(s["max_gain"])
    r = np.clip(r, -(m if max_cut is None else float(max_cut)), m)
    # Raised-cosine taper in log-f over RESIDUAL_TAPER_OCT at each end, so the
    # curve is 0 dB at lo and hi and stays 0 past them (curves hold their ends).
    octs = np.log2(grid / lo)
    span = math.log2(hi / lo)
    edge = np.minimum(octs, span - octs) / RESIDUAL_TAPER_OCT
    r *= np.where(edge >= 1.0, 1.0, 0.5 - 0.5 * np.cos(np.pi * np.clip(edge, 0.0, 1.0)))
    return [[round(float(h), 2), round(float(d), 3)] for h, d in zip(grid, r)]


def measurement_floor_hz(freqs: np.ndarray) -> float:
    """Lowest frequency the correction target is defined at (flatten.MIN_FREQ_HZ or the data's)."""
    from .flatten import MIN_FREQ_HZ
    f = np.asarray(freqs, dtype=float)
    usable = f[f >= MIN_FREQ_HZ]
    return float(usable[0]) if usable.size else float(MIN_FREQ_HZ)


def project_target(project: Dict) -> Optional[TargetCurve]:
    """The target curve the auto layer was fitted to, or None (flat / Harman)."""
    t = (project.get("auto", {}).get("settings") or {}).get("target")
    return TargetCurve.from_dict(t) if t else None


def attach_measurement(project: Dict, ir_path: str, channel: int = 0,
                       mic_cal: Optional[str] = None, fraction: float = 1 / 3,
                       smoothing=None, min_snr_db: Optional[float] = measurement.DEFAULT_MIN_SNR_DB):
    """Load an IR (with optional mic calibration), store its view in the project.

    Returns (freqs, smoothed_db) at full resolution, for fit_auto. What is
    stored is a 1 kHz-referenced copy on a 400-point log grid -- enough to
    plot "measured" and "predicted" without the WAV.

    If the IR has a noise sidecar (measurement.load_snr: the silence recorded
    before the take), its signal-to-noise ratio is stored too, and "valid_hz"
    is where that is at least `min_snr_db` (measurement.snr_range); fit_auto
    leaves the rest alone. `min_snr_db` None or 0 ignores the sidecar.
    """
    freqs, mag, sr = measurement.load_impulse_response(ir_path, channel)
    if mic_cal:
        mag = measurement.apply_calibration(freqs, mag, measurement.load_calibration(mic_cal))
    if smoothing is not None:
        freqs, sm = measurement.smooth(freqs, mag, smoothing)
    else:
        freqs, sm = measurement.smooth_octave(freqs, mag, fraction=fraction)
    grid = display_grid(sr)
    ref = float(np.interp(1000.0, freqs, sm))
    project["measurement"] = {
        "ir": ir_path, "channel": int(channel), "mic_cal": mic_cal,
        "ir_sample_rate": int(sr),
        "freqs": [round(float(x), 2) for x in grid],
        "magnitude_db": [round(float(v), 3) for v in np.interp(grid, freqs, sm) - ref],
        "valid_hz": None,
    }
    snr = measurement.load_snr(ir_path) if min_snr_db else None
    if snr is not None:
        lo, hi = measurement.snr_range(snr["freqs"], snr["snr_db"], float(min_snr_db))
        project["measurement"]["snr"] = {
            "freqs": [round(float(x), 2) for x in grid],
            "snr_db": [round(float(v), 2) for v in
                       np.interp(np.log10(grid), np.log10(snr["freqs"]), snr["snr_db"])],
            "min_snr_db": float(min_snr_db)}
        project["measurement"]["valid_hz"] = [round(lo, 1), round(hi, 1)]
    return freqs, sm


def display_grid(sr: float, points: int = 400) -> np.ndarray:
    return np.logspace(np.log10(20.0), np.log10(min(20000.0, sr / 2 * 0.95)), points)


# -- Export ------------------------------------------------------------------

def _filter_lines(f: Dict) -> List[str]:
    """Equalizer APO line(s) for one filter, in its own spelling (curvegen.filters.eqapo_lines)."""
    return filters.eqapo_lines(f, _format_hz)


def _graphiceq_line(points: Sequence[Sequence[float]]) -> str:
    """``GraphicEQ: f g; f g; ...`` -- frequencies via _format_hz, never three decimals."""
    return "GraphicEQ: " + "; ".join(f"{_format_hz(h)} {float(d):.2f}" for h, d in points)


def render_eqapo(project: Dict, comment: str = "") -> str:
    """The combined Equalizer APO config: one Preamp, then each layer's filters.

    Disabled layers are left out; a disabled filter inside an enabled
    auto/user layer is written as ``Filter: OFF`` so it stays visible in the
    file. Graphic bands at 0 dB are not written.
    """
    validate(project)
    lines = _comment_lines(comment)
    lines.append(f"Preamp: {preamp_db(project):.2f} dB")
    titles = {"auto": "Auto-EQ (best fit to the measurement)",
              "graphic": f"Graphic EQ, {project['graphic']['bands']} ISO bands",
              "user": "User parametric EQ"}
    for name in LAYERS:
        layer = project[name]
        if not layer.get("enabled", True):
            continue
        if name == "curve":
            if layer["points"]:
                lines.append("")
                lines.append(f"# Curve{': ' + layer['name'] if layer.get('name') else ''} "
                             f"({len(layer['points'])} points)")
                lines.append(_graphiceq_line(layer["points"]))
            continue
        fl = graphic_filters(project) if name == "graphic" else layer["filters"]
        if fl:
            lines.append("")
            lines.append(f"# {titles[name]}")
            for f in fl:
                lines.extend(_filter_lines(f))
        residual = auto_residual_points(project) if name == "auto" else []
        if residual:
            lines.append("")
            lines.append(f"# Auto-EQ, precise part ({len(residual)} points; an FIR in this "
                         f"project's engine)")
            lines.append(_graphiceq_line(residual))
    return "\n".join(lines) + "\n"


#: Longest list engine_filters may return: DSP::FilterBank::kMaxFilters.
MAX_ENGINE_FILTERS = 128


def engine_filters(project: Dict) -> List[Dict]:
    """The combined chain as one flat filter list, for this project's engine.

    Every filter is an engine biquad: a corner shelf (LS / HS) becomes the
    LSC / HSC it is and a steep LP / HP its Butterworth sections, exactly as
    Equalizer APO builds them. The same filters, in the same order, as
    ``render_eqapo`` writes: disabled
    layers are left out, a disabled filter inside an enabled auto/user layer
    stays in the list with ``enabled: false``, and graphic bands at 0 dB are
    not included. Raises if the list is longer than MAX_ENGINE_FILTERS.
    """
    validate(project)
    out: List[Dict] = []
    for name in LAYERS:
        layer = project[name]
        if name == "curve" or not layer.get("enabled", True):
            continue
        fl = graphic_filters(project) if name == "graphic" else layer["filters"]
        for f in fl:
            out.extend(filters.expand(f))
    if len(out) > MAX_ENGINE_FILTERS:
        raise ValueError(f"the project has {len(out)} filters; the engine takes at most "
                         f"{MAX_ENGINE_FILTERS} (fewer auto-EQ filters or a smaller graphic "
                         f"band set will fit)")
    return out


def engine_fir(project: Dict) -> Optional[List[float]]:
    """The curve layer plus the auto residual as minimum-phase FIR taps at the
    project's rate, or None if both are empty / off."""
    validate(project)
    pts = fir_points(project)
    if not pts:
        return None
    return [float(x) for x in fir.minimum_phase_fir(pts, float(project["sample_rate"]))]


def write_eqapo(project: Dict, path: str, comment: str = "") -> None:
    with open(path, "w", encoding="ascii", newline="\n") as f:
        f.write(render_eqapo(project, comment))


def correction_spans(project: Dict) -> List[Dict]:
    """What the auto-EQ leaves alone, as shaded plot spans.

    "dead": below and above the speaker's range (flatten.passband: its own
    roll-off, and where the measurement was not `min_snr` above the
    background noise, ``measurement.valid_hz``). "notch": the narrow dips
    the inverse mode did not fill (``auto.notches``). Empty without a
    measurement.
    """
    m = project.get("measurement")
    if not m or not m.get("freqs"):
        return []
    from .flatten import passband
    f = np.asarray(m["freqs"], dtype=float)
    db = np.asarray(m["magnitude_db"], dtype=float)
    lo, hi = passband(f, db, valid_hz=m.get("valid_hz"))
    why = "below the noise / roll-off" if m.get("valid_hz") else "roll-off"
    spans = []
    if lo > f[0]:
        spans.append({"x0": float(f[0]), "x1": float(lo), "kind": "dead",
                      "label": f"not corrected ({why})"})
    if hi < f[-1]:
        spans.append({"x0": float(hi), "x1": float(f[-1]), "kind": "dead",
                      "label": f"not corrected ({why})"})
    for n_lo, n_hi, depth in project.get("auto", {}).get("notches", []):
        spans.append({"x0": float(n_lo), "x1": float(n_hi), "kind": "notch",
                      "label": f"notch left alone ({depth:.0f} dB)"})
    return spans


def plot_report(project: Dict) -> Dict:
    """A GUI report (tools/report.py schema "eq-livetest-report/1", kind "layers").

    Plot 1: each layer, their sum (with preamp), and -- when the project has a
    measurement -- the measured response and the predicted result (measured +
    sum, preamp excluded so it stays on the measurement's 1 kHz reference).
    """
    sr = float(project["sample_rate"])
    m = project.get("measurement")
    grid = np.asarray(m["freqs"]) if m else display_grid(sr)
    series = []
    names = {"auto": "Auto-EQ", "graphic": "Graphic EQ", "user": "User EQ", "curve": "Curve"}
    for name in LAYERS:
        series.append({"name": names[name], "x": grid, "y": layer_response_db(project, name, grid),
                       "style": "dotted"})
    total = total_response_db(project, grid)
    pre = preamp_db(project)
    series.append({"name": "Sum of layers", "x": grid, "y": total, "style": "solid"})
    plots = [{"title": "EQ layers", "x_label": "Frequency (Hz)", "y_label": "Gain (dB)",
              "log_x": True, "series": series}]
    spans = correction_spans(project)
    if spans:
        plots[0]["spans"] = spans
    summary = [f"Preamp {pre:+.2f} dB ({'auto' if project.get('preamp_db', 'auto') == 'auto' else 'fixed'})",
               f"Filters: auto {len(layer_filters(project, 'auto'))}, "
               f"graphic {len(layer_filters(project, 'graphic'))}, "
               f"user {len(layer_filters(project, 'user'))}, "
               f"curve points {len(curve_points(project))}"
               + (f", auto residual points {len(auto_residual_points(project))}"
                  if auto_residual_points(project) else "")]
    data = {"preamp_db": pre, "bands": project["graphic"]["bands"],
            "band_hz": ISO_BANDS[project["graphic"]["bands"]]}
    target = project_target(project)
    if target is not None:
        summary.append(f"Target: {target.name} ({len(target.hz)} points)")
        data["target"] = target.name
    if m:
        meas = np.asarray(m["magnitude_db"], dtype=float)
        pred = meas + total
        series2 = [{"name": "Measured", "x": grid, "y": meas, "style": "dashed"},
                   {"name": "Predicted with EQ", "x": grid, "y": pred, "style": "solid"}]
        if target is not None:
            series2.append({"name": f"Target ({target.name})", "x": grid,
                            "y": target.at(grid), "style": "dotted"})
        plot2 = {"title": "Measured and predicted", "x_label": "Frequency (Hz)",
                 "y_label": "Level (dB, 1 kHz = 0)", "log_x": True, "series": series2}
        if spans:
            plot2["spans"] = spans
        if target is None:
            plot2["hlines"] = [{"y": 0.0, "label": "flat"}]
        plots.append(plot2)
        band = (grid >= 100) & (grid <= 10000)

        def rms(dev):
            return float(np.sqrt(np.mean((dev[band] - dev[band].mean()) ** 2)))

        rms_before, rms_after = rms(meas), rms(pred)
        summary.append(f"Deviation from flat, 100 Hz-10 kHz (RMS, level removed): "
                       f"measured {rms_before:.2f} dB, predicted {rms_after:.2f} dB")
        data.update(rms_measured_db=rms_before, rms_predicted_db=rms_after)
        if target is not None:
            tb = rms(deviation_db(grid, meas, target))
            ta = rms(deviation_db(grid, pred, target))
            summary.append(f"Deviation from the target, 100 Hz-10 kHz (RMS, level removed): "
                           f"measured {tb:.2f} dB, predicted {ta:.2f} dB")
            data.update(rms_measured_vs_target_db=tb, rms_predicted_vs_target_db=ta)
        snr = m.get("snr")
        if snr:
            thr = float(snr.get("min_snr_db", measurement.DEFAULT_MIN_SNR_DB))
            plots.append({"title": "Signal-to-noise ratio of the measurement "
                                   "(silence recorded before the take)",
                          "x_label": "Frequency (Hz)", "y_label": "SNR (dB)", "log_x": True,
                          "series": [{"name": "speaker above the background", "x": snr["freqs"],
                                      "y": snr["snr_db"], "style": "solid"}],
                          "hlines": [{"y": thr, "label": f"dead zone below {thr:g} dB"}]})
        if m.get("valid_hz"):
            lo, hi = m["valid_hz"]
            summary.append(f"Above the noise ({snr.get('min_snr_db', '?') if snr else '?'} dB SNR): "
                           f"{lo:.0f} Hz - {hi / 1000:.1f} kHz; outside it the auto-EQ "
                           "corrects nothing")
            data["valid_hz"] = [lo, hi]
        for n_lo, n_hi, depth in project.get("auto", {}).get("notches", []):
            summary.append(f"Notch left alone: {n_lo:.0f}-{n_hi:.0f} Hz, {depth:.1f} dB deep "
                           "(boost cannot fill a cancellation)")
    return {"schema": "eq-livetest-report/1", "kind": "layers", "title": "EQ layers",
            "verdict": "info", "summary": summary, "criteria": [], "plots": plots,
            "files": {}, "data": data}


def write_report(report: Dict, path: str) -> None:
    """Write a report as strict ASCII JSON (NaN -> null), like tools/report.py."""
    def clean(v):
        if isinstance(v, dict):
            return {str(k): clean(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [clean(x) for x in v]
        if hasattr(v, "tolist"):
            return clean(v.tolist())
        if isinstance(v, float):
            return v if math.isfinite(v) else None
        return v
    with open(path, "w", encoding="ascii", newline="\n") as f:
        json.dump(clean(copy.deepcopy(report)), f, ensure_ascii=True, allow_nan=False, indent=1)
