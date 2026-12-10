# System Equalizer — Project Documentation

*English · [Polski](../pl/DOCUMENTATION.md)*

This document covers the whole project in one file: what it is for, how it is
built, how to build, run and test it, what has been verified, and what has
not. Each section ends with a pointer to the detailed document it
summarises. When the two disagree, trust the detailed document and
[`TEST_RESULTS.md`](TEST_RESULTS.md).

State as of 2026-11-28.

---

## Contents

1. [Purpose and audience](#1-purpose-and-audience)
2. [What is in the repository](#2-what-is-in-the-repository)
3. [How the pieces fit together](#3-how-the-pieces-fit-together)
4. [DSP core](#4-dsp-core)
5. [Windows APO](#5-windows-apo)
6. [Daemon and IPC](#6-daemon-and-ipc)
7. [CurveGen: measurement and correction](#7-curvegen-measurement-and-correction)
8. [GUI](#8-gui)
9. [Building](#9-building)
10. [Room correction, step by step](#10-room-correction-step-by-step)
11. [Testing](#11-testing)
12. [What has been verified](#12-what-has-been-verified)
13. [Known limitations](#13-known-limitations)
14. [Pitfalls for contributors](#14-pitfalls-for-contributors)
15. [Glossary](#15-glossary)
16. [Document index](#16-document-index)

---

## 1. Purpose and audience

System Equalizer is a system-wide audio equalizer with a room-correction
module. It aims to do three things in one package:

1. **Measure** a listening room: play a test signal through the speakers and
   record it with a microphone.
2. **Generate** a correction curve from that measurement automatically.
3. **Apply and refine** it: run the curve on all system audio, measure again,
   and adjust.

It is aimed at audiophiles and music listeners who want a better listening
experience without becoming acoustics experts.

The engine that applies the curve today is
[Equalizer APO](https://equalizerapo.com), a mature third-party Windows
equalizer. The project's own engines (a Windows APO and a Linux daemon) work,
but they are limited to 10 fixed bands. Widening them is the planned next
step (see §13).

---

## 2. What is in the repository

| Module | Path | Language | Purpose |
|---|---|---|---|
| DSP core | `DSP/` | C++17 | Biquad filters, `FilterBank` (up to 128 of Equalizer APO's biquads: PK LSC HSC LP HP BP NO AP, in double), FFT convolution (FIR) |
| Daemon | `daemon/` | C++17 | Real-time audio process with a JSON-line IPC server; PipeWire backend on Linux |
| Windows APO | `Equalizer/` | C++ | A COM Audio Processing Object loaded by the Windows audio engine |
| GUI | `GUI/` | C# / Avalonia (.NET 8) | 10-band sliders, the Measure & Test tab, the EQ layers tab |
| CurveGen | `CurveGen/` | Python 3.11+ | Measurement, curve generation, Equalizer APO export, live-test tools |
| Shared schema | `shared/preset_schema.json` | JSON Schema | The preset format: v1 10 bands, v2 a filter list |
| Test VMs | `vm/` | Python / PowerShell | Disposable VirtualBox machines for Linux and Windows tests |
| WAV tool | `Tools/WavEqTest.cpp` | C++ | Runs the EQ over a WAV file offline |
| Docs | `docs/en/`, `docs/pl/` | Markdown | All documentation, in English and Polish |

Repository map with more detail: [`README.md`](README.md) and the root
`CLAUDE.md`.

---

## 3. How the pieces fit together

The project is **two separate real-time hosts sharing one DSP library**,
plus a Python tool that feeds them curves:

```
                 DSP/  (FilterBank, PartitionedConvolver, EqPipeline)
                   |                         |
        Equalizer/ (Windows APO)      daemon/ (PipeWire on Linux)
        loaded by audiodg.exe          controlled over JSON-line IPC
                                               |
                                       GUI/  and  eq-curvegen send

        CurveGen/ -- measurement -> correction -> preset or
                     Equalizer APO config (eq-curvegen eqapo / layers)
```

Key facts:

- The APO and the daemon are **independent**. They share no process, state
  or IPC; each links `DSP/` directly.
- The GUI's equalizer sliders and `eq-curvegen send` talk **only to the
  daemon**: a Unix socket on Linux, the named pipe `\\.\pipe\eq-daemon` on
  Windows.
- The path that works end to end on Windows today goes around both engines:
  CurveGen writes an **Equalizer APO config**, and Equalizer APO applies it.
  The GUI's Measure & Test and EQ tabs use this path.

Diagrams: [`../diagrams/dsp_execution_pipeline.svg`](../diagrams/dsp_execution_pipeline.svg),
[`../diagrams/curvegen_data_flow_pipeline.svg`](../diagrams/curvegen_data_flow_pipeline.svg).
Details: [`ARCHITECTURE.md`](ARCHITECTURE.md) §1.

---

## 4. DSP core

- **`Biquad`** is one RBJ peaking filter (2nd-order IIR). Its coefficients
  are double-buffered behind an atomic index. A control thread writes the
  inactive set and flips the index; the audio thread reads the index once per
  buffer. There are no locks and no allocation on the audio path. At 0 dB the
  filter is mathematically an exact pass-through.
- **`Equalizer10Band`** cascades 10 biquads at
  31, 62, 125, 250, 500, 1k, 2k, 4k, 8k and 16k Hz, with one Q shared by all
  bands. An instance that was never `Prepare()`d copies input to output
  unchanged.
- **`PartitionedConvolver`** is FFT convolution for FIR filters of up to
  65536 taps, cut into 256-tap pieces so the work per block grows with the
  filter, not with one huge FFT; built on the bundled KissFFT. Its latency
  is `blockSize − 1` samples at any length and it never allocates on the
  audio path. **`OverlapAdd`**, the single-FFT engine it replaced, is kept
  as its test reference.
- **`EqPipeline`** combines the FIR and IIR stages. The Linux daemon, the
  Windows APO and `WavEqTest` use it.

**Real-time rule:** code on the audio callback path must not allocate, lock
or block. `SetBandsPeaking()` and `SetImpulseResponse()` look like simple
setters but are not real-time safe; call them from a control thread.

Details: [`ARCHITECTURE.md`](ARCHITECTURE.md) §2.

---

## 5. Windows APO

`Equalizer.dll` is a COM object (`CLSID_Equalizer`) that the Windows audio
engine (`audiodg.exe`) loads into the playback chain of an output device.

- `LockForProcess()` reads the format and configures the EQ with a built-in
  curve, or with the preset in `%ProgramData%\SystemEqualizer\apo_preset.json`
  when there is a valid one; a watcher reloads that file while audio runs
  (`ARCHITECTURE.md` §3). `APOProcess()` applies a preamp, the EQ and a ±1 clamp to every
  buffer. The per-block maths lives in `ApoDsp::ProcessBlock()` so it can be
  tested on any platform.
- The audio engine creates every APO **aggregated** (it passes its own
  `IUnknown`). `Equalizer` therefore implements `IUnknown` by hand rather
  than as a WRL `RuntimeClass`.
- Installation takes three registry changes:
  1. Run `regsvr32`, which writes the COM class and the APO catalog entry
     under `HKLM\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects`.
  2. Put our CLSID in the device's `FxProperties` under
     `{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5`. That key denies writes even
     to SYSTEM, so `vm/windows/set_fx.ps1` writes it using the backup/restore
     privileges and saves the old values first.
  3. Restart the audio service.
- Use the `,5` slot (stream effect) **only**. Setting `,5` and `,6` together
  creates two instances and applies the curve twice.
- The curve is compiled in. There is no way to change it at run time, and
  there is no IPC to the APO.

`Equalizer/tests/live/host_l4.ps1` installs, measures and fully undoes all of
this on the test machine. It needs administrator rights, and it saves and
restores every value it changes.

Details: [`ARCHITECTURE.md`](ARCHITECTURE.md) §3 and §7.1/§7.7,
[`LOCAL_TEST_GUIDE.md`](LOCAL_TEST_GUIDE.md),
[`REPORT_APO_INSTALL_ATTEMPTS.md`](REPORT_APO_INSTALL_ATTEMPTS.md).

---

## 6. Daemon and IPC

`eq-daemon` is a standalone process that hosts the DSP in real time.

- **Linux / PipeWire:** the daemon registers a PipeWire filter node with two
  inputs and two outputs. It uses three threads:
  - the real-time callback, which only processes audio;
  - a control thread, which redesigns filters and loads FIR responses;
  - the PipeWire loop thread.

  The sample rate is read from the graph clock, and the bands are redesigned
  whenever it changes. Built and tested against PipeWire 1.0.5.
- **Windows:** a WASAPI bridge between two devices: it captures the
  loopback of a source output (ideally a virtual cable that apps play to),
  equalises it and renders it to the DAC. A drift buffer sits between the
  two clocks (`--latency-ms`, underruns and overruns in `get_state`). IPC
  over a named pipe. Unit- and IPC-tested; not yet measured on real audio
  (`LIVE_TEST_PLAN.md` L7).
- **macOS:** there is no backend; the target is skipped.

**IPC protocol:** newline-delimited JSON over the Unix socket
`/tmp/eq-daemon.sock`. Commands are `set_bands` (10 gains), `set_filters`
(a list of up to 128 PK / LSC / HSC / LP / HP / BP / NO / AP filters, each with its own Fc, Q and
gain), `set_preamp`, `set_enabled`, `set_fir`, `clear_fir` and `get_state`.
Whichever of `set_bands` and `set_filters` came last is the curve, and
`get_state` says which (`"curve"`). `load_preset` is a stub that always
answers with an error.

```
{"cmd":"set_bands","gains_db":[3,2,0,0,0,0,0,1,2,3]}
{"ok":true}
{"cmd":"set_filters","filters":[{"type":"PK","fc":90,"q":5,"gain_db":-6},{"type":"LSC","fc":80,"q":0.7,"gain_db":3}]}
{"ok":true}
```

The engine behind both is `DSP::FilterBank` (`ARCHITECTURE.md` §2.4); the
Windows APO runs it too, behind the same FIR stage (`DSP::EqPipeline`),
with its built-in 10-band curve or the version-1/2 preset in its preset file.

Details: [`ARCHITECTURE.md`](ARCHITECTURE.md) §4,
[`ipc_protocol.md`](ipc_protocol.md).

---

## 7. CurveGen: measurement and correction

Install with `cd CurveGen && pip install -e ".[dev]"`. The command is
`eq-curvegen`.

### 7.1 Measurement methods

All three produce an impulse response (IR), from which the frequency response
is computed:

| Method | How it works | Strengths and weaknesses |
|---|---|---|
| Log sweep (Farina) | Exponential sine sweep, deconvolved | Distortion separates out ahead of the IR. |
| MLS | Maximum-length sequence, circular cross-correlation | The default (the thesis advisor's preference). Crest factor 1, so it plays 3 dB quieter. Distortion and clock drift smear across the IR. |
| Noise, H1 | Pink or white noise; `H1 = Gxy / Gxx` against the played signal | The noise colour cancels. It also gives coherence, a per-frequency quality measure. |

A method comparison overlays the three, referenced to 1 kHz, with each one's
difference from the sweep.

### 7.2 Correction

The target is flat, optionally tilted toward the Harman in-room curve (Olive et al. 2013), or your
own target / house curve from a REW-style `Hz dB` file (`--target`;
`curvegen/target.py`). Everything is referenced to 1 kHz because the microphone is not calibrated in
absolute level. Two solvers exist:

- **Graphic** (`flatten.py`): gains for the 10 fixed bands. The bands overlap
  (Q 1, an octave wide, an octave apart), so all ten gains are **solved
  together** against the real cascade response by bounded least squares. One
  band's gain is therefore not meaningful on its own; judge the delivered
  response instead.
- **Parametric** (`parametric.py`, best-fit auto-EQ, **the default** for
  `eqapo`): the solver also chooses each filter's centre frequency and Q.
  This is much better on narrow room modes. On a synthetic +10 dB mode at
  90 Hz, Q 6, the worst remaining error is 0.56 dB, against 6.70 dB for the
  fixed grid.

A parametric curve goes to **Equalizer APO** or, as a version-2 filter
preset (`layers --preset`, `autoeq --preset`), to the daemon with `send`
(`set_filters`). `measure`'s JSON preset and the main window's sliders are
still 10 gains at one shared Q.

### 7.3 Channels

`--channels L,R`, or one recording per speaker with
`--channel-input L=left.wav`, produces a `Channel:` block per speaker. The
preamp is shared and written before the first `Channel:` line, and the file
ends with `Channel: all`. Level matching between speakers (`--match-channels`)
is **off** by default, because with one microphone an imbalance is often the
mic's position rather than the speakers.

### 7.4 EQ layers

An EQ project (a JSON file, `curvegen/layers.py`) is four layers, summed and
written as one Equalizer APO config:

| Layer | Filters |
|---|---|
| `auto` | the parametric auto-EQ from a measurement, each filter switchable on or off |
| `graphic` | an ISO graphic EQ with 10, 15 or **31** (default) bands, ±12 dB each |
| `user` | the user's own filters, any of Equalizer APO's: `PK`, shelves by centre and Q (`LSC` / `HSC`) or by corner and slope (`LS` / `HS`), `LP` / `HP` up to 48 dB/oct, `BP`, `NO`, `AP` |
| `curve` | any curve, as frequency / gain points typed in or imported from a REW-style `Hz dB` file; a `GraphicEQ` line for Equalizer APO, a minimum-phase FIR (`set_fir`) for the daemon |

The preamp defaults to `auto`: it is set to minus the largest boost of the
combined curve, so the result cannot clip.

`eq-curvegen import` (and the EQ tab's **Import Equalizer APO / REW file...**)
reads an existing Equalizer APO config or a Room EQ Wizard filter export into
the `user` and `curve` layers, by Equalizer APO's own rules, and refuses a
whole file it cannot hold (`ARCHITECTURE.md` §6.3).

### 7.5 Commands

| Command | What it does |
|---|---|
| `eq-curvegen measure` | measurement WAV → 10-band JSON preset (graphic) |
| `eq-curvegen eqapo` | measurement → Equalizer APO config (parametric by default; `--mode graphic`) |
| `eq-curvegen autoeq` | IR → auto layer of an EQ project (`--project`); `--mode hybrid`: wide bells + the precise rest as an FIR; `fir` / `inverse`: all of it as an FIR; `--correct-range LO HI` |
| `eq-curvegen layers` | EQ project → Equalizer APO config, plot, band-set switch (`--bands`) |
| `eq-curvegen import` | Equalizer APO config / REW filter export → an EQ project's user and curve layers |
| `eq-curvegen visualize` | 4-stage report: measured, curve, predicted, measured after |
| `eq-curvegen plot` | response and correction chart |
| `eq-curvegen send` | push a JSON preset to the running daemon |

The live-test tools in `CurveGen/tools/` are `livetest.py` (`devices`,
`level`, `capture`, `compare-methods`, `analyze`, `predict`, `compare`,
`l2configs`), `loopback.py`, `sweep.py` and `capture.py`. Each tool can write
a `--json` report in the `eq-livetest-report/1` format, which the GUI draws.

Details: [`ARCHITECTURE.md`](ARCHITECTURE.md) §6,
[`curvegen-tools.md`](curvegen-tools.md).

---

## 8. GUI

`cd GUI && dotnet run`. There are three tabs:

- **Equalizer:** 10 sliders (±12 dB), preamp and on/off, sent to the daemon.
  Needs a running `eq-daemon` (Linux or Windows).
- **Measure & Test:** runs the live tests L2 (digital loopback) and L3
  (acoustic loop) from buttons, and plots each tool's report. Steps:
  setup → devices → level check → capture → method comparison → curve and
  prediction → apply → measure again → compare.
- **EQ:** the three layers from §7.4. It has auto-EQ from a measurement, ISO
  graphic sliders, a table of user filters, and a plot of the measured,
  combined and predicted curves.

**Safety rules,** pinned by `GUI.Tests`:

- Nothing plays at startup, and nothing plays without a click and a
  confirmation that names the device, method and level.
- Acoustic tests start at **−30 dBFS** every time. The level is capped at
  −6 dBFS and marked loud above −20 dBFS.
- The GUI changes Equalizer APO's `config.txt` only inside a **test
  session**. A session backs up `config.txt`, then replaces it with a single
  `Include: live_test.txt` line. **Restore config.txt** puts the original
  back.
- **Cancel / stop** kills the running tool and its playback.

Results are saved in timestamped run folders under
`Documents\SystemEqualizer\LiveTests`.

Details: [`GUI_LIVE_TESTS.md`](GUI_LIVE_TESTS.md).

---

## 9. Building

**Linux (DSP, daemon, tests):**

```bash
sudo apt install cmake libpipewire-0.3-dev
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j$(nproc)
ctest --test-dir build --output-on-failure
```

**Windows (APO DLL):** open `Equalizer.sln` in Visual Studio and build
**Equalizer** for Release|x64. The Windows-only COM and registry tests are the
**EqualizerRegistryUtilTests** and **EqualizerComExportsTests** projects in
the same solution. The CMake build also works on Windows after running
`vcvars64.bat`.

**GUI:** `dotnet build GUI`, then `dotnet test GUI.Tests`. The tests use a fake
process runner and temporary folders, and never play audio.

**CurveGen:** `cd CurveGen`, `pip install -e ".[dev]"`, then `pytest tests/`.
The live tools also need `sounddevice` and `soundcard`.

Requirements and details: [`README.md`](README.md),
[`TEST_PLAN.md`](TEST_PLAN.md) phases 0–1.

---

## 10. Room correction, step by step

The workflow that works today on Windows with Equalizer APO installed:

1. **Measure** the room with the GUI's Measure & Test tab, or with
   `livetest.py capture`. Any method works; MLS is the default. Take at
   least two measurements and check that they repeat.
2. **Generate** the curve:
   `eq-curvegen eqapo --input room_ir.wav --ir --output room_curve.txt`.
   In the GUI, use **Auto-EQ from this IR** on the EQ tab.
3. **Apply** it: add `Include: room_curve.txt` to Equalizer APO's
   `config.txt`. The GUI does this inside a test session.
4. **Measure again** and compare with the prediction.
5. **Refine:** adjust the graphic and user layers by ear or by measurement.
   You can also run another pass, keeping the earlier curve in place.

On a real room in Run 1, two passes brought the RMS deviation above 100 Hz
from 4.19 dB to 0.90 dB.

**An uncalibrated microphone** corrects microphone, speaker and room
together. Use a measurement microphone with its calibration file for a curve
you will listen to.

Details: [`TEST_PLAN.md`](TEST_PLAN.md) phase 3,
[`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) L3.

---

## 11. Testing

| Level | What | Where |
|---|---|---|
| Unit | DSP maths, PartitionedConvolver, OverlapAdd, EqPipeline, APO block maths, EqState, IPC over a real socket (POSIX) or named pipe (Windows), the WASAPI drift buffer and device matching (ctest); the real daemon with `--no-audio` (pytest, xUnit); COM and registry (Visual Studio projects); CurveGen (pytest); GUI view models and services (xUnit) | every machine |
| L0 | Inventory: devices, installed APOs, registry | test machine |
| L1 | The offline gate: everything above passes | test machine, VMs |
| L2 | **Digital loopback:** play through the live Windows engine and capture after the APOs. This checks that Equalizer APO applies each CurveGen config exactly; the pass mark is 0.25 dB. | host, `eq-win` VM |
| L3 | **Acoustic loop:** speaker → microphone → curve → apply → measure again | the user at the speakers |
| L4 | The in-repo APO inside `audiodg.exe`, measured by loopback | host (admin), `eq-win` VM |
| L5 | The daemon in a live PipeWire graph; the pass mark is 0.05 dB from the model | `eq-linux` VM |
| L6 | GUI smoke test on the Windows desktop | not yet run |
| L7 | eq-daemon on Windows (WASAPI): transparency, a curve, a FIR, drift, recovery, the GUI flow | not yet run |

The VMs are disposable VirtualBox machines, restored from a clean snapshot
for every run: `python vm/linux/run_tests.py` and
`python vm/windows/run_tests.py`. See [`vm.md`](vm.md).

Details: [`ARCHITECTURE.md`](ARCHITECTURE.md) §9,
[`TEST_PLAN.md`](TEST_PLAN.md), [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md).

---

## 12. What has been verified

Summary of [`TEST_RESULTS.md`](TEST_RESULTS.md); the numbers are measured,
not modelled.

| What | Result | Run |
|---|---|---|
| Room-correction loop on real hardware | RMS above 100 Hz: 4.19 → 1.61 → **0.90 dB** in two passes; repeatability 0.09 dB | 1 |
| Daemon in a live PipeWire graph | 12/12 scenarios; every response within 0.05 dB of the model; bypass bit-exact | 3 |
| Equalizer APO applying CurveGen configs (VM and host) | **0.000 dB** for graphic, parametric, per-channel and the leak negative control | 4, 5 |
| L2.4 at full scale | 0.135 dB; the Windows output limiter sets the peak | 4, 5 |
| In-repo APO in `audiodg.exe` (VM and host) | the compiled-in curve applied once, within **0.014 dB** | 4, 6 |
| In-repo APO's preset file, loaded while audio plays (VM) | per-speaker parametric within **0.006 dB**, a 4096-tap FIR within **0.014 dB**; a FIR at the wrong rate refused | 11 |
| Unit tests | pytest 291, GUI.Tests 47, ctest 8 (Linux) / 7 (Windows); the COM and registry test projects pass | latest |

Defects found by these runs and fixed (numbered F1–F22 in
[`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) §3):

- The APO's EQ never processed audio, and its gain defaulted to zero.
- APO registration wrote the catalog to a key Windows does not read (F15).
- The APO refused COM aggregation, so audiodg ran without it (F17).
- Three-decimal `Fc` values were read by Equalizer APO as thousands, which
  silenced every parametric config (F20).
- The daemon failed to compile, kept a fixed 48 kHz design, and crashed at
  shutdown (F8–F10).
- `eq-curvegen` failed on a cp1252 console (F12).
- The band solver was band-by-band and is now solved together (#3).

---

## 13. Known limitations

- **Per-channel curves reach the daemon only as a filter list.** Parametric
  curves, ISO 15/31-band graphic EQ, shelves and per-speaker corrections
  (filters limited to channels, per-channel gains) reach it with
  `set_filters`, but its FIR stage (an EQ project's curve layer) is one
  filter for every channel, and an EQ project itself has no per-channel
  layer yet. The Windows APO takes the same preset from a file (filters,
  channel gains, preamp, FIR); the EQ tab's **Apply to Windows APO**
  writes it, and no IPC is needed because the APO polls it. A FIR there
  must be designed at the endpoint's mix rate or it is refused.
- **No phase correction, and the precise part is IIR.** Every layer is
  minimum-phase; the detailed auto-EQ is biquads and the FIR (16384 taps
  by default, about 2.9 Hz resolution at 48 kHz; up to 65536 since the
  partitioned engine) holds only the curve layer. The intended default is a
  precise FIR plus IIR for shelves and wide bells; the steps there (a
  longer partitioned FIR, done; auto-EQ as FIR; optional mixed-phase
  correction with a latency budget) are in `ARCHITECTURE.md` §6.4.
- **Windows:** the daemon equalises one device's output into another, not
  the whole system (that is what an APO does), and its streaming has not
  been measured yet (`LIVE_TEST_PLAN.md` L7). The in-repo APO has no IPC;
  it reads its curve from a preset file (`ARCHITECTURE.md` §3).
- **macOS:** no audio backend.
- **The 1 kHz reference:** a defect exactly at 1 kHz is invisible to the
  correction, by construction.
- **Low frequencies:** below about 62 Hz the measurement uncertainty is
  about ±1 dB.
- **Two preset serialisers** (C# and Python) are kept compatible by
  convention only.
- **Not yet done:** L3 in an anechoic chamber (planned for 2026-11-30), L6,
  checking the LSC/HSC shelves against Equalizer APO on loopback, and a
  second measurement-file format (only the loader extension point exists).

Details: [`ARCHITECTURE.md`](ARCHITECTURE.md) §7.

---

## 14. Pitfalls for contributors

The full list is in the root `CLAUDE.md`. The ones that have cost the most:

- Don't put DSP state in a function-local `static` in the APO, and don't
  reconfigure `m_eq` on the fly without fencing off the real-time callback.
- Don't make `Equalizer` a WRL `RuntimeClass` again; audiodg aggregates it.
- Never write an Equalizer APO `Fc` with exactly three decimals.
- Every config CurveGen writes must parse with `tools/loopback.parse_eqapo`.
  Add a new filter type to the writer and the parser together.
- `eq-curvegen` output must stay ASCII (Windows pipes use cp1252).
- In multichannel configs, write the preamp before the first `Channel:` line
  and end the file with `Channel: all`.
- Don't judge a graphic curve by one band's gain; judge the delivered
  response.
- Endpoint registry: `{d04e05a6…}` lists APOs, `{d3993a3f…}` lists
  processing modes. Write `FxProperties` only through
  `vm/windows/set_fx.ps1`.
- `.vcxproj`: headers go in `<ClInclude>`, and every configuration needs
  `stdcpp17` and `runtimeobject.lib`.
- Docs: change `docs/en/` and `docs/pl/` in the same commit.

---

## 15. Glossary

| Term | Meaning |
|---|---|
| APO | Audio Processing Object: a COM plug-in the Windows audio engine runs on a device's audio |
| audiodg | `audiodg.exe`, the Windows audio engine process that hosts APOs |
| Biquad | 2nd-order IIR filter, the building block of every EQ here |
| Peaking (PK) / shelf (LSC, HSC; LS, HS by corner) | a filter that boosts or cuts around one frequency / below or above one frequency |
| LP / HP / BP / NO / AP | low-pass, high-pass, band-pass, notch (a narrow deep cut) and all-pass (changes phase only) |
| Q | filter sharpness; higher Q means a narrower band |
| IR | impulse response, from which the frequency response is computed |
| Sweep / MLS / H1 | the three measurement methods (§7.1) |
| Coherence | 0–1 per frequency: how much of the recording the played signal explains |
| Loopback | capturing what the audio engine sends to a device, digitally, after the APOs |
| RT, RT-safe | real time; code that never allocates, locks or blocks on the audio thread |
| Preamp | a fixed gain ahead of the filters, usually negative to leave headroom |
| dBFS | decibels relative to digital full scale |
| Graphic / parametric EQ | fixed bands with adjustable gains / filters with free frequency, Q and gain |
| Harman target | a listener-preference curve with a gentle bass rise and treble tilt |
| Target / house curve | the response you want after correction; flat, Harman, or your own file |

---

## 16. Document index

| Document | Contents |
|---|---|
| [`README.md`](README.md) | quick start, build, structure |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | data flow, RT-safety model, every module in depth, known issues, test coverage |
| [`ipc_protocol.md`](ipc_protocol.md) | IPC command reference |
| [`curvegen-tools.md`](curvegen-tools.md) | capture and live-test tools |
| [`GUI_LIVE_TESTS.md`](GUI_LIVE_TESTS.md) | operator checklist for the GUI tests and EQ layers |
| [`TEST_PLAN.md`](TEST_PLAN.md) | end-to-end verification, cold checkout to a real room (phases 0–5) |
| [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) | tests against the live audio engine (L0–L6), findings F1–F22 |
| [`TEST_RESULTS.md`](TEST_RESULTS.md) | every run, with the numbers |
| [`LOCAL_TEST_GUIDE.md`](LOCAL_TEST_GUIDE.md) | manual local testing |
| [`vm.md`](vm.md) | the test VMs |
| [`REPORT_APO_INSTALL_ATTEMPTS.md`](REPORT_APO_INSTALL_ATTEMPTS.md) | history of the APO installation problems |
| [`report.md`](report.md) | the January 2026 technical report |
