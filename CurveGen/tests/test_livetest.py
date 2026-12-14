"""
tests/test_livetest.py -- the GUI's live-test steps, without an audio device.

tools/livetest.py and loopback.py --json are what the GUI's "Measure & Test"
tab runs. Its verdicts come from here, so these tests pin them on rooms whose
answer is known exactly: synthetic impulse responses, a fake sounddevice
whose "speaker and room" is a known filter, and synthetic loopback takes.
Nothing here opens a device or plays a sample.
"""
from __future__ import annotations

import math
import json
import os
import sys
import types
from pathlib import Path

import numpy as np
from scipy.io import wavfile
import pytest
import scipy.io.wavfile as wav
import scipy.signal as sg

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import livetest  # noqa: E402
import loopback  # noqa: E402
from report import write_json_report  # noqa: E402
from sweep import make_sweep  # noqa: E402
from curvegen.response import _peaking_biquad_coeffs  # noqa: E402

SR = 48000
ROOM = [(125.0, 1.0, 8.0), (2000.0, 1.0, -6.0)]


def filt(x, room, sr=SR):
    for fc, q, g in room:
        b0, b1, b2, a1, a2 = _peaking_biquad_coeffs(fc, q, g, sr)
        x = sg.lfilter([b0, b1, b2], [1.0, a1, a2], x)
    return x


def write_ir(path, room, sr=SR, n=16384, delay=120):
    ir = np.zeros(n)
    ir[0] = 1.0
    ir = np.concatenate([np.zeros(delay), filt(ir, room, sr)])[:n]
    wav.write(str(path), sr, (ir / np.max(np.abs(ir))).astype(np.float32))
    return str(path)


def read_report(path):
    text = Path(path).read_text(encoding="ascii")          # ASCII, always
    return json.loads(text, parse_constant=lambda c: pytest.fail(f"non-finite {c} in JSON"))


def config_filters(path):
    return [ln for ln in Path(path).read_text().splitlines() if ln.startswith("Filter")]


# ---------------------------------------------------------------- report file

def test_report_is_ascii_and_strict_json(tmp_path):
    out = tmp_path / "r.json"
    write_json_report(str(out), {"kind": "x", "title": "Zestaw mikrofonów",
                                 "verdict": "info", "data": {"a": np.float64("nan"),
                                                             "b": np.array([1.0, np.inf]),
                                                             "c": np.bool_(True)}})
    r = read_report(out)
    assert r["schema"] == "eq-livetest-report/1"
    assert r["title"] == "Zestaw mikrofonów"
    assert r["data"] == {"a": None, "b": [1.0, None], "c": True}
    assert r["plots"] == [] and r["criteria"] == []


# ---------------------------------------------------------------- analyze / L3.1

def test_analyze_identical_takes_pass_repeatability(tmp_path):
    paths = [write_ir(tmp_path / f"t{i}.wav", ROOM) for i in range(3)]
    r = livetest.analyze_irs(paths)
    assert r["verdict"] == "pass"
    (c,) = r["criteria"]
    assert c["id"] == "L3.1" and c["value"] == pytest.approx(0.0, abs=1e-6)
    bands = r["data"]["bands_hz"]
    row = dict(zip(bands, r["data"]["band_db"][0]))
    assert row[1000.0] == pytest.approx(0.0, abs=1e-9)        # referenced to 1 kHz
    assert row[125.0] > 5.0 and row[2000.0] < -3.0           # the room is visible


def test_analyze_a_take_that_moved_fails_repeatability(tmp_path):
    paths = [write_ir(tmp_path / "a.wav", ROOM), write_ir(tmp_path / "b.wav", ROOM),
             write_ir(tmp_path / "c.wav", ROOM + [(4000.0, 2.0, 0.5)])]
    r = livetest.analyze_irs(paths)
    assert r["verdict"] == "fail"
    assert r["criteria"][0]["value"] > livetest.REPEAT_MAX_SPREAD_DB


def test_one_take_is_informational_and_smoothing_only_changes_the_plot(tmp_path):
    p = write_ir(tmp_path / "a.wav", ROOM)
    raw = livetest.analyze_irs([p], smoothing=0)
    smooth = livetest.analyze_irs([p], smoothing=3)
    assert raw["verdict"] == "info" and raw["criteria"] == []
    assert np.array_equal(raw["data"]["band_db"], smooth["data"]["band_db"])  # verdict inputs
    assert not np.allclose(raw["plots"][0]["series"][0]["y"], smooth["plots"][0]["series"][0]["y"])


def test_mic_calibration_is_removed_from_the_response(tmp_path):
    p = write_ir(tmp_path / "a.wav", [])                      # a perfectly flat speaker
    cal = (np.array([20.0, 1000.0, 3000.0, 20000.0]), np.array([0.0, 0.0, 3.0, 3.0]))
    r = livetest.analyze_irs([p], calibration=cal)
    row = dict(zip(r["data"]["bands_hz"], r["data"]["band_db"][0]))
    # What the mic added, removed. Not exactly -3: the 1 kHz reference band is
    # 1/3-octave smoothed, and its upper edge already sees a little of the ramp.
    assert row[8000.0] == pytest.approx(-3.0, abs=0.15)
    assert row[250.0] == pytest.approx(0.0, abs=0.15)
    assert any("calibration" in s["name"] for s in r["plots"][0]["series"])


# ---------------------------------------------------------------- predict / compare

def make_curve(tmp_path, ir, *extra):
    out = tmp_path / ("curve%d.txt" % len(list(tmp_path.glob("curve*.txt"))))
    if "--mode" not in extra:                 # pinned: eqapo's default may change
        extra = ("--mode", "graphic", *extra)
    livetest.run_curvegen(["eqapo", "--input", ir, "--ir", "--output", str(out), *extra])
    return str(out)


def apply_config_to_ir(tmp_path, name, room, config, sr=SR):
    """What a perfect chain would measure with the config active."""
    chan = loopback.parse_eqapo(config)[0]
    extra = [(fc, q, g) for fc, g, q in chan["filters"]]
    return write_ir(tmp_path / name, room + extra, sr)


