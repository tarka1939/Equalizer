"""Live-test steps for the GUI's "Measure & Test" tab, each writing a JSON report.

The GUI does not parse human-readable output. Every step here writes a report
(schema in report.py) with `--json PATH`: the plots, the pass criteria and the
files the step wrote. Progress goes to stdout as ASCII lines, the first word of
which is PROGRESS for the GUI's status line. Exit codes, like loopback.py's:
0 pass (or informational), 1 fail, 2 error -- a device, a file, the rig; the
report then says what.

Steps that play audio -- `level`, `capture` and `compare-methods` -- do so
only when run, and refuse an amplitude above ACOUSTIC_MAX_AMP (-3 dBFS)
whatever the caller asks. That amplitude is the *peak* for every method; MLS
is scaled down further by excitation.pick_level (its RMS equals its peak).
Everything else is offline and tested on synthetic WAVs (tests/test_livetest.py).

  python livetest.py devices   --json d.json
  python livetest.py level     --out-dev DC04U --in-dev UMIK --amp 0.03 --channel L --json l.json
  python livetest.py capture   --out-dev DC04U --in-dev UMIK --amp 0.03 --channel L --takes 3 \
                               --prefix run/before_L [--mic-cal umik.txt] --json c.json \
                               [--method mls|sweep|noise] [--noise pink|white] \
                               [--mls-order 16] [--noise-dur 10]
  python livetest.py compare-methods --out-dev DC04U --in-dev UMIK --amp 0.03 --channel L \
                               --methods sweep,mls,noise --prefix run/methods_L --json m.json
  python livetest.py analyze   --ir a.wav b.wav c.wav [--mic-cal umik.txt] --json a.json
  python livetest.py predict   --config curve.txt --channel-ir L=before_L.wav --json p.json
  python livetest.py compare   --config curve.txt --before-ir L=b.wav --after-ir L=a.wav \
                               [--mode parametric|graphic] [--reference-rms L=1.4] --json r.json
  python livetest.py l2configs --out-dir run --json g.json

Pass criteria are LIVE_TEST_PLAN.md's L3 table. They are computed the way
TEST_RESULTS.md Run 1 computed them: CurveGen's own view of a measurement
(load_impulse_response, 1/3-octave smoothing, the ten band centres),
referenced to 1 kHz. RMS deviation is the RMS of those band values above
100 Hz, not mean-removed -- that reproduces Run 1's pass-1 figure of 1.61 dB.
The --smoothing option changes only the plotted curves, never a verdict.

Run from this directory, like capture.py and loopback.py.
"""
from __future__ import annotations

import argparse
import os
import sys
import traceback

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.join(HERE, ".."))

from report import make_report, write_json_report  # noqa: E402
from curvegen import measurement  # noqa: E402
from curvegen.target import deviation_db, load_target  # noqa: E402
from curvegen.flatten import DEFAULT_BAND_HZ, passband  # noqa: E402
from curvegen.response import evaluate_eq_response_db  # noqa: E402

# Hard cap for anything played into a speaker: -3 dBFS (-6 until 2026-12-14,
# raised at the user's request so that quiet speakers can be measured at a
# usable level; still below full scale). The GUI's slider stops at the same
# level and asks before -20 dBFS; this is the last line, for a typo or a bad
# setting.
ACOUSTIC_MAX_AMP = 10 ** (-3 / 20)      # 0.707946
# The GUI sends --amp rounded to 5 decimals (LiveTestSafety.ToAmp), so its own
# cap arrives just above the exact one (-6 dBFS came as 0.50119 against
# 0.501187, and was refused, 2026-12-14). Accept up to half a step of that
# rounding above the cap.
AMP_ROUNDING = 0.5e-5
LEVEL_DUR = 2.0                 # level-check sweep, seconds (same sweep shape)
REF_HZ = 1000.0
CRITERIA_MIN_HZ = 100.0         # "above 100 Hz", LIVE_TEST_PLAN.md L3
REPEAT_MAX_SPREAD_DB = 0.1      # L3.1
L32_MAX_RMS_DB = 1.61           # L3.2: Run 1's pointwise solver after one pass
L32_MAX_WORST_DB = 3.2          # L3.2: worst band
L33_MAX_MODEL_ERR_DB = 1.2      # L3.3: Run 1 measured 1.19
BAND_SMOOTHING = 1 / 3          # CurveGen's own smoothing, used for every verdict
GRID_POINTS = 600


def progress(i, n, text):
    print(f"PROGRESS {i}/{n} {text}", flush=True)


# --------------------------------------------------------------------------
# Measurement analysis (offline)
# --------------------------------------------------------------------------

def load_response(path, calibration=None):
    """(freqs, magnitude_db, sr) of an IR WAV, with the mic calibration removed."""
    freqs, mag, sr = measurement.load_impulse_response(path, 0)
    if calibration is not None:
        mag = measurement.apply_calibration(freqs, mag, calibration)
    return freqs, mag, sr


def smoothed(freqs, mag, fraction):
    if not fraction:
        return mag
    return measurement.smooth_octave(freqs, mag, fraction=fraction)[1]


def at_hz(freqs, mag, hz):
    """Log-frequency interpolation, as CurveGen's band lookup does it."""
    pos = freqs > 0
    return np.interp(np.log10(np.asarray(hz, dtype=float)), np.log10(freqs[pos]), mag[pos])


def display_grid(sr):
    return np.geomspace(20.0, min(20000.0, 0.49 * sr), GRID_POINTS)


def band_list(sr):
    return [float(b) for b in DEFAULT_BAND_HZ if b < 0.5 * sr]


def band_values(freqs, mag, sr):
    """CurveGen's band view: 1/3-octave smoothed, at the band centres, ref 1 kHz."""
    s = smoothed(freqs, mag, BAND_SMOOTHING)
    bands = band_list(sr)
    return bands, at_hz(freqs, s, bands) - at_hz(freqs, s, REF_HZ)


def rms_above(bands, values, min_hz=CRITERIA_MIN_HZ):
    v = np.array([x for b, x in zip(bands, values) if b > min_hz])
    return float(np.sqrt(np.mean(v ** 2))) if len(v) else float("nan")


def worst_above(bands, values, min_hz=CRITERIA_MIN_HZ):
    v = np.array([abs(x) for b, x in zip(bands, values) if b > min_hz])
    return float(np.max(v)) if len(v) else float("nan")


# The second score (TEST_RESULTS run 16). The band score above reads 8
# points above 100 Hz, an octave apart, relative to 1 kHz, and includes
# 16 kHz: a curve whose 1 kHz falls in a narrow dip it leaves alone reads
# high everywhere, a dip on one of the 8 points counts as an eighth of the
# score and one between them as nothing, and the speaker's own treble
# roll-off, which every curve leaves alone on purpose, is scored as an error.
# On a real room the inverse curve, flat within about 1 dB from 300 Hz to
# 12 kHz, scored 3.20 dB RMS that way. This one samples the 1/6-octave
# smoothed response every 1/6 octave from 100 Hz to the top of the passband
# the auto-EQ itself finds on the before measurement, relative to the mean
# level over that range. The band score stays the headline: it is what
# run 1 and LIVE_TEST_PLAN L3 use.
DENSE_FRACTION = 1 / 6
DENSE_STEPS_PER_OCTAVE = 6


def dense_range(freqs, mag):
    """(100 Hz, the top of the passband the auto-EQ finds) on a measurement."""
    _, hi = passband(freqs, smoothed(freqs, mag, BAND_SMOOTHING))
    return CRITERIA_MIN_HZ, float(hi)


