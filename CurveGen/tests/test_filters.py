"""
test_filters.py -- The eight engine biquads, the project's corner shelves and
steep LP / HP, and Equalizer APO's Filter syntax (curvegen/filters.py).

The biquads are Equalizer APO's (filters/BiQuad.cpp), as DSP::FilterBank's
are; DSP/tests/test_filter_bank.cpp checks the C++ side against the same
shapes (LP / HP -3.0103 dB at Fc, BP 0 dB at Fc, a deep notch, a flat
all-pass). The parser follows Equalizer APO's BiQuadFilterFactory: its type
aliases, default Qs, shelf slopes, corner frequencies, BW Oct and the
three-decimal thousands rule.
"""
import math
import re
import sys
from pathlib import Path

import numpy as np
import pytest

from curvegen import export, filters, layers

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import loopback  # noqa: E402  -- the L2 Equalizer APO parser

SR = 48000
HZ = np.geomspace(10, 20000, 400)


def at(f, hz, sr=SR):
    return float(filters.response_db([hz], f, sr)[0])


# -- The engine biquads --------------------------------------------------------

@pytest.mark.parametrize("sr", [44100, 48000, 96000, 192000])
def test_each_new_type_has_its_shape(sr):
    lp = layers.make_filter("LP", 1000, filters.BUTTERWORTH_Q)
    hp = layers.make_filter("HP", 1000, filters.BUTTERWORTH_Q)
    assert at(lp, 1000, sr) == pytest.approx(-3.0103, abs=1e-3)
    assert at(hp, 1000, sr) == pytest.approx(-3.0103, abs=1e-3)
    assert at(lp, 50, sr) == pytest.approx(0.0, abs=0.01) and at(lp, 8000, sr) < -30
    assert at(hp, 20000, sr) == pytest.approx(0.0, abs=0.05) and at(hp, 125, sr) < -30
    assert at(layers.make_filter("BP", 1000, 2.0), 1000, sr) == pytest.approx(0.0, abs=1e-6)
    assert at(layers.make_filter("NO", 1000, 30.0), 1000, sr) < -40
    ap = filters.response_db(HZ[HZ < sr / 2], layers.make_filter("AP", 1000, 0.7), sr)
    assert np.max(np.abs(ap)) < 1e-9


def test_pass_filters_ignore_the_gain_and_zero_gain_is_not_flat_for_them():
    lp = layers.make_filter("LP", 1000, 0.7071, gain_db=0.0)
    assert at(lp, 8000) < -30            # the old zero-gain shortcut made this 0
    lp6 = dict(lp, gain_db=6.0)
    assert np.allclose(filters.response_db(HZ, lp, SR), filters.response_db(HZ, lp6, SR))
    assert np.all(filters.response_db(HZ, layers.make_filter("PK", 1000, 1, 0.0), SR) == 0)


def test_peaking_and_shelves_are_unchanged():
    # Same RBJ formulas the layers module always used.
    for t in ("PK", "LSC", "HSC"):
        f = layers.make_filter(t, 700, 0.9, 5.0)
        b = filters.coeffs(t, 700, 0.9, 5.0, SR)
        z = np.exp(-1j * 2 * np.pi * HZ / SR)
        h = (b[0] + b[1] * z + b[2] * z * z) / (1 + b[3] * z + b[4] * z * z)
        assert np.allclose(filters.response_db(HZ, f, SR), 20 * np.log10(np.abs(h)))


def test_unknown_engine_type_is_refused():
    with pytest.raises(ValueError):
        filters.coeffs("LS", 100, 1, 1, SR)     # a project type, not a biquad
    with pytest.raises(ValueError):
        filters.coeffs("XX", 100, 1, 1, SR)


# -- Steep LP / HP: Butterworth sections ---------------------------------------

def test_butterworth_qs():
    assert filters.butterworth_qs(2) == pytest.approx([0.70711], abs=1e-5)
    assert filters.butterworth_qs(4) == pytest.approx([0.54120, 1.30656], abs=1e-5)
    assert filters.butterworth_qs(8) == pytest.approx([0.50980, 0.60134, 0.89998, 2.56292],
                                                      abs=1e-5)


@pytest.mark.parametrize("slope", [12, 24, 36, 48])
@pytest.mark.parametrize("ftype", ["LP", "HP"])
def test_steep_pass_filter_is_the_butterworth_magnitude(ftype, slope):
    fc = 200.0
    f = layers.make_filter(ftype, fc, filters.BUTTERWORTH_Q, slope_db=slope)
    assert len(filters.expand(f)) == slope // 12
    n = slope // 6
    hz = np.geomspace(40, 1000, 50)          # well below Nyquist: little warping
    ratio = hz / fc if ftype == "LP" else fc / hz
    ideal = -10 * np.log10(1 + ratio ** (2 * n))
    keep = ideal > -40                       # deep stopband: bilinear warping, ~0.1 dB at -90
    assert np.max(np.abs(filters.response_db(hz, f, SR) - ideal)[keep]) < 0.05
    assert at(f, fc) == pytest.approx(-3.0103, abs=0.01)


