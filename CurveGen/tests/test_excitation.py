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


# -- clock drift (TEST_RESULTS run 16: an iBasso DC04U into a laptop mic, -70 ppm) --

def _drifted(y, ppm):
    """`y` as a recorder whose clock runs about `ppm` slow against the player
    hears it, and the ppm actually applied: the length is a whole number of
    samples, so the ratio moves in steps of 1/len (4.5 ppm on 5 s here)."""
    from scipy.signal import resample
    n = int(round(y.size * (1 + ppm * 1e-6)))
    return resample(y, n), (n / y.size - 1) * 1e6


@pytest.mark.parametrize("ppm", [255.0, -180.0])
def test_mls_is_smeared_by_clock_drift_and_recovered_after_undrift(ppm):
    seq = excitation.make_mls(16)
    periods = 3
    played = np.tile(seq, periods) * 0.1
    rec, ppm = _drifted(room(played), ppm)
    bad, _ = excitation.mls_ir(rec, seq, periods)
    assert np.max(np.abs(view(bad) - truth(CHECK_HZ))) > 6.0       # the defect: HF collapses
    est = excitation.clock_drift(played, rec, max_lag=seq.size)
    assert est == pytest.approx(ppm, abs=0.5)      # MLS takes 2 ppm off at 0.26 dB
    good, _ = excitation.mls_ir(excitation.undrift(rec, est), seq, periods)
    assert np.max(np.abs(view(good) - truth(CHECK_HZ))) < 0.5


def test_h1_is_recovered_after_undrift():
    x = excitation.make_noise("pink", 10 * SR, SR) * 0.1
    rec, ppm = _drifted(room(x), 255.0)
    est = excitation.clock_drift(x, rec)
    assert est == pytest.approx(ppm, abs=0.2)
    res = excitation.h1_ir(x, excitation.undrift(rec, est), SR)
    assert np.max(np.abs(view(res["ir"]) - truth(CHECK_HZ))) < 0.5


def test_no_drift_reads_zero_and_changes_nothing():
    seq = excitation.make_mls(14)
    played = np.tile(seq, 3) * 0.1
    rec = room(played)
    est = excitation.clock_drift(played, rec, max_lag=seq.size)
    assert abs(est) < 0.2
    assert np.array_equal(excitation.undrift(rec, 0.01), rec)
    assert np.array_equal(excitation.undrift(rec, None), rec)



def test_drift_is_not_guessed_from_silence():
    played = np.tile(excitation.make_mls(14), 3)
    assert excitation.clock_drift(played, 1e-4 * np.random.default_rng(0).standard_normal(played.size + 5000)) is None


def test_mls_drift_is_anchored_in_the_first_period_even_when_it_is_weak():
    """The laptop microphone's processing weakens the start of a take: the
    first period here is 12 dB down. Unbounded, the first window's match (or
    the whole signal's) can land a period late and the last windows fall off
    the recording; bounded by the period, there is one match."""
    seq = excitation.make_mls(14)
    periods = 4
    played = np.tile(seq, periods) * 0.1
    y = room(played)
    y[DELAY: DELAY + seq.size] *= 0.25
    rec, ppm = _drifted(y, -70.0)
    est = excitation.clock_drift(played, rec, max_lag=seq.size)
    assert est == pytest.approx(ppm, abs=0.5)


def test_a_dropped_buffer_is_a_broken_take_not_drift():
    """TEST_RESULTS run 16: 480 samples (one 10 ms buffer) went missing half
    way through an MLS take; the line fit read +1939 ppm and the IR was
    5 dB wrong at 500 Hz. timing() must see the step and refuse a ppm."""
    seq = excitation.make_mls(16)
    played = np.tile(seq, 4) * 0.1
    y = room(played)
    cut = DELAY + 2 * seq.size
    broken = np.concatenate([y[:cut], y[cut + 480:]])
    t = excitation.timing(played, broken, max_lag=seq.size)
    assert t["ppm"] is None and t["jump"] > 100
    assert excitation.clock_drift(played, broken, max_lag=seq.size) is None
    ok = excitation.timing(played, y, max_lag=seq.size)
    assert ok["ppm"] is not None and ok["jump"] < 2


