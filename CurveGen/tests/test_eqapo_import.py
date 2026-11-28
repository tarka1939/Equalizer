"""
tests/test_eqapo_import.py -- `eq-curvegen import`: an Equalizer APO config
or a Room EQ Wizard filter export read into an EQ project.

What is checked is the response, not the text: a project imported from a
config must model what Equalizer APO would apply with that config. The
reference for that is the L2 parser (tools/loopback.parse_eqapo +
expected_db), which reads the same files by Equalizer APO's rules and is what
the live loopback check judges the real Equalizer APO against.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

from curvegen import cli, eqapo_import, fir, layers

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import loopback  # noqa: E402  -- the L2 Equalizer APO parser

SR = 48000
FREQS = np.logspace(np.log10(15.0), np.log10(20000.0), 600)


def _run(argv, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["eq-curvegen"] + argv)
    try:
        cli.main()
    except SystemExit as e:
        return e.code if e.code is not None else 0
    return 0


def _write(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.write_bytes(text.encode(encoding))
    return path


def _imported(path, **kw):
    p = layers.new_project(SR)
    eqapo_import.import_into(p, str(path), **kw)
    return p


def _rich_project():
    """Every layer in use and every project filter type, an OFF filter included."""
    p = layers.new_project(SR, 15)
    p["auto"]["filters"] = [layers.make_filter("PK", 63.0, 4.0, -6.5),
                            layers.make_filter("PK", 180.0, 2.5, 3.0, enabled=False)]
    p["graphic"]["gains_db"][3] = 2.5
    p["graphic"]["gains_db"][10] = -3.0
    p["user"]["filters"] = [
        layers.make_filter("HP", 25.0, gain_db=0.0, slope_db=24.0),
        layers.make_filter("LS", 120.0, gain_db=4.0, slope_db=12.0),
        layers.make_filter("LSC", 300.0, 0.8, -2.0),
        layers.make_filter("NO", 1500.0, 8.0),
        layers.make_filter("BP", 2200.0, 1.5),
        layers.make_filter("AP", 3100.0, 0.9),
        layers.make_filter("HS", 6000.0, gain_db=-3.0, slope_db=6.0),
        layers.make_filter("HSC", 9000.0, 0.7, 1.5),
        layers.make_filter("LP", 18000.0, gain_db=0.0, slope_db=48.0),
    ]
    p["curve"]["points"] = [[30.0, 1.0], [200.0, -1.5], [4000.0, 2.0], [16000.0, -2.5]]
    return layers.validate(p)


def test_round_trip_of_a_rendered_project_keeps_the_response(tmp_path):
    src = _rich_project()
    cfg = _write(tmp_path / "config.txt", layers.render_eqapo(src))
    got = _imported(cfg, use_preamp=True)
    a = layers.total_response_db(src, FREQS, include_preamp=True)
    b = layers.total_response_db(got, FREQS, include_preamp=True)
    # The config holds Fc and the preamp to two decimals and Q to four, so
    # the source and the import differ by that rounding only ...
    assert np.max(np.abs(a - b)) < 0.01
    # ... and the import is exactly what Equalizer APO would apply with it.
    want = loopback.expected_db(loopback.parse_eqapo(str(cfg), 2)[0], FREQS, SR)
    assert np.max(np.abs(b - want)) < 1e-6
    # The disabled auto filter comes in, off, rather than vanishing.
    assert [f["enabled"] for f in got["user"]["filters"]].count(False) == 1
    assert got["curve"]["points"] == src["curve"]["points"]


REW_EXPORT = """Filter Settings file

Room EQ V5.31.3
Dated: 28-Nov-2026 21:04:11

Notes:Lounge, mic at the sofa: Zürich