def dense_score(freqs, mag, lo, hi, target=None):
    """(rms, worst) of the 1/6-octave response, every 1/6 octave over
    lo..hi, relative to its mean level there (and to `target`, if given)."""
    if hi <= lo * 2 ** (1 / DENSE_STEPS_PER_OCTAVE):
        return float("nan"), float("nan")
    n = int(np.floor(np.log2(hi / lo) * DENSE_STEPS_PER_OCTAVE)) + 1
    grid = lo * 2.0 ** (np.arange(n) / DENSE_STEPS_PER_OCTAVE)
    v = at_hz(freqs, smoothed(freqs, mag, DENSE_FRACTION), grid)
    v = np.asarray(deviation_db(grid, v, target), dtype=float)
    v = v - v.mean()
    return float(np.sqrt(np.mean(v ** 2))), float(np.max(np.abs(v)))


class Measured:
    """One IR as every step sees it: plot curve and band values."""

    def __init__(self, path, calibration=None, fraction=1 / 6):
        self.path = path
        self.fraction = fraction
        self.freqs, self.mag, self.sr = load_response(path, calibration)
        self.grid = display_grid(self.sr)
        self.curve, self.bands, self.band_db = self._views(self.mag)

    def _views(self, mag):
        disp = smoothed(self.freqs, mag, self.fraction)
        curve = at_hz(self.freqs, disp, self.grid) - at_hz(self.freqs, disp, REF_HZ)
        bands, band_db = band_values(self.freqs, mag, self.sr)
        return curve, bands, band_db

    def plus(self, extra_db):
        """(curve, band_db) of this measurement with `extra_db` (per bin) added
        *before* smoothing -- what measuring it through that filter would give."""
        curve, _, band_db = self._views(self.mag + extra_db)
        return curve, band_db

    def on(self, grid):
        return np.interp(np.log10(grid), np.log10(self.grid), self.curve)


def fraction_of(n):
    """--smoothing N -> 1/N octave; 0 -> none."""
    return (1.0 / n) if n and n > 0 else 0.0


def smoothing_label(n):
    return f"1/{n:g} octave" if n and n > 0 else "none"


def cal_plot_series(calibration):
    if calibration is None:
        return []
    hz, db = calibration
    return [{"name": "mic calibration (removed)", "x": hz, "y": db, "style": "dotted"}]


IR_VIEW_MS = (-2.0, 20.0)      # the impulse itself: around its peak
ETC_VIEW_MS = (-10.0, 300.0)   # energy-time: the decay, reflections, the noise floor
ETC_BLOCK_MS = 0.25            # one plotted point per block (its loudest sample)


def ir_plots(paths):
    """Two plots of each take's impulse response, time 0 at its peak: the
    impulse (linear, each take scaled to its own peak) and its energy-time
    curve (dB re the peak; the loudest sample in every ETC_BLOCK_MS), where
    reflections and the end of the decay into the noise show."""
    from scipy.io import wavfile
    imp, etc = [], []
    for i, p in enumerate(paths):
        sr, h = wavfile.read(p)
        h = np.asarray(h, dtype=np.float64)
        if h.ndim > 1:
            h = h[:, 0]
        k = int(np.argmax(np.abs(h)))
        peak = float(abs(h[k])) or 1.0
        t = (np.arange(len(h)) - k) * 1000.0 / sr
        win = (t >= IR_VIEW_MS[0]) & (t <= IR_VIEW_MS[1])
        imp.append({"name": f"take {i + 1}", "x": t[win], "y": h[win] / peak, "style": "solid"})
        a = max(0, k + int(ETC_VIEW_MS[0] * sr / 1000))
        b = min(len(h), k + int(ETC_VIEW_MS[1] * sr / 1000))
        blk = max(1, int(ETC_BLOCK_MS * sr / 1000))
        seg = np.abs(h[a:b]) / peak
        n = len(seg) // blk
        if n == 0:
            continue
        env = seg[:n * blk].reshape(n, blk).max(axis=1)
        tt = (a + np.arange(n) * blk + blk / 2 - k) * 1000.0 / sr
        etc.append({"name": f"take {i + 1}", "x": tt,
                    "y": np.maximum(20 * np.log10(env + 1e-12), -120.0), "style": "solid"})
    return [{"title": "Impulse response (time 0 = peak, each take scaled to its peak)",
             "x_label": "Time (ms)", "y_label": "Amplitude (peak = 1)", "log_x": False,
             "series": imp},
            {"title": "Impulse response, energy-time curve",
             "x_label": "Time (ms)", "y_label": "dB re peak", "log_x": False,
             "y_min": -100.0, "y_max": 0.0, "series": etc}]


SPECTRUM_TITLE = "Spectrum at the microphone: the test signal and the silence before it (1/6 octave)"


def spectrum_plot(entries, title=SPECTRUM_TITLE):
    """[(name, freqs, signal_db, noise_db or None)] -> one plot of what the
    microphone heard: while the test signal played (solid) and in the
    silence before it (dashed), in the same relative dB
    (measurement.noise_spectra), so the gap between them is the SNR and the
    signal's shape shows the excitation, the speaker and the room together."""
    series = []
    for name, f, sig, noise in entries:
        series.append({"name": f"{name}: signal", "x": f, "y": sig, "style": "solid"})
        if noise is not None:
            series.append({"name": f"{name}: background noise", "x": f, "y": noise,
                           "style": "dashed"})
    return {"title": title, "x_label": "Frequency (Hz)", "y_label": "Level (dB, relative)",
            "log_x": True, "series": series}


def snr_plots(stats, min_snr_db=None):
    """Every take's spectrum against the silence before it, and every take's
    signal-to-noise ratio with the dead-zone threshold."""
    from curvegen import measurement
    thr = measurement.DEFAULT_MIN_SNR_DB if min_snr_db is None else float(min_snr_db)
    spectra = spectrum_plot([(f"take {k}", s["snr_freqs"], s["snr_signal_db"], s["snr_noise_db"])
                             for k, s in enumerate(stats, start=1)])
    ratio = {"title": "Signal-to-noise ratio: below the line is a dead zone the auto-EQ leaves alone",
             "x_label": "Frequency (Hz)", "y_label": "SNR (dB)", "log_x": True,
             "series": [{"name": f"take {k}", "x": s["snr_freqs"], "y": s["snr_db_curve"],
                         "style": "solid"} for k, s in enumerate(stats, start=1)],
             "hlines": [{"y": thr, "label": f"{thr:g} dB"}]}
    return [spectra, ratio]


