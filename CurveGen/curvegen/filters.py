"""
filters.py -- The filter types an EQ project and the engine use, and how each
one is spelled to and read from Equalizer APO.

Two levels
----------
*Engine types* are single biquads: what ``DSP::FilterBank`` runs, what the
daemon's ``set_filters`` and a version-2 preset carry, and what Equalizer
APO's ``Filter:`` command builds internally (its filters/BiQuad.cpp; the
formulas in ``coeffs`` are transcribed from that file):

    PK   peaking                 Fc, Gain, Q
    LSC  low shelf, centre Fc    Fc, Gain, Q
    HSC  high shelf, centre Fc   Fc, Gain, Q
    LP   low-pass, 12 dB/oct     Fc, Q (0.7071 = Butterworth)
    HP   high-pass, 12 dB/oct    Fc, Q
    BP   band-pass, 0 dB at Fc   Fc, Q
    NO   notch                   Fc, Q
    AP   all-pass                Fc, Q

Only PK and the shelves use the gain, as in Equalizer APO.

*Project types* add what a user asks for that is more than one biquad or a
different parameterisation of one; ``expand`` turns each into engine
filters, so a project means the same thing on both hosts:

    LS / HS   shelf by its *corner* frequency and a slope in dB/oct
              (``slope_db``, up to 12; Equalizer APO's "LS 12dB" / "LS 6dB").
              One LSC / HSC biquad, Fc moved to the centre and the slope
              turned into a Q, exactly as Equalizer APO's BiQuadFilter does.
    LP / HP   with ``slope_db`` 24, 36 or 48: a Butterworth low/high-pass of
              that order, as 2, 3 or 4 biquads with the Butterworth Qs (the
              filter's own Q is then not used). 12 is the single biquad.

Equalizer APO's ``Filter:`` syntax is read by ``parse_eqapo_filter`` with the
rules of its BiQuadFilterFactory: PEQ / Modal mean PK, LPQ / HPQ mean LP /
HP, Q defaults to 0.7071 for LP / HP / BP and 30 for NO, a shelf with no Q or
slope has S = 0.9 at its centre frequency, "LSC x dB" is S = x / 12, and
"BW Oct" is a bandwidth (kept as ``bw_oct``: its Q depends on the rate, see
``q_from_bandwidth``). A ``Fc`` with a point and exactly three digits is a
thousands separator to Equalizer APO (``eqapo_freq``).
"""
from __future__ import annotations

import math
import re
from typing import Dict, List, Optional, Sequence

import numpy as np

ENGINE_TYPES = ("PK", "LSC", "HSC", "LP", "HP", "BP", "NO", "AP")
PROJECT_TYPES = ENGINE_TYPES + ("LS", "HS")
GAIN_TYPES = ("PK", "LSC", "HSC", "LS", "HS")
#: Slopes an LP / HP may have, in dB/oct (Butterworth order slope / 6).
PASS_SLOPES = (12, 24, 36, 48)
#: Steepest corner shelf: S = 1, Equalizer APO's "12dB".
MAX_SHELF_SLOPE_DB = 12.0
BUTTERWORTH_Q = 1.0 / math.sqrt(2.0)
NOTCH_DEFAULT_Q = 30.0
SHELF_DEFAULT_S = 0.9


# -- Biquads -----------------------------------------------------------------

