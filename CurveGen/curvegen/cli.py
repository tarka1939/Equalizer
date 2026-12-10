"""
cli.py — Command-line interface for eq-curvegen.

Commands
--------
  measure     Analyse a WAV file and generate a room-correction preset
  eqapo       Analyse a WAV file and write an Equalizer APO config (offline,
              real-world validation -- see eqapo_export.py)
  visualize   Build a 4-stage FFT+CPB validation report (see visualize.py)
  plot        Display the frequency response and correction curve (requires matplotlib)
  send        Send a preset to the running eq-daemon via IPC
  autoeq      Best-fit auto-EQ from an impulse response -> EQ project + Equalizer APO config
  layers      Render an EQ project (auto-EQ + ISO graphic + user filters) to an
              Equalizer APO config and a plot report (see layers.py)
  import      Read an Equalizer APO config or a REW filter export into an EQ
              project's user filters and curve layer (see eqapo_import.py)

Examples
--------
  eq-curvegen measure    --input room.wav --output preset.json
  eq-curvegen measure    --input ir.wav --ir --harman --output preset.json
  eq-curvegen eqapo      --input room.wav --output config.txt --harman
  eq-curvegen eqapo      --input ir.wav --ir --mode parametric --filters 8 --output config.txt
  eq-curvegen eqapo      --input ir.wav --ir --target house_curve.txt --output config.txt
  eq-curvegen eqapo      --channel-input L=left.wav --channel-input R=right.wav --ir --output config.txt
  eq-curvegen eqapo      --input stereo_ir.wav --ir --channels L,R --output config.txt
  eq-curvegen visualize  --input room_before.wav --output report.png
  eq-curvegen visualize  --input room_before.wav --recorded-output room_after.wav --output report.png
  eq-curvegen plot       --input room.wav
  eq-curvegen send       --preset preset.json
  eq-curvegen layers     --project eq.json --preset engine.json   (then: send --preset engine.json)
  eq-curvegen autoeq     --ir before_L.wav --mic-cal umik.txt --project eq.json --eqapo config.txt
  eq-curvegen layers     --project eq.json --bands 15 --eqapo config.txt --json plot.json
  eq-curvegen import     --input rew_filters.txt --project eq.json --preset engine.json
  eq-curvegen import     --input config.txt --channel L --replace --project eq.json
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
from pathlib import Path

from curvegen import (measurement, flatten, export, visualize, eqapo_export,
                      parametric, channels, layers, eqapo_import)
from curvegen import target as target_mod


# ── Shared analysis pipeline (measure / eqapo) ────────────────────────────────

def _load(args: argparse.Namespace, path: str, channel: int):
    """Load one channel of one measurement file and smooth it.

    Shared by every analysis path so the loading and smoothing steps cannot
    drift between single-channel and per-channel runs.
    """
    print(f"[curvegen] Loading {path} (channel {channel}) ...")
    # The solve that follows this load reads it (_solve_graphic / _parametric).
    args._valid_hz = _correct_range(args, _valid_hz(args, path) if args.ir else None)
    if args.ir:
        freqs, mag_db, sr = measurement.load_impulse_response(path, channel)
    else:
        freqs, mag_db, sr = measurement.load_wav(path, channel)

    print(f"[curvegen] Sample rate: {sr} Hz, {len(freqs)} frequency bins")
    cal_path = getattr(args, "mic_cal", None)
    if cal_path:
        # Before smoothing, so the calibration is smoothed exactly like the
        # measurement it corrects.
        mag_db = measurement.apply_calibration(
            freqs, mag_db, measurement.load_calibration(cal_path))
        print(f"[curvegen] Microphone calibration applied: {cal_path}")
    freqs, mag_db = measurement.smooth(
        freqs, mag_db, getattr(args, "fit_smoothing", None) or measurement.DEFAULT_FIT_SMOOTHING)
    return freqs, mag_db, sr


def _valid_hz(args: argparse.Namespace, ir_path: str):
    """Where the IR is above the background noise (its noise sidecar, the
    silence recorded before the take) at --min-snr; None without a sidecar
    or with --min-snr 0."""
    min_snr = getattr(args, "min_snr", measurement.DEFAULT_MIN_SNR_DB)
    if not min_snr:
        return None
    snr = measurement.load_snr(ir_path)
    if snr is None:
        return None
    lo, hi = measurement.snr_range(snr["freqs"], snr["snr_db"], float(min_snr))
    print(f"[curvegen] Above the noise ({min_snr:g} dB SNR): {lo:.0f} Hz - {hi:.0f} Hz; "
          "outside it nothing is corrected")
    return lo, hi


def _correct_range(args: argparse.Namespace, valid):
    """`valid` (lo, hi) narrowed to --correct-range, as layers.fit_auto does
    with correct_hz: outside it nothing is corrected, while the fit is still
    judged over the whole range."""
    c = getattr(args, "correct_range", None)
    if not c:
        return valid
    lo, hi = float(c[0]), float(c[1])
    if not 0 < lo < hi:
        raise SystemExit(f"--correct-range must be 0 < LO < HI, got {lo:g} {hi:g}")
    v = valid or (0.0, float("inf"))
    out = (max(v[0], lo), min(v[1], hi))
    if not out[0] < out[1]:
        raise SystemExit(f"--correct-range {lo:g} {hi:g} is outside the measured range {v[0]:.0f}-{v[1]:.0f} Hz")
    print(f"[curvegen] Correcting only {out[0]:.0f} Hz - {out[1]:.0f} Hz (--correct-range)")
    return out


CORRECT_RANGE_HELP = ("Correct only from LO to HI Hz: the rest stays at 0 dB, as a dead zone does, "
                      "and the fit is still judged everywhere so no filter spills past the edges "
                      "(default: no limit; the GUI's default is 20 300, below the room's "
                      "transition region)")


MIN_SNR_HELP = ("Leave alone what the measurement did not hear above the background noise: "
                "where the speaker was less than DB above the silence recorded before the "
                "take (the IR's .snr.json, written by the capture tools). Default "
                f"{measurement.DEFAULT_MIN_SNR_DB:g}; 0 = ignore the noise recording")


def _target(args: argparse.Namespace):
    """The --target curve, loaded once per run (None without --target)."""
    path = getattr(args, "target", None)
    if not path:
        return None
    if getattr(args, "harman", False):
        raise SystemExit("eq-curvegen: --target and --harman are alternatives; pick one")
    cached = getattr(args, "_target_curve", None)
    if cached is None:
        cached = target_mod.load_target(path)
        args._target_curve = cached
        print(f"[curvegen] Target curve: {path} ({len(cached.hz)} points)")
    return cached


def _solve_graphic(args: argparse.Namespace, freqs, mag_db, sr):
    """Fixed 10-band solve.

    `q` and `sr` must be the ones the playback chain will actually use. They
    feed the auto-preamp headroom calculation, and since the cascade solver
    landed they also determine the band gains themselves: Q sets how far each
    filter's skirt reaches into its neighbours, which is exactly what the
    solver is accounting for.
    """
    gains_db, preamp_db = flatten.compute_correction(
        freqs, mag_db,
        max_gain_db=args.max_gain,
        use_harman_target=args.harman,
        harman_blend=args.harman_blend,
        auto_preamp=not args.no_preamp,
        q=getattr(args, "q", 1.0),
        sample_rate=float(sr) if sr else flatten.DEFAULT_SAMPLE_RATE,
        target=_target(args),
        rolloff_db=_rolloff(args),
        valid_hz=getattr(args, "_valid_hz", None),
    )
    return flatten.DEFAULT_BAND_HZ, gains_db, preamp_db


def _solve_parametric(args: argparse.Namespace, freqs, mag_db, sr):
    """Free (Fc, Q, gain) solve."""
    return parametric.compute_parametric_correction(
        freqs, mag_db,
        n_filters=args.filters,
        q_range=tuple(args.q_range),
        freq_range=tuple(args.freq_range),
        max_gain_db=args.max_gain,
        use_harman_target=args.harman,
        harman_blend=args.harman_blend,
        auto_preamp=not args.no_preamp,
        sample_rate=float(sr) if sr else parametric.DEFAULT_SAMPLE_RATE,
        target=_target(args),
        rolloff_db=_rolloff(args),
        shelves=not getattr(args, "no_shelves", False),
        min_dip_db=_min_dip(args),
        valid_hz=getattr(args, "_valid_hz", None),
        transition_hz=getattr(args, "transition_hz", None) or None,
        above_max_q=getattr(args, "above_max_q", parametric.ABOVE_TRANSITION_MAX_Q),
        above_max_boost_db=getattr(args, "above_max_boost",
                                   parametric.ABOVE_TRANSITION_MAX_BOOST_DB),
        notch_depth_db=getattr(args, "notch_depth", None) or None,
    )


def _min_dip(args: argparse.Namespace):
    """--min-dip: keep a filter that fills a dip this deep; 0 = off."""
    v = getattr(args, "min_dip", parametric.MIN_DIP_DB)
    return None if not v else float(v)


def _smoothing_arg(v: str) -> str:
    try:
        return measurement.parse_smoothing(v)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


SMOOTHING_HELP = ("Smoothing the measurement is fitted to: N for 1/N octave (3, 6, 12, 24, 48) "
                  "var (1/48 octave below 100 Hz to 1/3 above 10 kHz) or none (the raw "
                  "response, to show why the others smooth). Finer follows "
                  "narrower dips and peaks; ")
TRANSITION_HELP = ("Above this frequency (the room's transition frequency, about "
                   f"{parametric.TRANSITION_HZ:g} Hz in a living room) allow only broad filters "
                   "(--above-max-q) and small boosts (--above-max-boost): there a single "
                   "microphone hears reflections that change with every step, which EQ cannot "
                   "fix. Default off (0)")


def _add_transition_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--transition-hz", type=float, default=None, metavar="HZ", help=TRANSITION_HELP)
    p.add_argument("--above-max-q", type=float, default=parametric.ABOVE_TRANSITION_MAX_Q,
                   metavar="Q", help="With --transition-hz: highest Q above it (default "
                                     f"{parametric.ABOVE_TRANSITION_MAX_Q:g})")
    p.add_argument("--above-max-boost", type=float,
                   default=parametric.ABOVE_TRANSITION_MAX_BOOST_DB, metavar="DB",
                   help="With --transition-hz: most boost above it, from any filter (default "
                        f"{parametric.ABOVE_TRANSITION_MAX_BOOST_DB:g} dB; cuts stay within "
                        "--max-gain)")


MIN_DIP_HELP = ("Keep adding filters while each fills a dip (or flattens a peak) at least this "
                "deep, even when it barely moves the RMS over the whole range "
                f"(default {parametric.MIN_DIP_DB:g} dB; 0 = off)")


def _rolloff(args: argparse.Namespace):
    """--rolloff-db: how far below the mid band an end counts as the
    speaker's roll-off and is left alone; 0 = correct the whole range."""
    v = getattr(args, "rolloff_db", flatten.ROLLOFF_DB)
    return v if v and v > 0 else None


