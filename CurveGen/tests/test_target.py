"""
tests/test_target.py -- your own target / house curve (curvegen/target.py):
the file format, what the solvers do with it, EQ projects, the CLI and the
live-test judge.

Rooms are closed-form biquad cascades, so the measured and corrected
responses are known exactly. No audio device.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

from curvegen import cli, flatten, layers, parametric
from curvegen.response import evaluate_eq_response_db
from curvegen.target import (MAX_SPAN_DB, TargetCurve, correction_target_db, deviation_db,
                             load_target, read_freq_db)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import livetest  # noqa: E402
import loopback  # noqa: E402
from test_layers import write_ir  # noqa: E402

SR = 48000
GRID = np.geomspace(20, 20000, 400)
# A typical house curve: a gentle downward tilt, +4 dB at 20 Hz, 0 dB at
# 1 kHz, -4 dB at 20 kHz (straight on a log-frequency plot).
TILT_HZ = (20.0, 1000.0, 20000.0)
TILT_DB = (4.0, 0.0, -4.0)


def tilt(level=0.0, name="tilt"):
    return TargetCurve(name, TILT_HZ, tuple(d + level for d in TILT_DB))


def write_target(path, lines):
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def run(argv):
    with pytest.raises(SystemExit) as e:
        cli.main(argv)
    return e.value.code


# -- File format -------------------------------------------------------------

def test_reads_rew_style_files_with_comments_headers_and_separators(tmp_path):
    p = write_target(tmp_path / "house.txt", [
        "* REW house curve",
        "# exported by hand",
        "Freq(Hz) SPL(dB)",
        "20\t4.0",
        "1000,0",
        "20000; -4.5",
        "",
        "5000 -2 0.0",           # a third column (phase) is ignored
    ])
    t = load_target(p)
    assert t.name == "house"
    assert t.hz == (20.0, 1000.0, 5000.0, 20000.0)
    assert t.db == (4.0, 0.0, -2.0, -4.5)


def test_unsorted_and_duplicate_points_are_sorted_first_one_kept(tmp_path):
    p = write_target(tmp_path / "t.txt", ["1000 0", "100 3", "1000 9", "10000 -2"])
    t = load_target(p)
    assert t.hz == (100.0, 1000.0, 10000.0) and t.db == (3.0, 0.0, -2.0)


def test_a_file_with_no_points_fails_loudly(tmp_path):
    p = write_target(tmp_path / "t.txt", ["* nothing here", "Filter 1: ON PK Fc 100 Hz"])
    with pytest.raises(ValueError, match="no target curve points"):
        load_target(p)


def test_a_curve_far_from_its_1khz_level_is_refused():
    with pytest.raises(ValueError, match="really a target"):
        TargetCurve("spl", (20.0, 1000.0), (MAX_SPAN_DB + 5.0, 0.0))


def test_mic_calibration_reads_the_same_format(tmp_path):
    p = write_target(tmp_path / "cal.txt", ['"Sens Factor =-1.2dB"', "20 -3", "1000 0"])
    hz, db = read_freq_db(p)
    assert list(hz) == [20.0, 1000.0] and list(db) == [-3.0, 0.0]


# -- The curve itself ----------------------------------------------------------

def test_target_is_referenced_to_1khz_and_its_level_does_not_matter():
    assert tilt().at([1000.0])[0] == pytest.approx(0.0)
    np.testing.assert_allclose(tilt(level=80.0).at(GRID), tilt().at(GRID), atol=1e-12)


def test_interpolation_is_linear_in_log_frequency_and_held_outside():
    t = tilt()
    # Halfway between 1 kHz and 20 kHz on a log axis: -2 dB.
    assert t.at([np.sqrt(1000.0 * 20000.0)])[0] == pytest.approx(-2.0)
    assert t.at([5.0])[0] == pytest.approx(4.0)        # below the first point
    assert t.at([40000.0])[0] == pytest.approx(-4.0)   # above the last


def test_a_flat_target_file_gives_exactly_the_flat_correction():
    freqs = GRID
    mag = 3.0 * np.sin(np.log10(freqs) * 4.0)
    flat = flatten._target_curve(freqs, freqs, mag, False, 0.5)
    zero = TargetCurve("flat", (20.0, 20000.0), (0.0, 0.0))
    np.testing.assert_array_equal(
        flatten._target_curve(freqs, freqs, mag, False, 0.5, zero), flat)


def test_target_and_harman_together_are_refused():
    with pytest.raises(ValueError, match="not both"):
        flatten._target_curve(GRID, GRID, np.zeros_like(GRID), True, 0.5, tilt())


def test_deviation_from_no_target_is_the_response_itself():
    v = np.linspace(-1, 1, GRID.size)
    np.testing.assert_array_equal(deviation_db(GRID, v, None), v)
    np.testing.assert_allclose(deviation_db(GRID, tilt().at(GRID), tilt()), 0.0, atol=1e-12)


# -- The solvers deliver the target --------------------------------------------

def _room_db(room, freqs):
    fc = [r[0] for r in room]
    q = [r[1] for r in room]
    g = [r[2] for r in room]
    return evaluate_eq_response_db(freqs, fc, g, q=q, sample_rate=SR)


def _rms_from(target, freqs, response_db):
    band = (freqs >= 100) & (freqs <= 10000)
    dev = deviation_db(freqs, response_db - np.interp(1000.0, freqs, response_db), target)[band]
    return float(np.sqrt(np.mean((dev - dev.mean()) ** 2)))


def test_parametric_auto_eq_lands_a_room_on_the_target():
    room = [(90.0, 5.0, 9.0), (2500.0, 2.0, -5.0)]
    mag = _room_db(room, GRID)
    t = tilt()
    c = parametric.compute_parametric_correction(GRID, mag, n_filters=10, target=t,
                                                 auto_preamp=False, sample_rate=SR)
    after = mag + evaluate_eq_response_db(GRID, c.fc_hz, c.gains_db, q=c.q, sample_rate=SR)
    assert _rms_from(None, GRID, mag) > 1.0                  # the room is not flat
    assert _rms_from(t, GRID, after) < 0.35                  # but it lands on the target
    assert _rms_from(None, GRID, after) > 1.5                # ...which is not flat either


def test_graphic_auto_eq_follows_a_target_too():
    mag = np.zeros_like(GRID)                                # a flat room
    t = tilt()
    gains, _ = flatten.compute_correction(GRID, mag, target=t, auto_preamp=False, sample_rate=SR)
    after = mag + evaluate_eq_response_db(GRID, flatten.DEFAULT_BAND_HZ, gains, q=1.0,
                                          sample_rate=SR)
    assert _rms_from(t, GRID, after) < 0.4
    assert gains[0] > 2.0 and gains[-1] < -2.0               # boosts lows, cuts highs


def test_correction_target_formula():
    mag = np.full_like(GRID, 5.0)                            # flat room at +5 dB
    np.testing.assert_allclose(correction_target_db(GRID, GRID, mag, tilt()), tilt().at(GRID),
                               atol=1e-12)


# -- EQ projects -----------------------------------------------------------------

def test_fit_auto_stores_the_target_and_the_report_judges_against_it(tmp_path):
    ir = write_ir(tmp_path / "room.wav")
    project = layers.new_project(SR)
    freqs, sm = layers.attach_measurement(project, ir)
    layers.fit_auto(project, freqs, sm, target=tilt(name="house"))
    stored = project["auto"]["settings"]["target"]
    assert stored["name"] == "house" and stored["hz"] == list(TILT_HZ)

    path = tmp_path / "eq.json"
    layers.save_project(project, str(path))
    again = layers.load_project(str(path))
    assert layers.project_target(again) == tilt(name="house")

    r = layers.plot_report(again)
    names = [s["name"] for s in r["plots"][1]["series"]]
    assert "Target (house)" in names
    assert "hlines" not in r["plots"][1]                    # no "flat" line against a target
    d = r["data"]
    assert d["target"] == "house"
    assert d["rms_predicted_vs_target_db"] < d["rms_measured_vs_target_db"]


def test_refit_without_a_target_goes_back_to_flat(tmp_path):
    ir = write_ir(tmp_path / "room.wav")
    project = layers.new_project(SR)
    freqs, sm = layers.attach_measurement(project, ir)
    layers.fit_auto(project, freqs, sm, target=tilt())
    layers.fit_auto(project, freqs, sm)
    assert project["auto"]["settings"]["target"] is None
    assert layers.project_target(project) is None
    assert "rms_predicted_vs_target_db" not in layers.plot_report(project)["data"]


def test_a_broken_stored_target_is_reported_on_load(tmp_path):
    project = layers.new_project(SR)
    project["auto"]["settings"]["target"] = {"name": "x", "hz": [1000.0], "db": [0.0]}
    path = tmp_path / "eq.json"
    path.write_text(json.dumps(project), encoding="utf-8")
    with pytest.raises(ValueError, match="auto.settings.target"):
        layers.load_project(str(path))


def test_a_long_target_is_thinned_when_stored():
    hz = tuple(np.geomspace(20, 20000, 5000))
    t = TargetCurve("dense", hz, tuple(-np.log2(np.asarray(hz) / 1000.0)))
    d = t.to_dict()
    assert len(d["hz"]) <= 2000
    np.testing.assert_allclose(TargetCurve.from_dict(d).at(GRID), t.at(GRID), atol=0.01)


# -- CLI ---------------------------------------------------------------------------

def test_eqapo_with_a_target_writes_a_config_that_delivers_it(tmp_path):
    room = [(90.0, 5.0, 9.0), (2500.0, 2.0, -5.0)]
    ir = write_ir(tmp_path / "room.wav", room)
    tf = write_target(tmp_path / "house.txt", [f"{h} {d}" for h, d in zip(TILT_HZ, TILT_DB)])
    out = tmp_path / "config.txt"
    assert run(["eqapo", "--input", ir, "--ir", "--target", tf, "--output", str(out)]) in (0, None)
    chan = loopback.parse_eqapo(str(out))[0]
    corr = loopback.expected_db(chan, GRID, SR)
    after = _room_db(room, GRID) + corr
    assert _rms_from(tilt(), GRID, after) < 0.6


def test_target_and_harman_on_the_command_line_are_refused(tmp_path):
    ir = write_ir(tmp_path / "room.wav")
    tf = write_target(tmp_path / "house.txt", ["20 4", "1000 0", "20000 -4"])
    with pytest.raises(SystemExit, match="alternatives"):
        cli.main(["eqapo", "--input", ir, "--ir", "--target", tf, "--harman",
                  "--output", str(tmp_path / "c.txt")])


def test_autoeq_stores_the_target_in_the_project(tmp_path):
    ir = write_ir(tmp_path / "room.wav")
    tf = write_target(tmp_path / "house.txt", ["20 4", "1000 0", "20000 -4"])
    proj = tmp_path / "eq.json"
    rep = tmp_path / "plot.json"
    assert run(["autoeq", "--ir", ir, "--project", str(proj), "--target", tf,
                "--json", str(rep)]) in (0, None)
    p = json.loads(proj.read_text())
    assert p["auto"]["settings"]["target"]["name"] == "house"
    assert json.loads(rep.read_text())["data"]["target"] == "house"


def test_measure_with_a_target_tilts_the_10_band_preset(tmp_path):
    ir = write_ir(tmp_path / "flat.wav", room=[])
    tf = write_target(tmp_path / "house.txt", ["20 4", "1000 0", "20000 -4"])
    out = tmp_path / "preset.json"
    assert run(["measure", "--input", ir, "--ir", "--target", tf, "--output", str(out)]) in (0, None)
    gains = [b["gain_db"] for b in json.loads(out.read_text())["bands"]]
    assert gains[0] > 2.0 and gains[-1] < -2.0


# -- The live-test judge -----------------------------------------------------------

def test_compare_judges_closeness_to_the_target_not_flatness(tmp_path):
    room = [(125.0, 1.0, 8.0), (2000.0, 1.0, -6.0)]
    before = write_ir(tmp_path / "before.wav", room)
    tf = write_target(tmp_path / "house.txt", ["20 4", "1000 0", "20000 -4"])
    cfg = str(tmp_path / "curve.txt")
    livetest.run_curvegen(["eqapo", "--input", before, "--ir", "--mode", "parametric",
                           "--target", tf, "--output", cfg])
    chan = loopback.parse_eqapo(cfg)[0]
    after = write_ir(tmp_path / "after.wav", room + [(fc, q, g) for fc, g, q in chan["filters"]])

    judged = livetest.compare_report(cfg, [("L", before)], [("L", after)], target=tf)
    by_id = {c["id"]: c for c in judged["criteria"]}
    assert "closer to the target" in by_id["flatter"]["text"]
    assert by_id["flatter"]["pass"] is True
    assert any(s["name"].startswith("target") for s in judged["plots"][0]["series"])

    # Against flat, the same tilted result is further off than against the target.
    vs_flat = livetest.compare_report(cfg, [("L", before)], [("L", after)])
    assert judged["data"]["L"]["rms_after_db"] < vs_flat["data"]["L"]["rms_after_db"]

    pred = livetest.predict_report(cfg, [("L", before)], target=tf)
    assert pred["data"]["L"]["rms_predicted_db"] < pred["data"]["L"]["rms_before_db"]