def test_steep_pass_filter_ignores_its_q_and_shallow_one_uses_it():
    a = layers.make_filter("HP", 80, 0.5, slope_db=24)
    b = layers.make_filter("HP", 80, 2.0, slope_db=24)
    assert np.allclose(filters.response_db(HZ, a, SR), filters.response_db(HZ, b, SR))
    c = layers.make_filter("HP", 80, 2.0)
    assert at(c, 80) == pytest.approx(20 * math.log10(2.0), abs=0.01)   # |H(fc)| = Q


# -- Corner shelves -------------------------------------------------------------

@pytest.mark.parametrize("ftype", ["LS", "HS"])
@pytest.mark.parametrize("slope", [6, 9, 12])
@pytest.mark.parametrize("gain", [-9.0, 4.0, 12.0])
def test_corner_shelf_has_its_gain_and_moves_to_the_centre(ftype, slope, gain):
    fc = 300.0
    f = layers.make_filter(ftype, fc, 1.0, gain, slope_db=slope)
    (e,) = filters.expand(f)
    assert e["type"] == ftype + "C"
    s = slope / 12
    factor = 10 ** (abs(gain) / 80 / s)
    assert e["fc"] == pytest.approx(fc * factor if ftype == "LS" else fc / factor)
    assert e["q"] == pytest.approx(filters.shelf_q_from_slope(s, gain))
    assert filters.shelf_slope_from_q(e["q"], gain) == pytest.approx(s)
    lo, hi = at(f, 15), at(f, 18000)
    assert (lo, hi) == (pytest.approx(gain, abs=0.05), pytest.approx(0, abs=0.05)) \
        if ftype == "LS" else (pytest.approx(0, abs=0.05), pytest.approx(gain, abs=0.05))
    assert at(f, e["fc"]) == pytest.approx(gain / 2, abs=0.01)   # half the gain at the centre


def test_corner_shelf_past_nyquist_is_refused():
    with pytest.raises(ValueError, match="past Nyquist"):
        layers.make_filter("LS", 15000, 1, 20, slope_db=12)
    layers.make_filter("HS", 15000, 1, 20, slope_db=12)        # moves down: fine


@pytest.mark.parametrize("bad", [
    dict(ftype="LP", slope_db=18), dict(ftype="HP", slope_db=6), dict(ftype="LS", slope_db=13),
    dict(ftype="HS", slope_db=0.0), dict(ftype="PK", slope_db=12), dict(ftype="NO", slope_db=12),
])
def test_bad_slopes_are_refused(bad):
    with pytest.raises(ValueError):
        layers.make_filter(bad["ftype"], 1000, 1.0, 3.0, slope_db=bad["slope_db"])


# -- Equalizer APO's Filter syntax ---------------------------------------------

def parse(spec):
    return filters.parse_eqapo_filter(spec)


def test_type_aliases_and_default_qs():
    assert parse("ON PEQ Fc 100 Hz Gain 3 dB Q 2")["type"] == "PK"
    assert parse("ON Modal Fc 100 Hz Gain 3 dB Q 2")["type"] == "PK"
    assert parse("ON LPQ Fc 100 Hz Q 0.5") == dict(type="LP", fc=100, q=0.5, gain_db=0.0,
                                                   enabled=True)
    assert parse("ON HPQ Fc 100 Hz Q 0.5")["type"] == "HP"
    assert parse("ON LP Fc 100 Hz")["q"] == pytest.approx(1 / math.sqrt(2))
    assert parse("ON BP Fc 100 Hz")["q"] == pytest.approx(1 / math.sqrt(2))
    assert parse("ON NO Fc 100 Hz")["q"] == 30
    assert parse("ON NO Fc 100 Hz Q 0")["q"] == 30            # Q 0 means none
    assert parse("OFF AP Fc 100 Hz Q 1")["enabled"] is False
    assert parse("ON BP Fc 100 Hz Gain 6 dB Q 1")["gain_db"] == 0.0   # gain unused
    for bad in ("ON PK Fc 100 Hz Gain 3 dB", "ON AP Fc 100 Hz", "ON IIR Order 2",
                "ON PK Gain 3 dB Q 1", "ON LSC Fc 100 Hz Q 1", "garbage"):
        with pytest.raises(ValueError):
            parse(bad)


