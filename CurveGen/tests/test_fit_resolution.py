"""How closely the auto-EQ follows the measurement (2026-11-30 anechoic runs).

Four things kept the post-EQ curve away from the target there:
  * the speaker's range came out as 3 Hz - 24 kHz on a 45 Hz speaker, because
    the noise floor rose again to -7.5 dB at 25 Hz (flatten.passband);
  * one notch the gain / Q bounds cannot fill ended the whole filter search;
  * a narrow dip (-3 dB at 900 Hz) barely moves the RMS over ten octaves,
    so no filter was ever "worth" adding for it (parametric.MIN_DIP_DB);
  * every fit saw a 1/3-octave smoothed measurement (measurement.smooth).
And the FIR-only auto modes: "inverse", the measured response flipped around
the target as one FIR (every dip filled), and "fir", the same at 1/12 octave
with narrow notches left alone; both leave the dead zones alone.
"""

import json
import sys
from pathlib import Path

import numpy as np
import pytest
from scipy.io import wavfile
from scipy.signal import butter, lfilter, sosfilt

from curvegen import cli, filters, fir, flatten, layers, measurement, parametric

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import loopback  # noqa: E402

SR = 48000
# A speaker's own narrow ripple, like the MAYA44 runs' (800 Hz +2, 900 Hz -3).
RIPPLE = [("PK", 110, 8, -3), ("PK", 400, 6, 2.5), ("PK", 900, 8, -3.5),
          ("PK", 2000, 6, 2.5), ("PK", 5000, 5, -3)]


def ir(room, n=32768, hp=45.0, lp=19000.0):
    x = np.zeros(n)
    x[0] = 1.0
    if hp:
        x = sosfilt(butter(8, hp, "highpass", fs=SR, output="sos"), x)
    if lp:
        x = sosfilt(butter(12, lp, "lowpass", fs=SR, output="sos"), x)
    for t, fc, q, g in room:
        b0, b1, b2, a1, a2 = filters.coeffs(t, fc, q, g, SR)
        x = lfilter([b0, b1, b2], [1.0, a1, a2], x)
    return x


def write(tmp_path, x, name="m.wav"):
    p = tmp_path / name
    wavfile.write(str(p), SR, x.astype(np.float32))
    return p


def raw(path):
    f, db, _ = measurement.load_impulse_response(str(path), 0)
    return f, db


def flat_err(f, db, eq_db_at, lo=60.0, hi=16000.0, fraction=1 / 24):
    """RMS and worst deviation from flat after EQ, at `fraction` octave."""
    fs, ds = measurement.smooth_octave(f, db, fraction=fraction)
    g = np.geomspace(lo, hi, 1500)
    after = np.interp(np.log10(g), np.log10(np.maximum(fs, 1e-6)), ds) + eq_db_at(g)
    r = after - after.mean()
    return float(np.sqrt(np.mean(r ** 2))), float(np.max(np.abs(r)))


def curve_eq(curve):
    return lambda g: parametric.filters_response_db(g, curve.fc_hz, curve.q, curve.gains_db,
                                                    curve.type_list(), SR)


# ── smoothing as a setting ────────────────────────────────────────────────────

@pytest.mark.parametrize("spec,want", [("3", "3"), ("1/6", "6"), (12, "12"), ("0.25", "4"),
                                       ("var", "var"), ("Variable", "var")])
def test_smoothing_settings_parse(spec, want):
    assert measurement.parse_smoothing(spec) == want


@pytest.mark.parametrize("bad", ["0", "200", "fine", "-3"])
def test_bad_smoothing_settings_are_refused(bad):
    with pytest.raises(ValueError):
        measurement.parse_smoothing(bad)


def test_variable_smoothing_is_fine_in_the_bass_and_coarse_in_the_treble():
    w = measurement.variable_fraction(np.array([20.0, 100.0, 1000.0, 10000.0, 20000.0]))
    assert w[0] == w[1] == pytest.approx(1 / 48)
    assert w[3] == w[4] == pytest.approx(1 / 3)
    assert w[1] < w[2] < w[3]


def test_finer_fit_smoothing_follows_narrow_ripple(tmp_path):
    f, db = raw(write(tmp_path, ir(RIPPLE)))
    errs = {}
    for sm in ("3", "var", "24"):
        fs, ds = measurement.smooth(f, db, sm)
        c = parametric.compute_parametric_correction(fs, ds, sample_rate=SR, n_filters=20)
        errs[sm] = flat_err(f, db, curve_eq(c))[0]
    assert errs["24"] < errs["3"] / 2, errs


