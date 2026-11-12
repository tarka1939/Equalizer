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

This answers "is the curve in the live audio path exactly what CurveGen's model
says it is?" -- the question an acoustic measurement can only answer to ~1 dB.
It does not replace one: it says nothing about speakers or the room.

Anything else playing on the endpoint is mixed into the loopback. Keep it quiet
during a measurement; the pre-roll check below flags it if not.

Every take is checked before it is used, and retaken if it is not clean: a
capture buffer WASAPI reports as dropped ("data discontinuity"), a stretch of
digital silence inside the sweep (a render underrun, or soundcard padding a
late read with zeros), or a recording that stops before the sweep does. By
default two clean takes must also agree, which catches whatever those checks
miss. On a busy machine or a VM that is the difference between a measurement
and noise (LIVE_TEST_PLAN.md F13); on an idle desktop the first two takes pass.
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
import warnings

import numpy as np

from sweep import make_sweep

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from curvegen.response import evaluate_eq_response_db  # noqa: E402

DUR, F1, F2 = 6.0, 20.0, 20000.0
F_LO, F_HI = 30.0, 16000.0          # comparison range, clear of the sweep's fades
REPORT_HZ = [31.25, 62.5, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
BUFFER_SEC = 0.2      # WASAPI buffer for both streams; soundcard's default is one
                      # 10 ms device period, which a stalled Python thread overruns
GAP_SAMPLES = 32      # exact-zero run inside the sweep that marks lost samples
AGREE_DB = 0.02       # two clean takes of a digital path agree far closer than this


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

def record_loopback(spk, loop, sig, sr, channels=2):
    """Play `sig` (frames x channels) on `spk` while recording its loopback.

    The player gets a second of extra silence beyond what is recorded: WASAPI
    delivers loopback packets only while something is rendering, so the
    recorder must finish before the player stops or it can wait forever.
    """
    tail = np.zeros((sr, channels), dtype=np.float32)
    playback = np.vstack([sig, tail])
    block = int(BUFFER_SEC * sr)
    with loop.recorder(samplerate=sr, channels=channels, blocksize=block) as rec, \
            spk.player(samplerate=sr, channels=channels, blocksize=block) as ply:
        t = threading.Thread(target=ply.play, args=(playback,), daemon=True)
        t.start()
        data = rec.record(numframes=len(sig) + sr // 2)
        t.join()
    return np.asarray(data, dtype=np.float64)


def take(spk, loop, sig, sr):
    """One recording, plus how many capture discontinuities WASAPI reported.

    soundcard turns AUDCLNT_BUFFERFLAGS_DATA_DISCONTINUITY into a warning and
    carries on: the samples that overflowed the buffer are simply missing.
    """
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        rec = record_loopback(spk, loop, sig, sr)
    return rec, sum("discontinuity" in str(w.message) for w in caught)


def take_defects(rec, sr, discontinuities=0):
    """Why this take cannot be trusted; empty if it can.

    A digital path cannot produce a run of exact zeros in the middle of a
    sweep, so one means samples were lost on the way: the player missed its
    buffer (the engine renders silence), or soundcard's recorder waited longer
    than four device periods and padded the wait with zeros while the real
    data queued behind them. Either stretches the timeline, which no filter
    does.
    """
    why = []
    if discontinuities:
        why.append(f"{discontinuities} capture discontinuities")
    loud = np.flatnonzero(np.max(np.abs(rec), axis=1) > 1e-5)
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


def pick_take(record, response, sr, takes=2, max_takes=8, log=print):
    """Record until a take can be trusted; return it, or None.

    `record()` returns (recording, discontinuities); `response(recording)`
    the transfer function it measures. A take with defects is discarded.
    With takes=2, a clean take is used only once its response matches an
    earlier clean take's to AGREE_DB, so a corruption the defect checks
    cannot see would have to repeat itself exactly to get through.
    """
    clean = []
    for n in range(1, max_takes + 1):
        rec, disc = record()
        why = take_defects(rec, sr, disc)
        if why:
            log(f"  take {n}: discarded, {'; '.join(why)}")
            continue
        h = response(rec)
        diff = min((float(np.max(np.abs(h - h0))) for h0 in clean), default=None)
        clean.append(h)
        if takes == 1 or (diff is not None and diff <= AGREE_DB):
            log(f"  take {n}: clean" +
                ("" if diff is None else f", agrees with an earlier take to {diff:.3f} dB"))
            return rec
        log(f"  take {n}: clean" +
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
_FILTER = re.compile(r"^\s*Filter(?:\s+\d+)?:\s*ON\s+PK\s+Fc\s+([\d.]+)\s*Hz\s+"
                     r"Gain\s+([-+\d.]+)\s*dB\s+Q\s+([\d.]+)", re.I)
_CHANNEL = re.compile(r"^\s*Channel:\s*(.+?)\s*$", re.I)
_CH_INDEX = {"L": 0, "R": 1}


def parse_eqapo(path, n_channels=2):
    """Per-channel (preamp_db, [(fc, gain, q), ...]) from a config file.

    Covers what CurveGen emits: Preamp, PK filters and Channel scoping. Both
    Preamp and Filter are scoped by the current Channel selection, exactly as
    Equalizer APO scopes them -- the property test_eqapo_multichannel.py pins
    textually and this tool checks in the live engine. Any other command is
    reported, not silently ignored, since it would make the expectation wrong.
    """
    chans = [{"preamp": 0.0, "filters": []} for _ in range(n_channels)]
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
                    selected = [_CH_INDEX[s.upper()] if s.upper() in _CH_INDEX else int(s) - 1
                                for s in spec]
            elif m := _PREAMP.match(line):
                for c in selected:
                    chans[c]["preamp"] += float(m.group(1))
            elif m := _FILTER.match(line):
                for c in selected:
                    chans[c]["filters"].append(tuple(float(v) for v in m.groups()))
            else:
                raise SystemExit(f"{path}: unsupported line for --expect: {raw.strip()!r}")
    return chans


def expected_db(chan, freqs, sr):
    if not chan["filters"]:
        return np.full_like(freqs, chan["preamp"])
    fc, gain, q = zip(*chan["filters"])
    return chan["preamp"] + evaluate_eq_response_db(freqs, fc, gain, list(q), sample_rate=sr)


# --------------------------------------------------------------------------

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--list", action="store_true", help="List render endpoints and exit")
    p.add_argument("--device", help="Render endpoint name substring, e.g. DC04U")
    p.add_argument("--expect", help="Equalizer APO config the endpoint should be applying "
                                    "(default: none, i.e. expect a flat, unity-gain path)")
    p.add_argument("--amp", type=float, default=0.05,
                   help="Sweep amplitude (default 0.05, -26 dBFS: keeps boosts clear of 0 dBFS)")
    p.add_argument("--rate", type=int, default=None, help="Override the detected mix rate")
    p.add_argument("--tolerance", type=float, default=0.25,
                   help="Pass threshold, max |measured - expected| in dB (default 0.25)")
    p.add_argument("--takes", type=int, default=2, choices=[1, 2],
                   help="Clean takes that must agree before one is used (default 2)")
    p.add_argument("--max-takes", type=int, default=8,
                   help="Give up, exit 2, after this many takes (default 8)")
    args = p.parse_args(argv)

    if args.list:
        list_devices()
        return 0
    if not args.device:
        p.error("--device is required (see --list)")

    spk, loop = find_speaker(args.device)
    sr = args.rate or mix_rate(spk.name)
    if not sr:
        raise SystemExit(f"could not read the mix rate of {spk.name!r}; pass --rate")
    chans = parse_eqapo(args.expect) if args.expect else [{"preamp": 0.0, "filters": []}] * 2

    x = make_sweep(F1, F2, DUR, sr)
    pre, post = int(0.5 * sr), int(1.0 * sr)
    mono = np.concatenate([np.zeros(pre), x * args.amp, np.zeros(post)]).astype(np.float32)
    grid = np.geomspace(F_LO, min(F_HI, 0.45 * sr), 400)

    print(f"{spk.name} @ {sr} Hz, sweep {20 * np.log10(args.amp):+.1f} dBFS, "
          f"expecting {args.expect or 'flat (bypass)'}")
    rec = pick_take(lambda: take(spk, loop, np.column_stack([mono, mono]), sr),
                    lambda r: np.array([transfer_db(r[:, c], mono, sr, grid) for c in range(2)]),
                    sr, args.takes, args.max_takes)
    if rec is None:
        print(f"\nRIG FAILURE: no {'two agreeing' if args.takes == 2 else 'clean'} takes in "
              f"{args.max_takes}; this says nothing about the audio engine")
        return 2
    # Loopback starts when rendering does, so the first ~0.4 s should be the
    # pre-roll's digital silence. Anything there is another app's audio.
    floor = 20 * np.log10(np.sqrt(np.mean(rec[: int(0.4 * sr)] ** 2)) + 1e-15)
    print(f"  pre-roll floor {floor:.0f} dBFS" +
          ("   *** other audio is playing on this endpoint ***" if floor > -90 else ""))
    peak = 20 * np.log10(np.max(np.abs(rec)) + 1e-15)
    print(f"  loopback peak {peak:+.1f} dBFS" + ("   *** CLIPPED ***" if peak >= -0.01 else ""))

    ok = True
    for c, label in enumerate(("L", "R")):
        meas = transfer_db(rec[:, c], mono, sr, grid)
        err = meas - expected_db(chans[c], grid, sr)
        offset = float(np.median(err))
        worst = float(np.max(np.abs(err)))
        shape = float(np.max(np.abs(err - offset)))
        passed = worst <= args.tolerance
        ok &= passed
        print(f"\n  [{label}] max |error| {worst:.3f} dB, RMS {np.sqrt(np.mean(err ** 2)):.3f} dB "
              f"(constant offset {offset:+.3f} dB, shape error {shape:.3f} dB)  "
              f"{'PASS' if passed else 'FAIL'}")
        band = np.array(REPORT_HZ, dtype=float)
        mb = transfer_db(rec[:, c], mono, sr, band)
        eb = expected_db(chans[c], band, sr)
        print("     Hz     " + "".join(f"{f:>8.0f}" for f in band))
        print("     meas   " + "".join(f"{v:>+8.2f}" for v in mb))
        print("     expect " + "".join(f"{v:>+8.2f}" for v in eb))

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
