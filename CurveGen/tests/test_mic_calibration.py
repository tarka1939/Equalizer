"""
tests/test_mic_calibration.py -- measurement-microphone calibration files.

A calibrated mic is the point of measuring in an anechoic chamber: without it
the curve corrects mic + speaker. The file formats in the wild differ in their
headers and separators, so the parser is tested on each shape, and the CLI
option is tested end to end: a calibration that exactly explains a measured
deviation must leave nothing to correct.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import scipy.io.wavfile as wav
import scipy.signal as sg

from curvegen import measurement
from curvegen.response import _peaking_biquad_coeffs, evaluate_eq_response_db

CURVEGEN_DIR = Path(__file__).resolve().parents[1]

UMIK = '''"Sens Factor =-1.378dB, AGain =18dB, SERNO: 7000000"
20.000\t-1.20\t0.0
100.0\t-0.30\t0.0
1000.0\t0.00\t0.0
10000.0\t1.50\t0.0
20000.0\t-2.00\t0.0
'''

REW = """* Calibration exported by REW
* Freq(Hz), Mag(dB)
20,-1.2
1000,0
20000,-2
"""


def test_umik_style_file_with_quoted_header_and_phase_column(tmp_path):
    f = tmp_path / "umik.txt"
    f.write_text(UMIK, encoding="utf-8")
    hz, db = measurement.load_calibration(str(f))
    assert hz.tolist() == [20.0, 100.0, 1000.0, 10000.0, 20000.0]
    assert db.tolist() == [-1.2, -0.3, 0.0, 1.5, -2.0]


def test_comment_lines_and_commas_and_unsorted_input(tmp_path):
    f = tmp_path / "rew.frd"
    f.write_text(REW + "500;0.25\n", encoding="utf-8")
    hz, db = measurement.load_calibration(str(f))
    assert hz.tolist() == [20.0, 500.0, 1000.0, 20000.0]
    assert db.tolist() == [-1.2, 0.25, 0.0, -2.0]


def test_a_file_without_data_is_refused(tmp_path):
    f = tmp_path / "not_a_cal.txt"
    f.write_text("Preamp: -3 dB\nFilter 1: ON PK Fc 100 Hz Gain 3 dB Q 1\n")
    with pytest.raises(ValueError, match="no calibration data"):
        measurement.load_calibration(str(f))


def test_apply_subtracts_on_a_log_axis_and_holds_the_ends():
    cal = (np.array([100.0, 1000.0, 10000.0]), np.array([0.0, 2.0, 4.0]))
    freqs = np.array([0.0, 10.0, 100.0, np.sqrt(100 * 1000), 1000.0, 20000.0])
    out = measurement.apply_calibration(freqs, np.zeros(len(freqs)), cal)
    assert out[0] == 0.0                         # DC untouched
    assert out[1] == pytest.approx(0.0)          # below range: held at the first value
    assert out[3] == pytest.approx(-1.0)         # log-midpoint of 100..1000 Hz
    assert out[4] == pytest.approx(-2.0)
    assert out[5] == pytest.approx(-4.0)         # above range: held at the last value


def _room_ir(path, room, sr=48000, n=16384):
    ir = np.zeros(n)
    ir[0] = 1.0
    for fc, q, g in room:
        b0, b1, b2, a1, a2 = _peaking_biquad_coeffs(fc, q, g, sr)
        ir = sg.lfilter([b0, b1, b2], [1.0, a1, a2], ir)
    ir = np.concatenate([np.zeros(120), ir])[:n]
    wav.write(str(path), sr, (ir / np.max(np.abs(ir))).astype(np.float32))


def test_eqapo_with_a_calibration_that_explains_the_whole_deviation_corrects_nothing(tmp_path):
    # The "room" is entirely the microphone's fault: a cal file equal to it
    # must leave a flat measurement and therefore ~0 dB on every band.
    room = [(125.0, 1.0, 8.0), (2000.0, 1.0, -6.0)]
    _room_ir(tmp_path / "ir.wav", room)
    hz = np.geomspace(10, 24000, 400)
    fc, q, g = zip(*[(r[0], r[1], r[2]) for r in room])
    dev = evaluate_eq_response_db(hz, fc, g, list(q), sample_rate=48000)
    cal = tmp_path / "mic.txt"
    cal.write_text("".join(f"{f:.3f} {d:.4f}\n" for f, d in zip(hz, dev)))

    def run(*extra):
        out = tmp_path / f"c{len(extra)}.txt"
        r = subprocess.run([sys.executable, "-m", "curvegen.cli", "eqapo", "--input",
                            str(tmp_path / "ir.wav"), "--ir", "--output", str(out), *extra],
                           cwd=CURVEGEN_DIR, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        gains = [float(line.split("Gain")[1].split("dB")[0])
                 for line in out.read_text().splitlines() if line.startswith("Filter")]
        return gains, r.stdout

    uncal, _ = run()
    calibrated, stdout = run("--mic-cal", str(cal))
    assert max(abs(x) for x in uncal) > 5           # the room is really there without the cal
    assert max(abs(x) for x in calibrated) < 0.3    # and fully explained with it
    assert "Microphone calibration applied" in stdout
