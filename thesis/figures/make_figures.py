"""Wykresy do pracy dyplomowej, liczone kodem CurveGen (nie rysowane ręcznie).

Uruchomienie (z katalogu głównego repozytorium):
    .venv\\Scripts\\python thesis\\figures\\make_figures.py

Każdy wykres trafia do thesis/figures/out/<nazwa>.png (300 dpi). Dane
pomiarowe (przebiegi 1, 4-6, 14, 15, 16) są przepisane z docs/pl/TEST_RESULTS.md,
przebieg 17 pochodzi z przebieg17.json (liczy go przebieg17.py z nagrań), a
krzywe pętli z przebiegów 16 i 17 z petle.json (petle.py, z raportów programu);
wszystko inne jest liczone tu, tymi samymi funkcjami, których używa program.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "CurveGen"))

from curvegen import filters, flatten, parametric, response  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
SR = 48000.0
BANDS = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]

plt.rcParams.update({
    "axes.unicode_minus": False,  # ASCII "-" on negative ticks, as in the text
    "font.family": "Arial",
    "font.size": 9,
    "axes.grid": True,
    "grid.alpha": 0.3,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "savefig.dpi": 300,
    "savefig.bbox": "tight",
})
C = ["#1f4e79", "#c55a11", "#548235", "#7030a0", "#bf9000", "#2e75b6"]


def log_axis(ax, lo=20, hi=20000):
    ax.set_xscale("log")
    ax.set_xlim(lo, hi)
    ticks = [20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000]
    ax.set_xticks([t for t in ticks if lo <= t <= hi])
    ax.set_xticklabels([f"{t // 1000}k" if t >= 1000 else str(t)
                        for t in ticks if lo <= t <= hi])
    ax.set_xlabel("Częstotliwość [Hz]")


def save(fig, name):
    from matplotlib.ticker import FixedFormatter, FuncFormatter
    for ax in fig.axes:  # polski przecinek dziesiętny na osi Y
        if getattr(ax, "keep_y", False) or isinstance(ax.yaxis.get_major_formatter(), FixedFormatter):
            continue
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, p: f"{v:g}".replace(".", ",").replace("-", "-")))
    fig.savefig(OUT / f"{name}.png")
    plt.close(fig)
    print("zapisano", name)


def fig_biquads():
    f = np.geomspace(20, 20000, 800)
    fig, (a, b) = plt.subplots(1, 2, figsize=(6.3, 2.6))
    for i, q in enumerate([0.5, 1.0, 2.0, 6.0]):
        a.plot(f, filters.biquad_response_db(f, "PK", 1000, q, 6, SR), color=C[i], label=f"Q = {q:g}".replace(".", ","))
    a.plot(f, filters.biquad_response_db(f, "PK", 1000, 2.0, -6, SR), color=C[2], ls="--", label="Q = 2, -6 dB")
    log_axis(a)
    a.set_ylabel("Wzmocnienie [dB]")
    a.set_title("Filtr szczytowy PK, Fc = 1 kHz")
    a.legend(fontsize=7)
    for i, (t, fc, g, lab) in enumerate([("LSC", 100, 6, "LSC 100 Hz +6 dB"),
                                          ("HSC", 8000, -6, "HSC 8 kHz -6 dB"),
                                          ("HP", 40, 0, "HP 40 Hz (Q 0,707)"),
                                          ("LP", 12000, 0, "LP 12 kHz (Q 0,707)")]):
        q = 0.707
        b.plot(f, filters.biquad_response_db(f, t, fc, q, g, SR), color=C[i], label=lab)
    log_axis(b)
    b.set_ylim(-24, 9)
    b.set_title("Półki i filtry LP / HP")
    b.legend(fontsize=7, loc="lower center")
    fig.tight_layout()
    save(fig, "rys_biquady")


def synthetic_room(f):
    """Pomieszczenie z kilku modów: znana, zamknięta postać odpowiedzi."""
    room = [("PK", 55, 5, 8), ("PK", 90, 6, 10), ("PK", 160, 3, -7),
            ("PK", 700, 2, -3), ("PK", 3000, 1.5, 4), ("HSC", 9000, 0.7, -4)]
    return sum(filters.biquad_response_db(f, t, fc, q, g, SR) for t, fc, q, g in room)


def fig_solvers():
    f = np.geomspace(20, 20000, 600)
    room = synthetic_room(f)
    room = room - np.interp(1000, f, room)
    pw, _ = flatten.compute_correction(f, room, solver="pointwise", rolloff_db=None, sample_rate=SR)
    cs, _ = flatten.compute_correction(f, room, solver="cascade", rolloff_db=None, sample_rate=SR)
    eq_pw = response.evaluate_eq_response_db(f, BANDS, pw, 1.0, SR)
    eq_cs = response.evaluate_eq_response_db(f, BANDS, cs, 1.0, SR)
    par = parametric.compute_parametric_correction(f, room, n_filters=10, rolloff_db=None, sample_rate=SR)
    eq_par = parametric.filters_response_db(f, par.fc_hz, par.q, par.gains_db, par.type_list(), SR)

    def rel(x):
        return x - np.interp(1000, f, x)

    fig, ax = plt.subplots(figsize=(6.3, 3.0))
    ax.plot(f, room, color="0.55", lw=1.2, label="pomieszczenie (przed korekcją)")
    for curve, col, lab in [(eq_pw, C[1], "graficzny, odwracanie punktowe"),
                            (eq_cs, C[0], "graficzny, solver kaskadowy"),
                            (eq_par, C[2], f"parametryczny ({len(par)} filtrów)")]:
        res = rel(room + curve)
        band = (f >= 40) & (f <= 16000)
        rms = np.sqrt(np.mean(res[band] ** 2))
        ax.plot(f, res, color=col, lw=1.2, label=f"{lab}: RMS {rms:.2f} dB".replace(".", ","))
    log_axis(ax)
    ax.set_ylabel("Poziom względem 1 kHz [dB]")
    ax.legend(fontsize=7, loc="upper right")
    save(fig, "rys_solvery")


def fig_run1():
    labels = ["31", "62", "125", "250", "500", "1k", "2k", "4k", "8k", "16k"]
    before = [-2.39, 6.85, 1.40, 0.28, -0.31, 0, -3.94, -2.94, 8.70, -6.18]
    p1 = [-3.73, -0.27, -3.16, -1.79, -1.18, 0, -0.38, -1.16, 1.27, -1.78]
    p2 = [0.53, 1.43, 0.32, 0.77, -0.01, 0, -0.87, -1.78, -0.32, -1.32]
    x = np.arange(len(labels))
    w = 0.27
    fig, ax = plt.subplots(figsize=(6.3, 2.7))
    ax.bar(x - w, before, w, color="0.6", label="przed (RMS > 100 Hz: 4,19 dB)")
    ax.bar(x, p1, w, color=C[1], label="po przejściu 1 (1,61 dB)")
    ax.bar(x + w, p2, w, color=C[0], label="po przejściu 2 (0,90 dB)")
    ax.axhline(0, color="k", lw=0.6)
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_xlabel("Pasmo [Hz]")
    ax.set_ylabel("Poziom względem 1 kHz [dB]")
    ax.grid(axis="x", visible=False)
    ax.legend(fontsize=7)
    save(fig, "rys_przebieg1")


def fig_verification():
    items = [("L2 Equalizer APO,\nfiltry", 0.000),
             ("L4 własne APO\nw audiodg", 0.014),
             ("L4.5 APO, preset\nparametryczny", 0.006),
             ("L5 demon\nPipeWire", 0.027),
             ("L7.1 demon WASAPI\nobejście", 0.050),
             ("L7.2 demon WASAPI\nkrzywa dla kanałów", 0.097),
             ("L7.3 demon WASAPI\nFIR 16384", 0.052)]
    fig, ax = plt.subplots(figsize=(6.3, 2.8))
    y = np.arange(len(items))
    vals = [v for _, v in items]
    ax.barh(y, vals, color=C[0], height=0.55)
    for yi, v in zip(y, vals):
        text = f"{v:.3f} dB".replace(".", ",") if v else "poniżej 0,001 dB"
        l5 = items[yi][0].startswith("L5")
        ax.text(0.054 if l5 else v + 0.004, yi, text, va="center", fontsize=7)
    # L5 ma własny, ostrzejszy próg
    y5 = next(i for i, (n, _) in enumerate(items) if n.startswith("L5"))
    ax.plot([0.05, 0.05], [y5 - 0.42, y5 + 0.42], color=C[1], ls="--", lw=1)
    ax.text(0.082, y5, "próg L5: 0,05 dB", color=C[1], va="center", fontsize=7)
    ax.axvline(0.25, color=C[1], ls="--", lw=1)
    ax.text(0.245, len(items) - 1, "próg zaliczenia 0,25 dB", color=C[1], ha="right", fontsize=7)
    ax.set_yticks(y)
    ax.set_yticklabels([n for n, _ in items], fontsize=7)
    ax.invert_yaxis()
    ax.keep_y = True
    ax.set_xlim(0, 0.27)
    from matplotlib.ticker import FuncFormatter
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, p: f"{v:.2f}".replace(".", ",")))
    ax.set_xlabel("Maksymalny błąd względem modelu, 20 Hz - 20 kHz [dB]")
    ax.grid(axis="y", visible=False)
    save(fig, "rys_weryfikacja")


def fig_excitation():
    from curvegen import excitation

    fs = 48000
    t_sweep = np.arange(int(0.5 * fs)) / fs
    f1, f2, T = 20.0, 400.0, 0.5
    L = T / np.log(f2 / f1)
    sweep = np.sin(2 * np.pi * f1 * L * (np.exp(t_sweep / L) - 1))
    mls = excitation.make_mls(10)
    noise = excitation.make_noise("pink", int(0.05 * fs), fs, seed=1)
    fig, axs = plt.subplots(3, 1, figsize=(6.3, 3.6))
    axs[0].plot(t_sweep * 1000, sweep, lw=0.4, color=C[0])
    axs[0].set_title("Sweep wykładniczy (dla czytelności zakres zawężony do 20-400 Hz)", fontsize=8)
    axs[1].step(np.arange(200), mls[:200], lw=0.6, color=C[1], where="post")
    axs[1].set_title("MLS rzędu 10 (pierwsze 200 próbek z 1023)", fontsize=8)
    axs[2].plot(np.arange(len(noise)) / fs * 1000, noise / np.max(np.abs(noise)), lw=0.4, color=C[2])
    axs[2].set_title("Szum różowy (50 ms)", fontsize=8)
    axs[0].set_xlabel("Czas [ms]", fontsize=7)
    axs[1].set_xlabel("Numer próbki", fontsize=7)
    axs[2].set_xlabel("Czas [ms]", fontsize=7)
    for a in axs:
        a.set_ylim(-1.2, 1.2)
        a.tick_params(labelsize=7)
    fig.tight_layout()
    save(fig, "rys_pobudzenia")


def fig_rolloff():
    """Dlaczego korekcja nie może wypełniać naturalnego spadku głośnika (przebieg 14)."""
    f = np.geomspace(20, 20000, 600)
    spk = (filters.biquad_response_db(f, "HP", 50, 0.9, 0, SR)
           + filters.biquad_response_db(f, "HP", 50, 0.6, 0, SR)
           + filters.biquad_response_db(f, "LP", 17000, 0.8, 0, SR)
           + filters.biquad_response_db(f, "LP", 17000, 0.6, 0, SR)
           + filters.biquad_response_db(f, "PK", 120, 3, 5, SR)
           + filters.biquad_response_db(f, "PK", 2500, 2, -4, SR))
    spk = spk - np.interp(1000, f, spk)
    lo, hi = flatten.passband(f, spk)
    old = np.clip(-spk, -12, 12)
    new = flatten._target_curve(f, f, spk, False, 0.0)
    fig, ax = plt.subplots(figsize=(6.3, 2.7))
    ax.plot(f, spk, color="0.5", label="głośnik (model)")
    ax.plot(f, old, color=C[1], ls="--", label="cel bez ograniczenia pasma")
    ax.plot(f, new, color=C[0], label="cel z wygaszeniem poza pasmem")
    ax.axvspan(20, lo, color="0.9")
    ax.axvspan(hi, 20000, color="0.9")
    log_axis(ax)
    ax.set_ylim(-35, 15)
    ax.set_ylabel("Poziom [dB]")
    ax.legend(fontsize=7, loc="lower center")
    save(fig, "rys_pasmo")


def fig_harman():
    """Krzywa docelowa Harman tak, jak liczy ją flatten._target_curve
    (flatten.harman_target_db: interpolacja liniowa w skali log-f między
    11 punktami), mnożona przez harman_blend."""
    f = np.geomspace(20, 20000, 800)
    full = flatten.harman_target_db(f)
    fig, ax = plt.subplots(figsize=(6.3, 2.6))
    ax.plot(f, full, color=C[0], label="krzywa Harman (harman_blend = 1)")
    ax.plot(f, 0.5 * full, color=C[1], ls="--", label="częściowe nachylenie (harman_blend = 0,5, domyślne przy --harman)")
    ax.plot(f, 0 * f, color="0.5", lw=0.8, label="płaska")
    ax.plot(flatten._HARMAN_HZ, flatten._HARMAN_DB, "o", color=C[0], ms=3.5, label="11 punktów zapisanych w programie")
    log_axis(ax)
    ax.set_ylim(-10, 6)
    ax.set_ylabel("Poziom docelowy [dB]")
    ax.legend(fontsize=7, loc="lower left")
    fig.tight_layout()
    save(fig, "rys_harman")


def fig_transition():
    """Ograniczenie powyżej częstotliwości przejściowej (--transition-hz 300)
    na pomieszczeniu syntetycznym z testu CurveGen/tests/test_transition.py:
    te same mody wszędzie, odbicia o innych opóźnieniach w każdym z pięciu
    punktów; korekcja dopasowana w punkcie 0 (wygładzanie zmienne), oceniana
    w pozostałych. Zwraca liczby, które podaje tekst."""
    sys.path.insert(0, str(ROOT / "CurveGen" / "tests"))
    import test_transition as tt  # noqa: E402
    F = tt.F
    other_off, other_on, here_off, here_on, labels = [], [], [], [], []
    for seed in tt.SEEDS:
        pos = tt.positions(seed)
        _, eq_off = tt.seat_fit(seed, "var")
        _, eq_on = tt.seat_fit(seed, "var", 300)
        for i, p in enumerate(pos[1:], start=1):
            other_off.append(tt.rms(p + eq_off, 300, 16000, 1 / 6))
            other_on.append(tt.rms(p + eq_on, 300, 16000, 1 / 6))
            labels.append(f"{chr(65 + seed)}{i}")
        here_off.append(tt.rms(pos[0] + eq_off, 40, 300, 1 / 24))
        here_on.append(tt.rms(pos[0] + eq_on, 40, 300, 1 / 24))

    pos = tt.positions(0)
    _, eq_off = tt.seat_fit(0, "var")
    _, eq_on = tt.seat_fit(0, "var", 300)

    fig, (a, b) = plt.subplots(1, 2, figsize=(6.3, 2.9), gridspec_kw={"width_ratios": [1.35, 1]})
    a.plot(F, eq_off - np.interp(1000, F, eq_off), color=C[1], lw=1.1, label="bez ograniczenia")
    a.plot(F, eq_on - np.interp(1000, F, eq_on), color=C[0], lw=1.1, label="z ograniczeniem (300 Hz)")
    a.axvline(300, color="k", lw=0.6, ls="--")
    log_axis(a)
    a.set_ylabel("Korekcja względem 1 kHz [dB]")
    a.set_title("(a) korekcja dopasowana w punkcie A0", fontsize=8)
    lo_, hi_ = a.get_ylim()
    a.set_ylim(lo_, hi_ + 0.28 * (hi_ - lo_))
    a.legend(fontsize=6.5, loc="upper left")

    x = np.arange(len(labels))
    w = 0.38
    b.bar(x - w / 2, other_off, w, color=C[1], label="bez ograniczenia")
    b.bar(x + w / 2, other_on, w, color=C[0], label="z ograniczeniem")
    b.set_xticks(x)
    b.set_xticklabels(labels, fontsize=7)
    b.set_xlabel("Punkt odsłuchu")
    b.set_ylabel("RMS 300 Hz-16 kHz [dB]")
    b.grid(axis="x", visible=False)
    b.set_title("(b) pozostałe punkty, wygładzanie 1/6 okt.", fontsize=8)
    b.set_ylim(0, 1.35 * max(other_off + other_on))
    b.legend(fontsize=6.5, loc="upper right")
    fig.tight_layout()
    save(fig, "rys_przejscie")
    return dict(other_off=np.mean(other_off), other_on=np.mean(other_on),
                better=sum(n < f for n, f in zip(other_on, other_off)), n=len(labels),
                here_off=np.mean(here_off), here_on=np.mean(here_on))


def fig_run16():
    """Przebieg 16, seria końcowa 20261210-room4: obie oceny dla każdej
    krzywej, zmierzone i przewidziane (docs/pl/TEST_RESULTS.md, tabela
    wyników przebiegu 16). Nazwy trybów według dzisiejszego nazewnictwa
    (commit 1ff6e04): ówczesny 'fir' to tryb hybrydowy, ówczesny 'inverse'
    to odwrotność w 1/24 oktawy z pominiętymi wąskimi wycięciami."""
    labels = ["przed", "graficzna\n10 pasm", "parametryczna\n19 filtrów",
              "hybrydowa\n4 + FIR", "odwrotna\n(sam FIR)", "parametryczna\nprzejście 1 + 2"]
    band = [4.39, 2.36, 1.28, 1.80, 3.20, 0.84]
    band_pred = [None, 2.44, 1.27, 1.70, 3.29, 0.97]
    dense = [4.54, 2.75, 1.81, 0.90, 2.09, 1.47]
    dense_pred = [None, 2.89, 1.81, 0.86, 2.19, 1.46]
    x = np.arange(len(labels))
    w = 0.38
    fig, ax = plt.subplots(figsize=(6.3, 2.8))
    ax.bar(x - w / 2, band, w, color=C[0], label="ocena pasmowa (8 pasm, 125 Hz-16 kHz, wzgl. 1 kHz)")
    ax.bar(x + w / 2, dense, w, color=C[1], label="ocena gęsta (co 1/6 okt., 100 Hz-16,1 kHz, wzgl. średniej)")
    for xi, p in zip(x - w / 2, band_pred):
        if p is not None:
            ax.plot([xi - w / 2.4, xi + w / 2.4], [p, p], color="k", lw=1)
    for xi, p in zip(x + w / 2, dense_pred):
        if p is not None:
            ax.plot([xi - w / 2.4, xi + w / 2.4], [p, p], color="k", lw=1)
    ax.plot([], [], color="k", lw=1, label="przewidywanie modelu")
    for xi, v, p in list(zip(x - w / 2, band, band_pred)) + list(zip(x + w / 2, dense, dense_pred)):
        ax.text(xi, max(v, p or 0) + 0.08, f"{v:.2f}".replace(".", ","), ha="center", fontsize=6.5)
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=7)
    ax.set_ylabel("Odchylenie RMS [dB]")
    ax.set_ylim(0, 5.2)
    ax.grid(axis="x", visible=False)
    ax.legend(fontsize=6.5, loc="upper right")
    save(fig, "rys_przebieg16")


def _loop_panel(ax, f, c):
    """Przed / przewidywanie / po jednej krzywej, 0 dB = średnia w zakresie oceny."""
    lo, hi = c["range_hz"]
    ax.axvspan(20, lo, color="0.94", lw=0)
    ax.axvspan(hi, 20000, color="0.94", lw=0)
    ax.axhline(0, color="k", lw=0.5)
    ax.plot(f, c["before"], color=C[1], lw=0.9, label="przed korekcją")
    ax.plot(f, c["after"], color=C[0], lw=1.3, label="po korekcji (pomiar)")
    ax.plot(f, c["predicted"], color="k", lw=0.8, ls=(0, (3, 2)), label="przewidywanie modelu")


def _loop_ticks(ax):
    from matplotlib.ticker import NullFormatter
    log_axis(ax)
    ax.xaxis.set_minor_formatter(NullFormatter())
    ax.set_xticks([20, 100, 1000, 10000])
    ax.set_xticklabels(["20", "100", "1k", "10k"])


def fig_run16_curves():
    """Rys. 7.4: przebieg 16, charakterystyki przed / po dla każdej krzywej."""
    data = json.loads(Path(__file__).with_name("petle.json").read_text("utf-8"))
    f = np.array(data["freq_hz"])
    fig, axes = plt.subplots(3, 2, figsize=(6.3, 6.6), sharex=True, sharey=True)
    for i, (ax, c) in enumerate(zip(axes.flat, data["run16"].values())):
        _loop_panel(ax, f, c)
        _loop_ticks(ax)
        rms = f"{c['rms_before_db']:.2f} → {c['rms_after_db']:.2f} dB".replace(".", ",")
        ax.set_title(f"({'abcde'[i]}) {c['title']}: {rms}", fontsize=7.5)
        ax.set_ylim(-15, 15)
        ax.set_xlabel("")
    for ax in (axes[1, 1], axes[2, 0]):
        ax.set_xlabel("Częstotliwość [Hz]")
        ax.tick_params(labelbottom=True)
    for ax in axes[:, 0]:
        ax.set_ylabel("Poziom względny [dB]")
    last = axes[2, 1]
    last.axis("off")
    last.legend(*axes[0, 0].get_legend_handles_labels(), fontsize=8, loc="center")
    fig.subplots_adjust(hspace=0.24, wspace=0.08)
    save(fig, "rys_przebieg16_krzywe")


def fig_run17_loop():
    """Rys. 7.6: przebieg 17, pętla programu w komorze, cel płaski i Harman."""
    data = json.loads(Path(__file__).with_name("petle.json").read_text("utf-8"))
    f = np.array(data["freq_hz"])
    flat, harman = data["run17"].values()
    fig, (a, b) = plt.subplots(1, 2, figsize=(6.3, 3.1), sharey=True)
    for ax, c in ((a, flat), (b, harman)):
        _loop_panel(ax, f, c)
        _loop_ticks(ax)
    lo, hi = harman["range_hz"]
    t = flatten.harman_target_db(f)
    grid = lo * 2 ** (np.arange(int(np.log2(hi / lo) * 6) + 1) / 6)
    b.plot(f, t - flatten.harman_target_db(grid).mean(), color=C[2], lw=1, label="krzywa docelowa")
    a.set_ylabel("Poziom względny [dB]")
    a.set_ylim(-35, 15)
    a.set_title("(a) cel płaski", fontsize=8)
    b.set_title("(b) cel: krzywa Harman", fontsize=8)
    fig.legend(*b.get_legend_handles_labels(), fontsize=7, loc="lower center", ncol=4)
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    save(fig, "rys_przebieg17_petla")


def fig_run17():
    """Przebieg 17: XL2 wobec programu (wspólny mikrofon pomiarowy), pasma tercjowe
    (przebieg17.json, liczony skryptem przebieg17.py)."""
    data = json.loads(Path(__file__).with_name("przebieg17.json").read_text("utf-8"))
    f = np.array(data["bands_hz"])
    s = data["series"]
    lo, hi = f[data["used"][0]] / 10 ** 0.05, f[data["used"][1] - 1] * 10 ** 0.05
    show = slice(12, 35)  # 100 Hz-16 kHz
    fig, (a, b) = plt.subplots(2, 1, figsize=(6.3, 4.6), sharex=True, gridspec_kw={"height_ratios": [1.6, 1]})
    for ax in (a, b):
        ax.axvspan(85, lo, color="0.93", lw=0)
        ax.axvspan(hi, 18500, color="0.93", lw=0)
    for key, c, name in (("white_off", C[1], "bez korekcji"), ("white_on", C[0], "z korekcją")):
        a.plot(f[show], s[key]["program_db"][show], color=c, lw=1.3, label=f"program, {name}")
        a.plot(f[show], s[key]["xl2_db"][show], color=c, ls="", marker="o", ms=4.5, mfc="none",
               label=f"XL2, {name}")
    a.set_ylabel("Poziom względny [dB]")
    a.set_title("(a) charakterystyka w pasmach 1/3 oktawy, pobudzenie MLS", fontsize=8)
    a.legend(fontsize=7, loc="lower center", ncol=2)
    for key, c, m, name in (("white_off", C[1], "o", "MLS, bez korekcji"), ("pink_off", C[1], "^", "szum różowy, bez korekcji"),
                            ("white_on", C[0], "o", "MLS, z korekcją"), ("pink_on", C[0], "^", "szum różowy, z korekcją")):
        d = np.array(s[key]["xl2_db"]) - np.array(s[key]["program_db"])
        b.plot(f[show], d[show], color=c, lw=0.8, marker=m, ms=3, ls="-" if m == "o" else "--", label=name)
    b.axhline(0, color="k", lw=0.6)
    b.set_ylim(-2, 2)
    b.set_ylabel("Różnica [dB]")
    b.set_title("(b) XL2 minus program", fontsize=8)
    b.legend(fontsize=6.5, loc="upper center", ncol=4, columnspacing=1)
    log_axis(b)
    b.set_xlim(85, 18500)
    a.set_xlabel("")
    fig.tight_layout()
    save(fig, "rys_miernik")


# -- Rozdział 2: model pomieszczenia, przesunięcie zegarów, interpolacja -----

ROOM = (5.0, 4.0, 2.5)        # wymiary pokoju z przykładu w podrozdziale 2.2.1 [m]
ROOM_T60 = 0.4                # czas pogłosu [s]
ROOM_SRC = (0.6, 0.5, 0.9)    # głośnik
ROOM_RCV = (3.3, 1.7, 1.1)    # słuchacz
C_SOUND = 343.0


def _room_modes(fmax):
    """Mody pokoju prostopadłościennego o sztywnych ścianach (wzór 2.4)."""
    Lx, Ly, Lz = ROOM
    out = []
    nx_max, ny_max, nz_max = (int(2 * fmax * L / C_SOUND) + 1 for L in ROOM)
    for nx in range(nx_max + 1):
        for ny in range(ny_max + 1):
            for nz in range(nz_max + 1):
                if nx == ny == nz == 0:
                    continue
                f = C_SOUND / 2 * np.sqrt((nx / Lx) ** 2 + (ny / Ly) ** 2 + (nz / Lz) ** 2)
                if f > fmax:
                    continue
                psi = 1.0
                for n, L, a, b in zip((nx, ny, nz), ROOM, ROOM_SRC, ROOM_RCV):
                    psi *= np.cos(n * np.pi * a / L) * np.cos(n * np.pi * b / L) * (2.0 if n else 1.0)
                out.append((f, psi, (nx, ny, nz)))
    return out


def fig_room():
    """Rys. 2.1: model pokoju jako suma modów (charakterystyka i odpowiedź impulsowa)."""
    delta = 6.91 / ROOM_T60                      # stała tłumienia: 60 dB w czasie T60
    modes = _room_modes(1500)
    f = np.geomspace(20, 1000, 3000)
    w = 2 * np.pi * f
    H = np.zeros_like(f, dtype=complex)
    for fn, psi, _ in modes:
        wn = 2 * np.pi * fn
        H += psi * w / (wn ** 2 - w ** 2 + 2j * delta * w)
    L = 20 * np.log10(np.abs(H))
    L -= np.median(L[(f > 300) & (f < 1000)])
    fs_schroeder = 2000 * np.sqrt(ROOM_T60 / np.prod(ROOM))

    fs_ir = 4000
    t = np.arange(int(0.6 * fs_ir)) / fs_ir
    h = np.zeros_like(t)
    for fn, psi, _ in modes:
        if fn < 500:
            h += psi * np.exp(-delta * t) * np.sin(2 * np.pi * fn * t)
    h /= np.max(np.abs(h))

    fig, (a0, a1) = plt.subplots(1, 2, figsize=(6.3, 2.6), gridspec_kw={"width_ratios": [1, 1.6]})
    a0.plot(t * 1000, h, lw=0.4, color=C[0])
    a0.set_xlabel("Czas [ms]")
    a0.set_ylabel("Amplituda (unormowana)")
    a0.set_title("Odpowiedź impulsowa (mody do 500 Hz)", fontsize=8)
    a1.plot(f, L, lw=0.7, color=C[0])
    log_axis(a1, 20, 1000)
    a1.set_xticks([20, 50, 100, 200, 500, 1000])
    a1.set_xticklabels(["20", "50", "100", "200", "500", "1k"])
    from matplotlib.ticker import NullFormatter
    a1.xaxis.set_minor_formatter(NullFormatter())
    a1.axvline(fs_schroeder, color=C[1], ls="--", lw=0.9)
    a1.text(fs_schroeder * 1.06, -30, f"$f_S$ ≈ {fs_schroeder:.0f} Hz",
            color=C[1], fontsize=7)
    a1.axvspan(20, fs_schroeder, color=C[0], alpha=0.05)
    a1.set_ylim(-52, 15)
    kinds = {1: ("osiowe", C[1]), 2: ("styczne", C[2]), 3: ("ukośne", C[3])}
    seen = set()
    last_label = 0.0
    for fn, psi, n in sorted(modes):
        if fn > fs_schroeder:
            break
        k = sum(1 for v in n if v)
        name, col = kinds[k]
        a1.plot([fn, fn], [-52, -46], color=col, lw=0.9,
                label=None if k in seen else f"mody {name}")
        seen.add(k)
        if fn < 100 and fn > last_label * 1.06:
            last_label = fn
            a1.text(fn, -45, f"{n[0]}{n[1]}{n[2]}", rotation=90, fontsize=5.5,
                    ha="center", va="bottom", color=col)
    a1.legend(fontsize=6.5, loc="upper left", ncol=3, handlelength=1.0)
    a1.set_ylabel("Poziom [dB]")
    a1.set_title("Charakterystyka amplitudowa; u dołu częstotliwości modów", fontsize=8)
    fig.tight_layout()
    save(fig, "rys_pomieszczenie")


def fig_clock_offset():
    """Rys. 2.4: prosta dopasowana do opóźnień okien, MNK i estymator Theila."""
    from scipy.stats import theilslopes

    rng = np.random.default_rng(3)
    fs = 48000
    eps = -70e-6
    t = np.linspace(0.5, 11.5, 32) * fs                 # położenia okien [próbki]
    d = eps * t + rng.normal(0, 0.15, t.size)            # opóźnienie względem d0 [próbki]
    bad = 6
    d[bad] += 17.0                                       # okno przerzucone na odbicie
    ls = np.polyfit(t, d, 1)
    ts = theilslopes(d, t)
    fig, ax = plt.subplots(figsize=(6.3, 2.6))
    ax.plot(t / fs, d, "o", ms=3, color=C[0], label="opóźnienia okien")
    ax.plot(t[bad] / fs, d[bad], "o", ms=6, mfc="none", color=C[1], label="okno błędnie wyszukane")
    tt = np.array([0, 12]) * fs
    ax.plot(tt / fs, np.polyval(ls, tt), color=C[1], lw=1,
            label=f"najmniejsze kwadraty: {ls[0] * 1e6:.0f} ppm")
    ax.plot(tt / fs, ts.slope * tt + ts.intercept, color=C[2], lw=1.2, ls="--",
            label=f"estymator Theila: {ts.slope * 1e6:.0f} ppm")
    ax.set_xlabel("Położenie okna w sygnale pobudzenia [s]")
    ax.set_ylabel("Opóźnienie względem $d_0$ [próbki]")
    ax.legend(fontsize=7, loc="upper right")
    fig.tight_layout()
    save(fig, "rys_przesuniecie")


def fig_interpolation():
    """Rys. 2.5: interpolacja sumą funkcji sinc i jądro obcięte oknem Kaisera."""
    n = np.arange(-6, 7)
    x = 0.8 * np.sin(2 * np.pi * 0.11 * n + 0.4) + 0.4 * np.sin(2 * np.pi * 0.27 * n)
    t = np.linspace(-6, 6, 1200)
    fig, (a0, a1) = plt.subplots(1, 2, figsize=(6.3, 2.6))
    total = np.zeros_like(t)
    for k, xk in zip(n, x):
        comp = xk * np.sinc(t - k)
        total += comp
        a0.plot(t, comp, lw=0.4, color="0.6")
    a0.plot(t, total, lw=1.1, color=C[0], label="suma funkcji sinc")
    a0.stem(n, x, linefmt=C[1], markerfmt="o", basefmt=" ", label="próbki $x[n]$")
    a0.set_xlabel("Czas [okresy próbkowania $T_s$]")
    a0.set_title("Próbki i przesunięte funkcje sinc", fontsize=8)
    a0.set_ylim(-1.5, 2.1)
    a0.legend(fontsize=7, loc="upper left", ncol=2)
    K, beta = 8, 9.0
    u = np.linspace(-10, 10, 2000)
    win = np.where(np.abs(u) < K, np.i0(beta * np.sqrt(np.clip(1 - (u / K) ** 2, 0, None))) / np.i0(beta), 0.0)
    a1.plot(u, np.sinc(u), lw=0.8, color="0.5", label="sinc (nieskończona)")
    a1.plot(u, np.sinc(u) * win, lw=1.1, color=C[0], label=f"z oknem Kaisera, 2K = {2 * K}, β = {beta:g}")
    a1.plot(u, win, lw=0.7, ls="--", color=C[2], label="okno Kaisera")
    a1.set_xlabel("$(t - nT_s)/T_s$")
    a1.set_title("Funkcja interpolująca", fontsize=8)
    a1.set_ylim(-0.3, 1.75)
    a1.legend(fontsize=7, loc="upper right")
    fig.tight_layout()
    save(fig, "rys_interpolacja")


if __name__ == "__main__":
    fig_room()
    fig_clock_offset()
    fig_interpolation()
    fig_biquads()
    fig_solvers()
    fig_run1()
    fig_run16()
    fig_run16_curves()
    fig_run17()
    fig_run17_loop()
    fig_verification()
    fig_excitation()
    fig_rolloff()
    fig_harman()
    print(fig_transition())
