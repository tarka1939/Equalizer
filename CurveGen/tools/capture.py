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
# Output channels to open. None = the device's own count (its shared-mode mix
# format, which is what PortAudio reports as max_output_channels for WASAPI).
# The output stream is opened without auto_convert, so a stream with any other
# count is refused: a fixed 2 made every 4-channel interface fail.
OUT_CHANNELS = None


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
    """The channel count to open `out_dev` with: `out_channels`, or the
    device's own count when that is None."""
    if out_channels:
        return int(out_channels)
    return int(sd.query_devices(out_dev)["max_output_channels"])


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
    sd.check_output_settings(device=out_dev, channels=output_channels(out_dev, out_channels),
                             dtype="float32",
                             extra_settings=extra[1], samplerate=sr)
    return out_dev, in_dev, sr, extra


METHODS = ("sweep", "mls", "noise")
MLS_ORDER = 16          # 65535 samples, 1.4 s at 48 kHz
MLS_PERIODS = 4         # the first is warm-up and discarded
NOISE_DUR = 10.0        # seconds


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


def recover_ir(e, recorded, sr, pre):
    """Impulse response from a recording made with make_excitation's signal.

    `recorded` includes the `pre` seconds of silence before playback started.
    Returns (ir, extra); extra holds the noise method's coherence (freqs,
    coherence) and is empty otherwise.
    """
    if e["method"] == "sweep":
        ir, _ = deconvolve(recorded, e["inv"], sr)
        return ir, {}
    start = int(pre * sr)
    if e["method"] == "mls":
        ir, _ = exc.mls_ir(recorded[start:], e["seq"], e["periods"])
        return ir, {}
    # The played reference is the scaled signal, but H1 divides by its own
    # spectrum, so its scale only sets the IR's level, which is normalised.
    res = exc.h1_ir(e["signal"], recorded[start:], sr)
    return res["ir"], {"freqs": res["freqs"], "coherence": res["coherence"]}


def measure_take(out_wav, amp=0.10, pre=0.5, post=1.0, channel=None, out_channels=OUT_CHANNELS,
                 devices=None, dur=DUR, method="sweep", noise="pink", mls_order=MLS_ORDER,
                 noise_dur=NOISE_DUR):
    """Play an excitation, record, recover the IR, write it; return (ir, stats).

    `stats` holds what measure() prints -- input peak, SNR, clipping -- as
    numbers, for tools that report them (livetest.py). `channel` = None means
    all output channels. `method` is sweep (Farina), mls or noise (H1, pink
    or white); every method's peak is at most `amp`.
    """
    out_dev, in_dev, sr, extra = devices or open_devices(out_channels=out_channels)
    out_channels = output_channels(out_dev, out_channels)
    e = make_excitation(method, sr, dur, noise, mls_order, noise_dur=noise_dur)
    x = e["signal"]
    sig = np.concatenate([np.zeros(int(pre * sr)), x * (amp * e["scale"]), np.zeros(int(post * sr))])

    idx = resolve_channel(channel, out_channels)
    play = np.zeros((len(sig), out_channels), dtype=np.float32)
    if idx is None:
        play[:] = sig[:, None]
    else:
        play[:, idx] = sig

    rec = sd.playrec(play, samplerate=sr, channels=1, device=(in_dev, out_dev),
                     dtype='float32', extra_settings=extra, blocking=True)
    r = rec[:, 0].astype(np.float64)

    peak = float(np.max(np.abs(r)))
    noise = float(np.sqrt(np.mean(r[:int(pre * sr * 0.8)] ** 2))) + 1e-12
    rms = float(np.sqrt(np.mean(r[int(pre * sr):int(pre * sr) + len(x)] ** 2)))

    ir, more = recover_ir(e, r, sr, pre)
    wav.write(out_wav, sr, ir.astype(np.float32))
    stats = {"file": out_wav, "sample_rate": sr, "amp": amp, "method": method,
             "played_peak": float(amp * e["scale"]),
             "channel": "all" if idx is None else str(channel),
             "peak_dbfs": float(20 * np.log10(peak + 1e-12)),
             "noise_dbfs": float(20 * np.log10(noise)),
             "snr_db": float(20 * np.log10((rms + 1e-12) / noise)),
             "clipped": bool(peak >= 0.999)}
    if method == "noise":
        stats["noise"] = noise
        stats["coherence_freqs"] = [float(v) for v in more["freqs"]]
        stats["coherence"] = [float(v) for v in more["coherence"]]
    return ir, stats


def measure(out_wav, amp=0.10, pre=0.5, post=1.0, channel=None, out_channels=OUT_CHANNELS,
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
                   help="Output channels to open (default: the device's own count)")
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
