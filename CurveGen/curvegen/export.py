"""
export.py -- EQ preset JSON files (shared/preset_schema.json).

Two versions, both read everywhere:

* version 1 -- exactly 10 graphic bands (``bands``: ``hz`` + ``gain_db``),
  what ``eq-curvegen measure`` writes. The daemon applies it with
  ``set_bands`` (10 peaking filters, one shared Q).
* version 2 -- any list of up to MAX_FILTERS filters (``filters``: the
  FILTER dicts of curvegen/layers.py, PK / LSC / HSC with their own Fc, Q
  and gain), what ``eq-curvegen layers --preset`` / ``autoeq --preset``
  write. The daemon applies it with ``set_filters``.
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
) -> None:
    """Write a version-2 preset: a list of PK / LSC / HSC filters.

    ``filters`` are FILTER dicts as in curvegen/layers.py (``type``, ``fc``,
    ``q``, ``gain_db``, optional ``enabled``); each is validated with
    ``layers.validate_filter`` and there may be at most MAX_FILTERS.
    """
    from .layers import validate_filter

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
    preset: dict = {
        "version":   FILTER_SCHEMA_VERSION,
        "name":      name,
        "preamp_db": round(float(preamp_db), 2),
        "filters":   out,
    }
    if description:
        preset["description"] = description

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(preset, fh, indent=2)
        fh.write("\n")

    print(f"[export] Preset saved to {path} ({len(out)} filters)")


def read_preset(path: str) -> dict:
    """
    Load and return a preset JSON file (version 1 or 2) as a dict.
    Raises ValueError if it is missing required keys or is malformed.
    """
    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    version = data.get("version")
    if version == FILTER_SCHEMA_VERSION:
        from .layers import validate_filter

        required = {"version", "name", "preamp_db", "filters"}
        missing = required - data.keys()
        if missing:
            raise ValueError(f"Preset missing keys: {missing}")
        if len(data["filters"]) > MAX_FILTERS:
            raise ValueError(f"Expected at most {MAX_FILTERS} filters, got {len(data['filters'])}")
        for f in data["filters"]:
            validate_filter(f)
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
    filters = [
        {"type": f["type"], "fc": float(f["fc"]), "q": float(f["q"]),
         "gain_db": float(f["gain_db"]), "enabled": bool(f.get("enabled", True))}
        for f in preset["filters"]
    ]
    return filters, float(preset["preamp_db"])


def preset_to_gains(preset: dict) -> tuple[list[float], float]:
    """
    Extract (gains_db, preamp_db) from a loaded version-1 preset dict.
    """
    if is_filter_preset(preset):
        raise ValueError("a filter preset (version 2) has no band gains; use preset_to_filters")
    gains   = [b["gain_db"] for b in preset["bands"]]
    preamp  = float(preset["preamp_db"])
    return gains, preamp