def coeffs(ftype: str, fc: float, q: float, gain_db: float, sr: float):
    """One engine biquad, normalised to a0 = 1: (b0, b1, b2, a1, a2).

    Equalizer APO's BiQuad.cpp, Q form of alpha. DSP::FilterBank's
    DesignBiquad computes the same thing in C++.
    """
    A = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * fc / sr
    cw, sw = math.cos(w0), math.sin(w0)
    alpha = sw / (2.0 * q)
    if ftype == "PK":
        b0, b1, b2 = 1 + alpha * A, -2 * cw, 1 - alpha * A
        a0, a1, a2 = 1 + alpha / A, -2 * cw, 1 - alpha / A
    elif ftype in ("LSC", "HSC"):
        s = 2 * math.sqrt(A) * alpha
        if ftype == "LSC":
            b0 = A * ((A + 1) - (A - 1) * cw + s)
            b1 = 2 * A * ((A - 1) - (A + 1) * cw)
            b2 = A * ((A + 1) - (A - 1) * cw - s)
            a0 = (A + 1) + (A - 1) * cw + s
            a1 = -2 * ((A - 1) + (A + 1) * cw)
            a2 = (A + 1) + (A - 1) * cw - s
        else:
            b0 = A * ((A + 1) + (A - 1) * cw + s)
            b1 = -2 * A * ((A - 1) + (A + 1) * cw)
            b2 = A * ((A + 1) + (A - 1) * cw - s)
            a0 = (A + 1) - (A - 1) * cw + s
            a1 = 2 * ((A - 1) - (A + 1) * cw)
            a2 = (A + 1) - (A - 1) * cw - s
    elif ftype == "LP":
        b0, b1, b2 = (1 - cw) / 2, 1 - cw, (1 - cw) / 2
        a0, a1, a2 = 1 + alpha, -2 * cw, 1 - alpha
    elif ftype == "HP":
        b0, b1, b2 = (1 + cw) / 2, -(1 + cw), (1 + cw) / 2
        a0, a1, a2 = 1 + alpha, -2 * cw, 1 - alpha
    elif ftype == "BP":
        b0, b1, b2 = alpha, 0.0, -alpha
        a0, a1, a2 = 1 + alpha, -2 * cw, 1 - alpha
    elif ftype == "NO":
        b0, b1, b2 = 1.0, -2 * cw, 1.0
        a0, a1, a2 = 1 + alpha, -2 * cw, 1 - alpha
    elif ftype == "AP":
        b0, b1, b2 = 1 - alpha, -2 * cw, 1 + alpha
        a0, a1, a2 = 1 + alpha, -2 * cw, 1 - alpha
    else:
        raise ValueError(f"engine filter type must be one of {ENGINE_TYPES}, got {ftype!r}")
    return b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0


def biquad_response_db(freqs: Sequence[float], ftype: str, fc: float, q: float,
                       gain_db: float, sr: float) -> np.ndarray:
    """Magnitude (dB) of one engine biquad at `freqs`."""
    freqs = np.asarray(freqs, dtype=float)
    b0, b1, b2, a1, a2 = coeffs(ftype, fc, q, gain_db, sr)
    z = np.exp(-1j * 2 * np.pi * freqs / sr)
    h = (b0 + b1 * z + b2 * z * z) / (1 + a1 * z + a2 * z * z)
    return 20 * np.log10(np.maximum(np.abs(h), 1e-12))


# -- Conversions Equalizer APO makes -----------------------------------------

def shelf_q_from_slope(s: float, gain_db: float) -> float:
    """The Q of a shelf given by its slope parameter S (RBJ; S = 1 is 12 dB/oct)."""
    A = 10.0 ** (gain_db / 40.0)
    x = (A + 1.0 / A) * (1.0 / s - 1.0) + 2.0
    if not (s > 0 and x > 0):
        raise ValueError(f"shelf slope S {s:g} is too steep for {gain_db:g} dB")
    return 1.0 / math.sqrt(x)


def shelf_slope_from_q(q: float, gain_db: float) -> float:
    """S of a shelf given by Q (BiQuadFilter.cpp's inverse of shelf_q_from_slope)."""
    A = 10.0 ** (gain_db / 40.0)
    return 1.0 / ((1.0 / (q * q) - 2.0) / (A + 1.0 / A) + 1.0)


def corner_to_centre(fc: float, gain_db: float, s: float, low: bool) -> float:
    """The centre Fc of a shelf whose corner is `fc` (BiQuadFilter.cpp, "for DCX2496")."""
    factor = 10.0 ** (abs(gain_db) / 80.0 / s)
    return fc * factor if low else fc / factor


def q_from_bandwidth(bw_oct: float, fc: float, sr: float) -> float:
    """The Q equivalent to Equalizer APO's "BW Oct" at this rate.

    BiQuad.cpp's bandwidth form is alpha = sin(w) sinh(ln2/2 * BW * w / sin(w)),
    so the Q it amounts to depends on Fc and the sample rate.
    """
    w = 2.0 * math.pi * fc / sr
    return 1.0 / (2.0 * math.sinh(math.log(2.0) / 2.0 * bw_oct * w / math.sin(w)))


