"""
tests/test_loopback_takes.py -- tools/loopback.py must not judge the audio
engine on a recording the rig itself corrupted.

In the eq-win VM, WASAPI loopback dropped capture buffers ("data
discontinuity") and the baseline sweep came back with a 27 dB error, failing
an endpoint that had nothing installed (LIVE_TEST_PLAN.md F13). These tests
drive the take checks with synthetic recordings, so they need no audio device.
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


def test_a_clean_take_has_no_defects():
    assert loopback.take_defects(_recording(), SR) == []


def test_reported_discontinuities_discard_the_take():
    why = loopback.take_defects(_recording(), SR, discontinuities=3)
    assert why and "3 capture discontinuities" in why[0]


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


def test_a_recording_that_stops_mid_sweep_is_rejected():
    rec = _recording()[: 2000 + SR]             # ends a second into the sweep
    why = loopback.take_defects(rec, SR)
    assert any("ended before the sweep" in w for w in why)


class _Takes:
    """Feeds pick_take a scripted sequence of (recording, discontinuities)."""

    def __init__(self, *takes):
        self.takes, self.n = list(takes), 0

    def __call__(self):
        self.n += 1
        return self.takes.pop(0)


def _response(level):
    return lambda rec: np.full((2, 4), level(rec))


def test_two_agreeing_clean_takes_are_needed():
    good = _recording()
    takes = _Takes((good, 0), (good, 0))
    out = loopback.pick_take(takes, _response(lambda r: 0.0), SR, log=lambda s: None)
    assert out is good and takes.n == 2


def test_defective_takes_are_retaken():
    good, bad = _recording(), _recording()
    bad[30000:31000] = 0.0
    takes = _Takes((good, 2), (bad, 0), (good, 0), (good, 0))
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
    takes = _Takes((a, 0), (b, 0), (c, 0))
    out = loopback.pick_take(takes, _response(lambda r: level[id(r)]), SR, log=lambda s: None)
    assert out is c and takes.n == 3          # c agrees with a, not b


def test_giving_up_returns_none():
    bad = _recording()
    takes = _Takes(*[(bad, 1)] * 3)
    assert loopback.pick_take(takes, _response(lambda r: 0.0), SR, max_takes=3,
                              log=lambda s: None) is None


@pytest.mark.parametrize("takes, expected_n", [(1, 1), (2, 2)])
def test_takes_1_uses_the_first_clean_take(takes, expected_n):
    good = _recording()
    t = _Takes((good, 0), (good, 0))
    assert loopback.pick_take(t, _response(lambda r: 0.0), SR, takes=takes,
                              log=lambda s: None) is good
    assert t.n == expected_n