def test_predict_reports_the_config_and_a_flatter_prediction(tmp_path):
    before = write_ir(tmp_path / "before.wav", ROOM)
    cfg = make_curve(tmp_path, before, "--mode", "graphic")
    r = livetest.predict_report(cfg, [("L", before)])
    d = r["data"]["L"]
    assert d["rms_predicted_db"] < 0.5 * d["rms_before_db"]
    assert len(d["filters"]) == 10
    assert "Preamp" in r["data"]["config_text"]
    assert [s["name"] for s in r["plots"][0]["series"]] == [
        "before (ref. 1 kHz)", "correction incl. preamp", "predicted after (ref. 1 kHz)"]


def test_compare_a_correction_that_landed_exactly_passes_l32_l33(tmp_path):
    before = write_ir(tmp_path / "before.wav", ROOM)
    cfg = make_curve(tmp_path, before)
    after = apply_config_to_ir(tmp_path, "after.wav", ROOM, cfg)
    r = livetest.compare_report(cfg, [("L", before)], [("L", after)], mode="graphic")
    by_id = {c["id"]: c for c in r["criteria"]}
    assert set(by_id) == {"L3.2", "L3.2 worst", "L3.3", "flatter"}
    assert by_id["L3.3"]["value"] < 0.1                       # measured == model
    assert r["verdict"] == "pass", r["summary"]


def test_compare_an_after_identical_to_before_fails(tmp_path):
    # The curve never reached the audio path: after == before.
    before = write_ir(tmp_path / "before.wav", ROOM)
    cfg = make_curve(tmp_path, before)
    r = livetest.compare_report(cfg, [("L", before)], [("L", before)], mode="graphic")
    by_id = {c["id"]: c for c in r["criteria"]}
    assert r["verdict"] == "fail"
    assert by_id["flatter"]["pass"] is False
    assert by_id["L3.3"]["pass"] is False                     # the model says it should have moved


def test_compare_parametric_uses_the_graphic_reference_for_l34(tmp_path):
    before = write_ir(tmp_path / "before.wav", ROOM)
    cfg = make_curve(tmp_path, before, "--mode", "parametric")
    after = apply_config_to_ir(tmp_path, "after.wav", ROOM, cfg)
    r = livetest.compare_report(cfg, [("L", before)], [("L", after)], mode="parametric",
                                reference_rms={"L": 1.61})
    by_id = {c["id"]: c for c in r["criteria"]}
    assert "L3.2" not in by_id
    assert by_id["L3.4"]["threshold"] == 1.61 and by_id["L3.4"]["pass"] is True
    unref = livetest.compare_report(cfg, [("L", before)], [("L", after)], mode="parametric")
    assert {c["id"]: c for c in unref["criteria"]}["L3.4"]["pass"] is None   # shown, not judged


def test_compare_per_channel_judges_each_speaker_against_its_own_before(tmp_path):
    room_r = [(80.0, 3.0, 6.0), (5000.0, 2.0, 4.0)]
    bl, br = write_ir(tmp_path / "bL.wav", ROOM), write_ir(tmp_path / "bR.wav", room_r)
    cfg = str(tmp_path / "perch.txt")
    livetest.run_curvegen(["eqapo", "--channel-input", f"L={bl}", "--channel-input", f"R={br}",
                           "--ir", "--mode", "graphic", "--output", cfg])
    chans = loopback.parse_eqapo(cfg)
    al = write_ir(tmp_path / "aL.wav", ROOM + [(f, q, g) for f, g, q in chans[0]["filters"]])
    # R measured with L's curve: the swap the per-channel config exists to prevent.
    ar = write_ir(tmp_path / "aR.wav", room_r + [(f, q, g) for f, g, q in chans[0]["filters"]])
    r = livetest.compare_report(cfg, [("L", bl), ("R", br)], [("L", al), ("R", ar)],
                                mode="graphic")
    l35 = {c["text"].split(":")[0]: c for c in r["criteria"] if c["id"] == "L3.5"}
    assert l35["L"]["pass"] is True
    assert r["verdict"] == "fail"
    model = {c["text"].split(":")[0]: c for c in r["criteria"] if c["id"] == "L3.3"}
    assert model["L"]["pass"] is True and model["R"]["pass"] is False


def test_compare_defaults_to_parametric_auto_eq(tmp_path):
    before = write_ir(tmp_path / "before.wav", ROOM)
    cfg = make_curve(tmp_path, before, "--mode", "parametric")
    after = apply_config_to_ir(tmp_path, "after.wav", ROOM, cfg)
    out = tmp_path / "r.json"
    rc = livetest.main(["compare", "--config", cfg, "--before-ir", f"L={before}",
                        "--after-ir", f"L={after}", "--json", str(out)])
    r = read_report(out)
    assert r["data"]["mode"] == "parametric"
    ids = {c["id"] for c in r["criteria"]}
    assert "L3.4" in ids and "L3.2" not in ids
    assert rc == 0, r["summary"]          # L3.4 unjudged without a graphic reference


def test_rms_definition_reproduces_run_1_pass_1():
    # TEST_RESULTS.md Run 1, pass 1, bands above 100 Hz, referenced to 1 kHz:
    # LIVE_TEST_PLAN.md L3.2's 1.61 dB threshold is exactly this number.
    bands = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
    pass1 = [-3.73, -0.27, -3.16, -1.79, -1.18, 0.0, -0.38, -1.16, 1.27, -1.78]
    assert livetest.rms_above(bands, pass1) == pytest.approx(1.61, abs=0.005)
    assert livetest.worst_above(bands, pass1) == pytest.approx(3.16)


# ---------------------------------------------------------------- L2 configs

def test_l2configs_writes_every_config_loopback_can_model(tmp_path):
    r = livetest.l2configs_report(str(tmp_path))
    assert set(r["files"]) == {"bypass", "synthetic", "param", "perch", "leak"}
    for path in r["files"].values():
        loopback.parse_eqapo(path)                            # every one is checkable
    leak = Path(r["files"]["leak"]).read_text().splitlines()
    assert leak[-1] == "Filter: ON PK Fc 1000 Hz Gain 6 dB Q 1"
    assert not any(ln.strip().lower() == "channel: all" for ln in leak)
    chans = loopback.parse_eqapo(r["files"]["leak"])
    assert (1000.0, 6.0, 1.0) in chans[1]["filters"] and (1000.0, 6.0, 1.0) not in chans[0]["filters"]
    assert loopback.parse_eqapo(r["files"]["bypass"])[0] == {"preamp": 0.0, "filters": [], "graphiceq": []}