def _analyse(args: argparse.Namespace) -> tuple[list[float], "list[float]", float]:
    """
    Run the measurement + correction pipeline shared by `measure` and
    `eqapo`. Both commands must derive the curve from *exactly* the same
    code path -- the whole point of `eqapo` is to validate this pipeline's
    real-world behaviour, so it must not be a forked reimplementation that
    could silently drift from what `measure` actually produces.
    """
    freqs, mag_db, sr = _load(args, args.input, args.channel)
    band_hz, gains_db, preamp_db = _solve_graphic(args, freqs, mag_db, sr)
    print("\n Band (Hz)  Correction (dB)")
    print(" ---------  ---------------")
    for hz, g in zip(band_hz, gains_db):
        print(f"  {hz:>6.0f}    {g:+.2f}")
    print(f"\n Preamp:    {preamp_db:+.2f} dB\n")

    return band_hz, gains_db, preamp_db


# ── Subcommand: measure ───────────────────────────────────────────────────────

def cmd_measure(args: argparse.Namespace) -> int:
    band_hz, gains_db, preamp_db = _analyse(args)

    # Write preset
    name = args.name or Path(args.input).stem + "_correction"
    export.write_preset(args.output, name, gains_db, preamp_db, band_hz=band_hz)
    return 0


def _analyse_parametric(args: argparse.Namespace) -> "parametric.ParametricCurve":
    """
    Measurement + correction pipeline for `--mode parametric`.

    Deliberately parallel to `_analyse()` and identical to it up to the
    correction step, but it cannot share the whole thing: `_analyse()` returns
    per-band gains against a fixed grid, and the entire point here is that the
    grid is not fixed.
    """
    freqs, mag_db, sr = _load(args, args.input, args.channel)
    curve = _solve_parametric(args, freqs, mag_db, sr)

    _print_filters(curve)
    print(f"\n Preamp:    {curve.preamp_db:+.2f} dB")
    print(f" Filters:   {len(curve)} of {args.filters} requested\n")

    return curve


def _print_filters(curve) -> None:
    print("\n  Filter  Type   Fc (Hz)        Q   Gain (dB)")
    print("  ------  ----   -------   ------   ---------")
    for i, (fc, q, g, t) in enumerate(zip(curve.fc_hz, curve.q, curve.gains_db,
                                          curve.type_list()), start=1):
        print(f"  {i:>6}  {t:<4} {fc:>9.1f}   {q:>6.2f}   {g:>+9.2f}")


