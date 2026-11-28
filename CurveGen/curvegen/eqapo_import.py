"""
eqapo_import.py -- Read an Equalizer APO config or a Room EQ Wizard filter
export into an EQ project (curvegen/layers.py).

What it reads, by Equalizer APO's own rules (curvegen.filters.parse_eqapo_filter):

* ``Filter:`` / ``Filter N:`` -- every biquad Equalizer APO has (PK / PEQ /
  Modal, LP / LPQ, HP / HPQ, BP, NO, AP, LS / LSC / HS / HSC with a slope, a
  Q or neither, Q or ``BW Oct``, the default Qs, the thousands-separator
  rule for Fc). They go to the project's ``user`` layer; OFF filters come in
  switched off, so the user can turn them on. Corner shelves arrive as the
  centre-frequency shelf with the same response (LSC / HSC), and a ``BW Oct``
  becomes the Q it amounts to at the project's sample rate.
* ``GraphicEQ:`` -- the ``curve`` layer. Several lines add up, as they do in
  Equalizer APO: dB linear in log-frequency between the points with the ends
  held is piecewise linear, so the sum of two such curves is exactly the
  same kind of curve on the union of their points. Over fir.MAX_CURVE_POINTS
  points it is resampled (fir.thin_points), and the import says so.
* ``Preamp:`` -- added up and reported; it becomes the project's preamp only
  when asked (``use_preamp``), since a project's ``"auto"`` preamp already
  keeps the sum from clipping.
* ``Channel:`` -- a project is one curve for every channel, so a config that
  treats channels differently needs ``channel`` to pick whose chain to take
  (an Equalizer APO label such as ``L`` or a 1-based number). Without it the
  import refuses such a config rather than guess.
* ``Include:`` -- followed, relative to the including file as Equalizer APO
  resolves it, at most 8 deep, refusing a cycle.
* A Room EQ Wizard filter export (a file whose first line is ``Filter
  Settings file``): its header lines (``Room EQ V5...``, ``Dated:``,
  ``Notes:``, ``Equaliser:``, ...) are skipped and so are its unused ``None``
  filters. Equalizer APO itself reads such a file through an ``Include:``.

Anything else -- ``Device:``, ``Stage:``, ``If:``, ``Copy:``, ``Delay:``,
``Convolution:``, a VST plugin -- changes the sound in a way an EQ project
cannot hold, so the whole import is refused with the line that caused it,
and the project is left as it was.
"""
from __future__ import annotations

import os
import re
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import filters, fir, layers
from .channels import CHANNEL_LAYOUTS, stream_index

#: How many channels a config's Channel: lines are resolved over (7.1).
N_CHANNELS = 8
#: How deep Include: lines are followed.
MAX_INCLUDE_DEPTH = 8

_COMMAND = re.compile(r"^\s*([A-Za-z][A-Za-z ]*?)(?:\s*\d+)?\s*:(.*)$")
_PREAMP = re.compile(r"^\s*([-+0-9.eE]+)\s*dB\s*$", re.I)
_REW_HEADER = "filter settings file"
_NONE = re.compile(r"^\s*(ON|OFF)\s+None\b", re.I)


class ImportError_(ValueError):
    """An import was refused; the message names the file and line."""


class _Chain:
    def __init__(self) -> None:
        self.preamp = 0.0
        self.filters: List[Tuple[Dict, str]] = []   # (filter, "file:line")
        self.curves: List[List[List[float]]] = []

    def key(self):
        return (round(self.preamp, 9), [sorted(f.items()) for f, _ in self.filters], self.curves)


def _where(path: str, n: int) -> str:
    return f"{os.path.basename(path)}:{n}"