# ---------------------------------------------------------------- level check

def recording(sr=SR, pre=0.5, dur=2.0, amp=0.3, noise=1e-4, seed=0):
    rng = np.random.default_rng(seed)
    x = make_sweep(20.0, 20000.0, dur, sr) * amp
    rec = np.concatenate([np.zeros(int(pre * sr)), x, np.zeros(int(0.5 * sr))])
    return rec + rng.normal(0, noise, len(rec))


def test_level_check_good_take_passes():
    verdict, summary, criteria, plots, data = livetest.level_assessment(
        recording(amp=0.4), SR, 0.5, 2.0, 0.03)
    assert verdict == "pass"
    assert plots[0]["title"].startswith("Microphone level")
    assert data["peak_dbfs"] == pytest.approx(20 * np.log10(0.4), abs=0.1)
    assert data["snr_db"] > 40
    assert "good" in summary[1]


def test_level_check_plots_the_spectrum_of_the_sweep_above_the_pre_roll():
    # The microphone hears a 20 Hz - 20 kHz sweep 0.4 FS over 1e-4 FS of noise:
    # the signal line stands far above the noise line across the band.
    _, _, _, plots, data = livetest.level_assessment(recording(amp=0.4), SR, 0.5, 2.0, 0.03)
    spec = next(p for p in plots if p["title"] == livetest.SPECTRUM_TITLE)
    sig, noise = spec["series"]
    assert (sig["style"], noise["style"]) == ("solid", "dashed")
    f = np.asarray(sig["x"])
    band = (f > 100) & (f < 10000)
    gap = np.asarray(sig["y"])[band] - np.asarray(noise["y"])[band]
    assert gap.min() > 30, gap.min()
    # A pre-roll too short to measure the noise loses the plot, not the check.
    verdict, _, _, short, _ = livetest.level_assessment(recording(pre=0.002), SR, 0.002, 2.0, 0.03)
    assert [p["title"] for p in short] == [plots[0]["title"]] and verdict == "pass"


def test_level_check_clipping_fails():
    rec = np.clip(recording(amp=2.0), -1.0, 1.0)
    verdict, summary, *_ = livetest.level_assessment(rec, SR, 0.5, 2.0, 0.03)
    assert verdict == "fail" and "clipped" in summary[1]


def test_level_check_mic_hearing_nothing_fails():
    rec = recording(amp=0.0, noise=1e-3)
    verdict, _, criteria, *_ = livetest.level_assessment(rec, SR, 0.5, 2.0, 0.03)
    assert verdict == "fail"
    assert {c["id"]: c for c in criteria}["SNR"]["pass"] is False


# ---------------------------------------------------------------- capture, fake device

class FakeSounddevice(types.ModuleType):
    """WASAPI with one DAC and one mic; the 'speaker + room' is ROOM."""

    def __init__(self, room, sr=SR, latency=700):
        super().__init__("sounddevice")
        self.room, self.sr, self.latency, self.played = room, sr, latency, []
        self.recorded = []
        self._devs = [{"name": "Speakers (DC04U)", "max_output_channels": 2,
                       "max_input_channels": 0, "default_samplerate": sr},
                      {"name": "Mikrofon (UMIK-1)", "max_output_channels": 0,
                       "max_input_channels": 1, "default_samplerate": sr}]

    class WasapiSettings:
        def __init__(self, **kw):
            pass

    def query_hostapis(self, index=None):
        apis = [{"name": "MME", "devices": []}, {"name": "Windows WASAPI", "devices": [0, 1]}]
        return apis if index is None else apis[index]

    def query_devices(self, d):
        return self._devs[d]

    def check_input_settings(self, **kw):
        pass

    def check_output_settings(self, **kw):
        pass

    # Output channel counts a stream opens with; None = any.
    opens_with = None
    opened = None
    in_opens_with = None     # input channel counts a stream opens with; None = any
    mic_on = 0               # the input the microphone is on

    def Stream(self, samplerate, device, channels, dtype, extra_settings):
        if self.opens_with is not None and channels[1] not in self.opens_with:
            raise RuntimeError("Error opening Stream: Invalid device [PaErrorCode -9996]")
        if channels[0] and self.in_opens_with is not None and channels[0] not in self.in_opens_with:
            raise RuntimeError("Error opening Stream: Invalid device [PaErrorCode -9996]")
        if self.opened is not None:
            self.opened.append(channels[1])
        return types.SimpleNamespace(close=lambda: None)

    def OutputStream(self, samplerate, device, channels, dtype, extra_settings):
        return self.Stream(samplerate, (None, device), (0, channels), dtype, extra_settings)

    def playrec(self, play, samplerate, channels, device, dtype, extra_settings, blocking):
        self.played.append(play.copy())
        mono = play.sum(axis=1).astype(np.float64)
        out = np.concatenate([np.zeros(self.latency), filt(mono, self.room, samplerate)])
        rng = np.random.default_rng(len(self.played))
        out = out[:len(mono)] * 0.5 + rng.normal(0, 1e-5, len(mono))
        rec = rng.normal(0, 1e-5, (len(mono), channels))
        rec[:, self.mic_on] = out
        self.recorded.append(rec.astype(np.float32))
        return self.recorded[-1].copy()


@pytest.fixture
def fake_sd(monkeypatch):
    fake = FakeSounddevice(ROOM)
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    monkeypatch.delitem(sys.modules, "capture", raising=False)
    yield fake
    sys.modules.pop("capture", None)


def test_devices_lists_wasapi_outputs_and_inputs_with_mix_rates(fake_sd):
    r = livetest.devices_report()
    assert r["data"]["devices"] == [
        {"name": "Speakers (DC04U)", "kind": "output", "channels": 2, "mix_rate": SR,
         "playable_channels": 2},
        {"name": "Mikrofon (UMIK-1)", "kind": "input", "channels": 1, "mix_rate": SR}]


