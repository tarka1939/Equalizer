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
    exe = daemon_exe()
    if exe is None:
        pytest.skip("no eq-daemon binary (set EQ_DAEMON_EXE or build it)")
    if sys.platform == "win32":
        endpoint = r"\\.\pipe\eq-daemon-pytest-" + uuid.uuid4().hex[:8]
    else:
        endpoint = str(tmp_path / "d.sock")
    proc = subprocess.Popen([str(exe), "--no-audio", "--ipc", endpoint],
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