def _channel_sources(args: argparse.Namespace) -> "list[tuple[str, int, str, int]]":
    """Resolve the requested channels to (label, index, file path, file channel).

    Two ways to say it, because two workflows are natural:

    - `--channel-input L=left.wav --channel-input R=right.wav`: one file per
      speaker. This is what the capture tooling produces, since measuring a
      speaker means playing the sweep through that speaker alone.
    - `--input multichannel.wav --channels L,R`: several channels of one file,
      for a multichannel impulse-response export from something like REW.
    """
    if args.channel_input:
        sources = []
        for i, spec in enumerate(args.channel_input):
            if "=" not in spec:
                raise ValueError(
                    f"--channel-input expects LABEL=PATH, got {spec!r} "
                    "(e.g. --channel-input L=left.wav)")
            label, path = spec.split("=", 1)
            label = label.strip()
            if not label or not path.strip():
                raise ValueError(f"--channel-input expects LABEL=PATH, got {spec!r}")
            upper = label.upper()
            if not (upper in channels.KNOWN_ACRONYMS or label.isdigit()):
                raise ValueError(
                    f"channel label {label!r} is not an Equalizer APO position "
                    f"(expected one of {', '.join(channels.KNOWN_ACRONYMS)}, "
                    "or a 1-based number)")
            # Each file is measured on its own, so its channel 0 is the signal
            # unless the caller says otherwise with --channel.
            sources.append((upper if not label.isdigit() else label,
                            i, path.strip(), args.channel))
        return sources

    n = measurement.channel_count(args.input)
    indices = channels.parse_channel_spec(args.channels, n)
    return [(channels.label_for(i, n), i, args.input, i) for i in indices]


def _analyse_channels(args: argparse.Namespace) -> "channels.MultiChannelCurve":
    """Per-channel measurement + correction."""
    sources = _channel_sources(args)
    if not sources:
        raise ValueError("no channels selected")

    loaded = []
    for label, index, path, file_channel in sources:
        print(f"\n[curvegen] -- channel {label} --")
        freqs, mag_db, sr = _load(args, path, file_channel)
        loaded.append((label, index, freqs, mag_db, sr))

    # Level matching, if asked for. Computed across every channel first, since
    # it is relative by definition. See channels.level_offsets_db for why this
    # is a gain rather than something the filter solver could express.
    if args.match_channels:
        offsets = channels.level_offsets_db([(f, m) for _, _, f, m, _ in loaded])
        levels = channels.channel_levels_db([(f, m) for _, _, f, m, _ in loaded])
        print("\n[curvegen] Channel level matching (relative, uncalibrated scale):")
        for (label, *_), lvl, off in zip(loaded, levels, offsets):
            print(f"             {label:>4}: {lvl:+7.2f} dB  ->  trim {off:+.2f} dB")
    else:
        offsets = [0.0] * len(loaded)

    curves = []
    n_channels = max((idx for _, idx, *_ in loaded), default=0) + 1
    if not args.channel_input:
        n_channels = measurement.channel_count(args.input)

    for (label, index, freqs, mag_db, sr), offset in zip(loaded, offsets):
        print(f"\n[curvegen] -- solving {label} --")
        if args.mode == "parametric":
            pc = _solve_parametric(args, freqs, mag_db, sr)
            _print_filters(pc)
            print(f"\n Preamp:    {pc.preamp_db:+.2f} dB")
            print(f" Filters:   {len(pc)} of {args.filters} requested\n")
            curves.append(channels.ChannelCurve(
                label=label, index=index, band_hz=pc.fc_hz, gains_db=pc.gains_db,
                q=pc.q, preamp_db=pc.preamp_db, level_offset_db=offset,
                types=pc.types))
        else:
            band_hz, gains_db, preamp_db = _solve_graphic(args, freqs, mag_db, sr)
            print("\n Band (Hz)  Correction (dB)")
            print(" ---------  ---------------")
            for hz, g in zip(band_hz, gains_db):
                print(f"  {hz:>6.0f}    {g:+.2f}")
            print(f"\n Preamp:    {preamp_db:+.2f} dB\n")
            curves.append(channels.ChannelCurve(
                label=label, index=index, band_hz=band_hz, gains_db=gains_db,
                q=args.q, preamp_db=preamp_db, level_offset_db=offset))

    curve = channels.MultiChannelCurve(curves=curves, n_channels=n_channels)
    print(f"[curvegen] Shared preamp: {curve.preamp_db:+.2f} dB "
          f"(the worst case across {len(curve)} channel(s); one preamp keeps "
          f"their relative levels intact)\n")
    return curve


# ── Subcommand: eqapo ──────────────────────────────────────────────────────────

def cmd_eqapo(args: argparse.Namespace) -> int:
    """
    Offline validation path: run the exact same measurement + correction
    pipeline as `measure`, but write an Equalizer APO config file instead of
    a JSON preset. See curvegen/eqapo_export.py for why this exists.
    """
    source = args.input or ", ".join(
        spec.split("=", 1)[-1] for spec in (args.channel_input or []))
    header = (
        f"Generated by eq-curvegen (offline Equalizer APO export) from {source}\n"
        "For OFFLINE validation of the curve-generation algorithm via Equalizer APO\n"
        "(https://equalizerapo.com) -- not part of this project's own daemon/APO.\n"
        "Load into Equalizer APO with an `Include:` line in config.txt, or paste\n"
        "directly into config.txt."
    )

    if args.channel_input and args.input:
        print("[curvegen] Use either --input or --channel-input, not both: "
              "--channel-input already names a file per channel.", file=sys.stderr)
        return 2
    if args.channels and not args.input:
        print("[curvegen] --channels selects channels of --input, so --input is "
              "required with it. To use one file per channel instead, pass "
              "--channel-input L=left.wav --channel-input R=right.wav.", file=sys.stderr)
        return 2
    if not args.input and not args.channel_input:
        print("[curvegen] --input is required (or --channel-input LABEL=PATH, "
              "repeated once per channel).", file=sys.stderr)
        return 2

    if args.channels or args.channel_input:
        try:
            multi = _analyse_channels(args)
        except ValueError as e:
            print(f"[curvegen] {e}", file=sys.stderr)
            return 2
        comment = (
            header
            + f"\n\nPer-channel correction: {', '.join(multi.labels)}."
            + "\nThe leading Preamp applies to every channel; each Channel block holds"
            + "\nthat speaker's own filters. The trailing 'Channel: all' resets the"
            + "\nselection so anything you Include after this file is unaffected."
            + ("\nChannel levels were matched (--match-channels)."
               if args.match_channels else "")
        )
        eqapo_export.write_multichannel_eqapo_config(args.output, multi, comment=comment)
        if args.preset:
            filters, gains = channels.engine_filters(multi)
            export.write_filter_preset(args.preset, Path(args.output).stem, filters,
                                       multi.preamp_db, description=f"Per-channel correction "
                                       f"({', '.join(multi.labels)}) from {source}",
                                       channel_gains_db=gains)
        return 0

    if args.mode == "parametric":
        curve = _analyse_parametric(args)
        # No filters is a result, not an error: the room is already flat
        # within the solver's threshold. Write a config that says so (Preamp
        # 0, no filters) rather than leaving the previous curve in place --
        # parametric is the default, so a flat room must not fail the run.
        if len(curve) == 0:
            print("[curvegen] The solver placed no filters: the response is already "
                  "flat within its threshold. Writing a flat config.")
        comment = (
            header
            + f"\n\nParametric mode: {len(curve)} filters with solver-chosen Fc and Q."
            + "\nIndividual gains are not meaningful on their own -- judge the curve as a whole."
        )
        eqapo_export.write_eqapo_config(
            args.output, list(curve.gains_db), band_hz=list(curve.fc_hz),
            preamp_db=curve.preamp_db, q=list(curve.q), comment=comment,
            types=curve.types,
        )
        if args.preset:
            _write_peaking_preset(args, curve.fc_hz, curve.gains_db, curve.q,
                                  curve.preamp_db, source, curve.type_list())
        return 0

    band_hz, gains_db, preamp_db = _analyse(args)
    eqapo_export.write_eqapo_config(
        args.output, gains_db, band_hz=band_hz, preamp_db=preamp_db,
        q=args.q, comment=header,
    )
    if args.preset:
        _write_peaking_preset(args, band_hz, gains_db, [args.q] * len(band_hz),
                              preamp_db, source)
    return 0