# ── the speaker's range ───────────────────────────────────────────────────────

def noisy_speaker():
    """A 45 Hz speaker's response (1/48-octave points) whose measurement
    noise floor comes back up to -8 dB at 25 Hz, as on the 12:45 run."""
    from scipy.signal import sosfreqz
    f = np.geomspace(5, 24000, 2000)
    _, h = sosfreqz(butter(8, 45.0, "highpass", fs=SR, output="sos"), worN=f, fs=SR)
    db = 20 * np.log10(np.abs(h) + 1e-12)
    for t, fc, q, g in RIPPLE:
        db += filters.biquad_response_db(f, t, fc, q, g, SR)
    bump = -8.0 - 40.0 * np.log2(f / 25.0) ** 2
    return f, np.maximum(db, bump)


def test_a_noise_floor_below_the_roll_off_is_not_the_speaker():
    f, db = noisy_speaker()
    fs, ds = measurement.smooth_octave(f, db, fraction=1 / 3)
    lvl = np.interp([25.0, 35.0], fs, ds)
    assert lvl[0] > -10 > lvl[1], f"the fixture lost its rebound: {lvl}"
    lo, _ = flatten.passband(fs, ds)
    assert 35 < lo < 60, lo


def test_the_auto_eq_does_not_boost_below_that_noise_floor():
    f, db = noisy_speaker()
    fs, ds = measurement.smooth_octave(f, db, fraction=1 / 3)
    c = parametric.compute_parametric_correction(fs, ds, sample_rate=SR)
    assert np.max(curve_eq(c)(np.geomspace(20, 32, 20))) < 3.0
    assert c.preamp_db > -8.0


# ── the filter search ─────────────────────────────────────────────────────────

def test_narrow_dips_get_filters(tmp_path):
    f, db = raw(write(tmp_path, ir(RIPPLE)))
    fs, ds = measurement.smooth_octave(f, db, fraction=1 / 24)
    on = parametric.compute_parametric_correction(fs, ds, sample_rate=SR, n_filters=20)
    off = parametric.compute_parametric_correction(fs, ds, sample_rate=SR, n_filters=20,
                                                   min_dip_db=None)
    g = np.geomspace(800, 1000, 30)
    base = np.interp(np.log10(g), np.log10(np.maximum(fs, 1e-6)), ds)
    base -= np.interp(np.log10(1500.0), np.log10(np.maximum(fs, 1e-6)), ds)
    left_on = np.min(base + curve_eq(on)(g))
    assert left_on > -1.5, f"the 900 Hz dip is still {left_on:.1f} dB"
    assert flat_err(f, db, curve_eq(on))[0] <= flat_err(f, db, curve_eq(off))[0] + 0.02


def test_an_unfillable_notch_does_not_end_the_search(tmp_path):
    # A -20 dB, Q 25 notch (deeper than max_gain, narrower than Q 12) and the
    # ripple elsewhere: the ripple must still be corrected.
    f, db = raw(write(tmp_path, ir([("PK", 2800, 25, -20)] + RIPPLE)))
    fs, ds = measurement.smooth_octave(f, db, fraction=1 / 24)
    c = parametric.compute_parametric_correction(fs, ds, sample_rate=SR, n_filters=20)
    assert len(c) >= 5, list(np.round(c.fc_hz))
    near = [fc for fc in c.fc_hz if abs(np.log2(fc / 900)) < 0.2]
    assert near, f"no filter near the 900 Hz dip: {list(np.round(c.fc_hz))}"


# ── the inverse mode ──────────────────────────────────────────────────────────

def run(argv):
    try:
        code = cli.main(argv)
    except SystemExit as e:
        code = e.code
    assert code in (0, None), code


def inverse_project(path, mode="inverse", **kw):
    p = layers.new_project(SR)
    fr, sd = layers.attach_measurement(p, str(path), 0,
                                       smoothing=kw.get("smoothing", layers.MODE_SMOOTHING[mode]))
    layers.fit_auto(p, fr, sd, mode=mode, **kw)
    return p


def fir_eq(project):
    taps = fir.minimum_phase_fir(layers.fir_points(project), SR)
    return lambda g: fir.fir_response_db(taps, g, SR)


