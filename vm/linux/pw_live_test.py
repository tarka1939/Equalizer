"""Live PipeWire test of eq-daemon (LIVE_TEST_PLAN.md L5.3 / L5.4).

Runs inside the eq-linux VM. Starts eq-daemon against the user's PipeWire,
wires two JACK clients around its filter node

    eq-test-play  ->  eq-daemon  ->  eq-test-rec

drives the daemon over its IPC socket, plays a sweep and divides spectra, the
same analysis loopback.py does on Windows. The whole path is digital and lives
in one PipeWire graph clocked by PipeWire's dummy driver, so the measured
response must match CurveGen's model of the daemon's curve
(curvegen.response, which mirrors DSP/Biquad.cpp) to well under --tolerance.

  python pw_live_test.py --daemon ~/build/daemon/eq-daemon --out ~/results
"""
import argparse
import ctypes.util
import glob
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "CurveGen" / "tools"))
sys.path.insert(0, str(REPO / "CurveGen"))
from sweep import make_sweep  # noqa: E402
from loopback import F_HI, F_LO, REPORT_HZ, transfer_db  # noqa: E402
from curvegen.response import _peaking_biquad_coeffs, evaluate_eq_response_db  # noqa: E402

# JACK-Client finds libjack with ctypes.util.find_library, which only consults
# ldconfig's cache. PipeWire's libjack lives in a private directory that the
# pw-jack wrapper normally puts on LD_LIBRARY_PATH; point the lookup there.
_find_library = ctypes.util.find_library


def _find_jack(name):
    if name == "jack":
        hits = sorted(glob.glob("/usr/lib/*/pipewire-0.3/jack/libjack.so.0"))
        if hits:
            return hits[0]
    return _find_library(name)


ctypes.util.find_library = _find_jack
import jack  # noqa: E402

SOCK = "/tmp/eq-daemon.sock"
BANDS = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]  # eq_state.h kDefaultCentreHz
Q = 1.0                                                       # pipewire_backend.cpp SetBandsPeaking
AMP = 0.25                                                    # -12 dBFS: room for the boosts below
TEST_GAINS = [4.0, -3.0, 2.0, 0.0, -4.0, 3.0, 0.0, -2.0, 5.0, 1.0]
ALT_GAINS = [-g for g in TEST_GAINS]
FIR_TAPS = [0.25, 0.5, 0.25]   # |H| = cos^2(pi f / fs): -12 dB at fs/3, a clear, known shape
# set_filters (DSP::FilterBank): each filter its own type, Fc and Q; the last
# one is off and must not be heard (+9 dB at 3 kHz would be obvious).
TEST_FILTERS = [
    {"type": "PK", "fc": 1000.0, "q": 2.0, "gain_db": 6.0, "enabled": True},
    {"type": "LSC", "fc": 80.0, "q": 0.7, "gain_db": 4.0, "enabled": True},
    {"type": "HSC", "fc": 8000.0, "q": 0.7, "gain_db": -3.0, "enabled": True},
    {"type": "PK", "fc": 250.0, "q": 8.0, "gain_db": -5.0, "enabled": True},
    {"type": "PK", "fc": 3000.0, "q": 1.0, "gain_db": 9.0, "enabled": False},
]


# ── Daemon and IPC ───────────────────────────────────────────────────────────

