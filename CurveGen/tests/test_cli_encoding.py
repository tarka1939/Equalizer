"""
tests/test_cli_encoding.py -- eq-curvegen must keep working when its stdout
cannot encode Unicode.

On Windows a redirected stdout is encoded in the ANSI code page, cp1252 on an
English install. That covers the GUI's pipe to `eq-curvegen measure`, a file
redirect and a scheduled task. The CLI used to print box-drawing rules (U+2500)
and died there with UnicodeEncodeError, exit 1. The eq-win test VM found it
(LIVE_TEST_PLAN.md F12); every earlier Windows run had a UTF-8 console.

These tests run the real entry point in a child process with PYTHONIOENCODING
forcing cp1252, so they fail the same way on any OS.
"""
from __future__ import annotations

import os
import subprocess
import sys

import numpy as np
import pytest
from scipy.io import wavfile


def _impulse(path):
    x = np.zeros(16384, dtype=np.float32)
    x[0] = 0.5
    wavfile.write(str(path), 48000, x)


def _run(args, cwd):
    env = dict(os.environ, PYTHONIOENCODING="cp1252")
    return subprocess.run(
        [sys.executable, "-c", "from curvegen.cli import main; main()", *args],
        cwd=cwd, env=env, capture_output=True, timeout=300,
    )


@pytest.mark.parametrize("command, out, table", [("measure", "preset.json", "Band (Hz)"),
                                                 ("eqapo", "config.txt", "Fc (Hz)")])
def test_runs_with_a_cp1252_stdout(tmp_path, command, out, table):
    wav = tmp_path / "room.wav"
    _impulse(wav)
    r = _run([command, "--input", str(wav), "--ir", "--output", str(tmp_path / out)], tmp_path)
    assert r.returncode == 0, r.stderr.decode("cp1252", "replace")
    assert (tmp_path / out).exists()
    # The band (graphic) or filter (parametric, eqapo's default) table is
    # there, and readable by a cp1252 consumer.
    text = r.stdout.decode("cp1252")
    assert table in text


def test_a_file_name_cp1252_cannot_encode_is_not_fatal(tmp_path):
    wav = tmp_path / "łazienka.wav"      # "ł" (U+0142) has no cp1252 code
    _impulse(wav)
    r = _run(["eqapo", "--input", str(wav), "--ir", "--output", str(tmp_path / "config.txt")],
             tmp_path)
    assert r.returncode == 0, r.stderr.decode("cp1252", "replace")
    assert b"?azienka.wav" in r.stdout          # replaced, not raised