def test_capture_defaults_to_mls_played_3_db_down(fake_sd, tmp_path):
    # MLS is the default excitation (2026-12-04, the thesis advisor's
    # preference); being +-1 all the time, it plays 3 dB below the level set.
    r = livetest.capture_report("DC04U", "UMIK", 0.03, "L", 1, str(tmp_path / "before_L"))
    assert r["verdict"] == "info" and "(MLS)" in r["summary"][1]       # one take: no repeatability
    assert max(np.max(np.abs(p)) for p in fake_sd.played) == pytest.approx(0.03 / np.sqrt(2), rel=1e-3)
    assert livetest.build_parser().parse_args(
        ["capture", "--out-dev", "a", "--in-dev", "b", "--amp", "0.03", "--channel", "L",
         "--prefix", "x", "--json", "x.json"]).method == "mls"


def test_capture_measures_the_known_room_through_the_fake_device(fake_sd, tmp_path):
    r = livetest.capture_report("DC04U", "UMIK", 0.03, "L", 3, str(tmp_path / "before_L"),
                                method="sweep")
    assert r["kind"] == "capture" and r["verdict"] == "pass", r["summary"]
    assert len(fake_sd.played) == 3
    assert all(np.all(p[:, 1] == 0) for p in fake_sd.played)          # L only
    assert max(np.max(np.abs(p)) for p in fake_sd.played) == pytest.approx(0.03, rel=1e-3)
    assert all(Path(tmp_path / f"before_L_take{k}.wav").exists() for k in (1, 2, 3))
    # Not only the IR: exactly what went out and what came back, every channel.
    for k in (1, 2, 3):
        sr_p, played = wavfile.read(r["files"][f"take{k}_played"])
        sr_r, recorded = wavfile.read(r["files"][f"take{k}_recorded"])
        assert r["files"][f"take{k}_played"] == str(tmp_path / f"before_L_take{k}.played.wav")
        assert r["files"][f"take{k}_recorded"] == str(tmp_path / f"before_L_take{k}.recorded.wav")
        assert sr_p == sr_r == SR and played.dtype == recorded.dtype == np.float32
        np.testing.assert_array_equal(played.reshape(fake_sd.played[k - 1].shape), fake_sd.played[k - 1])      # silence + sweep + tail
        np.testing.assert_array_equal(recorded, fake_sd.recorded[k - 1][:, fake_sd.mic_on])  # the mic's input, raw
        assert r["data"]["takes"][k - 1]["in_channel"] == 1
    truth = dict(zip(*livetest.band_values(*livetest.load_response(
        write_ir(tmp_path / "truth.wav", ROOM))[0:2], SR)))
    got = dict(zip(r["data"]["bands_hz"], r["data"]["band_db"][0]))
    for hz in (125.0, 250.0, 2000.0, 8000.0):
        assert got[hz] == pytest.approx(truth[hz], abs=0.3)


def test_capture_records_silence_first_and_reports_the_noise_and_the_ir(fake_sd, tmp_path):
    # A room rumbling below 40 Hz, louder there than the speaker: the take's
    # noise sidecar must mark it as a dead zone, and the report must show it.
    real = fake_sd.playrec
    lp = sg.butter(4, 40.0, "lowpass", fs=SR, output="sos")

    def rumbling(play, **kw):
        rec = real(play, **kw)
        rng = np.random.default_rng(7)
        rec[:, 0] += sg.sosfilt(lp, rng.normal(0, 0.2, len(rec))).astype(np.float32)
        return rec
    fake_sd.playrec = rumbling
    r = livetest.capture_report("DC04U", "UMIK", 0.03, "L", 1, str(tmp_path / "m"), silence=1.5)
    played = fake_sd.played[0][:, 0]
    assert not np.any(played[:int(1.5 * SR)]), "something played during the silence"
    side = tmp_path / "m_take1.snr.json"
    assert side.exists() and r["files"]["take1_snr"] == str(side)
    lo, hi = r["data"]["valid_hz"][0]
    assert 35 < lo < 120 and hi > 15000, (lo, hi)
    titles = [p["title"] for p in r["plots"]]
    assert any(t.startswith("Signal-to-noise") for t in titles), titles
    assert livetest.SPECTRUM_TITLE in titles, titles
    assert any(t.startswith("Impulse response (") for t in titles), titles
    assert any("energy-time" in t for t in titles), titles
    assert any("above the noise" in s for s in r["summary"]), r["summary"]
    assert "snr_freqs" not in r["data"]["takes"][0]          # arrays stay in the plots
    assert r["data"]["takes"][0]["silence_s"] == 1.5
    assert r["data"]["min_snr_db"] == 10.0

    # The threshold the curve will be fitted with: a stricter one gives a
    # narrower range and is drawn on the SNR plot; 0 means no dead zones.
    strict = livetest.capture_report("DC04U", "UMIK", 0.03, "L", 1, str(tmp_path / "s"),
                                     silence=1.5, min_snr=30)
    assert strict["data"]["valid_hz"][0][0] > lo and strict["data"]["min_snr_db"] == 30
    snr_plot = next(p for p in strict["plots"] if p["title"].startswith("Signal-to-noise"))
    assert snr_plot["hlines"][0]["y"] == 30
    assert any("(30 dB SNR" in s for s in strict["summary"]), strict["summary"]
    off = livetest.capture_report("DC04U", "UMIK", 0.03, "L", 1, str(tmp_path / "o"),
                                  silence=1.5, min_snr=0)
    assert off["data"]["valid_hz"] is None
    assert any("no dead zones" in s for s in off["summary"]), off["summary"]
    n = len(fake_sd.played)
    with pytest.raises(SystemExit, match="min-snr"):
        livetest.capture_report("DC04U", "UMIK", 0.03, "L", 1, str(tmp_path / "n"), min_snr=-1)
    assert len(fake_sd.played) == n, "played before refusing a bad --min-snr"


