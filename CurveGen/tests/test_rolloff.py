"""The speaker's own roll-off is not a dip to fill.

A live run (2026-11-30, MAYA44 USB) measured a speaker that plays nothing
useful below ~45 Hz or above ~17 kHz (-33 dB at 20 Hz, -60 dB at 20 kHz). The
parametric solver stacked +12 dB bells at 20-32 Hz and 19-20 kHz to "correct"
it, and the auto-preamp came out at -56 dB: the speaker was muted. These tests
rebuild that speaker: an 8th-order high-pass at 40 Hz, a 12th-order low-pass
at 18 kHz, and one room mode the correction should still fix.
"""

import numpy as np
import pytest
from scipy.io import wavfile
from scipy.signal import butter, sosfilt

from curvegen import cli, flatten, measurement, parametric
from curvegen.response import evaluate_eq_response_db

SR = 48000
MODE_HZ, MODE_DB = 120.0, 8.0


def speaker_ir(n=16384):
    x = np.zeros(n)
    x[0] = 1.0
    x = sosfilt(butter(8, 40.0, "highpass", fs=SR, output="sos"), x)
    x = sosfilt(butter(12, 18000.0, "lowpass", fs=SR, output="sos"), x)
    # The room mode: a peaking biquad (RBJ), +8 dB at 120 Hz, Q 4.
    a = 10 ** (MODE_DB / 40)
    w = 2 * np.pi * MODE_HZ / SR
    al = np.sin(w) / (2 * 4.0)
    b = np.array([1 + al * a, -2 * np.cos(w), 1 - al * a])
    d = np.array([1 + al / a, -2 * np.cos(w), 1 - al / a])
    from scipy.signal import lfilter
    return lfilter(b / d[0], d / d[0], x)


@pytest.fixture
def ir_wav(tmp_path):
    p = tmp_path / "speaker.wav"
    wavfile.write(str(p), SR, speaker_ir().astype(np.float32))
    return p


def response(path):
    f, db, sr = measurement.load_impulse_response(str(path), 0)
    return measurement.smooth_octave(f, db, fraction=1 / 3) + (sr,)


def test_the_passband_is_where_the_speaker_plays(ir_wav):
    f, db, _ = response(ir_wav)
    lo, hi = flatten.passband(f, db)
    assert 30 < lo < 45
    assert 17000 < hi < 19500


def test_a_rolled_off_speaker_is_not_boosted_into_silence(ir_wav):
    f, db, sr = response(ir_wav)
    pc = parametric.compute_parametric_correction(f, db, sample_rate=sr)
    lo, hi = flatten.passband(f, db)
    assert pc.preamp_db > -12.5, f"preamp {pc.preamp_db:.1f} dB"
    for fc, g in zip(pc.fc_hz, pc.gains_db):
        assert lo <= fc <= hi or g <= 0, f"a {g:+.1f} dB boost at {fc:.0f} Hz, outside the speaker"
    # ... and the room mode inside it is still corrected.
    eq = evaluate_eq_response_db(np.array([MODE_HZ]), pc.fc_hz, pc.gains_db, q=list(pc.q),
                                 sample_rate=sr)
    assert eq[0] < -MODE_DB + 2


def test_the_graphic_solver_leaves_the_roll_off_alone_too(ir_wav):
    f, db, sr = response(ir_wav)
    gains, preamp = flatten.compute_correction(f, db, sample_rate=sr)
    assert preamp > -12.5
    assert gains[-1] < 3.0          # the 16 kHz band: the speaker is flat there


def test_the_old_behaviour_is_what_failed(ir_wav):
    # Without the roll-off rule and the boost cap, the same speaker needs a
    # far deeper preamp: the failure these tests exist for.
    f, db, sr = response(ir_wav)
    want = flatten._target_curve(f[f >= 20], f, db, False, 0.5, rolloff_db=None)
    assert want.max() > 30


def test_eqapo_cli_writes_a_usable_preamp(ir_wav, tmp_path):
    out = tmp_path / "c.txt"
    try:
        code = cli.main(["eqapo", "--input", str(ir_wav), "--ir", "--output", str(out)])
    except SystemExit as e:
        code = e.code
    assert code in (0, None)
    pre = [float(l.split()[1]) for l in out.read_text().splitlines() if l.startswith("Preamp:")]
    assert pre and pre[0] > -12.5