def test_shelf_spellings():
    g = 6.0
    # No Q, no slope: S 0.9 at the centre -- even for LS (not a corner).
    for t in ("LS", "LSC"):
        f = parse(f"ON {t} Fc 200 Hz Gain {g} dB")
        assert (f["type"], f["fc"]) == ("LSC", 200)
        assert f["q"] == pytest.approx(filters.shelf_q_from_slope(0.9, g))
    # "LSC x dB": a slope at the centre.
    f = parse(f"ON LSC 10.8 dB Fc 200 Hz Gain {g} dB")
    assert f["fc"] == 200 and f["q"] == pytest.approx(filters.shelf_q_from_slope(0.9, g))
    # "LS 12dB" / "HS 6dB": slope at the corner.
    f = parse(f"ON LS 12dB Fc 200 Hz Gain {g} dB")
    assert f["fc"] == pytest.approx(200 * 10 ** (g / 80))
    assert f["q"] == pytest.approx(filters.shelf_q_from_slope(1.0, g))
    f = parse(f"ON HS 6dB Fc 2000 Hz Gain {g} dB")
    assert f["fc"] == pytest.approx(2000 / 10 ** (g / 80 / 0.5))
    # LS with a Q: a corner too, its S from that Q.
    f = parse(f"ON LS Fc 200 Hz Gain {g} dB Q 0.7")
    s = filters.shelf_slope_from_q(0.7, g)
    assert f["q"] == 0.7 and f["fc"] == pytest.approx(200 * 10 ** (g / 80 / s))
    # BW is ignored on a shelf: back to the default.
    f = parse(f"ON HSC Fc 5000 Hz Gain {g} dB BW Oct 2")
    assert "bw_oct" not in f and f["q"] == pytest.approx(filters.shelf_q_from_slope(0.9, g))


def test_bandwidth_is_kept_and_resolved_at_the_rate():
    f = parse("ON PK Fc 100 Hz Gain -4 dB BW Oct 1")
    assert f["bw_oct"] == 1.0 and f["q"] == 0.0
    r = filters.resolve_bandwidth(f, SR)
    assert "bw_oct" not in r
    assert r["q"] == pytest.approx(math.sqrt(2), rel=1e-3)     # low Fc: the analog Q
    hi = filters.resolve_bandwidth(dict(f, fc=15000), SR)["q"]
    assert abs(hi - math.sqrt(2)) > 0.05                         # near Nyquist: not


def test_thousands_rule():
    assert filters.eqapo_freq("8.000") == 8000
    assert filters.eqapo_freq("124.426") == 124426
    assert filters.eqapo_freq("124.43") == 124.43
    assert filters.eqapo_freq("1 000") == 1000
    assert filters.eqapo_freq("1.5e3") == 1500
    assert parse("ON PK Fc 8.000 Hz Gain 1 dB Q 1")["fc"] == 8000


# -- A project with every type, both hosts -------------------------------------

def every_type_project():
    p = layers.new_project(SR, 10)
    p["graphic"]["enabled"] = False
    p["user"]["filters"] = [
        layers.make_filter("HP", 25, 0.7071, slope_db=24),
        layers.make_filter("LS", 120, 1, 5.0, slope_db=12),
        layers.make_filter("PK", 1000, 2, -3.0),
        layers.make_filter("NO", 3150, 20),
        layers.make_filter("BP", 2000, 0.3),
        layers.make_filter("AP", 500, 0.7),
        layers.make_filter("HS", 8000, 1, -4.0, slope_db=6),
        layers.make_filter("LP", 18000, 0.7071, slope_db=48),
        layers.make_filter("HSC", 12000, 0.7, 1.5, enabled=False),
    ]
    return p


def test_eqapo_lines_use_equalizer_apos_spellings():
    text = layers.render_eqapo(every_type_project())
    assert re.search(r"^Filter: ON HPQ Fc 25 Hz Q 0\.5412$", text, re.M)
    assert re.search(r"^Filter: ON HPQ Fc 25 Hz Q 1\.3066$", text, re.M)
    assert re.search(r"^# HP 24 dB/oct Butterworth at 25 Hz: 2 sections$", text, re.M)
    assert re.search(r"^Filter: ON LS 12dB Fc 120 Hz Gain 5\.00 dB$", text, re.M)
    assert re.search(r"^Filter: ON HS 6dB Fc 8000 Hz Gain -4\.00 dB$", text, re.M)
    assert re.search(r"^Filter: ON NO Fc 3150 Hz Q 20$", text, re.M)
    assert re.search(r"^Filter: ON BP Fc 2000 Hz Q 0\.3$", text, re.M)
    assert re.search(r"^Filter: ON AP Fc 500 Hz Q 0\.7$", text, re.M)
    assert len(re.findall(r"^Filter: ON LPQ Fc 18000 Hz", text, re.M)) == 4
    assert re.search(r"^Filter: OFF HSC Fc 12000 Hz", text, re.M)
    assert not re.search(r"Fc \d+\.\d{3} Hz", text)


