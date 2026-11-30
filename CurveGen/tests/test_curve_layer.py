"""
The curve layer: an arbitrary frequency / gain curve in an EQ project.

What it must do: mean the same thing in Equalizer APO (a GraphicEQ line,
read back by the L2 parser) and in this project's engine (a minimum-phase
FIR in a version-2 preset, sent with set_fir) -- and not be sent to an
engine running at another sample rate, where those taps are wrong.
"""
from __future__ import annotations

import json
import re
import socket
import sys
import threading
from pathlib import Path

import jsonschema
import numpy as np
import pytest

from curvegen import cli, export, fir, layers

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import loopback  # noqa: E402  -- the L2 Equalizer APO parser

SR = 48000
SCHEMA = json.loads((Path(__file__).resolve().parents[2] / "shared" / "preset_schema.json")
                    .read_text(encoding="utf-8"))
POINTS = [[20.0, 6.0], [60.0, 6.0], [100.0, -4.0], [200.0, 0.0], [1000.0, 0.0],
          [3000.0, 3.0], [8000.0, -6.0], [16000.0, -10.0]]


def grid(sr=SR):
    return np.logspace(np.log10(20), np.log10(min(20000, 0.45 * sr)), 500)


# -- the curve model -------------------------------------------------------------

def test_curve_interpolates_in_log_frequency_and_holds_its_ends():
    pts = [[100.0, 0.0], [1000.0, 10.0]]
    assert fir.curve_db(pts, [10.0, 100.0, 1000.0, 20000.0]).tolist() == [0.0, 0.0, 10.0, 10.0]
    # sqrt(100 * 1000) is half way in log-f.
    assert fir.curve_db(pts, [316.227766])[0] == pytest.approx(5.0, abs=1e-6)
    assert fir.curve_db([], [50.0, 500.0]).tolist() == [0.0, 0.0]
    assert fir.curve_db([[500.0, -3.0]], [50.0, 5000.0]).tolist() == [-3.0, -3.0]
    assert fir.curve_db(pts, [0.0])[0] == 0.0           # DC takes the first point


@pytest.mark.parametrize("bad, match", [
    ([[100, 0], [100, 1]], "increase"),
    ([[200, 0], [100, 1]], "increase"),
    ([[0, 0]], "> 0 Hz"),
    ([[100, 31]], "30 dB"),
    ([[100, float("nan")]], "finite"),
    ([[100, 1, 2]], r"\[hz, db\]"),
])
def test_bad_points_are_refused(bad, match):
    with pytest.raises(ValueError, match=match):
        fir.validate_points(bad)
    p = layers.new_project(SR)
    p["curve"]["points"] = bad
    with pytest.raises(ValueError, match="curve: "):
        layers.validate(p)


def test_thinning_keeps_the_shape():
    hz = np.logspace(np.log10(20), np.log10(20000), 5000)
    pts = [[h, 3.0 * np.sin(np.log(h))] for h in hz]
    thin = fir.thin_points(pts)
    assert len(thin) == fir.MAX_CURVE_POINTS
    f = grid()
    assert np.max(np.abs(fir.curve_db(thin, f) - fir.curve_db(pts, f))) < 0.01


# -- the FIR ---------------------------------------------------------------------

@pytest.mark.parametrize("sr, tol", [(44100, 0.05), (48000, 0.05), (96000, 0.1)])
def test_fir_delivers_the_curve(sr, tol):
    """The default taps follow the curve's sharp corners within tol; resolution halves at 96 kHz."""
    h = fir.minimum_phase_fir(POINTS, sr)
    assert len(h) == fir.DEFAULT_FIR_TAPS and np.all(np.isfinite(h))
    err = fir.fir_response_db(h, grid(sr), sr) - fir.curve_db(POINTS, grid(sr))
    assert np.max(np.abs(err)) < tol


def test_the_default_length_resolves_a_narrow_bass_dip_4096_taps_could_not():
    """A -10 dB dip 6 Hz wide at 40 Hz (a room mode's width): 4096 taps
    (11.7 Hz resolution at 48 kHz, the old limit) reach only about -5 dB of
    it; the default 16384 and the 65536 limit follow it."""
    points = [[20.0, 0.0], [37.0, 0.0], [40.0, -10.0], [43.0, 0.0], [20000.0, 0.0]]
    g = np.geomspace(20.0, 100.0, 600)

    def worst(taps):
        h = fir.minimum_phase_fir(points, SR, taps=taps)
        return np.max(np.abs(fir.fir_response_db(h, g, SR) - fir.curve_db(points, g)))

    assert worst(4096) > 3.0
    assert worst(fir.DEFAULT_FIR_TAPS) < 1.0
    assert worst(fir.MAX_FIR_TAPS) < 0.3


