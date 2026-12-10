"""
tests/test_autoeq_fir.py -- the auto layer's "hybrid" mode ("fir" until 2026-12-10; ARCHITECTURE.md
section 6.4, step 2): a few wide biquads for the broad shape, the precise rest
as curve points the engine runs as an FIR and Equalizer APO as GraphicEQ.

The rooms are closed-form biquad cascades, so the measured and the corrected
responses are known exactly. No audio device.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest
from scipy.io import wavfile
from scipy.signal import lfilter

from curvegen import cli, fir, layers
from curvegen.response import _peaking_biquad_coeffs, evaluate_eq_response_db

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import loopback  # noqa: E402  -- its Equalizer APO parser, the one L2 uses

SR = 48000
# Broad: a bass hump and a presence dip. Narrow: two room modes and a null
# no handful of wide bells can follow.
ROOM = [(60.0, 0.7, 5.0), (3000.0, 1.0, -3.0),
        (45.0, 8.0, 9.0), (118.0, 6.0, -6.0), (210.0, 10.0, 5.0)]
FREQS = np.geomspace(10.0, 23000.0, 6000)


def room_db(freqs=FREQS):
    return evaluate_eq_response_db(freqs, [r[0] for r in ROOM], [r[2] for r in ROOM],
                                   q=[r[1] for r in ROOM], sample_rate=SR)


def fitted(mode, **kw):
    p = layers.new_project(SR)
    return layers.fit_auto(p, FREQS, room_db(), mode=mode, **kw)


def engine_db(project, freqs):
    """What this project's engine delivers: its filter list, then its one FIR."""
    total = np.zeros_like(freqs)
    for f in layers.engine_filters(project):
        total += layers.filter_response_db(freqs, f, SR)
    taps = layers.engine_fir(project)
    if taps is not None:
        total += fir.fir_response_db(taps, freqs, SR)
    return total


def flatness(project, lo, hi):
    """(RMS, worst) deviation from flat of room + engine, level removed, in [lo, hi]."""
    g = np.geomspace(lo, hi, 600)
    dev = room_db(g) + engine_db(project, g)
    dev -= dev.mean()
    return float(np.sqrt(np.mean(dev ** 2))), float(np.max(np.abs(dev)))


def test_fir_mode_is_a_few_wide_bells_plus_a_residual():
    p = fitted("hybrid")
    s = p["auto"]["settings"]
    assert s["mode"] == "hybrid" and s["filters"] == layers.HYBRID_FILTERS
    flt = p["auto"]["filters"]
    assert 1 <= len(flt) <= layers.HYBRID_FILTERS
    assert all(layers.HYBRID_Q_RANGE[0] - 1e-9 <= f["q"] <= layers.HYBRID_Q_RANGE[1] + 1e-9
               for f in flt)
    pts = layers.auto_residual_points(p)
    lo, hi = s["freq_range"]
    assert len(pts) > 400                      # 1/48 octave over the fit range
    hz = np.array([q[0] for q in pts])
    assert hz[0] >= lo - 1e-9 and hz[-1] <= min(hi, 0.45 * SR) + 1e-9
    assert np.all(np.diff(hz) > 0)


def test_fir_mode_corrects_the_modes_the_wide_bells_cannot():
    """Through the engine (filters, then the FIR) the narrow modes are gone:
    the same four wide bells alone leave several dB."""
    fir_rms, fir_worst = flatness(fitted("hybrid"), 30.0, 10000.0)
    bells = fitted("parametric", filters=layers.HYBRID_FILTERS,
                   q_range=list(layers.HYBRID_Q_RANGE))
    bells_rms, bells_worst = flatness(bells, 30.0, 10000.0)
    print(f"fir mode: rms {fir_rms:.3f} worst {fir_worst:.3f}; "
          f"4 wide bells: rms {bells_rms:.3f} worst {bells_worst:.3f}")
    assert bells_worst > 4.0
    assert fir_worst < 1.0 and fir_rms < 0.25


def test_fir_mode_is_at_least_as_flat_as_the_default_parametric_fit():
    fir_rms, _ = flatness(fitted("hybrid"), 30.0, 10000.0)
    par_rms, _ = flatness(fitted("parametric"), 30.0, 10000.0)
    assert fir_rms <= par_rms + 0.05


