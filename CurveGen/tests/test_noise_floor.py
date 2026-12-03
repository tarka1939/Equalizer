"""The silence recorded before a measurement, and what it is for (2026-12-01).

capture.measure_take records SILENCE_S of silence before it plays, compares
its spectrum with the recording's while the test signal played, and writes
the ratio next to the IR (<stem>.snr.json). Where the speaker is not heard
DEFAULT_MIN_SNR_DB above the room, the IR shows noise, not the speaker: a dead
zone the auto-EQ must leave alone, like the sub-45 Hz range of the
2026-11-30 anechoic runs, where the level rule alone was once fooled by the
noise floor rising again at 25 Hz.

Also: every measurement report plots the impulse response.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pytest
from scipy.io import wavfile
from scipy.signal import butter, sosfilt

from curvegen import cli, flatten, layers, measurement

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import livetest  # noqa: E402

SR = 48000


def rumble(n, seed=0, level=3e-3, below=60.0):
    """Room noise that is loud below `below` Hz and quiet above."""
    rng = np.random.default_rng(seed)
    lo = sosfilt(butter(4, below, "lowpass", fs=SR, output="sos"), rng.normal(0, level, n))
    return lo + rng.normal(0, 1e-6, n)


def speaker(x, hp=60.0):
    return sosfilt(butter(4, hp, "highpass", fs=SR, output="sos"), x)


def silence_and_signal(seconds=2.0, sig_level=0.02, seed=0):
    rng = np.random.default_rng(seed + 1)
    n = int(seconds * SR)
    sil = rumble(n, seed)
    sig = speaker(rng.normal(0, sig_level, 3 * n)) + rumble(3 * n, seed + 2)
    return sil, sig


# -- the ratio and the range ---------------------------------------------------

def test_the_snr_is_low_where_the_speaker_does_not_play_over_the_rumble():
    sil, sig = silence_and_signal()
    s = measurement.noise_spectra(sil, sig, SR)
    at = lambda hz: float(np.interp(hz, s["freqs"], s["snr_db"]))  # noqa: E731
    assert at(25) < 3 and at(1000) > 30, (at(25), at(1000))


def test_the_valid_range_starts_where_the_speaker_rises_above_the_noise():
    sil, sig = silence_and_signal()
    s = measurement.noise_spectra(sil, sig, SR)
    lo, hi = measurement.snr_range(s["freqs"], s["snr_db"])
    assert 35 < lo < 80, lo
    assert hi > 15000, hi


def test_a_mid_band_below_the_threshold_means_the_noise_data_is_wrong():
    f = np.geomspace(10, 24000, 500)
    lo, hi = measurement.snr_range(f, np.zeros_like(f))
    assert lo == pytest.approx(10, rel=0.01) and hi == pytest.approx(24000, rel=0.01)


def test_noise_back_above_the_threshold_past_a_dead_zone_does_not_count():
    f = np.geomspace(10, 24000, 800)
    snr = np.where((f > 30) & (f < 50), 0.0, 40.0)     # 10-30 Hz: "fine" again
    lo, _ = measurement.snr_range(f, snr)
    assert lo > 45, lo


def test_the_sidecar_round_trips(tmp_path):
    sil, sig = silence_and_signal()
    ir = tmp_path / "m_take1.wav"
    path = measurement.write_snr(str(ir), measurement.noise_spectra(sil, sig, SR), 2.0)
    assert path == str(tmp_path / "m_take1.snr.json")
    doc = json.loads(Path(path).read_text(encoding="ascii"))
    assert doc["schema"] == "eq-snr/1" and doc["silence_s"] == 2.0
    back = measurement.load_snr(str(ir))
    assert set(back) >= {"freqs", "signal_db", "noise_db", "snr_db"}
    assert measurement.load_snr(str(tmp_path / "other.wav")) is None


def test_too_little_silence_is_refused():
    with pytest.raises(ValueError, match="silence"):
        measurement.noise_spectra(np.zeros(100), np.ones(48000), SR)


# -- the passband honours it ----------------------------------------------------

def flat(f):
    return np.zeros_like(f)


def test_the_passband_never_reaches_past_the_valid_range():
    f = np.geomspace(5, 24000, 2000)
    assert flatten.passband(f, flat(f), valid_hz=(55.0, 15000.0)) == (55.0, 15000.0)
    lo, hi = flatten.passband(f, flat(f))
    assert lo < 10 and hi > 20000


def test_a_valid_range_disjoint_from_the_speaker_is_ignored():
    f = np.geomspace(5, 24000, 2000)
    m = np.where(f < 100, -40.0, 0.0)          # speaker from 100 Hz
    lo, _ = flatten.passband(f, m, valid_hz=(10.0, 60.0))
    assert lo > 90, lo


def test_rolloff_off_still_honours_the_noise():
    f = np.geomspace(5, 24000, 2000)
    assert flatten.passband(f, flat(f), rolloff_db=None, valid_hz=(40.0, 18000.0)) == (40.0, 18000.0)


# -- end to end: an IR with a sidecar -------------------------------------------

def bass_dip_ir(path):
    """A speaker flat to 20 Hz but 'measured' -12 dB below 50 Hz -- noise
    the level rule cannot tell from a dip (it is within ROLLOFF_DB)."""
    from scipy.signal import lfilter
    from curvegen.filters import coeffs
    x = np.zeros(32768)
    x[0] = 1.0
    b0, b1, b2, a1, a2 = coeffs("LSC", 50.0, 0.707, -9.0, SR)
    x = lfilter([b0, b1, b2], [1.0, a1, a2], x)
    wavfile.write(str(path), SR, x.astype(np.float32))
    return path


def sidecar(ir_path, lo_hz):
    f = np.geomspace(10, 24000, 600)
    snr = np.where(f < lo_hz, 0.0, 40.0)
    measurement.write_snr(str(ir_path), {"freqs": f, "signal_db": snr, "noise_db": 0 * f,
                                         "snr_db": snr}, 2.0)


def run(argv):
    try:
        code = cli.main(argv)
    except SystemExit as e:
        code = e.code
    assert code in (0, None), code


def low_boost(project, below=40.0):
    pts = np.array(layers.fir_points(project))
    sel = pts[pts[:, 0] < below]
    return float(np.max(sel[:, 1])) if sel.size else 0.0


def test_the_inverse_leaves_what_was_below_the_noise_alone(tmp_path):
    ir = bass_dip_ir(tmp_path / "m.wav")
    proj = tmp_path / "p.json"
    run(["autoeq", "--ir", str(ir), "--project", str(proj), "--mode", "inverse",
         "--min-snr", "0"])
    without = layers.load_project(str(proj))
    assert low_boost(without) > 3.0, "the fixture no longer asks for a bass boost"
    sidecar(ir, 60.0)
    proj.unlink()
    run(["autoeq", "--ir", str(ir), "--project", str(proj), "--mode", "inverse"])
    p = layers.load_project(str(proj))
    assert p["measurement"]["valid_hz"][0] == pytest.approx(60, rel=0.1)
    assert p["auto"]["settings"]["valid_hz"] == p["measurement"]["valid_hz"]
    assert low_boost(p) < 0.5, low_boost(p)
    rep = layers.plot_report(p)
    assert any("Signal-to-noise" in pl["title"] for pl in rep["plots"])


@pytest.mark.parametrize("mode", ["parametric", "graphic"])
def test_the_eqapo_fits_honour_it_too(tmp_path, mode):
    import loopback

    def bass_boost(out, extra):
        run(["eqapo", "--input", str(ir), "--ir", "--output", str(out), "--mode", mode] + extra)
        chan = loopback.parse_eqapo(str(out))[0]
        at = np.array([25.0, 30.0, 35.0])
        return float(np.max(loopback.expected_db(chan, at, SR) - chan["preamp"]))

    ir = bass_dip_ir(tmp_path / "m.wav")
    sidecar(ir, 60.0)
    ignored = bass_boost(tmp_path / "a.txt", ["--min-snr", "0"])
    honoured = bass_boost(tmp_path / "b.txt", [])
    assert ignored > 4.0, f"the fixture no longer asks for a bass boost ({ignored:.1f} dB)"
    assert honoured < ignored / 2, (honoured, ignored)


# -- the capture report ---------------------------------------------------------

def test_every_measurement_report_plots_the_impulse_response(tmp_path):
    ir = bass_dip_ir(tmp_path / "m.wav")
    rep = livetest.analyze_irs([str(ir)])
    titles = [p["title"] for p in rep["plots"]]
    imp = next(p for p in rep["plots"] if p["title"].startswith("Impulse response ("))
    etc = next(p for p in rep["plots"] if "energy-time" in p["title"])
    assert not imp["log_x"] and not etc["log_x"], titles
    x = np.asarray(imp["series"][0]["x"])
    y = np.asarray(imp["series"][0]["y"])
    assert x[np.argmax(np.abs(y))] == pytest.approx(0.0, abs=0.05)
    assert np.max(np.abs(y)) == pytest.approx(1.0)
    assert np.max(etc["series"][0]["y"]) == pytest.approx(0.0, abs=0.01)