def analyze_irs(paths, calibration=None, smoothing=6, label=None, kind="analyze"):
    """Response of each take and, with two or more, the L3.1 repeatability gate."""
    takes = [Measured(p, calibration, fraction_of(smoothing)) for p in paths]
    grid = takes[0].grid
    name = f" {label}" if label else ""
    resp = {"title": f"Frequency response{name} (ref. 1 kHz, smoothing "
                     f"{smoothing_label(smoothing)})",
            "x_label": "Frequency (Hz)", "y_label": "dB re 1 kHz", "log_x": True,
            "series": [{"name": f"take {i + 1}", "x": grid, "y": t.on(grid), "style": "solid"}
                       for i, t in enumerate(takes)]
            + cal_plot_series(calibration)}
    summary = [f"{len(takes)} take(s){name}, {takes[0].sr} Hz"
               + (", mic calibration applied" if calibration is not None else
                  ", NO mic calibration")]
    bands = takes[0].bands
    table = np.array([t.band_db for t in takes])
    summary.append("Band (Hz)  " + " ".join(f"{b:>7.0f}" for b in bands))
    for i, row in enumerate(table):
        summary.append(f"take {i + 1:<5}" + " ".join(f"{v:>+7.2f}" for v in row))
    criteria, plots, verdict = [], [resp] + ir_plots(paths), "info"
    data = {"bands_hz": bands, "band_db": table, "sample_rate": takes[0].sr,
            "rms_above_100_db": [rms_above(bands, r) for r in table]}
    if len(takes) >= 2:
        spread = table.max(axis=0) - table.min(axis=0)
        above = np.array([s for b, s in zip(bands, spread) if b > CRITERIA_MIN_HZ])
        worst, mean = float(above.max()), float(above.mean())
        ok = worst <= REPEAT_MAX_SPREAD_DB
        verdict = "pass" if ok else "fail"
        criteria.append({"id": "L3.1", "text": f"Repeatability: band spread above "
                                               f"{CRITERIA_MIN_HZ:g} Hz, {len(takes)} takes",
                         "value": worst, "threshold": REPEAT_MAX_SPREAD_DB, "unit": "dB",
                         "pass": bool(ok)})
        summary.append("spread     " + " ".join(f"{v:>7.2f}" for v in spread))
        summary.append(f"spread above {CRITERIA_MIN_HZ:g} Hz: max {worst:.2f} dB, "
                       f"mean {mean:.2f} dB (pass <= {REPEAT_MAX_SPREAD_DB} dB)")
        curves = np.array([t.on(grid) for t in takes])
        plots.append({"title": "Repeatability: spread between takes", "x_label": "Frequency (Hz)",
                      "y_label": "max - min (dB)", "log_x": True, "y_min": 0.0,
                      "series": [{"name": "spread (plot smoothing)", "x": grid,
                                  "y": curves.max(axis=0) - curves.min(axis=0), "style": "solid"},
                                 {"name": "band spread (criterion)", "x": bands, "y": spread,
                                  "style": "markers"}],
                      "hlines": [{"y": REPEAT_MAX_SPREAD_DB, "label": "L3.1 limit"}]})
        data.update(spread_db=spread, spread_max_above_100_db=worst,
                    spread_mean_above_100_db=mean)
    return make_report(kind, f"Acoustic measurement{name}", verdict, summary, criteria, plots,
                       files={f"take{i + 1}": p for i, p in enumerate(paths)}, data=data)


# --------------------------------------------------------------------------
# Correction: predicted and measured
# --------------------------------------------------------------------------

def load_config(path):
    """Per-channel (preamp, filters) of an Equalizer APO config, as loopback.py reads it."""
    import loopback        # imports no audio module until a device is used
    return loopback.parse_eqapo(path, n_channels=MODEL_CHANNELS)


# The config is modelled per position label, not per device: every label is
# placed by the 7.1 layout, here and in load_config alike, so L, R, C, RL, RR,
# SL and SR each have their own chain whatever the device has (a quad
# interface's RL and RR included).
MODEL_CHANNELS = 8


def channel_index(label):
    up = str(label).strip().upper()
    if up == "ALL":
        return 0
    from curvegen import channels
    try:
        idx = channels.stream_index(up, MODEL_CHANNELS)
    except ValueError:
        idx = -1
    if not (0 <= idx < MODEL_CHANNELS):
        raise SystemExit(f"channel {label!r}: use L, R, C, LFE, RL, RR, SL, SR or 1-8")
    return idx


def correction_db(chan, freqs, sr):
    """What the config does to one channel: cascade + shelves + preamp, absolute dB."""
    if not chan["filters"] and not chan.get("graphiceq"):
        return np.full(len(freqs), chan["preamp"], dtype=float)
    # loopback.expected_db models shelves (EqFilter.type) and GraphicEQ
    # curves too, which a layered EQ project's user and curve layers contain.
    import loopback        # imports no audio module until a device is used
    return loopback.expected_db(chan, np.asarray(freqs, dtype=float), sr)


def predicted(meas, chan):
    """before + correction, referenced to 1 kHz like every other curve.

    The correction is added to the unsmoothed spectrum and the sum smoothed,
    exactly as a re-measurement through it would be. Adding it to the smoothed
    band values instead is ~0.15 dB off next to a deep filter, because
    smoothing a sum is not the sum of the smoothed parts.
    """
    extra = np.zeros(len(meas.freqs))
    pos = meas.freqs > 0
    extra[pos] = correction_db(chan, meas.freqs[pos], meas.sr)
    return meas.plus(extra)


def parse_pairs(specs, what):
    out = []
    for spec in specs or []:
        if "=" not in spec:
            raise SystemExit(f"{what} expects LABEL=PATH, got {spec!r}")
        label, path = spec.split("=", 1)
        out.append((label.strip().upper(), path.strip()))
    return out


def _target_series(tgt, grid):
    return [] if tgt is None else [{"name": f"target ({tgt.name})", "x": grid,
                                    "y": tgt.at(grid), "style": "dotted"}]


def predict_report(config, channel_irs, calibration=None, smoothing=6, target=None):
    """`target` (a file path) judges against a target curve instead of flat."""
    chans = load_config(config)
    tgt = load_target(target) if target else None
    plots, summary, data = [], [f"config: {config}"], {}
    if tgt is not None:
        summary.append(f"target: {target} (RMS figures are deviation from it)")
    for label, path in channel_irs:
        meas = Measured(path, calibration, fraction_of(smoothing))
        chan = chans[channel_index(label)]
        curve, band_pred = predicted(meas, chan)
        corr = correction_db(chan, meas.grid, meas.sr)
        plots.append({"title": f"{label}: before, correction and predicted result",
                      "x_label": "Frequency (Hz)", "y_label": "dB", "log_x": True,
                      "series": [{"name": "before (ref. 1 kHz)", "x": meas.grid, "y": meas.curve,
                                  "style": "solid"},
                                 {"name": "correction incl. preamp", "x": meas.grid, "y": corr,
                                  "style": "dashed"},
                                 {"name": "predicted after (ref. 1 kHz)", "x": meas.grid,
                                  "y": curve, "style": "solid"}]
                                + _target_series(tgt, meas.grid)})
        rb = rms_above(meas.bands, deviation_db(meas.bands, meas.band_db, tgt))
        rp = rms_above(meas.bands, deviation_db(meas.bands, band_pred, tgt))
        summary.append(f"[{label}] preamp {chan['preamp']:+.2f} dB, {len(chan['filters'])} "
                       f"filters; RMS above {CRITERIA_MIN_HZ:g} Hz: before {rb:.2f} dB, "
                       f"predicted {rp:.2f} dB")
        data[label] = {"rms_before_db": rb, "rms_predicted_db": rp,
                       "band_predicted_db": band_pred, "bands_hz": meas.bands,
                       "preamp_db": chan["preamp"], "filters": chan["filters"]}
    with open(config, encoding="utf-8") as f:
        data["config_text"] = f.read()
    return make_report("predict", "Correction curve and predicted result", "info", summary,
                       [], plots, files={"config": config}, data=data)