def test_residual_is_limited_tapered_and_zero_outside_its_range():
    p = fitted("hybrid", max_gain=4.0, fir_max_hz=300.0)
    pts = layers.auto_residual_points(p)
    hz = np.array([q[0] for q in pts])
    db = np.array([q[1] for q in pts])
    assert np.max(np.abs(db)) <= 4.0 + 1e-9
    assert hz[-1] == pytest.approx(300.0, rel=1e-3)
    assert abs(db[0]) < 1e-3 and abs(db[-1]) < 1e-3
    # Held past the ends, so nothing above 300 Hz or below 20 Hz.
    assert np.max(np.abs(fir.curve_db(pts, np.array([10.0, 400.0, 5000.0])))) < 1e-3


def test_the_project_model_includes_the_residual():
    p = fitted("hybrid")
    g = np.geomspace(20.0, 16000.0, 300)
    want = sum(layers.filter_response_db(g, f, SR) for f in p["auto"]["filters"]) \
        + fir.curve_db(layers.auto_residual_points(p), g)
    assert np.allclose(layers.layer_response_db(p, "auto", g), want)
    p["auto"]["enabled"] = False
    assert layers.auto_residual_points(p) == [] and layers.engine_fir(p) is None


def test_engine_fir_carries_curve_layer_and_residual_summed():
    p = fitted("hybrid")
    p["curve"]["points"] = [[100.0, 0.0], [1000.0, 3.0], [4000.0, 0.0]]
    pts = layers.fir_points(p)
    g = np.geomspace(20.0, 16000.0, 400)
    assert np.allclose(fir.curve_db(pts, g),
                       fir.curve_db(p["curve"]["points"], g)
                       + fir.curve_db(layers.auto_residual_points(p), g), atol=1e-9)
    taps = layers.engine_fir(p)
    err = fir.fir_response_db(taps, g, SR) - fir.curve_db(pts, g)
    assert np.max(np.abs(err[g >= 30.0])) < 0.3


def test_equalizer_apo_config_matches_the_model(tmp_path):
    """Equalizer APO gets the residual as a second GraphicEQ line; L2's parser
    models the whole config as the project does."""
    p = fitted("hybrid")
    p["curve"]["points"] = [[200.0, 0.0], [2000.0, -2.0]]
    cfg = tmp_path / "config.txt"
    layers.write_eqapo(p, str(cfg))
    text = cfg.read_text()
    assert text.count("GraphicEQ:") == 2 and "precise part" in text
    chan = loopback.parse_eqapo(str(cfg))[0]
    g = np.geomspace(20.0, 16000.0, 400)
    want = layers.total_response_db(p, g, include_preamp=True)
    assert np.max(np.abs(loopback.expected_db(chan, g, SR) - want)) < 0.02


def test_refit_in_parametric_mode_drops_the_residual():
    p = fitted("hybrid")
    layers.fit_auto(p, FREQS, room_db(), mode="parametric")
    assert "residual" not in p["auto"] and p["auto"]["settings"]["mode"] == "parametric"


@pytest.mark.parametrize("mutate, match", [
    (lambda p: p["auto"]["settings"].__setitem__("mode", "linear"), "mode"),
    (lambda p: p["auto"].__setitem__("residual", {"points": [[100.0, 1.0], [50.0, 0.0]]}), "auto.residual"),
    (lambda p: p["auto"].__setitem__("residual", {"points": [[100.0, 99.0]]}), "auto.residual"),
])
def test_validation_rejects(mutate, match):
    p = fitted("hybrid")
    mutate(p)
    with pytest.raises(ValueError, match=match):
        layers.validate(p)


def test_fit_auto_refuses_an_unknown_mode():
    with pytest.raises(ValueError, match="mode"):
        fitted("linear")


def test_round_trip(tmp_path):
    p = fitted("hybrid")
    path = tmp_path / "p.json"
    layers.save_project(p, str(path))
    q = layers.load_project(str(path))
    assert q["auto"]["residual"] == p["auto"]["residual"]


# -- the autoeq command ------------------------------------------------------

