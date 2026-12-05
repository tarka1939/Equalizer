"""
What the auto-EQ may do where a single microphone cannot be trusted.

Three changes from the room-acoustics literature (thesis literature review,
3.2), each opt-in:

  * Above the room's transition frequency (`transition_hz`) only broad
    filters (Q <= `above_max_q`) and small boosts (`above_max_boost_db`).
    Toole, Sound Reproduction, 3rd ed., 12.2.3 / 13.2.3: there the room
    curve mixes the loudspeaker with reflections that are not minimum-phase
    and change from seat to seat.
  * Narrow dips left alone in the parametric mode too (`notch_depth_db`),
    as the inverse mode already did. Toole 13.1: boosting a narrow
    interference dip adds a resonance heard everywhere except at the mic.
  * Variable fit smoothing compared with the default 1/3 octave on narrow
    room modes (Toole, Olive, Welti, 4th ed., 14.5.9; mode Q = f*T60/2.2,
    Garrett 13.33).

The judge for the first two is a synthetic room heard at several positions:
one loudspeaker and the same modes everywhere, reflections with different
delays at each position. A fit at one position should improve the others,
not only itself.
"""
import functools
import json

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, lfilter, sosfilt

from curvegen import cli, filters, layers, measurement, parametric
from curvegen.parametric import compute_parametric_correction, filters_response_db

SR = 48000
F = np.geomspace(15.0, 22000.0, 6000)        # ~1/580 octave: finer than any smoothing used


def peq(fc, q, g):
    return filters.biquad_response_db(F, "PK", fc, q, g, SR)


#: The loudspeaker as every position hears it: a room curve's treble tilt,
#: a broad directivity dip, a 45 Hz roll-off.
SPEAKER = (-0.8 * np.clip(np.log2(F / 1000.0), 0, None) + peq(2500, 1.5, -2.0)
           + filters.biquad_response_db(F, "HP", 45, 0.707, 0, SR))
#: Room modes (Fc, Q, dB): Q = f*T60/2.2 at T60 ~ 0.35-0.4 s (Garrett 13.33).
MODES = [(42, 7, 10), (68, 6, 6), (95, 5, -5), (130, 4, 5), (180, 3, 4)]
#: Reflections (delay range, relative amplitude): floor, wall, ceiling.
REFLECTIONS = [(2e-3, 5e-3, 0.45), (5e-3, 9e-3, 0.3), (9e-3, 15e-3, 0.25)]


def positions(seed, n=5):
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        m = sum(peq(fc, q, g * (1 + 0.25 * rng.standard_normal())) for fc, q, g in MODES)
        h = np.ones_like(F, dtype=complex)
        for lo, hi, a in REFLECTIONS:
            h += a * np.exp(-2j * np.pi * F * rng.uniform(lo, hi))
        out.append(SPEAKER + m + 20 * np.log10(np.abs(h)))
    return out


def rms(db, lo, hi, fraction):
    _, s = measurement.smooth_octave(F, db, fraction=fraction)
    x = s[(F >= lo) & (F <= hi)]
    return float(np.sqrt(np.mean((x - x.mean()) ** 2)))


def fit(db, smoothing="3", **kw):
    f, sm = measurement.smooth(F, db, smoothing)
    c = compute_parametric_correction(f, sm, auto_preamp=False, **kw)
    return c, filters_response_db(F, c.fc_hz, c.q, c.gains_db, c.type_list(), SR)


@functools.lru_cache(maxsize=None)
def seat_fit(seed, smoothing, transition_hz=None):
    """The fit at position 0 of room `seed` (cached: a limited fit whose
    filters are pinned at the ceilings runs to its evaluation cap, ~15 s)."""
    return fit(positions(seed)[0], smoothing, transition_hz=transition_hz)


SEEDS = (0, 1)


# ── 1. above the transition frequency ─────────────────────────────────────────

