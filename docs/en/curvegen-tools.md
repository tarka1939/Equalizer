# Measurement capture tooling

*English · [Polski](../pl/curvegen-tools.md)*

Exponential-sine-sweep (Farina) capture and deconvolution: play a log sweep,
record it, and recover an impulse response that `eq-curvegen ... --ir` can read.

These exist because [REW](https://www.roomeqwizard.com/) is the tool
`TEST_PLAN.md` §3.1 assumes, and it is not installed on every machine used on
this project. They were written for the Phase 3 run recorded in
[`TEST_RESULTS.md`](TEST_RESULTS.md) and are kept here so that run is
reproducible.

**They are deliberately *not* part of the `curvegen` package.** `curvegen`
reads measurement files; it does not touch audio hardware, and it has no
`sounddevice` dependency. Keeping capture separate preserves that split — the
pipeline stays testable without a sound card.

## Requirements

`sweep.py` needs only `numpy`. `capture.py` additionally needs `scipy` and
`sounddevice`, which is **not** a declared dependency of `eq-curvegen`:

```bash
pip install sounddevice
```

## Use

List the WASAPI devices, then measure, naming the playback device and the
microphone by any unique part of their names:

```bash
python capture.py --list
python capture.py room_before.wav 0.10 --out-dev DC04U --in-dev "Zestaw mikrofonów"
```

The second argument is playback amplitude. `--out-dev` / `--in-dev` default to
the `OUT_DEV` / `IN_DEV` names at the top of `capture.py`. Devices are matched
by name, not index, because indices are reassigned whenever any endpoint
appears or disappears — a stale one silently measures the wrong speaker.

The sweep plays at the playback device's own mix rate (shown by `--list`), and
the IR is written at that rate. That keeps the chain under test free of
resampling, and since CurveGen models a curve at its input file's rate, the
solved curve matches what Equalizer APO actually runs. If the mic's rate
differs, Windows converts the capture side.

### Measuring one speaker at a time

A correction curve is per-speaker, so the sweep has to come out of one speaker
alone. Playing it through both at once measures their *sum* at the microphone,
where the two arrivals comb-filter against each other — a result that describes
neither speaker.

```bash
python capture.py room_L.wav --channel L      # one speaker
python capture.py --channels L,R --prefix room  # both, in sequence
```

The second form prompts between takes and writes `room_L.wav` and
`room_R.wav`, which is exactly what

```bash
eq-curvegen eqapo --channel-input L=room_L.wav --channel-input R=room_R.wav --ir --output curve.txt
```

consumes. `--channel` accepts `L`, `R`, `C`, `LFE`, `RL`, `RR`, `SL`, `SR`, a
1-based number, or `all`. Channel counts are detected (plug and play): the
streams are opened without format conversion, so only the endpoints' own
formats work, and neither the reported channel count nor PortAudio's settings
check says which that is. Before anything plays, the tools open (and close,
without starting) the play-and-record stream with the output's reported count
then 2, and the input with 1, its reported count, then 2, and use the first
pair that opens; `--out-channels` forces the output count. A MAYA44 USB opens
only with all 4 of its Line inputs. The microphone is input 1, or
`--in-channel N`; the level check reports every input's peak and says if the
mic seems to be on another one. A position is placed by Equalizer APO's layout
for the output count, so on 4 channels `RL` and `RR` are outputs 3 and 4 (on
7.1 they are 5 and 6), and a position the device does not open with is refused
before anything plays. `livetest.py devices` reports what each output opens
with (`playable_channels`); the GUI's Measure & Test tab offers `RL`, `RR` and
*L, R, RL, RR* only for an output that opens with 4, and a *Microphone is on*
picker.

The sweep runs from 20 Hz to 0.95 x Nyquist (22.8 kHz at 48 kHz) and its
fade-out spans only the last 2% of frequency. It used to stop at exactly
20 kHz with a 50 ms fade, which the deconvolution squares: a flat system read
-59 dB at 20 kHz, and the auto-EQ took that for the speaker.

Only the playback routing knows about channels — `sweep.py`'s generation and
deconvolution are untouched, so the validation below still covers the part that
matters. Aim for an input peak near
−6 dBFS with no clipping; `capture.py` prints peak and SNR after each take and
flags clipping. If no level gives both adequate peak and SNR, the ambient noise
floor is too high — measure when it is quieter rather than pushing the level.

Every take starts with 2 s of silence (`capture.SILENCE_S`; `livetest.py
capture --silence SEC`). Its spectrum against the recording's while the
signal played goes next to the IR as `<stem>.snr.json`, and the auto-EQ
(`eq-curvegen eqapo / measure / autoeq`, `--min-snr`, default 10 dB) leaves
alone every frequency where the speaker was not that far above it.
Beside the IR, every take also writes `<stem>.played.wav` (the output
buffer as played: all channels, silence, excitation, pre-EQ) and
`<stem>.recorded.wav` (the raw input of the microphone's channel), float32
(`capture.write_signals`); `loopback.py` does the same next to `--json` or
at `--save PREFIX`, one recording per take.
`livetest.py capture --min-snr DB` draws the report's dead zones at the
same threshold (0 = none); the GUI passes one value to all three. Keep the
sidecar with the IR when you copy or rename one.

Run from this directory: `capture.py` imports `sweep` as a sibling module.

The resulting WAV is an impulse response, so pass `--ir`:

```bash
eq-curvegen eqapo --input room_before.wav --ir --output room_curve.txt
```

### Digital loopback: what the audio engine actually applies

`loopback.py` plays the sweep to a render endpoint and records that endpoint's
WASAPI *loopback* — the mix after its APOs have processed it — then compares
the measured transfer function with the response an Equalizer APO config
should produce. No microphone and no room are involved, and the absolute level
is kept, so a `Preamp:` line is checked as well:

```bash
python loopback.py --list                                 # endpoints and mix rates
python loopback.py --device DC04U                         # expect flat: nothing installed
python loopback.py --device DC04U --expect curve.txt      # expect exactly this config
# eq-daemon on Windows: play on its source, record its sink, judge against the preset
python loopback.py --device "CABLE Input" --record DAC --daemon --expect-preset curve.json
```

`--record DEVICE` records another output's loopback than the one played on
(the daemon's sink). `--expect-preset` takes a version-1 or version-2 preset
(filters with their channels and channel gains, and a FIR, which must be
for the stream's rate) instead of an Equalizer APO config. `--daemon
[ENDPOINT]` reads `get_state` before and after each take and retakes any
take during which the daemon counted an underrun or an overrun.

It exits non-zero unless every point from 30 Hz to 16 kHz is within
`--tolerance` (0.25 dB). Both streams get a WASAPI buffer as long as the
whole take, so a late Python thread can neither starve the player nor
overflow the recorder, and loopback packets are read as they come rather than
through soundcard's `record()`, which pads any wait with zeros. Before judging
anything it checks each take, and retakes it if digital silence interrupts
the sweep, if the capture stalled for over 2 s, or if the recording stopped
early. WASAPI's "data discontinuity" flags are only reported: takes carrying
them came back bit-exact. Two clean takes must also agree to 0.02 dB
(`--takes 1` skips that). If no trustworthy take arrives within
`--max-takes` (8), it prints `RIG FAILURE` and exits **2**, which says
nothing about the engine; exit 1 is a real mismatch. On an idle desktop the
first two takes pass; a loaded VM needed this (`LIVE_TEST_PLAN.md` F13). It is the digital half of
[`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md): it proves the right curve is in
the audio path before an acoustic measurement judges what that curve does to
the room.

Needs `pip install soundcard` (WASAPI loopback, which `sounddevice`'s PortAudio
build does not expose) as well as `sounddevice`. Endpoints are chosen by name
substring, never by index, and the sweep plays at the endpoint's own mix rate
so the engine never resamples. Both choices fix live failures: see
`LIVE_TEST_PLAN.md` findings F1 and F2.

It divides spectra directly instead of using `deconvolve()`. Over a digital
path division is exact, and windowing an IR is not — `deconvolve()` still
leaves ~0.1 dB at 31–62 Hz (see "What has been verified"). Validated
offline against a simulated engine, at 44.1 and 48 kHz, with a latency offset
and with different curves on L and R: max error 0.0001 dB. A deliberately
wrong expectation (L and R swapped) fails by 9.2 dB. On real hardware, a
bypassed DC04U measured 0.000 dB.

### For the GUI: `livetest.py` and `--json` reports

The GUI's **Measure & Test** tab (`GUI_LIVE_TESTS.md`) drives these tools as
subprocesses and never parses their text. `livetest.py` wraps each live-test
step and writes a JSON report (`report.py` documents the schema: plots, pass
criteria, files written); `loopback.py --json PATH` writes the same kind of
report next to its usual output and exit code.

```bash
python livetest.py devices --json d.json                     # WASAPI devices + mix rates
python livetest.py level   --out-dev DC04U --in-dev UMIK --amp 0.03 --channel L --json l.json
python livetest.py capture --out-dev DC04U --in-dev UMIK --amp 0.03 --channel L --takes 3 \
                           --prefix run/before_L --mic-cal umik.txt --json c.json
python livetest.py analyze --ir a.wav b.wav c.wav --json a.json      # L3.1 repeatability
python livetest.py predict --config curve.txt --channel-ir L=before_L_take1.wav --json p.json
python livetest.py compare --config curve.txt --before-ir L=b.wav --after-ir L=a.wav --json r.json
python livetest.py l2configs --out-dir run --json g.json             # L2.1-L2.3 configs
# other excitations (see "Other measurement methods" below):
python livetest.py capture ... --method mls [--mls-order 16]
python livetest.py capture ... --method noise --noise pink|white [--noise-dur 10]
python livetest.py compare-methods --out-dev DC04U --in-dev UMIK --amp 0.03 --channel L \
                           --methods sweep,mls,noise --prefix run/methods_L --json m.json
```

`level`, `capture` and `compare-methods` play audio and refuse `--amp` above
0.708 (−3 dBFS; −6 until 2026-12-14). `--amp` is the peak for every method; MLS is played a further
3 dB down (`excitation.pick_level`). `compare-methods` takes one IR per method
(`<prefix>_<method>.wav`), overlays them (`excitation.compare_responses`),
plots each one's difference from the sweep, each one's spectrum at the
microphone against the silence before it and, for noise, the coherence; it
has no pass mark (the methods differ by design), only the largest band
difference above 100 Hz as information. `capture.measure_take(method=...)`
does the playing, `capture.recover_ir` the analysis. A take that clips, whose
silence is within 3 dB of its signal (a loud event: Windows notifications,
TEST_RESULTS run 16) or whose recording jumps is played again, up to 3 times
(`attempts` in its stats).
Every other step is offline. The verdicts follow `LIVE_TEST_PLAN.md` L3 and
are computed as Run 1 computed them (1/3-octave band values, referenced to
1 kHz, RMS of the bands above 100 Hz). `compare` also reports a second,
informational score (`dense` in its data, a line in its summary): the
1/6-octave response every 1/6 octave from 100 Hz to the top of the passband,
relative to its mean level, which does not penalise a curve for a notch it
leaves alone on one of the eight bands. `--smoothing` changes only the plots.
`--mic-cal` takes the usual `Hz dB [phase]` calibration file and subtracts it
(`eq-curvegen measure/eqapo --mic-cal` does the same before solving).
`predict` and `compare` take `--target FILE` (the same `Hz dB` format, a
target / house curve): every RMS and worst-band figure is then the deviation
from that target instead of from flat, and "flatter" reads "closer to the
target". The model check (L3.3) does not depend on it.
Exit codes: 0 pass/informational, 1 fail, 2 error, and the report says why.
Tested without a device in `tests/test_livetest.py` (synthetic IRs, a fake
`sounddevice`, synthetic loopback takes).

### Never analyse the raw sweep or its recording

`capture.py` writes the deconvolved impulse response, which is the only thing
CurveGen should see. **A raw sweep — or a recording of one — is not a valid
input, with or without `--ir`.**

A log sweep is *pink*, not flat. Its time-domain amplitude is constant (every
frequency is played at the same level, peak 1.0 throughout), but it spends
equal *time* per octave and therefore deposits equal *energy* per octave — and
each octave up is twice as wide in hertz, so energy per hertz halves. Measured
on this sweep: every octave from 31 Hz to 16 kHz carries the same energy to
within 0.01 dB, while the spectrum falls at **−3.02 dB/octave** (theory:
−3.01).

That slope is the whole point of the design: constant drive level protects the
amplifier's headroom, while equal energy per octave puts the most energy at low
frequencies, where room noise is worst and SNR is hardest to get. The
`inverse_filter` rises at exactly +3.01 dB/octave to cancel it — the product of
the two is flat to −0.00 dB/decade, which is why deconvolution yields a delta.

But CurveGen has no way to distinguish a sloped *stimulus* from a sloped
*room*. Analyse a raw sweep and it will confidently invert the sweep's own
design into the curve: −12.00 dB at 31 Hz, +12.00 dB at 16 kHz, two bands
pinned at the ±12 dB clip limit. See the input table in
[`TEST_PLAN.md`](TEST_PLAN.md) §3.

## Other measurement methods: MLS and noise (H1)

`livetest.py capture` and the GUI default to MLS (since 2026-12-04, the
thesis advisor's preference; `--method sweep` for the sweep), and
`capture.py` / `loopback.py` play the sweep. `curvegen/excitation.py` turns two other
stimuli into the same kind of impulse response, so everything downstream is
unchanged and the three can be compared on one plot
(`excitation.compare_responses`):

| Method | Signal | Deconvolution | Watch out for |
|---|---|---|---|
| Sweep | `sweep.make_sweep` | `sweep.deconvolve` (Farina) | -- (distortion is separated out) |
| MLS | `excitation.make_mls(order)`, played >= 2 periods back to back | `excitation.mls_ir` (first period = warm-up) | Distortion smears over the whole IR; so would clock drift, which `capture.py` measures and takes out first (`excitation.timing` / `undrift`, also for noise; the take's `drift_ppm`), playing a take whose recording jumps again (`jump_samples`); 3 dB more energy than a sweep at the same peak (`pick_level`) |
| Noise | `excitation.make_noise("pink"\|"white", n, sr, seed)` | `excitation.h1_ir` (H1 = Gxy/Gxx, plus coherence) | Needs the exact played signal (keep the seed); Welch segments shorter than the room's decay bias it low -- low coherence says so |

Unlike `measurement.load_wav`, which only has the recording, H1 divides by
the played signal's own spectrum, so pink noise measures a flat room as flat.
Validated offline in `tests/test_excitation.py`: on a known biquad room all
three agree within 0.5 dB from 40 Hz to 16 kHz.

## What has been verified

`sweep.py`'s deconvolution is validated offline — synthesise a sweep, push it
through a biquad cascade whose response is known in closed form, deconvolve,
and compare against `curvegen.response.evaluate_eq_response_db`. Recovery
error, referenced to 1 kHz:

| | 31 Hz | 62 Hz | ≥ 125 Hz |
|---|---|---|---|
| Error | −1.5 dB | −1.3 dB | ≤ 0.35 dB |

Unchanged down to −20 dB SNR. That low-frequency error was put down to IR
length (a 16384-sample IR at 48 kHz is 341 ms). **It was mostly the window
instead:** `deconvolve()` kept only 256 samples ahead of the IR peak, which
cuts off the band-limited impulse's low-frequency pre-ringing. Re-measured
through `load_impulse_response` + 1/3-octave smoothing against a known room
(62.5 Hz Q 4 +6 dB, 125 Hz +8 dB, 2 kHz −6 dB), with the truth smoothed
identically so only the deconvolution's own error remains:

| Pre-peak window | 31 Hz | 62 Hz | 125 Hz | ≥ 250 Hz |
|---|---|---|---|---|
| 256 (before) | 0.79 dB | 0.52 dB | 0.14 dB | ≤ 0.07 dB |
| **4096 (now)** | **0.10 dB** | **0.13 dB** | **0.01 dB** | ≤ 0.02 dB |

Same at 20 dB SNR (Run 1's level). 4096 samples stay far ahead of the
harmonic-distortion products, which land ~0.6 s before the peak; a heavily
soft-clipped input measures the same with either window. See
`LIVE_TEST_PLAN.md` F4. Measurements captured before this change — all of
Run 1 — carry the larger low-frequency error.

`capture.py` cannot be validated without hardware; it is the sweep/record/write
wrapper around the part that can be.

> **Two traps this check walked into, both worth knowing.**
>
> Compare against the **cascade's** response, not a single filter's — that
> mistake produced a spurious constant ~1.85 dB error that looked exactly like
> a real systematic offset.
>
> Centre the IR's peak before windowing. A full-length Hann window is ~0 at
> index 0, and a deconvolved IR has its peak near the start, so windowing in
> place multiplies the direct sound away: re-running this check without the
> centring step reports 19 dB of error at 31 Hz and 4.4 dB at 125 Hz.
> `measurement.load_impulse_response` already does this correctly — any
> harness that reimplements the FFT path has to do it too.
