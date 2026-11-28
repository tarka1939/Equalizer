"""
tests/test_layers.py -- the layered EQ project (curvegen/layers.py) and the
`autoeq` / `layers` commands.

The rooms are closed-form biquad cascades, so the measured and the corrected
responses are known exactly. No audio device.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np
import pytest
from scipy.io import wavfile
from scipy.signal import lfilter

from curvegen import cli, layers
from curvegen.response import _peaking_biquad_coeffs, evaluate_eq_response_db

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import loopback  # noqa: E402  -- its Equalizer APO parser, the one L2 uses

SR = 48000
ROOM = [(90.0, 5.0, 9.0), (2500.0, 2.0, -5.0)]


def write_ir(path, room=ROOM, sr=SR, n=32768):
    x = np.zeros(n)
    x[100] = 1.0
    for fc, q, g in room:
        b0, b1, b2, a1, a2 = _peaking_biquad_coeffs(fc, q, g, sr)
        x = lfilter([b0, b1, b2], [1.0, a1, a2], x)
    wavfile.write(str(path), sr, x.astype(np.float32))
    return str(path)


def run(argv, monkeypatch=None):
    with pytest.raises(SystemExit) as e:
        cli.main(argv)
    return e.value.code


# -- ISO bands and filter shapes ------------------------------------------

def test_iso_band_sets():
    assert len(layers.ISO_BANDS[10]) == 10 and len(layers.ISO_BANDS[15]) == 15
    assert len(layers.ISO_BANDS[31]) == 31
    assert layers.ISO_BANDS[31][0] == 20 and layers.ISO_BANDS[31][-1] == 20000
    assert layers.ISO_Q[10] == pytest.approx(1.414, abs=1e-3)
    assert layers.ISO_Q[15] == pytest.approx(2.145, abs=1e-3)
    assert layers.ISO_Q[31] == pytest.approx(4.318, abs=1e-3)
    # 1/3-octave sets are a third of an octave apart (nominal values: within 3%).
    r = np.diff(np.log2(layers.ISO_BANDS[31]))
    assert np.all(np.abs(r - 1 / 3) < 0.04)


def test_pk_matches_the_shared_response_model():
    f = layers.make_filter("PK", 1000, 2.0, 6.0)
    hz = np.logspace(1, 4.3, 50)
    assert np.allclose(layers.filter_response_db(hz, f, SR),
                       evaluate_eq_response_db(hz, [1000], [6.0], q=2.0, sample_rate=SR))


@pytest.mark.parametrize("ftype, lo, hi", [("LSC", 6.0, 0.0), ("HSC", 0.0, 6.0)])
def test_shelves(ftype, lo, hi):
    f = layers.make_filter(ftype, 1000, 0.707, 6.0)
    r = layers.filter_response_db([20.0, 1000.0, 20000.0], f, SR)
    assert r[0] == pytest.approx(lo, abs=0.1)
    assert r[2] == pytest.approx(hi, abs=0.15)
    assert r[1] == pytest.approx(3.0, abs=0.1)          # RBJ: half the gain at Fc


def test_disabled_and_invalid_filters():
    f = layers.make_filter("PK", 100, 1, 6, enabled=False)
    assert np.all(layers.filter_response_db([100.0], f, SR) == 0)
    for bad in (dict(ftype="XX", fc=100, q=1, gain_db=1), dict(ftype="PK", fc=0, q=1, gain_db=1),
                dict(ftype="PK", fc=100, q=0, gain_db=1), dict(ftype="PK", fc=100, q=1, gain_db=40)):
        with pytest.raises(ValueError):
            layers.make_filter(**bad)


# -- Project -----------------------------------------------------------------

def test_layers_add_and_preamp_covers_the_sum(tmp_path):
    p = layers.new_project(SR, 31)
    p["auto"]["filters"] = [layers.make_filter("PK", 100, 4, 4.0)]
    p["graphic"]["gains_db"][layers.ISO_BANDS[31].index(100)] = 3.0
    p["user"]["filters"] = [layers.make_filter("LSC", 200, 0.7, 2.0)]
    p["curve"]["points"] = [[50.0, 1.0], [200.0, 1.0]]
    hz = np.array([100.0])
    parts = [layers.layer_response_db(p, l, hz)[0] for l in layers.LAYERS]
    assert layers.total_response_db(p, hz)[0] == pytest.approx(sum(parts))
    assert all(v > 0 for v in parts)
    peak = np.max(layers.total_response_db(p, np.logspace(1, 4.3, 4000)))
    assert layers.preamp_db(p) == pytest.approx(-peak, abs=0.05)
    p["preamp_db"] = -2.5
    assert layers.preamp_db(p) == -2.5
    # A disabled layer drops out of the sum and the file.
    p["preamp_db"] = "auto"
    p["user"]["enabled"] = False
    assert layers.total_response_db(p, hz)[0] == pytest.approx(parts[0] + parts[1] + parts[3])
    assert "User parametric" not in layers.render_eqapo(p)


def test_round_trip_keeps_unknown_keys(tmp_path):
    p = layers.new_project(44100, 15)
    p["gui"] = {"selected": 3}
    p["user"]["filters"].append(layers.make_filter("HSC", 8000, 0.7, -2))
    path = tmp_path / "p.json"
    layers.save_project(p, str(path))
    q = layers.load_project(str(path))
    assert q == p
    path.read_bytes().decode("ascii")


@pytest.mark.parametrize("mutate", [
    lambda p: p.update(format="other"),
    lambda p: p["graphic"].update(bands=12),
    lambda p: p["graphic"]["gains_db"].pop(),
    lambda p: p["graphic"]["gains_db"].__setitem__(0, 13.0),
    lambda p: p.update(preamp_db="loud"),
    lambda p: p.update(version=99),
])
def test_validation_rejects(mutate):
    p = layers.new_project()
    mutate(p)
    with pytest.raises(ValueError):
        layers.validate(p)


def test_switching_band_sets_keeps_the_shape():
    p = layers.new_project(SR, 31)
    g = p["graphic"]["gains_db"]
    for i, hz in enumerate(layers.ISO_BANDS[31]):
        g[i] = 4.0 if hz <= 125 else 0.0                   # a bass shelf
    layers.set_graphic_bands(p, 10)
    gains10 = dict(zip(layers.ISO_BANDS[10], p["graphic"]["gains_db"]))
    assert gains10[63] > 3.0 and abs(gains10[2000]) < 0.5
    layers.validate(p)


def test_graphic_skips_zero_bands_and_bands_near_nyquist():
    p = layers.new_project(44100, 31)
    p["graphic"]["gains_db"] = [1.0] * 31
    hz = [f["fc"] for f in layers.graphic_filters(p)]
    assert 20000 not in hz and 16000 in hz                  # 20 kHz >= 0.45 * 44.1 kHz
    p["graphic"]["gains_db"] = [0.0] * 31
    assert layers.graphic_filters(p) == []


# -- Equalizer APO output ----------------------------------------------------

def test_eqapo_output_parses_and_matches_the_model(tmp_path):
    p = layers.new_project(SR, 10)
    p["auto"]["filters"] = [layers.make_filter("PK", 124.426, 3.3, -6.0),
                            layers.make_filter("PK", 3000, 2, 2, enabled=False)]
    p["graphic"]["gains_db"][layers.ISO_BANDS[10].index(1000)] = 2.0
    p["user"]["filters"] = [layers.make_filter("LSC", 105, 0.7, 3.1)]
    text = layers.render_eqapo(p, comment="test")
    assert "Filter: OFF PK Fc 3000 Hz" in text
    # Never three decimals (Equalizer APO reads x.yyy as thousands).
    assert not re.search(r"Fc \d+\.\d{3} Hz", text)
    assert "Fc 124.43 Hz" in text
    assert re.search(r"^Filter: ON LSC Fc 105 Hz Gain 3\.10 dB Q 0\.70$", text, re.M)
    assert text.index("Preamp:") < text.index("Filter:")
    path = tmp_path / "c.txt"
    layers.write_eqapo(p, str(path))
    parsed = loopback.parse_eqapo(str(path))[0]
    assert parsed["preamp"] == pytest.approx(layers.preamp_db(p), abs=0.01)


# -- autoeq / layers commands ------------------------------------------------

def test_autoeq_fits_the_room_and_writes_all_outputs(tmp_path):
    ir = write_ir(tmp_path / "room.wav")
    proj, cfg, rep = tmp_path / "eq.json", tmp_path / "eq.txt", tmp_path / "plot.json"
    assert run(["autoeq", "--ir", ir, "--project", str(proj), "--eqapo", str(cfg),
                "--json", str(rep)]) == 0
    p = layers.load_project(str(proj))
    assert p["graphic"]["bands"] == 31 and p["measurement"]["ir"] == ir
    fcs = [f["fc"] for f in p["auto"]["filters"]]
    assert any(abs(np.log2(fc / 90)) < 0.25 for fc in fcs)
    report = json.loads(rep.read_text(encoding="ascii"))
    assert report["kind"] == "layers" and len(report["plots"]) == 2
    d = report["data"]
    assert d["rms_predicted_db"] < 0.3 * d["rms_measured_db"]
    names = [s["name"] for s in report["plots"][0]["series"]]
    assert names == ["Auto-EQ", "Graphic EQ", "User EQ", "Curve", "Sum of layers"]
    assert "# Auto-EQ" in cfg.read_text(encoding="ascii")


def test_autoeq_refit_keeps_the_users_layers(tmp_path):
    ir = write_ir(tmp_path / "room.wav")
    proj = tmp_path / "eq.json"
    assert run(["autoeq", "--ir", ir, "--project", str(proj), "--bands", "15"]) == 0
    p = layers.load_project(str(proj))
    p["graphic"]["gains_db"][0] = 2.0
    p["user"]["filters"] = [layers.make_filter("HSC", 6000, 0.7, 3)]
    layers.save_project(p, str(proj))
    assert run(["autoeq", "--ir", ir, "--project", str(proj), "--filters", "2"]) == 0
    q = layers.load_project(str(proj))
    assert q["graphic"] == p["graphic"] and q["user"] == p["user"]
    assert len(q["auto"]["filters"]) <= 2


def test_layers_command_switches_bands_and_renders(tmp_path, capsys):
    p = layers.new_project(SR, 31)
    p["graphic"]["gains_db"][5] = 3.0
    path = tmp_path / "eq.json"
    layers.save_project(p, str(path))
    assert run(["layers", "--project", str(path), "--bands", "10"]) == 0
    assert layers.load_project(str(path))["graphic"]["bands"] == 10
    capsys.readouterr()
    assert run(["layers", "--project", str(path)]) == 0
    assert "Graphic EQ, 10 ISO bands" in capsys.readouterr().out


def test_eqapo_on_a_flat_room_writes_a_flat_config(tmp_path):
    ir = write_ir(tmp_path / "flat.wav", room=[])
    out = tmp_path / "c.txt"
    assert run(["eqapo", "--input", ir, "--ir", "--output", str(out)]) == 0
    parsed = loopback.parse_eqapo(str(out))[0]
    assert parsed == {"preamp": 0.0, "filters": [], "graphiceq": []}


def test_loopback_parser_models_shelves_and_skips_off(tmp_path):
    """The L2 checker and the GUI's predict/compare read layered configs."""
    p = layers.new_project(SR, 10)
    p["user"]["filters"] = [layers.make_filter("LSC", 105, 0.7, 3.1),
                            layers.make_filter("HSC", 6000, 0.7, -2.0),
                            layers.make_filter("PK", 1000, 1, 5, enabled=False)]
    path = tmp_path / "c.txt"
    layers.write_eqapo(p, str(path))
    chan = loopback.parse_eqapo(str(path))[0]
    assert [f.type for f in chan["filters"]] == ["LSC", "HSC"]
    fc, gain, q = chan["filters"][0]                       # still unpacks as before
    hz = np.logspace(1.3, 4.3, 200)
    want = layers.total_response_db(p, hz, include_preamp=True)
    assert np.allclose(loopback.expected_db(chan, hz, SR), want, atol=0.01)