Equaliser: Generic
Average 1
Filter  1: ON  PK       Fc   49.80 Hz  Gain  -7.10 dB  Q  6.170
Filter  2: ON  Modal    Fc   87.50 Hz  Gain  -4.00 dB  Q  9.000  T60 target  300 ms
Filter  3: ON  LS 6dB   Fc    120 Hz  Gain   3.00 dB
Filter  4: OFF PK       Fc   2450 Hz  Gain   2.50 dB  Q  3.000
Filter  5: ON  PK       Fc   8.000 Hz  Gain  -1.50 dB  BW Oct 0.50
Filter  6: ON  None
Filter  7: ON  None
"""


def test_rew_filter_export_imports_by_equalizer_apos_rules(tmp_path):
    rew = _write(tmp_path / "rew.txt", REW_EXPORT, "cp1252")   # REW on Windows: ANSI code page
    got = _imported(rew)
    fl = got["user"]["filters"]
    assert [f["type"] for f in fl] == ["PK", "PK", "LSC", "PK", "PK"]
    assert fl[0]["fc"] == pytest.approx(49.8) and fl[0]["q"] == pytest.approx(6.17)
    assert fl[1]["gain_db"] == -4.0                          # Modal is a peaking filter
    assert fl[3]["enabled"] is False
    assert fl[4]["fc"] == pytest.approx(8000.0)              # "8.000" is REW's 8 kHz
    # The same filters through the L2 parser (without REW's header lines).
    # (loopback refuses "Fc 8.000 Hz" outright, as a CurveGen-written mistake.)
    body = "\n".join(ln.replace("8.000 Hz", "8000 Hz") for ln in REW_EXPORT.splitlines()
                     if ln.startswith("Filter") and "None" not in ln and "Settings" not in ln)
    plain = _write(tmp_path / "plain.txt", body + "\n")
    want = loopback.expected_db(loopback.parse_eqapo(str(plain), 2)[0], FREQS, SR)
    assert np.max(np.abs(layers.total_response_db(got, FREQS) - want)) < 1e-6


STEREO = """Preamp: -4 dB
Filter: ON LSC Fc 105 Hz Gain 3 dB Q 0.7
Channel: L
Preamp: -1.5 dB
Filter: ON PK Fc 70 Hz Gain -9 dB Q 5
Channel: R
Filter: ON PK Fc 3000 Hz Gain 6 dB Q 2
GraphicEQ: 100 0; 1000 -2; 10000 1
Channel: all
"""


def test_a_config_that_differs_by_channel_needs_a_channel(tmp_path):
    cfg = _write(tmp_path / "stereo.txt", STEREO)
    with pytest.raises(ValueError, match="treats channels differently"):
        _imported(cfg)
    eq = loopback.parse_eqapo(str(cfg), 2)
    for ch, label in ((0, "L"), (1, "R"), (1, "2")):
        got = _imported(cfg, channel=label, use_preamp=True)
        want = loopback.expected_db(eq[ch], FREQS, SR)
        assert np.max(np.abs(layers.total_response_db(got, FREQS, include_preamp=True) - want)) < 1e-6
    assert _imported(cfg, channel="L", use_preamp=True)["preamp_db"] == -5.5


def test_channel_all_and_both_stereo_channels_are_one_curve(tmp_path):
    cfg = _write(tmp_path / "c.txt", "Channel: L R\nFilter: ON PK Fc 1000 Hz Gain 3 dB Q 1\n")
    assert len(_imported(cfg)["user"]["filters"]) == 1
    with pytest.raises(ValueError, match="differently"):
        _imported(cfg, stream_channels=6)                    # C would get nothing


def test_graphiceq_lines_add_up_exactly(tmp_path):
    a = [[20.0, 2.0], [300.0, -3.0], [5000.0, 1.0]]
    b = [[50.0, -1.0], [800.0, 4.0], [12000.0, -2.0], [18000.0, 0.5]]
    line = lambda pts: "GraphicEQ: " + "; ".join(f"{h:g} {d:g}" for h, d in pts)
    cfg = _write(tmp_path / "g.txt", line(a) + "\n" + line(b) + "\n")
    got = _imported(cfg)
    want = fir.curve_db(a, FREQS) + fir.curve_db(b, FREQS)
    assert np.max(np.abs(layers.total_response_db(got, FREQS) - want)) < 1e-9
    assert got["curve"]["name"] == "g"


def test_include_is_followed_relative_to_the_including_file(tmp_path):
    sub = tmp_path / "rew"
    sub.mkdir()
    _write(sub / "filters.txt", REW_EXPORT)
    cfg = _write(tmp_path / "config.txt",
                 "Preamp: -6 dB\nInclude: rew/filters.txt\nFilter: ON HP Fc 20 Hz\n")
    got = _imported(cfg)
    assert [f["type"] for f in got["user"]["filters"]][-1] == "HP"
    assert len(got["user"]["filters"]) == 6
    _write(sub / "loop.txt", "Include: ../loop2.txt\n")
    _write(tmp_path / "loop2.txt", "Include: rew/loop.txt\n")
    with pytest.raises(ValueError, match="cycle"):
        _imported(tmp_path / "loop2.txt")


@pytest.mark.parametrize("line, why", [
    ("Delay: 10 ms", "cannot be held"),
    ("Convolution: room.wav", "cannot be held"),
    ("Device: Speakers", "cannot be held"),
    ("Filter: ON PK Fc 124.426 Hz Gain 3 dB Q 2", "Nyquist"),   # 124 kHz, as Equalizer APO reads it
    ("Filter: ON PK Fc 1000 Hz Gain 40 dB Q 2", "30 dB"),
    ("Filter: ON XYZ Fc 1000 Hz Gain 1 dB Q 2", "not supported"),
    ("Preamp: loud", "Preamp"),
    ("GraphicEQ: 100 0; 1000", "Hz dB"),
])
def test_anything_a_project_cannot_hold_refuses_the_whole_file(tmp_path, line, why):
    cfg = _write(tmp_path / "bad.txt", "Filter: ON PK Fc 500 Hz Gain 2 dB Q 1\n" + line + "\n")
    p = layers.new_project(SR)
    before = json.dumps(p, sort_keys=True)
    with pytest.raises(ValueError, match=why) as e:
        eqapo_import.import_into(p, str(cfg))
    assert "bad.txt:2" in str(e.value)
    assert json.dumps(p, sort_keys=True) == before


def test_bandwidth_becomes_the_q_at_the_projects_rate(tmp_path):
    cfg = _write(tmp_path / "bw.txt", "Filter: ON PK Fc 10000 Hz Gain 3 dB BW Oct 1\n")
    q48 = _imported(cfg)["user"]["filters"][0]["q"]
    p = layers.new_project(96000)
    eqapo_import.import_into(p, str(cfg))
    assert q48 != pytest.approx(p["user"]["filters"][0]["q"])
    want = loopback.expected_db(loopback.parse_eqapo(str(cfg), 1)[0], FREQS, SR)
    assert np.max(np.abs(layers.total_response_db(_imported(cfg), FREQS) - want)) < 1e-9


def test_adding_keeps_the_project_and_replace_swaps_it(tmp_path):
    p = layers.new_project(SR)
    p["user"]["filters"] = [layers.make_filter("PK", 400.0, 1.0, 2.0)]
    p["curve"].update(points=[[100.0, 1.0], [1000.0, 1.0]], name="mine")
    cfg = _write(tmp_path / "x.txt", "Filter: ON PK Fc 60 Hz Gain -4 dB Q 3\n"
                                     "GraphicEQ: 50 0; 5000 3\n")
    eqapo_import.import_into(p, str(cfg))
    assert len(p["user"]["filters"]) == 2
    want = fir.curve_db([[100.0, 1.0], [1000.0, 1.0]], FREQS) + fir.curve_db([[50, 0], [5000, 3]], FREQS)
    assert np.max(np.abs(layers.layer_response_db(p, "curve", FREQS) - want)) < 1e-9
    assert p["curve"]["name"] == "mine" and p["preamp_db"] == "auto"
    eqapo_import.import_into(p, str(cfg), replace=True)
    assert len(p["user"]["filters"]) == 1
    assert p["curve"]["points"] == [[50.0, 0.0], [5000.0, 3.0]]


def test_cli_import_writes_the_project_and_its_outputs(tmp_path, monkeypatch, capsys):
    rew = _write(tmp_path / "rew.txt", REW_EXPORT)
    proj, cfg, preset = tmp_path / "eq.json", tmp_path / "out.txt", tmp_path / "engine.json"
    assert _run(["import", "--input", str(rew), "--project", str(proj), "--eqapo", str(cfg),
                 "--preset", str(preset)], monkeypatch) == 0
    out = capsys.readouterr().out
    assert "5 to the user layer (4 on, 1 off)" in out
    out.encode("ascii")                                     # CLI output stays ASCII
    p = layers.load_project(str(proj))
    want = loopback.expected_db(loopback.parse_eqapo(str(cfg), 2)[0], FREQS, SR)
    # `out.txt` writes the auto preamp to two decimals.
    assert np.max(np.abs(layers.total_response_db(p, FREQS, include_preamp=True) - want)) < 0.01
    assert json.loads(preset.read_text())["version"] == 2
    # A refused import leaves the project file alone.
    before = proj.read_bytes()
    bad = _write(tmp_path / "bad.txt", "Delay: 3 ms\n")
    assert _run(["import", "--input", str(bad), "--project", str(proj)], monkeypatch) == 1
    assert "unchanged" in capsys.readouterr().err
    assert proj.read_bytes() == before
    assert _run(["import", "--input", str(rew), "--project", str(proj),
                 "--sample-rate", "96000"], monkeypatch) == 2


def test_cli_import_report_leads_with_what_came_in(tmp_path, monkeypatch):
    cfg = _write(tmp_path / "stereo.txt", STEREO)
    proj, rep = tmp_path / "eq.json", tmp_path / "report.json"
    assert _run(["import", "--input", str(cfg), "--channel", "R", "--project", str(proj),
                 "--json", str(rep)], monkeypatch) == 0
    report = json.loads(rep.read_text())
    assert report["schema"] == "eq-livetest-report/1" and report["kind"] == "import"
    assert report["summary"][0] == ("Imported stereo.txt, channel R: 2 filter(s) to the user layer "
                                    "(0 off), 3 curve point(s); the file's preamp -4.00 dB is not used.")
