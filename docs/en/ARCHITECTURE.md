# Architecture

*English · [Polski](../pl/ARCHITECTURE.md)*

This document describes how System Equalizer actually works internally: the
data flow through each module, the concurrency/RT-safety model, the IPC
protocol, and the build/test setup. It's aimed at someone who has never seen
the codebase before. For build commands and a directory listing, see
[README.md](README.md). For the academic writeup and design rationale, see
the project report.

---

## 1. System map

The project is really **two separate systems that share a DSP core**, plus a
Python tool that feeds both of them presets:

```
                    ┌─────────────────────────┐
                    │   DSP/  (C++ header lib)  │
                    │   Biquad + Equalizer10Band │
                    └───────────┬────────────┬──┘
                                │            │
              ┌─────────────────┘            └─────────────────┐
              ▼                                                 ▼
  ┌───────────────────────────┐                 ┌───────────────────────────┐
  │  Equalizer/  (Windows)     │                 │  daemon/  (cross-platform) │
  │  Windows Audio Processing  │                 │  Unix socket / named pipe  │
  │  Object (APO), COM, WASAPI │                 │  IPC server + PipeWire     │
  │  → Equalizer.dll           │                 │  (Linux) backend           │
  └───────────────────────────┘                 └──────────────┬────────────┘
                                                                  │ JSON-line IPC
                                                                  ▼
                                                    ┌───────────────────────────┐
                                                    │  GUI/  (Avalonia / C#)     │
                                                    │  10-band sliders, presets  │
                                                    └───────────────────────────┘

              ┌───────────────────────────┐
              │  CurveGen/  (Python)       │   measurement → smoothing →
              │  mic recording → preset    │   inversion → JSON preset,
              │  JSON, independent of      │   optionally pushed to the
              │  which host runs the DSP   │   daemon over the same IPC
              └───────────────────────────┘   protocol (`eq-curvegen send`)
```

**Important, and easy to miss:** the Windows APO path and the daemon path are
two independent implementations of "host the DSP core in real time," not one
system running on two platforms. They don't share process, state, or IPC —
each links `DSP/` directly and does its own thing. The GUI and CurveGen's
`send` command only talk to the **daemon**, over the JSON-line socket. On
Windows, there is currently no bridge between the GUI/CurveGen and the APO
DLL — see [§7 Known issues](#7-known-issues-and-discrepancies). CurveGen also
has a third, *offline* output path (`eq-curvegen eqapo`) that bypasses both
the APO and the daemon entirely — see §6.

For a step-by-step view of what actually executes, in order, see the two
diagrams in [`docs/diagrams/`](../diagrams):
[`dsp_execution_pipeline.svg`](../diagrams/dsp_execution_pipeline.svg)
(the RT audio path plus the Windows APO/WavEqTest/OverlapAdd side paths, §2
and §7.1) and
[`curvegen_data_flow_pipeline.svg`](../diagrams/curvegen_data_flow_pipeline.svg)
(measurement → correction → preset, §6, including the two feature-branch
extensions that aren't merged into `main` yet).

---

## 2. DSP core (`DSP/`)

This is the only part of the codebase both hosts actually share. It has no
knowledge of COM, WASAPI, PipeWire, or sockets — just float buffers in, float
buffers out.

### 2.1 `Biquad` — one RBJ peaking filter

A biquad is a 2nd-order IIR filter:

```
y[n] = b0·x[n] + b1·x[n-1] + b2·x[n-2] − a1·y[n-1] − a2·y[n-2]
```

`SetPeaking(centerHz, Q, gainDb)` derives `{b0,b1,b2,a1,a2}` from the standard
RBJ ("Audio EQ Cookbook") peaking-EQ formula:

```
omega = 2π·centerHz / sampleRate
alpha = sin(omega) / (2·Q)
A     = 10^(gainDb / 40)          # sqrt of the linear power gain

b0 = 1 + alpha·A       a0 = 1 + alpha/A
b1 = −2·cos(omega)     a1 = −2·cos(omega)
b2 = 1 − alpha·A       a2 = 1 − alpha/A

# stored coefficients are normalized so a0 = 1:
c.b0 = b0/a0,  c.b1 = b1/a0,  c.b2 = b2/a0,  c.a1 = a1/a0,  c.a2 = a2/a0
```

A useful, non-obvious property that the test suite (`DSP/tests/test_biquad.cpp`)
relies on: at **0 dB gain**, `A = 1`, which makes `b1 == a1` and `b2 == a2`
exactly (both are `-2cos(omega)/a0` and `(1∓alpha)/a0` respectively) — so the
transfer function's numerator and denominator are identical and `H(z) = 1`
exactly. A 0 dB peaking band is provably a perfect pass-through, not just
"close to unity." This is the basis for `Biquad_ZeroDbPeakingIsPassthrough`
and `Equalizer10Band_AllZeroGainsIsPassthrough`.

**RT-safety.** `Biquad` is designed to be reconfigured from a non-real-time
thread while a real-time audio callback is concurrently calling `Process()`:

- Coefficients live in a 2-element array (`m_coeffs[2]`), double-buffered.
- `SetCoefficients()` (non-RT) writes into the *inactive* slot, then atomically
  flips `m_activeIndex` (`memory_order_release`).
- `Process()` (RT) reads `m_activeIndex` once per call (`memory_order_acquire`)
  and uses that snapshot for the whole buffer — no locks, no allocation, no
  torn reads of a coefficient set.
- Per-channel filter history (`x1,x2,y1,y2`) lives in `m_states`, sized once in
  `Prepare()`. `Process()` never resizes or allocates.

This is the same double-buffer-plus-atomic-index pattern used one level up in
`eq::EqState` for gains (§4.1) — the whole codebase leans on this one
technique for RT/non-RT handoff rather than locks.

### 2.2 `Equalizer10Band` — 10 cascaded `Biquad`s

*No host runs this any more: the APO, the daemon and `WavEqTest` all run
`FilterBank` (§2.4), which designs the same ten bands and differs from this
class only by its float rounding (FilterBank works in double). It stays as
the reference those tests compare against.*

Fixed at 10 bands (`BandCount = 10`), standard ISO-ish centres
`{31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000}` Hz, one shared `Q`
across all bands. `Process()` runs the bands back-to-back, each one's output
feeding the next (`m_bands[0].Process(input, output, …)` then
`m_bands[i].Process(output, output, …)` for `i = 1..9`), so it works correctly
whether `input == output` (in-place) or not — verified by
`Equalizer10Band_InPlaceMatchesOutOfPlace`.

**Behavior when never `Prepare()`'d** (`m_channels == 0`): `Process()`
degrades to a straight `memcpy`-equivalent copy from input to output, doing
*no* filtering at all, rather than crashing or silently doing nothing. This
is intentional-looking defensive code — but see §7.1, because this exact
"unprepared instance quietly no-ops" behavior is what makes a real bug in
the Windows APO invisible.

### 2.3 `OverlapAdd` and `PartitionedConvolver` — FFT convolution (FIR engines)

**Status: `PartitionedConvolver` is the FIR stage of `EqPipeline` (§2.4)**,
so of every host that runs one: the PipeWire backend, the Windows APO (§3)
and `WavEqTest`. It replaced `OverlapAdd` there on 2026-11-29 (the end of
this section says why); `OverlapAdd` stays, with its tests, as the
reference the new engine is checked against. What follows describes
`OverlapAdd`; the partitioned engine shares its interface, latency, staging
and RT rules. `OverlapAdd` exists (and was originally
written) so a FIR-filter feature — measured room-correction impulse
responses, linear-phase crossovers, etc. — had somewhere to plug in
without redesigning the convolution machinery from scratch; the Windows
APO project already hinted at this (`Equalizer.h` has a long-standing
commented-out `#include "kiss_fftr.h"  // if using real FFT`, and
`kiss_fft.c`/`kiss_fftr.c` were already compiled into `Equalizer.vcxproj`
but not into this cross-platform CMake build until it was first added).

`OverlapAdd` implements the classic block-based FFT convolution algorithm
("Overlap-Add"), built on the vendored **KissFFT** (`Equalizer/kissfft-131.2.0/`,
BSD-3-Clause; only `kiss_fft.c`/`kiss_fftr.c`, the real-FFT subset, are
compiled — not `kiss_fftnd`/`kfc`, which nothing here needs):

- Input arrives as a continuous stream and is grouped internally into fixed
  analysis blocks of `blockSize` (B) frames.
- Each block is zero-padded to `fftSize` (N), a size with only `{2,3,5}` as
  prime factors and `N ≥ B + M − 1` (M = the largest impulse response
  `SetImpulseResponse()` will ever be given), then transformed with
  `kiss_fftr`.
- The transformed block is multiplied bin-by-bin against the filter's
  precomputed spectrum and inverse-transformed (`kiss_fftri`). Because
  `N ≥ B + M − 1`, this per-block *circular* convolution equals the true
  *linear* convolution of that block against the filter — no wraparound.
- Consecutive blocks' "tails" (the `N − B` samples of each inverse-FFT result
  that extend past the current block) are carried forward and added into the
  next block's output — the "Add" in Overlap-Add — which is what reassembles
  a continuous linear convolution out of independent per-block circular
  convolutions.

**Normalization.** KissFFT's `kiss_fftr`/`kiss_fftri` pair is *not*
individually normalized — a forward+inverse round trip scales every sample
by exactly N (confirmed empirically by compiling the vendored sources
against a standalone round-trip check, not assumed from the docs). Rather
than pay a per-sample division in the RT path, `SetImpulseResponse()`
(non-RT) pre-scales the filter's spectrum by `1/N` once: if `X = kiss_fftr(block)`
and `H = kiss_fftr(padded taps)`, using `H' = H/N` gives
`kiss_fftri(X · H') == true linear-convolution output` directly, with zero
extra arithmetic in `Process()`.

**RT-safety** follows the same pattern as `Biquad` (§2.1): the filter's
frequency-domain representation is double-buffered
(`m_filterSpectrum[2]`) behind an `std::atomic<uint32_t>` index, written
with `memory_order_release` by `SetImpulseResponse()` (non-RT) and read with
`memory_order_acquire` once per completed block by the RT path. `Process()`
itself never allocates — all buffers (per-channel block/spectrum/tail/ring
storage) are sized once in `Prepare()`. KissFFT's own transform calls are
allocation-free too for every realistic `fftSize` this class produces:
tracing `kf_factor()`/`kf_work()` in `kiss_fft.c` shows that for any
`{2,3,5}`-smooth size ≥ 2, every FFT stage dispatches on radix 2, 3, 4, or 5
— never KissFFT's one internal path that can call `alloca()`/`malloc()` per
transform (`kf_bfly_generic()`, used only for other radices). The sole
exception is the degenerate `fftSize == 2` case (`blockSize == maxImpulseLength == 1`),
which is irrelevant for any real audio block size. This is verified line by
line against `kiss_fft.c`, and cross-checked by
`OverlapAdd_FftSizeIsAlwaysTwoThreeFiveSmooth` in the test suite below —
not just asserted in a comment.

**Latency.** `GetLatencySamples()` returns exactly `blockSize − 1`: a block's
convolution can't be computed until all `blockSize` of its input samples
have arrived, so the first `blockSize − 1` output samples of the stream are
silence. `Process(frames, ...)` accepts an arbitrary, non-block-aligned, and
call-to-call-varying `frames` count — internal staging and a small output
ring buffer (`4× blockSize` capacity; occupancy is bounded well below that,
see the comment in `OverlapAdd::Process()`) absorb the difference between
however the caller chops audio and the fixed analysis block size.

`SetImpulseResponse()` applies the same FIR to every channel (no
per-channel filter support yet — not needed until something actually wires
this engine into a signal chain).

**`PartitionedConvolver`** (`DSP/PartitionedConvolver.{h,cpp}`) is uniformly
partitioned overlap-add with a frequency-domain delay line (UPOLA). `OverlapAdd`
runs one FFT of at least `blockSize + maxImpulseLength − 1` points per
block, so a 65536-tap limit would mean a 65536-point FFT for every
256-frame block, whatever filter is loaded. The partitioned engine cuts the
filter into `P = ceil(M / B)` pieces of `B` taps, each transformed once
(non-RT) at `N ≥ 2B` points. Per block and channel the audio thread does
one forward FFT of the new `B` samples zero-padded to `N`, which goes into
a ring of the last `P` spectra, then multiplies and adds those spectra
against the filter's pieces, then does one inverse FFT; its first `B`
samples plus the tail carried from earlier blocks are the output, and the
other `N − B` are added to that tail. On a filter swap the carried tail is
still the old filter's, so the first block after it mixes the two (one
block, 5.3 ms: a crossfade, not a click). Only the pieces a filter actually fills are multiplied, so a short
filter costs what it needs, a 65536-tap one about 257 complex multiply-adds
per sample, and the latency stays `B − 1` frames at any length. Its
filter is double-buffered and published with one atomic store, like
`OverlapAdd`'s. `DSP/tests/test_partitioned_convolver.cpp` checks it
against direct convolution (lengths 1, B−1, B, B+1, 3B+7, 2000 and 20000,
irregular chunks, three channels in place) and against `OverlapAdd` on the
same 4096-tap filter (within 1e-5), plus hot swaps, refusals and `Reset()`.
It was overlap-save until 2026-12-04 and went to overlap-add at the thesis
supervisor's recommendation; the two cost the same (one forward and one
inverse 2B-point FFT and `P` spectral multiply-adds per block) and differ
only in bookkeeping (keep the last `N` inputs and discard the start of the
inverse FFT, or zero-pad and carry a tail). The overlap-save version is kept
as **`PartitionedConvolverOls`**, a proof of concept outside the signal
path: the same test file runs on it (`partitioned_convolver_ols_tests`),
and `MatchesOverlapSave` holds the two to each other (3.3e-7 relative on a
20000-tap filter).

### 2.4 `FilterBank` and `EqPipeline` — what the hosts actually run

**`FilterBank`** (`DSP/FilterBank.{h,cpp}`) is the IIR engine: any list of up
to `kMaxFilters = 128` biquads, each a `FilterSpec {type, fc, q, gainDb,
enabled}` with `type` one of Equalizer APO's eight biquads: `Peaking`,
`LowShelf`, `HighShelf` (by centre frequency, with Q), `LowPass`,
`HighPass` (12 dB/oct), `BandPass` (0 dB at Fc), `Notch` and `AllPass`. The
formulas are transcribed from Equalizer APO's `filters/BiQuad.cpp` (Q form);
`curvegen/filters.py::coeffs` is the same in Python. Only peaking and the
shelves use the gain, as there. It is what lets this project's own engine
apply what CurveGen fits: a parametric auto-EQ (free Fc and Q), an ISO graphic
EQ on 10, 15 or 31 bands, and the user's filters, summed into one list (§6.3).
Anything Equalizer APO spells differently -- a corner shelf `LS 12dB`, a
steeper LP / HP, `BW Oct` -- is converted by CurveGen into these eight
before it reaches the engine.

- **Coefficients and filter history are `double`**, samples `float` between
  filters. With float coefficients a low corner at a high rate is
  measurably wrong -- a 20 Hz high-pass is 0.04 dB off at 48 kHz, 0.15 dB at
  96 kHz and 0.7 dB at 192 kHz -- because `cos(w)` sits so close to 1
  (`LowCornerAtHighRate_IsAccurate`). `EveryType_IsEqualizerApoBiquad_AtEveryRate`
  checks every type sample by sample against a reference written from
  `BiQuad.cpp`, at 48, 96 and 192 kHz.