def _graphiceq(spec: str, where: str) -> List[List[float]]:
    pts = []
    for item in spec.split(";"):
        item = item.strip()
        if not item:
            continue
        parts = item.split()
        try:
            if len(parts) != 2:
                raise ValueError
            hz, db = float(parts[0]), float(parts[1])
            if hz <= 0 or not (np.isfinite(hz) and np.isfinite(db)):
                raise ValueError
        except ValueError:
            raise ImportError_(f"{where}: GraphicEQ point {item!r} is not 'Hz dB'") from None
        pts.append([hz, db])
    if not pts:
        raise ImportError_(f"{where}: GraphicEQ line with no points")
    pts.sort()
    # Equalizer APO keeps the first of two points at one frequency.
    out: List[List[float]] = []
    for p in pts:
        if out and p[0] == out[-1][0]:
            continue
        out.append(p)
    return out


def _channels(spec: str, where: str) -> List[int]:
    words = spec.replace(",", " ").split()
    if not words:
        raise ImportError_(f"{where}: Channel: with no channels")
    if len(words) == 1 and words[0].lower() == "all":
        return list(range(N_CHANNELS))
    out = []
    for w in words:
        try:
            c = stream_index(w, N_CHANNELS)
        except ValueError:
            raise ImportError_(f"{where}: unknown channel {w!r}") from None
        if c >= N_CHANNELS:
            raise ImportError_(f"{where}: channel {w} is past 7.1, which this import covers")
        out.append(c)
    return out


def _read(path: str, chains: List[_Chain], selected: List[int], sr: float,
          stack: Tuple[str, ...]) -> List[int]:
    real = os.path.realpath(path)
    if real in stack:
        raise ImportError_(f"{path}: Include cycle")
    if len(stack) >= MAX_INCLUDE_DEPTH:
        raise ImportError_(f"{path}: Include nested more than {MAX_INCLUDE_DEPTH} deep")
    try:
        with open(path, encoding="utf-8-sig", errors="strict") as fh:
            lines = fh.read().splitlines()
    except UnicodeDecodeError:
        with open(path, encoding="cp1252") as fh:      # REW on Windows writes the ANSI code page
            lines = fh.read().splitlines()
    except OSError as e:
        raise ImportError_(f"{path}: {e.strerror}") from None
    first = next((ln.strip() for ln in lines if ln.strip()), "")
    rew = first.lower() == _REW_HEADER
    stack = stack + (real,)
    for n, raw in enumerate(lines, 1):
        where = _where(path, n)
        line = raw.split("#", 1)[0].strip() if not rew else raw.strip()
        if not line:
            continue
        m = _COMMAND.match(line)
        name = m.group(1).strip().lower() if m else ""
        body = m.group(2) if m else ""
        if rew and name != "filter":
            continue                                    # REW's header and notes
        if name == "filter":
            if _NONE.match(body):
                continue                                # REW's unused slots
            try:
                f = filters.resolve_bandwidth(filters.parse_eqapo_filter(body), sr)
            except ValueError as e:
                raise ImportError_(f"{where}: {e}") from None
            for c in selected:
                chains[c].filters.append((dict(f), where))
        elif name == "preamp":
            pm = _PREAMP.match(body)
            if not pm:
                raise ImportError_(f"{where}: Preamp is not '<number> dB': {raw.strip()!r}")
            for c in selected:
                chains[c].preamp += float(pm.group(1))
        elif name == "graphiceq":
            pts = _graphiceq(body, where)
            for c in selected:
                chains[c].curves.append(pts)
        elif name == "channel":
            selected = _channels(body, where)
        elif name == "include":
            target = body.strip()
            if not target:
                raise ImportError_(f"{where}: Include: with no file")
            if not os.path.isabs(target):
                target = os.path.join(os.path.dirname(os.path.abspath(path)), target)
            # The included file's last Channel: selection carries on after it
            # (why CurveGen ends its configs with "Channel: all").
            selected = _read(target, chains, selected, sr, stack)
        else:
            what = m.group(1).strip() if m else raw.strip()
            raise ImportError_(f"{where}: {what!r} cannot be held by an EQ project "
                               f"(only Preamp, Filter, GraphicEQ, Channel and Include are imported)")
    return selected


