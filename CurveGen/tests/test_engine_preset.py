"""
tests/test_engine_preset.py -- the EQ project on this project's own engine:
layers.engine_filters, the version-2 (filter list) preset, `layers --preset`
and `send`'s set_filters.

The daemon side (set_filters -> DSP::FilterBank) is tested in C++
(daemon/tests/test_ipc_server.cpp, DSP/tests/test_filter_bank.cpp, which
measures the engine against curvegen.layers.filter_response_db). Here: that
what CurveGen hands the engine is the curve the project describes, and that
the files match shared/preset_schema.json.
"""
from __future__ import annotations

import json
import socket
import threading
from pathlib import Path

import jsonschema
import numpy as np
import pytest

from curvegen import cli, export, layers

SR = 48000
SCHEMA = json.loads((Path(__file__).resolve().parents[2] / "shared" / "preset_schema.json")
                    .read_text(encoding="utf-8"))


def project():
    p = layers.new_project(SR, 31)
    p["auto"]["filters"] = [layers.make_filter("PK", 90, 5, -6.0),
                            layers.make_filter("PK", 2500, 2, -3.0, enabled=False)]
    p["graphic"]["gains_db"][layers.ISO_BANDS[31].index(1000)] = 2.0
    p["graphic"]["gains_db"][layers.ISO_BANDS[31].index(8000)] = -1.5
    p["user"]["filters"] = [layers.make_filter("LSC", 80, 0.7, 3.0),
                            layers.make_filter("HSC", 9000, 0.7, -2.0)]
    return p


def response_db(filters, freqs):
    return sum(layers.filter_response_db(freqs, f, SR) for f in filters)


# -- engine_filters ------------------------------------------------------------

def test_engine_filters_are_the_eqapo_chain_in_order():
    p = project()
    fl = layers.engine_filters(p)
    assert [(f["type"], f["fc"]) for f in fl] == [
        ("PK", 90.0), ("PK", 2500.0),            # auto, the second one off
        ("PK", 1000.0), ("PK", 8000.0),          # graphic: only the non-zero bands
        ("LSC", 80.0), ("HSC", 9000.0),          # user
    ]
    assert [f["enabled"] for f in fl] == [True, False, True, True, True, True]
    assert fl[2]["q"] == pytest.approx(layers.ISO_Q[31])
    freqs = np.logspace(np.log10(20), np.log10(20000), 300)
    assert np.allclose(response_db(fl, freqs), layers.total_response_db(p, freqs), atol=1e-9)


def test_engine_filters_leave_out_disabled_layers():
    p = project()
    p["graphic"]["enabled"] = False
    p["user"]["enabled"] = False
    assert [f["fc"] for f in layers.engine_filters(p)] == [90.0, 2500.0]


def test_engine_filters_refuse_more_than_the_engine_takes():
    p = project()
    p["user"]["filters"] = [layers.make_filter("PK", 100 + i, 2, 0.5)
                            for i in range(layers.MAX_ENGINE_FILTERS)]
    with pytest.raises(ValueError, match="at most 128"):
        layers.engine_filters(p)


# -- version-2 preset ------------------------------------------------------------

def test_filter_preset_round_trip_and_schema(tmp_path):
    p = project()
    path = tmp_path / "engine.json"
    export.write_filter_preset(str(path), "Room", layers.engine_filters(p),
                               layers.preamp_db(p), description="test")
    data = json.loads(path.read_text())
    jsonschema.validate(data, SCHEMA)
    assert data["version"] == 2
    preset = export.read_preset(str(path))
    assert export.is_filter_preset(preset)
    filters, preamp = export.preset_to_filters(preset)
    assert preamp == pytest.approx(layers.preamp_db(p), abs=0.005)
    freqs = np.logspace(np.log10(20), np.log10(20000), 300)
    # Rounded to 0.01 Hz / 1e-4 Q / 0.01 dB in the file: within 0.01 dB.
    assert np.max(np.abs(response_db(filters, freqs) - layers.total_response_db(p, freqs))) < 0.01
    with pytest.raises(ValueError, match="no band gains"):
        export.preset_to_gains(preset)


def test_band_preset_still_valid_and_read(tmp_path):
    path = tmp_path / "bands.json"
    export.write_preset(str(path), "Bands", [1.0] * 10, -1.0)
    data = json.loads(path.read_text())
    jsonschema.validate(data, SCHEMA)
    preset = export.read_preset(str(path))
    assert not export.is_filter_preset(preset)
    assert export.preset_to_gains(preset) == ([1.0] * 10, -1.0)
    with pytest.raises(ValueError, match="not a filter preset"):
        export.preset_to_filters(preset)