- **Per-channel curves.** A `FilterSpec` also has a `channelMask`
  (`kAllChannels` by default; bit c is channel c, 0 = left, 1 = right, then
  Equalizer APO's order): Equalizer APO's `Channel:` scoping. A channel
  outside a filter's mask passes through it with its history untouched.
  `SetFilters(specs, n, channelGainsDb, gainCount)` also takes up to
  `kMaxChannelGains = 8` per-channel gains (|g| ≤ 60 dB) applied after the
  filters: Equalizer APO's `Preamp` under a `Channel:` line, e.g.
  `--match-channels`. They are part of the curve, so they are published in
  the same table as the filters and replaced by the next `SetFilters()`
  (none given means none); all 0 dB costs nothing. The FIR stage (§2.3) is
  still one filter for every channel.
- `SetFilters(specs, n)` validates the whole list first (finite values,
  `n ≤ 128`, a non-empty mask, the gains in range) and rejects it whole on
  any bad entry, so a half-applied curve cannot happen. `fc` is clamped to `[1 Hz, 0.99 · Nyquist]` and `q` to
  `≥ 0.001` at design time. Disabled filters are kept in the specs but left
  out of the coefficient table, so they cost nothing.
- `SetPeakingBands(centres, gains, n, q)` is the 10-band case. On the same
  curve the output matches `Equalizer10Band` to that engine's float
  rounding (1.3e-4 on a full-scale chirp; `DSP/tests/test_filter_bank.cpp`,
  which also shows FilterBank is the closer of the two to an exact
  reference; for the APO `ApoProcess_OutputMatchesTheTenBandEngineItReplaced`).
- **RT-safety** is §2.1's pattern again: two coefficient tables, the control
  thread writes the one `Process()` is not reading and publishes it with one
  atomic index store; `Process()` reads the index once per call. `Prepare()`
  allocates the per-channel history (`kMaxFilters × channels` states) and is
  non-RT.
- **A re-`Prepare()` redesigns the curve for the new rate.** The specs are
  kept, so after a sample-rate change the same filters sit at the same
  frequencies. `Equalizer10Band` kept the old rate's coefficients, which is
  why the PipeWire backend used to re-send its bands after a rate change
  (`CLAUDE.md`); that workaround is gone.
- The limit `128` is mirrored in `eq::kMaxFilters` (`daemon/eq_state.h`,
  pinned by a `static_assert` in `pipewire_backend.cpp`),
  `curvegen.export.MAX_FILTERS`, the schema's `maxItems` and
  `IpcClient.MaxFilters` in the GUI — change them together.

**`EqPipeline`** (`DSP/EqPipeline.{h,cpp}`) combines `PartitionedConvolver` (§2.3) and
`FilterBank` and decides per call what runs:

| IIR configured | FIR configured | `Process()` runs |
|---|---|---|
| yes | no | IIR only |
| no | yes | FIR only |
| yes | yes | FIR, then IIR |
| no | no | a plain copy |

IIR counts as configured when some enabled filter changes the signal (a
peaking filter or shelf with a nonzero gain, or any LP / HP / BP / NO / AP,
which have no gain) or some channel gain is nonzero, so a flat curve costs
nothing. Until 2026-11-28 only a nonzero gain counted, so a list of only
pass / notch / all-pass filters was skipped as passthrough
(`EqPipeline_GainlessFiltersAndChannelGainsActivateIir`); FIR when `SetImpulseResponse()` succeeded and
`ClearImpulseResponse()` has not been called since, so nobody pays
the FIR's block latency without asking for it. `Prepare()` resets FIR to
inactive and keeps the IIR curve (redesigned). The PipeWire backend, the
Windows APO (§3) and `WavEqTest` run it.

---

## 3. Windows APO (`Equalizer/`)

A Windows Audio Processing Object: a COM component (`CLSID_Equalizer`) that
`audiodg.exe` loads directly into the system audio engine after it's
registered (`regsvr32`) and wired to a render endpoint's `FxProperties`
(see `LOCAL_TEST_GUIDE.md` for the full registry dance — this is the part of
the project that consumed the most debugging effort; see
`REPORT_APO_INSTALL_ATTEMPTS.md`).

Two COM entry points matter:

- **`LockForProcess()`** — called once when the audio engine locks the format.
  Reads the negotiated sample rate/channel count off `WAVEFORMATEX`, then
  prepares its `DSP::EqPipeline` (§2.4: an optional FIR of up to 65536 taps,
  then a `FilterBank`), gives it `BandEqualizer`'s default V-shaped curve,
  loads the preset file over it if there is a valid one (below), and starts
  the file's watcher.
- **`APOProcess()`** — called on the real-time thread for every audio buffer.
  Applies the preamp, runs the signal through that `EqPipeline`, then
  hard-clamps to `[-1, 1]`.

The APO ran an `Equalizer10Band` until the daemon's engine was widened; on
that default curve the switch changes the output by float rounding only
(below -60 dB, pinned in `test_com_exports.cpp`), so the L4 hardware results
still describe it.

**The preset file.** The APO takes the same version-1 or version-2 preset
the daemon does (`shared/preset_schema.json`: what `eq-curvegen layers
--preset`, `autoeq --preset`, `eqapo --preset` and the GUI write), from
`%ProgramData%\SystemEqualizer\apo_preset.json`. Everything the daemon's
`set_filters` / `set_fir` carry arrives: up to 128 filters of the eight
types with their channel masks, the per-channel gains, the preamp, and the
FIR. `DSP/PresetFile.{h,cpp}` parses it, with no Windows headers, so the
CMake build tests it on every platform (`preset_file_tests`): strict JSON,
every schema bound, unknown keys ignored.

- *When.* `LockForProcess()` reads the file; with none the default curve
  plays, as before. While the stream is locked a watcher thread checks the
  file's size and write time every 250 ms and loads it again when they
  change, so a new curve applies without restarting audio. Deleting the
  file brings the default curve back.
- *What is refused.* A file that does not parse, breaks a bound, or carries
  a FIR designed for another rate than the stream's (taps carry no rate)
  is refused whole, and the curve playing stays. A file caught mid-write is
  read again on the next three polls before it counts as refused. The
  engine locks the APO again whenever it rebuilds the endpoint's graph,
  which can be for any new stream; each lock starts from the default curve
  and reads the file again, so a refused file plays the default from the
  next lock on. In the `eq-win` VM the mix rate is 44.1 kHz, and a 48 kHz
  FIR was refused exactly so (Run 11). Design a FIR at the endpoint's mix
  rate (`eq-curvegen import --sample-rate`, or the project's
  `sample_rate`).
- *Fencing (§7.1).* `Prepare()` reallocates what `APOProcess()` reads, so
  it stays in `LockForProcess()`, which stops the watcher first;
  `UnlockForProcess()` and the destructor stop it too. The watcher changes
  the curve only through `EqPipeline`'s `SetFilters` /
  `SetBandsPeaking` / `SetImpulseResponse` / `ClearImpulseResponse` and an
  atomic preamp: each designs into the table the audio thread is not
  reading and publishes it with one atomic store, the same path the
  daemon's control thread uses. Polls are at least 50 ms apart, so two
  publishes cannot land inside one `APOProcess()` call (`FilterBank.h`'s
  double-buffer caveat). `PresetFile_ReloadsWhileAudioRuns_StayBounded`
  rewrites the file 40 times while another thread runs `APOProcess()` back
  to back.
- *Latency.* `GetLatency()` reports the FIR stage's block (255 frames,
  5.3 ms at 48 kHz) while a FIR is loaded, and 0 otherwise.
- *Who can write it.* audiodg (LocalService) only reads it. ProgramData's
  default ACL lets any local user create the `SystemEqualizer` folder and
  files in it, so on a shared machine a standard user could set the EQ
  every user hears, bounded (gains and preamp within +/-30 dB, output
  clamped to full scale) but possibly loud. Where that matters, create the
  folder as an administrator and give Users read access only. The file is
  data, not code: nothing in it is executed, and every value is checked.

The gain/EQ/clamp math inside `APOProcess()` now lives in
`ApoDsp::ProcessBlock()` (`Equalizer/ApoDsp.{h,cpp}`) — pulled out specifically
so it has no dependency on `APO_CONNECTION_PROPERTY`/COM and can be unit
tested cross-platform (`Equalizer/tests/test_apo_dsp.cpp`, part of the root
CMake build). `APOProcess()` itself is now a thin wrapper that unpacks the
connection buffers and calls it — no behavior change. Similarly, the
registry-writing helpers behind `DllRegisterServer`/`DllUnregisterServer`
(`ComExports.cpp`) now live in `Equalizer/RegistryUtil.{h,cpp}`, parameterized
by root `HKEY` and key path so they can be tested against a
`HKEY_CURRENT_USER` scratch key instead of the real `HKEY_LOCAL_MACHINE`
registration. See §9 for what's actually exercised where.

See §7.1 for a specific, high-severity finding about whether the configured
EQ curve is actually applied by the shipped code, and §7.7 for why audiodg
never instantiated the APO at all.

**COM object model.** The audio engine creates every APO *aggregated*
(`CoCreateInstance` with its own controlling `IUnknown` and `IID_IUnknown`),
so `Equalizer` is not a WRL `RuntimeClass` (those cannot be aggregated). It
implements `IUnknown` by hand: its interfaces' `IUnknown` methods delegate to
the controlling unknown, and a nested non-delegating `InnerUnknown` owns the
reference count and answers `QueryInterface` for `IAudioProcessingObject`,
`IAudioProcessingObjectRT`, `IAudioProcessingObjectConfiguration` and
`IAudioSystemEffects`. Each `Equalizer` adds itself to WRL's module object
count, which `DllCanUnloadNow()` reads; the class factory is still a
`RuntimeClass`.

---

## 4. Daemon (`daemon/`)

The cross-platform alternative to the APO: a standalone process
(`eq-daemon`) that opens its own audio backend and exposes a small JSON-line
control protocol.

### 4.1 `EqState` — the RT/non-RT handoff

```cpp
struct EqState {
    std::array<float, 10> pending_gains;   // written by IPC thread
    std::atomic<bool>     pending_dirty;
    std::atomic<float>    preamp_db;
    std::atomic<bool>     enabled;

    std::array<float, 10> current_gains;   // for get_state reads only
    float sample_rate; uint32_t channels;

    void SetGains(gains)                 { pending_gains = gains; pending_dirty.store(true, release); }
    bool ConsumePending(std::array&out)  { if (!dirty.load(acquire)) return false;
                                            dirty.store(false, release); out = pending_gains; return true; }
};
```

**Who consumes this, and why it is not lock-free any more.** It used to be
described as the same double-buffer-and-flag pattern as `Biquad`'s coefficient
swap, with the *audio callback* polling `ConsumePending()` once per buffer.
Two things were wrong with that:

1. It was not a double buffer. There is one `pending_gains` array (and one
   `pending_ir`), so a second `SetGains()` could overwrite it while the reader
   was mid-copy -- a data race, not merely a stale read.
2. Consuming on the RT thread meant the RT thread also had to *apply* the
   result, and applying means `SetBandsPeaking()` (10x `sin`/`cos`/`pow`) or
   `SetImpulseResponse()` (a heap allocation and a full FFT). Both are
   documented non-RT. Every `set_fir` command allocated inside the audio
   callback.

So the consumer is now a dedicated **control thread** owned by the audio
backend (`PipeWireBackend::ControlLoop`, §4.3). The RT callback reads
only the `enabled` and `preamp_db` atomics. With both ends of the handoff off
the RT path, the pending arrays are guarded by an ordinary mutex, and the
control thread blocks on `EqState::WaitForUpdate()` rather than polling.
`ConsumePending*()`'s once-then-false semantics are unchanged.

**A real seam worth knowing about** (covered explicitly by
`EqState_SetGainsMarksDirtyAndStoresPending` in
`daemon/tests/test_eq_state.cpp`): `SetGains()` only ever touches
`pending_gains`. `current_gains` — the array `get_state` reports back to
clients — is updated separately, by `IpcServer::ProcessCommand`, *after* a
successful `set_bands` (`m_state->current_gains = gains;` in
`ipc_server.cpp`). `EqState` itself does not keep these two arrays in sync;
if you ever call `SetGains()` from anywhere other than the `set_bands` IPC
handler, `get_state` will silently report stale values.

### 4.2 `IpcServer` — the JSON-line protocol

Full protocol reference: [`ipc_protocol.md`](ipc_protocol.md).
Implementation notes not obvious from the protocol doc:

- **Transport**: Unix domain socket at `/tmp/eq-daemon.sock` on Linux/macOS,
  named pipe `\\.\pipe\eq-daemon` on Windows (`--ipc` picks another; tests
  always do). The pipe uses overlapped I/O, so `Stop()` interrupts a blocked
  `ConnectNamedPipe` / `ReadFile` through a stop event; each client gets its
  own pipe instance and thread; remote clients are rejected
  (`PIPE_REJECT_REMOTE_CLIENTS`) and the DACL grants only the daemon's user
  and SYSTEM; the first instance is created with
  `FILE_FLAG_FIRST_PIPE_INSTANCE`, so a second daemon fails `Start()` rather
  than sharing the name. A client's handle is closed *without*
  `DisconnectNamedPipe`, which would discard replies it has not read yet
  (`test_ipc_pipe.cpp` caught that on the 4 MiB-line test). Both transports
  split lines in one place (`DrainLines`: CRLF accepted, 4 MiB limit).
- **JSON parsing is hand-rolled**, not a library: `ipc_server.cpp` has its own
  `JsonGetString`/`JsonGetFloat`/`JsonGetBool`/`JsonGetGains` that do
  substring search rather than real parsing. This is fine for the fixed,
  small command set it currently handles, but it is not a general JSON
  parser — malformed-but-plausible-looking input can confuse it in ways a
  real parser wouldn't (e.g. it has no concept of nested objects or string
  escaping).
- **Threading**: `AcceptLoop()` runs on its own thread, polling the listening
  socket every 200ms (so `Stop()` can unblock it); each accepted client is
  handled on its own **detached** thread (`HandleClient`), which loops
  reading newline-delimited commands until the client disconnects.
- **`load_preset` is a stub.** It validates that a `path` was given and then
  unconditionally returns `{"ok":false,"error":"load_preset not yet
  implemented"}` — reading the file and applying it is a TODO in the source.
  Covered explicitly by `IpcServer_LoadPresetIsNotYetImplemented` so this
  regresses loudly (as a test failure, which is good news) if someone
  implements it without updating the test.

Verified end-to-end in `daemon/tests/test_ipc_server.cpp` by actually
connecting a client over the real Unix socket (not by calling
`ProcessCommand` directly, even though that would be simpler) — this
exercises the real accept/thread/socket code path, not just the JSON logic.

### 4.3 Audio backends (`audio_backend.h` + platform `.cpp`)

`AudioBackend` is a tiny abstract interface (`Open()`, `Close()`, `Name()`);
`CreateAudioBackend()` is a factory implemented once per platform, chosen at
compile time via `BACKEND_PIPEWIRE` / `BACKEND_WASAPI` / `BACKEND_COREAUDIO`
(set by `daemon/CMakeLists.txt` based on `PLATFORM_LINUX` /
`PLATFORM_WINDOWS` / `PLATFORM_MAC`).

