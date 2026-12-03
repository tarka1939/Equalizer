"""The machine-readable report the GUI's "Measure & Test" tab reads.

Every tool the GUI drives (livetest.py, loopback.py) writes one of these with
`--json PATH` instead of the GUI parsing their human-readable text. The text
output is unchanged; the report is an addition.

Schema "eq-livetest-report/1" -- keep GUI/Models/LiveTestReport.cs in step:

    {
      "schema":   "eq-livetest-report/1",
      "kind":     "devices" | "level" | "capture" | "analyze" | "predict" |
                  "compare" | "loopback" | "l2configs",
      "title":    str,
      "verdict":  "pass" | "fail" | "info" | "error",
      "summary":  [str, ...],                    # lines shown under the plot
      "criteria": [{"id", "text", "value", "threshold", "unit", "pass"}, ...],
      "plots":    [{"title", "x_label", "y_label", "log_x": bool,
                    "y_min"?: float, "y_max"?: float,
                    "series": [{"name", "x": [...], "y": [...],
                                "style": "solid" | "dashed" | "dotted" | "markers"}],
                    "hlines"?: [{"y", "label"}],
                    "spans"?: [{"x0", "x1", "label",       # shaded x ranges
                                "kind": "dead" | "notch"}]}],
      "files":    {name: path},                  # what the run wrote
      "data":     {...}                          # kind-specific values
    }

A criterion's "pass" may be null: shown, but not judged (informational).

The file is ASCII (json's ensure_ascii) whatever the device names contain, and
non-finite floats become null, so a strict JSON parser (System.Text.Json)
always accepts it. It is written to a temporary name and renamed, so the GUI
never reads half a report.
"""
from __future__ import annotations

import json
import math
import os

SCHEMA = "eq-livetest-report/1"


def _clean(value):
    """NaN/inf -> None, numpy scalars/arrays -> Python, recursively."""
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if hasattr(value, "tolist"):            # numpy array or scalar
        return _clean(value.tolist())
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, bool) or value is None or isinstance(value, (int, str)):
        return value
    return str(value)


def make_report(kind, title, verdict="info", summary=None, criteria=None, plots=None,
                files=None, data=None):
    return {"schema": SCHEMA, "kind": kind, "title": title, "verdict": verdict,
            "summary": list(summary or []), "criteria": list(criteria or []),
            "plots": list(plots or []), "files": dict(files or {}), "data": dict(data or {})}


def write_json_report(path, report):
    """Write `report` (a dict from make_report or of the same shape) to `path`."""
    report = dict(report)
    report.setdefault("schema", SCHEMA)
    for key, empty in (("summary", []), ("criteria", []), ("plots", []), ("files", {}),
                       ("data", {})):
        report.setdefault(key, empty)
    text = json.dumps(_clean(report), ensure_ascii=True, allow_nan=False, indent=1)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="ascii") as f:
        f.write(text)
    os.replace(tmp, path)
    return path