def test_above_the_transition_only_broad_filters_and_small_boosts():
    c, _ = seat_fit(0, "var", 300)
    full = c.fc_hz >= 600                       # past the one-octave fade
    assert np.all(c.q[full] <= parametric.ABOVE_TRANSITION_MAX_Q + 1e-9), list(zip(c.fc_hz, c.q))
    assert np.all(c.gains_db[full] <= parametric.ABOVE_TRANSITION_MAX_BOOST_DB + 1e-9)
    # Within the fade the ceilings move smoothly, never above the full ones.
    lim = parametric._Limits(300, 0.5, 12, 12, 2, 3)
    fade = np.geomspace(300, 600, 9)
    assert np.all(np.diff(lim.max_q(fade)) < 0) and np.all(np.diff(lim.max_boost(fade)) < 0)
    # Below it nothing changes.
    assert lim.max_q(250.0) == 12 and lim.max_boost(250.0) == 12
    # Without the limit the same room gets narrow filters and big boosts there.
    c0, _ = seat_fit(0, "var")
    above = c0.fc_hz >= 600
    assert np.any(c0.q[above] > parametric.ABOVE_TRANSITION_MAX_Q)
    assert np.max(c0.gains_db[above]) > parametric.ABOVE_TRANSITION_MAX_BOOST_DB


def test_the_limit_helps_the_other_seats_above_the_transition():
    """Fitted at position 0, judged at positions 1-4 (1/6 octave, 300 Hz -
    16 kHz): with the limit they end up closer to flat, while position 0
    itself loses little below the transition. At the fine `var` smoothing,
    which resolves the modes (see the smoothing test below) and so also
    shows the fit each position's reflections; at the default 1/3 octave
    most of them are smoothed away and the limit changes little."""
    other_off, other_on, here_off, here_on = [], [], [], []
    for seed in SEEDS:
        pos = positions(seed)
        _, eq_off = seat_fit(seed, "var")
        _, eq_on = seat_fit(seed, "var", 300)
        other_off += [rms(p + eq_off, 300, 16000, 1 / 6) for p in pos[1:]]
        other_on += [rms(p + eq_on, 300, 16000, 1 / 6) for p in pos[1:]]
        here_off.append(rms(pos[0] + eq_off, 40, 300, 1 / 24))
        here_on.append(rms(pos[0] + eq_on, 40, 300, 1 / 24))
    assert np.mean(other_on) < np.mean(other_off) - 0.1, (np.mean(other_on), np.mean(other_off))
    assert np.mean(here_on) <= np.mean(here_off) + 0.25, (np.mean(here_on), np.mean(here_off))


def test_off_the_fit_optimises_q_and_gain_themselves():
    """The default fit (no transition_hz) must stay what it was: the
    optimiser's parameters are Q and gain, clipped to their bounds."""
    off = parametric._Limits(None, 0.5, 12, 12, 2, 3)
    assert not off.on and off.lo == (0.5, -12) and off.hi == (12, 12)
    q, g = off.decode(5000.0, 7.0, 9.0)
    assert q == 7.0 and g == 9.0
    assert [float(x) for x in off.encode(5000.0, 20.0, -15.0)] == [12.0, -12.0]
    # On, the same parameters mean fractions of the ceilings at that Fc.
    on = parametric._Limits(300, 0.5, 12, 12, 2, 3)
    q, g = on.decode(5000.0, 1.0, 1.0)
    assert np.isclose(q, 2.0) and np.isclose(g, 3.0)
    q, g = on.decode(100.0, 1.0, -1.0)
    assert np.isclose(q, 12.0) and np.isclose(g, -12.0)
    a, b = on.encode(5000.0, 1.5, 2.0)
    assert np.allclose(on.decode(5000.0, a, b), (1.5, 2.0))


def test_the_high_shelf_boost_is_capped_above_the_transition():
    # A treble roll-off a shelf would boost by 8 dB.
    db = filters.biquad_response_db(F, "HSC", 4000, 0.707, -8, SR)
    c, _ = fit(db, transition_hz=300)
    for t, g in zip(c.type_list(), c.gains_db):
        if t in ("HSC", "PK"):
            assert g <= parametric.ABOVE_TRANSITION_MAX_BOOST_DB + 1e-9
    c0, _ = fit(db)
    assert max(c0.gains_db) > 6


# ── 2. narrow dips in the parametric mode ─────────────────────────────────────

def test_parametric_can_leave_a_narrow_notch_alone():
    db = peq(2800, 25, -20) + peq(400, 1.0, -8)
    near = np.abs(np.log2(F / 2800)) < 0.1
    c_off, eq_off = fit(db, "24")
    c_on, eq_on = fit(db, "24", notch_depth_db=6)
    assert np.max(eq_off[near]) > 6.0              # the old behaviour: filled
    assert np.max(eq_on[near]) < 2.0
    assert len(c_on.notches) == 1 and c_on.notches[0][0] < 2800 < c_on.notches[0][1]
    assert c_off.notches == []
    # Everything else, the wide 400 Hz dip included, is still corrected
    # (judged on the delivered response, not on any one filter).
    rest = (F > 30) & (F < 16000) & ~((F > 2600) & (F < 3000))
    after = (db + eq_on)[rest]
    assert np.sqrt(np.mean((after - after.mean()) ** 2)) < 0.3


