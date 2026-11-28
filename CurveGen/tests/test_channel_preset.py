"""
tests/test_channel_preset.py -- a per-speaker correction on this project's
own engine: `eqapo --channels / --channel-input ... --preset` writes a
version-2 preset whose filters carry "channels" and whose level trims are
"channel_gains_db", and `send` passes both with set_filters.

The point checked is the same as test_cli_channels.py's for the Equalizer APO
config: the right filter on the right speaker. Here the preset is compared,
channel by channel, with the config Equalizer APO would run, read back with
the L2 parser (tools/loopback.parse_eqapo). The engine side (channel masks and
gains in DSP::FilterBank, set_filters' "channels" / "channel_gains_db") is
tested in C++.
"""
from __future__ import annotations

import json
import socket
import sys
from pathlib import Path

import jsonschema
import numpy as np
import pytest

from curvegen import channels, cli, export
from curvegen.filters import biquad_response_db

from test_cli_channels import LEFT_DEFECT, RIGHT_DEFECT, _run, rooms  # noqa: F401 -- fixture
from test_engine_preset import FakeDaemon, cli_args

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import loopback  # noqa: E402  -- the L2 Equalizer APO parser

SR = 48000
SCHEMA = json.loads((Path(__file__).resolve().parents[2] / "shared" / "preset_schema.json")
                    .read_text(encoding="utf-8"))
FREQS = np.logspace(np.log10(20), np.log10(20000), 400)


def preset_channel_db(preset, ch):
    """What the engine does to channel `ch`: shared preamp, the filters whose
    "channels" include it (or have none), then its channel gain."""
    total = np.full_like(FREQS, float(preset["preamp_db"]))
    for f in preset["filters"]:
        if f.get("enabled", True) and ch in f.get("channels", [ch]):
            total += biquad_response_db(FREQS, f["type"], f["fc"], f["q"], f["gain_db"], SR)
    gains = preset.get("channel_gains_db", [])
    return total + (gains[ch] if ch < len(gains) else 0.0)


def test_channel_input_preset_is_the_config_per_channel(rooms, tmp_path, monkeypatch):
    # R named first on purpose: the stream position comes from the label.
    cfg, pre = tmp_path / "room.txt", tmp_path / "room.json"
    assert _run(["eqapo", "--channel-input", f"R={rooms['R']}",
                 "--channel-input", f"L={rooms['L']}", "--ir", "--match-channels",
                 "--output", str(cfg), "--preset", str(pre)], monkeypatch) == 0
    data = json.loads(pre.read_text(encoding="utf-8"))
    jsonschema.validate(data, SCHEMA)
    assert {tuple(f["channels"]) for f in data["filters"]} == {(0,), (1,)}
    # The right speaker is 2 dB hotter: its trim is channel 1's gain.
    assert len(data["channel_gains_db"]) == 2
    assert data["channel_gains_db"][0] == 0.0
    assert -3.5 < data["channel_gains_db"][1] < -1.5

    eqapo = loopback.parse_eqapo(str(cfg), 2)
    for ch in (0, 1):
        want = loopback.expected_db(eqapo[ch], FREQS, SR)
        assert np.max(np.abs(preset_channel_db(data, ch) - want)) < 0.02

    # Each speaker's own defect is corrected on that speaker only.
    def at(ch, hz):
        return float(np.interp(np.log10(hz), np.log10(FREQS), preset_channel_db(data, ch)))
    assert at(0, LEFT_DEFECT[0]) < at(1, LEFT_DEFECT[0]) - 4
    assert at(1, RIGHT_DEFECT[0]) > at(0, RIGHT_DEFECT[0]) + 4


def test_stereo_input_preset_and_no_trim_without_match(rooms, tmp_path, monkeypatch):
    cfg, pre = tmp_path / "room.txt", tmp_path / "room.json"
    assert _run(["eqapo", "--input", str(rooms["stereo"]), "--ir", "--channels", "L,R",
                 "--output", str(cfg), "--preset", str(pre)], monkeypatch) == 0
    data = export.read_preset(str(pre))
    assert "channel_gains_db" not in data
    eqapo = loopback.parse_eqapo(str(cfg), 2)
    for ch in (0, 1):
        assert np.max(np.abs(preset_channel_db(data, ch)
                             - loopback.expected_db(eqapo[ch], FREQS, SR))) < 0.02