def test_inverse_is_the_response_flipped(tmp_path):
    path = write(tmp_path, ir(RIPPLE + [("HSC", 6000, 0.7, -4)]))
    f, db = raw(path)
    p = inverse_project(path)
    assert p["auto"]["filters"] == [] and p["auto"]["settings"]["mode"] == "inverse"
    # Clear of the fades inside the 45 Hz and 19 kHz roll-offs.
    rms, worst = flat_err(f, db, fir_eq(p), lo=80.0, hi=12000.0)
    assert rms < 0.25 and worst < 1.2, (rms, worst)
    fs, ds = measurement.smooth_octave(f, db, fraction=1 / 3)
    c = parametric.compute_parametric_correction(fs, ds, sample_rate=SR)
    assert rms < flat_err(f, db, curve_eq(c), lo=80.0, hi=12000.0)[0] / 2


def test_inverse_leaves_the_dead_zones_alone(tmp_path):
    path = write(tmp_path, ir(RIPPLE))
    p = inverse_project(path)
    pts = np.array(layers.fir_points(p))
    below = pts[pts[:, 0] < 30]
    assert below.size and np.max(np.abs(below[:, 1])) < 0.5, below[:, 1]
    assert np.max(pts[:, 1]) <= 12.0 + 1e-6


def test_inverse_boosts_stay_within_max_gain_and_the_preamp_takes_them(tmp_path):
    path = write(tmp_path, ir([("PK", 1000, 4, -15), ("PK", 3000, 3, 8)]))
    p = inverse_project(path, max_gain=6.0)
    db = np.array(layers.fir_points(p))[:, 1]
    assert db.max() <= 6.0 + 1e-6
    assert db.min() < -6.0                      # a peak is cut in full
    assert layers.preamp_db(p) <= -db.max() + 0.5


def test_inverse_reaches_both_engines(tmp_path):
    path = write(tmp_path, ir(RIPPLE))
    proj, cfg, preset = tmp_path / "p.json", tmp_path / "c.txt", tmp_path / "c.json"
    run(["autoeq", "--ir", str(path), "--project", str(proj), "--mode", "inverse",
         "--eqapo", str(cfg), "--preset", str(preset)])
    saved = json.loads(proj.read_text())
    assert saved["auto"]["settings"]["smoothing"] == "24"
    assert "GraphicEQ:" in cfg.read_text()
    loopback.parse_eqapo(str(cfg))                       # L2 can model it
    assert json.loads(preset.read_text())["fir"]["taps"]


def test_fit_smoothing_on_the_cli(tmp_path):
    path = write(tmp_path, ir(RIPPLE))
    out = tmp_path / "c.txt"
    run(["eqapo", "--input", str(path), "--ir", "--output", str(out),
         "--fit-smoothing", "1/24", "--filters", "20"])
    assert out.read_text().count("Filter") >= 5
    with pytest.raises(SystemExit):
        cli.main(["eqapo", "--input", str(path), "--ir", "--output", str(out),
                  "--fit-smoothing", "fine"])


# ── notches: left alone by the fir mode, filled by the inverse ───────────────────────────────────────────────

NOTCH_ROOM = [("PK", 2800, 25, -20), ("PK", 400, 1.0, -8)] + RIPPLE[:1]


def boost_near(project, fc, oct_=0.1):
    pts = np.array(layers.fir_points(project))
    near = np.abs(np.log2(pts[:, 0] / fc)) < oct_
    return float(np.max(pts[near, 1]))


def test_fir_mode_leaves_a_narrow_notch_alone_and_still_fills_a_wide_dip(tmp_path):
    path = write(tmp_path, ir(NOTCH_ROOM))
    p = inverse_project(path, "fir")
    notches = p["auto"]["notches"]
    assert len(notches) == 1, notches
    lo, hi, depth = notches[0]
    assert lo < 2800 < hi and np.log2(hi / lo) <= layers.NOTCH_MAX_WIDTH_OCT and depth > 10
    # The notch is not boosted (it was 12 dB, max_gain, before) ...
    assert boost_near(p, 2800) < 2.0
    # ... the wide 400 Hz dip (8 dB over an octave) is filled as before.
    assert boost_near(p, 400, 0.05) > 6.0
    # Off: every dip is filled, up to max_gain.
    off = inverse_project(path, "fir", notch_depth=0)
    assert off["auto"]["notches"] == [] and boost_near(off, 2800) > 10.0
    # The headroom saved shows in the preamp.
    assert layers.preamp_db(p) > layers.preamp_db(off) + 3.0