def test_fir_is_minimum_phase_so_it_adds_little_delay():
    """Energy sits at the start: 99% of it within the first 5 ms at 48 kHz."""
    h = fir.minimum_phase_fir(POINTS, SR)
    e = np.cumsum(h ** 2) / np.sum(h ** 2)
    assert e[int(0.005 * SR)] > 0.99
    assert np.argmax(np.abs(h)) < 10


def test_flat_curve_is_a_unit_impulse():
    h = fir.minimum_phase_fir([[100.0, 0.0], [1000.0, 0.0]], SR)
    assert h[0] == pytest.approx(1.0, abs=1e-9)
    assert np.max(np.abs(h[1:])) < 1e-9


# -- the project layer -----------------------------------------------------------

def project():
    p = layers.new_project(SR, 31)
    p["user"]["filters"] = [layers.make_filter("PK", 1000, 2, 3.0)]
    p["curve"] = {"enabled": True, "name": "house", "points": POINTS}
    return p


def test_curve_layer_is_in_the_sum_and_the_preamp():
    p = project()
    f = grid()
    assert np.allclose(layers.layer_response_db(p, "curve", f), fir.curve_db(POINTS, f))
    total = layers.total_response_db(p, f)
    assert np.allclose(total, layers.layer_response_db(p, "user", f) + fir.curve_db(POINTS, f))
    assert layers.preamp_db(p) <= -6.0          # covers the curve's +6 dB bass
    p["curve"]["enabled"] = False
    assert np.allclose(layers.total_response_db(p, f), layers.layer_response_db(p, "user", f))
    assert layers.engine_fir(p) is None
    assert "GraphicEQ" not in layers.render_eqapo(p)


def test_old_projects_load_with_an_empty_curve(tmp_path):
    p = layers.new_project(SR)
    del p["curve"]
    path = tmp_path / "old.json"
    path.write_text(json.dumps(p))
    q = layers.load_project(str(path))
    assert q["curve"] == {"enabled": True, "name": "", "points": []}
    assert layers.engine_fir(q) is None


def test_graphiceq_line_reads_back_as_the_same_curve(tmp_path):
    """render_eqapo -> loopback.parse_eqapo -> expected_db == the project's own model."""
    p = project()
    text = layers.render_eqapo(p)
    line = next(l for l in text.splitlines() if l.startswith("GraphicEQ:"))
    assert "# Curve: house (8 points)" in text
    # Never a point with exactly three decimals (Equalizer APO's Fc rule, F20).
    assert not re.search(r"\d\.\d{3}(?!\d)", line)
    cfg = tmp_path / "c.txt"
    cfg.write_text(text)
    chans = loopback.parse_eqapo(str(cfg))
    assert chans[0]["graphiceq"] == [POINTS] and chans[1]["graphiceq"] == [POINTS]
    f = grid()
    assert np.max(np.abs(loopback.expected_db(chans[0], f, SR)
                         - layers.total_response_db(p, f, include_preamp=True))) < 0.01


def test_graphiceq_is_scoped_by_channel_and_parsed_strictly(tmp_path):
    cfg = tmp_path / "c.txt"
    cfg.write_text("Channel: L\nGraphicEQ: 100 0; 1000 6;\nChannel: all\n")
    l, r = loopback.parse_eqapo(str(cfg))
    assert l["graphiceq"] == [[[100.0, 0.0], [1000.0, 6.0]]] and r["graphiceq"] == []
    assert loopback.expected_db(r, np.array([2000.0]), SR)[0] == 0.0
    assert loopback.expected_db(l, np.array([2000.0]), SR)[0] == pytest.approx(6.0)
    cfg.write_text("GraphicEQ: 100 0; 1000\n")
    with pytest.raises(SystemExit, match="not 'Hz dB'"):
        loopback.parse_eqapo(str(cfg))


def test_curve_file_import(tmp_path):
    src = tmp_path / "my curve.txt"
    src.write_text("* REW export\nFreq(Hz) SPL(dB)\n20, 4\n1000, 0\n20000, -4\n")
    p = layers.set_curve_from_file(layers.new_project(SR), str(src))
    assert p["curve"]["points"] == [[20.0, 4.0], [1000.0, 0.0], [20000.0, -4.0]]
    assert p["curve"]["name"] == "my curve"
    src.write_text("100 0\n1000 40\n")
    with pytest.raises(ValueError, match="30 dB"):
        layers.set_curve_from_file(layers.new_project(SR), str(src))