def test_capture_plays_a_jumped_take_again(tmp_path, monkeypatch):
    """capture.measure_take: a recording that jumps (a dropped buffer) is
    played again; the kept take is the clean one and its stats say so. The
    devices are faked: sd.playrec returns the synthetic room, the first time
    with 480 samples missing."""
    pytest.importorskip("sounddevice")
    import capture
    calls = []

    def fake_playrec(play, samplerate, channels, device, dtype, extra_settings, blocking):
        calls.append(1)
        y = room(play[:, 0].astype(float), noise=1e-5)[: play.shape[0]]
        if len(calls) == 1:
            cut = DELAY + 3 * SR
            y = np.concatenate([y[:cut], y[cut + 480:], np.zeros(480)])
        return y[:, None].astype(np.float32)

    monkeypatch.setattr(capture.sd, "playrec", fake_playrec)
    monkeypatch.setattr(capture, "output_channels", lambda dev, n=None: 1)
    _, stats = capture.measure_take(str(tmp_path / "t.wav"), amp=0.1, channel=None,
                                    devices=("out", "in", SR, None), method="mls")
    assert len(calls) == 2
    assert stats["attempts"] == 2
    assert stats["jump_samples"] < 2
    assert stats["drift_ppm"] is not None and abs(stats["drift_ppm"]) < 0.5


def test_capture_plays_a_take_drowned_by_a_loud_event_again(tmp_path, monkeypatch):
    """TEST_RESULTS run 16: Windows notifications went to the daemon's
    source and reached the microphone at +17 dBFS, in the silence before the
    take. A clipped take, or one whose silence is as loud as its signal, is
    played again; the kept one is the clean one."""
    pytest.importorskip("sounddevice")
    import capture
    calls = []

    def fake_playrec(play, samplerate, channels, device, dtype, extra_settings, blocking):
        calls.append(1)
        y = room(play[:, 0].astype(float), noise=1e-5)[: play.shape[0]]
        if len(calls) == 1:
            y[SR // 2: SR] += 7.0 * np.sin(2 * np.pi * 880 * np.arange(SR // 2) / SR)
        return y[:, None].astype(np.float32)

    monkeypatch.setattr(capture.sd, "playrec", fake_playrec)
    monkeypatch.setattr(capture, "output_channels", lambda dev, n=None: 1)
    _, stats = capture.measure_take(str(tmp_path / "t.wav"), amp=0.1, channel=None,
                                    devices=("out", "in", SR, None), method="mls")
    assert len(calls) == 2
    assert stats["attempts"] == 2
    assert not stats["clipped"] and stats["snr_db"] > 20


def test_drift_follows_one_path_when_a_reflection_competes_with_the_direct_sound():
    """TEST_RESULTS run 16 (room5): with the laptop moved, an early
    reflection 16 samples behind the direct sound was as strong as it, the
    windows' peaks flipped between the two paths and a least-squares line
    read -78 to -83 ppm instead of -70. The robust line and the second,
    tracked pass keep to one path."""
    seq = excitation.make_mls(16)
    periods = 4
    played = np.tile(seq, periods) * 0.1
    y = room(played)
    refl = np.zeros_like(y)
    refl[16:] = y[:-16]
    # the reflection's strength wanders between 0.8 and 1.2 of the direct sound,
    # so the stronger peak changes from window to window
    gain = 1.0 + 0.2 * np.sign(np.sin(2 * np.pi * np.arange(y.size) / 9000.0))
    rec, ppm = _drifted(y + gain * refl, -70.0)
    t = excitation.timing(played, rec, max_lag=seq.size)
    assert t["ppm"] == pytest.approx(ppm, abs=0.7), t
    assert t["jump"] < excitation.MAX_JUMP_SAMPLES