def test_nothing_plays_above_the_hard_cap(fake_sd, tmp_path):
    with pytest.raises(SystemExit, match="refused"):
        livetest.capture_report("DC04U", "UMIK", 0.8, "L", 1, str(tmp_path / "x"))
    with pytest.raises(SystemExit, match="refused"):
        livetest.level_report("DC04U", "UMIK", 0.71)
    with pytest.raises(SystemExit, match="refused"):
        livetest.check_amp(0.70796)                    # above the cap by more than rounding
    assert fake_sd.played == []


def test_the_guis_own_cap_rounded_to_five_decimals_is_accepted():
    # The GUI's cap, -3 dBFS = 0.707946, is sent as 0.70795 (LiveTestSafety.ToAmp
    # rounds to 5 decimals); at -6 dBFS the same rounding was refused.
    assert abs(20 * math.log10(livetest.ACOUSTIC_MAX_AMP) + 3.0) < 1e-9
    livetest.check_amp(round(10 ** (-3 / 20), 5))
    livetest.check_amp(livetest.ACOUSTIC_MAX_AMP)
    livetest.check_amp(round(10 ** (-6 / 20), 5))


# ---------------------------------------------------------------- 4-channel interfaces

@pytest.fixture
def fake_sd4(fake_sd):
    """The same fake, with a 4-channel (quad) output, like a 4-out USB interface."""
    fake_sd._devs[0] = dict(fake_sd._devs[0], name="Speakers (Quad 4x4)", max_output_channels=4)
    return fake_sd


def test_a_4_channel_device_is_opened_with_4_channels(fake_sd4, tmp_path):
    # Opened shared-mode without auto_convert, the stream must have the
    # device's own channel count; a fixed 2 made every such interface fail.
    fake_sd4.opened = []
    r = livetest.capture_report("Quad", "UMIK", 0.03, "L", 1, str(tmp_path / "before_L"))
    assert r["verdict"] != "error", r["summary"]
    assert fake_sd4.opened[0] == 4
    assert fake_sd4.played[0].shape[1] == 4


@pytest.mark.parametrize("label,column", [("L", 0), ("R", 1), ("RL", 2), ("RR", 3), ("3", 2)])
def test_each_quad_position_plays_on_its_own_output(fake_sd4, tmp_path, label, column):
    livetest.capture_report("Quad", "UMIK", 0.03, label, 1, str(tmp_path / f"x_{label}"))
    played = fake_sd4.played[0]
    loud = [c for c in range(4) if np.any(played[:, c] != 0)]
    assert loud == [column]


def test_all_plays_on_all_four_outputs(fake_sd4, tmp_path):
    livetest.level_report("Quad", "UMIK", 0.03, "all")
    assert all(np.any(fake_sd4.played[0][:, c] != 0) for c in range(4))


def test_a_4_channel_device_that_opens_only_as_stereo_falls_back_to_2(fake_sd4, tmp_path):
    # The MAYA44 USB: reports 4 outputs, but (with Windows set to stereo) a
    # 4-channel stream fails to open. Nothing may play until a count opens.
    fake_sd4.opens_with = {2}
    livetest.level_report("Quad", "UMIK", 0.03, "L")
    assert fake_sd4.played[0].shape[1] == 2
    assert np.any(fake_sd4.played[0][:, 0] != 0) and not np.any(fake_sd4.played[0][:, 1] != 0)


@pytest.fixture
def maya44(fake_sd4):
    """MAYA44 USB: 4 out, a 4-channel Line input that opens only as all 4."""
    fake_sd4._devs[1] = dict(fake_sd4._devs[1], name="Line (MAYA44 USB)", max_input_channels=4)
    fake_sd4.in_opens_with = {4}
    return fake_sd4


def test_an_input_that_opens_only_with_all_its_channels_is_recorded_whole(maya44, tmp_path):
    r = livetest.level_report("Quad", "MAYA44", 0.03, "L")
    assert r["verdict"] == "pass", r["summary"]
    assert maya44.played[0].shape[1] == 4
    assert r["data"]["in_channel"] == 1 and len(r["data"]["input_peaks_dbfs"]) == 4
    c = livetest.capture_report("Quad", "MAYA44", 0.03, "RL", 1, str(tmp_path / "x"))
    assert c["verdict"] != "error", c["summary"]


def test_the_level_check_points_at_the_input_the_mic_is_on(maya44):
    maya44.mic_on = 2
    r = livetest.level_report("Quad", "MAYA44", 0.03, "L")
    assert r["verdict"] == "fail"                         # input 1 hears nothing
    assert any("seems to be on input 3" in s for s in r["summary"]), r["summary"]


def test_in_channel_picks_the_mic_input(maya44, tmp_path):
    maya44.mic_on = 2
    out = tmp_path / "l.json"
    livetest.main(["level", "--out-dev", "Quad", "--in-dev", "MAYA44", "--amp", "0.03",
                   "--channel", "L", "--in-channel", "3", "--json", str(out)])
    import json
    r = json.loads(out.read_text())
    assert r["verdict"] == "pass", r["summary"]


def test_pre_eq_runs_a_config_on_the_test_signal_and_keeps_the_level_cap(fake_sd, tmp_path):
    # An artificial room (or a correction to verify) heard without installing
    # anything: it must show in the measurement, and never raise the peak.
    cfg = tmp_path / "room.txt"
    cfg.write_text("Preamp: 0 dB\nFilter: ON PK Fc 250 Hz Gain -10 dB Q 2\n"
                   "Filter: ON PK Fc 2500 Hz Gain 6 dB Q 2\n")
    plain = livetest.capture_report("DC04U", "UMIK", 0.03, "L", 1, str(tmp_path / "a"))
    eq = livetest.capture_report("DC04U", "UMIK", 0.03, "L", 1, str(tmp_path / "b"),
                                 pre_eq=[str(cfg)])
    assert max(np.max(np.abs(p)) for p in fake_sd.played) <= 0.03 * 1.0001
    a = dict(zip(plain["data"]["bands_hz"], plain["data"]["band_db"][0]))
    b = dict(zip(eq["data"]["bands_hz"], eq["data"]["band_db"][0]))
    assert b[250.0] - a[250.0] == pytest.approx(-10.0 - (b[1000.0] - a[1000.0]), abs=1.0)
    assert b[2000.0] - a[2000.0] > 2.0          # the +6 dB at 2.5 kHz
    assert any("pre-EQ" in line for line in eq["summary"])


