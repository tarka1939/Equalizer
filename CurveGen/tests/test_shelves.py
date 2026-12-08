"""Auto-EQ shelves and the passband edges (live run 14, F23).

On the artificial room of live run 14 the auto-EQ lost to the 10-band
graphic EQ (L3.4): its correction was faded to 0 at the speaker's 18 kHz
edge, leaving a cliff it chased with a +9.5 / -8.3 dB pair at 15-16 kHz.
The fit now treats each passband edge as "don't care" (flatten.passband_fit)
and may use a low and a high shelf (parametric.fit_shelves) for broad shapes.
These tests rebuild that room on a speaker with steep roll-offs.
"""

import sys
from pathlib import Path

import numpy as np
import pytest
from scipy.io import wavfile
from scipy.signal import butter, lfilter, sosfilt

from curvegen import cli, filters, flatten, measurement, parametric

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import loopback  # noqa: E402

SR = 48000
ROOM = [("PK", 63, 5, 8), ("PK", 110, 4, -9), ("PK", 180, 3, 5), ("PK", 400, 2, -4),
        ("PK", 1800, 1.5, 3), ("PK", 4500, 3, -5), ("HSC", 8000, 0.7, -4)]


def ir(room, n=16384, hp=45.0, lp=19000.0):
    x = np.zeros(n)
    x[0] = 1.0
    if hp:
        x = sosfilt(butter(8, hp, "highpass", fs=SR, output="sos"), x)
    if lp:
        x = sosfilt(butter(12, lp, "lowpass", fs=SR, output="sos"), x)
    for t, fc, q, g in room:
        b0, b1, b2, a1, a2 = filters.coeffs(t, fc, q, g, SR)
        x = lfilter([b0, b1, b2], [1.0, a1, a2], x)
    return x


def response(x, tmp_path, name="m.wav"):
    p = tmp_path / name
    wavfile.write(str(p), SR, x.astype(np.float32))
    f, db, sr = measurement.load_impulse_response(str(p), 0)
    f, db = measurement.smooth_octave(f, db, fraction=1 / 3)
    return f, db


def flatness(f, db, curve, lo=100.0, hi=16000.0):
    g = np.geomspace(lo, hi, 300)
    base = np.interp(np.log10(g), np.log10(np.maximum(f, 1e-6)), db)
    eq = parametric.filters_response_db(g, curve.fc_hz, curve.q, curve.gains_db,
                                        curve.type_list(), SR)
    r = base + eq
    return float(np.sqrt(np.mean((r - r.mean()) ** 2)))


def graphic_flatness(f, db, lo=100.0, hi=16000.0):
    gains, _ = flatten.compute_correction(f, db, sample_rate=SR)
    g = np.geomspace(lo, hi, 300)
    base = np.interp(np.log10(g), np.log10(np.maximum(f, 1e-6)), db)
    from curvegen.response import evaluate_eq_response_db
    r = base + evaluate_eq_response_db(g, flatten.DEFAULT_BAND_HZ, gains, q=1.0, sample_rate=SR)
    return float(np.sqrt(np.mean((r - r.mean()) ** 2)))


def cancelling_pairs(curve, within_oct=0.25, both_db=4.0):
    pk = [(fc, g) for fc, g, t in zip(curve.fc_hz, curve.gains_db, curve.type_list())]
    return [(a, b) for i, a in enumerate(pk) for b in pk[i + 1:]
            if abs(np.log2(a[0] / b[0])) < within_oct and a[1] * b[1] < 0
            and min(abs(a[1]), abs(b[1])) > both_db]


def test_the_live_room_beats_the_graphic_eq_without_a_cancelling_pair(tmp_path):
    f, db = response(ir(ROOM), tmp_path)
    curve = parametric.compute_parametric_correction(f, db, sample_rate=SR)
    assert flatness(f, db, curve) < graphic_flatness(f, db)          # L3.4
    assert not cancelling_pairs(curve), cancelling_pairs(curve)
    assert len(curve) <= parametric.DEFAULT_FILTERS == 20


def test_a_treble_shelf_is_fitted_with_a_shelf(tmp_path):
    f, db = response(ir([("HSC", 3000, 0.7, -6)], hp=None, lp=None), tmp_path)
    curve = parametric.compute_parametric_correction(f, db, sample_rate=SR)
    assert "HSC" in curve.type_list()
    peaks_only = parametric.compute_parametric_correction(f, db, sample_rate=SR, shelves=False)
    assert flatness(f, db, curve) < flatness(f, db, peaks_only)
    assert flatness(f, db, curve) < 0.3


def test_shelves_never_make_it_worse(tmp_path):
    f, db = response(ir(ROOM), tmp_path)
    with_ = parametric.compute_parametric_correction(f, db, sample_rate=SR)
    without = parametric.compute_parametric_correction(f, db, sample_rate=SR, shelves=False)
    assert flatness(f, db, with_) <= flatness(f, db, without) + 0.02


def test_shelves_respect_the_q_and_frequency_ranges(tmp_path):
    f, db = response(ir([("HSC", 3000, 0.7, -6)], hp=None, lp=None), tmp_path)
    c = parametric.compute_parametric_correction(f, db, sample_rate=SR, q_range=(1.0, 3.0))
    assert "HSC" not in c.type_list() and "LSC" not in c.type_list()
    c = parametric.compute_parametric_correction(f, db, sample_rate=SR, freq_range=(60, 2000))
    assert all(60 - 1 <= fc <= 2000 + 1 for fc in c.fc_hz)


def test_the_config_and_the_preset_carry_the_shelf(tmp_path):
    p = tmp_path / "shelf.wav"
    wavfile.write(str(p), SR, ir([("HSC", 3000, 0.7, -6)], hp=None, lp=None).astype(np.float32))
    out, preset = tmp_path / "c.txt", tmp_path / "c.json"
    try:
        cli.main(["eqapo", "--input", str(p), "--ir", "--output", str(out), "--preset", str(preset)])
    except SystemExit as e:
        assert e.code in (0, None)
    text = out.read_text()
    assert " HSC Fc " in text
    chan = loopback.parse_eqapo(str(out))[0]                          # L2 can check it
    assert "HSC" in [getattr(x, "type", "PK") for x in chan["filters"]]
    import json
    assert "HSC" in [x["type"] for x in json.loads(preset.read_text())["filters"]]
    try:
        cli.main(["eqapo", "--input", str(p), "--ir", "--output", str(out), "--no-shelves"])
    except SystemExit as e:
        assert e.code in (0, None)
    assert " HSC " not in out.read_text()