def test_a_shallow_dip_is_not_a_notch():
    f = np.geomspace(20, 20000, 4000)
    db = filters.biquad_response_db(f, "PK", 2800, 25, -4, SR)
    assert layers.find_notches(f, db)[0] == []
    assert layers.find_notches(f, db, depth_db=3.0)[0]


def test_notch_depth_on_the_cli(tmp_path, capsys):
    path = write(tmp_path, ir(NOTCH_ROOM))
    proj = tmp_path / "p.json"
    run(["autoeq", "--ir", str(path), "--project", str(proj), "--mode", "fir",
         "--notch-depth", "8"])
    saved = json.loads(proj.read_text())
    assert saved["auto"]["settings"]["notch_depth"] == 8.0 and len(saved["auto"]["notches"]) == 1
    assert "Notch left alone" in capsys.readouterr().out
    # A parametric re-fit drops the list.
    run(["autoeq", "--ir", str(path), "--project", str(proj)])
    assert "notches" not in json.loads(proj.read_text())["auto"]


def test_the_report_shades_the_dead_zones_and_the_notches(tmp_path):
    path = write(tmp_path, ir(NOTCH_ROOM))
    p = inverse_project(path, "fir")
    rep = layers.plot_report(p)
    main, measured = rep["plots"][0], rep["plots"][1]
    assert main["spans"] == measured["spans"]
    kinds = [s["kind"] for s in main["spans"]]
    assert kinds.count("notch") == 1 and kinds.count("dead") == 2, main["spans"]
    dead = [s for s in main["spans"] if s["kind"] == "dead"]
    assert dead[0]["x1"] < 60 and dead[1]["x0"] > 15000        # the 45 Hz / 19 kHz roll-offs
    notch = next(s for s in main["spans"] if s["kind"] == "notch")
    assert notch["x0"] < 2800 < notch["x1"]
    assert any("Notch left alone" in s for s in rep["summary"])
    # No measurement, nothing to shade.
    assert "spans" not in layers.plot_report(layers.new_project(SR))["plots"][0]


def test_inverse_fills_the_notch_the_fir_mode_leaves_alone(tmp_path):
    """2026-12-10: "inverse" is the response flipped, nothing skipped; leaving
    notches alone is the "fir" mode's job."""
    path = write(tmp_path, ir(NOTCH_ROOM))
    p = inverse_project(path)
    assert p["auto"]["settings"]["notch_depth"] == 0.0 and p["auto"]["notches"] == []
    assert boost_near(p, 2800) > 10.0
    assert inverse_project(path, "fir")["auto"]["notches"]


def test_fir_mode_is_fir_only_at_a_twelfth_of_an_octave(tmp_path):
    path = write(tmp_path, ir(RIPPLE))
    p = inverse_project(path, "fir")
    s = p["auto"]["settings"]
    assert p["auto"]["filters"] == [] and s["mode"] == "fir" and s["smoothing"] == "12"
    assert s["notch_depth"] == layers.NOTCH_DEPTH_DB and layers.fir_points(p)


def test_smoothing_none_is_the_raw_response():
    f = np.linspace(1.0, 24000.0, 5000)
    db = np.sin(f / 37.0)
    ff, dd = measurement.smooth(f, db, "none")
    assert np.array_equal(ff, f) and np.array_equal(dd, db)
    assert measurement.parse_smoothing("none") == measurement.parse_smoothing("raw") == "none"


def test_an_unsmoothed_inverse_follows_the_raw_response_and_runs(tmp_path):
    """--fit-smoothing none: the correction follows every raw bin it samples
    (rougher than at 1/24 octave), and it still reaches both engines."""
    path = write(tmp_path, ir(RIPPLE))
    raw_p = inverse_project(path, smoothing="none")
    smooth_p = inverse_project(path)
    rough = lambda p: float(np.std(np.diff(np.array(layers.fir_points(p))[:, 1])))
    assert rough(raw_p) >= rough(smooth_p)
    proj, cfg = tmp_path / "p.json", tmp_path / "c.txt"
    run(["autoeq", "--ir", str(path), "--project", str(proj), "--mode", "inverse",
         "--fit-smoothing", "none", "--eqapo", str(cfg)])
    assert json.loads(proj.read_text())["auto"]["settings"]["smoothing"] == "none"
    loopback.parse_eqapo(str(cfg))