def test_layers_command_sets_the_curve_and_writes_the_fir_preset(tmp_path):
    proj = tmp_path / "eq.json"
    layers.save_project(layers.new_project(SR), str(proj))
    src = tmp_path / "house.txt"
    src.write_text("\n".join(f"{h} {d}" for h, d in POINTS))
    out = tmp_path / "engine.json"
    with pytest.raises(SystemExit) as e:
        cli.main(["layers", "--project", str(proj), "--curve", str(src), "--preset", str(out)])
    assert e.value.code == 0
    assert layers.load_project(str(proj))["curve"]["points"] == POINTS
    data = json.loads(out.read_text())
    jsonschema.validate(data, SCHEMA)
    assert data["fir"]["sample_rate"] == SR and len(data["fir"]["taps"]) == fir.DEFAULT_FIR_TAPS
    taps, sr = export.preset_to_fir(export.read_preset(str(out)))
    f = grid()
    assert np.max(np.abs(fir.fir_response_db(taps, f, sr) - fir.curve_db(POINTS, f))) < 0.25

    with pytest.raises(SystemExit) as e:
        cli.main(["layers", "--project", str(proj), "--clear-curve", "--preset", str(out)])
    assert e.value.code == 0
    assert "fir" not in json.loads(out.read_text())


def test_bad_fir_in_a_preset_is_refused(tmp_path):
    path = tmp_path / "p.json"
    export.write_filter_preset(str(path), "x", [], 0.0, fir_taps=[1.0], fir_sample_rate=SR)
    good = json.loads(path.read_text())
    jsonschema.validate(good, SCHEMA)
    for fir_obj, match in [({"sample_rate": SR, "taps": []}, "taps"),
                           ({"sample_rate": SR, "taps": [0.0] * (fir.MAX_FIR_TAPS + 1)}, "taps"),
                           ({"sample_rate": 0, "taps": [1.0]}, "sample_rate"),
                           ({"taps": [1.0]}, "sample_rate")]:
        bad = dict(good, fir=fir_obj)
        path.write_text(json.dumps(bad))
        with pytest.raises(ValueError, match=match):
            export.read_preset(str(path))
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(bad, SCHEMA)
    with pytest.raises(ValueError, match="sample rate"):
        export.write_filter_preset(str(path), "x", [], 0.0, fir_taps=[1.0])


# -- send ------------------------------------------------------------------------

class FakeDaemon:
    """One connection; records commands; get_state reports `rate`."""

    def __init__(self, path, rate):
        self.lines, self.rate = [], rate
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.sock.listen(1)
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        conn, _ = self.sock.accept()
        with conn:
            buf = b""
            while True:
                data = conn.recv(1 << 20)
                if not data:
                    break
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    cmd = json.loads(line)
                    self.lines.append(cmd)
                    reply = {"sample_rate": self.rate, "fir_length": 0} \
                        if cmd["cmd"] == "get_state" else {"ok": True}
                    conn.sendall(json.dumps(reply, separators=(",", ":")).encode() + b"\n")

    def close(self):
        self.thread.join(5)
        self.sock.close()


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX") or socket.AF_UNIX is None,
                    reason="needs Unix domain sockets")
@pytest.mark.parametrize("with_curve, rate", [(True, SR), (True, 44100), (False, 44100)])
def test_send_installs_or_clears_the_fir_and_checks_the_rate(tmp_path, with_curve, rate):
    import argparse
    sock_path = str(tmp_path / "d.sock")
    try:
        daemon = FakeDaemon(sock_path, rate)
    except OSError as e:
        pytest.skip(f"cannot bind a Unix socket here: {e}")
    p = project() if with_curve else layers.new_project(SR)
    preset = tmp_path / "p.json"
    export.write_filter_preset(str(preset), "x", layers.engine_filters(p), layers.preamp_db(p),
                               fir_taps=layers.engine_fir(p), fir_sample_rate=SR)
    try:
        rc = cli.cmd_send(argparse.Namespace(preset=str(preset), socket=sock_path))
    finally:
        daemon.close()
    cmds = [c["cmd"] for c in daemon.lines]
    if not with_curve:
        assert rc == 0 and cmds == ["set_preamp", "set_filters", "clear_fir"]
    elif rate == SR:
        assert rc == 0 and cmds == ["get_state", "set_preamp", "set_filters", "set_fir"]
        assert len(daemon.lines[-1]["taps"]) == fir.DEFAULT_FIR_TAPS
    else:
        assert rc == 1 and cmds == ["get_state"]      # wrong rate: nothing changed