- **PipeWire (Linux) — built and run against PipeWire 1.0.5.** `pipewire_backend.cpp`
  registers a PipeWire *filter* node with 2 input + 2 output ports,
  interleaves the planar buffers PipeWire hands it, runs them through the
  `EqPipeline` (FIR then IIR), applies preamp + a NaN-folding `[-1,1]` clamp,
  and de-interleaves back out.

  Threading is a three-way split: the RT callback (`OnProcess`) does audio and
  nothing else; a **control thread** (`ControlLoop`) owns every non-RT DSP
  call — `Prepare`, `SetBandsPeaking`, `SetImpulseResponse` — and is what
  consumes `EqState`'s pending gains/IR. The sample rate comes from the
  graph clock (`position->clock.rate`), which `OnProcess` checks every cycle
  and publishes with two atomic stores when it changes; the control thread
  then re-`Prepare()`s *and re-designs the bands* (Prepare keeps the old
  rate's coefficients), so all reconfiguration happens on one thread. Not
  `OnParamChanged`: the filter's DSP ports negotiate a format with no rate in
  it, so for a long time the daemon stayed designed for 48 kHz whatever the
  graph ran at — 0.9 dB of error on a 44.1 kHz graph, caught by the live
  test. Because `Prepare()` reallocates the
  buffers `Process()` reads, it runs behind a `BeginReconfigure()` /
  `EndReconfigure()` handshake (a Dekker pair of seq_cst flags) during which
  the RT thread falls back to passthrough. Nothing else needs the handshake:
  the other setters publish through the existing atomic slot swaps.

  **History.** For a long time no development machine had
  `libpipewire-0.3-dev`, so this file was only ever reviewed against the API
  (which fixed both callback signatures and a `pw_filter_get_dsp_buffer()` /
  `pw_filter_dequeue_buffer()` mix-up). Its first real compile, in the
  `eq-linux` VM (`vm.md`), still failed on three more things a reading
  missed: a `struct spa_pod` forward declaration inside `namespace eq`,
  out-of-order designated initializers, and a const-ness difference in
  PipeWire 1.0's `spa_format_audio_raw_build()`. Its first *run* then found
  the rate defect above, and an intermittent SIGSEGV at shutdown:
  `Close()` (main thread) calls `pw_main_loop_quit()`, which executes SPA
  loop-plugin code on the caller's thread, while the loop thread could
  already be tearing down and `pw_deinit()`-ing — unloading that plugin.
  `Close()` and the one teardown path (`TearDown()`) now hold
  `m_lifecycleMutex`; a core dump pinned it, and all 13 daemon runs since
  the fix exited cleanly where about half had crashed before.
  `LIVE_TEST_PLAN.md` L5 is now the regression test:
  bypass is bit-exact, and every IPC command's effect measures within
  0.05 dB of CurveGen's model inside a live PipeWire graph.
- **WASAPI (Windows) — a bridge between two devices** (`wasapi_backend.cpp`).
  Windows has no "filter node" a user-mode process can insert into another
  app's stream (that is what an APO is for), so the daemon captures one
  endpoint and renders to another:
  - **Source**: the *loopback* of an output endpoint (`--source NAME`), or an
    input (`--source-input`). Apps play to the source; it should be silent
    itself — a virtual cable — or you hear it unprocessed as well.
    `--source` equal to `--sink` in loopback mode is refused (feedback).
  - **Sink**: another output (`--sink NAME`), the DAC that is heard.
  - **Format**: shared mode, float32 at the source's mix rate and channel
    count; `EqPipeline::Prepare()` at that rate. The render stream is opened
    with `AUTOCONVERTPCM | SRC_DEFAULT_QUALITY`, so a sink at another rate or
    channel count is converted by Windows.
  - **Threads**: the render endpoint's event drives one stream thread
    (MMCSS "Pro Audio"), which reads capture packets into a
    `DriftBuffer`, then pulls a render period out of it through
    `EqPipeline::Process()`. The non-RT setters (`SetFilters`,
    `SetBandsPeaking`, `SetImpulseResponse`) run on a control thread woken by
    `EqState::NotifyUpdate()`, as on PipeWire. `m_dspMutex` serialises them
    against `Prepare()`, which runs only between streams, never while one is
    open.
  - **Clock drift**: capture and render are on two clocks. `DriftBuffer`
    (`drift_buffer.h`) keeps a target fill (`--latency-ms`, default 40):
    above target + slack it drops back to target (an overrun); empty, it
    renders silence and primes again (an underrun). WASAPI loopback sends no
    packets while nothing plays, so running dry is only counted as an
    underrun if data returns within a few reads; otherwise the source is
    idle. `get_state` reports `running`, `underruns`, `overruns`,
    `latency_frames`.
  - **Failures**: a stream that fails (device removed, format changed) is
    closed and reopened after 1 s; the FIR is replayed only if the new stream
    runs at the rate it was designed for (`EqState::FirRateConflicts`, the
    same bookkeeping as PipeWire's). A device that is *missing* on the
    reopen (unplugged) is waited for, checked every 1 s, once the streams
    have run, and from the start with `--wait-for-devices` (the GUI's
    sign-in command passes it); only an *ambiguous* name is fatal. Until
    F27 (`TEST_RESULTS.md` run 16) a missing sink ended the audio loop for
    good while the process and its pipe stayed up.
  - `eq-daemon --list-devices` prints both lists; a name matches exactly
    first, then as a unique substring (an ambiguous one is an error).
  - **Startup** (2026-12-04): `--preset FILE` installs a version-1 or -2
    preset (`DSP::ParsePreset`, the APO's parser) through the same
    `IpcServer::InstallFilters` / `InstallPreamp` / `InstallFir` the
    `set_*` commands use, before any client connects; a FIR's design rate
    goes with it, so the backend drops it if the stream runs at another.
    A file that cannot be read or parsed is logged and the daemon starts
    flat, not at all: with the Windows default output routed into it, a
    daemon that refused to start would be silence. `--log FILE` appends
    stdout and stderr to a file, unbuffered; `--detach` frees the console
    (Windows). The GUI's **Start eq-daemon at sign-in** writes that
    command line to the user's Run key, with the last curve it applied
    (`daemon_preset.json`, beside its settings) and `--wait-for-devices`
    (a USB DAC may be plugged in after sign-in).
- **CoreAudio (macOS) — not present at all**: neither
  `coreaudio_backend.cpp` nor `.h` exists. The CMake branch that referenced
  them (and the fallback branch referencing an equally absent
  `stub_backend.cpp`) now skips the `eq-daemon` target with an explanatory
  message instead of failing at configure time. The DSP and IPC unit tests
  still build and run on those platforms.

So `eq-daemon` runs on Linux (PipeWire, measured in a live graph, L5) and
on Windows (WASAPI; measured on real audio: L7.0-L7.5, `TEST_RESULTS.md`
runs 15 and 16). macOS has no backend.

---

## 5. GUI (`GUI/`)

Avalonia 11 / .NET 8, MVVM via ReactiveUI. Talks to the daemon over the same
IPC protocol as CurveGen's `send` command — it is a thin client, it does not
link `DSP/` itself.

- **`IpcClient`** (`Services/IpcClient.cs`): connects a `UnixDomainSocketEndPoint`
  to `/tmp/eq-daemon.sock`, or on Windows a `NamedPipeClientStream` to
  `eq-daemon` (2 s timeout). `DaemonHost` starts and stops an `eq-daemon`
  process for the Measure & Test tab's daemon engine; `DaemonApply` sends a
  version-2 preset (preamp, filters, FIR with its rate) and reads
  `get_state` back, for that tab and the EQ tab alike.
- **`MainViewModel`**: holds 10 `BandViewModel`s (each clamped to ±12 dB) plus
  preamp (±20 dB) and an enabled toggle. Band-gain changes are merged,
  **throttled 120ms**, and pushed as a single `set_bands` call — so dragging
  a slider doesn't flood the daemon with a command per pixel of drag.
  Preamp and enabled changes are throttled/pushed independently.
- **Preset I/O** is direct JSON file read/write via `System.Text.Json`
  against `GUI/Models/EqPreset.cs` — it does not go through
  `CurveGen/curvegen/export.py`'s Python schema logic, but both are meant to
  conform to the same [`shared/preset_schema.json`](../../shared/preset_schema.json).
  Nothing enforces that the two independent (de)serializers stay compatible
  beyond manual convention.
- **"Room Correction" button** (`RunCurveGenAsync`) shells out to the
  `eq-curvegen` CLI as a subprocess (`measure --input <wav> --output <tmp>
  --harman`), then reads the resulting preset JSON back in. This is the only
  connection between the GUI and CurveGen — there's no in-process Python
  interop, just a CLI call and a shared JSON file.

---

## 6. CurveGen (`CurveGen/`)

Python 3, the room-correction measurement/curve-generation pipeline. Five
modules, each independently testable and now independently tested:

```
measurement.py          flatten.py               parametric.py         export.py         eqapo_export.py       cli.py
──────────────          ──────────               ─────────────         ─────────         ───────────────       ──────
load_wav /              compute_correction:      compute_parametric_   write_preset /    write_eqapo_config /  measure / eqapo /
load_impulse_response     target curve             correction:         read_preset /     render_eqapo_config   visualize / plot /
  → (freqs, mag_db, sr)     (invert, ref 1 kHz,    greedy seed +       preset_to_gains                         send
smooth_octave               optional Harman)       joint refine of
                          solve_cascade_gains      (Fc, Q, gain)                         ↑ only these two can
                            (bounded LSQ over    solve_parametric_                         express per-filter Q
                             the whole cascade)    filters                                 and N != 10 filters

                        GRAPHIC: fixed grid,     PARAMETRIC: solver
                        gains only               picks Fc and Q too
```

- **`measurement.py`**: `load_wav` uses Welch's method (`scipy.signal.welch`,
  `nperseg=4096`) for a PSD estimate off a raw recording -- single-channel, so
  the stimulus's own spectrum stays in the result (pink noise reads as a
  -3 dB/octave room); kept for old recordings only. `load_impulse_response`
  instead does a windowed FFT of an impulse response, which is what every
  current measurement method produces (its body is `spectrum_of_ir`, shared
  with in-memory IRs).

- **Measurement methods** -- three ways to get that impulse response, chosen
  per measurement and comparable side by side:
  - *Log sweep* (`tools/sweep.py`, Farina): distortion lands ahead of the
    IR and is cut off. It was the default until 2026-12-04; `capture.py`
    and `loopback.py` still use it.
  - *MLS* (`excitation.make_mls` / `mls_ir`): circular cross-correlation of
    the averaged steady-state periods (first period discarded) with the
    +/-1 sequence, exact via `h = (c + sum(c)) / (L+1)`. Distortion and
    DAC/ADC clock drift smear along the whole IR instead of separating out;
    crest factor 1, so `pick_level` drives it 3 dB lower. The drift is
    measured from the take and taken out before the analysis, for MLS and
    noise (`excitation.timing` / `undrift`, F28 in `TEST_RESULTS.md` run
    16: -70 ppm between a USB DAC and a laptop microphone cost MLS 16-23 dB
    above 4 kHz); a take whose recording jumps (a dropped buffer) is played
    again (F29). The default of
    `livetest.py capture` and the GUI since 2026-12-04, at the thesis
    advisor's preference.
  - *Two-channel noise, H1* (`excitation.make_noise` / `h1_ir`): pink or
    white; `H1 = Gxy / Gxx` from Welch-averaged cross- and auto-spectra
    against the exact played signal, so the noise's colour cancels; also
    returns magnitude-squared coherence. Bulk delay is removed first, to
    within `H1_MARGIN` samples -- delay left inside a Welch segment biases
    H1 and coherence low (~(1 - d/nperseg)^2).
  - `excitation.compare_responses` puts any set of them on one log grid,
    1 kHz-referenced, with each one's difference from the sweep. Both normalize integer PCM to float32 first
  (`_norm_audio`: int16/32 divide by full-scale, uint8 is offset-and-scaled
  since WAV's 8-bit PCM is unsigned). `smooth_octave` applies fractional-octave
  averaging in log-frequency space, band-by-band, with a hard skip for `f ≤ 0`
  (the DC bin) to avoid `log10(0)`.

- **`flatten.py`**: `compute_correction` builds a *target curve* and then
  **solves** for the band gains that produce it.

  The target is `target(f) = level(1kHz) − level(f) + blend·harman(f)`
  (`_target_curve`), or, with your own target / house curve `T` in place of
  flat (`curvegen/target.py`, `--target FILE`, REW's `Hz dB` text format),
  `level(1kHz) − level(f) + T(f) − T(1kHz)`. `T` is interpolated linearly in
  log-frequency and held at its end values outside the file; its level does
  not matter. A target and the Harman blend are alternatives (asking for both
  is an error). EQ projects store the target's points in
  `auto.settings.target`, and `livetest predict/compare --target` judge the
  deviation from it instead of from flat. The 1 kHz reference exists because `measurement.py`'s
  output is on an *arbitrary, uncalibrated* scale (Welch PSD units, or raw
  FFT magnitude — not dBFS or SPL), so there's no meaningful absolute "0 dB"
  without picking a convention. 1 kHz is the standard audio-engineering
  reference point.

  **A real defect located exactly at 1 kHz is invisible to this algorithm by
  construction** — everything is measured *relative to* that point, so the
  delivered response there is always ~0 dB regardless of what is actually
  happening. This isn't a bug so much as an inherent limitation of anchoring
  to a single reference frequency without independent calibration; it's
  covered explicitly by `test_boost_at_reference_frequency_is_self_cancelling`
  in `tests/test_flatten.py`, specifically so the behavior stays visible and
  intentional rather than being rediscovered as a surprise later.

  **The gain solver (`solve_cascade_gains`).**

  The obvious implementation — and what this module did until recently — is
  `gain[i] = target(band_hz[i])`: read the target at each band centre and ask
  for exactly that. **That is only correct if the bands are independent, and
  they are not.** They are a cascade of peaking biquads, and at the default
  Q of 1.0 each is about an octave wide while the centres sit an octave
  apart, so every band's correction leaks into its neighbours.

  Measured on real hardware (`TEST_RESULTS.md`, and [issue #3]):
  a −6.85 dB correction at 62 Hz dragged 125 Hz down an extra ~2–3 dB, so a
  band that measured +1.40 dB *before* correction came out at −3.16 dB
  *after* it. Iterating relocated the error rather than removing it.

  `solve_cascade_gains` instead solves for the whole vector at once,

  ```
  minimise ‖A·g − target‖²  +  damping·‖g‖²     subject to |g[j]| ≤ max_gain_db
  ```

  over a log-spaced grid, where `A[i][j]` is the dB contribution at grid
  frequency `i` of band `j` at unit gain. Cascaded biquads multiply in linear
  magnitude and so **add in dB** (`response.evaluate_eq_response_db`, §2.2),
  which is what makes the problem linear in `g` and lets
  `scipy.optimize.lsq_linear` handle the bounds directly.

  The linearity is not quite exact — a peaking filter's *skirt* shape depends
  mildly on its own gain, so `A` is a derivative at unit gain rather than a
  gain-independent basis — so the solve iterates Gauss-Newton style against
  the true cascade response. It converges by the 4th iteration, and the
  converged answer is better than the exact unconstrained solve of the
  single-shot linear system (0.564 vs 0.612 dB RMS on a real measurement),
  which is what shows the refinement is correcting real nonlinearity rather
  than polishing round-off.

  **Consequence worth internalising: band gains are no longer individually
  interpretable.** A gain of −1 dB at a band whose measured response is flat
  is not a bug; it is that band's share of a curve that is only meaningful as
  a whole. Judge the solver by the *delivered* response, never by reading one
  gain against one measured value.

  `solver="pointwise"` still selects the old per-band inversion. It exists so
  the defect stays reproducible in tests, not as a supported mode.

  Note the auto-preamp calculation (`response.cascade_peak_db`) was already
  cascade-aware; this brought the gain solver into line with it.

  **The speaker's own roll-off is left alone, and no point asks for more
  boost than `--max-gain`.** `flatten._target_curve`, which every solver and
  the FIR residual go through, fades the wanted correction to 0 outside
  `flatten.passband`: walking outward from the mid band (200 Hz - 2 kHz,
  whose median is the reference), the first point where the 1/3-octave level
  falls `ROLLOFF_DB` (10 dB) below it, with a 1/3-octave fade *inside* each
  edge so the slope is not boosted either. Whatever rises again beyond that
  point is not the speaker: it used to be the lowest and highest frequency
  within 10 dB anywhere, and on a 2026-11-30 MLS measurement a noise floor at
  -7.5 dB at 25 Hz put the edge of a 45 Hz speaker at 3 Hz, so the auto-EQ
  boosted the roll-off by 12 dB. A dip inside the mid band never ends it. It then caps the target's boost at `max_gain_db`, since stacked
  bells add up and the preamp pays for their sum. The first live run on a
  MAYA44 USB (2026-11-30) is why: the speaker measured -33 dB at 20 Hz and
  -60 dB at 20 kHz, the parametric solver put four +12 dB bells at 20-32 Hz
  and six at 19-20 kHz, and the auto-preamp came out at -56 dB, a muted
  speaker. On that measurement the passband is 46 Hz - 17 kHz and the preamp
  -5.3 dB. `eqapo --rolloff-db 0` corrects the whole range again;
  `tests/test_rolloff.py` rebuilds that speaker.

  **What the measurement did not hear above the room is a dead zone too.**
  The level rule cannot tell a speaker's dip from noise it measured instead
  of the speaker. So `capture.measure_take` records `SILENCE_S` (2 s,
  `livetest capture --silence`) of silence before every take and writes,
  next to the IR, `<stem>.snr.json` (`measurement.noise_spectra` /
  `write_snr`): the 1/6-octave spectrum of that silence and of the
  recording while the test signal played. `measurement.snr_range` walks
  outward from the mid band, as `passband` does, to where the speaker is
  less than `DEFAULT_MIN_SNR_DB` (10 dB) above the background, and
  `flatten.passband(..., valid_hz=)` never reaches past that. Every fit
  reads it: `eqapo` / `measure` through `--min-snr` (0 = ignore the
  sidecar), `autoeq` through `layers.attach_measurement`, which stores the
  ratio and `valid_hz` in the project's measurement, and `fit_auto`, which
  uses them (and records them in the auto settings) for every mode. The
  ratio is the recording's, before the deconvolution's processing gain, so
  it is the cautious one: the IR is cleaner than it says. A range disjoint
  from the level passband is ignored (the noise data is wrong then), and an
  IR without a sidecar (every one measured before 2026-12-01) is fitted as
  before. `tests/test_noise_floor.py`. The capture report plots the two
  spectra and every take's ratio, and every measurement report (capture
  and analyze) the impulse response: the impulse around its peak and its
  energy-time curve (`livetest.ir_plots`).

  **The auto-EQ treats the passband edges as "don't care", and may use
  shelves.** Fading the *target* to 0 at an edge (what the graphic solver and
  the FIR residual still do) leaves a cliff, and a parametric fit chases it:
  on live run 14's artificial room the edge was at 18 kHz, +5.6 dB was wanted
  at 15 kHz and 0 at 18 kHz, and the solver spent a +9.5 / -8.3 dB pair at
  15-16 kHz and lost to the graphic EQ (L3.4, F23). So
  `parametric.compute_parametric_correction` takes the unfaded target, 0 dB
  outside the passband, with a weight (`flatten.passband_fit`) that is 0 at
  each real roll-off edge and 1 from 1/3 octave away on either side;
  `solve_parametric_filters` has a `weight` argument for it. An edge that is
  only the end of the data gets no such zone. It also tries a second
  solution: one low and one high shelf (`fit_shelves`: RBJ LSC / HSC, Q
  0.707, Fc 30-400 Hz and 1.5-16 kHz, kept above 1 dB) for the broad shape,
  peaking filters on what they leave, within the same filter count, and
  returns whichever is flatter, so shelves can only help. `ParametricCurve.types`,
  `ChannelCurve.types`, the config, the version-2 preset and the project
  carry each filter's type; `eqapo --no-shelves` is peaking-only. The default
  filter count is 15 (was 10). On run 14's room the prediction went from
  1.32 dB RMS to 0.36 dB (graphic: 1.06 dB); on the bare speaker from 0.48 to
  0.43 dB, at a 1.5 dB deeper preamp (a +5 dB bell at 52 Hz, inside the
  speaker's 45 Hz range). Shelves win on broad shapes (`tests/test_shelves.py`:
  a -6 dB treble shelf); on that room the peaking-only fit was flatter.
  Since 2026-12-08 the default is 20, at the user's request (the count is a
  ceiling, so a fit that needs fewer still emits fewer); not measured live yet.

  *(Historical note: the reference step once had a sign bug — `-=` instead of
  `+=` — that made every band's correction saturate to the clip limit on
  real measurements. Fixed; see git history and the "Testing" section
  below for how it was caught.)*

  [issue #3]: https://github.com/tarka1939/Equalizer/issues/3

- **`parametric.py`**: the alternative to the fixed grid — the solver
  chooses each filter's **centre frequency and Q** as well as its gain
  (`eq-curvegen eqapo --mode parametric`, **the default since 2026-11-28** --
  "best-fit auto-EQ"; `--mode graphic` selects the fixed grid, and `measure`,
  which writes the 10-band JSON preset, is always graphic). `flatten.py` answers "what gains,
  given these ten bands at this Q?"; this answers "what filters?".

  It exists because rooms do not put their defects on ISO band centres, and
  because the two common defect shapes pull in opposite directions. A **narrow
  room mode** — the dominant low-frequency problem — needs a high-Q filter
  placed on it; a Q=1 band an octave wide gouges a broad hole around the mode
  while barely denting it. A **broad tilt** is the reverse: fixed Q=1 bands
  spend several filters on it and leave ripple. Measured against synthetic
  rooms whose answer is known in closed form:

  | Synthetic room | fixed 10-band grid | parametric |
  |---|---|---|
  | +10 dB at 90 Hz, Q 6 | 6.70 dB worst | **0.56 dB** (1 filter) |
  | four defects, Q 0.8–5 | 4.25 dB | **0.47 dB** (4 filters) |
  | Phase 2 room (§ above) | 1.09 dB | **0.01 dB** (2 filters) |
  | −6 dB/decade tilt | 5.12 dB | **1.90 dB** (8 filters) |

  The tilt is the honest weak case: it wants a *shelf*, and peaking filters
  bounded to Q ≥ 0.5 can only approximate one.

  The method is greedy seeding (place a filter on the largest remaining
  deviation, with Q seeded from that deviation's own half-height bandwidth)
  followed by joint refinement of every (Fc, Q, gain) at once, then a
  merge/re-refine loop, then pruning. Three details are load-bearing and are
  explained at length in the module docstring: Fc is optimised in **log10**
  (the parameters otherwise differ in range by three decades and the solve
  crawls); the residual is **centred**, because a constant dB offset is volume
  rather than shape and letting the solver chase it wastes filters; and filter
  count is controlled by an **early stop**, not by a gain penalty — an L2
  penalty rewards splitting one filter into several, which is precisely the
  degeneracy it was meant to prevent. `--filters` is therefore a ceiling.
  One exception to the stop: seeding always starts at the worst point left,
  so a dip the bounds cannot fill (deeper than `max_gain_db`, narrower than
  the top of `q_range`) used to end the whole search. On a 1/24-octave fit of
  that same measurement it stopped at 3 of 50 filters on the side of a
  -13.7 dB notch at 2.8 kHz. Now a try that misses *because a bound pinned
  it*, where at least `SKIP_MIN_DB` (1 dB) is left, sets that point and
  `SKIP_OCT` (1/6 octave) around it aside and the next worst point is tried,
  up to `MAX_MISSES` (4) in a row; any other miss still ends the search.

  **Narrow dips, and how finely the fit sees the measurement.** Two more
  things kept the post-EQ curve off the target on the 2026-11-30 anechoic
  runs (-3 dB at 900 Hz, between +2 at 800 Hz and +1 at 1 kHz, left alone).
  *(1)* A dip 1/6 octave wide barely moves the RMS over ten octaves, so
  no filter was ever worth `MIN_IMPROVEMENT_DB` for it. A filter is now also
  kept when it fills one (`min_dip_db`, default `MIN_DIP_DB` = 1 dB): the
  worst error within `DIP_WINDOW_OCT` (1/6 octave) of its point drops to
  `DIP_FILL_RATIO` (0.6) of what it was, and the RMS gets no worse
  (`eqapo` / `autoeq --min-dip`, 0 = off). *(2)* Every fit used to see a
  1/3-octave smoothed measurement, which averages such a dip and the peak
  beside it to almost nothing (+0.1 dB at 900 Hz). The smoothing is a setting now:
  `eqapo` / `autoeq --fit-smoothing N|var` (`measurement.smooth`,
  `parse_smoothing`), N for 1/N octave or `var` (Room EQ Wizard's: 1/48
  octave to 100 Hz, 1/3 from 10 kHz, the width linear in log-f between,
  `measurement.variable_fraction`). Defaults are per mode
  (`layers.MODE_SMOOTHING`): parametric 1/3 (unchanged), hybrid and fir
  1/12, inverse 1/24 (modes as named since 2026-12-10, §6.4 step 2c);
  `eqapo` keeps 1/3. On the 12:45 measurement, judged at 1/24 octave
  over 58 Hz-16 kHz, the parametric fit went from 1.19 dB RMS (1/3, no dip
  rule) to 1.05 (var + dip rule, 13 filters); `--mode fir` reached 0.46 and
  `--mode inverse` 0.10 (`tests/test_fit_resolution.py`; plots in the
  2026-11-30 results). That last number is judged at the resolution it was
  fitted to, so it is an upper bound on what a re-measurement will show.

  **What the room-acoustics literature adds (2026-12-05).** Three gaps the
  thesis's literature review found (Toole, *Sound Reproduction*, 3rd ed.
  2018 and 4th ed. 2026; Garrett, *Understanding Acoustics*, 2020) were
  checked on a synthetic multi-seat room (`tests/test_transition.py`: one
  loudspeaker with a room curve's treble tilt and a broad directivity dip,
  five room modes of Q 3-7 (Q = f·T60/2.2, Garrett 13.33) whose levels vary
  ±25 % from seat to seat, and three reflections with different delays at
  each seat; fitted at one seat, judged at it and at four others). All
  three are **opt-in**; no default changed.

  *(1) Above the transition frequency.* Toole (12.2.3, 13.2.3) holds that
  above the room's transition frequency (200-400 Hz at home) a
  one-microphone room curve mixes the loudspeaker with its directivity and
  with reflections that are not minimum-phase, so a precise correction
  fits one point and can make a good loudspeaker worse everywhere else.
  `transition_hz` (`eqapo` / `autoeq --transition-hz HZ`, off by default;
  `parametric.TRANSITION_HZ` = 300 is the suggested value) limits every
  peaking filter centred above it to Q ≤ `--above-max-q` (2) and a boost
  of `--above-max-boost` (3 dB), fading in over one octave
  (`TRANSITION_FADE_OCT`) so there is no cliff; the high shelf's boost is
  capped too, cuts are not. The fit optimises Q and gain as fractions of
  those ceilings at each filter's own Fc (`parametric._Limits`), so the
  box bounds `least_squares` needs still hold and every filter it tries is
  allowed; off, the parameters are Q and gain as before and the fit is bit
  for bit the old one. Measured: at `var` smoothing the other four seats
  ended 0.17-0.34 dB RMS closer to flat above 300 Hz (1/6 octave) and the
  loudspeaker's own response 0.25-0.45 dB closer, on four rooms; at the
  default 1/3 octave the reflections are mostly smoothed away before the
  fit sees them and the limit changes little (0.87 → 0.86 dB). The price
  is time: filters pinned at a ceiling make the refinement run to its
  evaluation cap, about 15 s instead of 4.

  *(2) Narrow dips in the parametric mode.* `MIN_DIP_DB` keeps a filter
  *because* it fills a dip, and only the inverse mode skipped notches.
  Toole 13.1: a narrow interference dip is local, and boosting it adds a
  resonance heard everywhere but at the microphone; 8.2.9 advises the same
  for modal nulls. `notch_depth_db` (`autoeq --notch-depth` in parametric
  mode too, `eqapo --notch-depth`; `layers.MODE_NOTCH_DEPTH`, off = 0 for
  parametric, 6 dB for inverse) runs the same `find_notches` (now in
  `flatten.py`, re-exported by `layers`) on the measurement first, so the
  fit sees the broad level there; the notches go to `auto.notches` and the
  report's spans as before. A -20 dB Q 25 notch at 2.8 kHz that took
  about +13 dB of filters is left alone, and the rest of the room is still
  corrected to 0.06 dB RMS. Off by default because at the default 1/3
  octave a 1/3-octave notch is mostly smoothed away anyway; it matters at
  fine smoothing.

  *(3) Fit smoothing and mode Q.* Toole, Olive and Welti (4th ed. 14.5.9):
  excessive smoothing keeps a filter from matching a mode's Q. Measured:
  1/3 octave fits the 42 Hz Q 7 mode with Q 3.5 and leaves 0.76 dB RMS
  (3.4 dB worst) between 30 and 250 Hz at 1/48 octave; `var` fits Q 7.6
  and leaves 0.06 dB. But `var` also shows the fit each seat's reflections
  above the transition, and the other seats got worse there (0.87 → 0.99
  dB RMS, mean of six rooms); with `--transition-hz 300` they did not
  (0.87), and the fitted seat kept most of its gain below 300 Hz (0.89 →
  0.66). `--fit-smoothing var --transition-hz 300` is therefore the
  candidate parametric default, and `layers.MODE_SMOOTHING` stays at 1/3
  until a live room correction (L3) has measured it.

  The **"Harman" target** (`flatten._HARMAN_DB`, `--harman`) was labelled
  "Harman 2018" with no source. Its values are the "trained listeners"
  preferred room curve of Olive, Welti and McMullin (AES 135th Convention,
  2013, paper 8994) as reproduced in Toole 3rd ed. fig. 12.7: read off that
  figure (no table is published) they agree within 0.8 dB from 40 Hz to
  10 kHz; 20 Hz (+3 dB) and 20 kHz (-9 dB) are not from the figure. The
  values are unchanged; the docstring cites the source and
  `tests/test_target_sources.py` holds them to it. Between the points the
  curve is interpolated linearly in log-frequency (`flatten.harman_target_db`),
  like a target file and `fir.curve_db`; until 2026-12-05 it was `np.interp`
  in Hz, which bent each octave segment (-6.66 dB instead of -7.0 at
  14.1 kHz).

  **Where a parametric curve can go.** Equalizer APO (`eqapo`, `layers
  --eqapo`), and since the engine was widened also this project's daemon:
  `layers --preset` / `autoeq --preset` write a version-2 preset (a filter
  list, `shared/preset_schema.json`), `send` delivers it with `set_filters`,
  and `DSP::FilterBank` (§2.4) runs it. `measure` still writes the version-1
  10-band preset and stays graphic-only; the main window's ten sliders and
  `set_bands` are still ten bands at one Q. Issue #4 asked for this.

- **`channels.py`**: channel identity and the multichannel curve container.
  Room correction is per-speaker — a left speaker in a corner and a right one
  beside a doorway do not share a response, and a single curve corrects
  neither. `ChannelCurve` holds one speaker's filters; `MultiChannelCurve`
  holds the set.

  Channel naming follows Equalizer APO's documented `Channel:` command
  (acronyms `L R C LFE RL RR RC SL SR`, 1-based numbers, or `all`), verified
  against the official configuration reference. Note it is `LFE`, not `SUB`.

  Two decisions here are easy to get wrong:

  **The preamp is shared across channels, not per channel.** Each channel's
  curve has its own headroom requirement and a per-channel preamp would fit
  tighter — but it would also change one speaker's level relative to the
  other, which moves the stereo image. Per-channel correction is meant to fix
  each speaker's *response*, not re-balance the pair, so the applied preamp is
  the most negative any channel needs.

  **Inter-channel level imbalance is a gain, and is off by default.** If the
  left speaker measures 2 dB quieter overall, that is *not* corrected unless
  `--match-channels` is passed. With a single microphone a measured imbalance
  is at least as likely to be the mic's position as the speakers, and
  correcting it would shift the image permanently. When it is requested,
  `level_offsets_db` cuts louder channels down to the quietest (never boosts,
  so matching cannot introduce clipping) and the trim is emitted as a `Preamp`
  line *inside* that channel's block.

  The trim has to be a gain rather than a filter, and the obvious alternative
  does not work: referencing each channel's target curve to a shared level
  cannot express an imbalance, because `flatten._target_curve` is invariant to
  a constant offset in its input and `parametric.solve_parametric_filters`
  deliberately projects any constant out of its residual. A level difference
  between speakers is exactly such a constant.

- **`export.py`**: reads/writes the JSON preset format defined by
  [`shared/preset_schema.json`](../../shared/preset_schema.json) — `write_preset`
  doesn't itself validate against the JSON Schema (no `jsonschema.validate`
  call despite the dependency being present in `pyproject.toml`), it just
  hand-checks that `len(gains_db) == len(band_hz)`.

- **`eqapo_export.py`** — **offline, real-world validation path.** Writes an
  [Equalizer APO](https://equalizerapo.com) config file (`Preamp: <dB>` +
  `Filter <n>: ON PK Fc <Hz> Gain <dB> Q <q>` lines, format verified against
  the [official Equalizer APO configuration reference](https://sourceforge.net/p/equalizerapo/wiki/Configuration%20reference/))
  instead of this project's own JSON preset format. Equalizer APO's `PK`
  filter type is the same peaking-biquad shape `DSP::Biquad`/`Equalizer10Band`
  implement (§2.1), so this is a faithful stand-in for this project's own
  filter shape, not a different approximation. Frequencies carry at most two
  decimals: Equalizer APO reads a third as a thousands separator and
  multiplies by 1000 (`_format_hz`; `LIVE_TEST_PLAN.md` F20).

  The reason this exists as a *separate* export path rather than extending
  `export.py`: this project's own audio-hosting code currently has real gaps
  that make it unsuitable for validating the curve-generation math against
  actual playback on Windows — the in-repo APO never actually applies its
  configured curve (§7.1), and the daemon/GUI's Windows IPC path was an
  unimplemented stub on both ends, with no Windows audio backend (both
  have since been written, §7.2, §7.3, but not yet measured on real
  audio). Equalizer APO is a mature, independently-verified,
  widely-used engine, so routing a generated curve through it isolates "is
  the curve-generation math right" from "does this project's own APO/daemon
  work" — which is exactly the distinction needed when trying to validate
  correctness in a real room, on real hardware, today.

  `render_eqapo_config()` is a pure string-builder (`gains_db`, `band_hz`,
  `preamp_db`, `q` in → config text out); `write_eqapo_config()` writes it to
  disk. `render_multichannel_eqapo_config()` takes a
  `channels.MultiChannelCurve` and emits a `Channel:` block per speaker.

  Two ordering properties in the multichannel output are load-bearing, because
  `Channel:` scopes **both** `Filter` and `Preamp`:

  - The shared preamp is emitted **before the first `Channel:` line**, so it
    applies to every channel. Written inside a block it would attenuate one
    speaker and leave the others clipping.
  - The file **ends with `Channel: all`**. It is normally pulled in with an
    `Include:` line and the selection persists across that, so without the
    reset whatever the user wrote afterwards would silently apply to the last
    channel of this file only.

  Both are pinned by `CurveGen/tests/test_eqapo_multichannel.py`, since either
  mistake produces a config that Equalizer APO loads without complaint and
  applies incorrectly. This module only *writes* the format — it does not parse Equalizer
  APO's config files back in, and it has no runtime relationship to this
  project's own DSP; it is generated once and consumed entirely by the
  separate, third-party Equalizer APO application.

  `eqapo --preset` writes the same correction for this project's own engine
  (a version-2 preset, `eq-curvegen send`). For a per-channel correction
  `channels.engine_filters` limits each filter to its speaker (`"channels"`,
  the label's position in the playback stream: `L` is 0 and `R` is 1 even
  when `R` was given first) and turns the `--match-channels` trims into
  `"channel_gains_db"`, after one shared preamp as in the config.
  `tests/test_channel_preset.py` checks it channel by channel against the
  config, read back with `loopback.parse_eqapo`, and L5.4n checks it in the
  live daemon.

- **`cli.py`**: `measure` runs the full pipeline and writes a preset;
  **`eqapo` runs the exact same measurement + correction pipeline** (both
  commands call a shared `_analyse()` helper — deliberately, so `eqapo`
  can't silently drift into testing a different code path than `measure`
  actually ships) **but writes an Equalizer APO config instead**; `plot`
  does the pipeline plus a matplotlib chart (raw vs. smoothed response, bar
  chart of band gains); `send` reads a preset back and pushes it to a
  running daemon over the same Unix socket / JSON-line protocol as the GUI
  (`set_preamp`, then `set_bands` for a version-1 preset or `set_filters` for
  a version-2 filter preset; `--socket` picks the socket), independent of the
  GUI entirely;
  `visualize` builds the 4-stage validation report described in §6.1.

### 6.1 Visualization tool (`curvegen/visualize.py`, `eq-curvegen visualize`)

Exists to answer one question end-to-end, visually: does the generated
correction curve actually do what the math says it should, once it's
applied to a real room? It renders four panels, each shown two ways:

1. **Recorded input** — the "before" measurement, straight from
   `loaders.load()` (§6.2), smoothed with `measurement.smooth_octave`.
2. **Curve generated** — the continuous EQ response the 10 cascaded
   peaking bands actually produce, evaluated at every point on a synthetic
   log-spaced frequency grid (`synthetic_freq_grid`, 500 points, 20 Hz –
   min(20 kHz, ~Nyquist)) using `evaluate_eq_response_db`, a direct Python
   port of `DSP::Biquad::SetPeaking`'s exact RBJ formula (same
   `omega`/`alpha`/`A` derivation as `DSP/Biquad.cpp`, see its comments) —
   not an approximation, so this panel reflects the same math the daemon
   would apply, independent of whether the daemon or APO actually works
   (§7.1–§7.3). Bands are cascaded by **summing dB**, matching
   `Equalizer10Band::Process()`'s back-to-back chain (linear gains multiply
   ⇒ dB gains add). The orange dots are each band's *own* requested gain at
   its *own* center frequency — exact by construction for an isolated RBJ
   peaking filter — but they are **not** generally equal to the total
   cascaded curve's value at that same frequency, because neighboring
   bands' skirts overlap and add; the plot labels them "Requested band
   gains" rather than implying they land on the blue curve.
3. **Expected output** — stage 1 (interpolated in log-frequency onto
   stage 2's grid) plus stage 2 plus preamp, computed mathematically. This
   is a prediction, not a measurement.
4. **Recorded output** — a second real "after" measurement, if
   `--recorded-output` is supplied. Optional: omitted entirely, this panel
   renders a placeholder and is marked `available=False` on the `Report`
   object, rather than silently faking data. When present, stage 3's curve
   is overlaid on it (dashed) so predicted-vs-actual can be compared by eye.

**FFT vs. CPB**, applied identically to whichever of the four stages has
data: "FFT" is the raw per-bin resolution result as returned by the
loader/evaluator; "CPB" (Constant Percentage Bandwidth, i.e.
fractional-octave smoothing) is the same data run through the existing
`measurement.smooth_octave` at a configurable fraction (`--cpb-fraction`,
default 1/3 octave). Both are plotted overlaid on every panel — CPB doesn't
replace FFT, it's a second, standard-practice view of the same underlying
curve, since a raw FFT trace is usually too jagged to compare against a
smooth EQ curve by eye.

**What this has and hasn't been checked against**: `plot_report()` was
verified to render correctly in this (headless, no display) Linux sandbox
using matplotlib's `Agg` backend against purely synthetic WAVs (pink-noise
bed with an injected resonant peak and a narrow spike, "corrected" by a
second synthetic WAV with that peak attenuated) — see
`CurveGen/tests/test_visualize.py` and `test_cli_visualize.py`. It has
**not** been checked against a real acoustic measurement or a real
Equalizer APO / eq-daemon output; the biquad math itself is a direct
line-for-line port of `DSP/Biquad.cpp`'s formula rather than a
reimplementation from a textbook, which is the strongest guarantee
available here short of that end-to-end hardware test.

### 6.2 Measurement loader registry (`curvegen/loaders.py`)

A small pluggable registry — `register_loader(name, fn, extensions=[...])`
— added so `visualize` (and eventually `measure`/`plot`) can read
measurement files in formats other than this project's WAV-based one
without rearchitecting. `load(path, fmt=None, ...)` resolves a loader by
explicit `fmt`, else by file extension (`detect_format`), else falls back
to `"wav"`. The only loader currently registered is `"wav"`, a thin wrapper
around the existing `measurement.load_wav` / `load_impulse_response`.

**This intentionally implements only the extension point, not a second
format** — the user has measurements in a different, currently-unspecified
format they intend to visualize later; guessing at that format's column
layout/units/headers here would risk silently misreading real data. Adding
it is meant to be small: write a function matching
`loader(path, channel=0, ir=False) -> (freqs, magnitude_db, sample_rate)`
and call `register_loader`. See the module docstring in
`curvegen/loaders.py` for the full contract, including that `sample_rate`
may be `None` for formats that don't carry one.

  Example: `eq-curvegen eqapo --input room.wav --output config.txt --harman`,
  then install [Equalizer APO](https://equalizerapo.com) and either paste
  `config.txt`'s contents into its main `config.txt`, or reference it with
  an `Include: <path>` line.

---


### 6.3 Layered EQ project (`curvegen/layers.py`, `eq-curvegen autoeq` / `layers`)

What the user tunes is not one curve but four layers, summed (cascaded
filters add in dB) and written as one Equalizer APO config:

| Layer | Filters | Comes from |
|---|---|---|
| `auto` | `PK`, free Fc/Q/gain | `parametric.compute_parametric_correction` on a measurement (`autoeq`); per-filter on/off |
| `graphic` | `PK` at ISO 266 nominal centres, constant Q for the bandwidth | 10 (1/1-oct, Q 1.414), 15 (2/3-oct, Q 2.145) or 31 (1/3-oct, Q 4.318, default) sliders, +/-12 dB; 0 dB bands and bands >= 0.45 fs are not written |
| `user` | any of Equalizer APO's filters (`curvegen/filters.py`): `PK`, `LSC` / `HSC` (shelf by centre and Q), `LS` / `HS` (shelf by corner and slope, up to 12 dB/oct), `LP` / `HP` (12 dB/oct with Q, or 24 / 36 / 48 dB/oct Butterworth), `BP`, `NO`, `AP` | the user |
| `curve` | none: frequency / gain points (`curvegen/fir.py`), straight lines in log-frequency, ends held | typed in, or a REW-style `Hz dB` file (`layers --curve FILE`); +/-30 dB, at most 2000 points |

The `user` and `curve` layers can also be filled from an Equalizer APO
config or a REW filter export (`eq-curvegen import`, below).

The preamp is `"auto"` -- minus the largest boost of the *sum* over
10 Hz-20 kHz, so the combined chain cannot clip -- or a fixed value. Each
filter is written in Equalizer APO's own spelling, so the file reads the way
the user drew it: `LSC Fc .. Gain .. Q ..`, `LS 12dB Fc .. Gain ..`,
`NO Fc .. Q ..`, and a steep LP / HP as a comment plus one `LPQ` / `HPQ`
line per Butterworth section. `OFF` filters stay in the file, visibly
disabled.

Two project types are more than one engine biquad, and `filters.expand`
turns them into the biquads Equalizer APO itself would build, so the two
hosts run the same thing: a **corner shelf** (`LS` / `HS`, `slope_db` in
(0, 12]) is one `LSC` / `HSC` with S = slope / 12 turned into a Q and Fc
moved from the corner to the centre by 10^(|gain| / 80 / S) (Equalizer APO's
`BiQuadFilter`, "for DCX2496"); a **24 / 36 / 48 dB/oct LP / HP** is 2, 3 or 4
biquads at the Butterworth Qs (the filter's own Q is then unused). A shelf
whose centre lands past Nyquist is refused at validation.

The project is a JSON file (schema in `layers.py`'s docstring; unknown keys
survive a load/save, so the GUI keeps its state there). It may carry the
measurement it was fitted to, 1 kHz-referenced on a 400-point log grid, so
"measured" and "predicted = measured + sum" can be drawn without the WAV.
`autoeq` on an existing project replaces only `auto`; switching band sets
(`layers --bands N`) re-samples the graphic layer's *response* at the new
centres, so the broad shape survives 31 -> 10 -> 31.

Every config it writes must parse with `tools/loopback.parse_eqapo`, which is
the model L2 and the GUI's predict/compare judge against. Its `Filter:`
reader is `filters.parse_eqapo_filter`, written from Equalizer APO's
`BiQuadFilterFactory`: the aliases `PEQ` / `Modal` (PK) and `LPQ` / `HPQ`,
default Qs (0.7071 for LP / HP / BP, 30 for NO; PK and AP need one), `Q 0`
meaning none, a shelf with no Q or slope at S 0.9 on its centre, `LSC x dB`
as a slope on the centre, `LS` / `HS` with a slope or Q as a corner, `BW Oct`
(ignored on shelves; elsewhere kept as `bw_oct` and turned into a Q at the
rate being modelled, since that Q depends on it), and the three-decimal
thousands rule. `EqFilter` is still a 3-tuple for old callers, with
`.type` and `.bw_oct`. `IIR` and other non-biquad filters are refused.

The same chain goes to this project's own engine as a filter list:
`engine_filters(project)` lists exactly the filters `render_eqapo` writes
(corner shelves and steep LP / HP expanded into their biquads), in the same
order (disabled layers left out, a disabled filter inside an enabled
layer kept with `enabled: false`, 0 dB graphic bands left out), at most 128;
`--preset` writes it as a version-2 preset and `eq-curvegen send` /
the GUI's **Apply to eq-daemon** send it with `set_filters`. The live graph
test checks the daemon delivers what the project draws (`LIVE_TEST_PLAN.md`
L5.4j).

The curve layer is not a filter list, so it takes a different road to each
host. Equalizer APO gets one `GraphicEQ: f g; f g; ...` line (frequencies
through `_format_hz`, so never three decimals). Equalizer APO's source
(`GainIterator::gainAt`) interpolates those points the way `fir.curve_db`
does: linear in dB over log-frequency, end values held. It realises them as
a 16384-tap minimum-phase FIR. Its `GraphicEQ` numbers do not get
`getFreq`'s three-decimal rule. None of this has been measured in `eq-win`
yet; `loopback.parse_eqapo` models the line the same way, so an L2 run
would show any difference. The daemon gets the curve as FIR taps
(`engine_fir`): minimum phase (real cepstrum on a 16x oversampled FFT grid,
folded to its causal part, truncated to `DEFAULT_FIR_TAPS` = 16384 taps
with a raised-cosine fade; the engine takes up to 65536), so it adds almost
no delay. The taps come within 0.016 dB of the curve from 20 Hz up at 44.1
and 48 kHz, and within 0.061 dB at 96 kHz, where the same taps last half as
long (4096 taps, the length until 2026-11-29: 0.17 and 0.41 dB). They go into the version-2 preset as
`"fir": {"sample_rate", "taps"}`, and `send` / **Apply to eq-daemon**
install them with `set_fir` (or `clear_fir` when the curve is empty or off,
so the preset defines the whole chain). Taps are right for one rate only,
so both refuse a daemon whose `get_state` reports another rate. A later
graph rate change is caught by the daemon itself: `set_fir` records the rate
the taps were designed for (its optional `sample_rate`, else the graph's
rate at that moment), and after the control thread's re-`Prepare()` the
PipeWire backend replays them only if that rate is the new one. Otherwise
it leaves the FIR stage cleared (what `Prepare()` leaves anyway), logs
"FIR dropped", and `get_state` reports `"fir": {"taps": 0,
"dropped_for_rate": <old rate>}` until the next `set_fir` / `clear_fir`;
a `set_fir` still queued for a rate the graph has left is dropped the same
way. The IIR curve is unaffected (FilterBank redesigns it). Before this,
the old taps were replayed and the curve's frequencies scaled by new/old
rate (L5.4k). The decision is `EqState::FirRateConflicts`
(`daemon/eq_state.h`, unit-tested); the replay itself is only exercised in
the `eq-linux` VM.

**Importing a config (`curvegen/eqapo_import.py`, `eq-curvegen import`).**
The other way round: an Equalizer APO config, or a Room EQ Wizard filter
export (Equalizer APO reads one through `Include:`), is read into a project.
`Filter` lines go through the same `filters.parse_eqapo_filter`, so every
spelling above is understood, and land in the `user` layer (OFF ones stay,
switched off; a corner shelf arrives as the centre shelf with the same
response; `BW Oct` becomes a Q at the project's rate). `GraphicEQ` lines go
to the `curve` layer. Several lines add up, as in Equalizer APO. Each one is
piecewise linear in log-f, so the sum is exactly such a curve on the union
of their points, and an import adds to a curve already there the same way.
`Preamp` lines are summed and reported; they replace the project's `"auto"`
only with `--use-preamp`. `Include:` is followed relative to the including
file, at most 8 deep, and a cycle is refused. A REW export is recognised by
its first line (`Filter Settings file`); its header lines and unused `None`
slots are skipped, and a cp1252 file (REW on Windows) is read as such.
A project is one curve for every channel. A config whose `Channel:` lines
give the stereo channels different chains is refused unless `--channel L`
(or `R`, or a 1-based number) picks one. Anything else (`Delay:`,
`Convolution:`, `Copy:`, `Device:`, `Stage:`, `If:`, a plugin) is
something a project cannot hold, so the whole file is refused with the
offending line, and so is a filter the project refuses (a gain past 30 dB,
an Fc past Nyquist such as `Fc 124.426 Hz`). The project is written only
after the whole file has been read. `tests/test_eqapo_import.py` checks
imported projects against `loopback.parse_eqapo`'s model of the same file:
1e-6 dB for a REW export and a two-channel config, and the same for a
render of a project with every layer and filter type. Against the original
project that render differs by up to 0.01 dB, the config's two-decimal
rounding.

### 6.4 Filter realization: biquads, FIR and phase

**What the code does today.** Every layer is minimum-phase. The auto-EQ
(parametric, up to 128 filters), the ISO graphic EQ, the user's filters and
the shelves are biquads (`DSP::FilterBank`, Equalizer APO's eight types, in
double). The curve layer's points become one minimum-phase FIR of at most
16384 taps by default and 65536 at most (`curvegen/fir.py`, real-cepstrum
folding), run by `PartitionedConvolver` before the biquads. With
`autoeq --mode hybrid`, `fir` or `inverse` (steps 2 and 2c below) the auto-EQ's precise part joins the
curve points in that FIR. Nothing corrects phase: no linear-phase or mixed-phase
FIR is designed anywhere, and an Equalizer APO config gets the same choice
(`Filter:` lines and `GraphicEQ:`, both minimum-phase).

**Why, and what it costs.**

- *Same phase as an FIR.* A gain biquad (PK, LSC, HSC) has its zeros and
  poles inside the unit circle, so it is minimum-phase, and so is any chain
  of them. A minimum-phase system's phase is fixed by its magnitude. Fifty
  random PK filters (25 Hz to 16 kHz, Q 0.7 to 10, +/-12 dB, 48 kHz) differ
  from the minimum-phase response of their own magnitude by 9e-9 degrees
  over 20 Hz to 20 kHz. A minimum-phase FIR of that magnitude would have the
  same phase, so "fifty biquads" adds no phase error that an FIR would
  avoid. `test_a_long_biquad_chain_has_exactly_the_minimum_phase_of_its_curve`
  (`tests/test_filters.py`) pins this. Only a *linear-* or *mixed-phase* FIR
  is different, and that is a separate decision (below).
- *Bass resolution.* A biquad's Q is exact at any frequency. An FIR resolves
  about its length's inverse: the default 16384 taps at 48 kHz are 341 ms,
  about 2.9 Hz; the 65536 limit, 0.73 Hz. A -10 dB dip 6 Hz wide at 40 Hz,
  a room mode's width, is where that shows: 4096 taps (the old limit) reach
  only about -5 dB of it, 16384 come within 0.9 dB and 65536 within 0.2 dB
  (`test_the_default_length_resolves_a_narrow_bass_dip_4096_taps_could_not`).
- *Latency.* The biquads and a minimum-phase FIR add none to speak of. A
  linear-phase FIR delays by half its length (65536 taps: 0.68 s at
  48 kHz) and rings before transients.
- *Equalizer APO parity and CPU.* `Filter:` lines are what Equalizer APO
  and REW exchange, and L2 checks them against a model of Equalizer APO's own
  rules. 128 biquads cost far less than a long FIR's FFTs.
- *Room modes are minimum-phase* below about 200-300 Hz, so a
  minimum-phase correction is the right shape there anyway. What a
  minimum-phase correction cannot fix is *excess* phase (the speaker's
  crossover, reflections, the delay between drivers).

**The intended default differs.** The user's stated design is *a precise
FIR for the detailed correction, plus IIR for broad shapes* (low and high
shelves, wide bell-shaped differences). The default auto-EQ is still the
other way round (the detail in parametric biquads, the FIR holding only the
hand-drawn curve points); `--mode fir` is that design, not yet the
default. Moving towards the intended default, in order:

1. **A longer FIR.** *Done 2026-11-29.* `DSP::PartitionedConvolver`
   (uniform partitions, §2.3) is `EqPipeline`'s FIR stage, so the daemon and
   the APO run up to 65536 taps on 256-frame blocks with the same 255-frame
   latency. The limit moved in all five places (`CLAUDE.md`) and the IPC
   line limit to 4 MiB; CurveGen designs 16384 taps unless told otherwise.
   Not yet measured on a live engine: the next L4.5 / L5.4k runs will be the
   first with the new length. A non-uniform partitioning (short first
   pieces, long later ones) would cut the CPU cost further; nothing needs it
   at 65536.
2. **Auto-EQ as FIR.** *Done 2026-11-29 in CurveGen; not yet measured.*
   `eq-curvegen autoeq --mode hybrid` (`layers.fit_auto(mode="hybrid")`;
   called `fir` until 2026-12-10, see 2c) fits at
   most 4 bells with Q 0.4 to 1.4 to the measurement smoothed to 1/3
   octave, the broad shape, then takes what is left of a 1/12-octave
   smoothing against the target: mean removed, clipped to `max_gain`,
   sampled at 1/48 octave and faded out over 1/3 octave at each end of the
   range (`--freq-range`, lowered by `--fir-max-hz`; above a room's
   transition frequency a precise correction fits one seat only). That is
   stored as `auto.residual.points` in the project. The engine runs it in
   its one FIR, summed with the curve layer's points (`layers.fir_points`),
   so `--preset` and **Apply to eq-daemon** carry it. On a synthetic room of
   five bells, three of them narrow modes (Q 6 to 10), the engine's
   delivered response is within 0.09 dB of flat (RMS 0.009) from 30 Hz to
   10 kHz; the same four wide bells without the FIR leave 4.55 dB
   (`tests/test_autoeq_fir.py`). Through a WAV (`autoeq --ir`, 65536
   samples) it is 0.87 dB worst from 30 to 400 Hz. A 16384-sample IR's
   2.9 Hz bins under-read the 45 Hz mode by 3.4 dB, and there the bells,
   while they were fitted to the same 1/12-octave data as the residual,
   chased the modes as a cancelling -11 / +12 dB pair at 120 Hz; they are
   fitted to a 1/3-octave smoothing of it now
   (`test_autoeq_mode_fir_bells_do_not_cancel_on_a_short_ir`). Measure
   long: a mode a few Hz wide needs a few hundred ms of IR. That room is built of biquads, so the
   default parametric fit inverts it exactly; the case for `--mode hybrid` is
   a real room, whose detail is not a handful of biquads, and that needs L3.
   *Changed from the plan:* Equalizer APO gets the precise part as a second
   `GraphicEQ:` line, not a `Convolution:` WAV. `GraphicEQ:` is
   rate-independent (a WAV is right only at its own rate, and Equalizer APO
   resamples it or refuses it), it is plain text in the config, and
   `loopback.parse_eqapo` already models it, summing several lines as
   Equalizer APO does, so L2 checks the whole config. Equalizer APO builds
   its own minimum-phase FIR from it, so both hosts run a minimum-phase FIR
   of the same curve. The default stays parametric until L2 (loopback) and
   L3 (the room) have measured `--mode hybrid`.
   **2b. The inverse.** *Done 2026-11-30 in CurveGen and the GUI; measured
   in run 16. Since 2026-12-10 this is the `fir` mode at 1/12 octave (2c).*
   `autoeq --mode inverse` (`layers.fit_auto(mode="inverse")`,
   the EQ tab's **Mode: Inverse**) used no filters: the whole correction,
   the measured response flipped around the target, goes into
   `auto.residual.points` and so into the same FIR / `GraphicEQ:` line as
   step 2. It is `_target_curve` at 1/24-octave smoothing by default, so the
   speaker's dead zones (`flatten.passband`) get 0 dB, not a boost. Boosts
   are clipped to `max_gain`, cuts only to `INVERSE_MAX_CUT_DB` (24 dB),
   since a cut costs no headroom, and the preamp takes the largest boost. The level is centred
   over the passband alone and blended out past its edges, so a dead zone is
   not moved by the mean (it was -1.8 dB on the first fit). Why a plain
   inverse is not the end of it: a deep narrow dip is usually two paths
   cancelling (crossover overlap, a reflection), which a boost does not
   fill but only costs headroom on; above a few hundred Hz the response
   changes with mic position, so an exact inverse at one point makes new
   peaks beside it; only the minimum-phase part can be inverted without
   pre-ringing. The 1/24-octave default, the boost cap and the dead zones
   are this mode's answer to the first two in an anechoic setup; a real
   room needs spatially averaged measurements before it. For the first
   reason the mode now leaves **notches** alone (2026-12-01,
   `layers.find_notches`): a dip at least `notch_depth` (6 dB,
   `--notch-depth`, the EQ tab's **Skip notches**, 0 = off) below the
   response's 1-octave average and at most 1/3 octave wide is replaced by
   that average before the response is flipped, so the correction there
   follows the surrounding shape. Wider dips are the speaker's or the
   room's shape and are filled as before, and only dips inside the
   passband count. The notches go to `auto.notches`. On the 12:45 run it
   finds one, 2757-2895 Hz, 11.6 dB deep, which had taken the whole 12 dB
   boost: the preamp goes from -11.9 to -5.9 dB. The layers report shades
   them, and the dead zones, on its charts (`layers.correction_spans`,
   the report's `"spans"`).
   **2c. Four modes, a frequency range, and a range defect (2026-12-10).**
   After run 16 the modes were renamed so each does what its name says:
   `hybrid` is step 2 (until then `fir`); `fir` is step 2b's mode at
   1/12 octave instead of 1/24 (no filters, narrow notches left alone,
   filled only to their surroundings' level); `inverse` is now the
   response itself flipped, at 1/24 octave, every dip filled
   (`MODE_NOTCH_DEPTH` 0), and `--fit-smoothing none`
   (`measurement.parse_smoothing`) gives it the raw response, a
   demonstration of why every fit smooths. All four keep the dead zones,
   the boost cap and the cut limit. The EQ tab offers all four (**Mode**)
   and **Fit to: none (raw response)**. A stored project's `"mode"` is a
   label only, so an old `"fir"` project still renders as it was fitted.
   *Range defect, fixed:* `flatten.passband` walked up from 2 kHz until the
   level first fell 10 dB below the mid band. On run 16's room5 take at
   1/24 octave a narrow 4-5 kHz dip did that, so the speaker "ended" at
   3.8 kHz and the inverse corrected nothing above 4.5 kHz (2.77 dB dense
   score where FIR mode reached 0.40); at 1/12 octave the same take gave
   16 kHz. A stretch below the level now ends the passband only if it lasts
   more than 1/3 octave (`PASSBAND_MIN_RUN_OCT`) or runs to the end of the
   data; the room5 take gives 15.2 kHz at 1/24 octave.
   *Correction range:* `autoeq --correct-range LO HI` (`fit_auto(correct_hz=)`)
   corrects only between LO and HI. It narrows `valid_hz`, so outside it
   every mode leaves 0 dB as it does a dead zone, while the fit is still
   judged over the whole range (a high shelf at 250 Hz would otherwise
   change all the treble unseen); the residual's level blend runs inside
   such an edge, not past it. On the room5 take with 20-300 Hz the FIR
   modes are exactly 0 dB above 300 Hz and parametric within 0.65 dB from
   300 to 400 Hz. The CLI default is no limit; the EQ tab's
   **Correct** sliders (log-frequency) default to 20-300 Hz, below the
   transition region (Toole 3rd ed. 12.2.3: 200-400 Hz in domestic rooms;
   13.2.3: about 300-400 Hz), with **Default (20-300 Hz)** and
   **Whole range** buttons. The Measure & Test tab has the same sliders
   (`FrequencyRange`, shared) and modes: `eqapo --correct-range` for
   parametric and graphic (`cli._correct_range` narrows `valid_hz` the
   same way), `autoeq` for the three FIR modes, which need one 'before'
   channel.
3. **Optional phase correction.** A mixed-phase FIR designed from the
   measured impulse response (excess phase inverted only where it is
   reliable, windowed in time), with an explicit latency budget the user
   sets and the GUI shows. Off by default: it needs a measurement at the
   listening position, it is right for one seat only, and its delay is
   audible with video. Exported the same way: a longer daemon FIR and a
   `Convolution:` WAV.
4. **Spatially averaged measurement.** *An idea, not started.* Every
   command takes one measurement, from one mic position, so the
   correction fits that point's fine detail too. Run 16 showed how much of
   it there is: the laptop moved a few centimetres between two series of
   the same room (room4, room5) and the bare response changed by about
   3 dB RMS, up to 10 dB at single frequencies (a -22 dB notch at 250 Hz
   gone), while the takes within each series agreed to 0.3 dB. The remedy
   is the usual one: measure 5-9 positions spread over 30-50 cm around the
   listening position, average them (power average of the magnitudes,
   after each is referenced to its own mid-band level) and fit the
   correction to the average, so dips that move between positions average
   out and only what the listening area shares is corrected. The capture
   tools would take a list of takes per position, `autoeq` / `eqapo` /
   `measure` several `--ir` files, and the spread between positions could
   weight the fit (a frequency where the positions disagree corrected
   less). Measuring each speaker on its own (`--channel-input L=... R=...`)
   belongs with it: both speakers playing at once add their own
   position-dependent interference.
5. **A recording from another device.** *An idea, not started.* A
   Measure & Test step that takes a WAV recorded on a separate device
   (a phone, a handheld recorder) while the program played its takes, and
   turns it into the same IRs and report a connected mic gives. It was done
   by hand once (2026-12-12; scripts, not code in the repo): a phone at the
   room5 position, Easy Voice Recorder with processing off, 48 kHz, while
   the GUI played MLS at -33 dBFS on L then R. What the step needs, all
   found doing that:
   - **Locating the takes.** Resample to the played rate, then find each
     take's onset by level (20 dB above the room) and refine by
     cross-correlation within +-0.3 s. Correlation alone is not enough:
     the MLS is periodic and L and R play the same sequence, so it locks
     onto the wrong period or the wrong channel's take.
   - **Drift from the windows that agree.** `capture.recover_ir` refused
     every take (`excitation.timing` saw jumps of ~3800 samples): a few
     windows at a take's edges correlate with nothing. Fitting the line
     only through windows near the median lag, then dropping outliers
     (8 samples), gave -58 to -69 ppm with a residual of 1-4 samples.
   - **Screening the MLS periods.** In several takes one of the three
     averaged periods disagreed with the other two (> -10 dB from their
     median IR), and in one take none agreed. Averaging only the agreeing
     periods, and dropping a take with none, left five of six takes,
     repeatable within 0.66 dB above 100 Hz (the laptop's room5 takes:
     0.18 dB).
   - **The SNR sidecar** from the 2 s before each take, as `capture` writes.

   Result: about 50 dB SNR (the laptop mic: 9-32 dB). From 100 Hz to
   4 kHz it agreed with the laptop's room5 'before' to 2.8 dB RMS, about
   the same as room4 against room5 (2.9 dB). Below 40 Hz the phone read
   about 12 dB lower (the phone's own low cut, below the app) and above
   4 kHz 10-20 dB higher (MEMS treble rise against a laptop array's
   roll-off). Neither mic is a reference, so the step would not settle
   which is right; a calibrated measurement mic (`--mic-cal`) is still
   what does. What it would add is a second, independent mic and a far
   better SNR.

## 7. Known issues and discrepancies

Things worth knowing before trusting a claim about what this system does,
found while writing tests and this document rather than assumed from the
report.

### 7.1 The Windows APO never applied the configured EQ curve (FIXED)

In `Equalizer/Equalizer.cpp`:

```cpp
HRESULT Equalizer::LockForProcess(...) {
    ...
    static DSP::Equalizer10Band s_eq;      // function-local static #1
    s_eq.Prepare(sampleRate, channels);
    s_eq.SetBandsPeaking(centers, gains, 1.0f);
    s_eq.Reset();
    return S_OK;
}

void Equalizer::APOProcess(...) {
    ...
    static DSP::Equalizer10Band s_eq;      // function-local static #2 — DIFFERENT OBJECT
    s_eq.Process(out, out, frameCount, channels);
    ...
}
```

`static` inside a function scopes the variable's *lifetime*, not its
*identity across functions* — `LockForProcess`'s `s_eq` and `APOProcess`'s
`s_eq` are two entirely separate `Equalizer10Band` instances that happen to
share a name. The one that gets configured with the actual band curve
(`LockForProcess`) is never touched again. The one that actually processes
audio (`APOProcess`) is never `Prepare()`'d, so per §2.2's documented
behavior for an unprepared instance (`m_channels == 0`), its `Process()`
call is a silent pass-through copy — no filtering happens at all. The only
audible effect `APOProcess` has is the preamp multiply and the `[-1,1]`
safety clamp.

This was found by reading the code closely while writing
`Equalizer10Band_UnpreparedActsAsPassthrough` (in
`DSP/tests/test_biquad.cpp`) — that test exists specifically to pin down
*why* this pass-through-on-unprepared behavior matters, not just that it's
mildly convenient default behavior. It could not be verified against real
Windows audio hardware in this environment (no Windows/COM/WASAPI available
here), so treat this as a strong, specific, textually-verifiable finding
rather than a confirmed field observation — but the code reads
unambiguously. If real listening tests ever suggested "the APO's EQ curve
doesn't seem to do anything," this is almost certainly why.

**Practical mitigation:** until this is fixed, `eq-curvegen eqapo` (§6) lets
the curve-generation algorithm still be validated on real Windows hardware,
by routing the generated curve through Equalizer APO instead of this
project's own (currently non-functional) APO.

**Fixed.** The EQ is now a single member, `Equalizer::m_eq`, that
`LockForProcess()` prepares and configures and `APOProcess()` runs audio
through. A function-local static was also process-wide shared state across
every `Equalizer` instance. That was latent while
`GetRegistrationProperties()` reported `u32MaxInstances = 1`; since §7.8 the
APO has one instance per stream, so per-instance state is required.

One constraint this introduces, documented on the member's declaration:
`m_eq.Prepare()` resizes each `Biquad`'s per-channel state vector, so it
reallocates buffers `APOProcess()` reads. That is safe only because the APO
contract confines `APOProcess()` to between `LockForProcess()` and
`UnlockForProcess()` -- the same contract that already lets `m_channels` /
`m_maxFrameCount` / `m_formatLocked` cross those calls unsynchronised. The
constraint did not exist while the two statics were separate objects, so an
on-the-fly reconfiguration path added here would need the RT callback fenced
off first (see §4.1 and `daemon/pipewire_backend.cpp`'s
`BeginReconfigure`/`EndReconfigure`).

Verified on real code rather than by reading:
`ApoProcess_AppliesTheCurveConfiguredByLockForProcess`
(`Equalizer/tests/test_com_exports.cpp`) drives the real path — a minimal
`IAudioMediaType` stub, `LockForProcess()` with a 48 kHz float32 format, then
`APOProcess()` — and asserts the default `BandEqualizer` curve is audible: a
62 Hz tone sits on a +3 dB band and must come out louder than it went in,
while a 1 kHz tone sits on a 0 dB band and must come out at roughly unity.
Against the pre-fix code all four of its assertions fail. Note the test can
only distinguish "curve applied" from "passthrough" because the default curve
is non-flat (a +5/+3/+2 dB "smiley"); if that default is ever flattened, this
test stops discriminating and needs an explicit curve instead.

### 7.2 FIXED — Windows IPC (named pipe, both ends)

`daemon/ipc_server.cpp::Start()` used to refuse to start on `_WIN32`
(`"[IPC] Windows named pipe not yet implemented."`), and
`GUI/Services/IpcClient.cs::ConnectAsync()` returned `false` on Windows. Both
ends exist now: the server on `\\.\pipe\eq-daemon` (§4.2), the GUI's
`NamedPipeClientStream`, and `curvegen/daemon_ipc.py` for `send` and
`loopback.py --daemon`. `test_ipc_pipe.cpp` (native), `test_daemon_ipc.py`
and `IpcClientTests` (the real daemon with `--no-audio` on a private pipe)
pin it. The APO DLL still has no IPC; it reads its preset file (§3).

### 7.3 `eq-daemon` on each platform

This section used to say the daemon did not build outside Linux (the
Windows branch listed a `wasapi_backend.cpp` that did not exist), and later
that it built on Windows but only as a stub that exited 1 on the IPC. Both
are history:

| Platform | Configure | Build/link | Run |
|---|---|---|---|
| Linux | ✅ (needs `libpipewire-0.3-dev`) | ✅ (Ubuntu 24.04, GCC 13, PipeWire 1.0.5) | ✅ in a live PipeWire graph — `LIVE_TEST_PLAN.md` L5 |
| Windows | ✅ | ✅ (MSVC 14.51) | ✅ IPC (`--no-audio` tests); WASAPI streaming not yet measured — `LIVE_TEST_PLAN.md` L7 |
| macOS / other | ✅ — target skipped with a message | n/a | n/a |

The Windows backend (§4.3) is a capture -> render bridge, not a system-wide
effect: it equalises what plays on the source device. Until L7 has measured
it on real audio, the claim is "it builds, its parts are unit-tested and
its IPC works", not "it processes audio correctly".

### 7.4 `flatten.py`'s reference-frequency limitation

Covered above in §6 — not re-stating it here, just cross-referencing so
anyone skimming "Known issues" for a list doesn't miss it. Note this is the
*reference-frequency* limitation, which is inherent and still present. The
separate cascade-overlap defect that used to live alongside it (band gains
solved independently of one another) is fixed — see §6's "The gain solver".

### 7.5 Two independent preset (de)serializers

`GUI/Models/EqPreset.cs` (`System.Text.Json`) and
`CurveGen/curvegen/export.py` (Python `json`) both read/write files meant to
conform to `shared/preset_schema.json`, but neither actually validates
against that schema, and there is no shared test asserting the two
serializers stay compatible. A schema change in one place is not guaranteed
to be caught by the other.

### 7.6 `Equalizer::m_gain` defaulted to `0.0f`, not the `80%` its comment claimed (FIXED)

`Equalizer.h` used to read:

```cpp
float m_gain = 0.0f; // 80% volume
```

The comment said `80%` (i.e. `0.8f`) but the field was initialized to `0.0f`,
and no code path in this repo ever assigned it. Combined with §7.1 (the EQ
stage `APOProcess` actually ran was an unconfigured passthrough), the shipped
APO multiplied every sample by zero and output silence.

**Fixed: the default is now `1.0f`.** Unity, not `0.8f`. `0.8f` would match
the old comment, but it would mean the APO silently attenuates by ~1.9 dB
with no way for the user to see or change it; any level change belongs in the
band curve or an explicit preamp. `ApoProcess_AppliesTheCurveConfiguredByLockForProcess`
(§7.1) pins the audible result.

`ProcessBlock_ZeroGainProducesSilence` (`Equalizer/tests/test_apo_dsp.cpp`)
still exists and still passes — it passes `0.0f` to `ApoDsp::ProcessBlock()`
explicitly, so it tests that function's gain math rather than the
now-changed default.

### 7.7 audiodg loaded the APO but never instantiated it: no COM aggregation (FIXED)

Found in the `eq-win` VM (`LIVE_TEST_PLAN.md` F17). Once the APO was in the
real catalog (F15) and the endpoint's stream-effect slot pointed at it (F16),
audiodg loaded `Equalizer.dll` -- and the output stayed bit-exact unprocessed
(0.000 dB from bypass, 6.14 dB short of the compiled-in curve). With the APO
in both the stream and mode slots, every stream failed to open with
`0x80040110`.

A diagnostic build (`EQUALIZER_ENABLE_FILE_LOG`; it logs every
`QueryInterface` and APO call) showed why: audiodg calls
`IClassFactory::CreateInstance` with a non-null `pUnkOuter` and
`IID_IUnknown`, i.e. it aggregates the APO, and the class factory answered
`CLASS_E_NOAGGREGATION` (`0x80040110`). `Equalizer` was a WRL `RuntimeClass`,
which cannot be aggregated, and a unit test pinned the refusal as correct. The
engine then dropped the APO from the chain, or, with it in two slots, failed
the stream.

**Fixed:** `Equalizer` implements `IUnknown` itself, with a delegating outer
face and a non-delegating `InnerUnknown` (§3, "COM object model"); the factory
accepts aggregation when asked for `IID_IUnknown`, as COM requires; the class
also answers `IAudioSystemEffects`, the marker interface system-effect APOs
implement. With that, the same diagnostic build logs the engine's whole
sequence: aggregated `CreateInstance`, `QueryInterface` for the four APO
interfaces (all `S_OK`), `Initialize` (56 bytes), `IsInputFormatSupported`
(44.1 kHz float, accepted), `LockForProcess`, `APOProcess`,
`UnlockForProcess`. Two smaller faults in `APOProcess()` went with it: the APO
is not in-place (`APO_FLAG_NONE`), so the output connection's
`u32BufferFlags` are its to set, and it never set them; and it read a
`BUFFER_SILENT` input's undefined contents as samples. It now runs silence
through the EQ for such a block and marks the output `BUFFER_VALID`.

Pinned by `ClassFactory_CreateInstance_SupportsAggregation` and
`ClassFactory_CreateInstance_AggregationMustAskForIUnknown`
(`Equalizer/tests/test_com_exports.cpp`), which replace the test that pinned
the refusal: they check delegation of `AddRef`/`QueryInterface` to the outer
object, COM identity, that the inner unknown owns the lifetime, and
`DllCanUnloadNow()`.

### 7.8 One instance, and no rule that input and output match: streams refused and played at the wrong rate (FIXED in code, 2026-12-14; not yet reinstalled)

Found in everyday use, with the APO installed on the MAYA44 USB by
`installer/install_apo.ps1` (stream-effect slot `,5`): Spotify would not play
and Windows' notification sounds crackled. Neither Windows' audio logs nor a
crash showed anything; the APO catalog did. Every other APO on that endpoint
(Equalizer APO, Windows' own) registers `MaxInstances = 0xFFFFFFFF` and
`Flags = 0xD`; ours registered `1` and `0`.

- **`u32MaxInstances = 1`.** The stream-effect (SFX) slot processes each
  stream before the mix, with an instance per stream. With a limit of one,
  only the first stream got one, and a second one at the same time could not
  be opened.
- **`APO_FLAG_NONE`.** Without `APO_FLAG_FRAMESPERSECOND_MUST_MATCH` /
  `SAMPLESPERFRAME_MUST_MATCH` the engine may connect an input and an output
  of different rates and leave the conversion to the APO. `APOProcess()`
  copies frame for frame, so such a stream plays at the wrong rate and runs
  its buffer dry: crackle.

**Fixed:** no instance limit, rate and sample size must match
(`FRAMESPERSECOND_MUST_MATCH`, `BITSPERSAMPLE_MUST_MATCH`; not
`APO_FLAG_INPLACE`: the output is a separate buffer), and `LockForProcess()`
refuses an output at another rate. The fix first also set
`SAMPLESPERFRAME_MUST_MATCH`, which Equalizer APO does not: in the stream
slot the input is the *stream's* channels and the output the *device's*, so
every stereo stream on the 4-channel MAYA44 failed to open (Spotify again;
a browser, which opens the device's own 4 channels, played; silent test
streams: 4 channels opened, 2 failed). Now the counts may differ:
`APOProcess()` runs the EQ at the input's count into a buffer sized in
`LockForProcess()` and `ApoDsp::MapChannels()` copies it out, channel `c`
to channel `c`, the rest silent (a stereo stream plays on the front pair, as
Windows does without speaker fill). Pinned by
`Registration_AllowsAnInstancePerStream_AndRequiresMatchingRateAndSampleSize`,
`LockForProcess_RefusesAnOutputAtAnotherRate_ButNotAnotherChannelCount`,
`ApoProcess_StereoIntoFourChannels_EqualisesTheFrontPair_AndSilencesTheRest`
and the `MapChannels_*` tests in `test_apo_dsp.cpp`. The catalog is written
by `regsvr32`, so each change takes effect only after `uninstall_apo.ps1` and
`install_apo.ps1` again.

---

## 8. Build system

| Component | Tool | Entry point |
|---|---|---|
| DSP lib + `eq-daemon` + `WavEqTest` + all new test executables | CMake ≥ 3.20 | root `CMakeLists.txt` → `daemon/CMakeLists.txt` |
| Windows APO DLL | MSBuild / Visual Studio | `Equalizer.sln` |
| GUI | .NET 8 SDK | `GUI/GUI.csproj` |
| CurveGen | pip / setuptools | `CurveGen/pyproject.toml` |

The CMake side has an `EQUALIZER_BUILD_TESTS` option (default `ON`) that adds
test executables (`dsp_tests`, `overlap_add_tests`, `eq_pipeline_tests`,
`preset_file_tests`, `band_equalizer_tests`, `apo_dsp_tests`, `eq_state_tests`,
`ipc_server_tests` or on Windows `ipc_pipe_tests` and `wasapi_backend_tests`,
`drift_buffer_tests`) alongside the existing ones:

```bash
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j$(nproc)
ctest --test-dir build --output-on-failure
```

`dsp_tests` / `overlap_add_tests` / `eq_pipeline_tests` / `preset_file_tests` (DSP core),
`band_equalizer_tests` / `apo_dsp_tests` (the Windows-independent parts of
`Equalizer/`), and `eq_state_tests` / `ipc_server_tests` / `drift_buffer_tests`
(daemon protocol and state, the WASAPI drift FIFO; on Windows `ipc_pipe_tests`
and `wasapi_backend_tests` take the place of `ipc_server_tests`) all build independently
of whether `libpipewire-0.3-dev` is installed — they were deliberately kept
free of the PipeWire dependency so they still build and run in minimal
environments (including the one this document was written in, which had no
`cmake` binary at all, no PipeWire dev package, and no package-manager write
access; every test in this document was verified with direct
`g++ -std=c++17 -Wall -Wextra` invocations mirroring exactly what the CMake
targets above declare, not assumed from reading the CMake files).

Two more test executables live under `Equalizer/tests/` as standalone Visual
Studio projects (`EqualizerRegistryUtilTests.vcxproj`,
`EqualizerComExportsTests.vcxproj`, both added to `Equalizer.sln`) rather
than in the CMake build, because they need real COM/Win32 registry headers
that don't exist off Windows. Neither could be compiled or run in the
environment that wrote them — build and run them in Visual Studio to
confirm they pass. See §9 for what each one covers.

The `dsp` static library now also compiles `Equalizer/kissfft-131.2.0`'s
`kiss_fft.c`/`kiss_fftr.c` (vendored, BSD-3-Clause) — see §2.3. Fixed in the
same pass: `WavEqTest` (`Tools/WavEqTest.cpp`) uses `BandEqualizer`
(`Equalizer/BandEqualizer.{h,cpp}`), but that source file had never actually
been added to the `WavEqTest` CMake target, so the tool could never link on
a non-Windows build (`undefined reference to BandEqualizer::BandEqualizer()`)
— a pre-existing gap, unrelated to the kissfft wiring, found while
re-verifying the full build after adding it. `BandEqualizer.cpp` is now part
of the `WavEqTest` target.

---

## 9. Testing strategy: what's covered, what isn't

### Covered

| Area | File(s) | What it checks |
|---|---|---|
| Biquad math | `DSP/tests/test_biquad.cpp` | Unity/0dB-passthrough identity, RBJ gain accuracy at center frequency (±0.1–0.15 linear tolerance), multi-channel state isolation, `Reset()` clearing feedback state |
| 10-band cascade | `DSP/tests/test_biquad.cpp` | Unprepared-instance passthrough (§7.1's root cause), all-zero-gain passthrough, single-band boost, in-place vs. out-of-place equivalence |
| RT/non-RT gain handoff | `daemon/tests/test_eq_state.cpp` | Default state, dirty-flag semantics, single-consume behavior, `pending_gains`/`current_gains` non-synchronization (§4.1) |
| Filter list engine | `DSP/tests/test_filter_bank.cpp` | Every type sample by sample against Equalizer APO's `BiQuad.cpp` at 48/96/192 kHz; LP/HP -3.01 dB, BP 0 dB, a deep notch and a flat all-pass at Fc; gain ignored by pass types; a 20 Hz HP accurate at 192 kHz; `Equalizer10Band` matched to its float rounding; PK + LSC + HSC measured against CurveGen's model within 0.02 dB; disabled filters, whole-list rejection of a bad entry, 128 filters, empty list, re-`Prepare()` redesign, channel independence |
| IPC protocol | `daemon/tests/test_ipc_server.cpp` | `set_filters` (valid list, empty list, each bad-filter case), `set_bands` (valid + wrong-length), `set_preamp`, `set_enabled`, `get_state`, `load_preset` (documents stub), unknown command, empty line — all over a real Unix socket |
| Measurement methods (MLS, H1 noise) | `CurveGen/tests/test_excitation.py` | MLS is +/-1 with a delta circular autocorrelation, exact scale and lag on a pure delay, recovery of a known biquad room to <0.5 dB, the 2-period minimum; H1 with pink and white noise recovers the room to <0.5 dB with the noise colour cancelled, absolute gain, coherence >0.99 clean and <0.5 buried in noise; pink slope -3 dB/oct; seeds reproducible; sweep, MLS and noise agree within 0.5 dB, 40 Hz-16 kHz |
| WAV/PSD/FFT measurement | `CurveGen/tests/test_measurement.py` | PCM normalization (int16/int32/uint8/float32/float64), peak-frequency accuracy for both Welch-PSD and FFT-IR paths, mono/stereo channel selection incl. modulo-wraparound, fractional-octave smoothing (DC-bin safety, spike smoothing, fraction sensitivity) |
| Channels and multichannel export | `CurveGen/tests/test_channels.py`, `CurveGen/tests/test_eqapo_multichannel.py`, `CurveGen/tests/test_cli_channels.py` | Layout table against Equalizer APO's documented acronyms (incl. `LFE` not `SUB`, mono at `C`, numeric fallback), channel-spec parsing (comma/space, `all`, 1-based numbers, order, duplicates, and every rejection path), `ChannelCurve`/`MultiChannelCurve` validation and shared-worst-case preamp, level-offset maths (cuts only, never boosts). Export tests pin the two ordering properties — global preamp before the first `Channel:`, trailing `Channel: all` — plus per-channel filter numbering and the in-block level trim. CLI tests drive two *different* synthetic rooms (a 70 Hz mode on the left, a 3 kHz dip on the right) through both input forms and both solver modes, asserting the right filter lands on the right speaker and that the two channels do not get the same curve. |
| Parametric solver (free Fc/Q/gain) | `CurveGen/tests/test_parametric.py`, `CurveGen/tests/test_cli_parametric.py` | The issue #4 acceptance case (+10 dB at 90 Hz Q 6: neighbours disturbed <1 dB, and the fixed grid asserted to *fail* the same case), recovery of a four-defect room to <1 dB with a correctly-signed filter near each defect, beating the fixed grid on its own best case and on a broad tilt, gain/Q/frequency bound compliance, filter budget, ordering, non-positive preamp, zero-budget and flat-room degenerate paths, Harman tilting the delivered curve, and the coincident-filter merge. CLI tests drive real argparse end to end against a closed-form impulse response and assert the emitted Equalizer APO config's Fc/Q/gain per filter, plus that omitting `--mode` is byte-identical to `--mode parametric` (the default since 2026-11-28) and that `--mode graphic` is the old ten-band output unchanged. |
| Room-acoustics limits (opt-in) | `CurveGen/tests/test_transition.py`, `CurveGen/tests/test_target_sources.py` | A synthetic multi-seat room (one loudspeaker, modes of Q 3-7, reflections different at each of five seats): with `transition_hz` no filter above the one-octave fade exceeds Q 2 or +3 dB, the ceilings fade smoothly and leave everything below the transition alone, the other seats end closer to flat above 300 Hz than without the limit while the fitted seat keeps its low-frequency correction, the high shelf's boost is capped; off, the optimiser's parameters are Q and gain themselves. Notch skipping in the parametric mode leaves a -20 dB notch alone and still corrects the rest (library, `autoeq` and `eqapo`). `var` smoothing matches a Q 7 mode that 1/3 octave fits with Q 3.5, and the default stays 1/3. The Harman target's values within 1 dB of Olive et al. 2013's trained-listener curve (Toole fig. 12.7) and its source cited. |
| Filter types and Equalizer APO's Filter syntax | `CurveGen/tests/test_filters.py` | The new biquads' shapes at 44.1-192 kHz, Butterworth Qs and 12-48 dB/oct LP/HP against the analog Butterworth magnitude, corner shelves (gain each side, half gain at the moved centre, S/Q conversion both ways, past-Nyquist refusal), bad slopes, every `parse_eqapo_filter` rule (aliases, default Qs, `Q 0`, shelf spellings, BW Oct at the rate, thousands rule, refusals), the APO spellings written, a project with every type parsed back by `loopback.parse_eqapo` to 0.01 dB, `engine_filters` expanding to engine types only and summing to the project's response |
| Config import | `CurveGen/tests/test_eqapo_import.py` | A rendered project with every layer and filter type read back (within 1e-6 dB of `loopback.parse_eqapo`'s model, 0.01 dB of the source), a REW export in cp1252 (header, `None`, `Modal`, `LS 6dB`, `OFF`, `BW Oct`, `8.000` = 8 kHz), `Channel:` refused without `--channel` and each channel's chain with it, `GraphicEQ` lines summed exactly, `Include:` followed and a cycle refused, every unsupported command and bad value refusing the whole file with its line and the project untouched, `BW Oct` at the project's rate, add vs `--replace`, and the CLI (report summary, outputs, exit codes) |
| Layered EQ project | `CurveGen/tests/test_layers.py` | ISO band sets and their constant-Q values, PK identical to `response.py`, RBJ shelves (full gain one side, half at Fc), validation of filters and projects, round trip keeping unknown keys, layer sum and auto preamp, disabled layers/filters, band-set switch keeping the shape, Nyquist and 0 dB band skipping, the APO text (no three-decimal Fc, `LSC` form, Preamp first, `OFF`), `loopback.parse_eqapo` reading it back with shelves modelled to 0.01 dB, `autoeq` fitting a known room (predicted RMS < 0.3x measured), re-fit keeping the user's layers, `layers --bands`, and a flat room writing a flat config with exit 0 |
| Auto-EQ as FIR | `CurveGen/tests/test_autoeq_fir.py` | `--mode hybrid` (`fir` until 2026-12-10): at most 4 bells with Q 0.4-1.4 plus a residual; through the engine (filters, then the FIR) a room with three narrow modes within 0.09 dB of flat where the same bells alone leave 4.55; residual within `max_gain`, faded to 0 at its ends and absent past `--fir-max-hz`; the engine FIR carries curve layer + residual summed; the Equalizer APO config (two `GraphicEQ:` lines) read back by `parse_eqapo` matching the project model to 0.02 dB; re-fit in parametric mode dropping the residual; validation; the CLI writing project, config and preset |
| Correction-curve math | `CurveGen/tests/test_flatten.py` | Flat-input/zero-correction, boost inversion, 1kHz self-cancellation measured on the *delivered* response (§6), clipping, auto-preamp sign, Harman blending, arbitrary band counts. Plus `TestCascadeSolver`: a closed-form room (two peaking filters at band centres) corrected to <0.5 dB worst-case, cascade-vs-pointwise residual ratio, an already-flat band left undamaged by a large neighbouring correction, bound compliance, agreement with pointwise when bands are too far apart to overlap, broadband-tilt behaviour, and the sparse-band limitation. Several tests deliberately assert the *old* solver's wrong answers so the defect stays pinned. |
| Preset serialization | `CurveGen/tests/test_export.py` | Round-trip, schema-mismatch errors, directory creation |
| Measurement loader registry | `CurveGen/tests/test_loaders.py` | Extension auto-detection (incl. uppercase), explicit-format override, `wav` fallback for unrecognised extensions, `--ir` flag routing, unknown-format error message, register/overwrite semantics |
| Visualization report (biquad eval + 4-stage build + render) | `CurveGen/tests/test_visualize.py`, `CurveGen/tests/test_cli_visualize.py` | 0dB-gain exact passthrough, single-band response equals its own gain at its own center frequency (independent of Q), cascaded-band dB additivity, `synthetic_freq_grid` bounds/monotonicity, `build_report` with/without stage 4, expected-output arithmetic vs. a manual recomputation, PNG actually rendered (with and without stage 4) via matplotlib's `Agg` backend, CLI end-to-end against synthetic WAVs |
| Preset file parser (the APO's) | `DSP/tests/test_preset_file.cpp` | Version 1 and 2 read into engine filters (types, defaults, channel lists to masks, gains, FIR rate and taps), unknown keys ignored, a BOM, every schema bound and type error refused with its path and the output untouched, strict JSON (number grammar, escapes and surrogates, duplicate keys, trailing data, nesting depth), locale-independent numbers |
| Partitioned FFT convolution (the live FIR stage) | `DSP/tests/test_partitioned_convolver.cpp` | Matches direct convolution delayed by `B − 1` at lengths 1, B−1, B, B+1, 3B+7, 2000 and 20000 (20000 taps on B=256: 2.7e-7 relative) for any chunking, three channels in place, matches `OverlapAdd` on a 4096-tap filter, refused filters keep the old one, a long-to-short swap leaves no tail, `Reset()` keeps the filter |
| FFT block convolution | `DSP/tests/test_overlap_add.cpp` | Parameter validation, `fftSize` always `{2,3,5}`-smooth, latency == `blockSize − 1` exactly, matches direct time-domain convolution (single call and arbitrary non-block-aligned call sizes), multi-channel independence, `Reset()` clears carried tail, filter hot-swap affects only not-yet-computed blocks |
| Equalizer APO config export | `CurveGen/tests/test_eqapo_export.py`, `CurveGen/tests/test_cli_eqapo.py` | Preamp/filter line format round-trips through a regex parser, `PK` filter type used, 1-indexed sequential filter numbers, default vs. custom band list, scalar vs. per-band Q, parameter validation, `eqapo` CLI subcommand end-to-end against a synthetic WAV, and that `eqapo` and `measure` agree on the underlying gains/preamp (shared `_analyse()` pipeline) |
| Combined FIR+IIR pipeline | `DSP/tests/test_eq_pipeline.cpp` | IIR-only/FIR-only/both/neither routing matches the priority table (§2.4) byte-for-byte against standalone `Equalizer10Band`/`PartitionedConvolver` reference instances, unprepared-instance passthrough, all-zero-gain leaves IIR inactive, oversized-tap rejection, `Reset()` preserves active flags, `Prepare()` resets FIR but preserves IIR (incl. the stale-coefficients-after-rate-change subtlety) |
| APO per-block DSP (gain/EQ/clamp) | `Equalizer/tests/test_apo_dsp.cpp` | Zero-frame no-op, unity-gain passthrough, gain applied before clamping, zero-gain-yields-silence (§7.6), positive/negative overrange clamping, in-place vs. out-of-place equivalence, multi-channel frame-count accounting. Cross-platform (builds and runs without Windows) — this is `ApoDsp::ProcessBlock()`, extracted from `Equalizer::APOProcess()` specifically to make this possible. |
| `BandEqualizer` default curve | `Equalizer/tests/test_band_equalizer.cpp` | Default 10-band count/centers/ordering, gain get/set round-trip, out-of-range index is a no-op (not a crash), band mutation doesn't leak into neighboring bands' center frequency. Cross-platform. |
| WASAPI daemon backend | `daemon/tests/test_wasapi_backend.cpp` (Windows-only) | Device-name matching on a fake list (exact name wins, a unique substring matches, an ambiguous one and a missing one are errors), `ListDevices()` on the real machine, `Open()` with a device that does not exist returns `false` and `Close()` after it is safe, the factory. Opens no stream. |
| Clock-drift FIFO | `daemon/tests/test_drift_buffer.cpp` | Priming to the target fill, steady state, a fast source trimmed back to target (overrun counted), a slow one running dry (silence, underrun counted on the next write), a source that stops counted as idle not as an underrun, `Reset()` |
| IPC over the named pipe | `daemon/tests/test_ipc_pipe.cpp` (Windows-only) | Round trip, three clients at once, a second server refused, `Stop()` with idle clients in under 2 s, the 4 MiB line limit (reply readable after the server closes), 20 reconnects |
| Registry helpers behind APO registration | `Equalizer/tests/test_registry_util.cpp` (Windows-only, `EqualizerRegistryUtilTests.vcxproj`) | `GuidToString` format, string/DWORD value round-trip, idempotent tree deletion, APO catalog entry register/unregister round-trip with all twelve values an entry carries (`APOInterface<i>` included) — all writes against a `HKEY_CURRENT_USER` scratch key, never the real `HKEY_LOCAL_MACHINE` paths. One read-only check against the real HKLM: that `RegistryUtil::kApoCatalogKey` is where the machine running the test lists its APOs. It was not, for a long time (`LIVE_TEST_PLAN.md` F15), and the scratch-key tests could not see it because they take the location as an argument. |
| COM entry points + direct `APOProcess()` calls | `Equalizer/tests/test_com_exports.cpp` (Windows-only, `EqualizerComExportsTests.vcxproj`) | `DllGetClassObject` CLSID matching, `IClassFactory::CreateInstance` (COM aggregation as audiodg does it, §7.7; produces a working `IAudioProcessingObjectRT`), `DllCanUnloadNow` tracks `LockServer` ref-counting, and `APOProcess()` called directly with real `APO_CONNECTION_PROPERTY` structs (gain+clamp behavior including the §7.6 silence case, zero-input-connections no-op, zero-frame-count no-op), and the preset file (§3): loaded at lock over the default curve, absent keeps the default, changed while locked and applied without another lock, per-channel filters and gains, version 1, a FIR delayed by its 255-frame block and `GetLatency()` saying so, a FIR at another rate refused, and 40 rewrites while another thread runs `APOProcess()` staying finite and full-length. Deliberately excludes `DllRegisterServer`/`DllUnregisterServer` themselves (real `HKLM` writes, need admin — see `LOCAL_TEST_GUIDE.md`). Built and run with MSVC on the Windows host (`CLAUDE.md`). |

Run everything:

```bash
# C++ (from a configured CMake build directory)
ctest --output-on-failure
# — or, without CMake, compile+link each test .cpp directly against the
#   sources it needs (see the header comment atop each test file for the
#   exact g++ invocation used to verify it in this environment)

# Python
cd CurveGen && pip install -e ".[dev]" && pytest tests/ -v
```

### Not covered (and why)

- **`Equalizer::LockForProcess()`** — building a fake `IAudioMediaType`/
  `WAVEFORMATEX` to exercise format negotiation would need a much larger COM
  mock surface than the direct-call approach used for `APOProcess()`
  (`test_com_exports.cpp` calls `APOProcess()` directly, bypassing
  `LockForProcess()` entirely — `m_channels` just falls back to its
  default-2 branch). This means the actual `Prepare()`/`SetBandsPeaking()`
  call sequence in `LockForProcess()`, and the real-`WAVEFORMATEX` path, are
  still untested. Reasonable next step if this matters: a minimal
  `IAudioMediaType` stub returning a fixed `WAVEFORMATEX`.
- **`DllRegisterServer` / `DllUnregisterServer`** (`ComExports.cpp`) — call
  through to real `HKEY_LOCAL_MACHINE` writes and need admin rights; the
  registry logic they depend on (`RegistryUtil.cpp`) is unit tested against
  a `HKEY_CURRENT_USER` scratch key instead (`test_registry_util.cpp`), but
  the two entry points themselves are still only exercised manually via
  `regsvr32` per `LOCAL_TEST_GUIDE.md`.
- **`pipewire_backend.cpp`** — requires a running PipeWire graph (or at least
  `libpipewire-0.3-dev` to compile); untested here for the same reason the
  daemon couldn't be built end-to-end in this environment.
- **`coreaudio_backend.h`** — no backend source exists for macOS to test
  (§7.3).
- **The GUI** (`GUI/`) — no .NET SDK was available in the environment this
  was written in, and there is no existing GUI test project to extend. The
  ViewModel logic (throttling, clamping, preset round-trip) is a reasonable
  next target if a test project is added.
- **A second measurement-file format** — `curvegen/loaders.py` only has the
  extension point implemented (§6.2); no second format is registered or
  tested yet, since its exact layout wasn't known when this was written.
- **`visualize`'s output against a real acoustic measurement or real
  Equalizer APO / eq-daemon audio** — only checked against synthetic WAVs
  in this sandbox (§6.1); the biquad math is a direct port of
  `DSP/Biquad.cpp`, which is the closest available substitute for that
  end-to-end hardware test.
- **`Tools/WavEqTest.cpp`** — this is a manual inspection CLI, not something
  with pass/fail assertions; it's still useful as a quick end-to-end sanity
  check (`WavEqTest in.wav out.wav`) and is exercised that way in
  `LOCAL_TEST_GUIDE.md`-style manual testing, but it isn't part of the
  automated suite. Its FIR+IIR output was, however, independently
  cross-checked outside this repo's own test/toolchain — against from-scratch
  NumPy/SciPy reference implementations (linear convolution, and a
  standalone RBJ-biquad time-domain recursion) run over the real compiled
  binary's WAV output, max error ~1e-4, consistent with float32 precision.
- **The FIR engine integrated into a live signal chain** — covered by
  `DSP/tests/test_partitioned_convolver.cpp` (and, for the reference
  engine, `DSP/tests/test_overlap_add.cpp`) for correctness/RT-safety of the
  engine itself, and by `DSP/tests/test_eq_pipeline.cpp` for its combination
  with `Equalizer10Band` inside `EqPipeline` (§2.4). Still not covered:
  nothing at the unit level. `EqPipeline` now runs in the PipeWire
  callback (measured in a live graph, `LIVE_TEST_PLAN.md` L5), in the
  Windows APO (L4) and in the WASAPI backend (not yet measured, L7);
  CoreAudio has no backend (§4.3).
- **Equalizer APO itself** — `eq-curvegen eqapo`'s output has been checked
  against the format Equalizer APO documents and against a hand-rolled test
  parser, but it has not been run through an actual Equalizer APO
  installation in this environment (no Windows available here). Treat the
  generated config as format-correct and pipeline-consistent, not as
  confirmed-working against the real application, until someone does that
  check on real Windows hardware.

---

*This document describes the codebase as of the commit it was added in. If
you fix §7.1–§7.3, please update this file in the same change — that's the
whole point of keeping it next to the code instead of in the thesis PDF.*