def ipc(obj, timeout=5.0):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(SOCK)
        s.sendall((json.dumps(obj) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    return json.loads(buf.decode())


def ipc_ok(obj):
    r = ipc(obj)
    if r.get("ok") is not True:
        raise RuntimeError(f"daemon rejected {obj['cmd']}: {r}")
    return r


def configure(enabled=True, gains=None, preamp=0.0, fir=None):
    ipc_ok({"cmd": "set_enabled", "enabled": enabled})
    ipc_ok({"cmd": "set_bands", "gains_db": list(gains or [0.0] * 10)})
    ipc_ok({"cmd": "set_preamp", "gain_db": preamp})
    if fir:
        ipc_ok({"cmd": "set_fir", "taps": list(fir)})
    else:
        ipc_ok({"cmd": "clear_fir"})
    time.sleep(0.4)   # the control thread applies within ms; this is margin
    return ipc({"cmd": "get_state"})


# ── JACK rig ─────────────────────────────────────────────────────────────────

class Rig:
    """A player and a recorder client. Two clients rather than one so the
    graph is a straight line through eq-daemon, not a feedback cycle.

    These are Python clients on a one-vCPU guest, and now and then a graph
    cycle is skipped (a client's frame time jumps by two quanta; no xrun is
    reported). When both clients skip the same cycle nothing is lost -- the
    whole chain just runs a cycle later. When only one does, the take has
    lost a block: a recorder-only skip makes everything after it arrive one
    quantum early, which reads as up to 17 dB of error at high frequencies
    although the daemon's output was right. measure() compares the two
    clients' skipped cycles and retakes when they differ; `retakes` counts
    that, so a rig problem is reported, not hidden (LIVE_TEST_PLAN.md F11)."""

    MAX_RETAKES = 3

    def __init__(self):
        self.play_c = jack.Client("eq-test-play", no_start_server=True)
        self.rec_c = jack.Client("eq-test-rec", no_start_server=True)
        self.outs = [self.play_c.outports.register(f"out_{i}") for i in (1, 2)]
        self.ins = [self.rec_c.inports.register(f"in_{i}") for i in (1, 2)]
        self.sig, self.pos = None, 0
        self.rec, self.rpos = None, 0
        self.done = threading.Event()
        self.last = None
        self.xruns = 0
        self._ft = {"play": None, "rec": None}   # last cycle's frame time, per client
        self._skips = {"play": set(), "rec": set()}  # cycles skipped during a take
        self.armed = False
        self.slipped = False                      # one client lost a cycle in this take
        self.retakes = 0                          # takes discarded for that reason
        self.unreliable = 0                       # takes that slipped on every attempt
        self.play_c.set_process_callback(self._play)
        self.rec_c.set_process_callback(self._record)
        self.play_c.set_xrun_callback(self._xrun)
        self.rec_c.set_xrun_callback(self._xrun)
        self.play_c.activate()
        self.rec_c.activate()

    @property
    def fs(self):
        return int(self.play_c.samplerate)

    def _xrun(self, delay):
        self.xruns += 1

    def _note_skip(self, which, client, frames):
        """Remember the cycle if this client skipped one since its last call."""
        ft = client.last_frame_time
        prev, self._ft[which] = self._ft[which], ft
        if self.armed and prev is not None and (ft - prev) & 0xFFFFFFFF != frames:
            self._skips[which].add(ft)

    def _play(self, frames):
        self._note_skip("play", self.play_c, frames)
        sig = self.sig
        bufs = [p.get_array() for p in self.outs]
        n = 0 if sig is None else max(0, min(frames, len(sig) - self.pos))
        for c, b in enumerate(bufs):
            if n:
                b[:n] = sig[self.pos:self.pos + n, c]
            b[n:] = 0.0
        self.pos += n

    def _record(self, frames):
        self._note_skip("rec", self.rec_c, frames)
        rec = self.rec
        if rec is None or self.rpos >= len(rec):
            return
        n = min(frames, len(rec) - self.rpos)
        for c, p in enumerate(self.ins):
            rec[self.rpos:self.rpos + n, c] = p.get_array()[:n]
        self.rpos += n
        if self.rpos >= len(rec):
            self.done.set()

    def wire(self):
        ins = self.play_c.get_ports("eq-daemon:", is_audio=True, is_input=True)
        outs = self.play_c.get_ports("eq-daemon:", is_audio=True, is_output=True)
        if len(ins) != 2 or len(outs) != 2:
            raise RuntimeError(f"expected 2+2 eq-daemon ports, got {[p.name for p in ins + outs]}")
        for c in range(2):
            self.play_c.connect(self.outs[c], ins[c])
            self.rec_c.connect(outs[c], self.ins[c])
        return [p.name for p in ins], [p.name for p in outs]

    def measure(self, sig, tail_s=1.0, retake=True):
        """Play `sig`, return the recording. With retake=False the caller
        checks `slipped` and repeats whatever else the take involved."""
        if not retake:
            rec = self._take(sig, tail_s)
            self.last = (sig, rec)
            return rec
        for attempt in range(self.MAX_RETAKES + 1):
            rec = self._take(sig, tail_s)
            if not self.slipped:
                break
            if attempt < self.MAX_RETAKES:
                self.retakes += 1
        else:
            self.unreliable += 1      # every attempt lost a cycle: let it fail
        self.last = (sig, rec)        # kept for a failed scenario's evidence
        return rec

    def _take(self, sig, tail_s):
        fs = self.fs
        self.done.clear()
        for s in self._skips.values():
            s.clear()
        self.armed = True
        self.rpos = 0
        self.rec = np.zeros((len(sig) + int((tail_s + 0.5) * fs), 2), np.float32)
        time.sleep(0.1)               # recorder armed before the player starts
        self.pos = 0
        self.sig = sig
        if not self.done.wait(timeout=len(self.rec) / fs + 15):
            self.sig = None
            self.armed = False
            raise RuntimeError("recording timed out: is the graph running?")
        self.sig = None
        self.armed = False
        rec, self.rec = self.rec, None
        # A cycle skipped by one client only: a block was lost or repeated.
        self.slipped = bool(self._skips["play"] ^ self._skips["rec"])
        return rec

    def close(self):
        for c in (self.play_c, self.rec_c):
            c.deactivate()
            c.close()


# ── Signals and analysis ─────────────────────────────────────────────────────

def sweep_signal(fs, channels=(0, 1)):
    x = make_sweep(20.0, 20000.0, 6.0, fs) * AMP
    mono = np.concatenate([np.zeros(fs // 2), x, np.zeros(fs)]).astype(np.float32)
    sig = np.zeros((len(mono), 2), np.float32)
    for c in channels:
        sig[:, c] = mono
    return sig


def grid_for(fs):
    return np.geomspace(F_LO, min(F_HI, 0.45 * fs), 400)


def eq_db(freqs, fs, gains, preamp=0.0, fir=None):
    db = preamp + evaluate_eq_response_db(freqs, BANDS, gains, Q, fs)
    if fir:
        w = 2 * np.pi * np.asarray(freqs) / fs
        h = np.abs(np.exp(-1j * np.outer(w, np.arange(len(fir)))) @ np.asarray(fir))
        db = db + 20 * np.log10(np.maximum(h, 1e-12))
    return db


def filters_db(freqs, fs, filters, preamp=0.0):
    """CurveGen's model of a filter list (curvegen.layers, the RBJ formulas
    DSP/FilterBank.cpp copies); disabled filters contribute nothing."""
    from curvegen.layers import filter_response_db
    freqs = np.asarray(freqs, float)
    return preamp + sum((filter_response_db(freqs, f, fs) for f in filters), np.zeros(len(freqs)))


def scoped_db(freqs, fs, filters, preamp=0.0, channel_gains=(), c=0):
    """filters_db for channel `c` of a per-channel list: the filters whose
    "channels" include it (or that have none), then its channel gain."""
    mine = [f for f in filters if c in f.get("channels", [c])]
    return filters_db(freqs, fs, mine, preamp) + (channel_gains[c] if c < len(channel_gains) else 0.0)


def compare(rec, sig, fs, expected_fn, tolerance, by_channel=False):
    """Per channel: max |measured - expected| over 30 Hz-16 kHz, and band table.
    With `by_channel`, expected_fn(freqs, c) gives each channel its own curve."""
    grid = grid_for(fs)
    out = []
    for c in range(2):
        want = (lambda f: expected_fn(f, c)) if by_channel else expected_fn
        meas = transfer_db(rec[:, c].astype(float), sig[:, c].astype(float), fs, grid)
        err = meas - want(grid)
        band = np.array([f for f in REPORT_HZ if f < 0.45 * fs], float)
        out.append({
            "channel": "LR"[c],
            "max_abs_err_db": float(np.max(np.abs(err))),
            "rms_err_db": float(np.sqrt(np.mean(err ** 2))),
            "pass": bool(np.max(np.abs(err)) <= tolerance),
            "bands_hz": band.tolist(),
            "measured_db": transfer_db(rec[:, c].astype(float), sig[:, c].astype(float), fs, band).round(3).tolist(),
            "expected_db": np.round(want(band), 3).tolist(),
        })
    return out


def bit_exact(rec, sig):
    """Integer delay by cross-correlation, then the largest sample difference."""
    a, b = sig[:, 0].astype(float), rec[:, 0].astype(float)
    n = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    xc = np.fft.irfft(np.fft.rfft(b, n) * np.conj(np.fft.rfft(a, n)), n)
    d = int(np.argmax(xc[: len(b)]))
    seg = rec[d:d + len(sig)]
    if len(seg) < len(sig):
        return d, float("inf")
    return d, float(np.max(np.abs(seg - sig)))


def peak_dbfs(x):
    return float(20 * np.log10(np.max(np.abs(x)) + 1e-30))


# ── Scenarios ────────────────────────────────────────────────────────────────

def run(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    results = {"pipewire": subprocess.run(["pipewire", "--version"], capture_output=True,
                                          text=True).stdout.strip(), "scenarios": []}

    def record(name, ok, **detail):
        if not ok and rig is not None and rig.last is not None:
            # The band table rarely says *why*; the samples do (a dropout,
            # a reconfiguration mid-sweep). Keep what was played and heard.
            evidence = out / f"{name.split()[0]}-fail.npz"
            np.savez_compressed(evidence, sig=rig.last[0], rec=rig.last[1], fs=rig.fs)
            detail["evidence"] = evidence.name
        if rig is not None:
            rig.last = None           # evidence is only ever this scenario's own
        results["scenarios"].append({"name": name, "pass": bool(ok), **detail})
        print(f"\n[{'PASS' if ok else 'FAIL'}] {name}")
        for k, v in detail.items():
            if k != "channels":
                print(f"    {k}: {v}")
        for ch in detail.get("channels", []):
            print(f"    [{ch['channel']}] max|err| {ch['max_abs_err_db']:.4f} dB, "
                  f"RMS {ch['rms_err_db']:.4f} dB")
            print("        Hz     " + "".join(f"{f:>8.0f}" for f in ch["bands_hz"]))
            print("        meas   " + "".join(f"{v:>+8.2f}" for v in ch["measured_db"]))
            print("        expect " + "".join(f"{v:>+8.2f}" for v in ch["expected_db"]))

    log = open(out / "eq-daemon.log", "w")
    daemon = subprocess.Popen([args.daemon], stdout=log, stderr=subprocess.STDOUT)
    rig = None
    try:
        t0 = time.time()
        while not os.path.exists(SOCK) and time.time() - t0 < 10:
            time.sleep(0.1)
        rig = Rig()
        while time.time() - t0 < 15 and len(rig.play_c.get_ports("eq-daemon:", is_audio=True)) < 4:
            time.sleep(0.2)
        ports_in, ports_out = rig.wire()
        fs = rig.fs
        record("L5.3a node appears and wires", True, sample_rate=fs,
               inputs=ports_in, outputs=ports_out,
               state=ipc({"cmd": "get_state"}))

        tol = args.tolerance
        sig = sweep_signal(fs)

        # Bypass must be a plain copy: identical samples, not just a flat curve.
        configure(enabled=False, gains=TEST_GAINS)
        rec = rig.measure(sig)
        d, diff = bit_exact(rec, sig)
        ch = compare(rec, sig, fs, lambda f: np.zeros_like(f), tol)
        record("L5.3b bypass is bit-exact", diff == 0.0 and all(c["pass"] for c in ch),
               latency_samples=d, max_sample_diff=diff, channels=ch)

        configure(enabled=True)
        rec = rig.measure(sig)
        ch = compare(rec, sig, fs, lambda f: np.zeros_like(f), tol)
        record("L5.3c enabled, flat curve", all(c["pass"] for c in ch), channels=ch)

        configure(gains=TEST_GAINS)
        rec = rig.measure(sig)
        ch = compare(rec, sig, fs, lambda f: eq_db(f, fs, TEST_GAINS), tol)
        record("L5.4a set_bands: 10-band curve", all(c["pass"] for c in ch),
               gains_db=TEST_GAINS, peak_dbfs=round(peak_dbfs(rec), 2), channels=ch)

        configure(gains=TEST_GAINS, preamp=-6.0)
        rec = rig.measure(sig)
        ch = compare(rec, sig, fs, lambda f: eq_db(f, fs, TEST_GAINS, -6.0), tol)
        record("L5.4b set_preamp -6 dB", all(c["pass"] for c in ch), channels=ch)

        configure(gains=TEST_GAINS, fir=FIR_TAPS)
        rec = rig.measure(sig)
        ch = compare(rec, sig, fs, lambda f: eq_db(f, fs, TEST_GAINS, fir=FIR_TAPS), tol)
        record("L5.4c set_fir (FIR then IIR)", all(c["pass"] for c in ch), taps=FIR_TAPS,
               fir_length=ipc({"cmd": "get_state"}).get("fir_length"), channels=ch)

        configure(gains=TEST_GAINS)
        rec = rig.measure(sig)
        ch = compare(rec, sig, fs, lambda f: eq_db(f, fs, TEST_GAINS), tol)
        record("L5.4d clear_fir restores IIR-only", all(c["pass"] for c in ch), channels=ch)

        # Channel isolation: L in -> L out only, then R.
        iso = {}
        for c in (0, 1):
            s1 = sweep_signal(fs, channels=(c,))
            rec = rig.measure(s1)
            iso["LR"[c] + "->" + "LR"[1 - c]] = round(peak_dbfs(rec[:, 1 - c]), 1)
            iso["LR"[c] + "->" + "LR"[c]] = round(peak_dbfs(rec[:, c]), 1)
        record("L5.4e channel isolation (no crosstalk)",
               all(v < -200 for k, v in iso.items() if k[0] != k[-1]), peak_dbfs=iso)

        # These three are independent of each other: a bug in one must not
        # hide the others' results (or the clean-exit check below).
        for name, fn in (("L5.4f CurveGen preset via eq-curvegen send",
                          lambda: curvegen_e2e(rig, fs, tol, out, record)),
                         ("L5.4g live set_bands under audio (28 flips)",
                          lambda: live_update(rig, fs, record)),
                         ("L5.4i set_filters: PK / LSC / HSC list",
                          lambda: set_filters_scenario(rig, fs, tol, record)),
                         ("L5.4j EQ project via layers --preset + send",
                          lambda: layers_e2e(rig, fs, tol, out, record)),
                         ("L5.4k curve layer as a FIR via layers --preset + send",
                          lambda: curve_layer_e2e(rig, fs, tol, out, record)),
                         ("L5.4l every filter type via layers --preset + send",
                          lambda: filter_types_e2e(rig, fs, tol, out, record)),
                         ("L5.4m set_filters per channel: channels + channel_gains_db",
                          lambda: per_channel_scenario(rig, fs, tol, record)),
                         ("L5.4n per-speaker correction via eqapo --preset + send",
                          lambda: per_speaker_e2e(rig, fs, tol, out, record)),
                         ("L5.4h graph rate change to 44.1 kHz",
                          lambda: rate_change(rig, record, tol))):
            try:
                fn()
            except Exception:
                record(name, False, error=traceback.format_exc(limit=4).strip().splitlines())

        results["xruns"] = rig.xruns
        results["rig_retakes"] = rig.retakes
        results["rig_unreliable_takes"] = rig.unreliable
    finally:
        if rig:
            rig.close()
            rig = None
        daemon.send_signal(signal.SIGINT)
        try:
            daemon.wait(10)
        except subprocess.TimeoutExpired:
            daemon.kill()
        log.close()
        results["daemon_exit"] = daemon.returncode

    ok = all(s["pass"] for s in results["scenarios"])
    record("daemon exits cleanly on SIGINT", results["daemon_exit"] == 0,
           exit_code=results["daemon_exit"])
    ok = ok and results["daemon_exit"] == 0
    (out / "pw_live_test.json").write_text(json.dumps(results, indent=2))
    print(f"\n{'PASS' if ok else 'FAIL'}: "
          f"{sum(s['pass'] for s in results['scenarios'])}/{len(results['scenarios'])} scenarios, "
          f"{results.get('xruns', '?')} xruns, "
          f"{results.get('rig_retakes', '?')} rig retakes (a test client missed a cycle)")
    return 0 if ok else 1


def curvegen_e2e(rig, fs, tol, out, record):
    """CurveGen -> preset -> `eq-curvegen send` -> daemon, against a known room."""
    import scipy.io.wavfile as wav
    from scipy.signal import lfilter

    room = [(62.5, 4.0, 8.0), (125.0, 1.0, 5.0), (2000.0, 1.0, -6.0), (8000.0, 2.0, 3.0)]
    ir = np.zeros(16384)
    ir[2048] = 1.0
    for fc, q, g in room:
        b0, b1, b2, a1, a2 = _peaking_biquad_coeffs(fc, q, g, fs)
        ir = lfilter([b0, b1, b2], [1.0, a1, a2], ir)
    room_wav, preset = out / "room.wav", out / "preset.json"
    wav.write(room_wav, fs, ir.astype(np.float32))
    cli = [sys.executable, "-m", "curvegen.cli"]
    env = dict(os.environ, PYTHONPATH=str(REPO / "CurveGen"))
    m = subprocess.run([*cli, "measure", "--input", str(room_wav), "--ir", "--output", str(preset),
                        "--name", "vm-room"], capture_output=True, text=True, env=env)
    s = subprocess.run([*cli, "send", "--preset", str(preset)], capture_output=True, text=True, env=env)
    if m.returncode or s.returncode:
        record("L5.4f CurveGen preset via eq-curvegen send", False,
               stderr=(m.stderr + s.stderr)[-800:])
        return
    from curvegen import export
    gains, pre = export.preset_to_gains(export.read_preset(str(preset)))
    gains, pre = [float(g) for g in gains], float(pre)
    time.sleep(0.4)
    sig = sweep_signal(fs)
    rec = rig.measure(sig)
    ch = compare(rec, sig, fs, lambda f: eq_db(f, fs, gains, pre), tol)

    # What the correction does to the room, as delivered by the daemon.
    grid = np.geomspace(40, 16000, 300)
    room_db = sum(evaluate_eq_response_db(grid, [fc], [g], q, fs) for fc, q, g in room)
    eq_meas = transfer_db(rec[:, 0].astype(float), sig[:, 0].astype(float), fs, grid) - pre
    resid = room_db + eq_meas

    def dev(x):
        return float(np.sqrt(np.mean((x - x.mean()) ** 2)))

    record("L5.4f CurveGen preset via eq-curvegen send", all(c["pass"] for c in ch),
           preset_gains_db=gains, preset_preamp_db=pre,
           room_rms_dev_db=round(dev(room_db), 2), corrected_rms_dev_db=round(dev(resid), 2),
           send_output=s.stdout.strip().splitlines(), channels=ch)


def set_filters_scenario(rig, fs, tol, record):
    """A free filter list replaces the 10 bands; set_bands then takes over again."""
    name = "L5.4i set_filters: PK / LSC / HSC list"
    configure()
    ipc_ok({"cmd": "set_filters", "filters": TEST_FILTERS})
    time.sleep(0.4)
    state = ipc({"cmd": "get_state"})
    sig = sweep_signal(fs)
    rec = rig.measure(sig)
    ch = compare(rec, sig, fs, lambda f: filters_db(f, fs, TEST_FILTERS), tol)
    back = configure(gains=TEST_GAINS)
    ok = (all(c["pass"] for c in ch) and state.get("curve") == "filters"
          and len(state.get("filters", [])) == len(TEST_FILTERS)
          and back.get("curve") == "bands" and back.get("filters") == [])
    record(name, ok, filters=TEST_FILTERS, state_curve=state.get("curve"),
           state_filters=len(state.get("filters", [])), after_set_bands=back.get("curve"),
           peak_dbfs=round(peak_dbfs(rec), 2), channels=ch)


CHANNEL_FILTERS = [
    {"type": "PK", "fc": 1000.0, "q": 2.0, "gain_db": 6.0, "channels": [0]},
    {"type": "LP", "fc": 4000.0, "q": 0.7071, "gain_db": 0.0, "channels": [1]},
    {"type": "LSC", "fc": 100.0, "q": 0.7, "gain_db": 3.0},
]
CHANNEL_GAINS = [0.0, -4.0]


def per_channel_scenario(rig, fs, tol, record):
    """Equalizer APO's Channel: scoping in the engine: a filter on L only, a
    low-pass on R only, a shelf on both, and R trimmed 4 dB."""
    name = "L5.4m set_filters per channel: channels + channel_gains_db"
    configure()
    ipc_ok({"cmd": "set_filters", "filters": CHANNEL_FILTERS, "channel_gains_db": CHANNEL_GAINS})
    time.sleep(0.4)
    state = ipc({"cmd": "get_state"})
    sig = sweep_signal(fs)
    rec = rig.measure(sig)
    ch = compare(rec, sig, fs, lambda f, c: scoped_db(f, fs, CHANNEL_FILTERS, 0.0, CHANNEL_GAINS, c),
                 tol, by_channel=True)
    got = [f.get("channels") for f in state.get("filters", [])]
    ok = (all(c["pass"] for c in ch) and state.get("curve") == "filters"
          and got == [[0], [1], None] and state.get("channel_gains_db") == CHANNEL_GAINS)
    record(name, ok, filters=CHANNEL_FILTERS, channel_gains_db=CHANNEL_GAINS,
           state_channels=got, state_channel_gains_db=state.get("channel_gains_db"), channels=ch)


def per_speaker_e2e(rig, fs, tol, out, record):
    """A different room per speaker -> `eq-curvegen eqapo --channel-input
    R=... --channel-input L=... --match-channels --preset` -> `send` -> the
    daemon, measured per channel against the preset and against the
    Equalizer APO config written with it (loopback.parse_eqapo)."""
    import scipy.signal as sg
    from scipy.io import wavfile
    from curvegen import export
    from loopback import expected_db, parse_eqapo
    name = "L5.4n per-speaker correction via eqapo --preset + send"

    def room(defects, level_db):
        ir = np.zeros(16384)
        ir[0] = 1.0
        for fc, q, g in defects:
            b0, b1, b2, a1, a2 = _peaking_biquad_coeffs(fc, q, g, fs)
            ir = sg.lfilter([b0, b1, b2], [1.0, a1, a2], ir)
        ir = np.concatenate([np.zeros(120), ir])[:16384]
        return (ir / np.max(np.abs(ir)) * 10 ** (level_db / 20)).astype(np.float32)

    left, right = out / "room_L.wav", out / "room_R.wav"
    wavfile.write(str(left), fs, room([(70.0, 5.0, 9.0)], -2.0))
    wavfile.write(str(right), fs, room([(3000.0, 2.0, -7.0)], 0.0))
    cfg, preset = out / "per_speaker.txt", out / "per_speaker_engine.json"
    configure()
    cli = [sys.executable, "-m", "curvegen.cli"]
    env = dict(os.environ, PYTHONPATH=str(REPO / "CurveGen"))
    r = subprocess.run([*cli, "eqapo", "--channel-input", f"R={right}", "--channel-input", f"L={left}",
                        "--ir", "--match-channels", "--output", str(cfg), "--preset", str(preset)],
                       capture_output=True, text=True, env=env)
    s = subprocess.run([*cli, "send", "--preset", str(preset)], capture_output=True, text=True, env=env)
    if r.returncode or s.returncode:
        record(name, False, stderr=(r.stderr + s.stderr)[-800:], stdout=s.stdout[-400:])
        return
    data = export.read_preset(str(preset))
    filters, pre = export.preset_to_filters(data)
    gains = export.preset_to_channel_gains(data)
    time.sleep(0.4)
    state = ipc({"cmd": "get_state"})
    sig = sweep_signal(fs)
    rec = rig.measure(sig)
    ch = compare(rec, sig, fs, lambda f, c: scoped_db(f, fs, filters, pre, gains, c), tol, by_channel=True)
    eqapo = parse_eqapo(str(cfg), 2)
    grid = grid_for(fs)
    vs_eqapo = [float(np.max(np.abs(transfer_db(rec[:, c].astype(float), sig[:, c].astype(float), fs, grid)
                                    - expected_db(eqapo[c], grid, fs)))) for c in (0, 1)]
    ok = (all(c["pass"] for c in ch) and max(vs_eqapo) <= tol
          and len(state.get("filters", [])) == len(filters)
          and state.get("channel_gains_db") == [round(g, 2) for g in gains])
    record(name, ok, filters=len(filters),
           per_channel=[sum(1 for f in filters if f.get("channels") == [c]) for c in (0, 1)],
           channel_gains_db=gains, preamp_db=pre,
           max_err_vs_eqapo_config_db=[round(v, 4) for v in vs_eqapo],
           send_output=s.stdout.strip().splitlines(), channels=ch)


def layers_e2e(rig, fs, tol, out, record):
    """The GUI's EQ tab, minus the GUI: an EQ project (auto + 31-band ISO
    graphic + user shelves) -> `eq-curvegen layers --preset` (version 2) ->
    `eq-curvegen send` (set_filters) -> the daemon, measured."""
    from curvegen import export, layers
    name = "L5.4j EQ project via layers --preset + send"
    p = layers.new_project(fs, 31)
    p["auto"]["filters"] = [layers.make_filter("PK", 90, 5, -6.0), layers.make_filter("PK", 1800, 3, -4.0),
                            layers.make_filter("PK", 2500, 2, -3.0, enabled=False)]
    p["graphic"]["gains_db"][layers.ISO_BANDS[31].index(1000)] = 2.0
    p["graphic"]["gains_db"][layers.ISO_BANDS[31].index(8000)] = -1.5
    p["user"]["filters"] = [layers.make_filter("LSC", 80, 0.7, 3.0), layers.make_filter("HSC", 9000, 0.7, -2.0)]
    send_project(rig, fs, tol, out, record, name, p, "eq_project")


def filter_types_e2e(rig, fs, tol, out, record):
    """Every type an EQ project's user layer takes (curvegen/filters.py):
    the eight engine biquads, corner shelves by slope, and Butterworth
    LP / HP at 24 and 48 dB/oct -- expanded by `layers --preset` into the
    biquads Equalizer APO would build, sent with set_filters, measured."""
    from curvegen import layers
    name = "L5.4l every filter type via layers --preset + send"
    p = layers.new_project(fs, 31)
    p["graphic"]["enabled"] = False
    p["user"]["filters"] = [
        layers.make_filter("HP", 25, 0.7071, slope_db=24),
        layers.make_filter("LS", 120, 1, 5.0, slope_db=12),
        layers.make_filter("PK", 1000, 2, -3.0),
        layers.make_filter("NO", 3150, 4),
        layers.make_filter("BP", 2000, 0.4),
        layers.make_filter("AP", 500, 0.7),
        layers.make_filter("HS", 6000, 1, -4.0, slope_db=6),
        layers.make_filter("LP", 0.4 * fs, 0.7071, slope_db=48),
        layers.make_filter("LSC", 60, 0.7, 1.5),
        layers.make_filter("HSC", 12000, 0.7, 6.0, enabled=False),
    ]
    send_project(rig, fs, tol, out, record, name, p, "filter_types")


def send_project(rig, fs, tol, out, record, name, p, stem):
    """Save `p`, `eq-curvegen layers --preset` it, `send` it, measure the
    daemon against both the preset and what the EQ tab draws."""
    from curvegen import export, layers
    proj, preset = out / f"{stem}.json", out / f"{stem}_engine.json"
    layers.save_project(p, str(proj))
    configure()
    cli = [sys.executable, "-m", "curvegen.cli"]
    env = dict(os.environ, PYTHONPATH=str(REPO / "CurveGen"))
    r = subprocess.run([*cli, "layers", "--project", str(proj), "--preset", str(preset)],
                       capture_output=True, text=True, env=env)
    s = subprocess.run([*cli, "send", "--preset", str(preset)], capture_output=True, text=True, env=env)
    if r.returncode or s.returncode:
        record(name, False, stderr=(r.stderr + s.stderr)[-800:], stdout=s.stdout[-400:])
        return
    filters, pre = export.preset_to_filters(export.read_preset(str(preset)))
    time.sleep(0.4)
    state = ipc({"cmd": "get_state"})
    sig = sweep_signal(fs)
    rec = rig.measure(sig)
    ch = compare(rec, sig, fs, lambda f: filters_db(f, fs, filters, pre), tol)
    # The preset is the project's chain, rounded for the file: the daemon
    # delivers what the EQ tab draws (layers.total_response_db) too.
    grid = grid_for(fs)
    drawn = layers.total_response_db(p, grid) + layers.preamp_db(p)
    meas = transfer_db(rec[:, 0].astype(float), sig[:, 0].astype(float), fs, grid)
    vs_drawn = float(np.max(np.abs(meas - drawn)))
    record(name, all(c["pass"] for c in ch) and vs_drawn <= tol and state.get("curve") == "filters"
           and len(state.get("filters", [])) == len(filters),
           filters=len(filters), active=sum(f["enabled"] for f in filters), preamp_db=pre,
           types=sorted({f["type"] for f in filters}),
           max_err_vs_project_db=round(vs_drawn, 4), send_output=s.stdout.strip().splitlines(),
           channels=ch)


def curve_layer_e2e(rig, fs, tol, out, record):
    """The EQ project's curve layer (frequency / gain points) -> `layers
    --preset` (a version-2 preset with a minimum-phase FIR) -> `send`
    (set_filters + set_fir) -> the daemon, measured. Then the same project
    at another rate: `send` must refuse it and leave the daemon alone."""
    from curvegen import export, fir, layers
    name = "L5.4k curve layer as a FIR via layers --preset + send"
    points = [[20.0, 6.0], [60.0, 6.0], [100.0, -4.0], [200.0, 0.0], [1000.0, 0.0],
              [3000.0, 3.0], [8000.0, -6.0], [16000.0, -10.0]]
    p = layers.new_project(fs, 31)
    p["user"]["filters"] = [layers.make_filter("PK", 1000, 2, 3.0)]
    p["curve"] = {"enabled": True, "name": "vm-curve", "points": points}
    proj, preset = out / "curve_project.json", out / "curve_engine.json"
    layers.save_project(p, str(proj))
    configure()
    cli = [sys.executable, "-m", "curvegen.cli"]
    env = dict(os.environ, PYTHONPATH=str(REPO / "CurveGen"))
    r = subprocess.run([*cli, "layers", "--project", str(proj), "--preset", str(preset)],
                       capture_output=True, text=True, env=env)
    s = subprocess.run([*cli, "send", "--preset", str(preset)], capture_output=True, text=True, env=env)
    if r.returncode or s.returncode:
        record(name, False, stderr=(r.stderr + s.stderr)[-800:], stdout=s.stdout[-400:])
        return
    data = export.read_preset(str(preset))
    filters, pre = export.preset_to_filters(data)
    taps, fir_sr = export.preset_to_fir(data)
    time.sleep(0.4)
    state = ipc({"cmd": "get_state"})
    sig = sweep_signal(fs)
    rec = rig.measure(sig)
    # Bit-level: the daemon runs exactly these taps and filters.
    ch = compare(rec, sig, fs, lambda f: filters_db(f, fs, filters, pre) + fir.fir_response_db(taps, f, fs), tol)
    # Design: those taps deliver the curve the EQ tab draws (the ideal
    # log-f interpolation), to within the FIR's resolution at its corners.
    grid = grid_for(fs)
    drawn = layers.total_response_db(p, grid) + layers.preamp_db(p)
    meas = transfer_db(rec[:, 0].astype(float), sig[:, 0].astype(float), fs, grid)
    vs_drawn = float(np.max(np.abs(meas - drawn)))
    design_tol = 0.3
    # Wrong rate: the same project designed for another rate is refused, nothing changes.
    other = 44100 if fs != 44100 else 48000
    p["sample_rate"] = other
    proj2, preset2 = out / "curve_project_other_rate.json", out / "curve_engine_other_rate.json"
    layers.save_project(p, str(proj2))
    configure()
    r2 = subprocess.run([*cli, "layers", "--project", str(proj2), "--preset", str(preset2)],
                        capture_output=True, text=True, env=env)
    s2 = subprocess.run([*cli, "send", "--preset", str(preset2)], capture_output=True, text=True, env=env)
    after = ipc({"cmd": "get_state"})
    refused = r2.returncode == 0 and s2.returncode == 1 and after.get("fir_length") == 0         and after.get("curve") == "bands"
    record(name, all(c["pass"] for c in ch) and vs_drawn <= design_tol and fir_sr == fs
           and state.get("fir_length") == len(taps) and state.get("curve") == "filters" and refused,
           taps=len(taps), fir_sample_rate=fir_sr, state_fir_length=state.get("fir_length"),
           max_err_vs_project_db=round(vs_drawn, 4), design_tolerance_db=design_tol,
           other_rate=other, other_rate_refused=refused, other_rate_send=s2.stdout.strip().splitlines(),
           send_output=s.stdout.strip().splitlines(), channels=ch)


def live_update(rig, fs, record):
    """Flip between two curves every 250 ms under a 1 kHz tone: no dropouts,
    no NaN, no xruns, and the level really does track the curve."""
    configure(gains=TEST_GAINS)
    n = int(8.0 * fs)
    tone = (AMP * np.sin(2 * np.pi * 1000.0 * np.arange(n) / fs)).astype(np.float32)
    sig = np.zeros((n + fs, 2), np.float32)
    sig[fs // 2:fs // 2 + n, 0] = tone
    sig[fs // 2:fs // 2 + n, 1] = tone
    xr0 = rig.xruns

    # A retake has to repeat the flips too, so this scenario runs its own.
    for attempt in range(Rig.MAX_RETAKES + 1):
        stop = threading.Event()
        flips = []

        def flipper():
            time.sleep(0.8)
            k = 0
            while not stop.is_set() and k < 28:
                ipc_ok({"cmd": "set_bands", "gains_db": ALT_GAINS if k % 2 == 0 else TEST_GAINS})
                flips.append(time.time())
                k += 1
                time.sleep(0.25)

        th = threading.Thread(target=flipper, daemon=True)
        th.start()
        rec = rig.measure(sig, retake=False)
        stop.set()
        th.join()
        if not rig.slipped:
            break
        if attempt < Rig.MAX_RETAKES:
            rig.retakes += 1
            configure(gains=TEST_GAINS)
    else:
        rig.unreliable += 1

    x = rec[:, 0].astype(float)
    on = np.flatnonzero(np.abs(x) > 1e-4)
    seg = x[on[0] + fs // 10:on[-1] - fs // 10] if len(on) else x[:0]
    zero_run = 0
    run = 0
    for z in (seg == 0.0):
        run = run + 1 if z else 0
        zero_run = max(zero_run, run)
    win = fs // 20
    lv = 20 * np.log10(np.sqrt(np.mean(seg[: len(seg) // win * win].reshape(-1, win) ** 2, axis=1)) + 1e-30)
    want = [20 * np.log10(AMP / np.sqrt(2)) + float(eq_db([1000.0], fs, g)[0]) for g in (TEST_GAINS, ALT_GAINS)]
    near = np.min(np.abs(lv[:, None] - np.array(want)[None, :]), axis=1) < 0.2
    hits = [int(np.sum(np.abs(lv - w) < 0.2)) for w in want]
    ok = (np.all(np.isfinite(x)) and zero_run < 32 and rig.xruns == xr0
          and near.mean() > 0.8 and min(hits) > 5)
    record("L5.4g live set_bands under audio (28 flips)", ok,
           flips=len(flips), longest_zero_run=zero_run, new_xruns=rig.xruns - xr0,
           expected_levels_dbfs=[round(w, 2) for w in want],
           windows_at_a_level=f"{near.mean():.0%} of {len(lv)}", windows_per_level=hits)


def rate_change(rig, record, tol):
    """Force the graph to 44.1 kHz: the daemon must re-Prepare (control thread
    + reconfiguration handshake) and redesign the curve at the new rate."""
    meta = ["pw-metadata", "-n", "settings", "0", "clock.force-rate"]
    # A FIR designed for the current rate (a unit impulse: audibly nothing).
    # It must not survive the rate change: taps carry no rate, so replaying
    # them at 44.1 kHz would be a different filter.
    fir_rate0 = int(configure(gains=TEST_GAINS, fir=[1.0, 0.0, 0.0, 0.0]).get("sample_rate") or 0)
    subprocess.run([*meta, "44100"], capture_output=True)
    try:
        t0 = time.time()
        while rig.fs != 44100 and time.time() - t0 < 5:
            time.sleep(0.1)
        fs = rig.fs
        t1, fstate = time.time(), {}
        while time.time() - t1 < 3:
            fstate = ipc({"cmd": "get_state"})
            if int(fstate.get("sample_rate") or 0) == fs:
                break
            time.sleep(0.1)
        fir_info = fstate.get("fir") or {}
        fir_dropped = (fstate.get("fir_length") == 0
                       and fir_info.get("taps") == 0
                       and int(fir_info.get("dropped_for_rate") or 0) == fir_rate0 != fs)
        configure(gains=TEST_GAINS)
        # The daemon picks the new graph rate up from the clock and re-prepares
        # on its control thread (<= 200 ms); get_state reports the rate it has
        # actually applied, so wait for that rather than racing it.
        t1, state = time.time(), {}
        while time.time() - t1 < 3:
            state = ipc({"cmd": "get_state"})
            if int(state.get("sample_rate") or 0) == fs:
                break
            time.sleep(0.1)
        t_apply = time.time() - t1
        sig = sweep_signal(fs)
        rec = rig.measure(sig)
        ch = compare(rec, sig, fs, lambda f: eq_db(f, fs, TEST_GAINS), tol)
        ch48 = compare(rec, sig, fs, lambda f: eq_db(f, 48000, TEST_GAINS), tol)
        applied = int(state.get("sample_rate") or 0)
        record("L5.4h graph rate change to 44.1 kHz",
               fs == 44100 and applied == fs and all(c["pass"] for c in ch)
               and fir_dropped,
               graph_rate=fs, daemon_reported_rate=applied,
               fir_designed_for=fir_rate0, fir_state_after=fir_info,
               seconds_to_apply=round(t_apply, 2),
               err_vs_48k_design_db=round(max(c["max_abs_err_db"] for c in ch48), 3),
               channels=ch)
    finally:
        subprocess.run([*meta, "0"], capture_output=True)
        time.sleep(1.0)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--daemon", required=True, help="Path to the eq-daemon binary")
    ap.add_argument("--out", required=True, help="Results directory")
    ap.add_argument("--tolerance", type=float, default=0.05,
                    help="Max |measured - model| in dB (default 0.05: digital path)")
    sys.exit(run(ap.parse_args()))