def test_the_device_list_says_what_each_output_opens_with(fake_sd4):
    fake_sd4.opens_with = {2}
    r = livetest.devices_report()
    out = r["data"]["devices"][0]
    assert (out["channels"], out["playable_channels"]) == (4, 2)
    assert "opens as 2 ch" in r["summary"][0]
    fake_sd4.opens_with = None
    assert livetest.devices_report()["data"]["devices"][0]["playable_channels"] == 4


def test_a_device_that_opens_with_no_count_is_refused_before_anything_plays(fake_sd4, tmp_path):
    fake_sd4.opens_with = set()
    with pytest.raises(SystemExit, match="would not open with 4 or 2 output channels"):
        livetest.capture_report("Quad", "UMIK", 0.03, "L", 1, str(tmp_path / "x"))
    assert fake_sd4.played == []


def test_rear_channels_need_the_device_to_open_with_four(fake_sd4, tmp_path):
    fake_sd4.opens_with = {2}
    with pytest.raises(SystemExit, match="out of range for 2"):
        livetest.capture_report("Quad", "UMIK", 0.03, "RL", 1, str(tmp_path / "x"))
    assert fake_sd4.played == []


def test_a_rear_channel_on_a_stereo_device_is_refused_before_anything_plays(fake_sd, tmp_path):
    with pytest.raises(SystemExit, match="out of range for 2"):
        livetest.capture_report("DC04U", "UMIK", 0.03, "RL", 1, str(tmp_path / "x"))
    assert fake_sd.played == []


def test_rear_channels_are_placed_by_the_layout_of_the_stream():
    import capture
    assert capture.resolve_channel("RL", 4) == 2
    assert capture.resolve_channel("RR", 4) == 3
    assert capture.resolve_channel("RL", 8) == 4         # 7.1: C and LFE come first
    assert capture.resolve_channel("C", 8) == 2
    with pytest.raises(SystemExit, match="unknown channel"):
        capture.resolve_channel("X", 4)


def test_predict_models_each_of_four_channels_from_its_own_block(tmp_path):
    # A 4-channel correction (L, R, RL, RR), as eqapo --channel-input writes
    # it: each label must get its own chain, not crash or borrow L's.
    irs = {}
    for k, label in enumerate(("L", "R", "RL", "RR")):
        room = [(125.0 * 2 ** k, 1.4, 6.0)]           # one broad bump per channel
        irs[label] = write_ir(tmp_path / f"before_{label}.wav", room)
    cfg = tmp_path / "quad.txt"
    livetest.run_curvegen(["eqapo", "--mode", "graphic", "--ir", "--output", str(cfg)]
                          + [a for lb, p in irs.items() for a in ("--channel-input", f"{lb}={p}")])
    text = cfg.read_text()
    assert "Channel: RL" in text and "Channel: RR" in text
    r = livetest.predict_report(str(cfg), list(irs.items()))
    assert r["verdict"] != "error", r["summary"]
    gains = {lb: r["data"][lb]["filters"] for lb in irs}
    assert len({repr(g) for g in gains.values()}) == 4          # four different chains
    for lb in irs:
        assert r["data"][lb]["rms_predicted_db"] < r["data"][lb]["rms_before_db"]


def test_the_config_model_places_rear_channels_by_the_stream_layout(tmp_path):
    cfg = tmp_path / "c.txt"
    cfg.write_text("Preamp: -3 dB\nChannel: RL\nPreamp: -1 dB\nChannel: all\n")
    assert [c["preamp"] for c in loopback.parse_eqapo(str(cfg), 4)] == [-3, -3, -4, -3]
    assert [c["preamp"] for c in loopback.parse_eqapo(str(cfg), 8)][4] == -4
    with pytest.raises(SystemExit, match="past the 2 channels"):
        loopback.parse_eqapo(str(cfg), 2)


def test_main_writes_an_error_report_instead_of_failing_silently(tmp_path, capsys):
    out = tmp_path / "r.json"
    rc = livetest.main(["analyze", "--ir", str(tmp_path / "missing.wav"), "--json", str(out)])
    assert rc == 2
    r = read_report(out)
    assert r["verdict"] == "error" and "missing.wav" in " ".join(r["summary"])


def test_main_exit_codes_follow_the_verdict(tmp_path):
    paths = [write_ir(tmp_path / f"t{i}.wav", ROOM) for i in range(2)]
    assert livetest.main(["analyze", "--ir", *paths, "--json", str(tmp_path / "a.json")]) == 0
    paths.append(write_ir(tmp_path / "moved.wav", ROOM + [(4000.0, 2.0, 1.0)]))
    assert livetest.main(["analyze", "--ir", *paths, "--json", str(tmp_path / "b.json")]) == 1
    assert read_report(tmp_path / "b.json")["verdict"] == "fail"


# ---------------------------------------------------------------- loopback --json

