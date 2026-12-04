"""
tests/test_loopback_takes.py -- tools/loopback.py must not judge the audio
engine on a recording the rig itself corrupted.

In the eq-win VM the baseline sweep came back with a 27 dB error, failing an
endpoint that had nothing installed: render underruns and soundcard's zero
padding had spliced silence into it, and a VM frozen by its host corrupted
another take without leaving any (LIVE_TEST_PLAN.md F13). These tests drive
the take checks with synthetic recordings, so they need no audio device.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import loopback  # noqa: E402
from sweep import make_sweep  # noqa: E402

SR = 44100


def _recording(latency=2000):
    """What a clean take looks like: pre-roll silence, the sweep, silence."""
    x = make_sweep(20.0, 20000.0, 2.0, SR) * 0.01
    rec = np.zeros((latency + len(x) + SR, 2))
    rec[latency:latency + len(x)] = x[:, None]
    return rec


def test_a_three_decimal_fc_is_refused_not_modelled(tmp_path):
    # Equalizer APO reads "124.426" as 124426 Hz (LIVE_TEST_PLAN.md F20).
    # Modelled at face value, it made a silent endpoint look like an APO fault.
    cfg = tmp_path / "c.txt"
    cfg.write_text("Filter 1: ON PK Fc 124.426 Hz Gain -7.87 dB Q 0.97\n")
    with pytest.raises(SystemExit, match="124426"):
        loopback.parse_eqapo(cfg)
    cfg.write_text("Filter 1: ON PK Fc 124.43 Hz Gain -7.87 dB Q 0.97\n")
    assert loopback.parse_eqapo(cfg)[0]["filters"] == [(124.43, -7.87, 0.97)]


def test_a_clean_take_has_no_defects():
    assert loopback.take_defects(_recording(), SR) == []


def test_discontinuity_flags_alone_do_not_discard_a_take():
    # In the VM, takes flagged 4-17 times came back bit-exact: the flag marks
    # an engine timing glitch, not lost samples.
    assert loopback.take_defects(_recording(), SR, {"discontinuities": 17}) == []


def test_a_capture_stall_discards_the_take():
    why = loopback.take_defects(_recording(), SR, {"longest_wait": 554.8})
    assert why == ["the capture stalled for 554.8 s"]


def test_a_take_that_could_not_be_made_is_discarded():
    why = loopback.take_defects(None, SR, {"error": "no loopback packets for 10 s"})
    assert why == ["no loopback packets for 10 s"]


def test_digital_silence_inside_the_sweep_is_a_gap():
    rec = _recording()
    rec[30000:30441] = 0.0                      # 10 ms of lost samples
    why = loopback.take_defects(rec, SR)
    assert len(why) == 1 and "gaps of digital silence" in why[0]


def test_zero_crossings_are_not_gaps():
    # Isolated zeros happen at every sign change; only a run means lost data.
    rec = _recording()
    rec[30000:30000 + loopback.GAP_SAMPLES - 1] = 0.0
    assert loopback.take_defects(rec, SR) == []


def _with_lsb_floor(rec, seed=0):
    """A real DAC's silence: +-1 LSB of 16 bits in ~8% of samples, else 0.

    What the Realtek loopback recorded around the sweep in L7.1; the old
    absolute 1e-5 threshold took it for the sweep and its zeros for gaps.
    """
    rng = np.random.default_rng(seed)
    floor = np.where(rng.random(rec.shape) < 0.08,
                     rng.choice([-1.0, 1.0], rec.shape) / 32768, 0.0)
    on = np.flatnonzero(np.max(np.abs(rec), axis=1) > 0)
    quiet = np.ones(len(rec), dtype=bool)
    quiet[on[0]:on[-1] + 1] = False             # pre- and post-roll only
    rec = rec.copy()
    rec[quiet] = floor[quiet]
    return rec


def test_an_lsb_noise_floor_around_the_sweep_is_not_a_gap():
    assert loopback.take_defects(_with_lsb_floor(_recording()), SR) == []


def test_a_gap_inside_the_sweep_is_still_found_over_an_lsb_floor():
    rec = _recording()
    rec[30000:30441] = 0.0
    why = loopback.take_defects(_with_lsb_floor(rec), SR)
    assert len(why) == 1 and "gaps of digital silence" in why[0]


def test_a_recording_that_stops_mid_sweep_is_rejected():
    rec = _recording()[: 2000 + SR]             # ends a second into the sweep
    why = loopback.take_defects(rec, SR)
    assert any("ended before the sweep" in w for w in why)


class _Takes:
    """Feeds pick_take a scripted sequence of (recording, info)."""

    def __init__(self, *takes):
        self.takes, self.n = list(takes), 0

    def __call__(self):
        self.n += 1
        return self.takes.pop(0)


def _response(level):
    return lambda rec: np.full((2, 4), level(rec))


def test_two_agreeing_clean_takes_are_needed():
    good = _recording()
    takes = _Takes((good, {}), (good, {"discontinuities": 5}))
    out = loopback.pick_take(takes, _response(lambda r: 0.0), SR, log=lambda s: None)
    assert out is good and takes.n == 2


def test_defective_takes_are_retaken():
    good, bad = _recording(), _recording()
    bad[30000:31000] = 0.0
    takes = _Takes((good, {"longest_wait": 9.0}), (bad, {}), (good, {}), (good, {}))
    lines = []
    out = loopback.pick_take(takes, _response(lambda r: 0.0), SR, log=lines.append)
    assert out is good and takes.n == 4
    assert [line.split(":")[1].split(",")[0].strip() for line in lines] == \
        ["discarded", "discarded", "clean", "clean"]


def test_takes_that_disagree_are_not_used():
    # A corruption the checks miss changes the response; it must not pass as
    # a measurement just because no single take looked broken.
    a, b, c = _recording(), _recording(), _recording()
    level = {id(a): 0.0, id(b): 0.5, id(c): 0.001}
    takes = _Takes((a, {}), (b, {}), (c, {}))
    out = loopback.pick_take(takes, _response(lambda r: level[id(r)]), SR, log=lambda s: None)
    assert out is c and takes.n == 3          # c agrees with a, not b


def test_a_16bit_take_may_differ_by_its_quantisation_noise():
    # L7.2: the Realtek loopback is 16-bit, and its takes came back 0.02-0.07
    # dB apart, noise only; all 8 failed the float path's 0.02 dB bar.
    a, b = _recording(), _recording()
    a16, b16 = (np.round(x * 32768) / 32768 for x in (a, b))
    assert loopback.is_16bit(a16) and not loopback.is_16bit(a)
    level = {id(a): 0.0, id(b): 0.05, id(a16): 0.0, id(b16): 0.05}
    resp = _response(lambda r: level[id(r)])
    t = _Takes((a16, {}), (b16, {}))
    assert loopback.pick_take(t, resp, SR, log=lambda s: None) is b16
    # A float take 0.05 dB apart is still a disagreement.
    t = _Takes((a, {}), (b, {}))
    assert loopback.pick_take(t, resp, SR, max_takes=2, log=lambda s: None) is None


def test_giving_up_returns_none():
    bad = _recording()
    takes = _Takes(*[(bad, {"error": "no loopback packets for 10 s"})] * 3)
    assert loopback.pick_take(takes, _response(lambda r: 0.0), SR, max_takes=3,
                              log=lambda s: None) is None


@pytest.mark.parametrize("takes, expected_n", [(1, 1), (2, 2)])
def test_takes_1_uses_the_first_clean_take(takes, expected_n):
    good = _recording()
    t = _Takes((good, {}), (good, {}))
    assert loopback.pick_take(t, _response(lambda r: 0.0), SR, takes=takes,
                              log=lambda s: None) is good
    assert t.n == expected_n
