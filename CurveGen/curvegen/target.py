"""
target.py -- The response a correction aims for: flat, Harman, or your own.

A *target curve* is the shape you want the room to have after correction, in
dB against frequency, at any level. Room EQ Wizard calls the same thing a
target or a house curve; this module reads its file format.

File format (``load_target``)
-----------------------------
One point per line, ``frequency_hz  level_db``, separated by spaces, tabs,
commas or semicolons -- the format REW exports and imports for house curves,
and the one ``measurement.load_calibration`` reads for microphones. Any line
that does not start with two numbers is skipped, which covers ``*`` / ``#`` /
``;`` comments and headers. A comma is a separator, never a decimal mark.

How a target is used
--------------------
The solvers want a *correction*: what the EQ has to add. With a target
``T(f)``, for a measurement ``m(f)``::

    correction(f) = [m(1 kHz) - m(f)] + [T(f) - T(1 kHz)]

so after correction the room reads ``T`` (both sides referenced to 1 kHz,
like every other curve in CurveGen; see ``flatten._target_curve``). The
target's own level does not matter: a file at +80 dB and the same file at
0 dB give the same correction.

Between points the target is interpolated linearly in log-frequency (a
straight line on the usual plot). Outside the file's range it is held at its
first and last value, so a file that stops at 20 kHz or starts at 40 Hz does
not invent a slope it never had.

What it is not
--------------
Not a microphone calibration (that is subtracted from the *measurement*,
``measurement.apply_calibration``) and not an EQ curve to apply directly (the
auto-EQ only approximates a target with its filters, within ``max_gain``).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Optional, Sequence, Tuple

import numpy as np

#: Reference frequency every curve in CurveGen is levelled at.
REF_HZ: float = 1000.0

#: A target point further than this from its 1 kHz level is refused: it is
#: almost certainly the wrong file (an absolute SPL export with the level
#: column elsewhere, a phase column) rather than a curve anyone wants.
MAX_SPAN_DB: float = 40.0

#: Points kept when a target is stored in an EQ project.
MAX_STORED_POINTS: int = 2000


def read_freq_db(path: str, what: str = "data") -> Tuple[np.ndarray, np.ndarray]:
    """Read ``frequency  dB`` lines; sorted by frequency, first of duplicates kept.

    Shared by target curves and microphone calibration files, which use the
    same text format. Raises ValueError when fewer than two usable points are
    found, so a wrong file (a WAV, a config) fails loudly.
    """
    freqs, values = [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for raw in f:
            fields = raw.replace(",", " ").replace(";", " ").replace("\t", " ").split()
            if len(fields) < 2:
                continue
            try:
                hz, db = float(fields[0]), float(fields[1])
            except ValueError:
                continue
            if not (np.isfinite(hz) and np.isfinite(db)) or hz <= 0:
                continue
            freqs.append(hz)
            values.append(db)
    if len(freqs) < 2:
        raise ValueError(f"{path}: no {what} found (expected lines of "
                         "'frequency_hz level_db')")
    hz = np.asarray(freqs, dtype=float)
    db = np.asarray(values, dtype=float)
    hz, first = np.unique(hz, return_index=True)    # sorts, keeps the first of duplicates
    return hz, db[first]


@dataclass(frozen=True)
class TargetCurve:
    """A target response: points (Hz, dB), at any level.

    ``at(hz)`` gives the target relative to its own 1 kHz value, which is the
    only form the solvers use.
    """
    name: str
    hz: Tuple[float, ...]
    db: Tuple[float, ...]

    def __post_init__(self):
        if len(self.hz) != len(self.db) or len(self.hz) < 2:
            raise ValueError("a target curve needs at least two (Hz, dB) points")
        hz = np.asarray(self.hz, dtype=float)
        db = np.asarray(self.db, dtype=float)
        if not (np.all(np.isfinite(hz)) and np.all(np.isfinite(db))):
            raise ValueError(f"target {self.name!r}: values must be finite")
        if np.any(hz <= 0) or np.any(np.diff(hz) <= 0):
            raise ValueError(f"target {self.name!r}: frequencies must be positive "
                             "and strictly increasing")
        span = np.abs(db - self._raw_at(REF_HZ))
        if float(span.max()) > MAX_SPAN_DB:
            worst = int(np.argmax(span))
            raise ValueError(
                f"target {self.name!r}: {hz[worst]:g} Hz is {span[worst]:.1f} dB from "
                f"the 1 kHz level (more than {MAX_SPAN_DB:g} dB) -- is this really a "
                "target curve?")

    def _raw_at(self, at_hz) -> np.ndarray:
        lf = np.log10(np.asarray(self.hz, dtype=float))
        return np.interp(np.log10(np.maximum(np.asarray(at_hz, dtype=float), 1e-6)),
                         lf, np.asarray(self.db, dtype=float))

    def at(self, at_hz) -> np.ndarray:
        """The target at `at_hz`, in dB relative to its 1 kHz value."""
        return self._raw_at(at_hz) - float(self._raw_at(REF_HZ))

    def to_dict(self) -> Dict:
        """For an EQ project: name and points, thinned to MAX_STORED_POINTS."""
        hz = np.asarray(self.hz, dtype=float)
        db = np.asarray(self.db, dtype=float)
        if hz.size > MAX_STORED_POINTS:
            grid = np.geomspace(hz[0], hz[-1], MAX_STORED_POINTS)
            db = self._raw_at(grid)
            hz = grid
        return {"name": self.name,
                "hz": [round(float(x), 3) for x in hz],
                "db": [round(float(x), 3) for x in db]}

    @classmethod
    def from_dict(cls, d: Dict) -> "TargetCurve":
        return cls(str(d.get("name", "target")),
                   tuple(float(x) for x in d["hz"]), tuple(float(x) for x in d["db"]))


def load_target(path: str, name: Optional[str] = None) -> TargetCurve:
    """Read a target / house curve file (see the module docstring)."""
    hz, db = read_freq_db(path, "target curve points")
    if name is None:
        import os
        name = os.path.splitext(os.path.basename(path))[0]
    return TargetCurve(name, tuple(float(x) for x in hz), tuple(float(x) for x in db))


def correction_target_db(at_hz: np.ndarray, freqs: np.ndarray, magnitude_db: np.ndarray,
                         target: Optional[TargetCurve]) -> np.ndarray:
    """``[m(1k) - m(f)] + [T(f) - T(1k)]`` at `at_hz`; T = 0 when `target` is None."""
    log_freqs = np.log10(np.maximum(np.asarray(freqs, dtype=float), 1e-6))
    ref = np.interp(math.log10(REF_HZ), log_freqs, magnitude_db)
    out = ref - np.interp(np.log10(np.maximum(np.asarray(at_hz, dtype=float), 1e-6)),
                          log_freqs, magnitude_db)
    if target is not None:
        out = out + target.at(at_hz)
    return out


def deviation_db(at_hz: Sequence[float], level_db: Sequence[float],
                 target: Optional[TargetCurve]) -> np.ndarray:
    """A 1 kHz-referenced response minus the target (itself 0 dB at 1 kHz).

    With no target this is the response unchanged: deviation from flat.
    """
    level = np.asarray(level_db, dtype=float)
    if target is None:
        return level
    return level - target.at(np.asarray(at_hz, dtype=float))
