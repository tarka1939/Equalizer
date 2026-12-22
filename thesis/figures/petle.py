"""Przebiegi 16 i 17: krzywe pętli korekcji z raportów programu.

    .venv\\Scripts\\python thesis\\figures\\petle.py KATALOG_LIVETESTS

KATALOG_LIVETESTS zawiera serie 20261210-room4 (przebieg 16) i 20261214-112240
(przebieg 17). Nagrania i raporty nie są w repozytorium, więc krzywe trafiają do
petle.json, z którego make_figures.py rysuje rys. 7.4 i 7.6.

Krzywe są przepisane z raportów narzędzia livetest.py (polecenie compare:
"przed", przewidywanie, "po"; wygładzenie 1/6 oktawy). Raporty przebiegu 17
zapisano z wygładzeniem 1/24 oktawy, więc to samo porównanie jest tu wykonane
jeszcze raz, na tych samych plikach, z 1/6; oceny muszą wyjść takie jak w
raporcie z sesji. Raport odnosi je do poziomu przy 1 kHz; tu każda jest przesunięta o
stałą tak, aby 0 dB było średnim poziomem w zakresie oceny gęstej, czyli tak,
jak liczy ją ta ocena. RMS policzony z przesuniętych krzywych jest sprawdzany
z wartością z raportu.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "CurveGen"), str(ROOT / "CurveGen" / "tools")]

import livetest  # noqa: E402
from curvegen.flatten import harman_target_db  # noqa: E402

RUN16 = [("graphic", "graficzna, 10 pasm"), ("parametric", "parametryczna, 19 filtrów"),
         ("fir", "hybrydowa, 4 filtry + FIR"), ("inverse", "odwrotna, sam FIR"),
         ("parametric2", "parametryczna, przejście 1 + 2")]
RUN17 = [("18-114650-compare", "cel płaski"), ("21-114837-compare", "cel Harman")]


def load(path):
    return json.loads(path.read_text("utf-8"))


def referenced(x, y, lo, hi):
    """y względem średniej co 1/6 oktawy w [lo, hi], i RMS wokół niej."""
    grid = lo * 2 ** (np.arange(int(np.floor(np.log2(hi / lo) * 6 + 1e-9)) + 1) / 6)
    v = np.interp(np.log(grid), np.log(x), y)
    return np.asarray(y) - v.mean(), float(np.sqrt(np.mean((v - v.mean()) ** 2)))


def scores(report):
    return next(v for v in report["data"].values() if isinstance(v, dict) and "dense" in v)


def again(report):
    """To samo porównanie z wygładzeniem 1/6 oktawy; oceny jak w raporcie."""
    f = report["files"]
    new = livetest.compare_report(f["config"], [("L", f["before_L"])], [("L", f["after_L"])], smoothing=6)
    for key in ("rms_before_db", "rms_predicted_db", "rms_after_db"):
        assert abs(scores(new)["dense"][key] - scores(report)["dense"][key]) < 0.005
    return new


def curves(report):
    d = scores(report)
    lo, hi = d["dense"]["range_hz"]
    out = {"range_hz": [lo, hi], "model_error_db": d["model_error_db"]}
    s = {q["name"]: q for q in report["plots"][0]["series"]}
    for key, name in (("before", "before"), ("predicted", "predicted"), ("after", "after (measured)")):
        y, rms = referenced(np.array(s[name]["x"]), np.array(s[name]["y"]), lo, hi)
        want = d["dense"][f"rms_{key}_db"]
        print(f"  {key:9s} RMS z krzywej {rms:.2f}, z raportu {want:.2f} dB")
        assert abs(rms - want) < 0.05
        out[key], out[f"rms_{key}_db"] = [round(float(v), 2) for v in y], round(want, 2)
    return np.array(s["before"]["x"]), out


def main(root):
    out = {"run16": {}, "run17": {}}
    for key, title in RUN16:
        print(title)
        x, c = curves(load(root / "20261210-room4" / f"compare_{key}.json"))
        out["run16"][key] = {"title": title, **c}
    for key, title in RUN17:
        print(title)
        x, c = curves(again(load(root / "20261214-112240" / key / "report.json")))
        if "Harman" in title:
            for k in ("before", "predicted", "after"):
                _, rms = referenced(x, np.array(c[k]) - harman_target_db(x), *c["range_hz"])
                c[f"rms_{k}_to_target_db"] = round(rms, 2)
                print(f"  {k:9s} RMS od krzywej Harman {rms:.2f} dB")
        out["run17"][key] = {"title": title, **c}
    out["freq_hz"] = [round(float(v), 2) for v in x]
    dst = Path(__file__).with_name("petle.json")
    dst.write_text(json.dumps(out), "utf-8")
    print("zapisano", dst, dst.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