def compare_report(config, before, after, calibration=None, smoothing=6, mode="parametric",
                   reference_rms=None, target=None):
    """LIVE_TEST_PLAN.md L3.2-L3.5 for one corrected measurement.

    `before` / `after` are [(label, path)]; `reference_rms` {label: dB} is
    L3.2's graphic result for L3.4 to beat. `mode` is the solver that made
    `config`: parametric (auto-EQ, the default) is judged by L3.3, L3.4 and
    "flatter"; graphic by L3.2 instead of L3.4. Without a graphic reference
    L3.4 is shown but not judged.

    `target` (a file path): every RMS / worst-band figure is the deviation
    from that target curve instead of from flat, so "flatter" reads "closer
    to the target". The model check (L3.3) does not depend on it.
    """
    chans = load_config(config)
    tgt = load_target(target) if target else None
    after_by = dict(after)
    criteria, plots, summary, data = [], [], [f"config: {config} ({mode})"], {}
    if tgt is not None:
        summary.append(f"target: {target} (RMS and worst band are deviation from it)")
    per_channel = len(before) > 1
    for label, bpath in before:
        if label not in after_by:
            raise SystemExit(f"no after-measurement for channel {label}")
        b = Measured(bpath, calibration, fraction_of(smoothing))
        a = Measured(after_by[label], calibration, fraction_of(smoothing))
        chan = chans[channel_index(label)]
        pred_curve, pred_band = predicted(b, chan)
        bands = b.bands
        dev_b = deviation_db(bands, b.band_db, tgt)
        dev_a = deviation_db(bands, a.band_db, tgt)
        rb, ra = rms_above(bands, dev_b), rms_above(bands, dev_a)
        worst = worst_above(bands, dev_a)
        model = worst_above(bands, np.asarray(a.band_db) - pred_band)
        lo, hi = dense_range(b.freqs, b.mag)
        extra = np.zeros(len(b.freqs))
        pos = b.freqs > 0
        extra[pos] = correction_db(chan, b.freqs[pos], b.sr)
        d_b = dense_score(b.freqs, b.mag, lo, hi, tgt)
        d_p = dense_score(b.freqs, b.mag + extra, lo, hi, tgt)
        d_a = dense_score(a.freqs, a.mag, lo, hi, tgt)
        grid = b.grid
        plots.append({"title": f"{label}: before / predicted / measured after (ref. 1 kHz)",
                      "x_label": "Frequency (Hz)", "y_label": "dB re 1 kHz", "log_x": True,
                      "series": [{"name": "before", "x": grid, "y": b.curve, "style": "solid"},
                                 {"name": "predicted", "x": grid, "y": pred_curve,
                                  "style": "dashed"},
                                 {"name": "after (measured)", "x": grid, "y": a.on(grid),
                                  "style": "solid"},
                                 {"name": "after, bands", "x": bands, "y": a.band_db,
                                  "style": "markers"}]
                                + _target_series(tgt, grid)})
        tag = f"{label}: " if per_channel else ""
        if mode == "graphic":
            criteria.append({"id": "L3.2", "text": f"{tag}RMS deviation above 100 Hz, one pass",
                             "value": ra, "threshold": L32_MAX_RMS_DB, "unit": "dB",
                             "pass": bool(ra < L32_MAX_RMS_DB)})
            criteria.append({"id": "L3.2 worst", "text": f"{tag}worst band above 100 Hz",
                             "value": worst, "threshold": L32_MAX_WORST_DB, "unit": "dB",
                             "pass": bool(worst <= L32_MAX_WORST_DB)})
        criteria.append({"id": "L3.3", "text": f"{tag}model check: |after - (before + curve)| "
                                               "max above 100 Hz",
                         "value": model, "threshold": L33_MAX_MODEL_ERR_DB, "unit": "dB",
                         "pass": bool(model <= L33_MAX_MODEL_ERR_DB)})
        if mode == "parametric":
            ref = (reference_rms or {}).get(label)
            criteria.append({"id": "L3.4", "text": f"{tag}parametric RMS <= graphic (L3.2) RMS",
                             "value": ra, "threshold": ref, "unit": "dB",
                             "pass": None if ref is None else bool(ra <= ref)})
        criteria.append({"id": "L3.5" if per_channel else "flatter",
                         "text": f"{tag}flatter than its own before (RMS above 100 Hz)"
                                 if tgt is None else
                                 f"{tag}closer to the target than its own before (RMS above 100 Hz)",
                         "value": ra, "threshold": rb, "unit": "dB", "pass": bool(ra < rb)})
        summary.append(f"[{label}] RMS above 100 Hz: before {rb:.2f} dB, after {ra:.2f} dB, "
                       f"predicted {rms_above(bands, deviation_db(bands, pred_band, tgt)):.2f} dB; "
                       f"worst band {worst:.2f} "
                       f"dB; model error {model:.2f} dB")
        summary.append(f"[{label}] every 1/6 octave, {lo:.0f} Hz - {hi / 1000:.1f} kHz, ref. its mean: "
                       f"RMS before {d_b[0]:.2f} dB, after {d_a[0]:.2f} dB, predicted {d_p[0]:.2f} dB; "
                       f"worst {d_a[1]:.2f} dB")
        summary.append("Band (Hz)  " + " ".join(f"{x:>7.0f}" for x in bands))
        summary.append("before     " + " ".join(f"{v:>+7.2f}" for v in b.band_db))
        summary.append("predicted  " + " ".join(f"{v:>+7.2f}" for v in pred_band))
        summary.append("after      " + " ".join(f"{v:>+7.2f}" for v in a.band_db))
        data[label] = {"rms_before_db": rb, "rms_after_db": ra, "worst_band_db": worst,
                       "model_error_db": model, "bands_hz": bands, "band_before_db": b.band_db,
                       "band_after_db": a.band_db, "band_predicted_db": pred_band,
                       "dense": {"range_hz": [lo, hi], "fraction": DENSE_FRACTION,
                                 "rms_before_db": d_b[0], "rms_after_db": d_a[0],
                                 "rms_predicted_db": d_p[0], "worst_before_db": d_b[1],
                                 "worst_after_db": d_a[1], "worst_predicted_db": d_p[1]}}
    judged = [c["pass"] for c in criteria if c["pass"] is not None]
    verdict = "pass" if judged and all(judged) else "fail"
    files = {"config": config}
    files.update({f"before_{lbl}": p for lbl, p in before})
    files.update({f"after_{lbl}": p for lbl, p in after})
    data["mode"] = mode
    return make_report("compare", "Correction result (after vs before)", verdict, summary,
                       criteria, plots, files=files, data=data)


# --------------------------------------------------------------------------
# L2 test configs (offline): LIVE_TEST_PLAN.md L2.2-L2.3, as vm/windows does
# --------------------------------------------------------------------------

ROOMS = {   # same rooms as vm/windows/make_rooms.py
    "synthetic_ir": [(125.0, 1.0, 8.0), (2000.0, 1.0, -6.0)],
    "room_L": [(125.0, 1.0, 8.0), (2000.0, 1.0, -6.0)],
    "room_R": [(80.0, 3.0, 6.0), (5000.0, 2.0, 4.0)],
}


def write_room(path, room, sr=48000, n=16384):
    import scipy.io.wavfile as wav
    import scipy.signal as sg
    from curvegen.response import _peaking_biquad_coeffs
    ir = np.zeros(n)
    ir[0] = 1.0
    for fc, q, g in room:
        b0, b1, b2, a1, a2 = _peaking_biquad_coeffs(fc, q, g, sr)
        ir = sg.lfilter([b0, b1, b2], [1.0, a1, a2], ir)
    ir = np.concatenate([np.zeros(120), ir])[:n]
    wav.write(path, sr, (ir / np.max(np.abs(ir))).astype(np.float32))


def run_curvegen(argv):
    from curvegen import cli
    try:
        cli.main(argv)
    except SystemExit as e:
        if e.code not in (0, None):
            raise SystemExit(f"eq-curvegen {' '.join(argv)} failed with exit {e.code}")


