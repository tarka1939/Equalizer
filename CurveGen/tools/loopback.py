"""Measure what the live Windows audio engine does to an output, digitally.

Plays a log sweep to a render endpoint and records that same endpoint's WASAPI
*loopback* -- the mix after the endpoint's APOs (Equalizer APO, or this repo's
own Equalizer.dll) have processed it. Dividing one spectrum by the other gives
the transfer function the engine actually applied: no microphone, no room, no
noise floor, and the absolute level is preserved, so a Preamp line is checked
too.

  python loopback.py --list
  python loopback.py --device DC04U                         # expect flat (bypass)
  python loopback.py --device DC04U --expect curve.txt      # expect that config

Through eq-daemon on Windows (WASAPI backend: it equalises what is played to
its --source and renders it to its --sink): play to the source, record the
sink's loopback, and expect the preset that was sent to the daemon:

  python loopback.py --device "CABLE Input" --record MAYA44 --expect-preset p.json --daemon

--daemon also reads the daemon's get_state around every take and refuses a
take during which the daemon's clock-drift buffer had to correct (an underrun
or overrun is a glitch in the recording, not the EQ's doing).

This answers "is the curve in the live audio path exactly what CurveGen's model
says it is?" -- the question an acoustic measurement can only answer to ~1 dB.
It does not replace one: it says nothing about speakers or the room.

Anything else playing on the endpoint is mixed into the loopback. Keep it quiet
during a measurement; the pre-roll check below flags it if not.

Every take is checked before it is used, and retaken if it is not clean: a
stretch of digital silence inside the sweep (a render underrun), a capture
that stalled, or a recording that stops before the sweep does. By default two
clean takes must also agree, which catches whatever those checks miss. On a
busy machine or a VM that is the difference between a measurement and noise
(LIVE_TEST_PLAN.md F13); on an idle desktop the first two takes pass.
Exit codes: 0 pass, 1 fail, 2 no trustworthy take (the rig, not the engine).

Needs `soundcard` (WASAPI loopback) and `sounddevice` (to read the endpoint's
shared-mode mix rate); neither is a dependency of eq-curvegen. Run from this
directory: imports `sweep` as a sibling module, like capture.py.
"""
import argparse
import os
import re
import sys
import threading
import time

import numpy as np

from sweep import make_sweep
from report import write_json_report

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from curvegen.response import evaluate_eq_response_db  # noqa: E402
from curvegen.filters import parse_eqapo_filter  # noqa: E402
from curvegen.channels import stream_index  # noqa: E402