def _write_peaking_preset(args, band_hz, gains_db, q, preamp_db, source, types=None) -> None:
    """eqapo --preset: the same filters (peaking, and the auto-EQ's shelves)
    as a version-2 preset."""
    types = types or ["PK"] * len(band_hz)
    filters = [{"type": t, "fc": float(f), "q": float(qq), "gain_db": float(g)}
               for f, g, qq, t in zip(band_hz, gains_db, q, types)]
    export.write_filter_preset(args.preset, Path(args.output).stem, filters, preamp_db,
                               description=f"Correction from {source}")


# ── Subcommand: visualize ─────────────────────────────────────────────────────

def cmd_visualize(args: argparse.Namespace) -> int:
    """
    Build the 4-stage FFT+CPB validation report:
      1. Recorded input   -- args.input, as measured
      2. Curve generated   -- the continuous EQ response flatten.py computed
      3. Expected output   -- stage 1 + stage 2, computed mathematically
      4. Recorded output   -- args.recorded_output, if supplied (optional)
    See curvegen/visualize.py for the full explanation of each stage and of
    what "FFT" vs "CPB" mean here.
    """
    try:
        import matplotlib  # noqa: F401 -- import check only; visualize.plot_report does the real import
    except ImportError:
        print("matplotlib is required for `visualize`. Install with: pip install matplotlib")
        return 1

    print(f"[curvegen] Recorded input:  {args.input}")
    if args.recorded_output:
        print(f"[curvegen] Recorded output: {args.recorded_output}")
    else:
        print("[curvegen] Recorded output: (none supplied -- that panel will be marked unavailable)")

    report = visualize.build_report(
        recorded_input_path=args.input,
        recorded_output_path=args.recorded_output,
        input_format=args.input_format,
        output_format=args.output_format,
        input_channel=args.channel,
        output_channel=args.output_channel,
        ir=args.ir,
        harman=args.harman,
        target=_target(args),
        max_gain_db=args.max_gain,
        q=args.q,
        cpb_fraction=args.cpb_fraction,
    )

    print("\n Band (Hz)  Requested gain (dB)")
    print(" ---------  -------------------")
    for hz, g in zip(report.band_hz, report.gains_db):
        print(f"  {hz:>6.0f}    {g:+.2f}")
    print(f"\n Preamp:    {report.preamp_db:+.2f} dB\n")

    visualize.plot_report(report, args.output, cpb_fraction=args.cpb_fraction)
    print(f"[curvegen] Report saved to {args.output}")
    return 0


# ── Subcommand: plot ──────────────────────────────────────────────────────────

def cmd_plot(args: argparse.Namespace) -> int:
    try:
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib is required for --plot. Install with: pip install matplotlib")
        return 1

    if args.ir:
        freqs, mag_db, sr = measurement.load_impulse_response(args.input, args.channel)
    else:
        freqs, mag_db, sr = measurement.load_wav(args.input, args.channel)

    freqs_s, mag_s = measurement.smooth_octave(freqs, mag_db)
    gains_db, _ = flatten.compute_correction(freqs_s, mag_s)

    band_hz = flatten.DEFAULT_BAND_HZ
    import numpy as np
    log_bands = np.log10(band_hz)

    fig, axes = plt.subplots(2, 1, figsize=(10, 7), sharex=False)
    axes[0].semilogx(freqs[freqs > 20], mag_db[freqs > 20],  alpha=0.4, label="Raw")
    axes[0].semilogx(freqs_s[freqs_s > 20], mag_s[freqs_s > 20], label="Smoothed (1/3 oct)")
    axes[0].set_title("Measured Frequency Response")
    axes[0].set_xlabel("Frequency (Hz)")
    axes[0].set_ylabel("Magnitude (dB)")
    axes[0].legend()
    axes[0].grid(True, which='both', linestyle='--', alpha=0.5)

    axes[1].bar(range(len(band_hz)), gains_db, tick_label=[str(int(f)) for f in band_hz])
    axes[1].axhline(0, color='k', linewidth=0.8)
    axes[1].set_title("Correction EQ Gains")
    axes[1].set_xlabel("Band centre (Hz)")
    axes[1].set_ylabel("Gain (dB)")
    axes[1].grid(True, axis='y', linestyle='--', alpha=0.5)

    plt.tight_layout()
    plt.show()
    return 0


# ── Subcommand: send ──────────────────────────────────────────────────────────

def cmd_send(args: argparse.Namespace) -> int:
    """Apply a preset to a running eq-daemon over its Unix socket.

    Version 1: set_preamp + set_bands (the FIR stage is left alone, as
    before). Version 2: set_preamp + set_filters, then set_fir with the
    preset's FIR or clear_fir when it has none -- so a version-2 preset
    defines the whole chain. A FIR is only valid at the rate it was designed
    for, so it is checked against the daemon's get_state first, and nothing
    is sent on a mismatch.
    """
    preset = export.read_preset(args.preset)
    fir = None
    if export.is_filter_preset(preset):
        filters, preamp = export.preset_to_filters(preset)
        curve_cmd = {"cmd": "set_filters", "filters": filters}
        channel_gains = export.preset_to_channel_gains(preset)
        if channel_gains:
            curve_cmd["channel_gains_db"] = channel_gains
        fir = export.preset_to_fir(preset)
        # The design rate goes along, so the daemon itself refuses taps for
        # another rate (on top of the get_state check below).
        fir_cmd = ({"cmd": "set_fir", "taps": fir[0], "sample_rate": fir[1]} if fir
                   else {"cmd": "clear_fir"})
    else:
        gains, preamp = export.preset_to_gains(preset)
        curve_cmd = {"cmd": "set_bands", "gains_db": gains}
        fir_cmd = None

    from . import daemon_ipc
    sock_path = args.socket
    try:
        with daemon_ipc.connect(sock_path) as conn:
            ask = conn.ask_raw

            if fir:
                state = ask({"cmd": "get_state"})
                try:
                    rate = json.loads(state).get("sample_rate")
                except ValueError:
                    rate = None
                if rate != fir[1]:
                    print(f"[ERROR] The preset's FIR was designed for {fir[1]} Hz; the daemon "
                          f"runs at {rate} Hz. Set the EQ project's sample rate to {rate} and "
                          f"write the preset again. Nothing was sent.")
                    return 1

            # Set preamp
            resp = ask({"cmd": "set_preamp", "gain_db": preamp})
            print(f"[IPC] set_preamp -> {resp}")

            # Set the curve: 10 bands or a filter list, then the FIR stage
            for cmd in (curve_cmd, fir_cmd):
                if cmd is None:
                    continue
                resp = ask(cmd)
                print(f"[IPC] {cmd['cmd']} -> {resp}")
                if '"ok":true' not in resp:
                    return 1

    except daemon_ipc.DaemonUnavailable as e:
        print(f"[ERROR] {e}. Is eq-daemon running?")
        return 1

    return 0