@pytest.mark.parametrize("bad", [
    {"type": "XX", "fc": 100, "q": 1, "gain_db": 1},
    {"type": "LS", "fc": 100, "q": 1, "gain_db": 1},      # a project type: expand it first
    {"type": "PK", "fc": 0, "q": 1, "gain_db": 1},
    {"type": "PK", "fc": 100, "q": 0, "gain_db": 1},
    {"type": "PK", "fc": 100, "q": 1, "gain_db": 40},
])
def test_bad_filters_are_refused_on_write_and_read(tmp_path, bad):
    with pytest.raises(ValueError):
        export.write_filter_preset(str(tmp_path / "w.json"), "x", [bad])
    path = tmp_path / "r.json"
    path.write_text(json.dumps({"version": 2, "name": "x", "preamp_db": 0, "filters": [bad]}))
    with pytest.raises(ValueError):
        export.read_preset(str(path))
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(json.loads(path.read_text()), SCHEMA)


def test_preset_limits(tmp_path):
    many = [layers.make_filter("PK", 1000, 1, 0.1)] * (export.MAX_FILTERS + 1)
    with pytest.raises(ValueError, match="at most 128"):
        export.write_filter_preset(str(tmp_path / "w.json"), "x", many)
    path = tmp_path / "v3.json"
    path.write_text(json.dumps({"version": 3, "name": "x", "preamp_db": 0, "bands": []}))
    with pytest.raises(ValueError, match="Unknown preset version"):
        export.read_preset(str(path))
    # An empty filter list is a flat curve, and valid.
    export.write_filter_preset(str(tmp_path / "flat.json"), "flat", [])
    jsonschema.validate(json.loads((tmp_path / "flat.json").read_text()), SCHEMA)


# -- commands ------------------------------------------------------------------

def test_layers_command_writes_the_engine_preset(tmp_path, capsys):
    proj = tmp_path / "eq.json"
    layers.save_project(project(), str(proj))
    out = tmp_path / "engine.json"
    with pytest.raises(SystemExit) as e:
        cli.main(["layers", "--project", str(proj), "--preset", str(out)])
    assert e.value.code == 0
    data = json.loads(out.read_text())
    jsonschema.validate(data, SCHEMA)
    assert len(data["filters"]) == 6
    assert "Preamp:" not in capsys.readouterr().out   # --preset alone prints no APO config


class FakeDaemon:
    """A one-connection stand-in for eq-daemon: records each command line."""

    def __init__(self, path):
        self.path = path
        self.lines = []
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
                data = conn.recv(65536)
                if not data:
                    break
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    self.lines.append(json.loads(line))
                    conn.sendall(b'{"ok":true}\n')

    def close(self):
        self.thread.join(5)
        self.sock.close()


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX") or socket.AF_UNIX is None,
                    reason="needs Unix domain sockets")
@pytest.mark.parametrize("version", [1, 2])
def test_send_picks_the_command_for_the_preset_version(tmp_path, version):
    sock_path = str(tmp_path / "d.sock")
    try:
        daemon = FakeDaemon(sock_path)
    except OSError as e:   # e.g. Windows without AF_UNIX support in this build
        pytest.skip(f"cannot bind a Unix socket here: {e}")
    preset = tmp_path / "p.json"
    if version == 2:
        export.write_filter_preset(str(preset), "x", layers.engine_filters(project()), -4.0)
    else:
        export.write_preset(str(preset), "x", [2.0] * 10, -2.0)
    try:
        rc = cli.cmd_send(cli_args(preset, sock_path))
    finally:
        daemon.close()
    assert rc == 0
    assert daemon.lines[0] == {"cmd": "set_preamp", "gain_db": -4.0 if version == 2 else -2.0}
    if version == 2:
        assert daemon.lines[1]["cmd"] == "set_filters"
        assert len(daemon.lines[1]["filters"]) == 6
        assert daemon.lines[1]["filters"][1]["enabled"] is False
    else:
        assert daemon.lines[1] == {"cmd": "set_bands", "gains_db": [2.0] * 10}


def cli_args(preset, sock_path):
    import argparse
    return argparse.Namespace(preset=str(preset), socket=sock_path)
