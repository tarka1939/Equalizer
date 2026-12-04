"""curvegen.daemon_ipc and `eq-curvegen send` against the real eq-daemon.

The daemon runs with --no-audio (no device is opened) on an endpoint of the
test's own (--ipc), so a daemon already running on the machine is never
touched. Skipped when no eq-daemon binary is found: set EQ_DAEMON_EXE, or
build it (build.ps1 puts it in dist/bin).
"""
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from curvegen import cli, daemon_ipc, export, layers

ROOT = Path(__file__).resolve().parents[2]


def daemon_exe():
    env = os.environ.get("EQ_DAEMON_EXE")
    if env:
        return Path(env)
    for p in (ROOT / "dist" / "bin" / "eq-daemon.exe", ROOT / "build" / "msvc" / "daemon" / "eq-daemon.exe",
              ROOT / "build" / "daemon" / "eq-daemon"):
        if p.exists():
            return p
    return None


@pytest.fixture
def daemon(tmp_path):
    yield from _daemon(tmp_path)


def _daemon(tmp_path, *extra):
    exe = daemon_exe()
    if exe is None:
        pytest.skip("no eq-daemon binary (set EQ_DAEMON_EXE or build it)")
    if sys.platform == "win32":
        endpoint = r"\\.\pipe\eq-daemon-pytest-" + uuid.uuid4().hex[:8]
    else:
        endpoint = str(tmp_path / "d.sock")
    proc = subprocess.Popen([str(exe), "--no-audio", "--ipc", endpoint, *extra],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        for _ in range(100):
            try:
                daemon_ipc.connect(endpoint).close()
                break
            except daemon_ipc.DaemonUnavailable:
                if proc.poll() is not None:
                    pytest.fail(f"eq-daemon exited: {proc.stdout.read().decode(errors='replace')}")
                time.sleep(0.05)
        else:
            pytest.fail("eq-daemon did not start listening")
        yield endpoint
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()


def run(argv):
    try:
        return cli.main(argv) or 0
    except SystemExit as e:
        return e.code or 0


def test_a_connection_asks_and_gets_replies(daemon):
    with daemon_ipc.connect(daemon) as c:
        state = c.ask({"cmd": "get_state"})
        assert state["running"] is False and "underruns" in state
        assert c.ask({"cmd": "set_preamp", "gain_db": -4.5}) == {"ok": True}
        assert c.ask({"cmd": "get_state"})["preamp_db"] == -4.5
        assert c.ask({"cmd": "bogus"})["ok"] is False


def test_send_applies_a_version_2_preset(daemon, tmp_path):
    p = layers.new_project(48000)
    p["user"]["filters"] = [layers.make_filter("PK", 1000, 2.0, -3.0),
                            layers.make_filter("HSC", 8000, 0.7, 2.0)]
    preset = tmp_path / "p.json"
    export.write_filter_preset(str(preset), "x", layers.engine_filters(p), -2.0)
    assert run(["send", "--preset", str(preset), "--socket", daemon]) == 0
    with daemon_ipc.connect(daemon) as c:
        s = c.ask({"cmd": "get_state"})
    assert s["curve"] == "filters" and len(s["filters"]) == 2 and s["preamp_db"] == -2.0


def test_no_daemon_is_a_clean_error(tmp_path, capsys):
    missing = (r"\\.\pipe\eq-daemon-missing-" + uuid.uuid4().hex[:8] if sys.platform == "win32"
               else str(tmp_path / "none.sock"))
    with pytest.raises(daemon_ipc.DaemonUnavailable):
        daemon_ipc.connect(missing)
    preset = tmp_path / "p.json"
    export.write_preset(str(preset), "x", [0.0] * 10, 0.0)
    assert run(["send", "--preset", str(preset), "--socket", missing]) == 1
    assert "eq-daemon" in capsys.readouterr().out


# -- loopback.py's model of what the daemon applies ---------------------------

def test_loopback_models_a_daemon_preset_fir_and_channels(tmp_path):
    sys.path.insert(0, str(ROOT / "CurveGen" / "tools"))
    import loopback
    import numpy as np
    from curvegen import fir as fir_mod
    p = layers.new_project(48000)
    p["user"]["filters"] = [layers.make_filter("PK", 1000, 2.0, -6.0)]
    p["curve"]["points"] = [[100.0, 0.0], [200.0, 4.0], [400.0, 0.0]]
    preset = tmp_path / "p.json"
    assert run(["layers", "--project", str(_save(p, tmp_path)), "--preset", str(preset)]) == 0
    chans = loopback.parse_engine_preset(str(preset))
    assert chans[0]["fir"][1] == 48000 and len(chans[0]["filters"]) == 1
    g = np.array([200.0, 1000.0, 5000.0])
    got = loopback.expected_db(chans[0], g, 48000) - chans[0]["preamp"]
    taps, _ = chans[0]["fir"]
    assert got[1] == pytest.approx(-6.0 + fir_mod.fir_response_db(np.asarray(taps), g, 48000)[1], abs=1e-6)
    assert got[0] > 3.0                                  # the curve layer's +4 dB at 200 Hz
    with pytest.raises(SystemExit, match="44100"):
        loopback.expected_db(chans[0], g, 44100)          # taps only fit their own rate


def _save(project, tmp_path):
    path = tmp_path / "proj.json"
    layers.save_project(project, str(path))
    return path


def test_send_states_the_firs_rate_and_the_daemon_refuses_another(daemon, tmp_path):
    p = layers.new_project(48000)
    p["curve"]["points"] = [[100.0, 0.0], [200.0, 4.0], [400.0, 0.0]]
    preset = tmp_path / "p.json"
    assert run(["layers", "--project", str(_save(p, tmp_path)), "--preset", str(preset)]) == 0
    with daemon_ipc.connect(daemon) as c:
        assert c.ask({"cmd": "get_state"})["sample_rate"] == 48000   # --no-audio's default
    assert run(["send", "--preset", str(preset), "--socket", daemon]) == 0
    with daemon_ipc.connect(daemon) as c:
        s = c.ask({"cmd": "get_state"})
        assert s["fir_length"] > 0
        assert s["fir"] == {"taps": s["fir_length"], "sample_rate": 48000, "dropped_for_rate": 0}
        # Taps stated for another rate are refused by the daemon itself.
        r = c.ask({"cmd": "set_fir", "taps": [1.0, 0.0], "sample_rate": 44100})
        assert r["ok"] is False and "44100" in r["error"]
        assert c.ask({"cmd": "get_state"})["fir"]["taps"] == s["fir_length"]


def test_a_preset_at_startup_is_installed_as_if_it_had_been_sent(tmp_path):
    # --preset: what "Start eq-daemon at sign-in" starts with (the last curve
    # the GUI applied): filters, channel gains, preamp and FIR, before any
    # client connects.
    preset = tmp_path / "p.json"
    filters = [dict(f, channels=[1]) if i == 1 else f for i, f in enumerate(
        [layers.make_filter("PK", 1000, 2.0, -3.0), layers.make_filter("HSC", 8000, 0.7, 2.0)])]
    export.write_filter_preset(str(preset), "x", filters, -2.5, fir_taps=[0.5, 0.25, 0.0],
                               fir_sample_rate=48000, channel_gains_db=[0.0, -1.5])
    gen = _daemon(tmp_path, "--preset", str(preset), "--log", str(tmp_path / "d.log"))
    endpoint = next(gen)
    try:
        with daemon_ipc.connect(endpoint) as c:
            s = c.ask({"cmd": "get_state"})
    finally:
        gen.close()
    assert s["curve"] == "filters" and s["preamp_db"] == -2.5
    assert [f["type"] for f in s["filters"]] == ["PK", "HSC"]
    assert s["filters"][1]["channels"] == [1] and "channels" not in s["filters"][0]
    assert s["fir"] == {"taps": 3, "sample_rate": 48000, "dropped_for_rate": 0}
    assert "preset" in (tmp_path / "d.log").read_text()


def test_a_bad_preset_at_startup_starts_flat_rather_than_not_at_all(tmp_path):
    # With the Windows default output routed into the daemon, a daemon that
    # refused to start would be silence.
    bad = tmp_path / "bad.json"
    bad.write_text('{"version": 2, "filters": "no"}')
    gen = _daemon(tmp_path, "--preset", str(bad), "--log", str(tmp_path / "d.log"))
    endpoint = next(gen)
    try:
        with daemon_ipc.connect(endpoint) as c:
            s = c.ask({"cmd": "get_state"})
    finally:
        gen.close()
    assert s["fir_length"] == 0 and s["preamp_db"] == 0
    assert "--preset not applied" in (tmp_path / "d.log").read_text()