def test_a_narrow_dip_above_the_mid_band_does_not_end_the_passband():
    """TEST_RESULTS run 16 (room5): on a 1/24-octave response a narrow dip at
    4-5 kHz, 10 dB below the mid band, ended the passband at 3.8 kHz, so the
    inverse corrected nothing above 4.5 kHz; at 1/12 octave the same take
    gave 16 kHz. The level is judged at 1/3 octave now, whatever the data's."""
    f = np.geomspace(10, 24000, 20000)
    db = filters.biquad_response_db(f, "PK", 4500, 12, -16, SR)
    db = db + filters.biquad_response_db(f, "HP", 40, 0.7, 0, SR) + filters.biquad_response_db(f, "LP", 18000, 0.7, 0, SR)
    for frac in (1 / 24, 1 / 12, 1 / 3):
        fs, ds = measurement.smooth_octave(f, db, fraction=frac)
        lo, hi = flatten.passband(fs, ds)
        assert hi > 12000 and lo < 60, (frac, lo, hi)


# ── the range the user wants corrected (--correct-range, the GUI's slider) ────

@pytest.mark.parametrize("mode", layers.AUTO_MODES)
def test_nothing_outside_the_chosen_range_is_corrected(tmp_path, mode):
    path = write(tmp_path, ir(RIPPLE + [("PK", 150, 4, 6), ("HSC", 6000, 0.7, -4)]))
    p = layers.new_project(SR)
    fr, sd = layers.attach_measurement(p, str(path), 0, smoothing=layers.MODE_SMOOTHING[mode])
    layers.fit_auto(p, fr, sd, mode=mode, correct_hz=[20.0, 300.0])
    assert p["auto"]["settings"]["correct_hz"] == [20.0, 300.0]
    g = np.geomspace(20, 20000, 800)
    r = layers.total_response_db(p, g)
    tol = {"parametric": 1.0, "hybrid": 0.01}.get(mode, 1e-6)         # hybrid: bell tails the FIR cancels
    assert np.max(np.abs(r[g >= 300])) < tol, np.max(np.abs(r[g >= 300]))
    assert np.max(np.abs(r[g >= 600])) < 0.3
    assert np.min(r[(g > 120) & (g < 190)]) < -3.0          # the 150 Hz peak inside is cut


def test_a_range_outside_the_measurement_is_refused(tmp_path):
    path = write(tmp_path, ir(RIPPLE))
    p = layers.new_project(SR)
    fr, sd = layers.attach_measurement(p, str(path), 0)
    with pytest.raises(ValueError):
        layers.fit_auto(p, fr, sd, correct_hz=[300.0, 20.0])


def test_correct_range_on_the_cli(tmp_path):
    path = write(tmp_path, ir(RIPPLE))
    proj = tmp_path / "p.json"
    run(["autoeq", "--ir", str(path), "--project", str(proj), "--mode", "fir",
         "--correct-range", "20", "300"])
    s = json.loads(proj.read_text())["auto"]["settings"]
    assert s["correct_hz"] == [20.0, 300.0] and s["valid_hz"][1] <= 300.0


@pytest.mark.parametrize("mode", ["parametric", "graphic"])
def test_eqapo_corrects_only_the_chosen_range(tmp_path, mode):
    path = write(tmp_path, ir(RIPPLE + [("PK", 150, 4, 6), ("HSC", 6000, 0.7, -4)]))
    out = tmp_path / "c.txt"
    run(["eqapo", "--input", str(path), "--ir", "--output", str(out), "--mode", mode,
         "--correct-range", "20", "300"])
    chan = loopback.parse_eqapo(str(out))[0]
    g = np.geomspace(20, 20000, 800)
    corr = loopback.expected_db(chan, g, SR) - chan["preamp"]
    above = np.abs(corr[g >= 600])
    # graphic: the fixed 500 Hz band at 0 dB still has its neighbours' tails
    assert np.max(above) < (1.0 if mode == "graphic" else 0.3), np.max(above)
    assert np.min(corr[(g > 120) & (g < 190)]) < -2.0