def butterworth_qs(order: int) -> List[float]:
    """Q of each biquad of an even-order Butterworth filter, lowest Q first."""
    if order < 2 or order % 2:
        raise ValueError(f"Butterworth order must be even and >= 2, got {order}")
    return sorted(1.0 / (2.0 * math.cos((2 * k - 1) * math.pi / (2 * order)))
                  for k in range(1, order // 2 + 1))


# -- Project filters ----------------------------------------------------------

def slope_of(f: Dict) -> Optional[float]:
    """The filter's slope in dB/oct: its ``slope_db``, the type's default, or None."""
    t = f["type"]
    if t in ("LP", "HP"):
        return float(f.get("slope_db") or 12)
    if t in ("LS", "HS"):
        return float(f.get("slope_db") or MAX_SHELF_SLOPE_DB)
    return None


def validate_slope(f: Dict) -> None:
    t, s = f["type"], f.get("slope_db")
    if s is None:
        return
    s = float(s)
    if t in ("LP", "HP"):
        if s not in PASS_SLOPES:
            raise ValueError(f"{t} slope must be one of {PASS_SLOPES} dB/oct, got {s:g}")
    elif t in ("LS", "HS"):
        if not (0 < s <= MAX_SHELF_SLOPE_DB):
            raise ValueError(f"{t} slope must be above 0 and at most {MAX_SHELF_SLOPE_DB:g} dB/oct, "
                             f"got {s:g}")
    else:
        raise ValueError(f"{t} has no slope (only LP, HP, LS and HS do)")


def expand(f: Dict) -> List[Dict]:
    """The engine biquads one project filter is (one, except steep LP / HP).

    Each comes back as {"type", "fc", "q", "gain_db", "enabled"} with an
    engine type; ``enabled`` is the filter's own.
    """
    t = f["type"]
    fc, q, g = float(f["fc"]), float(f["q"]), float(f["gain_db"])
    on = bool(f.get("enabled", True))
    if t in ("LS", "HS"):
        s = slope_of(f) / 12.0
        return [{"type": "LSC" if t == "LS" else "HSC",
                 "fc": corner_to_centre(fc, g, s, low=(t == "LS")),
                 "q": shelf_q_from_slope(s, g), "gain_db": g, "enabled": on}]
    if t in ("LP", "HP") and slope_of(f) > 12:
        return [{"type": t, "fc": fc, "q": bq, "gain_db": 0.0, "enabled": on}
                for bq in butterworth_qs(int(slope_of(f)) // 6)]
    if t not in ENGINE_TYPES:
        raise ValueError(f"filter type must be one of {PROJECT_TYPES}, got {t!r}")
    return [{"type": t, "fc": fc, "q": q, "gain_db": g if t in GAIN_TYPES else 0.0, "enabled": on}]


def response_db(freqs: Sequence[float], f: Dict, sr: float) -> np.ndarray:
    """Magnitude (dB) of one project filter at `freqs`; 0 if it is disabled."""
    freqs = np.asarray(freqs, dtype=float)
    if not f.get("enabled", True):
        return np.zeros_like(freqs)
    if f["type"] in GAIN_TYPES and float(f["gain_db"]) == 0.0:
        return np.zeros_like(freqs)          # an identity, exactly
    total = np.zeros_like(freqs)
    for e in expand(f):
        total += biquad_response_db(freqs, e["type"], e["fc"], e["q"], e["gain_db"], sr)
    return total


# -- Writing Equalizer APO ---------------------------------------------------

def _num(x: float) -> str:
    """A slope or Q, with up to two decimals and never three (see eqapo_freq)."""
    return f"{float(x):.2f}".rstrip("0").rstrip(".")


def eqapo_lines(f: Dict, format_hz) -> List[str]:
    """Equalizer APO ``Filter:`` line(s) for one project filter.

    Corner shelves and steep LP / HP use Equalizer APO's own spellings where
    it has one, so the file reads the way the user drew it: "LS 12dB",
    "HS 6dB" and so on, and one "LPQ ... Q" line per Butterworth section.
    `format_hz` is eqapo_export._format_hz (never three decimals).
    """
    state = "ON" if f.get("enabled", True) else "OFF"
    t, fc, q, g = f["type"], float(f["fc"]), float(f["q"]), float(f["gain_db"])
    hz = format_hz(fc)
    if t in ("PK", "LSC", "HSC"):
        return [f"Filter: {state} {t} Fc {hz} Hz Gain {g:.2f} dB Q {q:.2f}"]
    if t in ("LS", "HS"):
        return [f"Filter: {state} {t} {_num(slope_of(f))}dB Fc {hz} Hz Gain {g:.2f} dB"]
    if t in ("LP", "HP"):
        if slope_of(f) <= 12:
            return [f"Filter: {state} {t}Q Fc {hz} Hz Q {_q(q)}"]
        sections = expand(f)
        return [f"# {t} {_num(slope_of(f))} dB/oct Butterworth at {hz} Hz: "
                f"{len(sections)} sections"] + \
               [f"Filter: {state} {t}Q Fc {hz} Hz Q {_q(e['q'])}" for e in sections]
    return [f"Filter: {state} {t} Fc {hz} Hz Q {_q(q)}"]


def _q(x: float) -> str:
    """A Q to four decimals, trailing zeros dropped (Q has no thousands rule; only Fc does)."""
    return f"{float(x):.4f}".rstrip("0").rstrip(".")


# -- Reading Equalizer APO ---------------------------------------------------

_TYPE = re.compile(r"^\s*(ON|OFF)\s+([A-Za-z]+)", re.I)
_FC = re.compile(r"\s+Fc\s*([-+0-9.eE ]+?)\s*H\s*z", re.I)
_GAIN = re.compile(r"\s+Gain\s*([-+0-9.eE]+)\s*dB", re.I)
_Q = re.compile(r"\s+Q\s*([-+0-9.eE]+)", re.I)
_BW = re.compile(r"\s+BW\s+Oct\s*([-+0-9.eE]+)", re.I)
_SLOPE = re.compile(r"^\s*([-+0-9.eE]+)\s*dB", re.I)
_NAMES = {"PK": "PK", "PEQ": "PK", "MODAL": "PK", "LP": "LP", "LPQ": "LP", "HP": "HP",
          "HPQ": "HP", "BP": "BP", "NO": "NO", "AP": "AP", "LS": "LS", "LSC": "LSC",
          "HS": "HS", "HSC": "HSC"}


def eqapo_freq(text: str) -> float:
    """How Equalizer APO reads an Fc (BiQuadFilterFactory::getFreq).

    Room EQ Wizard writes 8 kHz as "8.000", so a point followed by exactly
    three digits is a thousands separator: "124.426" is 124426 Hz.
    """
    s = text.replace(" ", "")
    value = float(s)
    if len(s) >= 5 and "e" not in s.lower() and s[-4] == ".":
        value *= 1000.0
    return value


def parse_eqapo_filter(spec: str) -> Dict:
    """One ``Filter:`` command's parameters (the text after the colon), as Equalizer APO reads them.

    Returns an engine-level filter {"type", "fc", "q", "gain_db", "enabled"}
    -- corner shelves and slopes already converted -- plus ``"bw_oct"`` when
    the line gave a bandwidth instead of a Q (resolve it with
    ``q_from_bandwidth`` once the rate is known). Raises ValueError on
    anything Equalizer APO would refuse and on IIR, which is not a biquad
    this project models.
    """
    m = _TYPE.match(spec)
    if not m:
        raise ValueError(f"not a filter: {spec.strip()!r}")
    state, name = m.group(1).upper(), m.group(2).upper()
    if name not in _NAMES:
        raise ValueError(f"filter type {m.group(2)!r} is not supported")
    t = _NAMES[name]
    rest = spec[m.end():]

    fm = _FC.search(rest)
    if not fm:
        raise ValueError(f"no Fc in {spec.strip()!r}")
    fc = eqapo_freq(fm.group(1))
    gm = _GAIN.search(rest)
    gain = float(gm.group(1)) if gm else 0.0
    if t in GAIN_TYPES and not gm:
        raise ValueError(f"{name} needs a Gain: {spec.strip()!r}")

    shelf = t in ("LS", "LSC", "HS", "HSC")
    q = bw = s = None
    if (qm := _Q.search(rest)) and float(qm.group(1)) != 0.0:
        q = float(qm.group(1))
    if (bm := _BW.search(rest)) and not shelf:      # Equalizer APO ignores BW on shelves
        bw, q = float(bm.group(1)), None
    if shelf and (sm := _SLOPE.match(rest)):
        s, q = float(sm.group(1)) / 12.0, None

    out = {"enabled": state == "ON", "gain_db": gain if t in GAIN_TYPES else 0.0}
    if shelf:
        low = t in ("LS", "LSC")
        corner = t in ("LS", "HS") and (q is not None or s is not None)
        if q is None and s is None:
            s = SHELF_DEFAULT_S                       # centre frequency, not corner
        if s is None:
            s = shelf_slope_from_q(q, gain)
        if corner:
            fc = corner_to_centre(fc, gain, s, low)
        out.update(type="LSC" if low else "HSC", fc=fc,
                   q=q if q is not None else shelf_q_from_slope(s, gain))
        return out
    if q is None and bw is None:
        if t in ("PK", "AP"):
            raise ValueError(f"{name} needs a Q or BW Oct: {spec.strip()!r}")
        q = NOTCH_DEFAULT_Q if t == "NO" else BUTTERWORTH_Q
    out.update(type=t, fc=fc, q=q if q is not None else 0.0)
    if bw is not None:
        out["bw_oct"] = bw
    return out


def resolve_bandwidth(f: Dict, sr: float) -> Dict:
    """`f` with a ``bw_oct`` turned into the Q it amounts to at `sr` (a copy)."""
    if "bw_oct" not in f:
        return f
    g = {k: v for k, v in f.items() if k != "bw_oct"}
    g["q"] = q_from_bandwidth(float(f["bw_oct"]), float(f["fc"]), sr)
    return g