def test_eqapo_config_parses_back_to_the_model(tmp_path):
    p = every_type_project()
    path = tmp_path / "c.txt"
    layers.write_eqapo(p, str(path))
    chan = loopback.parse_eqapo(str(path))[0]
    want = layers.total_response_db(p, HZ, include_preamp=True)
    got = loopback.expected_db(chan, HZ, SR)
    assert np.max(np.abs(got - want)) < 0.01


def test_engine_filters_expand_and_match_the_project(tmp_path):
    p = every_type_project()
    eng = layers.engine_filters(p)
    assert {f["type"] for f in eng} <= set(filters.ENGINE_TYPES)
    assert len(eng) == 2 + 1 + 1 + 1 + 1 + 1 + 1 + 4 + 1
    total = sum(filters.biquad_response_db(HZ, f["type"], f["fc"], f["q"], f["gain_db"], SR)
                for f in eng if f["enabled"])
    assert np.max(np.abs(total - layers.total_response_db(p, HZ))) < 1e-9
    path = tmp_path / "p.json"
    export.write_filter_preset(str(path), "all", eng)
    back, _ = export.preset_to_filters(export.read_preset(str(path)))
    assert [f["type"] for f in back] == [f["type"] for f in eng]


def test_engine_filter_refuses_project_only_fields():
    with pytest.raises(ValueError):
        layers.validate_engine_filter({"type": "LS", "fc": 100, "q": 1, "gain_db": 3})
    with pytest.raises(ValueError):
        layers.validate_engine_filter({"type": "LP", "fc": 100, "q": 1, "gain_db": 0,
                                       "slope_db": 24})
    layers.validate_engine_filter({"type": "NO", "fc": 100, "q": 30, "gain_db": 0})


def test_other_equalizer_apo_spellings_parse_in_a_config(tmp_path):
    path = tmp_path / "c.txt"
    path.write_text("Preamp: -3 dB\n"
                    "Filter 1: ON PEQ Fc 100 Hz Gain -4 dB BW Oct 1\n"
                    "Filter 2: ON LP Fc 15000 Hz\n"
                    "Filter: ON LSC 10.8 dB Fc 80 Hz Gain 3 dB\n", encoding="utf-8")
    chan = loopback.parse_eqapo(str(path))[0]
    assert [f.type for f in chan["filters"]] == ["PK", "LP", "LSC"]
    got = loopback.expected_db(chan, HZ, SR)
    q_bw = filters.q_from_bandwidth(1, 100, SR)
    want = (-3 + filters.biquad_response_db(HZ, "PK", 100, q_bw, -4, SR)
            + filters.biquad_response_db(HZ, "LP", 15000, filters.BUTTERWORTH_Q, 0, SR)
            + filters.biquad_response_db(HZ, "LSC", 80, filters.shelf_q_from_slope(0.9, 3), 3, SR))
    assert np.allclose(got, want)
    path.write_text("Filter: ON PK Fc 124.426 Hz Gain 1 dB Q 1\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="thousands"):
        loopback.parse_eqapo(str(path))


def test_a_long_biquad_chain_has_exactly_the_minimum_phase_of_its_curve():
    """The design decision in ARCHITECTURE.md §6.4: every gain biquad is
    minimum-phase (zeros and poles inside the unit circle), so a chain of 50
    of them has the phase the curve's magnitude implies, the same as a
    minimum-phase FIR with that magnitude. More biquads add no phase error
    over an FIR; only a linear- or mixed-phase FIR would differ."""
    fs, n = 48000.0, 1 << 18
    rng = np.random.default_rng(1)
    w = np.fft.rfftfreq(n, 1 / fs)
    z = np.exp(-2j * np.pi * w / fs)
    h = np.ones(len(w), complex)
    for i in range(50):
        t = ("PK", "LSC", "HSC")[i % 3]
        fc = 10 ** rng.uniform(math.log10(25), math.log10(16000))
        b0, b1, b2, a1, a2 = filters.coeffs(t, fc, rng.uniform(0.7, 10 if t == "PK" else 1.5),
                                            rng.uniform(-12, 12), fs)
        assert np.all(np.abs(np.roots([b0, b1, b2])) < 1) and np.all(np.abs(np.roots([1, a1, a2])) < 1)
        h *= (b0 + b1 * z + b2 * z * z) / (1 + a1 * z + a2 * z * z)
    # The minimum-phase response of |h| alone (real cepstrum, folded).
    cep = np.fft.irfft(np.log(np.abs(h)), n)
    fold = np.zeros(n)
    fold[0], fold[1:n // 2], fold[n // 2] = cep[0], 2 * cep[1:n // 2], cep[n // 2]
    hmin = np.exp(np.fft.rfft(fold))
    band = (w > 20) & (w < 20000)
    assert np.degrees(np.max(np.abs(np.angle(h[band] / hmin[band])))) < 1e-6