def run(argv):
    try:
        code = cli.main(argv)
    except SystemExit as e:
        code = e.code
    assert code in (0, None), code


def write_ir(tmp_path, room):
    x = np.zeros(32768)
    x[0] = 1.0
    x = sosfilt(butter(8, 45, "highpass", fs=SR, output="sos"), x)
    for t, fc, q, g in room:
        b0, b1, b2, a1, a2 = filters.coeffs(t, fc, q, g, SR)
        x = lfilter([b0, b1, b2], [1.0, a1, a2], x)
    p = tmp_path / "m.wav"
    wavfile.write(str(p), SR, x.astype(np.float32))
    return p


def test_autoeq_parametric_notch_depth_and_transition_on_the_cli(tmp_path, capsys):
    path = write_ir(tmp_path, [("PK", 2800, 25, -20), ("PK", 1500, 8, 6), ("PK", 60, 6, 8)])
    proj = tmp_path / "p.json"
    run(["autoeq", "--ir", str(path), "--project", str(proj), "--fit-smoothing", "24",
         "--notch-depth", "6", "--transition-hz", "300"])
    p = json.loads(proj.read_text())
    s = p["auto"]["settings"]
    assert s["notch_depth"] == 6.0 and s["transition_hz"] == 300.0
    assert len(p["auto"]["notches"]) == 1
    assert "Notch left alone" in capsys.readouterr().out
    for f in p["auto"]["filters"]:
        if f["fc"] >= 600 and f["type"] == "PK":
            assert f["q"] <= 2.0 + 1e-9 and f["gain_db"] <= 3.0 + 1e-9
    # The defaults: no limit, no notch skipping.
    run(["autoeq", "--ir", str(path), "--project", str(proj)])
    p = json.loads(proj.read_text())
    assert p["auto"]["settings"]["transition_hz"] is None
    assert p["auto"]["settings"]["notch_depth"] == 0.0 and "notches" not in p["auto"]


def test_eqapo_takes_the_same_options(tmp_path):
    path = write_ir(tmp_path, [("PK", 1500, 8, 6), ("PK", 60, 6, 8)])
    out = tmp_path / "c.txt"
    run(["eqapo", "--input", str(path), "--ir", "--output", str(out), "--fit-smoothing", "24",
         "--transition-hz", "300", "--above-max-q", "1.5"])
    checked = 0
    for line in out.read_text().splitlines():
        if line.startswith("Filter") and " PK " in line:
            parts = line.split()
            fc, q = float(parts[parts.index("Fc") + 1]), float(parts[parts.index("Q") + 1])
            if fc >= 600:
                assert q <= 1.5 + 0.01, line
                checked += 1
    assert checked                              # the 1.5 kHz peak was corrected up there


# ── 3. fit smoothing and narrow modes ─────────────────────────────────────────

def test_var_smoothing_matches_narrow_modes_that_one_third_octave_cannot():
    """A 42 Hz mode of Q 7 (T60 ~ 0.37 s) smoothed to 1/3 octave looks like a
    Q ~ 2 bump, and a Q ~ 2 filter is what the fit puts on it: the mode's
    top is left and its skirts are cut (Toole, Olive, Welti, 4th ed.,
    14.5.9). `var` (1/48 octave below 100 Hz) sees the mode as it is. The
    default stays 1/3 octave: above the transition `var` also shows the fit
    one seat's reflections (the seats test above), so it is the pairing
    `--fit-smoothing var --transition-hz 300` that is better on both counts
    here, and that is for a live measurement (L3) to confirm first."""
    db = SPEAKER + sum(peq(fc, q, g) for fc, q, g in MODES)
    c3, eq3 = fit(db, "3")
    cv, eqv = fit(db, "var")
    err3 = rms(db + eq3, 30, 250, 1 / 48)
    errv = rms(db + eqv, 30, 250, 1 / 48)
    assert errv < 0.5 * err3, (errv, err3)

    def q_at(c, fc):
        i = int(np.argmin(np.abs(np.log2(c.fc_hz / fc))))
        return float(c.q[i])
    assert q_at(c3, 42) < 4.0 < q_at(cv, 42)
    assert layers.MODE_SMOOTHING["parametric"] == "3"
