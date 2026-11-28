"""
export.py -- EQ preset JSON files (shared/preset_schema.json).

Two versions, both read everywhere:

* version 1 -- exactly 10 graphic bands (``bands``: ``hz`` + ``gain_db``),
  what ``eq-curvegen measure`` writes. The daemon applies it with
  ``set_bands`` (10 peaking filters, one shared Q).
* version 2 -- any list of up to MAX_FILTERS filters (``filters``: the
  FILTER dicts of curvegen/layers.py, PK LSC HSC LP HP BP NO AP with their own Fc, Q
  and gain), what ``eq-curvegen layers --preset`` / ``autoeq --preset``
  write. The daemon applies it with ``set_filters``. It may also carry
  ``fir``: ``{"sample_rate": Hz, "taps": [...]}``, at most
  fir.MAX_FIR_TAPS taps -- an EQ project's curve layer as a minimum-phase
  FIR, applied with ``set_fir`` and only valid at that sample rate.
  A filter may carry ``channels`` (the 0-based channels it is limited to,
  Equalizer APO's ``Channel:`` scoping) and the preset ``channel_gains_db``
  (a gain per channel, Equalizer APO's ``Preamp`` under ``Channel:``, at
  most MAX_CHANNEL_GAINS) -- what ``eqapo --channels ... --preset`` writes
  for a per-speaker correction. Both go with ``set_filters``.
"""
from __future__ import annotations

import json
import os
from typing import Optional, Sequence

from .flatten import DEFAULT_BAND_HZ

SCHEMA_VERSION = 1
FILTER_SCHEMA_VERSION = 2

#: Longest filter list a version-2 preset may carry: the engine's own limit
#: (DSP::FilterBank::kMaxFilters, eq::kMaxFilters in the daemon).
MAX_FILTERS = 128

#: Per-channel gains a version-2 preset may carry, and their bound in dB:
#: DSP::FilterBank::kMaxChannelGains / kMaxChannelGainDb (eq_state.h too).
MAX_CHANNEL_GAINS = 8
MAX_CHANNEL_GAIN_DB = 60.0


def write_preset(
    path: str,
    name: str,
    gains_db: Sequence[float],
    preamp_db: float = 0.0,
    band_hz: Optional[Sequence[float]] = None,
    description: str = "",
) -> None:
    """
    Write a preset JSON file.

    Parameters
    ----------
    path      : output file path (e.g. "room_correction.json")
    name      : human-readable preset name
    gains_db  : per-band gains in dB (10 values)
    preamp_db : global preamp in dB
    band_hz   : band centre frequencies (default: standard 10-band)
    description : optional preset description string
    """
    if band_hz is None:
        band_hz = DEFAULT_BAND_HZ
    if len(gains_db) != len(band_hz):
        raise ValueError(
            f"gains_db length ({len(gains_db)}) must match band_hz length ({len(band_hz)})"
        )

    preset: dict = {
        "version":    SCHEMA_VERSION,
        "name":       name,
        "preamp_db":  round(float(preamp_db), 2),
        "bands": [
            {
                "hz":      float(hz),
                "gain_db": round(float(g), 2),
            }
            for hz, g in zip(band_hz, gains_db)
        ],
    }
    if description:
        preset["description"] = description

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(preset, f, indent=2)
        f.write("\n")

    print(f"[export] Preset saved to {path}")


def write_filter_preset(
    path: str,
    name: str,
    filters: Sequence[dict],
    preamp_db: float = 0.0,
    description: str = "",
    fir_taps: Optional[Sequence[float]] = None,
    fir_sample_rate: Optional[int] = None,
    channel_gains_db: Optional[Sequence[float]] = None,
) -> None:
    """Write a version-2 preset: a list of engine biquads (PK LSC HSC LP HP BP NO AP).

    ``filters`` are engine FILTER dicts as ``layers.engine_filters`` returns
    them (``type``, ``fc``, ``q``, ``gain_db``, optional ``enabled``; a
    project's LS / HS and steep LP / HP already expanded); each is validated
    with ``layers.validate_engine_filter`` and there may be at most MAX_FILTERS.
    ``fir_taps`` (with the ``fir_sample_rate`` they were designed for) adds
    the optional FIR stage. A filter's ``channels`` and the
    ``channel_gains_db`` scope the curve per channel (module docstring).
    """
    from .layers import validate_engine_filter as validate_filter

    filters = list(filters)
    if len(filters) > MAX_FILTERS:
        raise ValueError(f"a preset holds at most {MAX_FILTERS} filters, got {len(filters)}")
    out = []
    for f in filters:
        validate_filter(f)
        out.append({
            "type":    f["type"],
            "fc":      round(float(f["fc"]), 2),
            "q":       round(float(f["q"]), 4),
            "gain_db": round(float(f["gain_db"]), 2),
            "enabled": bool(f.get("enabled", True)),
        })
        if f.get("channels") is not None:
            out[-1]["channels"] = sorted(set(int(c) for c in f["channels"]))
    preset: dict = {
        "version":   FILTER_SCHEMA_VERSION,
        "name":      name,
        "preamp_db": round(float(preamp_db), 2),
        "filters":   out,
    }
    if channel_gains_db is not None:
        gains = [float(g) for g in channel_gains_db]
        _validate_channel_gains(gains)
        if any(abs(g) >= 0.005 for g in gains):   # all 0 dB: no gain stage
            preset["channel_gains_db"] = [round(g, 2) for g in gains]
    if description:
        preset["description"] = description
    if fir_taps is not None:
        if not fir_sample_rate:
            raise ValueError("FIR taps need the sample rate they were designed for")
        preset["fir"] = {"sample_rate": int(fir_sample_rate),
                         "taps": [float(f"{float(x):.9g}") for x in fir_taps]}
        _validate_fir(preset["fir"])

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(preset, fh, indent=2)
        fh.write("\n")

    extra = f", FIR {len(preset['fir']['taps'])} taps at {preset['fir']['sample_rate']} Hz" \
        if "fir" in preset else ""
    print(f"[export] Preset saved to {path} ({len(out)} filters{extra})")