# ── Entry point ───────────────────────────────────────────────────────────────

# -- Subcommands: autoeq / layers (EQ project, see layers.py) ---------------

def _project_outputs(args, project) -> None:
    if getattr(args, "eqapo", None):
        layers.write_eqapo(project, args.eqapo,
                           comment=f"Generated by eq-curvegen from {args.project}")
        print(f"[curvegen] Equalizer APO config written: {args.eqapo}")
    if getattr(args, "json", None):
        layers.write_report(layers.plot_report(project), args.json)
        print(f"[curvegen] Plot report written: {args.json}")
    if getattr(args, "preset", None):
        export.write_filter_preset(args.preset, Path(args.project).stem,
                                   layers.engine_filters(project),
                                   layers.preamp_db(project),
                                   description=f"EQ project {args.project}",
                                   fir_taps=layers.engine_fir(project),
                                   fir_sample_rate=int(project["sample_rate"]))


def cmd_autoeq(args: argparse.Namespace) -> int:
    from scipy.io import wavfile
    ir_sr, _ = wavfile.read(args.ir)
    sr = args.sample_rate or ir_sr
    if Path(args.project).exists():
        project = layers.load_project(args.project)
        project["sample_rate"] = int(sr)
    else:
        project = layers.new_project(sr, args.bands or layers.DEFAULT_ISO_BANDS)
    fir_mode = args.mode in ("hybrid",) + layers.FIR_ONLY_MODES
    smoothing = args.fit_smoothing or layers.MODE_SMOOTHING[args.mode]
    freqs, sm = layers.attach_measurement(project, args.ir, args.channel, args.mic_cal,
                                          smoothing=smoothing, min_snr_db=args.min_snr)
    valid = project["measurement"].get("valid_hz")
    if valid:
        print(f"[curvegen] Above the noise ({args.min_snr:g} dB SNR): {valid[0]:.0f} Hz - "
              f"{valid[1]:.0f} Hz; outside it nothing is corrected")
    layers.fit_auto(project, freqs, sm, mode=args.mode, filters=args.filters,
                    max_gain=args.max_gain, smoothing=smoothing,
                    min_dip=args.min_dip, max_cut=args.max_cut, notch_depth=args.notch_depth,
                    transition_hz=args.transition_hz, above_max_q=args.above_max_q,
                    above_max_boost=args.above_max_boost,
                    harman=args.harman, harman_blend=args.harman_blend,
                    target=_target(args),
                    q_range=list(args.q_range) if args.q_range else None,
                    freq_range=list(args.freq_range), fir_max_hz=args.fir_max_hz,
                    correct_hz=list(args.correct_range) if args.correct_range else None)
    print()
    print("  Filter   Fc (Hz)        Q   Gain (dB)")
    print("  ------   -------   ------   ---------")
    for i, f in enumerate(project["auto"]["filters"], start=1):
        print(f"  {i:>6}   {f['fc']:>7.1f}   {f['q']:>6.2f}   {f['gain_db']:>+9.2f}")
    residual = layers.auto_residual_points(project)
    if fir_mode:
        print()
        if residual:
            db = [p[1] for p in residual]
            print(f" Precise part (FIR): {len(residual)} points, {residual[0][0]:.0f}-"
                  f"{residual[-1][0]:.0f} Hz, {min(db):+.2f} to {max(db):+.2f} dB")
        else:
            print(" Precise part (FIR): none (the range is too narrow)")
    notches = project["auto"].get("notches", [])
    if notches:
        print()
    for lo, hi, depth in notches:
        print(f" Notch left alone: {lo:.0f}-{hi:.0f} Hz, {depth:.1f} dB deep")
    print()
    print(f" Preamp:    {layers.preamp_db(project):+.2f} dB (all layers)")
    print()
    layers.save_project(project, args.project)
    print(f"[curvegen] EQ project written: {args.project}")
    _project_outputs(args, project)
    return 0


def cmd_layers(args: argparse.Namespace) -> int:
    project = layers.load_project(args.project)
    if args.bands:
        layers.set_graphic_bands(project, args.bands)
        layers.save_project(project, args.project)
        print(f"[curvegen] Graphic layer switched to {args.bands} bands: {args.project}")
    if args.curve or args.clear_curve:
        if args.curve:
            layers.set_curve_from_file(project, args.curve)
            print(f"[curvegen] Curve layer: {len(project['curve']['points'])} points from "
                  f"{args.curve}")
        else:
            project["curve"]["points"] = []
            print("[curvegen] Curve layer cleared")
        layers.save_project(project, args.project)
    if not (args.eqapo or args.json or args.bands or args.preset or args.curve or args.clear_curve):
        print(layers.render_eqapo(project), end="")
    _project_outputs(args, project)
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    if Path(args.project).exists():
        project = layers.load_project(args.project)
        if args.sample_rate and int(args.sample_rate) != int(project["sample_rate"]):
            print(f"[curvegen] error: {args.project} is a {project['sample_rate']} Hz project; "
                  f"--sample-rate is only for a new one", file=sys.stderr)
            return 2
    else:
        project = layers.new_project(args.sample_rate or layers.DEFAULT_SAMPLE_RATE)
    try:
        got = eqapo_import.import_into(project, args.input, channel=args.channel,
                                       replace=args.replace, use_preamp=args.use_preamp,
                                       stream_channels=args.stream_channels)
    except ValueError as e:
        print(f"[curvegen] error: {e}", file=sys.stderr)
        print("[curvegen] Nothing was imported; the project is unchanged.", file=sys.stderr)
        return 1
    fl = got["filters"]
    on = sum(1 for f in fl if f["enabled"])
    print(f"[curvegen] Imported {args.input}"
          + (f" (channel {args.channel})" if args.channel else ""))
    print(f"  Filters:  {len(fl)} to the user layer ({on} on, {len(fl) - on} off)")
    for i, f in enumerate(fl, start=1):
        print(f"  {i:>6}   {f['type']:<3}  {f['fc']:>8.1f} Hz   Q {f['q']:>6.3f}   "
              f"{f['gain_db']:>+7.2f} dB" + ("" if f["enabled"] else "   (off)"))
    if got["curve"]:
        print(f"  Curve:    {len(got['curve'])} GraphicEQ points to the curve layer"
              + ("  (resampled to fit)" if got["curve_thinned"] else ""))
    if got["preamp_db"]:
        if args.use_preamp:
            print(f"  Preamp:   {got['preamp_db']:+.2f} dB, now the project's preamp")
        else:
            print(f"  Preamp:   {got['preamp_db']:+.2f} dB in the file, not used (project preamp: "
                  f"{project['preamp_db']}; --use-preamp takes the file's)")
    if args.replace:
        print("  Replaced the user layer and curve layer.")
    layers.save_project(project, args.project)
    print(f"[curvegen] EQ project written: {args.project}")
    json_path, args.json = args.json, None
    _project_outputs(args, project)
    if json_path:
        # The plot report, led by what came in (the GUI shows its summary).
        report = layers.plot_report(project)
        report["kind"], report["title"] = "import", "Import"
        report["summary"][:0] = [
            f"Imported {Path(args.input).name}" + (f", channel {args.channel}" if args.channel else "")
            + f": {len(fl)} filter(s) to the user layer ({len(fl) - on} off)"
            + (f", {len(got['curve'])} curve point(s)" if got["curve"] else "")
            + (f"; the file's preamp {got['preamp_db']:+.2f} dB "
               + ("is the project's now" if args.use_preamp else "is not used")
               if got["preamp_db"] else "") + "."]
        layers.write_report(report, json_path)
        print(f"[curvegen] Plot report written: {json_path}")
    return 0