@pytest.mark.parametrize("mode", ["parametric", "graphic"])
def test_single_channel_preset_has_no_scoping(rooms, tmp_path, monkeypatch, mode):
    cfg, pre = tmp_path / "room.txt", tmp_path / "room.json"
    assert _run(["eqapo", "--input", str(rooms["L"]), "--ir", "--mode", mode,
                 "--output", str(cfg), "--preset", str(pre)], monkeypatch) == 0
    data = export.read_preset(str(pre))
    assert data["filters"] and all("channels" not in f for f in data["filters"])
    want = loopback.expected_db(loopback.parse_eqapo(str(cfg), 1)[0], FREQS, SR)
    assert np.max(np.abs(preset_channel_db(data, 0) - want)) < 0.02


def test_stream_index_follows_the_label():
    assert channels.stream_index("L", 2) == 0
    assert channels.stream_index("R", 2) == 1
    assert channels.stream_index("R", 1) == 1          # a lone R measured on its own
    assert channels.stream_index("SR", 8) == 7
    assert channels.stream_index("3", 2) == 2
    with pytest.raises(ValueError):
        channels.stream_index("X", 2)


@pytest.mark.parametrize("bad", [
    {"channels": []}, {"channels": [32]}, {"channels": [-1]}, {"channels": [0.5]},
    {"channels": [True]}, {"channels": "L"},
])
def test_bad_channels_are_refused_on_write_and_read(tmp_path, bad):
    f = {"type": "PK", "fc": 1000, "q": 1, "gain_db": 3, **bad}
    with pytest.raises(ValueError, match="channels"):
        export.write_filter_preset(str(tmp_path / "w.json"), "x", [f])
    path = tmp_path / "r.json"
    path.write_text(json.dumps({"version": 2, "name": "x", "preamp_db": 0, "filters": [f]}))
    with pytest.raises(ValueError, match="channels"):
        export.read_preset(str(path))


@pytest.mark.parametrize("gains", [[61.0], [0.0] * 9, [float("nan")]])
def test_bad_channel_gains_are_refused(tmp_path, gains):
    with pytest.raises(ValueError, match="channel_gains_db"):
        export.write_filter_preset(str(tmp_path / "w.json"), "x", [], channel_gains_db=gains)
    path = tmp_path / "r.json"
    path.write_text(json.dumps({"version": 2, "name": "x", "preamp_db": 0, "filters": [],
                                "channel_gains_db": gains}))
    with pytest.raises(ValueError, match="channel_gains_db"):
        export.read_preset(str(path))


def test_all_zero_gains_are_left_out(tmp_path):
    path = tmp_path / "p.json"
    export.write_filter_preset(str(path), "x", [], channel_gains_db=[0.0, 0.001])
    assert "channel_gains_db" not in json.loads(path.read_text())


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX") or socket.AF_UNIX is None,
                    reason="needs Unix domain sockets")
def test_send_passes_channels_and_channel_gains(tmp_path):
    sock_path = str(tmp_path / "d.sock")
    try:
        daemon = FakeDaemon(sock_path)
    except OSError as e:
        pytest.skip(f"cannot bind a Unix socket here: {e}")
    preset = tmp_path / "p.json"
    export.write_filter_preset(
        str(preset), "x",
        [{"type": "PK", "fc": 70, "q": 5, "gain_db": -9, "channels": [0]},
         {"type": "HSC", "fc": 8000, "q": 0.7, "gain_db": -2}],
        -3.0, channel_gains_db=[0.0, -2.0])
    try:
        rc = cli.cmd_send(cli_args(preset, sock_path))
    finally:
        daemon.close()
    assert rc == 0
    cmd = daemon.lines[1]
    assert cmd["cmd"] == "set_filters"
    assert cmd["filters"][0]["channels"] == [0]
    assert "channels" not in cmd["filters"][1]
    assert cmd["channel_gains_db"] == [0.0, -2.0]