def _sum_curves(curves: Sequence[Sequence[Sequence[float]]]) -> List[List[float]]:
    """GraphicEQ curves added up, exactly: on the union of their points."""
    if not curves:
        return []
    if len(curves) == 1:
        return [list(p) for p in curves[0]]
    hz = np.unique(np.concatenate([[p[0] for p in c] for c in curves]))
    db = sum(fir.curve_db([list(p) for p in c], hz) for c in curves)
    return [[float(h), float(d)] for h, d in zip(hz, db)]


def read_config(path: str, sample_rate: float = layers.DEFAULT_SAMPLE_RATE,
                channel: Optional[str] = None, stream_channels: int = 2) -> Dict:
    """The chain an Equalizer APO config (or REW export) applies to one channel.

    Returns {"preamp_db", "filters": [project filter, ...], "curve": [[hz, db], ...],
    "curve_thinned": bool, "channel": label or None}. Without `channel` the
    first `stream_channels` channels (2: stereo) must all get the same chain.
    Raises ImportError_ (a ValueError) naming the file and line of anything
    it cannot hold.
    """
    chains = [_Chain() for _ in range(N_CHANNELS)]
    _read(path, chains, list(range(N_CHANNELS)), float(sample_rate), ())
    if channel is not None:
        try:
            c = stream_index(channel, N_CHANNELS)
        except ValueError:
            raise ImportError_(f"unknown channel {channel!r}") from None
        if c >= N_CHANNELS:
            raise ImportError_(f"channel {channel} is past 7.1, which this import covers")
        chain = chains[c]
    else:
        n = max(1, min(int(stream_channels), N_CHANNELS))
        keys = [ch.key() for ch in chains[:n]]
        differ = [CHANNEL_LAYOUTS[N_CHANNELS][i] for i, k in enumerate(keys) if k != keys[0]]
        if differ:
            raise ImportError_(f"{os.path.basename(path)} treats channels differently "
                               f"(L differs from {', '.join(differ)}); an EQ project is one curve "
                               f"for every channel, so choose the channel to import")
        chain = chains[0]
    out = []
    for f, where in chain.filters:
        g = {"type": f["type"], "fc": float(f["fc"]), "q": float(f["q"]),
             "gain_db": float(f["gain_db"]), "enabled": bool(f["enabled"])}
        try:
            layers.validate_filter(g, float(sample_rate))
        except ValueError as e:
            raise ImportError_(f"{where}: {e}") from None
        out.append(g)
    curve = _sum_curves(chain.curves)
    thinned = len(curve) > fir.MAX_CURVE_POINTS
    if thinned:
        curve = fir.thin_points(curve)
    try:
        curve = fir.validate_points(curve)
    except ValueError as e:
        raise ImportError_(f"{os.path.basename(path)}: GraphicEQ: {e}") from None
    return {"preamp_db": chain.preamp, "filters": out, "curve": curve,
            "curve_thinned": thinned, "channel": channel}


def import_into(project: Dict, path: str, channel: Optional[str] = None,
                replace: bool = False, use_preamp: bool = False,
                stream_channels: int = 2) -> Dict:
    """Add (or with `replace`, substitute) a config's chain to a project's
    user and curve layers. Returns what read_config found. The project is
    changed only if the whole file imports."""
    layers.validate(project)
    got = read_config(path, project["sample_rate"], channel, stream_channels)
    user = project["user"]
    curve = project["curve"]
    new_filters = ([] if replace else list(user["filters"])) + got["filters"]
    existing = [] if replace else layers.curve_points(project)
    points = _sum_curves([c for c in (existing, got["curve"]) if c])
    if len(points) > fir.MAX_CURVE_POINTS:
        points = fir.thin_points(points)
        got["curve_thinned"] = True
    points = fir.validate_points(points)
    user["filters"] = new_filters
    if got["curve"] or replace:
        curve["points"] = points
    if got["curve"]:
        curve["enabled"] = True
        if not existing:
            curve["name"] = os.path.splitext(os.path.basename(path))[0]
    if got["filters"]:
        user["enabled"] = True
    if use_preamp:
        project["preamp_db"] = float(got["preamp_db"])
    layers.validate(project)
    return got
