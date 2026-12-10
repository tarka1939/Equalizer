"""Play a log sweep, record it, deconvolve to an impulse response.

Measures one speaker at a time. A room-correction curve is per-speaker, so the
sweep has to come out of one speaker alone -- playing it through both at once
measures their sum at the microphone, which is a different (and much less
useful) thing: the two arrivals comb-filter against each other at the mic and
the result describes neither speaker.

  python capture.py --list                        # WASAPI devices and mix rates
  python capture.py room.wav                      # all output channels (as before)
  python capture.py room.wav --amp 0.13           # pick the level
  python capture.py room.wav --channel L          # left speaker only
  python capture.py --channels L,R --prefix room  # both, in sequence
  python capture.py room.wav --out-dev Realtek --in-dev DC04U   # other devices

The last form writes room_L.wav and room_R.wav, which is exactly what
`eq-curvegen eqapo --channel-input L=room_L.wav --channel-input R=room_R.wav`
consumes.

Only the playback routing knows about channels. The sweep generation and
deconvolution in sweep.py are untouched and are the part that was validated
offline -- see README.md.
"""
import argparse
import os
import sys

import numpy as np
import scipy.io.wavfile as wav
import sounddevice as sd

from sweep import make_sweep, inverse_filter, deconvolve

# curvegen (one directory up) holds the MLS and noise methods.
sys.path.insert(1, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from curvegen import excitation as exc  # noqa: E402
from curvegen import channels  # noqa: E402
from curvegen import measurement as exc_measurement  # noqa: E402

DUR, F1, F2 = 6.0, 20.0, 20000.0
# The measurement sweep runs past F2, to this fraction of Nyquist. Its fade-out
# (and the inverse filter's, squared by the deconvolution) then lies above
# the band anything is corrected in. Ending at exactly 20 kHz put the fade on
# 18.9-20 kHz: the first live run read -13 dB at 18 kHz and -59 dB at 20 kHz
# where MLS and noise read -2 dB, and the auto-EQ took it for the speaker.
SWEEP_TOP = 0.95
# ... and its fade-out spans only this frequency ratio (the last 2%), so even
# at 44.1 kHz (top 20.95 kHz) 20 kHz is clear of it. A 50 ms fade on a 6 s
# 20 Hz-21 kHz sweep spans 6%.
SWEEP_FADE_OUT_RATIO = 1.02
# Silence recorded before every take (seconds): the background noise the
# take's signal-to-noise ratio, per frequency, is measured against
# (measurement.noise_spectra; written next to the IR as <stem>.snr.json). The
# auto-EQ leaves alone what the speaker did not rise above it. Its first
# SILENCE_SKIP_S (the devices starting) and last SILENCE_GUARD_S are not used.
SILENCE_S = 2.0
SILENCE_SKIP_S, SILENCE_GUARD_S = 0.1, 0.05


def sweep_f2(sr):
    """Top of the measurement sweep at `sr`: 22.8 kHz at 48 kHz."""
    return SWEEP_TOP * sr / 2.0


def measurement_sweep(sr, dur=DUR):
    """The sweep the tools play: F1 to sweep_f2(sr), short fade-out. Returns
    (signal, inverse filter)."""
    f2 = sweep_f2(sr)
    fade_out = np.log(SWEEP_FADE_OUT_RATIO) * dur / np.log(f2 / F1)
    x = make_sweep(F1, f2, dur, sr, fade_out=fade_out)
    return x, inverse_filter(x, F1, f2, dur, sr)
# WASAPI endpoints, matched by name substring (see --list). Not indices: those
# are reassigned whenever any endpoint appears or disappears, and a stale one
# silently measures a different speaker (LIVE_TEST_PLAN.md F1).
OUT_DEV, IN_DEV = "DC04U", "Zestaw mikrofonów"
# Output channels to open. None = whichever count the device actually opens
# with (see open_devices): its reported count first, then stereo. The output
# is opened without auto_convert, so only the endpoint's own format works,
# and neither max_output_channels nor check_output_settings says which that
# is: on a MAYA44 USB a fixed 2 failed the check, then (after a change in
# Windows' speaker setup) 4 passed the check and failed to open.
OUT_CHANNELS = None

# out_dev -> the output channel count open_devices found it opens with, and
# in_dev -> the input channel count. An interface's input can refuse a mono
# stream as well: the MAYA44 USB's Line input opens a duplex stream only with
# all 4 of its channels, whatever the output has.
_OPENED = {}
_IN_OPENED = {}

# 0-based input channel the microphone is on (livetest --in-channel). The
# others are recorded, because the device may insist, and dropped.
IN_CHANNEL = 0


def input_channels(in_dev):
    """The input channel count open_devices found `in_dev` opens with (1 if
    it was not probed)."""
    return _IN_OPENED.get(in_dev, 1)


def mic(rec):
    """The microphone's column of a playrec recording."""
    if IN_CHANNEL >= rec.shape[1]:
        raise SystemExit(f"input channel {IN_CHANNEL + 1} is not there: the input opened with "
                         f"{rec.shape[1]} channel(s)")
    return rec[:, IN_CHANNEL]


def resolve_channel(name, out_channels=2):
    """'L' / 'RL' / '3' / 'all' -> 0-based index in an `out_channels` stream,
    or None for every channel.

    An acronym is placed by Equalizer APO's layout for that many channels
    (curvegen/channels.py): RL is channel 3 of 4 (quad) but channel 5 of 8
    (7.1). A 1-based number is taken as it is.
    """
    if name is None or str(name).lower() == "all":
        return None
    key = str(name).strip()
    if not (key.isdigit() or key.upper() in channels.KNOWN_ACRONYMS):
        raise SystemExit(f"unknown channel {name!r} (use L, R, C, LFE, RL, RR, SL, SR, "
                         "a 1-based number, or 'all')")
    try:
        idx = channels.stream_index(key, out_channels)
    except ValueError as e:
        raise SystemExit(str(e)) from None
    if not (0 <= idx < out_channels):
        raise SystemExit(f"channel {name} is out of range for {out_channels} output channels")
    return idx


def output_channels(out_dev, out_channels=OUT_CHANNELS):
    """The channel count to open `out_dev` with: `out_channels`, else the
    count open_devices found it opens with, else its reported count."""
    if out_channels:
        return int(out_channels)
    if out_dev in _OPENED:
        return _OPENED[out_dev]
    return int(sd.query_devices(out_dev)["max_output_channels"])


def playable_channels(out_dev):
    """How many output channels `out_dev` opens with on its own (its
    reported count, else 2), or 0 if neither: what the GUI offers positions
    for. Opened and closed, never started; nothing plays."""
    sr = int(sd.query_devices(out_dev)["default_samplerate"])
    reported = int(sd.query_devices(out_dev)["max_output_channels"])
    for n in dict.fromkeys([reported, 2]):
        try:
            s = sd.OutputStream(samplerate=sr, device=out_dev, channels=n, dtype="float32",
                                extra_settings=sd.WasapiSettings())
        except Exception:  # noqa: BLE001 -- PortAudioError, or a refused format
            continue
        s.close()
        return n
    return 0


def _opens(in_dev, out_dev, sr, n, extra, n_in=1):
    """True if a duplex stream (`n_in` in, `n` out) on these devices opens.
    It is opened and closed, never started: nothing plays."""
    try:
        s = sd.Stream(samplerate=sr, device=(in_dev, out_dev), channels=(n_in, n),
                      dtype="float32", extra_settings=extra)
    except Exception:  # noqa: BLE001 -- PortAudioError, or a refused format
        return False
    s.close()
    return True


def find_device(substr, kind):
    """WASAPI device index whose name contains `substr`; kind is 'input' or 'output'."""
    wasapi = next(i for i, a in enumerate(sd.query_hostapis()) if "WASAPI" in a["name"])
    hits = [d for d in sd.query_hostapis(wasapi)["devices"]
            if sd.query_devices(d)[f"max_{kind}_channels"] > 0
            and substr.lower() in sd.query_devices(d)["name"].lower()]
    if len(hits) != 1:
        names = [sd.query_devices(d)["name"] for d in sd.query_hostapis(wasapi)["devices"]
                 if sd.query_devices(d)[f"max_{kind}_channels"] > 0]
        raise SystemExit(f"{kind} device {substr!r} matched {len(hits)} WASAPI devices; have {names}")
    return hits[0]


def open_devices(out_name=OUT_DEV, in_name=IN_DEV, out_channels=OUT_CHANNELS):
    """Resolve both devices and pick the rate; fail before anything plays.

    The rate is the *output's* shared-mode mix rate, so the chain under test
    is never resampled -- and since CurveGen models the curve at the IR file's
    rate, the solved curve then matches what Equalizer APO runs at. If the mic
    runs at a different rate, Windows converts the capture side only
    (LIVE_TEST_PLAN.md F2).
    """
    out_dev, in_dev = find_device(out_name, "output"), find_device(in_name, "input")
    sr = int(sd.query_devices(out_dev)["default_samplerate"])
    extra = (sd.WasapiSettings(auto_convert=True), sd.WasapiSettings())
    sd.check_input_settings(device=in_dev, channels=1, dtype="float32",
                            extra_settings=extra[0], samplerate=sr)
    reported = int(sd.query_devices(out_dev)["max_output_channels"])
    tries = [int(out_channels)] if out_channels else list(dict.fromkeys([reported, 2]))
    in_reported = int(sd.query_devices(in_dev)["max_input_channels"])
    in_tries = list(dict.fromkeys([1, in_reported, 2]))
    for n in tries:
        for n_in in in_tries:
            if _opens(in_dev, out_dev, sr, n, extra, n_in):
                _OPENED[out_dev], _IN_OPENED[in_dev] = n, n_in
                if IN_CHANNEL >= n_in:
                    raise SystemExit(f"input channel {IN_CHANNEL + 1} is not there: "
                                     f"{sd.query_devices(in_dev)['name']!r} opens with {n_in}")
                return out_dev, in_dev, sr, extra
    name = sd.query_devices(out_dev)["name"]
    raise SystemExit(
        f"{name!r} with {sd.query_devices(in_dev)['name']!r} would not open with "
        f"{' or '.join(map(str, tries))} output channels at {sr} Hz. Check both formats in "
        f"Windows (Sound settings > the device > Properties > Advanced, and Configure "
        f"speakers), close any program using them exclusively, or pass --out-channels.")


METHODS = ("sweep", "mls", "noise")
MLS_ORDER = 16          # 65535 samples, 1.4 s at 48 kHz
MLS_PERIODS = 4         # the first is warm-up and discarded
NOISE_DUR = 10.0        # seconds
TAKE_ATTEMPTS = 3       # plays of one take that jumps, clips or is drowned (below)
RETAKE_SNR_DB = 3.0     # a take whose silence is within this of its signal is replayed


def make_excitation(method, sr, dur=DUR, noise="pink", mls_order=MLS_ORDER,
                    mls_periods=MLS_PERIODS, noise_dur=NOISE_DUR):
    """The signal to play, peak 1 before `pick_level`, plus what analysis needs.

    Returns a dict: signal (float array), method, and per method: `inv`
    (sweep), `seq`/`periods` (MLS), `kind` (noise). The level scale
    (excitation.pick_level) is applied by the caller and is never above 1, so
    the requested amplitude stays the peak and every cap still holds.
    """
    if method == "sweep":
        x, inv = measurement_sweep(sr, dur)
        return {"method": "sweep", "signal": x, "inv": inv,
                "scale": 1.0}
    if method == "mls":
        seq = exc.make_mls(mls_order)
        periods = max(2, int(mls_periods))
        return {"method": "mls", "signal": np.tile(seq, periods), "seq": seq,
                "periods": periods, "scale": float(exc.pick_level("mls"))}
    if method == "noise":
        x = exc.make_noise(noise, int(noise_dur * sr), sr)
        return {"method": "noise", "signal": x, "kind": noise,
                "scale": float(exc.pick_level(noise))}
    raise SystemExit(f"unknown method {method!r}: use one of {', '.join(METHODS)}")


def apply_chain(sig, chain, sr):
    """Run one parsed Equalizer APO channel chain (loopback.parse_eqapo:
    preamp + biquads) on `sig`, in the time domain: the same biquads the
    engine runs. GraphicEQ lines are refused rather than approximated."""
    from scipy.signal import lfilter
    from curvegen.filters import coeffs, q_from_bandwidth
    if chain.get("graphiceq"):
        raise SystemExit("--pre-eq: GraphicEQ lines are not supported, only Preamp and Filter")
    y = np.asarray(sig, dtype=np.float64) * 10 ** (chain["preamp"] / 20)
    for f in chain["filters"]:
        fc, gain, q = f
        if getattr(f, "bw_oct", None) is not None:
            q = q_from_bandwidth(f.bw_oct, fc, sr)
        b0, b1, b2, a1, a2 = coeffs(getattr(f, "type", "PK"), fc, q, gain, sr)
        y = lfilter([b0, b1, b2], [1.0, a1, a2], y)
    return y


PLAYED_SUFFIX, RECORDED_SUFFIX = ".played.wav", ".recorded.wav"


def signal_paths(path):
    """(played, recorded) WAV paths that go with `path` (an IR, or a prefix):
    <stem>.played.wav and <stem>.recorded.wav."""
    stem = path[:-4] if path.lower().endswith(".wav") else path
    return stem + PLAYED_SUFFIX, stem + RECORDED_SUFFIX


def write_signals(path, played, recorded, sr):
    """Keep what a take actually sent and got back, next to `path`.

    `played` is the output buffer as handed to the device (frames x output
    channels: the silence before, the excitation at its level, any pre-EQ,
    the tail); `recorded` the raw input of the microphone's channel (the one
    the IR is computed from; mono). float32 WAV, so nothing is rounded or
    clipped by the file. The IR is derived from these; with them a take can
    be re-analysed (another method, window or channel) without replaying it.
    Returns the two paths.
    """
    p_out, p_in = signal_paths(path)
    for p, x in ((p_out, played), (p_in, recorded)):
        x = np.asarray(x, dtype=np.float32)
        wav.write(p, int(sr), x if x.ndim == 1 or x.shape[1] > 1 else x[:, 0])
    return p_out, p_in


def recover_ir(e, recorded, sr, pre):
    """Impulse response from a recording made with make_excitation's signal.

    `recorded` includes the `pre` seconds of silence before playback started.
    Returns (ir, extra); extra holds the noise method's coherence (freqs,
    coherence) and, for MLS and noise, `drift_ppm`: the recording's clock
    against the player's, measured from the take and taken out before the
    analysis (excitation.clock_drift / undrift; None if not measurable).
    The sweep is analysed as recorded: drift only shifts it in frequency.
    """
    if e["method"] == "sweep":
        ir, _ = deconvolve(recorded, e["inv"], sr)
        return ir, {}
    start = int(pre * sr)
    rec = recorded[start:]
    tm = exc.timing(e["signal"], rec,
                    max_lag=e["seq"].size if e["method"] == "mls" else None)
    ppm = tm["ppm"]
    rec = exc.undrift(rec, ppm)
    more = {"drift_ppm": ppm, "jump_samples": tm["jump"]}
    if e["method"] == "mls":
        ir, _ = exc.mls_ir(rec, e["seq"], e["periods"])
        return ir, more
    # The played reference is the scaled signal, but H1 divides by its own
    # spectrum, so its scale only sets the IR's level, which is normalised.
    res = exc.h1_ir(e["signal"], rec, sr)
    return res["ir"], dict(more, freqs=res["freqs"], coherence=res["coherence"])


def measure_take(out_wav, amp=0.10, pre=SILENCE_S, post=1.0, channel=None, out_channels=OUT_CHANNELS,
                 devices=None, dur=DUR, method="sweep", noise="pink", mls_order=MLS_ORDER,
                 noise_dur=NOISE_DUR, pre_eq=None):
    """Play an excitation, record, recover the IR, write it; return (ir, stats).

    `stats` holds what measure() prints -- input peak, SNR, clipping -- as
    numbers, for tools that report them (livetest.py). `channel` = None means
    all output channels. `method` is sweep (Farina), mls or noise (H1, pink
    or white); every method's peak is at most `amp`. The first `pre` seconds
    are silence: the background noise, whose spectrum against the signal's
    goes next to the IR (measurement.write_snr) and into `stats` (snr_*).
    """
    if not 0.5 <= float(pre) <= 30.0:
        raise SystemExit(f"silence before the take {pre} s outside 0.5..30 s")
    out_dev, in_dev, sr, extra = devices or open_devices(out_channels=out_channels)
    out_channels = output_channels(out_dev, out_channels)
    e = make_excitation(method, sr, dur, noise, mls_order, noise_dur=noise_dur)
    x = e["signal"]
    sig = np.concatenate([np.zeros(int(pre * sr)), x * (amp * e["scale"]), np.zeros(int(post * sr))])
    # --pre-eq: EQ chains run on the test signal itself, so a correction (or
    # an artificial room) is heard without installing anything. The result is
    # scaled back to the requested peak if it rose above it: the level cap
    # holds whatever the chains boost.
    pre_eq_db = 0.0
    if pre_eq:
        want = float(np.max(np.abs(sig)))
        for chain in pre_eq:
            sig = apply_chain(sig, chain, sr)
        got = float(np.max(np.abs(sig)))
        if got > want > 0:
            sig *= want / got
            pre_eq_db = float(20 * np.log10(want / got))

    idx = resolve_channel(channel, out_channels)
    play = np.zeros((len(sig), out_channels), dtype=np.float32)
    if idx is None:
        play[:] = sig[:, None]
    else:
        play[:, idx] = sig

    # A broken take is played again, up to TAKE_ATTEMPTS times in all; the
    # last one is kept either way, and its numbers are in the stats:
    #  * its recording jumps (a buffer dropped or repeated on the way:
    #    excitation.timing);
    #  * it clips, or the silence before it is about as loud as the signal
    #    (SNR under RETAKE_SNR_DB): a loud event in the room. On the iBasso
    #    rig (TEST_RESULTS run 16) Windows notifications went to the default
    #    output, the daemon's source, and reached the microphone at +17 dBFS.
    for attempt in range(1, TAKE_ATTEMPTS + 1):
        rec = sd.playrec(play, samplerate=sr, channels=input_channels(in_dev),
                         device=(in_dev, out_dev), dtype='float32', extra_settings=extra,
                         blocking=True)
        r = mic(rec).astype(np.float64)
        peak = float(np.max(np.abs(r)))
        silence = r[int(SILENCE_SKIP_S * sr):int((pre - SILENCE_GUARD_S) * sr)]
        during = r[int(pre * sr):int(pre * sr) + len(x)]
        noise = float(np.sqrt(np.mean(silence ** 2))) + 1e-12
        rms = float(np.sqrt(np.mean(during ** 2)))
        ir, more = recover_ir(e, r, sr, pre)
        jump = more.get("jump_samples")
        snr = 20 * np.log10((rms + 1e-12) / noise)
        why = None
        if jump is not None and jump > exc.MAX_JUMP_SAMPLES:
            why = f"the recording jumped {jump:.0f} samples (a dropped buffer)"
        elif peak >= 0.999:
            why = f"the input clipped (peak {20 * np.log10(peak):+.1f} dBFS)"
        elif snr < RETAKE_SNR_DB:
            why = f"the silence before it was as loud as the signal (SNR {snr:.1f} dB): a loud event"
        if why is None or attempt == TAKE_ATTEMPTS:
            break
        print(f"PROGRESS {why}; playing the take again ({attempt + 1}/{TAKE_ATTEMPTS})", flush=True)

    wav.write(out_wav, sr, ir.astype(np.float32))
    played_file, recorded_file = write_signals(out_wav, play, mic(rec), sr)
    spectra = exc_measurement.noise_spectra(silence, during, sr)
    exc_measurement.write_snr(out_wav, spectra, pre)
    stats = {"file": out_wav, "sample_rate": sr, "amp": amp, "method": method,
             "played_peak": float(amp * e["scale"]),
             "channel": "all" if idx is None else str(channel),
             "peak_dbfs": float(20 * np.log10(peak + 1e-12)),
             "noise_dbfs": float(20 * np.log10(noise)),
             "snr_db": float(20 * np.log10((rms + 1e-12) / noise)),
             "clipped": bool(peak >= 0.999),
             "silence_s": float(pre),
             "played_file": played_file, "recorded_file": recorded_file,
             "in_channel": IN_CHANNEL + 1,
             "snr_file": exc_measurement.snr_sidecar_path(out_wav),
             "snr_freqs": [float(v) for v in spectra["freqs"]],
             "snr_signal_db": [float(v) for v in spectra["signal_db"]],
             "snr_noise_db": [float(v) for v in spectra["noise_db"]],
             "snr_db_curve": [float(v) for v in spectra["snr_db"]]}
    if pre_eq:
        stats["pre_eq_rescale_db"] = pre_eq_db
    if "drift_ppm" in more:
        stats["drift_ppm"] = more["drift_ppm"]
        stats["jump_samples"] = more["jump_samples"]
    stats["attempts"] = attempt
    if method == "noise":
        stats["noise"] = noise
        stats["coherence_freqs"] = [float(v) for v in more["freqs"]]
        stats["coherence"] = [float(v) for v in more["coherence"]]
    return ir, stats


def measure(out_wav, amp=0.10, pre=SILENCE_S, post=1.0, channel=None, out_channels=OUT_CHANNELS,
            devices=None):
    """Sweep, record, deconvolve, write an IR. `channel` = None means all."""
    ir, s = measure_take(out_wav, amp=amp, pre=pre, post=post, channel=channel,
                         out_channels=out_channels, devices=devices)
    where = "all channels" if s["channel"] == "all" else f"channel {channel}"
    print(f"{out_wav} [{where}, {s['sample_rate']} Hz]: peak {s['peak_dbfs']:+.1f} dBFS, "
          f"SNR {s['snr_db']:.1f} dB"
          + ("   *** CLIPPING ***" if s["clipped"] else ""))
    return ir


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("output", nargs="?", help="Output IR WAV (single measurement)")
    p.add_argument("amp_positional", nargs="?", type=float, default=None,
                   help=argparse.SUPPRESS)   # back-compat: capture.py out.wav 0.10
    p.add_argument("--amp", type=float, default=None, help="Playback amplitude (default 0.10)")
    p.add_argument("--channel", default=None,
                   help="Output channel to play through (L, R, a 1-based number, or all)")
    p.add_argument("--channels", default=None,
                   help="Measure several channels in sequence, e.g. L,R. Needs --prefix.")
    p.add_argument("--prefix", default=None,
                   help="Filename prefix for --channels; writes <prefix>_<CH>.wav")
    p.add_argument("--out-channels", type=int, default=OUT_CHANNELS,
                   help="Output channels to open (default: the device's own count "
                        "if it opens with it, else 2)")
    p.add_argument("--out-dev", default=OUT_DEV,
                   help=f"Playback device, WASAPI name substring (default {OUT_DEV!r})")
    p.add_argument("--in-dev", default=IN_DEV,
                   help=f"Microphone, WASAPI name substring (default {IN_DEV!r})")
    p.add_argument("--list", action="store_true", help="List WASAPI devices and exit")
    args = p.parse_args(argv)

    if args.list:
        wasapi = next(i for i, a in enumerate(sd.query_hostapis()) if "WASAPI" in a["name"])
        for d in sd.query_hostapis(wasapi)["devices"]:
            info = sd.query_devices(d)
            kind = "out" if info["max_output_channels"] else "in "
            n = info["max_output_channels"] or info["max_input_channels"]
            print(f"  {kind}  {info['name']!r:45} {int(info['default_samplerate'])} Hz, {n} ch")
        return 0
    devices = open_devices(args.out_dev, args.in_dev, args.out_channels)
    args.out_channels = output_channels(devices[0], args.out_channels)
    print(f"playing on {sd.query_devices(devices[0])['name']!r}, recording from "
          f"{sd.query_devices(devices[1])['name']!r}, {devices[2]} Hz")

    amp = args.amp if args.amp is not None else (
        args.amp_positional if args.amp_positional is not None else 0.10)

    if args.channels:
        if not args.prefix:
            p.error("--channels needs --prefix (output names are <prefix>_<CH>.wav)")
        names = [t for t in args.channels.replace(",", " ").split() if t]
        for name in names:
            resolve_channel(name, args.out_channels)     # validate all before playing
        for name in names:
            out = f"{args.prefix}_{name.upper()}.wav"
            input(f"\nAbout to measure {name.upper()} -> {out}. Press Enter when ready...")
            measure(out, amp=amp, channel=name, out_channels=args.out_channels, devices=devices)
        return 0

    if not args.output:
        p.error("an output file is required (or use --channels with --prefix)")
    measure(args.output, amp=amp, channel=args.channel, out_channels=args.out_channels,
            devices=devices)
    return 0


if __name__ == "__main__":
    sys.exit(main())