def l2configs_report(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    p = lambda name: os.path.join(out_dir, name)  # noqa: E731
    for name, room in ROOMS.items():
        write_room(p(f"{name}.wav"), room)
    # L2.2 is the 10-band test: pinned to graphic, whatever eqapo's default.
    run_curvegen(["eqapo", "--input", p("synthetic_ir.wav"), "--ir", "--mode", "graphic",
                  "--output", p("synthetic_config.txt")])
    run_curvegen(["eqapo", "--input", p("room_L.wav"), "--ir", "--mode", "parametric",
                  "--output", p("param.txt")])
    run_curvegen(["eqapo", "--channel-input", f"L={p('room_L.wav')}",
                  "--channel-input", f"R={p('room_R.wav')}", "--ir", "--mode", "parametric",
                  "--match-channels", "--output", p("perch.txt")])
    # L2.3 negative control: drop the trailing "Channel: all", append a filter;
    # Equalizer APO applies it to the last Channel block only.
    with open(p("perch.txt"), encoding="utf-8") as f:
        lines = f.read().splitlines()
    last = max((i for i, ln in enumerate(lines)
                if ln.strip().lower().replace(" ", "") == "channel:all"), default=None)
    if last is None:
        raise SystemExit("perch.txt has no trailing 'Channel: all'")
    with open(p("leak.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines[:last] + ["Filter: ON PK Fc 1000 Hz Gain 6 dB Q 1"]) + "\n")
    with open(p("bypass.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("# L2.1 bypass: nothing applied\n")
    files = {"bypass": p("bypass.txt"), "synthetic": p("synthetic_config.txt"),
             "param": p("param.txt"), "perch": p("perch.txt"), "leak": p("leak.txt")}
    return make_report("l2configs", "L2 test configs", "info",
                       [f"{k}: {v}" for k, v in files.items()], files=files)


# --------------------------------------------------------------------------
# Device steps: list, level check, capture
# --------------------------------------------------------------------------

def devices_report():
    try:
        import sounddevice as sd
    except ImportError:
        return make_report("devices", "Audio devices", "error",
                           ["sounddevice is not installed: pip install sounddevice"])
    try:
        import soundcard  # noqa: F401
        loopback_ok = True
    except Exception:  # noqa: BLE001 -- any import failure means "not available"
        loopback_ok = False
    apis = sd.query_hostapis()
    wasapi = next((i for i, a in enumerate(apis) if "WASAPI" in a["name"]), None)
    if wasapi is None:
        return make_report("devices", "Audio devices", "error", ["no WASAPI host API found"])
    import capture
    devs = []
    for d in apis[wasapi]["devices"]:
        info = sd.query_devices(d)
        for kind, key in (("output", "max_output_channels"), ("input", "max_input_channels")):
            if info[key] > 0:
                dev = {"name": info["name"], "kind": kind, "channels": int(info[key]),
                       "mix_rate": int(info["default_samplerate"])}
                if kind == "output":
                    # What it really opens with (plug and play): the GUI offers
                    # the speaker positions of this many channels.
                    dev["playable_channels"] = capture.playable_channels(d)
                devs.append(dev)
    summary = []
    for d in devs:
        line = f"{d['kind']:<6} {d['name']}  ({d['channels']} ch, {d['mix_rate']} Hz)"
        if d.get("playable_channels") == 0:
            line += "  -- does not open: check its format in Windows"
        elif d.get("playable_channels", d["channels"]) != d["channels"]:
            line += f"  -- opens as {d['playable_channels']} ch"
        summary.append(line)
    if not loopback_ok:
        summary.append("soundcard is not installed: loopback checks unavailable "
                       "(pip install soundcard)")
    return make_report("devices", "Audio devices", "info", summary,
                       data={"devices": devs, "loopback_available": loopback_ok})


def check_amp(amp):
    if not (0.0 < amp <= ACOUSTIC_MAX_AMP + AMP_ROUNDING):
        raise SystemExit(f"--amp {amp} refused: must be > 0 and <= {ACOUSTIC_MAX_AMP:.5f} "
                         f"({20 * np.log10(ACOUSTIC_MAX_AMP):+.0f} dBFS)")


def envelope_dbfs(rec, sr, block=0.02):
    n = max(1, int(block * sr))
    m = len(rec) // n
    blocks = np.abs(rec[:m * n]).reshape(m, n).max(axis=1) if m else np.zeros(0)
    return np.arange(m) * block, 20 * np.log10(blocks + 1e-9)


def level_assessment(rec, sr, pre, dur, amp):
    """Judge a level-check recording. Pure, so it is tested without a device."""
    peak = float(np.max(np.abs(rec)))
    noise = float(np.sqrt(np.mean(rec[:int(pre * sr * 0.8)] ** 2))) + 1e-12
    rms = float(np.sqrt(np.mean(rec[int(pre * sr):int((pre + dur) * sr)] ** 2)))
    peak_db = 20 * np.log10(peak + 1e-12)
    snr = 20 * np.log10((rms + 1e-12) / noise)
    clipped = peak >= 0.999
    advice = ("input clipped: lower the level" if clipped else
              "input hot: lower the level, aim for a peak near -6 dBFS" if peak_db > -3 else
              "input low: raise the level a little if safe (aim near -6 dBFS)"
              if peak_db < -20 else "input level is good")
    criteria = [{"id": "no clipping", "text": "input peak below full scale", "value": peak_db,
                 "threshold": -0.01, "unit": "dBFS", "pass": bool(not clipped)},
                {"id": "SNR", "text": "sweep vs. pre-roll noise (is the mic hearing the speaker?)",
                 "value": snr, "threshold": 10.0, "unit": "dB", "pass": bool(snr >= 10.0)},
                {"id": "target", "text": "input peak -20..-3 dBFS (advice, not judged)",
                 "value": peak_db, "threshold": None, "unit": "dBFS", "pass": None}]
    t, env = envelope_dbfs(rec, sr)
    plot = {"title": "Microphone level during the check sweep", "x_label": "Time (s)",
            "y_label": "dBFS (20 ms peak)", "log_x": False, "y_min": -100.0, "y_max": 3.0,
            "series": [{"name": "input peak", "x": t, "y": env, "style": "solid"}],
            "hlines": [{"y": 0.0, "label": "0 dBFS"}, {"y": -6.0, "label": "-6 dBFS target"}]}
    plots = [plot]
    from curvegen import measurement
    try:
        sp = measurement.noise_spectra(rec[:int(pre * sr * 0.8)],
                                       rec[int(pre * sr):int((pre + dur) * sr)], sr)
        plots.append(spectrum_plot([("check sweep", sp["freqs"], sp["signal_db"],
                                     sp["noise_db"])]))
    except ValueError:          # too short a pre-roll to say anything about the noise
        pass
    verdict = "pass" if all(c["pass"] for c in criteria if c["pass"] is not None) else "fail"
    summary = [f"played {20 * np.log10(amp):+.1f} dBFS; input peak {peak_db:+.1f} dBFS, "
               f"noise floor {20 * np.log10(noise):+.1f} dBFS, SNR {snr:.1f} dB", advice]
    return verdict, summary, criteria, plots, {"peak_dbfs": peak_db, "snr_db": snr,
                                              "noise_dbfs": 20 * np.log10(noise),
                                              "clipped": clipped, "amp": amp}


def level_report(out_dev, in_dev, amp, channel=None, out_channels=None, save=None):
    """Short sweep: input level and SNR. `save` (a path prefix) keeps the
    played and recorded signals as <save>.played.wav / .recorded.wav."""
    check_amp(amp)
    import capture
    import sounddevice as sd
    from sweep import make_sweep
    devices = capture.open_devices(out_dev, in_dev, out_channels)
    o, i, sr, extra = devices
    out_channels = capture.output_channels(o, out_channels)
    pre, post = 0.5, 0.5
    x, _ = capture.measurement_sweep(sr, LEVEL_DUR)
    sig = np.concatenate([np.zeros(int(pre * sr)), x * amp, np.zeros(int(post * sr))])
    idx = capture.resolve_channel(channel, out_channels)
    play = np.zeros((len(sig), out_channels), dtype=np.float32)
    if idx is None:
        play[:] = sig[:, None]
    else:
        play[:, idx] = sig
    progress(1, 1, f"level check: {20 * np.log10(amp):+.1f} dBFS on {channel or 'all'}")
    full = sd.playrec(play, samplerate=sr, channels=capture.input_channels(i), device=(i, o),
                      dtype="float32", extra_settings=extra, blocking=True)
    rec = capture.mic(full).astype(np.float64)
    files = {}
    if save:
        files["played"], files["recorded"] = capture.write_signals(save, play, capture.mic(full), sr)
    verdict, summary, criteria, plots, data = level_assessment(rec, sr, pre, LEVEL_DUR, amp)
    summary.insert(0, f"out: {sd.query_devices(o)['name']} ({out_channels} ch)  "
                      f"in: {sd.query_devices(i)['name']} input {capture.IN_CHANNEL + 1}"
                      f"  {sr} Hz, channel {channel or 'all'}")
    peaks = [float(20 * np.log10(np.max(np.abs(full[:, k])) + 1e-12))
             for k in range(full.shape[1])]
    if len(peaks) > 1:
        summary.append("input peaks: " + ", ".join(
            f"{k + 1}: {p:+.1f} dBFS" for k, p in enumerate(peaks)))
        loudest = int(np.argmax(peaks))
        if loudest != capture.IN_CHANNEL and peaks[loudest] > peaks[capture.IN_CHANNEL] + 20:
            summary.append(f"the microphone seems to be on input {loudest + 1}, not "
                           f"{capture.IN_CHANNEL + 1}: choose it in Input channel")
    data.update(sample_rate=sr, channel=channel or "all", out_channels=out_channels,
                in_channel=capture.IN_CHANNEL + 1, input_peaks_dbfs=peaks)
    return make_report("level", "Level check", verdict, summary, criteria, plots, files=files,
                       data=data)


METHODS = ("sweep", "mls", "noise")
COHERENCE_POINTS = 300


def method_label(method, noise="pink"):
    return f"{noise} noise" if method == "noise" else {"sweep": "sweep", "mls": "MLS"}[method]


def method_options(method, noise, mls_order, noise_dur):
    """measure_take keyword arguments for one method, validated before anything plays."""
    if method not in METHODS:
        raise SystemExit(f"unknown --method {method!r}: use one of {', '.join(METHODS)}")
    if noise not in ("pink", "white"):
        raise SystemExit(f"unknown --noise {noise!r}: use pink or white")
    if not 10 <= int(mls_order) <= 20:
        raise SystemExit(f"--mls-order {mls_order} outside 10..20")
    if not 1.0 <= float(noise_dur) <= 60.0:
        raise SystemExit(f"--noise-dur {noise_dur} outside 1..60 s")
    return {"method": method, "noise": noise, "mls_order": int(mls_order),
            "noise_dur": float(noise_dur)}


def coherence_plot(entries):
    """[(name, freqs, coherence)] -> one plot, on a log grid (the raw Welch
    axis has thousands of points)."""
    series = []
    for name, f, c in entries:
        f, c = np.asarray(f, float), np.asarray(c, float)
        pos = f >= 20.0
        g = np.geomspace(20.0, f[pos][-1], COHERENCE_POINTS)
        series.append({"name": name, "x": g, "y": np.interp(g, f[pos], c[pos]), "style": "solid"})
    return {"title": "Coherence (noise, H1): 1 = the recording is fully explained",
            "x_label": "Frequency (Hz)", "y_label": "coherence", "log_x": True,
            "y_min": 0.0, "y_max": 1.05, "series": series,
            "hlines": [{"y": 0.9, "label": "0.9"}]}


def _strip_arrays(s):
    return {k: v for k, v in s.items()
            if k not in ("coherence", "coherence_freqs", "snr_freqs", "snr_signal_db",
                         "snr_noise_db", "snr_db_curve")}


def pre_eq_chains(paths, channel):
    """The chain each --pre-eq config applies to `channel` (all -> L's)."""
    if not paths:
        return None
    label = "L" if channel is None or str(channel).lower() == "all" else str(channel)
    return [load_config(p)[channel_index(label)] for p in paths]


def capture_report(out_dev, in_dev, amp, channel, takes, prefix, calibration=None,
                   smoothing=6, out_channels=None, method="mls", noise="pink", mls_order=16,
                   noise_dur=10.0, pre_eq=None, silence=None, min_snr=None):
    check_amp(amp)
    if min_snr is not None and float(min_snr) < 0:      # refused before anything plays
        raise SystemExit("--min-snr must be >= 0 (0 = ignore the noise recording)")
    chains = pre_eq_chains(pre_eq, channel)
    if takes < 1:
        raise SystemExit("--takes must be at least 1")
    opts = method_options(method, noise, mls_order, noise_dur)
    import capture
    devices = capture.open_devices(out_dev, in_dev, out_channels)
    out_channels = capture.output_channels(devices[0], out_channels)
    capture.resolve_channel(channel, out_channels)       # validate before playing
    what = method_label(method, noise)
    paths, stats = [], []
    for k in range(1, takes + 1):
        progress(k, takes, f"{what} {k}/{takes} on channel {channel or 'all'} "
                           f"at {20 * np.log10(amp):+.1f} dBFS peak")
        path = f"{prefix}_take{k}.wav"
        _, s = capture.measure_take(path, amp=amp, channel=channel, out_channels=out_channels,
                                    devices=devices, pre_eq=chains,
                                    pre=capture.SILENCE_S if silence is None else float(silence),
                                    **opts)
        print(f"  take {k}: peak {s['peak_dbfs']:+.1f} dBFS, SNR {s['snr_db']:.1f} dB"
              + ("  CLIPPING" if s["clipped"] else ""), flush=True)
        paths.append(path)
        stats.append(s)
    rep = analyze_irs(paths, calibration, smoothing, label=str(channel or "all").upper(),
                      kind="capture")
    rep["title"] += f" ({what})"
    for k, s in enumerate(stats, start=1):
        rep["summary"].insert(k, f"take {k} ({what}): input peak {s['peak_dbfs']:+.1f} dBFS, "
                                 f"SNR {s['snr_db']:.1f} dB" + ("  CLIPPED" if s["clipped"] else ""))
    clipped = any(s["clipped"] for s in stats)
    rep["criteria"].insert(0, {"id": "no clipping", "text": "no take clipped at the input",
                               "value": max(s["peak_dbfs"] for s in stats), "threshold": -0.01,
                               "unit": "dBFS", "pass": not clipped})
    if clipped:
        rep["verdict"] = "fail"
    if method == "noise":
        rep["plots"].append(coherence_plot([(f"take {k}", s["coherence_freqs"], s["coherence"])
                                            for k, s in enumerate(stats, start=1)]))
    # The silence before each take: where the speaker is heard above the room.
    # min_snr is the threshold the curve will be fitted with (--min-snr of
    # eqapo / autoeq); 0 = the noise recording is ignored there, so no dead zone.
    from curvegen import measurement
    thr = measurement.DEFAULT_MIN_SNR_DB if min_snr is None else float(min_snr)
    rep["plots"][1:1] = snr_plots(stats, thr if thr > 0 else None)
    if thr > 0:
        ranges = [measurement.snr_range(s["snr_freqs"], s["snr_db_curve"], thr) for s in stats]
        for k, (s, (lo, hi)) in enumerate(zip(stats, ranges), start=1):
            rep["summary"].insert(len(stats) + k,
                                  f"take {k}: above the noise ({thr:g} dB SNR, "
                                  f"{s['silence_s']:g} s of silence before it) {lo:.0f} Hz - "
                                  f"{hi / 1000:.1f} kHz; the auto-EQ leaves the rest alone")
        rep["data"]["valid_hz"] = [list(r) for r in ranges]
    else:
        rep["summary"].insert(len(stats) + 1, "noise threshold off (--min-snr 0): no dead zones")
        rep["data"]["valid_hz"] = None
    rep["data"]["min_snr_db"] = thr
    rep["files"].update({f"take{k}_snr": s["snr_file"] for k, s in enumerate(stats, start=1)})
    for k, s in enumerate(stats, start=1):
        rep["files"][f"take{k}_played"] = s["played_file"]
        rep["files"][f"take{k}_recorded"] = s["recorded_file"]
    rep["data"].update(takes=[_strip_arrays(s) for s in stats],
                       channel=str(channel or "all").upper(), amp=amp, method=method,
                       noise=noise if method == "noise" else None)
    if pre_eq:
        rep["summary"].insert(1, "pre-EQ applied digitally to the test signal: "
                                 + ", ".join(os.path.basename(p) for p in pre_eq)
                                 + f" (rescaled {stats[0]['pre_eq_rescale_db']:+.1f} dB to the set peak)")
        rep["data"]["pre_eq"] = list(pre_eq)
    return rep


def methods_comparison(results, calibration=None, smoothing=6, label="", stats=None):
    """Overlay one IR per method; each method's difference from the sweep.

    `results` is [(method_name, ir_path)], the sweep (if any) first. Offline,
    so it is tested on synthetic IRs. The difference uses CurveGen's band view
    (1/3 octave, ref. 1 kHz), like every verdict here; it is informational --
    the methods differ by design in distortion and noise rejection, so there
    is no pass mark for agreeing.
    """
    if not results:
        raise SystemExit("no methods to compare")
    from curvegen import excitation
    meas = [(name, Measured(p, calibration, fraction_of(smoothing))) for name, p in results]
    sr = meas[0][1].sr
    grid = meas[0][1].grid
    name = f" {label}" if label else ""
    ref_name = "sweep" if any(n == "sweep" for n, _ in meas) else meas[0][0]
    ref = dict(meas)[ref_name]
    # The curves: excitation.compare_responses, the shared IR view. It works
    # on the raw IRs, so the mic calibration (identical for every method, and
    # so absent from the differences) is removed from the overlay here.
    from scipy.io import wavfile
    irs = {}
    for n, p in results:
        _, data = wavfile.read(p)
        irs[n] = np.asarray(data, dtype=float).reshape(len(data), -1)[:, 0]
    cmp = excitation.compare_responses(irs, sr, reference=ref_name,
                                       fraction=fraction_of(smoothing) or 1 / 48, grid=grid)
    cal_db = np.zeros_like(grid)
    if calibration is not None:
        hz, db = calibration
        cal_db = at_hz(np.asarray(hz, float), np.asarray(db, float), grid) \
            - at_hz(np.asarray(hz, float), np.asarray(db, float), REF_HZ)
    plots = [{"title": f"Response by method{name} (ref. 1 kHz, smoothing "
                       f"{smoothing_label(smoothing)})",
              "x_label": "Frequency (Hz)", "y_label": "dB re 1 kHz", "log_x": True,
              "series": [{"name": n, "x": grid, "y": cmp["curves"][n] - cal_db, "style": "solid"}
                         for n, _ in meas]}]
    criteria, summary, data = [], [f"{len(meas)} method(s){name}: "
                                   + ", ".join(n for n, _ in meas)
                                   + f"; reference: {ref_name}"], {"methods": {}}
    diff_series = []
    for n, m in meas:
        entry = {"file": m.path, "band_db": m.band_db, "rms_above_100_db": rms_above(m.bands, m.band_db)}
        if n != ref_name:
            d = np.asarray(m.band_db) - np.asarray(ref.band_db)
            worst = worst_above(m.bands, d)
            entry.update(diff_band_db=d, diff_worst_above_100_db=worst,
                         diff_rms_above_100_db=rms_above(m.bands, d))
            diff_series.append({"name": f"{n} - {ref_name}", "x": grid,
                                "y": cmp["diff"][n], "style": "solid"})
            diff_series.append({"name": f"{n} bands", "x": m.bands, "y": d, "style": "markers"})
            criteria.append({"id": f"{n} vs {ref_name}",
                             "text": f"largest band difference above {CRITERIA_MIN_HZ:g} Hz",
                             "value": worst, "threshold": None, "unit": "dB", "pass": None})
            summary.append(f"{n}: differs from {ref_name} by at most {worst:.2f} dB above "
                           f"{CRITERIA_MIN_HZ:g} Hz (RMS {entry['diff_rms_above_100_db']:.2f} dB)")
        data["methods"][n] = entry
    if diff_series:
        plots.append({"title": f"Difference from the {ref_name}", "x_label": "Frequency (Hz)",
                      "y_label": "dB", "log_x": True, "series": diff_series,
                      "hlines": [{"y": 0.0, "label": ""}]})
    spec = [(n, s["snr_freqs"], s["snr_signal_db"], s.get("snr_noise_db"))
            for n, s in (stats or {}).items() if s.get("snr_freqs")]
    if spec:
        plots.append(spectrum_plot(spec))
    coh = [(n, s["coherence_freqs"], s["coherence"]) for n, s in (stats or {}).items()
           if s.get("coherence")]
    if coh:
        plots.append(coherence_plot(coh))
    verdict = "info"
    if stats:
        clipped = [n for n, s in stats.items() if s.get("clipped")]
        criteria.insert(0, {"id": "no clipping", "text": "no method clipped at the input",
                            "value": max(s["peak_dbfs"] for s in stats.values()),
                            "threshold": -0.01, "unit": "dBFS", "pass": not clipped})
        for n, s in stats.items():
            summary.append(f"{n}: input peak {s['peak_dbfs']:+.1f} dBFS, SNR {s['snr_db']:.1f} dB"
                           + ("  CLIPPED" if s["clipped"] else ""))
        if clipped:
            verdict = "fail"
        data["takes"] = {n: _strip_arrays(s) for n, s in stats.items()}
    data["reference"] = ref_name
    data["bands_hz"] = meas[0][1].bands
    return make_report("compare-methods", f"Measurement methods{name}", verdict, summary,
                       criteria, plots, files={n: m.path for n, m in meas}, data=data)


def compare_methods_report(out_dev, in_dev, amp, channel, methods, prefix, calibration=None,
                           smoothing=6, out_channels=None, noise="pink", mls_order=16,
                           noise_dur=10.0):
    """One take of each method, back to back, on the same channel."""
    check_amp(amp)
    methods = [m.strip() for m in methods if m.strip()]
    opts = {m: method_options(m, noise, mls_order, noise_dur) for m in methods}
    if not opts:
        raise SystemExit("--methods is empty")
    import capture
    devices = capture.open_devices(out_dev, in_dev, out_channels)
    out_channels = capture.output_channels(devices[0], out_channels)
    capture.resolve_channel(channel, out_channels)
    results, stats = [], {}
    order = sorted(opts, key=lambda m: METHODS.index(m))          # sweep first
    for k, m in enumerate(order, start=1):
        what = method_label(m, noise)
        progress(k, len(order), f"{what} on channel {channel or 'all'} "
                                f"at {20 * np.log10(amp):+.1f} dBFS peak")
        path = f"{prefix}_{m}.wav"
        _, s = capture.measure_take(path, amp=amp, channel=channel, out_channels=out_channels,
                                    devices=devices, **opts[m])
        results.append((what, path))
        stats[what] = s
    rep = methods_comparison(results, calibration, smoothing,
                             label=str(channel or "all").upper(), stats=stats)
    for m in order:
        s = stats[method_label(m, noise)]
        rep["files"][f"{m}_played"] = s["played_file"]
        rep["files"][f"{m}_recorded"] = s["recorded_file"]
    return rep


# --------------------------------------------------------------------------

def build_parser():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, cal=True):
        sp.add_argument("--json", required=True, metavar="PATH", help="Write the report here")
        if cal:
            sp.add_argument("--mic-cal", default=None, metavar="FILE",
                            help="Microphone calibration ('Hz dB' lines, .txt/.frd/.cal)")
            sp.add_argument("--smoothing", type=float, default=6,
                            help="Plot smoothing, 1/N octave (default 6; 0 = none). "
                                 "Verdicts always use CurveGen's 1/3-octave bands.")

    def devices_args(sp):
        sp.add_argument("--out-dev", required=True, help="Playback device, name substring")
        sp.add_argument("--in-dev", required=True, help="Microphone, name substring")
        sp.add_argument("--amp", type=float, required=True,
                        help=f"Sweep amplitude, linear (max {ACOUSTIC_MAX_AMP})")
        sp.add_argument("--channel", default=None,
                        help="L, R, RL, RR (or another Equalizer APO position), "
                             "a 1-based number, or all")
        sp.add_argument("--in-channel", type=int, default=1,
                        help="Input the microphone is on, 1-based (default 1)")
        sp.add_argument("--out-channels", type=int, default=None,
                        help="Output channels to open (default: the device's own count "
                             "if it opens with it, else 2)")

    common(sub.add_parser("devices", help="List WASAPI devices and mix rates"), cal=False)
    sp = sub.add_parser("level", help="Short quiet sweep: input peak, SNR, clipping")
    devices_args(sp)
    common(sp, cal=False)
    def method_args(sp):
        sp.add_argument("--noise", choices=("pink", "white"), default="pink",
                        help="Noise colour for --method noise (default pink)")
        sp.add_argument("--mls-order", type=int, default=16,
                        help="MLS length 2**N - 1 (default 16)")
        sp.add_argument("--noise-dur", type=float, default=10.0,
                        help="Noise duration, seconds (default 10)")

    sp = sub.add_parser("capture", help="N takes of one channel -> IR WAVs + analysis")
    devices_args(sp)
    sp.add_argument("--pre-eq", action="append", default=None, metavar="CONFIG",
                    help="Equalizer APO config (Preamp + Filter lines) to run on the test signal "
                         "itself before it plays, e.g. a correction to verify without installing "
                         "it, or an artificial room; repeatable, applied in order")
    sp.add_argument("--takes", type=int, default=3)
    sp.add_argument("--silence", type=float, default=None, metavar="SEC",
                    help="Silence recorded before each take, for the background noise the "
                         "signal-to-noise ratio (and so the dead zones the auto-EQ leaves alone) "
                         "is measured against (default 2 s; 0.5..30)")
    sp.add_argument("--min-snr", type=float, default=None, metavar="DB",
                    help="Threshold the report draws the dead zones at: where the speaker was "
                         "less than DB above the silence (default 10; 0 = none). Pass the same "
                         "--min-snr to eqapo / autoeq")
    sp.add_argument("--prefix", required=True, help="Writes <prefix>_take<k>.wav")
    sp.add_argument("--method", choices=METHODS, default="mls",
                    help="Excitation: mls (default), sweep, or noise (H1)")
    method_args(sp)
    common(sp)
    sp = sub.add_parser("compare-methods", help="One take per method, overlaid")
    devices_args(sp)
    sp.add_argument("--methods", default="sweep,mls,noise",
                    help="Comma list of sweep, mls, noise (default all three)")
    sp.add_argument("--prefix", required=True, help="Writes <prefix>_<method>.wav")
    method_args(sp)
    common(sp)
    sp = sub.add_parser("analyze", help="Response and repeatability of IR WAVs")
    sp.add_argument("--ir", nargs="+", required=True)
    sp.add_argument("--label", default=None)
    common(sp)
    sp = sub.add_parser("predict", help="Correction curve and predicted result")
    sp.add_argument("--config", required=True, help="Equalizer APO config")
    sp.add_argument("--channel-ir", action="append", required=True, metavar="LABEL=PATH")
    sp.add_argument("--target", default=None, metavar="FILE",
                    help="Target curve ('Hz dB' lines): judge deviation from it, not from flat")
    common(sp)
    sp = sub.add_parser("compare", help="L3.2-L3.5 for an after-measurement")
    sp.add_argument("--config", required=True)
    sp.add_argument("--before-ir", action="append", required=True, metavar="LABEL=PATH")
    sp.add_argument("--after-ir", action="append", required=True, metavar="LABEL=PATH")
    sp.add_argument("--target", default=None, metavar="FILE",
                    help="Target curve ('Hz dB' lines): judge deviation from it, not from flat")
    sp.add_argument("--mode", choices=("graphic", "parametric"), default="parametric",
                    help="Solver that made --config (default parametric, the auto-EQ)")
    sp.add_argument("--reference-rms", action="append", default=None, metavar="LABEL=DB",
                    help="L3.2's graphic RMS per channel, for L3.4")
    common(sp)
    sp = sub.add_parser("l2configs", help="Write the L2.1-L2.3 test configs")
    sp.add_argument("--out-dir", required=True)
    common(sp, cal=False)
    return p


def run(args):
    cal = None
    if getattr(args, "mic_cal", None):
        cal = measurement.load_calibration(args.mic_cal)
    smoothing = getattr(args, "smoothing", 6)
    if getattr(args, "in_channel", None):
        import capture
        if args.in_channel < 1:
            raise SystemExit("--in-channel is 1-based")
        capture.IN_CHANNEL = args.in_channel - 1
    if args.cmd == "devices":
        return devices_report()
    if args.cmd == "level":
        return level_report(args.out_dev, args.in_dev, args.amp, args.channel, args.out_channels,
                            save=os.path.join(os.path.dirname(os.path.abspath(args.json)), "level"))
    if args.cmd == "capture":
        return capture_report(args.out_dev, args.in_dev, args.amp, args.channel, args.takes,
                              args.prefix, cal, smoothing, args.out_channels, args.method,
                              args.noise, args.mls_order, args.noise_dur, args.pre_eq,
                              args.silence, args.min_snr)
    if args.cmd == "compare-methods":
        return compare_methods_report(args.out_dev, args.in_dev, args.amp, args.channel,
                                      args.methods.split(","), args.prefix, cal, smoothing,
                                      args.out_channels, args.noise, args.mls_order,
                                      args.noise_dur)
    if args.cmd == "analyze":
        return analyze_irs(args.ir, cal, smoothing, args.label)
    if args.cmd == "predict":
        return predict_report(args.config, parse_pairs(args.channel_ir, "--channel-ir"), cal,
                              smoothing, args.target)
    if args.cmd == "compare":
        ref = {lbl: float(v) for lbl, v in parse_pairs(args.reference_rms, "--reference-rms")}
        return compare_report(args.config, parse_pairs(args.before_ir, "--before-ir"),
                              parse_pairs(args.after_ir, "--after-ir"), cal, smoothing,
                              args.mode, ref, args.target)
    if args.cmd == "l2configs":
        return l2configs_report(args.out_dir)
    raise SystemExit(f"unknown command {args.cmd}")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):      # cp1252 pipes: see CLAUDE.md
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    try:
        report = run(args)
    except SystemExit as e:
        if e.code in (0, None):
            raise
        msg = str(e.code)
        print(msg, file=sys.stderr)
        write_json_report(args.json, make_report(args.cmd, args.cmd, "error", [msg]))
        return 2
    except Exception as e:  # noqa: BLE001 -- the GUI must get a report, never silence
        tb = traceback.format_exc()
        print(tb, file=sys.stderr)
        write_json_report(args.json, make_report(args.cmd, args.cmd, "error",
                                                 [f"{type(e).__name__}: {e}"] + tb.splitlines()))
        return 2
    write_json_report(args.json, report)
    print(f"{report['verdict'].upper()}: {report['title']}")
    return {"pass": 0, "info": 0, "fail": 1}.get(report["verdict"], 2)


if __name__ == "__main__":
    sys.exit(main())