def _validate_channel_gains(gains) -> None:
    from math import isfinite

    if (not isinstance(gains, list) or len(gains) > MAX_CHANNEL_GAINS
            or not all(isinstance(g, (int, float)) and not isinstance(g, bool)
                       and isfinite(g) and abs(g) <= MAX_CHANNEL_GAIN_DB for g in gains)):
        raise ValueError(f"preset channel_gains_db must be a list of at most {MAX_CHANNEL_GAINS} "
                         f"gains within +/-{MAX_CHANNEL_GAIN_DB:g} dB, got {gains!r}")


def _validate_fir(fir_obj) -> None:
    from math import isfinite
    from .fir import MAX_FIR_TAPS

    if not isinstance(fir_obj, dict) or {"sample_rate", "taps"} - fir_obj.keys():
        raise ValueError("preset fir must be {\"sample_rate\": Hz, \"taps\": [...]}")
    sr = fir_obj["sample_rate"]
    if not isinstance(sr, int) or isinstance(sr, bool) or not 8000 <= sr <= 768000:
        raise ValueError(f"preset fir sample_rate must be an integer rate in Hz, got {sr!r}")
    taps = fir_obj["taps"]
    if not isinstance(taps, list) or not 1 <= len(taps) <= MAX_FIR_TAPS:
        raise ValueError(f"preset fir needs 1 to {MAX_FIR_TAPS} taps")
    if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and isfinite(x) for x in taps):
        raise ValueError("preset fir taps must all be finite numbers")


def read_preset(path: str) -> dict:
    """
    Load and return a preset JSON file (version 1 or 2) as a dict.
    Raises ValueError if it is missing required keys or is malformed.
    """
    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    version = data.get("version")
    if version == FILTER_SCHEMA_VERSION:
        from .layers import validate_engine_filter as validate_filter

        required = {"version", "name", "preamp_db", "filters"}
        missing = required - data.keys()
        if missing:
            raise ValueError(f"Preset missing keys: {missing}")
        if len(data["filters"]) > MAX_FILTERS:
            raise ValueError(f"Expected at most {MAX_FILTERS} filters, got {len(data['filters'])}")
        for f in data["filters"]:
            validate_filter(f)
        if "fir" in data:
            _validate_fir(data["fir"])
        if "channel_gains_db" in data:
            _validate_channel_gains(data["channel_gains_db"])
        return data

    required = {"version", "name", "preamp_db", "bands"}
    missing = required - data.keys()
    if missing:
        raise ValueError(f"Preset missing keys: {missing}")
    if version != SCHEMA_VERSION:
        raise ValueError(f"Unknown preset version {version!r} (expected 1 or 2)")
    if len(data["bands"]) != 10:
        raise ValueError(f"Expected 10 bands, got {len(data['bands'])}")

    return data


def is_filter_preset(preset: dict) -> bool:
    """True for a version-2 (filter list) preset."""
    return preset.get("version") == FILTER_SCHEMA_VERSION


def preset_to_filters(preset: dict) -> tuple[list[dict], float]:
    """Extract (filters, preamp_db) from a loaded version-2 preset."""
    if not is_filter_preset(preset):
        raise ValueError("not a filter preset (version 2)")
    filters = []
    for f in preset["filters"]:
        filters.append({"type": f["type"], "fc": float(f["fc"]), "q": float(f["q"]),
                        "gain_db": float(f["gain_db"]), "enabled": bool(f.get("enabled", True))})
        if "channels" in f:
            filters[-1]["channels"] = [int(c) for c in f["channels"]]
    return filters, float(preset["preamp_db"])


def preset_to_channel_gains(preset: dict) -> list[float]:
    """A version-2 preset's per-channel gains in dB ([] if it has none)."""
    if not is_filter_preset(preset):
        return []
    return [float(g) for g in preset.get("channel_gains_db", [])]


def preset_to_fir(preset: dict) -> Optional[tuple[list[float], int]]:
    """(taps, sample_rate) of a version-2 preset's FIR stage, or None if it has none."""
    f = preset.get("fir") if is_filter_preset(preset) else None
    return ([float(x) for x in f["taps"]], int(f["sample_rate"])) if f else None


def preset_to_gains(preset: dict) -> tuple[list[float], float]:
    """
    Extract (gains_db, preamp_db) from a loaded version-1 preset dict.
    """
    if is_filter_preset(preset):
        raise ValueError("a filter preset (version 2) has no band gains; use preset_to_filters")
    gains   = [b["gain_db"] for b in preset["bands"]]
    preamp  = float(preset["preamp_db"])
    return gains, preamp
