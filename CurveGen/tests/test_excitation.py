"""
tests/test_excitation.py -- MLS and two-channel noise (H1) must recover the
same response as the log sweep from a known synthetic system.

The "room" is a delay, a +8 dB Q=4 peak at 120 Hz and a -6 dB Q=2 dip at
3 kHz (RBJ biquads, so the true response is known exactly from
curvegen.response), plus a little measurement noise. No audio device.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest
from scipy.signal import lfilter

from curvegen import excitation
from curvegen.measurement import smooth_octave, spectrum_of_ir
from curvegen.response import _peaking_biquad_coeffs, evaluate_eq_response_db

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from sweep import deconvolve, inverse_filter, make_sweep  # noqa: E402

SR = 44100
DELAY = 1234
ROOM = [(120.0, 4.0, 8.0), (3000.0, 2.0, -6.0)]
CHECK_HZ = np.array([50, 80, 120, 200, 500, 1000, 2000, 3000, 5000, 10000, 15000.0])


def room(x, noise=1e-4, seed=1):
    y = np.concatenate([np.zeros(DELAY), np.asarray(x, float), np.zeros(SR // 2)])
    for fc, q, g in ROOM:
        b0, b1, b2, a1, a2 = _peaking_biquad_coeffs(fc, q, g, SR)
        y = lfilter([b0, b1, b2], [1.0, a1, a2], y)
    return y + noise * np.random.default_rng(seed).standard_normal(y.size)


def truth(hz):
    fc, q, g = zip(*ROOM)
    t = evaluate_eq_response_db(hz, fc, g, q=list(q), sample_rate=SR)
    return t - evaluate_eq_response_db([1000.0], fc, g, q=list(q), sample_rate=SR)[0]


def view(ir):
    f, mag = spectrum_of_ir(ir, SR)
    _, sm = smooth_octave(f, mag, 1 / 24)
    sm = sm - np.interp(1000.0, f, sm)
    return np.interp(CHECK_HZ, f, sm)


def test_mls_is_pm1_and_has_delta_autocorrelation():
    s = excitation.make_mls(10)
    assert s.size == 1023 and set(np.unique(s)) == {-1.0, 1.0}
    ac = np.fft.irfft(np.abs(np.fft.rfft(s)) ** 2, s.size)
    assert ac[0] == pytest.approx(1023)
    assert np.allclose(ac[1:], -1.0)


def test_mls_recovers_the_room():
    seq = excitation.make_mls(16)
    periods = 3
    rec = room(np.tile(seq, periods) * 0.1)
    ir, peak = excitation.mls_ir(rec, seq, periods)
    assert peak == DELAY
    assert np.max(np.abs(view(ir) - truth(CHECK_HZ))) < 0.5


def test_mls_exact_scale_on_a_pure_delay():
    seq = excitation.make_mls(12)
    rec = np.concatenate([np.zeros(10), np.tile(seq, 3) * 0.5])
    L = seq.size
    avg = rec[L:3 * L].reshape(2, L).mean(axis=0)
    c = np.fft.irfft(np.fft.rfft(avg) * np.conj(np.fft.rfft(seq)), L)
    h = (c + c.sum()) / (L + 1)
    assert h[10] == pytest.approx(0.5, abs=1e-9)
    assert np.max(np.abs(np.delete(h, 10))) < 1e-9


def test_mls_needs_two_periods():
    with pytest.raises(ValueError):
        excitation.mls_ir(np.zeros(100), excitation.make_mls(5), 1)


@pytest.mark.parametrize("kind", ["pink", "white"])
def test_h1_recovers_the_room_and_cancels_the_noise_colour(kind):
    x = excitation.make_noise(kind, 10 * SR, SR, seed=3) * 0.3
    res = excitation.h1_ir(x, room(x), SR)
    assert np.max(np.abs(view(res["ir"]) - truth(CHECK_HZ))) < 0.5
    band = (res["freqs"] > 40) & (res["freqs"] < 16000)
    assert np.median(res["coherence"][band]) > 0.99
    # Absolute gain, not normalised: 0 dB far from both filters.
    assert np.interp(600.0, res["freqs"], res["h_db"]) == pytest.approx(
        evaluate_eq_response_db([600.0], *zip(*[(f, g) for f, _, g in ROOM]),
                                q=[q for _, q, _ in ROOM], sample_rate=SR)[0], abs=0.3)


def test_h1_coherence_drops_with_output_noise():
    x = excitation.make_noise("white", 5 * SR, SR, seed=4) * 0.01
    noisy = excitation.h1_ir(x, room(x, noise=0.02), SR)
    assert np.median(noisy["coherence"]) < 0.5


def test_pink_noise_slopes_at_minus_3_db_per_octave():
    x = excitation.make_noise("pink", 20 * SR, SR)
    f, p = __import__("scipy.signal", fromlist=["welch"]).welch(x, SR, nperseg=8192)
    a, b = np.interp([250.0, 4000.0], f, 10 * np.log10(p))
    assert (b - a) / 4 == pytest.approx(-3.0, abs=0.3)
    assert np.max(np.abs(x)) == pytest.approx(1.0)


def test_noise_is_reproducible_and_validated():
    assert np.array_equal(excitation.make_noise("white", 100, SR, 7),
                          excitation.make_noise("white", 100, SR, 7))
    with pytest.raises(ValueError):
        excitation.make_noise("brown", 100, SR)


def test_levels():
    assert excitation.pick_level("sweep") == 1.0
    assert excitation.pick_level("mls") == pytest.approx(0.7071, abs=1e-4)
    assert excitation.pick_level("pink") == 1.0


def test_the_measurement_sweep_is_flat_to_20_khz():
    # The capture sweep's own fade must not read as a roll-off: ending at
    # exactly 20 kHz it made a flat system read -13 dB at 18 kHz and about
    # -60 dB at 20 kHz (the first live run, where MLS and noise were flat).
    import capture
    for sr in (44100, 48000, 96000):
        e = capture.make_excitation("sweep", sr, dur=4.0)
        ir, _ = deconvolve(e["signal"] * 0.3, e["inv"], sr)
        f = np.fft.rfftfreq(len(ir), 1 / sr)
        db = 20 * np.log10(np.abs(np.fft.rfft(ir)) + 1e-12)
        db -= np.interp(1000.0, f, db)
        band = (f > 30) & (f <= 20000)
        assert np.max(np.abs(db[band])) < 0.5, (sr, float(np.min(db[band])))


def test_all_three_methods_agree():
    sw = make_sweep(20.0, 20000.0, 4.0, SR)
    ir_sweep, _ = deconvolve(room(sw * 0.3), inverse_filter(sw, 20.0, 20000.0, 4.0, SR), SR)
    seq = excitation.make_mls(16)
    ir_mls, _ = excitation.mls_ir(room(np.tile(seq, 3) * 0.2), seq, 3)
    x = excitation.make_noise("pink", 10 * SR, SR) * 0.3
    ir_noise = excitation.h1_ir(x, room(x), SR)["ir"]
    cmp = excitation.compare_responses({"sweep": ir_sweep, "mls": ir_mls, "noise": ir_noise}, SR)
    assert cmp["reference"] == "sweep"
    band = (cmp["freqs"] > 40) & (cmp["freqs"] < 16000)
    for name, d in cmp["diff"].items():
        assert np.max(np.abs(d[band])) < 0.5, name