DUR, F1, F2 = 6.0, 20.0, 20000.0
F_LO, F_HI = 30.0, 16000.0          # comparison range, clear of the sweep's fades
REPORT_HZ = [31.25, 62.5, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
GAP_SAMPLES = 32      # exact-zero run inside the sweep that marks lost samples
STALL_SEC = 2.0       # longest wait for a loopback packet a take may contain
LOUD_REL_DB = 40.0    # the sweep's extent: within this of the take's peak
AGREE_DB = 0.02       # two clean takes of a digital path agree far closer than this
AGREE_16BIT_DB = 0.1  # ... unless the loopback is 16-bit: its quantisation noise alone
                      # moved takes 0.02-0.07 dB apart (L7.2, Realtek), still 2.5x
                      # under the 0.25 dB pass mark


# --------------------------------------------------------------------------
# Devices
# --------------------------------------------------------------------------

def list_devices():
    import soundcard as sc
    import sounddevice as sd
    print("Render endpoints (use any unique substring with --device):")
    for spk in sc.all_speakers():
        print(f"  {spk.name!r:40}  mix rate {mix_rate(spk.name, sd) or '?'} Hz")


def find_speaker(substr):
    """Match a render endpoint by name substring -- never by index.

    Device indices are reassigned whenever an endpoint appears or disappears;
    capture.py's once-hardcoded OUT_DEV drifted onto the wrong speaker that way
    (LIVE_TEST_PLAN.md F1).
    """
    import soundcard as sc
    hits = [s for s in sc.all_speakers() if substr.lower() in s.name.lower()]
    if len(hits) != 1:
        names = [s.name for s in sc.all_speakers()]
        raise SystemExit(f"--device {substr!r} matched {len(hits)} endpoints; have {names}")
    spk = hits[0]
    loop = sc.get_microphone(id=str(spk.name), include_loopback=True)
    return spk, loop


def mix_rate(name, sd=None):
    """The endpoint's shared-mode mix rate, via PortAudio's WASAPI host API.

    Playing at any other rate makes the engine resample, which is a second
    filter in the path that has nothing to do with the APO under test.
    """
    if sd is None:
        import sounddevice as sd
    for api in sd.query_hostapis():
        if "WASAPI" not in api["name"]:
            continue
        for d in api["devices"]:
            info = sd.query_devices(d)
            if info["max_output_channels"] > 0 and info["name"] == name:
                return int(info["default_samplerate"])
    return None


# --------------------------------------------------------------------------
# Measurement
# --------------------------------------------------------------------------

def read_packets(rec, numframes, channels, give_up_sec=10.0):
    """Read `numframes` from a soundcard recorder, packet by packet.

    Not rec.record(): whenever no packet has arrived for four device periods,
    soundcard returns zeros for the wait and the real packets queue up behind
    them, so an engine that only paused looks like one that lost audio. Here a
    wait is just a wait, reported as `longest_wait`. Uses soundcard's private
    capture calls (0.4.x); without them it falls back to rec.record() and
    says so.
    """
    info = {"discontinuities": 0, "silent_packets": 0, "longest_wait": 0.0}
    try:
        from soundcard import mediafoundation as mf
        avail, get, release = (rec._capture_available_frames, rec._capture_buffer,
                               rec._capture_release)
        disc_flag = mf._ole32.AUDCLNT_BUFFERFLAGS_DATA_DISCONTINUITY
        silent_flag = mf._ole32.AUDCLNT_BUFFERFLAGS_SILENT
    except (ImportError, AttributeError):
        info["padded"] = True
        return np.asarray(rec.record(numframes=numframes)), info
    out, got, first = [], 0, True
    last = time.perf_counter()
    while got < numframes:
        if avail() == 0:
            if time.perf_counter() - last > give_up_sec:
                raise RuntimeError(f"no loopback packets for {give_up_sec:g} s")
            time.sleep(0.002)
            continue
        now = time.perf_counter()
        info["longest_wait"] = max(info["longest_wait"], now - last)
        last = now
        ptr, n, flags = get()
        chunk = np.frombuffer(mf._ffi.buffer(ptr, n * 4 * channels), dtype=np.float32).copy()
        release(n)
        if flags & silent_flag:          # the engine mixed nothing: render underrun
            chunk[:] = 0
            info["silent_packets"] += 1
        if flags & disc_flag and not first:
            info["discontinuities"] += 1
        first = False
        out.append(chunk.reshape(-1, channels))
        got += n
    return np.concatenate(out)[:numframes], info


def record_loopback(spk, loop, sig, sr, channels=2):
    """Play `sig` (frames x channels) on `spk` while recording its loopback.

    Returns (recording, info); see read_packets for `info`. The player gets a
    second of extra silence beyond what is recorded: WASAPI delivers loopback
    packets only while something is rendering, so the recorder must finish
    before the player stops or it can wait forever.

    Both streams get a WASAPI buffer as long as the whole take. The player
    then hands everything over at once and cannot underrun however late its
    thread runs (an underrun mixes silence into the sweep), and the recorder
    cannot overflow unless it stalls for the whole take. soundcard's default,
    one 10 ms device period, did both in the eq-win VM (LIVE_TEST_PLAN.md F13).
    """
    tail = np.zeros((sr, channels), dtype=np.float32)
    playback = np.vstack([sig, tail])
    want = len(sig) + sr // 2
    with loop.recorder(samplerate=sr, channels=channels, blocksize=len(playback)) as rec, \
            spk.player(samplerate=sr, channels=channels, blocksize=len(playback)) as ply:
        t = threading.Thread(target=ply.play, args=(playback,), daemon=True)
        t.start()
        data, info = read_packets(rec, want, channels)
        t.join()
    return np.asarray(data, dtype=np.float64), info


def take(spk, loop, sig, sr):
    """One recording and its info; (None, info) if it could not be made."""
    try:
        return record_loopback(spk, loop, sig, sr)
    except RuntimeError as e:
        return None, {"error": str(e)}


def take_defects(rec, sr, info=None):
    """Why this take cannot be trusted; empty if it can.

    A digital path cannot produce a run of exact zeros in the middle of a
    sweep, so one means samples were lost on the way: the player missed its
    buffer and the engine mixed silence, or a recorder padded a wait with
    zeros. Either stretches the timeline, which no filter does. A long wait
    for a packet means the capture side stalled (the eq-win VM was once frozen
    by its host for 553 s mid-take), and a stall that outlasts the buffer
    loses samples without leaving zeros, so it disqualifies the take too.

    WASAPI's data-discontinuity flags do not: in the eq-win VM, takes carrying
    4-17 of them came back bit-exact. They mark a glitch in the engine's
    timing, not lost content. They are reported, and the agreement check in
    pick_take covers the rest.

    The sweep's extent is where the take is within 40 dB of its peak
    (LOUD_REL_DB), not above an absolute level: a real DAC loopback (L7,
    Realtek through eq-daemon) records the silence around the sweep as a
    floor of +-1 LSB of 16 bits (3e-5) that is exactly zero most of the
    time, and with a 1e-5 threshold every take was discarded for thousands
    of "gaps" in the pre- and post-roll.
    """
    info = info or {}
    if info.get("error"):
        return [info["error"]]
    why = []
    if info.get("longest_wait", 0.0) > STALL_SEC:
        why.append(f"the capture stalled for {info['longest_wait']:.1f} s")
    level = np.max(np.abs(rec), axis=1)
    loud = np.flatnonzero(level > max(1e-5, level.max() * 10 ** (-LOUD_REL_DB / 20)))
    if len(loud):
        silent = np.all(rec[loud[0]:loud[-1] + 1] == 0, axis=1).astype(np.int8)
        edges = np.flatnonzero(np.diff(np.concatenate([[0], silent, [0]])))
        runs = edges[1::2] - edges[::2]
        long_runs = runs[runs >= GAP_SAMPLES]
        if len(long_runs):
            why.append(f"{len(long_runs)} gaps of digital silence inside the sweep "
                       f"(longest {long_runs.max() / sr * 1000:.1f} ms)")
    if np.max(np.abs(rec[-int(0.2 * sr):])) > 1e-4:
        why.append("the recording ended before the sweep did")
    return why


def _take_note(info):
    notes = []
    if info.get("discontinuities"):
        notes.append(f"{info['discontinuities']} WASAPI timing discontinuities")
    if info.get("padded"):
        notes.append("soundcard internals not found: read with zero padding")
    return f" ({'; '.join(notes)})" if notes else ""


def is_16bit(rec):
    """True if every sample of the take lies on a 16-bit grid.

    A shared-mode endpoint mixing at 16 bits hands its loopback over at that
    resolution (the Realtek speakers in L7); the eq-win VM's path was float.
    """
    q = np.asarray(rec, dtype=np.float64) * 32768.0
    return bool(np.max(np.abs(q - np.round(q))) < 1e-3)


def agree_db(rec):
    """How close two clean takes of this kind must be to count as agreeing."""
    return AGREE_16BIT_DB if is_16bit(rec) else AGREE_DB


def pick_take(record, response, sr, takes=2, max_takes=8, log=print):
    """Record until a take can be trusted; return it, or None.

    `record()` returns (recording, info) as take() does; `response(recording)`
    the transfer function it measures. A take with defects is discarded.
    With takes=2, a clean take is used only once its response matches an
    earlier clean take's to AGREE_DB, so a corruption the defect checks
    cannot see would have to repeat itself exactly to get through. A 16-bit
    take is allowed AGREE_16BIT_DB (agree_db): its quantisation noise alone
    moves the response by more than AGREE_DB.
    """
    clean = []
    for n in range(1, max_takes + 1):
        rec, info = record()
        why = take_defects(rec, sr, info)
        if why:
            log(f"  take {n}: discarded, {'; '.join(why)}{_take_note(info)}")
            continue
        h = response(rec)
        diff = min((float(np.max(np.abs(h - h0))) for h0 in clean), default=None)
        clean.append(h)
        if takes == 1 or (diff is not None and diff <= agree_db(rec)):
            log(f"  take {n}: clean{_take_note(info)}" +
                ("" if diff is None else f", agrees with an earlier take to {diff:.3f} dB"))
            return rec
        log(f"  take {n}: clean{_take_note(info)}" +
            ("" if diff is None else f", but {diff:.2f} dB from the closest earlier take"))
    return None


def transfer_db(rec, played, sr, freqs):
    """|H(f)| in dB of one loopback channel, at `freqs`: |Rec(f)| / |Played(f)|.

    Plain spectral division, not sweep.deconvolve(). Over a noise-free digital
    path division is exact, and windowing an IR never is: deconvolve() truncates
    the band-limited impulse's low-frequency ringing, which cost ~0.1 dB at
    31-62 Hz even after its pre-peak window was widened (0.7 dB before). That
    is fine for a room and too much for a 0.25 dB pass threshold. The FFT is
    long enough that the linear convolution never wraps, and magnitude ignores
    the engine's latency.
    """
    n = 1 << int(np.ceil(np.log2(len(rec) + len(played))))
    h = np.abs(np.fft.rfft(rec, n)) / np.maximum(np.abs(np.fft.rfft(played, n)), 1e-20)
    h = np.interp(freqs, np.fft.rfftfreq(n, 1.0 / sr), h)
    return 20 * np.log10(np.maximum(h, 1e-12))


# --------------------------------------------------------------------------
# Expected response, from an Equalizer APO config
# --------------------------------------------------------------------------

_PREAMP = re.compile(r"^\s*Preamp:\s*([-+\d.]+)\s*dB", re.I)
_FILTER = re.compile(r"^\s*Filter(?:\s*\d+)?\s*:(.*)$", re.I)
_FC_TEXT = re.compile(r"\s+Fc\s*([-+0-9.eE ]+?)\s*H\s*z", re.I)


class EqFilter(tuple):
    """(fc, gain, q), as before, plus `.type`, one of the engine's eight
    (PK LSC HSC LP HP BP NO AP), and `.bw_oct` (None unless the line gave
    "BW Oct" instead of a Q; its Q then depends on the rate, so q is 0
    until expected_db resolves it).

    A 3-tuple so every caller that unpacks `fc, gain, q` keeps working; only
    code that models the response needs `.type` (expected_db does). The
    values are what Equalizer APO builds: a corner shelf ("LS 12dB") comes
    back as the LSC it is, Fc moved to the centre (curvegen/filters.py).
    """

    def __new__(cls, fc, gain, q, ftype="PK", bw_oct=None):
        self = super().__new__(cls, (fc, gain, q))
        self.type = ftype
        self.bw_oct = bw_oct
        return self


def parse_engine_preset(path, n_channels=2):
    """What eq-daemon applies for a preset (`eq-curvegen send`): per channel,
    the same shape as parse_eqapo's, plus "fir": (taps, rate) for a
    version-2 preset's FIR stage. Version 1: ten Q-1 peaking bands."""
    from curvegen import export
    from curvegen.flatten import DEFAULT_BAND_HZ
    preset = export.read_preset(path)
    chans = [{"preamp": 0.0, "filters": [], "graphiceq": []} for _ in range(n_channels)]
    if not export.is_filter_preset(preset):
        gains, preamp = export.preset_to_gains(preset)
        for ch in chans:
            ch["preamp"] = preamp
            ch["filters"] = [EqFilter(fc, g, 1.0) for fc, g in zip(DEFAULT_BAND_HZ, gains) if g]
        return chans
    filters, preamp = export.preset_to_filters(preset)
    gains = export.preset_to_channel_gains(preset) or []
    fir = export.preset_to_fir(preset)
    for c, ch in enumerate(chans):
        ch["preamp"] = preamp + (gains[c] if c < len(gains) else 0.0)
        for f in filters:
            if f["enabled"] and ("channels" not in f or c in f["channels"]):
                ch["filters"].append(EqFilter(f["fc"], f["gain_db"], f["q"], f["type"]))
        if fir:
            ch["fir"] = fir
    return chans
_CHANNEL = re.compile(r"^\s*Channel:\s*(.+?)\s*$", re.I)
_GRAPHICEQ = re.compile(r"^\s*GraphicEQ:\s*(.*?)\s*$", re.I)


def parse_graphiceq(spec, where=""):
    """The [hz, db] points of a ``GraphicEQ:`` line's body (``f g; f g; ...``), sorted."""
    pts = []
    for item in spec.split(";"):
        item = item.strip()
        if not item:
            continue
        parts = item.split()
        try:
            hz, db = float(parts[0]), float(parts[1])
            if len(parts) != 2 or hz <= 0 or not (np.isfinite(hz) and np.isfinite(db)):
                raise ValueError
        except (ValueError, IndexError):
            raise SystemExit(f"{where}: GraphicEQ point {item!r} is not 'Hz dB'") from None
        pts.append([hz, db])
    if not pts:
        raise SystemExit(f"{where}: GraphicEQ line with no points")
    return sorted(pts)


def _channel_slot(label, n_channels, path):
    """0-based stream index of a `Channel:` label in an `n_channels` stream
    (Equalizer APO's layout for that count, so RL is 2 of 4 but 4 of 8)."""
    try:
        idx = stream_index(label, n_channels)
    except ValueError:
        raise SystemExit(f"{path}: unknown channel {label!r} in a Channel: line") from None
    if not (0 <= idx < n_channels):
        raise SystemExit(f"{path}: channel {label} is past the {n_channels} channels modelled")
    return idx


def parse_eqapo(path, n_channels=2):
    """Per-channel {"preamp", "filters": [(fc, gain, q), ...], "graphiceq": [points, ...]}.

    Covers what CurveGen emits and the rest of Equalizer APO's biquad
    filters, read by its own rules (curvegen.filters.parse_eqapo_filter):
    PK / PEQ / Modal, LP / LPQ, HP / HPQ, BP, NO, AP, LS / LSC / HS / HSC
    with a slope or Q or neither, Q or BW Oct, the default Qs, ON and OFF, GraphicEQ lines (an EQ project's curve
    layer; log-frequency interpolation between the points, ends held, the
    same model as curvegen/fir.py), and Channel scoping. OFF filters are
    skipped, as Equalizer APO skips them. Preamp, Filter and GraphicEQ are
    all scoped by the current Channel selection. Both
    Preamp and Filter are scoped by the current Channel selection, exactly as
    Equalizer APO scopes them -- the property test_eqapo_multichannel.py pins
    textually and this tool checks in the live engine. Any other command is
    reported, not silently ignored, since it would make the expectation wrong.
    """
    chans = [{"preamp": 0.0, "filters": [], "graphiceq": []} for _ in range(n_channels)]
    selected = list(range(n_channels))
    with open(path, encoding="utf-8") as f:
        for raw in f:
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            if m := _CHANNEL.match(line):
                spec = m.group(1).split()
                if spec[0].lower() == "all":
                    selected = list(range(n_channels))
                else:
                    selected = [_channel_slot(s, n_channels, path) for s in spec]
            elif m := _PREAMP.match(line):
                for c in selected:
                    chans[c]["preamp"] += float(m.group(1))
            elif m := _GRAPHICEQ.match(line):
                pts = parse_graphiceq(m.group(1), path)
                for c in selected:
                    chans[c]["graphiceq"].append(pts)
            elif m := _FILTER.match(line):
                fct = _FC_TEXT.search(m.group(1))
                fc = fct.group(1).replace(" ", "") if fct else ""
                if re.fullmatch(r"\d+\.\d{3}", fc):
                    raise SystemExit(f"{path}: Equalizer APO takes the point in Fc {fc} Hz as a "
                                     f"thousands separator: it reads {float(fc) * 1000:.0f} Hz")
                try:
                    f = parse_eqapo_filter(m.group(1))
                except ValueError as e:
                    raise SystemExit(f"{path}: {e}") from None
                if not f["enabled"]:
                    continue
                for c in selected:
                    chans[c]["filters"].append(EqFilter(f["fc"], f["gain_db"], f["q"], f["type"],
                                                        f.get("bw_oct")))
            else:
                raise SystemExit(f"{path}: unsupported line for --expect: {raw.strip()!r}")
    return chans


def expected_db(chan, freqs, sr):
    freqs = np.asarray(freqs, dtype=float)
    curves = np.zeros_like(freqs)
    if chan.get("graphiceq"):
        from curvegen.fir import curve_db
        for pts in chan["graphiceq"]:
            curves += curve_db(pts, freqs)
    if chan.get("fir"):
        from curvegen.fir import fir_response_db
        taps, fir_rate = chan["fir"]
        if int(fir_rate) != int(sr):
            raise SystemExit(f"the preset's FIR is for {fir_rate} Hz, the stream runs at {sr} Hz")
        curves = curves + fir_response_db(np.asarray(taps, dtype=float), freqs, sr)
    if not chan["filters"]:
        return chan["preamp"] + curves
    if any(getattr(f, "type", "PK") != "PK" or getattr(f, "bw_oct", None) is not None
           for f in chan["filters"]):
        from curvegen.filters import biquad_response_db, q_from_bandwidth
        total = np.zeros_like(freqs)
        for f in chan["filters"]:
            fc, gain, q = f
            if getattr(f, "bw_oct", None) is not None:
                q = q_from_bandwidth(f.bw_oct, fc, sr)
            total += biquad_response_db(freqs, getattr(f, "type", "PK"), fc, q, gain, sr)
        return chan["preamp"] + total + curves
    fc, gain, q = zip(*chan["filters"])
    return chan["preamp"] + curves + evaluate_eq_response_db(freqs, fc, gain, list(q), sample_rate=sr)


# --------------------------------------------------------------------------

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--list", action="store_true", help="List render endpoints and exit")
    p.add_argument("--device", help="Render endpoint name substring, e.g. DC04U")
    p.add_argument("--expect", help="Equalizer APO config the endpoint should be applying "
                                    "(default: none, i.e. expect a flat, unity-gain path)")
    p.add_argument("--expect-preset", default=None, metavar="PRESET",
                   help="Instead: the eq-daemon preset (version 1 or 2, FIR included) the path "
                        "should be applying")
    p.add_argument("--record", default=None, metavar="DEVICE",
                   help="Record the loopback of this endpoint instead of --device's: eq-daemon's "
                        "--sink when --device is its --source")
    p.add_argument("--daemon", nargs="?", const="", default=None, metavar="ENDPOINT",
                   help="Check eq-daemon's get_state around each take (default endpoint if none "
                        "given); a take with a drift correction in it is retaken")
    p.add_argument("--amp", type=float, default=0.05,
                   help="Sweep amplitude (default 0.05, -26 dBFS: keeps boosts clear of 0 dBFS)")
    p.add_argument("--rate", type=int, default=None, help="Override the detected mix rate")
    p.add_argument("--tolerance", type=float, default=0.25,
                   help="Pass threshold, max |measured - expected| in dB (default 0.25)")
    p.add_argument("--takes", type=int, default=2, choices=[1, 2],
                   help="Clean takes that must agree before one is used (default 2)")
    p.add_argument("--max-takes", type=int, default=8,
                   help="Give up, exit 2, after this many takes (default 8)")
    p.add_argument("--json", default=None, metavar="PATH",
                   help="Also write the result as a JSON report (tools/report.py), "
                        "for the GUI. The exit code is unchanged.")
    p.add_argument("--save", default=None, metavar="PREFIX",
                   help="Keep the signals: <PREFIX>.played.wav (the stereo sweep as played) and "
                        "<PREFIX>_take<n>.recorded.wav for every take, discarded ones too "
                        "(default: loopback next to --json; none without --json)")
    args = p.parse_args(argv)

    if args.list:
        list_devices()
        return 0
    if not args.device:
        p.error("--device is required (see --list)")

    spk, loop = find_speaker(args.device)
    rec_name = spk.name
    if args.record:
        rec_spk, loop = find_speaker(args.record)
        rec_name = rec_spk.name
        if rec_spk.name == spk.name:
            raise SystemExit("--record names the same endpoint as --device")
    sr = args.rate or mix_rate(spk.name)
    if not sr:
        raise SystemExit(f"could not read the mix rate of {spk.name!r}; pass --rate")
    if args.expect and args.expect_preset:
        raise SystemExit("--expect and --expect-preset are alternatives")
    chans = (parse_eqapo(args.expect) if args.expect
             else parse_engine_preset(args.expect_preset) if args.expect_preset
             else [{"preamp": 0.0, "filters": [], "graphiceq": []}] * 2)
    daemon = None
    if args.daemon is not None:
        from curvegen import daemon_ipc
        daemon = daemon_ipc.connect(args.daemon or None)
        st = daemon.ask({"cmd": "get_state"})
        if not st.get("running"):
            raise SystemExit("eq-daemon is not running audio (get_state running=false): start it "
                             "with --source / --sink first")
        if int(st.get("sample_rate", 0)) != int(sr):
            print(f"  note: eq-daemon runs at {st.get('sample_rate')} Hz, {spk.name} at {sr} Hz "
                  "(Windows resamples between them)")

    x = make_sweep(F1, F2, DUR, sr)
    pre, post = int(0.5 * sr), int(1.0 * sr)
    mono = np.concatenate([np.zeros(pre), x * args.amp, np.zeros(post)]).astype(np.float32)
    grid = np.geomspace(F_LO, min(F_HI, 0.45 * sr), 400)

    print(f"{spk.name} @ {sr} Hz" + (f" -> loopback of {rec_name}" if args.record else "") +
          f", sweep {20 * np.log10(args.amp):+.1f} dBFS, "
          f"expecting {args.expect or args.expect_preset or 'flat (bypass)'}")
    takes_log = []

    def log(line):
        print(line)
        takes_log.append(line.strip())

    save = args.save or (os.path.join(os.path.dirname(os.path.abspath(args.json)), "loopback")
                         if args.json else None)
    saved = {}
    if save:
        import scipy.io.wavfile as wav
        saved["played"] = save + ".played.wav"
        wav.write(saved["played"], int(sr), np.column_stack([mono, mono]).astype(np.float32))

    def recorded_take():
        rec_, info = take(spk, loop, np.column_stack([mono, mono]), sr)
        if save and rec_ is not None:
            import scipy.io.wavfile as wav
            n = len([k for k in saved if k.startswith("take")]) + 1
            saved[f"take{n}_recorded"] = f"{save}_take{n}.recorded.wav"
            wav.write(saved[f"take{n}_recorded"], int(sr), np.asarray(rec_, dtype=np.float32))
            info = dict(info or {}, recorded_file=saved[f"take{n}_recorded"])
        return rec_, info

    def one_take():
        if daemon is None:
            return recorded_take()
        before = daemon.ask({"cmd": "get_state"})
        rec_, info = recorded_take()
        after = daemon.ask({"cmd": "get_state"})
        glitches = sum(int(after.get(k, 0)) - int(before.get(k, 0))
                       for k in ("underruns", "overruns"))
        info = dict(info or {}, daemon_glitches=glitches)
        if glitches:
            log(f"  eq-daemon corrected its drift buffer {glitches}x during this take: retaken")
            return None, dict(info, error="eq-daemon drift correction during the take")
        return rec_, info

    rec = pick_take(one_take,
                    lambda r: np.array([transfer_db(r[:, c], mono, sr, grid) for c in range(2)]),
                    sr, args.takes, args.max_takes, log=log)
    context = {"device": spk.name, "record": rec_name, "sample_rate": sr, "amp": args.amp,
               "expect": args.expect or args.expect_preset, "tolerance_db": args.tolerance,
               "takes_log": takes_log, "daemon": args.daemon is not None, "files": saved}
    if saved:
        # The take pick_take used is the last one recorded.
        used = max((k for k in saved if k.startswith("take")), default=None,
                   key=lambda k: int(k[4:].split("_")[0]))
        if rec is not None and used:
            saved["recorded"] = saved[used]
    if rec is None:
        print(f"\nRIG FAILURE: no {'two agreeing' if args.takes == 2 else 'clean'} takes in "
              f"{args.max_takes}; this says nothing about the audio engine")
        if args.json:
            write_json_report(args.json, rig_failure_report(context, args.takes, args.max_takes))
        return 2

    result = analyse(rec, mono, sr, chans, grid, args.tolerance)
    floor, peak = result["preroll_floor_dbfs"], result["peak_dbfs"]
    print(f"  pre-roll floor {floor:.0f} dBFS" +
          ("   *** other audio is playing on this endpoint ***" if floor > -90 else ""))
    print(f"  loopback peak {peak:+.1f} dBFS" + ("   *** CLIPPED ***" if peak >= -0.01 else "") +
          ("   *** SILENT: the sweep went in and nothing came out ***" if peak < -150 else ""))

    for ch in result["channels"]:
        print(f"\n  [{ch['label']}] max |error| {ch['max_error_db']:.3f} dB, "
              f"RMS {ch['rms_error_db']:.3f} dB "
              f"(constant offset {ch['offset_db']:+.3f} dB, shape error {ch['shape_error_db']:.3f} dB)  "
              f"{'PASS' if ch['pass'] else 'FAIL'}")
        print("     Hz     " + "".join(f"{f:>8.0f}" for f in ch["band_hz"]))
        print("     meas   " + "".join(f"{v:>+8.2f}" for v in ch["band_measured_db"]))
        print("     expect " + "".join(f"{v:>+8.2f}" for v in ch["band_expected_db"]))

    ok = result["pass"]
    print(f"\n{'PASS' if ok else 'FAIL'}")
    if args.json:
        write_json_report(args.json, loopback_report(result, context))
    return 0 if ok else 1


# --------------------------------------------------------------------------
# Analysis and the machine-readable report (--json), for the GUI
# --------------------------------------------------------------------------

def analyse(rec, mono, sr, chans, grid, tolerance):
    """Judge a clean take: per-channel error against the expectation.

    Pure: no device access, so it is tested on synthetic recordings. `rec` is
    (frames, 2), `mono` the played signal, `chans` what parse_eqapo returns.
    """
    # Loopback starts when rendering does, so the first ~0.4 s should be the
    # pre-roll's digital silence. Anything there is another app's audio.
    floor = 20 * np.log10(np.sqrt(np.mean(rec[: int(0.4 * sr)] ** 2)) + 1e-15)
    peak = 20 * np.log10(np.max(np.abs(rec)) + 1e-15)
    out = []
    band = np.array(REPORT_HZ, dtype=float)
    band = band[band < 0.5 * sr]
    for c, label in enumerate(("L", "R")):
        meas = transfer_db(rec[:, c], mono, sr, grid)
        exp = expected_db(chans[c], grid, sr)
        err = meas - exp
        offset = float(np.median(err))
        worst = float(np.max(np.abs(err)))
        out.append({
            "label": label,
            "max_error_db": worst,
            "rms_error_db": float(np.sqrt(np.mean(err ** 2))),
            "offset_db": offset,
            "shape_error_db": float(np.max(np.abs(err - offset))),
            "pass": bool(worst <= tolerance),
            "freqs_hz": grid.tolist(),
            "measured_db": meas.tolist(),
            "expected_db": exp.tolist(),
            "error_db": err.tolist(),
            "band_hz": band.tolist(),
            "band_measured_db": transfer_db(rec[:, c], mono, sr, band).tolist(),
            "band_expected_db": expected_db(chans[c], band, sr).tolist(),
        })
    return {"preroll_floor_dbfs": float(floor), "peak_dbfs": float(peak),
            "channels": out, "pass": all(ch["pass"] for ch in out)}


def loopback_report(result, context):
    """The GUI's report (see tools/report.py for the schema) of a judged take."""
    tol = context["tolerance_db"]
    summary = [f"{context['device']} @ {context['sample_rate']} Hz, sweep "
               f"{20 * np.log10(context['amp']):+.1f} dBFS, expecting "
               f"{context['expect'] or 'flat (bypass)'}"]
    summary += context.get("takes_log", [])
    summary.append(f"pre-roll floor {result['preroll_floor_dbfs']:.0f} dBFS"
                   + (" -- OTHER AUDIO IS PLAYING ON THIS ENDPOINT"
                      if result["preroll_floor_dbfs"] > -90 else ""))
    summary.append(f"loopback peak {result['peak_dbfs']:+.1f} dBFS"
                   + (" -- CLIPPED (recorded, not judged: see LIVE_TEST_PLAN.md F22)"
                      if result["peak_dbfs"] >= -0.01 else "")
                   + (" -- SILENT: the sweep went in and nothing came out"
                      if result["peak_dbfs"] < -150 else ""))
    criteria = []
    for ch in result["channels"]:
        criteria.append({"id": f"{ch['label']} max |error|",
                         "text": f"{ch['label']}: max |measured - expected|, 30 Hz-16 kHz",
                         "value": ch["max_error_db"], "threshold": tol, "unit": "dB",
                         "pass": ch["pass"]})
        summary.append(f"[{ch['label']}] offset {ch['offset_db']:+.3f} dB, shape error "
                       f"{ch['shape_error_db']:.3f} dB, RMS {ch['rms_error_db']:.3f} dB")
    floor_ok = result["preroll_floor_dbfs"] <= -90
    criteria.append({"id": "pre-roll floor", "text": "nothing else playing on the endpoint",
                     "value": result["preroll_floor_dbfs"], "threshold": -90.0, "unit": "dBFS",
                     "pass": bool(floor_ok)})
    response = {"title": "Engine transfer function (loopback)", "x_label": "Frequency (Hz)",
                "y_label": "dB", "log_x": True, "series": []}
    error = {"title": "Error: measured - expected", "x_label": "Frequency (Hz)",
             "y_label": "dB", "log_x": True, "series": [],
             "hlines": [{"y": tol, "label": f"+{tol:g} dB"}, {"y": -tol, "label": f"-{tol:g} dB"}]}
    for ch in result["channels"]:
        response["series"].append({"name": f"{ch['label']} measured", "x": ch["freqs_hz"],
                                   "y": ch["measured_db"], "style": "solid"})
        response["series"].append({"name": f"{ch['label']} expected", "x": ch["freqs_hz"],
                                   "y": ch["expected_db"], "style": "dashed"})
        error["series"].append({"name": ch["label"], "x": ch["freqs_hz"], "y": ch["error_db"],
                                "style": "solid"})
    return {"kind": "loopback", "title": "Digital loopback check",
            "verdict": "pass" if result["pass"] and floor_ok else "fail",
            "summary": summary, "criteria": criteria, "plots": [response, error],
            "files": dict(({"expect": context["expect"]} if context["expect"] else {}),
                          **context.get("files", {})),
            "data": {**{k: v for k, v in context.items() if k != "takes_log"},
                     "preroll_floor_dbfs": result["preroll_floor_dbfs"],
                     "peak_dbfs": result["peak_dbfs"], "exit_code": 0 if result["pass"] else 1}}


def rig_failure_report(context, takes, max_takes):
    return {"kind": "loopback", "title": "Digital loopback check", "verdict": "error",
            "summary": [f"RIG FAILURE: no {'two agreeing' if takes == 2 else 'clean'} takes in "
                        f"{max_takes}; this says nothing about the audio engine"]
                       + context.get("takes_log", []),
            "criteria": [], "plots": [], "files": dict(context.get("files", {})),
            "data": {**{k: v for k, v in context.items() if k != "takes_log"}, "exit_code": 2}}


if __name__ == "__main__":
    sys.exit(main())