def loopback_take(config, sr=44100, amp=0.05, latency=300):
    x = make_sweep(20.0, 20000.0, 2.0, sr)
    mono = np.concatenate([np.zeros(int(0.5 * sr)), x * amp, np.zeros(int(0.5 * sr))])
    chans = loopback.parse_eqapo(config) if config else [{"preamp": 0.0, "filters": [], "graphiceq": []}] * 2
    rec = np.zeros((len(mono) + latency + sr // 2, 2))
    for c in range(2):
        y = filt(mono, [(fc, q, g) for fc, g, q in chans[c]["filters"]], sr)
        rec[latency:latency + len(y), c] = y * 10 ** (chans[c]["preamp"] / 20)
    return rec, mono, sr, chans


def test_loopback_report_of_an_exact_engine_passes(tmp_path):
    cfg = livetest.l2configs_report(str(tmp_path))["files"]["perch"]
    rec, mono, sr, chans = loopback_take(cfg)
    grid = np.geomspace(loopback.F_LO, min(loopback.F_HI, 0.45 * sr), 200)
    result = loopback.analyse(rec, mono, sr, chans, grid, 0.25)
    assert result["pass"] and all(ch["max_error_db"] < 0.01 for ch in result["channels"])
    rep = loopback.loopback_report(result, {"device": "DC04U", "sample_rate": sr, "amp": 0.05,
                                            "expect": cfg, "tolerance_db": 0.25,
                                            "takes_log": ["take 1: clean"]})
    write_json_report(str(tmp_path / "l.json"), rep)
    r = read_report(tmp_path / "l.json")
    assert r["verdict"] == "pass" and r["kind"] == "loopback"
    assert [p["title"] for p in r["plots"]] == ["Engine transfer function (loopback)",
                                                "Error: measured - expected"]
    assert "take 1: clean" in r["summary"]


def test_loopback_report_of_a_swapped_engine_fails(tmp_path):
    cfg = livetest.l2configs_report(str(tmp_path))["files"]["perch"]
    rec, mono, sr, chans = loopback_take(cfg)
    grid = np.geomspace(loopback.F_LO, min(loopback.F_HI, 0.45 * sr), 200)
    result = loopback.analyse(rec[:, ::-1], mono, sr, chans, grid, 0.25)
    assert not result["pass"]
    rep = loopback.loopback_report(result, {"device": "DC04U", "sample_rate": sr, "amp": 0.05,
                                            "expect": cfg, "tolerance_db": 0.25})
    assert rep["verdict"] == "fail"


def test_loopback_rig_failure_report_is_an_error_not_a_fail():
    rep = loopback.rig_failure_report({"device": "x", "sample_rate": 44100, "amp": 0.05,
                                       "expect": None, "tolerance_db": 0.25}, 2, 8)
    assert rep["verdict"] == "error" and rep["data"]["exit_code"] == 2


# ---------------------------------------------------------------- EQ-layer configs

LAYERED = """Preamp: -4.00 dB

# Auto-EQ (best fit to the measurement)
Filter: ON PK Fc 125.00 Hz Gain -8.00 dB Q 1.00
Filter: OFF PK Fc 2000.00 Hz Gain 6.00 dB Q 1.00

# User parametric EQ
Filter: ON LSC Fc 100.00 Hz Gain 4.00 dB Q 0.71
Filter: ON HSC Fc 8000.00 Hz Gain -3.00 dB Q 0.71
"""


def test_layered_config_is_parsed_off_filters_apply_nothing(tmp_path):
    p = tmp_path / "layers.txt"
    p.write_text(LAYERED)
    chan = loopback.parse_eqapo(str(p))[0]
    assert chan["preamp"] == -4.0
    # The OFF filter is skipped; shelves keep their type.
    assert chan["filters"] == [(125.0, -8.0, 1.0), (100.0, 4.0, 0.71), (8000.0, -3.0, 0.71)]
    assert [f.type for f in chan["filters"]] == ["PK", "LSC", "HSC"]


def test_compare_predicts_a_layered_config_with_shelves(tmp_path):
    from curvegen.filters import coeffs
    p = tmp_path / "layers.txt"
    p.write_text(LAYERED)
    before = write_ir(tmp_path / "before.wav", ROOM)
    chan = loopback.parse_eqapo(str(p))[0]
    # A perfect chain through the layered config: every filter as a real
    # biquad (zero-phase spectral shaping would wrap round; it did here once).
    ir = np.zeros(16384)
    ir[0] = 1.0
    ir = filt(ir, ROOM)
    for f in chan["filters"]:
        b0, b1, b2, a1, a2 = coeffs(f.type, f[0], f[2], f[1], SR)
        ir = sg.lfilter([b0, b1, b2], [1.0, a1, a2], ir)
    after = str(tmp_path / "after.wav")
    wav.write(after, SR, np.concatenate([np.zeros(120), ir])[:16384].astype(np.float32))
    r = livetest.compare_report(str(p), [("L", before)], [("L", after)])
    assert {c["id"]: c for c in r["criteria"]}["L3.3"]["value"] < 0.1, r["summary"]


# ---------------------------------------------------------------- measurement methods

def _truth_bands(tmp_path):
    return dict(zip(*livetest.band_values(*livetest.load_response(
        write_ir(tmp_path / "truth.wav", ROOM))[0:2], SR)))


@pytest.mark.parametrize("method,noise", [("mls", "pink"), ("noise", "pink"), ("noise", "white")])
def test_capture_by_mls_and_noise_recovers_the_known_room(fake_sd, tmp_path, method, noise):
    r = livetest.capture_report("DC04U", "UMIK", 0.03, "L", 1, str(tmp_path / "m_L"),
                                method=method, noise=noise, noise_dur=4.0)
    assert r["verdict"] in ("info", "pass"), r["summary"]
    assert np.all(fake_sd.played[0][:, 1] == 0)                       # L only
    assert np.max(np.abs(fake_sd.played[0])) <= 0.03 + 1e-6           # amp is the peak
    truth, got = _truth_bands(tmp_path), dict(zip(r["data"]["bands_hz"], r["data"]["band_db"][0]))
    for hz in (250.0, 2000.0, 8000.0):
        assert got[hz] == pytest.approx(truth[hz], abs=0.5), (method, hz)
    assert r["data"]["method"] == method
    titles = [p["title"] for p in r["plots"]]
    assert any("Coherence" in t for t in titles) == (method == "noise")
    write_json_report(str(tmp_path / "r.json"), r)
    read_report(tmp_path / "r.json")                                  # ASCII, finite


def test_mls_is_played_below_the_requested_peak(fake_sd, tmp_path):
    livetest.capture_report("DC04U", "UMIK", 0.03, "L", 1, str(tmp_path / "m"), method="mls")
    assert np.max(np.abs(fake_sd.played[0])) == pytest.approx(0.03 / np.sqrt(2), rel=1e-3)


def test_compare_methods_overlays_all_three_and_they_agree(fake_sd, tmp_path):
    r = livetest.compare_methods_report("DC04U", "UMIK", 0.03, "L", ["noise", "sweep", "mls"],
                                        str(tmp_path / "cm_L"), noise_dur=4.0)
    assert r["kind"] == "compare-methods" and r["verdict"] == "info", r["summary"]
    assert len(fake_sd.played) == 3
    assert [s["name"] for s in r["plots"][0]["series"]] == ["sweep", "MLS", "pink noise"]
    assert r["data"]["reference"] == "sweep"
    for m in ("MLS", "pink noise"):
        assert r["data"]["methods"][m]["diff_worst_above_100_db"] < 0.5
    assert any("Coherence" in p["title"] for p in r["plots"])
    assert any("Difference" in p["title"] for p in r["plots"])
    spec = next(p for p in r["plots"] if p["title"] == livetest.SPECTRUM_TITLE)
    assert [s["name"] for s in spec["series"]] == [
        f"{m}: {w}" for m in ("sweep", "MLS", "pink noise")
        for w in ("signal", "background noise")]
    assert set(r["files"]) == {"sweep", "MLS", "pink noise",
                               *(f"{m}_{s}" for m in ("sweep", "mls", "noise")
                                 for s in ("played", "recorded"))}
    # Played in sweep, MLS, noise order: each file holds its own take's buffers.
    for k, m in enumerate(("sweep", "mls", "noise")):
        _, played = wavfile.read(r["files"][f"{m}_played"])
        _, recorded = wavfile.read(r["files"][f"{m}_recorded"])
        np.testing.assert_array_equal(played.reshape(fake_sd.played[k].shape), fake_sd.played[k])
        np.testing.assert_array_equal(recorded, fake_sd.recorded[k][:, fake_sd.mic_on])


def test_methods_are_validated_before_anything_plays(fake_sd, tmp_path):
    with pytest.raises(SystemExit, match="unknown --method"):
        livetest.compare_methods_report("DC04U", "UMIK", 0.03, "L", ["sweep", "chirp"],
                                        str(tmp_path / "x"))
    with pytest.raises(SystemExit, match="refused"):
        livetest.compare_methods_report("DC04U", "UMIK", 0.8, "L", ["mls"], str(tmp_path / "x"))
    assert fake_sd.played == []


def test_compare_methods_cli_parses(fake_sd, tmp_path):
    out = tmp_path / "m.json"
    rc = livetest.main(["compare-methods", "--out-dev", "DC04U", "--in-dev", "UMIK", "--amp",
                        "0.03", "--channel", "L", "--methods", "sweep,mls", "--prefix",
                        str(tmp_path / "cm"), "--json", str(out)])
    assert rc == 0
    assert read_report(out)["kind"] == "compare-methods"


def test_level_check_keeps_its_signals(fake_sd, tmp_path):
    r = livetest.level_report("DC04U", "UMIK", 0.03, "L", save=str(tmp_path / "level"))
    _, played = wavfile.read(r["files"]["played"])
    _, recorded = wavfile.read(r["files"]["recorded"])
    np.testing.assert_array_equal(played.reshape(fake_sd.played[0].shape), fake_sd.played[0])
    np.testing.assert_array_equal(recorded, fake_sd.recorded[0][:, fake_sd.mic_on])


def test_loopback_keeps_the_sweep_and_every_take(tmp_path, monkeypatch):
    # A digital path with no device: each take returns exactly what was played,
    # except the first, which loses a stretch to silence and is discarded.
    sys.path.insert(0, str(Path(livetest.__file__).parent))
    import loopback
    calls = []

    def fake_take(spk, loop, sig, sr):
        rec = np.asarray(sig, dtype=np.float64).copy()
        if not calls:
            rec[len(rec) // 2:len(rec) // 2 + 4800] = 0.0
        calls.append(rec)
        return rec, {}
    monkeypatch.setattr(loopback, "find_speaker", lambda name: (types.SimpleNamespace(name=name), None))
    monkeypatch.setattr(loopback, "mix_rate", lambda name: 48000)
    monkeypatch.setattr(loopback, "take", fake_take)
    js = tmp_path / "report.json"
    assert loopback.main(["--device", "DUT", "--json", str(js)]) == 0
    rep = read_report(js)
    files = rep["files"]
    assert len(calls) == 3                                    # 1 discarded + 2 agreeing
    assert {f"take{n}_recorded" for n in (1, 2, 3)} <= set(files)
    assert files["recorded"] == files["take3_recorded"]       # the take that was judged
    assert files["played"] == str(tmp_path / "loopback.played.wav")
    sr, played = wavfile.read(files["played"])
    assert sr == 48000 and played.shape[1] == 2
    for n in (1, 2, 3):
        _, rec = wavfile.read(files[f"take{n}_recorded"])
        np.testing.assert_allclose(rec, calls[n - 1].astype(np.float32))
    # Without --json and --save nothing is written.
    calls.clear()
    before = set(os.listdir(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert loopback.main(["--device", "DUT", "--takes", "1"]) == 0
    assert set(os.listdir(tmp_path)) == before


def test_compare_also_scores_densely_against_the_mean_level(tmp_path):
    """TEST_RESULTS run 16: the band score reads 8 points relative to 1 kHz,
    so a response flat but for a narrow dip *at* 1 kHz reads high at every
    other band. The second score samples every 1/6 octave relative to the
    mean level and sees a flat line with one dip."""
    before = write_ir(tmp_path / "before.wav", ROOM)
    cfg = make_curve(tmp_path, before)
    after = write_ir(tmp_path / "after.wav", [(1000.0, 8.0, -6.0)])
    r = livetest.compare_report(cfg, [("L", before)], [("L", after)], mode="graphic")
    d = r["data"]["L"]
    lo, hi = d["dense"]["range_hz"]
    assert lo == 100.0 and hi > 10000.0
    assert d["dense"]["rms_after_db"] < 0.5 * d["rms_after_db"], (d["dense"], d["rms_after_db"])
    assert d["dense"]["rms_before_db"] > 2.0          # the room itself still scores badly
    assert any("every 1/6 octave" in line for line in r["summary"])


def test_the_dense_score_of_an_exact_correction_matches_its_prediction(tmp_path):
    before = write_ir(tmp_path / "before.wav", ROOM)
    cfg = make_curve(tmp_path, before)
    after = apply_config_to_ir(tmp_path, "after.wav", ROOM, cfg)
    d = livetest.compare_report(cfg, [("L", before)], [("L", after)], mode="graphic")["data"]["L"]["dense"]
    assert d["rms_after_db"] == pytest.approx(d["rms_predicted_db"], abs=0.05)
    assert d["rms_after_db"] < d["rms_before_db"]