def main(argv: "list[str] | None" = None) -> None:
    # Output must never kill a run. On Windows a redirected stdout (the GUI's
    # pipe, a file, a scheduled task) is encoded in the ANSI code page --
    # cp1252 on an English install -- and the box-drawing rules this CLI used
    # to print raised UnicodeEncodeError there, so every `measure` the GUI ran
    # failed with exit 1. The CLI's own text is ASCII now; this covers what it
    # echoes back, such as a file name the code page cannot represent.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")

    parser = argparse.ArgumentParser(
        prog="eq-curvegen",
        description="Acoustic room-correction EQ curve generator",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # measure
    p_meas = sub.add_parser("measure", help="Analyse a WAV file and generate a preset")
    p_meas.add_argument("--input",    required=True,  help="Input WAV file")
    p_meas.add_argument("--output",   required=True,  help="Output preset JSON file")
    p_meas.add_argument("--ir",       action="store_true", help="Treat input as impulse response")
    p_meas.add_argument("--harman",   action="store_true", help="Blend toward the Harman in-room target (Olive et al. 2013, trained listeners)")
    p_meas.add_argument("--harman-blend", type=float, default=0.5,
                        help="Harman blend amount, 0 = flat target, 1 = full Harman (default: 0.5). "
                             "Only meaningful with --harman.")
    p_meas.add_argument("--target",   default=None, metavar="FILE",
                        help="Target / house curve file ('Hz dB' lines, REW format): the response "
                             "wanted after correction, instead of flat. Not with --harman.")
    p_meas.add_argument("--channel",  type=int, default=0, help="Audio channel to use (default: 0)")
    p_meas.add_argument("--max-gain", type=float, default=12.0, help="Max gain per band in dB")
    p_meas.add_argument("--no-preamp", action="store_true", help="Disable auto preamp headroom")
    p_meas.add_argument("--q",        type=float, default=1.0,
                        help="Q the playback chain will use; affects both the solved "
                             "band gains and the auto-preamp headroom, so it must "
                             "match what actually gets applied (default: 1.0)")
    p_meas.add_argument("--name",     default="", help="Preset name (default: input filename)")
    p_meas.add_argument("--min-snr", type=float, default=measurement.DEFAULT_MIN_SNR_DB,
                        metavar="DB", help=MIN_SNR_HELP)
    p_meas.add_argument("--mic-cal",  default=None, metavar="FILE",
                        help="Microphone calibration file ('Hz dB' lines: .txt/.frd/.cal). "
                             "Its deviation is subtracted from the measurement before solving.")

    # eqapo
    p_eqapo = sub.add_parser(
        "eqapo",
        help="Analyse a WAV file and write an Equalizer APO config (offline real-world validation)",
    )
    # Not `required=True`: --channel-input supplies its own files, one per
    # channel, and then there is no single --input to name. cmd_eqapo checks
    # that exactly one of the two was given, which lets the error say what to
    # do instead of argparse's bare "--input is required".
    p_eqapo.add_argument("--input",    default=None,
                          help="Input WAV file. Required unless --channel-input is used.")
    p_eqapo.add_argument("--output",   required=True,  help="Output Equalizer APO config (.txt) file")
    p_eqapo.add_argument("--ir",       action="store_true", help="Treat input as impulse response")
    p_eqapo.add_argument("--harman",   action="store_true", help="Blend toward the Harman in-room target (Olive et al. 2013, trained listeners)")
    p_eqapo.add_argument("--harman-blend", type=float, default=0.5,
                          help="Harman blend amount, 0 = flat target, 1 = full Harman (default: 0.5). "
                               "Only meaningful with --harman.")
    p_eqapo.add_argument("--target",   default=None, metavar="FILE",
                          help="Target / house curve file ('Hz dB' lines, REW format): the response "
                             "wanted after correction, instead of flat. Not with --harman.")
    p_eqapo.add_argument("--channel",  type=int, default=0, help="Audio channel to use (default: 0)")
    p_eqapo.add_argument("--max-gain", type=float, default=12.0, help="Max gain per band in dB")
    p_eqapo.add_argument("--no-shelves", action="store_true",
                          help="Parametric mode: peaking filters only (by default a low and a high "
                               "shelf are also tried for the broad shape, and kept if flatter)")
    p_eqapo.add_argument("--rolloff-db", type=float, default=flatten.ROLLOFF_DB, metavar="DB",
                          help="Leave the speaker's own roll-off alone: correct only between the "
                               "lowest and highest frequency within DB of the mid band (default "
                               f"{flatten.ROLLOFF_DB:g}; 0 = the whole range)")
    p_eqapo.add_argument("--fit-smoothing", type=_smoothing_arg, default=None, metavar="N|var",
                         help=SMOOTHING_HELP + f"default {measurement.DEFAULT_FIT_SMOOTHING}")
    p_eqapo.add_argument("--min-dip", type=float, default=parametric.MIN_DIP_DB, metavar="DB",
                         help=MIN_DIP_HELP)
    _add_transition_args(p_eqapo)
    p_eqapo.add_argument("--correct-range", type=float, nargs=2, default=None, metavar=("LO", "HI"),
                          help=CORRECT_RANGE_HELP)
    p_eqapo.add_argument("--notch-depth", type=float, default=0.0, metavar="DB",
                         help="Parametric mode: leave alone a dip at least DB below its "
                              "surroundings and at most "
                              f"1/{round(1 / flatten.NOTCH_MAX_WIDTH_OCT)} octave wide (a "
                              "cancellation: boost only adds a resonance heard everywhere but "
                              f"at the mic). Default 0 = off; {flatten.NOTCH_DEPTH_DB:g} is "
                              "the inverse mode's")
    p_eqapo.add_argument("--min-snr", type=float, default=measurement.DEFAULT_MIN_SNR_DB,
                         metavar="DB", help=MIN_SNR_HELP)
    p_eqapo.add_argument("--no-preamp", action="store_true", help="Disable auto preamp headroom")
    p_eqapo.add_argument("--q",        type=float, default=eqapo_export.DEFAULT_Q,
                          help=f"Shared Q for every band in graphic mode (default: "
                               f"{eqapo_export.DEFAULT_Q}). Ignored by --mode parametric, "
                               f"which chooses a Q per filter.")
    p_eqapo.add_argument("--channels", default=None, metavar="SPEC",
                          help="Correct several channels of --input separately, e.g. "
                               "'L,R' or 'all'. Positions are Equalizer APO acronyms "
                               "(L R C LFE RL RR RC SL SR) or 1-based numbers. Emits a "
                               "Channel: block per speaker.")
    p_eqapo.add_argument("--channel-input", action="append", default=None, metavar="LABEL=PATH",
                          help="One measurement file per channel, repeatable, e.g. "
                               "--channel-input L=left.wav --channel-input R=right.wav. "
                               "This is the usual shape for real measurements, since a "
                               "speaker is measured by playing the sweep through it alone.")
    p_eqapo.add_argument("--preset", default=None,
                          help="Also write the same correction as a filter preset (version 2) "
                               "for this project's own engine (eq-curvegen send). With "
                               "--channels / --channel-input each filter is limited to its "
                               "channel and --match-channels trims become channel gains.")
    p_eqapo.add_argument("--match-channels", action="store_true",
                          help="Also correct level imbalance between channels, by "
                               "trimming louder channels down to the quietest. Off by "
                               "default: with a single microphone a measured imbalance "
                               "is often the mic's position rather than the speakers, "
                               "and matching it would move the stereo image.")
    p_eqapo.add_argument("--mode", choices=("graphic", "parametric"), default="parametric",
                          help="parametric (default): best-fit auto-EQ, the solver chooses "
                               "each filter's centre frequency, Q and gain. "
                               "graphic: gains only, on the fixed 10-band ISO grid at a "
                               "shared Q -- what DSP::Equalizer10Band can apply. Both are "
                               "written for Equalizer APO here; `measure` (the JSON preset "
                               "for this project's own engine) is always graphic.")
    p_eqapo.add_argument("--filters", type=int, default=parametric.DEFAULT_FILTERS,
                          help=f"Maximum filters to fit in parametric mode (default: "
                               f"{parametric.DEFAULT_FILTERS}). Fewer are emitted when extra "
                               f"filters would not measurably improve the fit.")
    p_eqapo.add_argument("--q-range", type=float, nargs=2, metavar=("MIN", "MAX"),
                          default=list(parametric.DEFAULT_Q_RANGE),
                          help=f"Q bounds for parametric mode (default: "
                               f"{parametric.DEFAULT_Q_RANGE[0]:g} {parametric.DEFAULT_Q_RANGE[1]:g})")
    p_eqapo.add_argument("--freq-range", type=float, nargs=2, metavar=("MIN", "MAX"),
                          default=list(parametric.DEFAULT_FREQ_RANGE),
                          help=f"Centre-frequency bounds in Hz for parametric mode (default: "
                               f"{parametric.DEFAULT_FREQ_RANGE[0]:g} "
                               f"{parametric.DEFAULT_FREQ_RANGE[1]:g}). Also clamped to the "
                               f"measured range and to Nyquist.")
    p_eqapo.add_argument("--mic-cal", default=None, metavar="FILE",
                          help="Microphone calibration file ('Hz dB' lines: .txt/.frd/.cal). "
                               "Its deviation is subtracted from every measurement before solving.")

    # visualize
    p_vis = sub.add_parser(
        "visualize",
        help="Build a 4-stage FFT+CPB validation report (recorded input / curve / expected / recorded output)",
    )
    p_vis.add_argument("--input",           required=True, help="Recorded input measurement (stage 1)")
    p_vis.add_argument("--recorded-output", default=None,
                        help="Recorded output measurement (stage 4), taken after applying the "
                             "correction. Optional -- omit if you haven't re-measured yet.")
    p_vis.add_argument("--output",          required=True, help="Output report image (e.g. report.png)")
    p_vis.add_argument("--input-format",    default=None,
                        help="Loader format for --input (default: auto-detect from extension, "
                             "falling back to 'wav'). See curvegen/loaders.py.")
    p_vis.add_argument("--output-format",   default=None,
                        help="Loader format for --recorded-output (default: same auto-detection as --input-format)")
    p_vis.add_argument("--ir",              action="store_true",
                        help="Treat --input/--recorded-output as impulse responses rather than raw recordings")
    p_vis.add_argument("--channel",         type=int, default=0, help="Channel to use for --input (default: 0)")
    p_vis.add_argument("--output-channel",  type=int, default=0, help="Channel to use for --recorded-output (default: 0)")
    p_vis.add_argument("--harman",          action="store_true", help="Blend toward the Harman in-room target (Olive et al. 2013, trained listeners)")
    p_vis.add_argument("--target",          default=None, metavar="FILE",
                       help="Target / house curve file ('Hz dB' lines). Not with --harman.")
    p_vis.add_argument("--max-gain",        type=float, default=flatten.MAX_GAIN_DB, help="Max gain per band in dB")
    p_vis.add_argument("--q",               type=float, default=1.0, help="Shared Q factor for every band (default: 1.0)")
    p_vis.add_argument("--cpb-fraction",    type=float, default=visualize.CPB_FRACTION,
                        help=f"Fractional-octave width for the CPB view (default: {visualize.CPB_FRACTION:.4f} = 1/3 octave)")

    # plot
    p_plot = sub.add_parser("plot", help="Plot frequency response and correction curve")
    p_plot.add_argument("--input",   required=True, help="Input WAV file")
    p_plot.add_argument("--ir",      action="store_true")
    p_plot.add_argument("--channel", type=int, default=0)

    # send
    p_send = sub.add_parser("send", help="Send a preset JSON to the running daemon")
    p_send.add_argument("--preset", required=True,
                        help="Preset JSON file: version 1 (10 bands, sent with set_bands) or "
                             "version 2 (a filter list, sent with set_filters)")
    p_send.add_argument("--socket", default=None, metavar="ENDPOINT",
                        help="The daemon's IPC endpoint (default: /tmp/eq-daemon.sock; on "
                             "Windows the named pipe \\\\.\\pipe\\eq-daemon; or "
                             "EQ_DAEMON_ENDPOINT)")

    # autoeq
    p_auto = sub.add_parser("autoeq", help="Best-fit auto-EQ from an IR -> EQ project (+ APO config)")
    p_auto.add_argument("--ir", required=True, help="Impulse-response WAV (sweep, MLS or noise H1)")
    p_auto.add_argument("--channel", type=int, default=0, help="Channel of --ir (default: 0)")
    p_auto.add_argument("--mic-cal", default=None, metavar="FILE", help="Microphone calibration file")
    p_auto.add_argument("--project", required=True,
                        help="EQ project JSON to write. If it exists, only its auto layer is "
                             "replaced; the graphic and user layers are kept.")
    p_auto.add_argument("--sample-rate", type=int, default=None,
                        help="Playback rate the filters are designed for (default: the IR's)")
    p_auto.add_argument("--bands", type=int, choices=sorted(layers.ISO_BANDS), default=None,
                        help=f"Graphic band set of a new project (default: {layers.DEFAULT_ISO_BANDS})")
    p_auto.add_argument("--mode", choices=layers.AUTO_MODES, default="parametric",
                        help="parametric (default): every correction a biquad. hybrid: a few "
                             "wide bells (Q <= 1.4) for the broad shape and the precise rest "
                             "as an FIR (this engine) / a GraphicEQ line (Equalizer APO), "
                             "fitted to a 1/12-octave smoothed measurement. fir: no filters, "
                             "the whole correction as that FIR, 1/12 octave, narrow notches "
                             "left alone (--notch-depth). inverse: no filters, the measured "
                             "response flipped around the target, 1/24 octave, every dip "
                             "filled (--fit-smoothing none: the raw response). Every mode "
                             "leaves the speaker's dead zones alone, keeps boosts within "
                             "--max-gain, and its preamp takes the largest boost")
    p_auto.add_argument("--filters", type=int, default=None,
                        help=f"Most filters (default: {parametric.DEFAULT_FILTERS}; "
                             f"{layers.HYBRID_FILTERS} with --mode hybrid; none with fir / inverse)")
    p_auto.add_argument("--max-gain", type=float, default=parametric.MAX_GAIN_DB)
    p_auto.add_argument("--max-cut", type=float, default=None, metavar="DB",
                        help=f"fir / inverse modes: deepest cut (default {layers.INVERSE_MAX_CUT_DB:g} dB; "
                             "boosts stay within --max-gain)")
    p_auto.add_argument("--notch-depth", type=float, default=None, metavar="DB",
                        help=f"parametric, fir and inverse modes: leave alone a dip at least DB below "
                             f"its surroundings and at most 1/{round(1 / layers.NOTCH_MAX_WIDTH_OCT)} "
                             "octave wide (a cancellation boost cannot fill); default "
                             + ", ".join(f"{k} {v:g}" for k, v in layers.MODE_NOTCH_DEPTH.items())
                             + "; 0 = fill every dip")
    p_auto.add_argument("--fit-smoothing", type=_smoothing_arg, default=None, metavar="N|var",
                        help=SMOOTHING_HELP + "default " + ", ".join(
                            f"{k} {v}" for k, v in layers.MODE_SMOOTHING.items()))
    p_auto.add_argument("--min-dip", type=float, default=parametric.MIN_DIP_DB, metavar="DB",
                        help=MIN_DIP_HELP)
    _add_transition_args(p_auto)
    p_auto.add_argument("--min-snr", type=float, default=measurement.DEFAULT_MIN_SNR_DB,
                        metavar="DB", help=MIN_SNR_HELP)
    p_auto.add_argument("--harman", action="store_true")
    p_auto.add_argument("--harman-blend", type=float, default=0.5)
    p_auto.add_argument("--target", default=None, metavar="FILE",
                        help="Target / house curve file ('Hz dB' lines, REW format), stored in "
                             "the project. Not with --harman.")
    p_auto.add_argument("--q-range", type=float, nargs=2, default=None,
                        help=f"Q bounds (default: {parametric.DEFAULT_Q_RANGE[0]:g} "
                             f"{parametric.DEFAULT_Q_RANGE[1]:g}; {layers.HYBRID_Q_RANGE[0]:g} "
                             f"{layers.HYBRID_Q_RANGE[1]:g} with --mode hybrid)")
    p_auto.add_argument("--freq-range", type=float, nargs=2, default=list(parametric.DEFAULT_FREQ_RANGE))
    p_auto.add_argument("--correct-range", type=float, nargs=2, default=None, metavar=("LO", "HI"),
                        help=CORRECT_RANGE_HELP)
    p_auto.add_argument("--fir-max-hz", type=float, default=None,
                        help="--mode fir: highest frequency the precise part corrects (default: "
                             "the top of --freq-range). Above a room's transition frequency "
                             "(about 200-500 Hz) the response changes with every step of the "
                             "listener, so a precise correction there fits one point only")
    p_auto.add_argument("--eqapo", default=None, help="Also write the combined Equalizer APO config")
    p_auto.add_argument("--json", default=None, help="Also write the plot report (GUI)")
    p_auto.add_argument("--preset", default=None,
                        help="Also write the combined chain as a filter preset (version 2) "
                             "for this project's own engine (eq-curvegen send)")

    # layers
    p_lay = sub.add_parser("layers", help="Render an EQ project to an APO config / plot report")
    p_lay.add_argument("--project", required=True, help="EQ project JSON")
    p_lay.add_argument("--bands", type=int, choices=sorted(layers.ISO_BANDS), default=None,
                       help="Switch the graphic layer to this band set first (keeps its shape) "
                            "and save the project")
    p_lay.add_argument("--eqapo", default=None, help="Write the combined Equalizer APO config")
    p_lay.add_argument("--json", default=None, help="Write the plot report (GUI)")
    p_lay.add_argument("--preset", default=None,
                       help="Write the combined chain as a filter preset (version 2) for "
                            "this project's own engine (eq-curvegen send)")
    g_curve = p_lay.add_mutually_exclusive_group()
    g_curve.add_argument("--curve", default=None, metavar="FILE",
                         help="Set the curve layer from a 'Hz dB' file (REW format; gains "
                              "within +/-30 dB) and save the project")
    g_curve.add_argument("--clear-curve", action="store_true",
                         help="Empty the curve layer and save the project")

    p_imp = sub.add_parser(
        "import", help="Read an Equalizer APO config or a REW filter export into an EQ project")
    p_imp.add_argument("--input", required=True,
                       help="Equalizer APO config (config.txt or an included file) or a Room EQ "
                            "Wizard filter export ('Filter Settings file')")
    p_imp.add_argument("--project", required=True,
                       help="EQ project JSON to import into (created if missing)")
    p_imp.add_argument("--channel", default=None,
                       help="Take this channel's chain (an Equalizer APO label such as L or R, or "
                            "a 1-based number). Needed when the file treats channels differently")
    p_imp.add_argument("--stream-channels", type=int, default=2,
                       help="Channels in the playback stream that must agree without --channel "
                            "(default 2)")
    p_imp.add_argument("--replace", action="store_true",
                       help="Replace the project's user filters and curve layer instead of adding "
                            "to them")
    p_imp.add_argument("--use-preamp", action="store_true",
                       help="Make the file's Preamp the project's preamp (default: keep the "
                            "project's, normally \"auto\")")
    p_imp.add_argument("--sample-rate", type=int, default=None,
                       help="Sample rate of a new project (default 48000)")
    p_imp.add_argument("--eqapo", default=None, help="Also write the combined Equalizer APO config")
    p_imp.add_argument("--json", default=None, help="Also write the plot report (GUI)")
    p_imp.add_argument("--preset", default=None,
                       help="Also write the combined chain as a version-2 filter preset "
                            "(eq-curvegen send)")

    args = parser.parse_args(argv)

    handlers = {
        "measure":   cmd_measure,
        "eqapo":     cmd_eqapo,
        "visualize": cmd_visualize,
        "plot":      cmd_plot,
        "send":      cmd_send,
        "autoeq":    cmd_autoeq,
        "layers":    cmd_layers,
        "import":    cmd_import,
    }
    sys.exit(handlers[args.command](args))


if __name__ == "__main__":
    main()
