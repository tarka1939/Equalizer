"""Przebieg 17: miernik NTi XL2 wobec pomiaru programem, w pasmach tercjowych.

    .venv\\Scripts\\python thesis\\figures\\przebieg17.py KATALOG_XL2 KATALOG_SERII

KATALOG_XL2 zawiera raporty miernika (*_SLM_NNN_RTA_3rd_Report.txt),
KATALOG_SERII to seria programu (20261214-112240). Nagrania nie są w
repozytorium, więc wynik trafia do przebieg17.json, z którego make_figures.py
rysuje rys. 7.3; liczby w rozdziale 7 i w docs/*/TEST_RESULTS.md są stąd.

Oba przyrządy miały ten sam mikrofon pomiarowy i te same pobudzenia: "white" to
sekwencja MLS, "pink" szum różowy programu; check_excitation() potwierdza to
na nagraniach audio miernika. Miernik podaje poziomy LAeq w pasmach
tercjowych, a program odpowiedź impulsową. Dlatego widmo mocy odpowiedzi jest mnożone przez widmo szumu
(białe dla MLS albo różowe) i krzywą A i całkowane w tych samych pasmach. Od obu
odejmowany jest poziom, jaki dałby idealny tor, więc zostaje charakterystyka
toru. Program nie zna poziomu bezwzględnego: każda para jest wyrównana jedną
stałą, średnią różnicą w pasmach 125 Hz-10 kHz.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np
from scipy.io import wavfile

FS = 48000
NFFT = 1 << 17
F = np.fft.rfftfreq(NFFT, 1 / FS)
F[0] = 1e-3
BANDS = 1000 * 10 ** (np.arange(-22, 14) / 10)  # 6,3 Hz-20 kHz, podstawa 10
USED = slice(13, 33)                            # 125 Hz-10 kHz, 20 pasm

# Rekordy miernika według sygnału i stanu korekcji. Stan odczytany z samego
# widma: druga najlepsza hipoteza pasuje co najmniej 3 dB RMS gorzej.
RECORDS = {
    ("white", "off"): [1, 6, 7, 8, 19],
    ("white", "on"): [0, 2, 3, 4, 5, 9, 18],
    ("pink", "off"): [13, 20],
    ("pink", "on"): [10, 11, 12, 17],
}


def a_weight_power(f):
    f2 = f * f
    ra = (12194**2 * f2 * f2) / ((f2 + 20.6**2) * (f2 + 12194**2)
                                 * np.sqrt((f2 + 107.7**2) * (f2 + 737.9**2)))
    return ra**2 * 10**0.2


def band_levels(power, noise):
    """LAeq w pasmach (filtry Butterwortha 3. rzędu), z dokładnością do stałej."""
    p = power * a_weight_power(F) * (1 / F if noise == "pink" else 1)
    p = np.where((F < 10) | (F > 23000), 0, p)
    q = 1 / (10**0.05 - 10**-0.05)
    return np.array([10 * np.log10((p / (1 + (q * (F / c - c / F)) ** 6)).sum()) for c in BANDS])


def ir_power(path):
    rate, x = wavfile.read(path)
    assert rate == FS and x.ndim == 1, path
    return np.abs(np.fft.rfft(x.astype(float), NFFT)) ** 2


def xl2_levels(folder, i):
    text = next(folder.glob(f"*SLM_{i:03d}_RTA_3rd_Report.txt")).read_text("latin-1")
    levels = [float(v) for v in re.search(r"\n\tLAeq\s+\t([^\n]*)", text).group(1).split()]
    assert len(levels) == len(BANDS)
    return np.array(levels)


def loudest_channel(path):
    rate, x = wavfile.read(path)
    assert rate == FS, path
    x = x.astype(float).reshape(len(x), -1)
    return x[:, np.argmax((x**2).sum(axis=0))]


def check_excitation(xl2_dir, run_dir):
    """Korelacja (PHAT, 200 Hz-9 kHz) nagrań miernika z sygnałami programu:
    szczyt względem odchylenia standardowego, dla każdego zapisu."""
    n = 1 << 20
    f = np.fft.rfftfreq(n, 1 / FS)
    band = (f > 200) & (f < 9000)
    played = {
        "white": loudest_channel(run_dir / "91-134028-before-L" / "before_L_take1.played.wav"),
        "pink": loudest_channel(run_dir / "103-140715-before-L" / "before_L_take3.played.wav")}
    played = {k: np.fft.rfft(x, n) for k, x in played.items()}
    out = {}
    for (noise, _), ids in RECORDS.items():
        for i in ids:
            m = loudest_channel(next(xl2_dir.glob(f"*SLM_{i:03d}_Audio*.wav")))
            start = max(len(m) // 2 - (1 << 15), 0)
            m = m[start:start + (1 << 16)]
            spec = np.conj(np.fft.rfft(m * np.hanning(len(m)), n))
            peak = {}
            for k, x in played.items():
                c = np.where(band, x * spec, 0)
                c = np.abs(np.fft.irfft(c / (np.abs(c) + 1e-30), n))
                peak[k] = round(float(c.max() / c.std()), 1)
            assert max(peak, key=peak.get) == noise, (i, peak)
            out[str(i)] = peak
    return out


def align(d):
    return d - d[USED].mean()


def stats(d):
    d = d[USED]
    k = int(np.argmax(np.abs(d)))
    return {"rms": float(np.sqrt((d**2).mean())), "max": float(d[k]), "at_hz": float(BANDS[USED][k])}


def main(xl2_dir, run_dir):
    off = ir_power(run_dir / "91-134028-before-L" / "before_L_take1.wav")   # MLS
    on = ir_power(run_dir / "103-140715-before-L" / "before_L_take3.wav")   # szum H1
    preset = json.loads((run_dir / "99-140458-eq-winapo" / "engine.json").read_text("utf-8"))
    assert not preset["filters"] and preset["preamp_db"] == 0
    fir = np.abs(np.fft.rfft(preset["fir"]["taps"], NFFT)) ** 2
    ours = {"off": off, "on": on}
    flat = np.ones_like(off)
    out = {"bands_hz": BANDS.tolist(), "used": [USED.start, USED.stop], "series": {}}
    mean = {}
    for (noise, state), ids in RECORDS.items():
        ref = band_levels(flat, noise)
        recs = [align(xl2_levels(xl2_dir, i) - ref) for i in ids]
        meter = align(np.mean(recs, axis=0))
        prog = align(band_levels(ours[state], noise) - ref)
        mean[noise, state] = meter
        out["series"][f"{noise}_{state}"] = {
            "xl2_db": meter.tolist(), "program_db": prog.tolist(),
            "difference": stats(meter - prog),
            "single_records_rms": {str(i): stats(align(r - prog))["rms"] for i, r in zip(ids, recs)},
            "xl2_repeat_db": float(np.ptp([r[USED] for r in recs], axis=0).max()),
            "flatness_xl2": stats(meter)["rms"], "flatness_program": stats(prog)["rms"]}
    for noise in ("white", "pink"):
        model = band_levels(off * fir, noise) - band_levels(off, noise)
        out[f"correction_{noise}"] = stats(align(mean[noise, "on"] - mean[noise, "off"] - model))
        out["excitation_peak"] = check_excitation(xl2_dir, run_dir)
    dst = Path(__file__).with_name("przebieg17.json")
    dst.write_text(json.dumps(out, indent=1), "utf-8")
    for k, s in out["series"].items():
        print(k, {a: b for a, b in s.items() if not a.endswith("_db") or "repeat" in a})
        print(out["correction_white"], out["correction_pink"])
    print(out["excitation_peak"])


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