def write_ir(path, n=65536):
    x = np.zeros(n)
    x[100] = 1.0
    for fc, q, g in ROOM:
        b0, b1, b2, a1, a2 = _peaking_biquad_coeffs(fc, q, g, SR)
        x = lfilter([b0, b1, b2], [1.0, a1, a2], x)
    wavfile.write(str(path), SR, x.astype(np.float32))
    return str(path)


def run(argv):
    with pytest.raises(SystemExit) as e:
        cli.main(argv)
    return e.value.code


def test_autoeq_mode_fir_writes_project_config_and_preset(tmp_path, capsys):
    ir = write_ir(tmp_path / "room.wav")
    proj, cfg, pre = tmp_path / "p.json", tmp_path / "c.txt", tmp_path / "p_preset.json"
    assert run(["autoeq", "--ir", ir, "--project", str(proj), "--mode", "hybrid",
                "--fir-max-hz", "500", "--eqapo", str(cfg), "--preset", str(pre)]) == 0
    out = capsys.readouterr().out
    assert "Precise part (FIR)" in out
    out.encode("ascii")                         # cli output stays ASCII (cp1252 pipes)
    p = layers.load_project(str(proj))
    assert p["auto"]["settings"]["mode"] == "hybrid" and p["auto"]["settings"]["fir_max_hz"] == 500.0
    assert len(p["auto"]["filters"]) <= layers.HYBRID_FILTERS
    assert layers.auto_residual_points(p)[-1][0] == pytest.approx(500.0, rel=1e-3)
    preset = json.loads(pre.read_text())
    assert preset["fir"]["sample_rate"] == SR and len(preset["fir"]["taps"]) == fir.DEFAULT_FIR_TAPS
    assert len(preset["filters"]) == len(p["auto"]["filters"])
    assert cfg.read_text().count("GraphicEQ:") == 1


def test_autoeq_mode_fir_from_a_wav_corrects_the_modes(tmp_path):
    """The whole CLI path (IR -> FFT -> 1/12-octave smoothing -> fit) on the
    mode room: the engine's delivered response, judged against the true room."""
    ir = write_ir(tmp_path / "room.wav")
    proj = tmp_path / "p.json"
    assert run(["autoeq", "--ir", ir, "--project", str(proj), "--mode", "hybrid",
                "--fir-max-hz", "500"]) == 0
    p = layers.load_project(str(proj))
    rms, worst = flatness(p, 30.0, 400.0)
    print(f"wav path, 30-400 Hz: rms {rms:.3f} worst {worst:.3f}")
    assert worst < 1.5 and rms < 0.4
    assert_no_cancelling_bells(p["auto"]["filters"])


def test_autoeq_mode_fir_bells_do_not_cancel_on_a_short_ir(tmp_path):
    """A 16384-sample IR (2.9 Hz bins, what vm/windows/make_rooms.py wrote)
    is where the bells, fitted to the 1/12-octave data, became the pair."""
    ir = write_ir(tmp_path / "room.wav", n=16384)
    proj = tmp_path / "p.json"
    assert run(["autoeq", "--ir", ir, "--project", str(proj), "--mode", "hybrid",
                "--fir-max-hz", "500"]) == 0
    assert_no_cancelling_bells(layers.load_project(str(proj))["auto"]["filters"])


def assert_no_cancelling_bells(flt):
    """Fitted to the 1/12-octave data from a WAV, the bells once chased the
    modes as a cancelling pair (-11 dB Q 0.7 and +12 dB Q 1.4, both at
    120 Hz), spending 23 dB of headroom on nothing; worst 3.4 dB from 30 to
    400 Hz. Fitted to a 1/3-octave smoothing they follow the broad shape. Two
    of opposite sign within an octave may still follow a dip next to a peak,
    but together they stay under 10 dB."""
    for a in flt:
        for b in flt:
            if a["gain_db"] * b["gain_db"] < 0 and abs(np.log2(a["fc"] / b["fc"])) <= 1.0:
                assert abs(a["gain_db"]) + abs(b["gain_db"]) <= 10.0, flt


def test_autoeq_default_is_still_parametric(tmp_path):
    ir = write_ir(tmp_path / "room.wav")
    proj = tmp_path / "p.json"
    assert run(["autoeq", "--ir", ir, "--project", str(proj)]) == 0
    p = layers.load_project(str(proj))
    assert p["auto"]["settings"]["mode"] == "parametric" and "residual" not in p["auto"]
