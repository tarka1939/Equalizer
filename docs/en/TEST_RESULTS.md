# Test results

*English · [Polski](../pl/TEST_RESULTS.md)*

Records of executed test runs. The procedure being followed is
[`TEST_PLAN.md`](TEST_PLAN.md); this file records what actually happened when it
was run, including the numbers.

---

## Run 1 — 2026-09-01, Phases 0–3

**Commit:** `6180710` (branch `claude/code-review-2ed8ee`, working tree clean)
**Outcome:** Phases 0–2 pass. **Phase 3 passes** — the correction loop closed and
converged over two iterations on real hardware.

| Metric (above 100 Hz) | Before | After pass 1 | After pass 2 |
|---|---|---|---|
| RMS deviation | 4.19 dB | 1.61 dB | **0.90 dB** |
| Worst band | 8.70 dB | 3.16 dB | **1.78 dB** |

79% reduction in RMS deviation, improving monotonically.

Phase 4 (in-repo APO install) and Phase 5 (Linux daemon) were **not** run.

---

### Environment

| Component | Version |
|---|---|
| OS | Windows 11 |
| Toolchain | Visual Studio 2026 Community, MSVC 14.51 |
| Python | 3.14.3, venv at `.venv` |
| .NET SDK | 10.0.302 |
| Equalizer APO | installed, `C:\Program Files\EqualizerAPO` |
| REW | **not installed** — see "Deviations" below |

### Phases 0–2

| Step | Expected | Actual |
|---|---|---|
| 0.1 Toolchain | cl / msbuild / cmake / ninja resolve | ✅ MSVC 14.51 |
| 0.2 Python venv | `deps ok` | ✅ |
| 0.3 .NET | 8.0+ SDK | ✅ 10.0.302 |
| 1.1 ctest | 7/7 pass | ✅ 7/7 |
| 1.2 APO DLL | 4 configurations build | ✅ all 4 |
| 1.3 RegistryUtilTests | 28 checks, 0 failures | ✅ |
| 1.3 ComExportsTests | 42 checks, 0 failures | ✅ |
| 1.4 pytest | 88 passed, 1 warning | ✅ |
| 1.5 GUI | 0 warnings, 0 errors | ✅ |
| 1.6 eq-daemon | exits 1 on IPC stub | ✅ exit 1 |
| 2.2 Synthetic curve | −9.56 @125 Hz, +4.09 @2 kHz | ✅ every band to the decimal |

Running the plan also exposed two defects **in the plan itself**, fixed in
`6180710`: a broken 0.1 verification command, and the `cmd` parse-time
expansion trap (`%PATH%` / `%errorlevel%` expand when a line is *parsed*, so
one-lining the toolchain activation silently discards it).

---

### Deviations from the plan

Phase 3.1 specifies capturing an impulse response with REW. REW is not
installed on this machine, so **sweep capture and deconvolution were built for
this run** (now committed at [`CurveGen/tools/`](../../CurveGen/tools)) rather than
using the documented tool.

Two further deviations, both accepted deliberately:

- **Uncalibrated microphone.** The only inputs available are a Realtek laptop
  mic array and the mic input on an iBasso DC04U. The measured curve therefore
  corrects microphone + speaker + room *combined*, and is not a valid listening
  preset. This was accepted because the goal of the run was to validate that
  **successive measurements are consistent and that the loop converges** — for
  which the microphone only needs to be repeatable, not accurate. Repeatability
  was measured, not assumed (see below).
- **Flat target, not Harman.** `--harman` was deliberately omitted so the
  success criterion is unambiguous: a correct loop drives the measured response
  toward 0 dB.

---

### New tooling and its offline validation

An exponential-sine-sweep (Farina) capture and deconvolution path was written
to replace REW. Because this is new code in the trust-critical path — a subtly
wrong deconvolution yields a confidently wrong curve — it was **validated
offline before being pointed at hardware**: synthesise a sweep, push it through
a filter whose response is known in closed form, deconvolve, and compare.

Recovery error against the known cascade, referenced to 1 kHz:

| Frequency | 31 Hz | 62 Hz | 125 Hz | 250 Hz | 500 Hz | 2 kHz | 4 kHz | 8 kHz |
|---|---|---|---|---|---|---|---|---|
| Error | −0.87 | −0.69 | +0.18 | −0.05 | +0.14 | +0.09 | +0.02 | +0.04 |

Max 0.87 dB, mean 0.26 dB, unchanged at −60 and −40 dB SNR; degrading only to
1.05 dB max at −20 dB SNR. The low-frequency error is expected: a
16384-sample IR at 48 kHz is 341 ms, which limits resolution at 31 Hz.

> **Later correction (Run 2):** the low-frequency error was mostly
> `deconvolve()` keeping only 256 samples ahead of the IR peak, not IR length.
> Widening that window to 4096 brings 31 / 62 Hz from 0.79 / 0.52 dB to
> 0.10 / 0.13 dB offline. Every Run 1 measurement predates the fix, so its
> 31 and 62 Hz values carry that bias — `LIVE_TEST_PLAN.md` F4.

> A first version of the validation script reported a spurious constant
> ~1.85 dB error. The script was wrong, not the deconvolution — it compared a
> *single* filter's response against the *cascade's*. Recorded here because the
> failure looked exactly like a real systematic offset.

---

### Measurement chain setup

| Setting | Value |
|---|---|
| Output | WASAPI device 13, `Głośniki (DC04U)` — iBasso DC04U USB DAC → speakers |
| Input | WASAPI device 15, `Zestaw mikrofonów (Realtek(R) Audio)` |
| Sample rate | 48 kHz |
| Sweep | 20 Hz – 20 kHz, 6 s, 0.5 s lead-in, 1.0 s tail |
| IR length | 16384 samples |

#### Level selection

A first level ladder was run while the house was noisy and produced no workable
setting — the input clipped before reaching usable SNR:

| Playback amp | Input peak | SNR |
|---|---|---|
| 0.30 | 2.368 (clipped) | 20.3 dB |
| 0.15 | 1.004 (clipped) | 14.6 dB |
| 0.06 | 0.448 | 4.7 dB |
| 0.02 | 0.177 | 3.0 dB |

The run was aborted and resumed once the house was quiet, with the ambient
floor down from ≈ −33 dBFS to ≈ −44 dBFS:

| Playback amp | Input peak | SNR |
|---|---|---|
| 0.06 | −6.1 dBFS | 15.3 dB |
| **0.10** | **−2.2 dBFS** | **21.8 dB** |
| 0.13 | −0.9 dBFS | 19.3 dB |

`amp = 0.10` was used for the "before" and pass-1 measurements. Pass 2 used
`amp = 0.35` to offset the extra −4.13 dB of preamp; this is safe because every
comparison is referenced to 1 kHz and so is level-independent.

#### AGC investigation — hypothesis rejected

The flat noise floor across playback levels initially looked like automatic
gain control, which would have invalidated before/after comparison by making
the input path time-varying. Tested directly by recording silence and watching
whether the floor climbed: drift was +4.3 dB over 6 s in one run and −7.9 dB in
another — inconsistent with gain-riding. **The hypothesis was wrong**; the
cause was ordinary household noise. The repeatability result below settles it
conclusively.

---

### Repeatability — the gate for this run

Three identical back-to-back measurements of an unchanged room, `amp = 0.10`,
each processed through the real CurveGen path (`load_impulse_response` →
`smooth_octave` → band interpolation, referenced to 1 kHz):

| Band | run 1 | run 2 | run 3 | spread |
|---|---|---|---|---|
| 31 Hz | −2.39 | −1.39 | −1.69 | 1.00 |
| 62 Hz | +6.85 | +6.78 | +6.84 | 0.07 |
| 125 Hz | +1.40 | +1.38 | +1.47 | 0.09 |
| 250 Hz | +0.28 | +0.31 | +0.33 | 0.06 |
| 500 Hz | −0.31 | −0.39 | −0.33 | 0.07 |
| 2 kHz | −3.94 | −3.96 | −3.96 | 0.02 |
| 4 kHz | −2.94 | −2.92 | −2.92 | 0.02 |
| 8 kHz | +8.70 | +8.69 | +8.71 | 0.02 |
| 16 kHz | −6.18 | −6.26 | −6.18 | 0.08 |

**Above 100 Hz: max spread 0.09 dB, mean 0.04 dB.** Differences between
before and after measurements are therefore signal, not scatter. 31 Hz is the
one soft band (1.00 dB) — little sweep energy and it is where room noise lives;
treat the bottom band as ±1 dB.

---

### Phase 3 results

All values in dB, referenced to 1 kHz. "Before" is the uncorrected room with
Equalizer APO DSP disabled.

| Band | Before | Pass 1 | Pass 2 |
|---|---|---|---|
| 31 Hz | −2.39 | −3.73 | +0.53 |
| 62 Hz | +6.85 | −0.27 | +1.43 |
| 125 Hz | +1.40 | −3.16 | **+0.32** |
| 250 Hz | +0.28 | −1.79 | **+0.77** |
| 500 Hz | −0.31 | −1.18 | −0.01 |
| 1 kHz | 0.00 | 0.00 | 0.00 |
| 2 kHz | −3.94 | −0.38 | −0.87 |
| 4 kHz | −2.94 | −1.16 | −1.78 |
| 8 kHz | **+8.70** | +1.27 | **−0.32** |
| 16 kHz | −6.18 | −1.78 | −1.32 |

Curves applied: pass 1 preamp −5.14 dB, pass 2 preamp −4.13 dB (−9.27 dB
total). Pass 2 was applied *in addition to* pass 1, since the residual was
measured with pass 1 active — both `Include:` lines were live.

Pass-2 repeatability across its two runs: 0.22 dB max above 100 Hz.

The two largest defects — +6.85 dB at 62 Hz and +8.70 dB at 8 kHz — were
reduced to +1.43 and −0.32 dB.

---

### Model check

Does the DSP model predict the physical result? Comparing
`before + cascade₁` (computed with `response.evaluate_eq_response_db()`)
against the measured pass-1 outcome:

**Model error above 100 Hz: max 1.19 dB, mean 0.46 dB.**

The chain behaves as the model says, so the residuals below are attributable to
the solver rather than to modelling or measurement error.

The same model predicted pass 2 at 0.52 dB RMS; the measured result was
0.90 dB (per-band error max 0.92 dB, mean 0.29 dB). Good enough to steer with,
not precise enough to trust as a final answer.

---

### Defect found: cascade overlap → [#3](https://github.com/tarka1939/Equalizer/issues/3)

`flatten.py` solves each band's gain by inverting the measured response *at
that band's centre only*, but the bands are a cascade of overlapping Q=1
peaking filters. Requested gain is not delivered gain:

| Band | Requested | Delivered | Gap |
|---|---|---|---|
| 125 Hz | −1.40 | **−4.72** | **−3.32** |
| 250 Hz | −0.28 | −2.30 | −2.02 |
| 4 kHz | +2.94 | **+0.59** | **−2.35** |
| 16 kHz | +6.18 | +3.78 | −2.40 |

Consequences observed:

- **Flat bands are actively damaged.** 125 Hz went +1.40 → −3.16 and 250 Hz
  +0.28 → −1.79 on pass 1, because the −6.85 dB correction at 62 Hz drags its
  neighbour down.
- **Iterating relocates the error rather than removing it.** 4 kHz went
  −1.16 → −1.78 on pass 2, as the 8 kHz correction shifted and pulled it along.

Iteration is a workaround. The fix is to solve for gains against the cascade
response — a bounded least-squares problem — instead of pointwise inversion.

### Related limitation → [#4](https://github.com/tarka1939/Equalizer/issues/4)

Curve generation is fixed to ten ISO band centres at a shared Q of 1.0. The
export format, JSON schema, and response model already support arbitrary Fc and
per-filter Q; only the solver and CLI do not. Depends on #3, since free filter
placement makes overlap more significant, not less.

---

### What this run does and does not establish

**Established:**

- Sweep capture and Farina deconvolution work (<0.2 dB above 125 Hz offline,
  confirmed on hardware).
- `measurement.py` IR loading is correct on real IRs, including the
  peak-centering fix — real exports have their peak near the start of the file,
  which the previous full-length Hann window destroyed.
- `flatten.py` correction generation and auto-preamp produce a curve that
  measurably flattens a real response.
- `eqapo_export.py` output is consumed by Equalizer APO without complaint and
  applied as written.
- The loop **converges** over successive iterations rather than oscillating.

**Not established:**

- **Absolute acoustic accuracy.** The microphone is uncalibrated, so the curve
  corrects mic + speaker + room together. It is not a listening preset and
  should not be judged by ear.
- Anything about the in-repo Windows APO in a live audio path (Phase 4 not run).
- Anything about the Linux/PipeWire daemon (Phase 5 not runnable).
- Behaviour below ~62 Hz, where measurement uncertainty is ±1 dB.

---

### Reproduction

Phase 3 as run here needs [`CurveGen/tools/`](../../CurveGen/tools), `sounddevice`
(`pip install sounddevice`), and device indices from
`python -c "import sounddevice; print(sounddevice.query_devices())"`.

Sequence: measure with DSP disabled → `eq-curvegen eqapo --input <ir> --ir
--output room_curve.txt` → add `Include: room_curve.txt` to Equalizer APO's
`config.txt` → re-measure → repeat, **adding** each new curve alongside the
previous ones rather than replacing them.

---

## Run 2 — 2026-10-13, live environment: L0–L2.1

**Procedure:** [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md).
**Commit:** `aadbbc5`, plus `CurveGen/tools/loopback.py` from the commit that
adds this entry.
**Outcome:** offline gate green; the loopback harness is bit-exact on the DUT;
**L2.2 onward blocked** because Equalizer APO is not attached to any active
endpoint (F3).

### L1 — offline gate (`TEST_PLAN.md` phases 0–2)

| Step | Expected | Actual |
|---|---|---|
| 1.1 ctest | 7/7 | ✅ 7/7 |
| 1.2 APO DLL | 4 configurations | ✅ all 4 (only pre-existing `C4003` / `C4267` warnings) |
| 1.3 RegistryUtilTests | 28 checks, 0 failures | ✅ |
| 1.3 ComExportsTests | 42 checks, 0 failures | ✅ |
| 1.4 pytest | 188 passed, 2 warnings | ✅ — the plan still said 88 / 1 (F7, fixed) |
| 1.5 GUI | 0 warnings, 0 errors | ✅ |
| 1.6 eq-daemon | exits 1 on the IPC stub | ✅ |
| 2.2 Synthetic curve | −9.01 @ 125 Hz, +4.84 @ 2 kHz, preamp −4.07 | ✅ every band to the decimal |

Environment: Python 3.14 venv, .NET SDK 10.0.302, Equalizer APO 1.4.2,
`soundcard` and `sounddevice` 0.5.6 (PortAudio V19.7.0-devel).

### L2.1 — loopback harness on the DUT

`loopback.py --device DC04U --amp 0.01`, at the endpoint's 44.1 kHz mix rate:

| | max \|error\| | offset | pre-roll floor | peak |
|---|---|---|---|---|
| L | 0.000 dB | −0.000 dB | −300 dBFS | −40.0 dBFS (= input) |
| R | 0.000 dB | −0.000 dB | | |

The path is bit-transparent, at unity gain. That also proves Equalizer APO is
**not** running on this endpoint: `config.txt` includes `1060C.txt`
(preamp −11 dB plus thirteen filters), which would be unmistakable here.

### L2.1b — default output (Realtek), informational

Same command, `--device Realtek`, 48 kHz, run twice:

| | 31 Hz | 125 Hz | 250 Hz | 500 Hz | 1 kHz | 4 kHz | 16 kHz |
|---|---|---|---|---|---|---|---|
| L | −92.8 | −73.5 | −72.3 | −70.2 | −69.0 | −61.7 | −60.0 |
| R | +2.65 | +2.19 | +5.67 | +5.20 | −3.25 | −1.77 | −0.60 |

Peak −30.3 dBFS from a −40.0 dBFS sweep. R repeats to 0.01 dB across both
runs, so this is deterministic OEM processing, not noise; `soundcard` also
reported loopback data discontinuities on this endpoint (none on the DC04U).
Two consequences: this endpoint cannot serve as a test target, and loopback
demonstrably taps the signal *after* the endpoint's APOs — which is what makes
the flat L2.1 result meaningful.

### Not run

L2.2–L2.4 and L3 (blocked on F3), L4 (needs admin), L5 (needs `sudo apt
install` in WSL), L6.

---

## Run 3 — 2026-11-11/12, test VMs: L1 and L5 in `eq-linux`

**Procedure:** [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) L1 and L5, run by
[`vm/linux/run_tests.py`](../../vm/linux/run_tests.py) in a disposable VirtualBox VM
restored from a clean snapshot every time ([`vm.md`](vm.md)).
**Commit:** `b76b15e` (results in `D:/VMs/results/linux-20261112-001431/`).
**Outcome:** the Linux daemon builds, passes every unit test and processes
audio correctly inside a live PipeWire graph: **12/12 scenarios pass, and
every measured response is within 0.05 dB of CurveGen's model**. That holds only **after three daemon
defects found here were fixed** (F8–F10), plus one test-rig artefact (F11).
The Windows VM (L2, L4) is scripted but was **not built**. It needs about
45 GB free on `D:`, and there were 15–25 GB.

### Environment

| Component | Version |
|---|---|
| Host | Windows 11 Home 26200, VirtualBox 7.2.8 running through Hyper-V (NEM) |
| Guest | Ubuntu 24.04.5 LTS, kernel 6.8.0-147, 1 vCPU, 4 GB |
| Toolchain | GCC 13.3.0, CMake 3.28.3, .NET SDK 8.0.134, Python 3.12.3 |
| Audio | PipeWire 1.0.5, WirePlumber 0.4.17, dummy driver, no audio hardware |

### L1 in the VM

| Step | Result |
|---|---|
| configure + build (Release) | ✅ 2 s + 25 s, **0 warnings** (after F8) |
| ctest | ✅ 8/8 in 4.1 s, including `ipc_server_tests` |
| CurveGen pytest | ✅ 188 passed, 2 warnings |
| GUI `dotnet build` | ✅ 0 warnings, 0 errors |
| `eq-daemon --no-audio` IPC | ✅ `get_state` answers; malformed `set_bands` rejected |
| daemon in a live PipeWire graph | ✅ 12/12 scenarios, 0 xruns, 0 rig retakes |

`ipc_server_tests` is POSIX-only and is not built on the Windows host, so the
VM is the only place it runs here.

### L5: the daemon in a live PipeWire graph

Two JACK clients wire `eq-test-play → eq-daemon → eq-test-rec`. Each scenario
sets the daemon over IPC, plays a 20 Hz–20 kHz log sweep and compares the
deconvolved response with `curvegen.response` for the same curve. The path is
digital end to end, so the bar is 0.05 dB from 20 Hz to 20 kHz.

| Scenario | | Max \|error\| / result |
|---|---|---|
| L5.3a node appears, 2 in + 2 out, links | ✅ | 48 kHz graph |
| L5.3b bypass | ✅ | bit-exact (max sample diff 0), latency 4096 samples (5120 in other runs: one quantum more or less, as the graph schedules) |
| L5.3c enabled, flat curve | ✅ | 9.6e-15 dB |
| L5.4a `set_bands`, 10-band curve | ✅ | 0.0203 dB |
| L5.4b `set_preamp` −6 dB | ✅ | 0.0226 dB |
| L5.4c `set_fir` 3-tap, then the IIR | ✅ | 0.0185 dB |
| L5.4d `clear_fir` | ✅ | 0.0203 dB |
| L5.4e L/R separation | ✅ | crosstalk −600 dBFS (digital silence) |
| L5.4f CurveGen `measure` → `send` → daemon | ✅ | 0.0130 dB vs the preset; room RMS deviation 3.29 → 0.63 dB |
| L5.4g live curve changes under a 1 kHz tone | ✅ | 28 changes, longest zero run 0, 0 xruns |
| L5.4h graph forced 48 → 44.1 kHz | ✅ | 0.0105 dB (0.915 dB before F9); vs the 48 kHz design 0.241 dB |
| daemon exits on SIGINT | ✅ | exit 0 |

L5.4f is the whole room-correction loop: a synthetic room (a +8 dB mode at
62 Hz, +5 dB at 125 Hz, −6 dB at 2 kHz, +3 dB at 8 kHz) is rendered to a WAV,
then `eq-curvegen measure` makes a preset and `eq-curvegen send` pushes it to
the daemon. The daemon delivers the preset to within the figure shown, and
the room's RMS deviation falls from 3.29 to 0.63 dB. What remains is mostly the
62 Hz mode, a Q 4 resonance that a Q 1 graphic band cannot cut that narrowly.
That is the case for parametric mode (Equalizer APO only,
[#4](https://github.com/tarka1939/Equalizer/issues/4)), not a
delivery error.

Stability: since the F10 fix, every daemon run has exited 0: 13 of 13,
with no new core files. Before the fix, about every second run exited −11.
Neither the final run nor the three full live runs just before it needed a
rig retake.

### Defects found and fixed

The PipeWire backend had never been compiled on any machine used for this
repo, because none had `libpipewire-0.3-dev`. The VM gave it its first
compile and its first real graph.

- **F8: it did not compile.** It failed on three things a read-through had
  missed. A `struct spa_pod` forward declaration inside `namespace eq` (a new
  type, so `OnParamChanged` matched nothing PipeWire declares).
  `pw_filter_events` designated initializers out of declaration order. And a
  non-const `spa_format_audio_raw_build()` argument in PipeWire 1.0. It now
  builds with 0 warnings.
- **F9: the curve stayed designed for 48 kHz.** A `pw_filter`'s DSP ports
  negotiate a format with no rate in it, so `param_changed` never reported
  one. The rate now comes from `position->clock.rate` in `OnProcess`, and the
  bands are redesigned on the control thread after the re-`Prepare()`. At
  44.1 kHz the error was 0.915 dB, which matches 48 kHz coefficients run at
  44.1 kHz to within 0.06 dB. After the fix it is 0.0105 dB, and `get_state`
  reports 44100.
- **F10: SIGSEGV at shutdown, about every second run.** The core dump showed
  the main thread executing unmapped code. `Close()`'s `pw_main_loop_quit()`
  runs SPA loop-plugin code, while the loop thread's teardown could reach
  `pw_deinit()` and unload that plugin. `Close()` and the single `TearDown()`
  path now share `m_lifecycleMutex`.
- **F11 (test rig, not the daemon): occasional false failures of up to 17 dB.**
  In the VM a graph cycle is now and then skipped without an xrun. When both
  JACK test clients skip it, nothing is lost. When only the recorder skips
  it, one 1024-sample block goes missing. Realigned by that block, the
  daemon's output matched the model to 1e-4. A 90-take probe found 6 shared
  skips (one mid-sweep, and that take passed), 2 recorder-only skips and 1
  failed take, which was the recorder-only skip mid-sweep. The rig now
  compares the two clients' skipped cycles and retakes when they differ, up
  to 3×. It reports `rig_retakes` and keeps a failed scenario's samples
  (`live/<id>-fail.npz`).

### Incident: the host disk filled

During the first full run, `D:` reached 88 KB free while the host pagefile
grew to 30.9 GB. VirtualBox paused the VM (`VERR_DISK_FULL`), which looked
like a hang. The scripts now refuse to start below a free-space floor (6 GB
for Linux, 10 GB per Windows run) and name the reason when a VM is paused.

### Not run

L2.2–L2.4, L3, L4 and L6. L4 has a VM now (`eq-win`), not yet built for lack
of disk space (L2 and L4 ran in it later: Run 4). L2.2 is unblocked on the host: Equalizer APO is attached to
the DC04U again.

---

## Run 4 — 2026-11-12 to 2026-11-27, test VM: L2.2–L2.4 and L4 in `eq-win`

**Procedure:** [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) L2.2–L2.4 and L4, run by
[`vm/windows/run_tests.py`](../../vm/windows/run_tests.py) in a disposable VirtualBox
VM restored from a clean snapshot every time ([`vm.md`](vm.md)).
**Commits:** L2: `bf20ada` (`D:/VMs/results/windows-20261127-154038/`). L4: `50be99b`
(`D:/VMs/results/windows-20261113-045157/`); no APO source has changed since.
**Outcome:** **every L2 and L4 check passes in the VM**, all at 0.000 dB
(L2.2, L2.3) or within 0.014 dB (L4), but only after five product defects
found here were fixed (F12, F15, F16, F17, F20). Two findings change what
earlier runs and documents claimed. The in-repo APO had never processed audio
anywhere (F15–F17). Every parametric or per-channel config CurveGen had ever
exported made Equalizer APO's output digital silence (F20). On the host, L2.2
and L4 were not run.

### Environment

| Component | Version |
|---|---|
| Host | as Run 3; `Equalizer.dll` built there, MSVC 14.51, Release x64 |
| Guest | Windows 11 Pro 26H2, build 26300.9457, unactivated, 2 vCPU, 4 GB |
| Audio | VirtualBox HDA on the null host driver: one active endpoint, stereo, 44.1 kHz, inbox driver and SFX/MFX APOs |
| Software | Equalizer APO 1.4.2, Python 3.12.10 |

Every figure below is the audio engine's own WASAPI loopback, taken after the
APOs: digital end to end, no transducer, no microphone. The bar is 0.25 dB
from 20 Hz to 20 kHz on both channels. The bypass baseline measured 0.000 dB
in every run counted here.

### L4: the in-repo `Equalizer.dll` in `audiodg.exe`, no Equalizer APO involved

Each registry layout is applied with `vm/windows/set_fx.ps1`, the audio engine
restarted, and the loopback compared with three expectations: unprocessed, the
compiled-in curve once, the curve twice.

| Layout | Registry | audiodg loads the DLL | Result | Max \|error\| |
|---|---|---|---|---|
| `sfx` | our CLSID in `{d04e05a6…},5` | yes | ✅ curve applied **once** | 0.014 dB |
| `csfx` | our CLSID in the composite list `,13` | **no** | flat, unprocessed | 0.000 dB from bypass |
| `sfx_mfx` | `,5` and `,6` (what `LOCAL_TEST_GUIDE.md` §2.3 used to say) | yes | curve applied **twice** | 0.023 dB from 2× |
| `sfx`, `DisableProtectedAudioDG` = 0 | `,5` | yes | ✅ once | 0.014 dB |
| `sfx`, `DisableProtectedAudioDG` = 1 | `,5` | yes | ✅ once | 0.014 dB |

These two runs are the first time the project's own APO has been measured
processing live audio. The earlier one, at `40cead1`
(`windows-20261112-201108`), agrees to the last digit, except that
`sfx_dpadg1` was cut short there by F19.

Three answers that were open:

- **Which key Windows 11 honours:** the legacy `,5`. Writing only the composite
  list `,13` does nothing on this endpoint (the DLL is not even loaded).
- **`u32MaxInstances = 1` is not enforced across slots.** Asked for the APO in
  both `,5` and `,6`, the engine created two and applied the curve twice: up to
  +12.3 dB instead of +6.1. `LOCAL_TEST_GUIDE.md` no longer sets both.
- **`DisableProtectedAudioDG` made no difference here**: the unsigned DLL loaded
  and processed with the value at 0 and at 1. That holds for this guest, where
  audiodg was not running protected either way. It does not show that the
  setting is unnecessary on a machine where audiodg is protected, so the old
  failures on the host stay unexplained by this.

Before the fixes: at `9a864f4` (F15 and F16 fixed, F17 not) audiodg loaded the
DLL and ran without it. `sfx` came back bit-exact unprocessed, and under
`sfx_mfx` every stream failed with `0x80040110`.

### L2: Equalizer APO applying CurveGen output

`eq-win` attaches Equalizer APO 1.4.2 through its own Device Selector (driven
by UI Automation, so the registry ends up as Equalizer APO writes it),
reboots, then points `config.txt` at each config in turn.

| Step | Config | Before F20 (`50be99b`) | At `bf20ada` |
|---|---|---|---|
| CurveGen pytest in the guest | — | 204 passed | ✅ 221 passed |
| L2.2 synthetic 10-band curve | `synthetic_config.txt` | ✅ 0.000 dB | ✅ 0.000 dB |
| L2.3 parametric | `param.txt` | ❌ silence, −300 dBFS | ✅ 0.000 dB |
| L2.3 per-channel, `--match-channels` | `perch.txt` | ❌ silence | ✅ 0.000 dB, L and R each to their own curve |
| L2.3 negative control: no trailing `Channel: all` | `leak.txt` | ❌ silence | ✅ 0.000 dB: the extra filter lands on R only, as modelled |
| L2.4 synthetic curve at full scale | `synthetic_config.txt`, `--amp 1.0` | ✅ 0.135 dB, peak −0.1 dBFS | ✅ 0.135 dB, peak −0.1 dBFS |

0.000 dB is not rounding luck: on this endpoint the loopback is bit-exact
apart from the filters, so the measured response *is* CurveGen's model of the
config, to three decimals.

L2.2 also answers the plan's F5 question: this Equalizer APO attaches
through the legacy `PKEY_FX_*` keys, and the engine honours them on a
Windows 11 26H2 endpoint. L4 says the same for the in-repo APO.

**F20, confirmed in the engine.** With Equalizer APO's trace switched on, a
probe measured the `param.txt` filters one at a time (results and configs in
`windows-20261127-154038/probe/`). Equalizer APO's own log reads
`Fc 124.426 Hz` as **124426 Hz** and `Fc 1991.888 Hz` as **1.99189e+06 Hz**.
Each config containing the first came out silent (−300 dBFS): a filter past
Nyquist, unstable at 44.1 kHz. The second alone was stable and audible in
the wrong place: +5.90 dB at 7388 Hz, its alias, and +0.42 dB at the
1992 Hz it was meant for. Written with two decimals, both filters land
where written (`124.43 Hz`, −7.87 dB at 124 Hz; `1991.89 Hz`, +5.90 dB at
1992 Hz). The fix is in `eqapo_export._format_hz` (`c6b0a8b`).

**L2.4 cannot fail on its peak criterion (F22).** The same probe played the
synthetic curve at full scale with its preamp removed: +4.84 dB of boost at
2 kHz, which an unlimited float path would show at about +4.8 dBFS. The
loopback peaked at −0.1 dBFS, the same as with the preamp and with a flat
config. Windows' output limiter holds it there, so a missing preamp shows
only as the limiter's gain reduction in the response. The plan now judges
L2.4 on the response bar alone. The 0.135 dB that remains with the preamp in
place is at 2 kHz, where the curve peaks, and the measurement sits *below*
the model there (−0.12 dB against +0.01 dB). That is the limiter trimming a
peak the auto-preamp leaves at +0.011 dB of net gain at 44.1 kHz: CurveGen
sizes the preamp for the WAV's 48 kHz and rounds it to two decimals.

### Defects found and fixed

Product:

- **F12:** `eq-curvegen` printed box-drawing characters and died under a
  cp1252 stdout, which is what the GUI's pipe gives it on Windows. Every curve
  the GUI asked for failed on such a machine (`9e314ea`).
- **F15:** `DllRegisterServer` wrote the APO's catalog entry to a key Windows
  neither creates nor reads, and wrote 5 of the 12 values an entry carries,
  while `regsvr32` reported success (`6ee6cc0`).
- **F16:** an endpoint's `FxProperties` key denies writes even to SYSTEM, so
  no documented way to point an endpoint at the APO worked.
  `vm/windows/set_fx.ps1` writes it under backup/restore privileges and saves
  every value first (`82ba4ee`).
- **F17:** audiodg creates every APO *aggregated*; ours refused aggregation
  (`CLASS_E_NOAGGREGATION`, pinned by a unit test as correct), so audiodg
  loaded the DLL and ran without it (`ce95c1a`).
- **F20:** three-decimal `Fc` values, misread by Equalizer APO as thousands
  (`c6b0a8b`).

Test rig and environment (none of them a product defect, all handled in the
scripts): F13 (WASAPI underruns and padding in `soundcard`), F14 (host-side
VM freezes under memory pressure), F18 (the host slept 4 h 55 min mid-run),
F19 (`python.exe` dying with `0xC000070A` mid-take; retaken), F21 (a guest
hung for good, leaving `VBoxHeadless` behind), F22 (the L2.4 criterion). In
this round also: `showvminfo` fails for a moment while a VM's session closes,
which ended one run (`9d668a5`). Equalizer APO's Device Selector once ignored
every click; the script now retries and logs what has the input (`adff175`).
The run scripts now refuse to start the VM on a host short of memory
(`bf20ada`). Six runs were lost: a guest hang and its leftover processes
(F21), the `showvminfo` failure, the ignored clicks, and two host restarts on
2026-11-27. Each run's folder has an `ABORTED.txt` saying why.

### Not run

- **L2.2 and L4 on the host** (L2 ran there later: Run 5). L2.2 would replace the user's Equalizer APO
  `config.txt` for the session. L4 registers an unsigned DLL into the
  machine's audio engine. Both wait for the user's go-ahead.
- **L3** (acoustic, needs the user at the speakers) and **L6** (GUI on the
  Windows desktop).
- The in-repo APO at sample rates other than 44.1 kHz, and on more than one
  endpoint: the VM has one.

---

## Run 5 — 2026-11-28, host: L2.1–L2.4 on the DC04U

**Procedure:** [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) L0, L2.1–L2.4 on the
real machine, with the user's go-ahead and no transducer on the DAC (nothing
plugged into the DC04U's jack; the Windows volume was left as it was).
**Commit:** `3644f0e`, configs generated by `vm/windows/make_rooms.py` and
`eq-curvegen` on the host (`D:/VMs/results/host-20261128-114334/`).
**Outcome:** **every L2 check passes on the host, with the same numbers as the
VM to three decimals.** L4 was not run: the agent's shell is not elevated,
and registering the DLL, writing `FxProperties` and restarting `audiosrv` all
need an administrator.

**L0.** The DC04U enumerated under a new GUID again,
`{9178ae2c-b58a-44f5-b12b-67e2d0374366}`, 44.1 kHz, with Equalizer APO on the
legacy keys (`{d04e05a6…},5` and `,7`) and in `Child APOs`;
`DisableProtectedAudioDG` = 1. The user's `config.txt` had every line
commented out. It was saved, replaced by `Include: live_test.txt` for the
session, and put back afterwards (SHA-256 identical; the session files were
removed).

| Step | Config | Result |
|---|---|---|
| L2.1 bypass, −40 dBFS | empty `live_test.txt` | ✅ 0.000 dB, pre-roll floor −300 dBFS |
| L2.2 synthetic 10-band curve | `synthetic_config.txt` | ✅ 0.000 dB (−13.82 dB at 125 Hz, as modelled) |
| L2.3 parametric | `param.txt` | ✅ 0.000 dB |
| L2.3 per-channel, `--match-channels` | `perch.txt` | ✅ 0.000 dB |
| L2.3 negative control, no trailing `Channel: all` | `leak.txt` | ✅ 0.000 dB: leaks as modelled |
| L2.4 synthetic curve at full scale | `synthetic_config.txt`, `--amp 1.0` | ✅ 0.135 dB, peak −0.1 dBFS (F22) |
| After restoring the user's `config.txt` | the original | ✅ 0.000 dB flat |

Every step took two clean takes that agreed to 0.000 dB. So on the user's
own machine Equalizer APO runs on the DC04U and applies every kind of config
CurveGen exports exactly, including the parametric and per-channel ones that
played as silence before F20. The L2.4 residual is the same 0.135 dB at 2 kHz
as in the VM, i.e. the engine limiter, not the endpoint.

The Windows volume does not affect the measurement: WASAPI loopback is taken
inside the engine, before the device, and the bypass take is bit-exact.

### Not run

- **L4 on the host** needs an elevated shell (UAC), so it waits for the user
  (it ran later the same day: Run 6).
  The VM says what to expect: the legacy `,5` key only, never `,5` and `,6`
  together. Equalizer APO must be detached from the DC04U, or its config left
  empty, or the two curves stack.
- **L3** and **L6**, as before.

---

## Run 6 — 2026-11-28, host: L4 on the DC04U

**Procedure:** [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) L4 layout A (legacy
`,5` only), run by the user, elevated, with
[`Equalizer/tests/live/host_l4.ps1`](../../Equalizer/tests/live/host_l4.ps1).
**Commit:** `6961152`; `Equalizer.dll` Release x64 rebuilt from `95bf953`
(SHA-256 `09898C84…3666FB`). Results:
`Equalizer/tests/live/results/host-l4-20261128-130052/` (git-ignored).
**Outcome:** **the project's own APO processes live audio on the user's
machine: the compiled-in curve, applied exactly once, within 0.014 dB.** It is
the first time `Equalizer.dll` has been seen working outside the VM, and it
matches the VM (Run 4) to the last digit.

| Step | Expectation | Result |
|---|---|---|
| 01 before | flat | ✅ 0.000 dB |
| 02 after `regsvr32` + `,5` = our CLSID + audiosrv restart | curve once | ✅ **0.014 dB** max, RMS 0.003 |
| | | `Equalizer.dll` loaded in `audiodg.exe`: yes |
| 03 same state | flat | ❌ 6.142 dB off, as it must be |
| 04 same state | curve twice | ❌ 6.143 dB off, as it must be |
| 05 after the undo | flat | ✅ 0.000 dB |

Environment: DC04U `{9178ae2c-b58a-44f5-b12b-67e2d0374366}`, 44.1 kHz;
`DisableProtectedAudioDG` = 1 (read, not changed); Equalizer APO's post-mix
APO stayed in `,7` with a `config.txt` whose lines are all commented out.

The undo worked: all 7 `FxProperties` values matched the backup, `regsvr32 /u`
removed both keys, the test folder was deleted, and the DC04U measured flat
again. Three things in the script's reporting were wrong, all fixed since:

- It tried to start again *every* service that had been running before the
  test and was stopped afterwards. That included Group Policy Client
  (`gpsvc`), which stops and starts on its own and which administrators may
  not start, so the run reported a spurious "RESTORE PROBLEM". The audio
  restart had not touched it, and it was running again minutes later. Now
  only services that depend on `audiosrv` are considered.
- That message lost the service's name (`$_` inside a `catch` is the error).
- `summary.txt` came out half ASCII, half UTF-16, because Windows PowerShell
  5.1's `Tee-Object -Append` writes UTF-16. It is written as ASCII now.

An earlier attempt the same day closed its window at once, having changed
nothing. Started elevated from PowerShell 7, Windows PowerShell 5.1 inherited
PowerShell 7's `PSModulePath`, loaded its `Microsoft.PowerShell.Utility`, and
had no `Get-FileHash`; the error came before the script's pause. The scripts
now reset `PSModulePath` under 5.1 and pause on any unexpected error.

---

## Run 7 — 2026-11-28, the widened engine: build tests and L5 in `eq-linux`

**What changed:** the project's own engine went from 10 peaking bands at one
Q to `DSP::FilterBank`, any list of up to 128 PK / LSC / HSC filters
(`ARCHITECTURE.md` §2.4). The daemon takes it as `set_filters`
(`ipc_protocol.md`), CurveGen writes it as a version-2 preset
(`layers --preset`, `autoeq --preset`) and `send` delivers it, the GUI's EQ tab
has **Apply to eq-daemon**, and the Windows APO runs `FilterBank` in place of
`Equalizer10Band`. **Commits:** `ac6fe2f` to `2016c61`.
**VM run:** `D:\VMs\results\linux-20261128-160201`.
**Outcome:** all green. The daemon applies a parametric list with shelves,
and a whole EQ project, to within 0.03 dB in a live PipeWire graph; the APO's
output did not change by one bit.

| Suite | Where | Result |
|---|---|---|
| `ctest` | `eq-linux` (GCC) | ✅ 9/9, `filter_bank_tests` included |
| `ctest` | host (MSVC) | ✅ 8/8 (no `ipc_server_tests` on Windows) |
| `EqualizerComExportsTests` | host | ✅ 74 checks, 0 failures |
| `EqualizerRegistryUtilTests` | host | ✅ 42 checks, 0 failures |
| CurveGen `pytest` | `eq-linux` | ✅ 304 passed |
| `GUI.Tests` | host | ✅ 51 passed, the real-CurveGen test included |
| L5 live graph | `eq-linux` | ✅ 14/14 scenarios, 0 xruns, 0 rig retakes |

The two new live scenarios, plus the ones the engine swap could have moved
(same bar as Run 3: 0.05 dB, 20 Hz–20 kHz):

| Scenario | | Max \|error\| |
|---|---|---|
| L5.4a `set_bands`, 10-band curve | ✅ | 0.0203 dB (unchanged from Run 3) |
| L5.4f CurveGen `measure` → `send` | ✅ | 0.0130 dB (unchanged) |
| L5.4h graph forced 48 → 44.1 kHz | ✅ | 0.0105 dB, now without the backend re-sending its bands |
| **L5.4i** `set_filters`: PK, LSC, HSC, Q 0.7–8, one filter off | ✅ | 0.0268 dB vs CurveGen's model; `get_state` reports `"curve": "filters"` |
| **L5.4j** EQ project → `layers --preset` → `send` | ✅ | 0.0135 dB vs the preset; 0.0185 dB vs the project's drawn total |

The APO swap is pinned rather than measured:
`ApoProcess_OutputIsBitExactWithTheTenBandEngineItReplaced` drives the real `LockForProcess()` → `APOProcess()`
path and compares sample by sample with the old engine, so Run 6's L4 result
still describes the DLL. It was not re-run on the DC04U.

The first VM attempt (`linux-20261128-155200`) failed `venv`, `gui_build` and
`pipewire_live` on a DNS outage inside the guest (pip and NuGet could not
resolve); its build and `ctest` had passed. The rerun above changed nothing.

### Not run

- The daemon on Windows (the WASAPI backend is still a stub).
- A filter list in the APO: it still applies only its compiled-in curve.
- An acoustic check of a parametric curve through the daemon; L5 is digital.

---

## Run 8 — 2026-11-28, target curves and the curve layer: L5 in `eq-linux`

**What changed:** the auto-EQ can aim at your own target / house curve
(`--target`, REW's `Hz dB` format) instead of flat, and an EQ project has a
fourth layer, a curve given as frequency / gain points. Equalizer APO gets
that curve as a `GraphicEQ` line, the daemon as a 4096-tap minimum-phase FIR
in the version-2 preset (`"fir"`), sent with `set_fir` after a sample-rate
check (`ARCHITECTURE.md` §6.3). **Commits:** `1a3048c` to `55ad955`; no C++
changed. **VM run:** `D:\VMs\results\linux-20261128-214628`.
**Outcome:** all green. The daemon delivers the curve layer within 0.0001 dB
of the taps and 0.21 dB of the drawn curve, and refuses a preset designed for
another rate without changing anything.

| Suite | Where | Result |
|---|---|---|
| `ctest` | `eq-linux` (GCC) | ✅ 9/9 |
| CurveGen `pytest` | `eq-linux` | ✅ 349 passed, the `send` cases over a Unix socket included |
| CurveGen `pytest` | host | ✅ 344 passed, 5 skipped (Unix-socket cases) |
| `GUI.Tests` | host | ✅ 59 passed, the real-CurveGen test included |
| `gui_build` | `eq-linux` | ✅ |
| L5 live graph | `eq-linux` | ✅ 15/15 scenarios |

| Scenario | | Result |
|---|---|---|
| **L5.4k** curve layer → `layers --preset` → `send` | ✅ | 4096 taps at 48 kHz, `get_state` `fir_length` 4096; max \|error\| 0.0001 dB vs the taps, 0.2096 dB vs the drawn curve (bar 0.3 dB); a 44.1 kHz preset refused, daemon unchanged |

The 0.21 dB is the FIR's design error (4096 taps cannot follow the drawn
curve's sharp corners exactly), not the engine; the taps themselves come
through bit-near.

Equalizer APO's side is checked against its source, not yet by measurement.
In Equalizer APO's `GainIterator::gainAt`, `GraphicEQ` interpolates linearly
in dB over log-frequency and holds the end values, which is what
`fir.curve_db` and `parse_eqapo` model. Its numbers are not subject to
`getFreq`'s three-decimal rule. Equalizer APO realises the line as a
16384-tap minimum-phase FIR of its own.

### Not run

- An L2 loopback of a `GraphicEQ` config in `eq-win` or on the DC04U.
- A graph rate change with a curve FIR installed: the backend replays the
  taps, so the curve would shift in frequency (documented, not tested).
- An acoustic check of the curve layer.

---

## Run 9 — 2026-11-28, every Equalizer APO filter type: build tests and L5 in `eq-linux`

**What changed:** the engine (`DSP::FilterBank`) runs all eight of Equalizer
APO's biquads (PK, LSC, HSC, LP, HP, BP, NO, AP) in double, and `set_filters`
takes all of them. An EQ project's user layer also takes corner shelves by
slope (`LS` / `HS`) and Butterworth LP / HP up to 48 dB/oct; `layers` expands
those into the biquads Equalizer APO itself would build. `parse_eqapo` reads
all of Equalizer APO's `Filter` syntax (`ARCHITECTURE.md` §2.4, §6.3).
**Commits:** `44d1c3d` to `56318d3`. **VM run:**
`D:\VMs\results\linux-20261128-221751`. This was the first GCC build of the
widened `FilterBank` and of the IPC tests for the eight types.
**Outcome:** all green. A ten-filter project of every type, which expands to
14 biquads, reaches the daemon within 0.00002 dB of the preset and 0.0003 dB
of what the EQ tab draws.

| Suite | Where | Result |
|---|---|---|
| `ctest` | `eq-linux` (GCC) | ✅ 9/9 |
| CurveGen `pytest` | `eq-linux` | ✅ 401 passed |
| CurveGen `pytest` | host | ✅ 396 passed, 5 skipped (Unix-socket cases) |
| `GUI.Tests` | host | ✅ 60 passed, the real-CurveGen test included |
| `ctest` | host (MSVC) | ✅ 8/8 |
| `gui_build` | `eq-linux` | ✅ |
| L5 live graph | `eq-linux` | ✅ 16/16 scenarios, 0 xruns |

| Scenario | | Result |
|---|---|---|
| **L5.4l** every filter type → `layers --preset` → `send` | ✅ | HP 24 dB/oct, LS 12 dB/oct, PK, NO, BP, AP, HS 6 dB/oct, LP 48 dB/oct, LSC, and one HSC that is switched off: 14 biquads, 13 of them active, and `get_state` lists 14. Max \|error\| 0.00002 dB against the preset and 0.0003 dB against the drawn curve, both channels |
| L5.4i, L5.4j, L5.4k | ✅ | Unchanged from Run 8 (≤ 0.00003 dB). L5.4k is again 0.2096 dB against the drawn curve, which is the FIR's design error |

### Not run

- An L2 loopback in `eq-win` of a config that uses the new types.
  Equalizer APO's side is checked against its source (`BiQuad.cpp`,
  `BiQuadFilterFactory`), not yet by measurement.
- The Windows APO with any of the new types: it still runs only its
  compiled-in 10-band curve.

---

## Run 10 — 2026-11-28, per-channel curves in the engine and daemon: build tests and L5 in `eq-linux`

**What changed:** a filter in `DSP::FilterBank` can be limited to some
channels (`FilterSpec::channelMask`, Equalizer APO's `Channel:` scoping), and
a filter list can carry up to 8 per-channel gains (Equalizer APO's `Preamp`
under `Channel:`), published and replaced with the filters. `set_filters`
takes them as `"channels"` per filter and `"channel_gains_db"`, and
`get_state` reports both. `eqapo --preset` writes a per-speaker correction
for the daemon and `send` passes it; the GUI's **Apply to eq-daemon** does
the same. `EqPipeline` no longer skips a list of only gainless filters
(LP / HP / BP / NO / AP) as passthrough (`ARCHITECTURE.md` §2.4, §6;
`ipc_protocol.md`).
**Commits:** `f8babc8` to `70a1957`. **VM run:**
`D:\VMs\results\linux-20261128-223617`. This was the first compile of the
new IPC test (`IpcServer_SetFiltersTakesChannelsAndChannelGains`, POSIX-only).
**Outcome:** all green. Each speaker gets its own correction in the live
daemon, within 0.00003 dB of the preset and 0.0021 dB of the Equalizer APO
config written with it.

| Suite | Where | Result |
|---|---|---|
| `ctest` | `eq-linux` (GCC) | ✅ 9/9 |
| CurveGen `pytest` | `eq-linux` | ✅ 417 passed |
| CurveGen `pytest` | host | ✅ 411 passed, 6 skipped (Unix-socket cases) |
| `GUI.Tests` | host | ✅ 61 passed, the real-CurveGen test included |
| `ctest` | host (MSVC) | ✅ 8/8 |
| `EqualizerComExportsTests` | host (MSVC) | ✅ 74 checks, 0 failures |
| `gui_build` | `eq-linux` | ✅ |
| L5 live graph | `eq-linux` | ✅ 18/18 scenarios, 0 xruns |

| Scenario | | Result |
|---|---|---|
| **L5.4m** `set_filters` per channel | ✅ | A PK 1 kHz +6 dB on L only, an LP 4 kHz on R only, an LSC 100 Hz +3 dB on both, and R trimmed −4 dB with `channel_gains_db`. Max \|error\| against each channel's own model: L 0.000001 dB, R 0.00003 dB. `get_state` reports the scoping as `[[0], [1], none]` and the gains as `[0, -4]` |
| **L5.4n** per-speaker correction → `eqapo --preset` → `send` | ✅ | Two synthetic rooms (L: a +9 dB mode at 70 Hz and 2 dB quieter; R: a −7 dB dip at 3 kHz), given R first. One filter on each speaker, L's on channel 0 and R's on channel 1. The `--match-channels` trims are `[0, −2.37]` dB and the shared preamp is −6.62 dB. Max \|error\|: 0.00003 dB against the preset; against the Equalizer APO config (`parse_eqapo`) 0.0021 dB on L and 0.0007 dB on R |
| L5.4a–l | ✅ | Unchanged from Run 9 |

### Not run

- An L2 loopback in `eq-win` of a per-channel config: Equalizer APO's
  `Channel:` scoping is checked as text (`test_eqapo_multichannel.py`) and
  modelled by `parse_eqapo`, not yet measured in Equalizer APO.
- Per-channel curves in an EQ project or in the FIR stage: both are still
  one curve for every channel.

---

## Run 11 — 2026-11-29, the in-repo APO's preset file: build tests, L4.5 in `eq-win`, L5 in `eq-linux`

**What changed:** the in-repo APO runs `DSP::EqPipeline` (FIR, then
`FilterBank`) and reads a version-1/2 preset from
`%ProgramData%\SystemEqualizer\apo_preset.json`: at `LockForProcess()`, and
again whenever the file changes while the stream is locked, through a
watcher thread that only uses the publish-safe setters. A bad file, or a FIR
designed for another rate than the stream's, is refused whole.
`DSP/PresetFile.{h,cpp}` is the parser, with no Windows headers
(`ARCHITECTURE.md` §3; `LIVE_TEST_PLAN.md` L4.5).
**Commits:** `ff94ef5` to `6f64e11`. **VM runs:**
`D:\VMs\results\windows-20261129-015950` and
`D:\VMs\results\linux-20261129-024002`.
**Outcome:** all green. A per-speaker parametric correction and a 4096-tap
curve-layer FIR, each copied in while audio played, came out of `audiodg`
within 0.006 dB and 0.014 dB of the Equalizer APO config written for the same
correction.

The first `eq-win` run (`windows-20261129-011842`) failed the FIR case: the
VM's endpoint mixes at 44.1 kHz, and the test FIR was designed at 48 kHz.
What played was the default curve, to 0.000 dB. The APO had refused the file,
as it should, and the engine had locked it again for the next stream, which
starts from the default. The step now designs the FIR at the endpoint's mix
rate and checks the refusal on purpose (`wrongrate`).

| Suite | Where | Result |
|---|---|---|
| `ctest` | `eq-linux` (GCC) | ✅ 10/10, `preset_file_tests` included, no warnings |
| CurveGen `pytest` | `eq-linux` | ✅ 436 passed |
| CurveGen `pytest` | host | ✅ 430 passed, 6 skipped (Unix-socket cases) |
| `ctest` | host (MSVC) | ✅ 9/9 |
| `EqualizerComExportsTests` | host (MSVC) | ✅ 222 checks, 0 failures (10 repeat runs clean) |
| `gui_build` | `eq-linux` | ✅ |
| L5 live graph | `eq-linux` | ✅ 18/18 scenarios, 0 xruns |
| `inrepo` suite | `eq-win` | ✅ every step PASS, `csfx` and `sfx_mfx` INFO as before |

| L4.5 case (sfx, 44.1 kHz) | | Max \|error\| against the Equalizer APO config |
|---|---|---|
| default: no file | ✅ | 0.000 dB (`inrepo_default.txt`) |
| perch: per-speaker parametric + channel gains (`eqapo --preset`), copied in while audio plays | ✅ | L 0.006 dB, R 0.001 dB (`perch.txt`) |
| fir: curve layer, 4096 taps at 44.1 kHz (`layers --preset`), likewise | ✅ | 0.014 dB both channels (`curve.txt`, a `GraphicEQ` line) |
| wrongrate: the same curve at 48 kHz, then audio restarted | ✅ | refused; the default curve, 0.000 dB |
| removed: file deleted | ✅ | the default curve, 0.000 dB |

### Not run

- L4.5 on the DC04U host: it needs the in-repo APO registered there (L4)
  first, which needs your approval, and the device is disconnected.
- The GUI's **Apply to Windows APO**, added after this run, is covered by
  `GUI.Tests` only (temp folders, 67 passed); it has not written a file a
  real APO then played.
- Equalizer APO's own `GraphicEQ:` interpolation is still modelled
  (`fir.curve_db`), not measured in Equalizer APO: the `fir` case compares
  our APO with that model.

---

## Run 12 — 2026-11-29, the partitioned FIR stage and the 65536-tap limit: build tests, L5 in `eq-linux`

**What changed:** `EqPipeline`'s FIR stage is `DSP::PartitionedConvolver`
(uniform partitions, was `OverlapAdd`), the FIR limit is 65536 taps in all
five places, the IPC line limit 4 MiB, and CurveGen designs 16384 taps
(`ARCHITECTURE.md` §2.3, §6.4 step 1). **Commits:** `73d7279` to
`b3b37d2` (VM snapshot `75e5399`). **VM run:**
`D:\VMs\results\linux-20261129-164053`.
**Outcome:** all green. The PipeWire backend ran the new FIR stage in a live
graph for the first time: the curve layer as a 16384-tap FIR (L5.4k), sent
with `layers --preset` + `send`, matched the project to 0.042 dB, and the
44.1 kHz preset was refused at 48 kHz as before.

| Suite | Where | Result |
|---|---|---|
| `ctest` | `eq-linux` (GCC) | ✅ 11/11, `partitioned_convolver_tests` included |
| CurveGen `pytest` | `eq-linux` | ✅ 437 passed |
| CurveGen `pytest` | host | ✅ 431 passed, 6 skipped (Unix-socket cases) |
| `ctest` | host (MSVC) | ✅ 10/10 |
| `EqualizerComExportsTests` | host (MSVC) | ✅ 236 checks, 0 failures (a 20000-tap FIR from `apo_preset.json` equals direct convolution to 1e-7) |
| `GUI.Tests` | host | ✅ 67 passed |
| `gui_build` | `eq-linux` | ✅ |
| L5 live graph | `eq-linux` | ✅ 18/18 scenarios, 0 xruns |

### Not run

- L4.5 with the longer FIR in `eq-win`: the in-repo APO's FIR stage changed
  too, and only the COM tests have run it.
- `autoeq --mode fir` (§6.4 step 2, committed after this run) has not met a
  live engine or a room: `pytest` (446 passed) and `GUI.Tests` (69 passed)
  only.

---

## Run 13 — 2026-11-29, Equalizer APO in `eq-win`: the GraphicEQ steps (L2.5)

**What ran:** the `eqapo` suite in the `eq-win` VM, source `2abf763` (working
tree). **VM run:** `D:\VMs\results\windows-20261129-214809`.
**Outcome:** 14 of 16 steps PASS. The first live Equalizer APO measurement of
a `GraphicEQ:` line matches `fir.curve_db`'s model to 0.025 dB. The steep
GraphicEQ step is informational and differs by 0.78 dB; the `autoeq_fir`
step produced no result.

| Step | Result |
|---|---|
| setup, inventory, baseline, `eqapo_attach`, reboot, `eqapo_check` | ✅ PASS |
| CurveGen `pytest` in the guest | ✅ 448 passed, 6 skipped |
| L2.1 synthetic, L2 parametric, per-channel, leak, full scale | ✅ PASS |
| L2.5 `graphiceq` | ✅ max error 0.025 dB, RMS 0.008 dB (L and R) |
| L2.5 `graphiceq_steep` (informational) | ℹ️ max error 0.776 dB, RMS 0.163 dB: on steep curves Equalizer APO's GraphicEQ is not exactly the log-f interpolation `fir.curve_db` models |
| L2.5 `autoeq_fir` (informational) | ⚠️ **no result**: VirtualBox guest control timed out (`VERR_TIMEOUT`) after 2445 s; the guest's state is unknown. Reported as INFO by the runner, but nothing was measured |

### Not run

- `autoeq_fir` needs a rerun; until then `autoeq --mode fir` has not met
  Equalizer APO.

---

## Run 14 — 2026-11-30, live: MAYA44 USB in an anechoic chamber, L1 and L3 with the curve applied digitally

**Setup:** anechoic chamber, one speaker on output 1 (L) of an ESI MAYA44 USB
(4 out, 4 in, 48 kHz), one measurement microphone on its Line input 1, no
microphone calibration file. Windows volume 100 %; every test signal peaked
at **-30 dBFS** (amplitude 0.0316), channel L only. Equalizer APO is installed
and its `config.txt` includes `live_test.txt`, which held
`# bypass: nothing applied` throughout: every "before" is the bare speaker.
Nothing on the host was changed. **Code:** branch `claude/maya44-fixes`
(`342172d`). **Files:** `Documents\SystemEqualizer\LiveTests\20261130-claude-maya44\`
(every report as JSON, every IR as WAV, the configs).

**How a correction was heard without installing it:** `livetest.py capture
--pre-eq CONFIG` runs an Equalizer APO config (Preamp and biquads, the
engine's own coefficients, in the time domain) on the test signal before it
plays, then scales it back to the set peak if it rose above it. The
artificial room of test 6 is applied the same way. This checks the curve
math against a real speaker and microphone, but not Equalizer APO itself;
that is L2.

### What this session fixed first (found by the first GUI runs that morning)

1. **4-channel interface would not open** (`Invalid device`, PaErrorCode
   -9996). The MAYA44's Line input opens a play-and-record stream only with
   all 4 of its channels; the tools always asked for 1. A fixed 2-channel
   output also failed once, and after a Windows speaker-setup change the
   reported 4 passed PortAudio's settings check and still failed to open.
   Now the tools open (and close, without starting) the duplex stream with
   the output's reported count then 2 and the input with 1, its count, then
   2, and use the first pair that opens; the mic is input 1 or
   `--in-channel N`. The GUI's channel menu follows what the output opens
   with (RL/RR only on 4) and has a *Microphone is on* picker.
2. **Auto-EQ preamp -56 dB** (a muted speaker): the solver stacked +12 dB
   bells into the speaker's roll-off at both ends. Now the correction stays
   inside the speaker's own passband and the total boost is capped
   (`ARCHITECTURE.md` §6).
3. **The sweep invented a roll-off above 17 kHz**: it stopped at exactly
   20 kHz with a 50 ms fade, which the deconvolution squares, so it read
   -59 dB at 20 kHz where MLS and noise read -2.6 dB. It now runs to
   0.95 x Nyquist with a short fade-out.

### Results

| # | Test | Verdict | Numbers |
|---|---|---|---|
| 1 | Device inventory | ✅ | MAYA44 out: 4 ch, opens with 4; Line in: 4 ch; 48 kHz both |
| 2 | L1 level check (sweep, L) | ✅ PASS | 4 out / 4 in opened; mic peak -36.2 dBFS on input 1 (inputs 2-4: -78 to -81 dBFS); noise floor -64.5 dBFS; SNR 20.9 dB |
| 3 | Methods: sweep, MLS, pink noise | ✅ agree | within 0.2 dB from 50 Hz to 20 kHz; at 20 kHz sweep -2.4, MLS -2.5, noise -2.6 dB (the old sweep: -59 dB). Below 40 Hz they disagree: the speaker plays almost nothing there (its range is about 45 Hz - 37 kHz) |
| 4 | L3.1 before, 3 sweep takes | ❌ FAIL (marginal) | spread above 100 Hz max **0.12 dB** (limit 0.1), mean 0.08 dB; SNR 19.5-22 dB |
| 5 | Auto-EQ from take 1 + prediction | ℹ️ | 9 filters, preamp **-5.37 dB**; RMS above 100 Hz 1.31 dB -> predicted 0.48 dB |
| 6 | L3.3 after, curve applied with `--pre-eq` | ✅ PASS | RMS 1.31 -> **0.49 dB** (predicted 0.48); worst band 0.89 dB; model error 0.11 dB (limit 1.2). Repeatability of the after-takes 0.103 dB (just over 0.1: the curve's -5.4 dB preamp costs SNR) |
| 7 | Artificial room, before | ℹ️ | room: +8 dB 63 Hz Q5, -9 dB 110 Hz Q4, +5 dB 180 Hz Q3, -4 dB 400 Hz Q2, +3 dB 1.8 kHz Q1.5, -5 dB 4.5 kHz Q3, -4 dB shelf 8 kHz (`08_room.txt`); measured RMS above 100 Hz **3.94 dB**, worst -6.3 dB at 16 kHz; signal rescaled -7.1 dB to keep the peak at -30 dBFS, so SNR 13-16 dB and spread 0.14 dB |
| 8 | Room: L3.2 graphic (10-band) | ✅ PASS | RMS 3.94 -> **1.09 dB** (predicted 1.06, limit 1.61); worst band 1.92 dB (limit 3.2); model error 0.10 dB |
| 9 | Room: auto-EQ (parametric) | ❌ FAIL L3.4 | RMS 3.94 -> **1.33 dB** (predicted 1.32), worse than graphic's 1.09; model error 0.52 dB (L3.3 ✅); better than graphic in every band but 16 kHz (-3.6 dB) |

The loop closes on real hardware in both cases: every after-measurement
landed on its prediction (0.49/0.48, 1.09/1.06, 1.33/1.32 dB). What fails is
noise at -30 dBFS (L3.1's 0.1 dB is meant for an input near -6 dBFS) and the
parametric solver on the room (below).

### Findings

- **F23 — the auto-EQ spent filters on a cancelling pair in the treble.** On
  the artificial room it used all 10 filters, two of them a +9.5 dB / -8.3 dB
  pair at 15.4 / 16.4 kHz, left the 16 kHz band at -3.6 dB and lost to the
  10-band graphic EQ (L3.4). The room's -4 dB treble shelf is what a shelf
  filter does in one; the solver fits peaking filters only. Open: let the
  auto-EQ fit LSC/HSC shelves (the engine has both) and look again at the
  passband fade near the top edge.
- **F24 — L3.1's 0.1 dB repeatability is not reachable at -30 dBFS with this
  microphone** (input peak -36 dBFS, SNR about 20 dB); the takes repeat to
  0.12 dB, 0.08 dB on average. Either the level or the criterion has to give;
  the level was held at -30 dBFS on purpose.

### Not run

- **L2 (Equalizer APO, digital loopback) on the MAYA44** and an after-
  measurement through Equalizer APO itself: both change `config.txt`, which
  waits for the user's approval. The `--pre-eq` results above check the curve
  math, not Equalizer APO's processing.
- R, RL, RR: one speaker was connected.
- `autoeq --mode fir`: its config has `GraphicEQ:` lines, which `--pre-eq`
  does not run.
- A microphone calibration file: none was used; the results include the
  microphone's own response.

---

## Run 15 — 2026-12-04, live: eq-daemon on Windows, L7.0-L7.4 (digital, living room laptop)

**Setup:** the laptop's own Realtek output (speakers on its headphone jack,
48 kHz, a 16-bit shared-mode mix, the user's sound enhancements turned off)
is the daemon's sink; VB-CABLE's **CABLE Input** (installed for this run,
signed driver) is its source and the Windows default output, so everything
the laptop plays goes through the daemon.
`eq-daemon --source "CABLE Input" --sink Realtek --latency-ms 40`, 48 kHz
stereo. Every check is the digital loopback of the Realtek output
(`loopback.py --device "CABLE Input" --record Realtek --daemon`), sweep at
-26 dBFS; the sweeps were audible on the speakers but the microphone was not
used. Nothing on the host was changed beyond installing VB-CABLE. **Code:**
branch `claude/l7-live`. **Files:**
`Documents\SystemEqualizer\LiveTests\20261204-125717-L7\` (each step's
report, the played sweep and every take's recording; `work\` holds the
presets).

### Results

| # | Test | Verdict | Numbers |
|---|---|---|---|
| 1 | L7.0 devices, start | ✅ PASS | `--list-devices` lists both; `running` true, 48 kHz, 2 ch, 1920 frames (40 ms) buffered; no underrun or overrun while idle |
| 2 | L7.1 transparency (bypassed), first run | ⚠️ RIG FAILURE | every take discarded for "~55 gaps of digital silence": the check's own false positive (F25) |
| 3 | L7.1 transparency, after the fix | ✅ PASS | L max \|error\| **0.050 dB**, R 0.037 dB, offset -0.004 dB; 8 takes to find two within 0.02 dB (F26) |
| 4 | L7.2 per-channel parametric curve (`perch_preset.json`: 5 filters, channel gains, preamp -5.86 dB), first runs | ⚠️ / ❌ | no two takes within 0.02 dB in 8 (F26); then measured flat: the daemon was still bypassed from L7.1, and `send` does not enable it |
| 5 | L7.2, enabled | ✅ PASS | L max \|error\| **0.083 dB**, R 0.097 dB, offsets -0.007 / -0.008 dB (limit 0.25 / ±0.05) |
| 6 | L7.3 curve-layer FIR, 16384 taps at 48 kHz | ✅ PASS | L max \|error\| **0.031 dB**, R 0.052 dB, offset -0.005 dB |
| 7 | L7.3 the same FIR designed at 44.1 kHz | ✅ refused | `send`: "designed for 44100 Hz; the daemon runs at 48000 Hz ... Nothing was sent", exit 1; a raw `set_fir` with `sample_rate` 44100: `ok: false`, and `get_state` still shows the 48 kHz FIR |
| 8 | L7.4 drift: 10 minutes of pink noise (peak -40 dBFS) into CABLE Input, EQ on with the 16384-tap FIR, `get_state` every 30 s | ✅ PASS | **0** underruns and **0** overruns in 600 s (the counters stayed at the 1 / 2 counted before the test began), `running` throughout, 1920 frames (40 ms) buffered at every sample |

The daemon's first real audio: bypassed it is transparent, and a
per-channel parametric curve and a 16384-tap FIR arrive within 0.1 dB of the
model. Since its start the daemon counted 1 underrun and 2 overruns, none
during a take (`--daemon` would have retaken it) and none in L7.4's ten
minutes: the two clocks (VB-CABLE's and the Realtek's) stay within the 40 ms
buffer.

### Findings

- **F25 — `loopback.take_defects` took a 16-bit silence for lost samples.**
  The check looks for runs of exact zeros between the first and last sample
  above 1e-5. The Realtek loopback records the silence around the sweep as
  +-1 LSB of 16 bits (3e-5), exactly zero in 92% of samples, so the pre- and
  post-roll counted as "the sweep" and their zero runs as gaps; inside the
  sweep there were only 11 runs of at most 26 samples, all at its near-silent
  ends. The extent is now everything within 40 dB of the take's peak
  (`LOUD_REL_DB`). Fixed; `test_loopback_takes.py` has an LSB floor test
  that fails on the old code.
- **F26 — two takes of a 16-bit loopback cannot agree to 0.02 dB.** The
  agreement bar (`AGREE_DB`) was set on the `eq-win` VM's float path, which
  is bit-exact. Here the takes differed by 0.02-0.07 dB (up to 0.13 dB under
  the curve's -13.7 dB cut), noise only: the mean level between 100 Hz and
  10 kHz agreed to 0.0003 dB. A take whose samples all lie on the 16-bit grid
  now needs to agree to 0.1 dB (`AGREE_16BIT_DB`), still 2.5 times under the
  0.25 dB pass mark. Fixed, with a test.
- `eq-curvegen send` sets a curve but leaves a bypassed daemon bypassed, as
  `set_filters` does. L7.2 in `LIVE_TEST_PLAN.md` now says to enable it.

### Not run

- L7.5 (the sink unplugged and back), L7.6 (the GUI flow with the
  built-in microphone).
- Anything acoustic: the microphone was not used in this run.

---

## Run 16 — 2026-12-10, live: the real room again (thesis chapter 7) and L7.5, on an iBasso DC04U

**Setup:** the iBasso DC04U (USB DAC, output "Głośniki (DC04U)", 48 kHz,
32-bit float loopback) drives the speakers; the laptop's own microphone
array ("Zestaw mikrofonów (Realtek(R) Audio)", channel 1, uncalibrated) at
the listening position, as in run 1; flat target. The engine is eq-daemon:
`--source "CABLE Input" --sink DC04U --latency-ms 40 --wait-for-devices`
(the worktree build of `2965f96`). Every take plays into CABLE Input, so
"before" is the daemon bypassed and "after" is the curve the daemon
applies. Equalizer APO sits on the DC04U too, but every line of its
`config.txt` is commented out (L7.1 measured 0.001 dB through it). Level
-20 dBFS peak (`--amp 0.1`, run 1's level for "before" and pass 1; the
amplifier turned up by hand for the final series), MLS
(order 16, 4 periods; the default since 2026-12-04) unless stated, 2 s of
silence before every take. **Code:** branch `claude/l7-recovery`
(`2965f96` daemon, `ed102e3` drift). **Files:**
`Documents\SystemEqualizer\LiveTests\20261210-L7-ibasso\` (L7.0-L7.5) and
`...\20261210-room4\` (the final room series; `20261210-room` to `-room3`
the ones before it, row 6: every take with its played and recorded
WAVs, the reports; `curves\` holds the configs, presets and projects).

### Results

| # | Test | Verdict | Numbers |
|---|---|---|---|
| 1 | L7.0-L7.3 on the DC04U (digital loopback) | ✅ PASS | bypass, the per-channel curve and the 16384-tap FIR each within **0.001 dB**; a 44.1 kHz FIR refused by `send` and by the daemon |
| 2 | L7.5 the DAC unplugged, first try (build `5d0719e`) | ❌ FAIL (F27) | after 682 s: `Render: 0x88890004`, then `Sink: no output device matches "DC04U"`; the audio loop ended, the process and its pipe lived on, `running` false until restarted by hand |
| 3 | L7.5 after the fix | ✅ PASS | started with the DAC absent: "waiting for it (checked every 1 s)"; plugged in, the stream opened (CABLE Input -> DC04U, 48 kHz, 2 ch, 40 ms) with the FIR curve sent meanwhile still applied |
| 4 | Sweep, MLS, pink noise compared, first try | ❌ FAIL (F28) | against the sweep above 100 Hz: MLS max **22.73 dB** (RMS 11.37), noise 13.34 dB (9.05) |
| 5 | The same after the fix | ✅ MLS, ⚠️ noise | MLS max **0.35 dB** (RMS 0.19); pink noise within 0.4 dB from 62 Hz to 4 kHz, but -2.3 dB at 8 kHz and -9.2 dB at 16 kHz (RMS 3.37); drift -68.6 / -64.0 ppm |
| 6 | The room, three series that did not count | ❌ | the first (`20261210-room`, the amplifier lower: mic peak -14 dBFS) was clean but was redone at a louder setting; in the next two takes disagreed by up to 2.7 and 8.5 dB above 100 Hz, and four takes clipped at **+17 dBFS** with the silence before them at +5 dBFS: Windows notifications (F30) |
| 7 | Repeatability, the final series (`20261210-room4`, Do Not Disturb on): 3 MLS takes, daemon bypassed | ✅ (0.27 dB against the tool's 0.1 dB bar) | spread above 100 Hz max **0.27 dB**, mean **0.10 dB**; mic peak -6.6 dBFS, SNR 20-32 dB; drift -72.1 / -68.6 / -68.4 ppm; two takes replayed after a loud event (F30's check) |
| 8 | Four auto-EQ modes and a second pass, each applied by the daemon and measured (2 takes each) | see below | the two takes after each curve agree within 0.2-0.4 dB above 100 Hz (FIR mode's noisier take 2, SNR 9 dB: 1.1 dB at 125 Hz) |

Every curve was made from take 1 of row 7 and judged with `livetest.py
compare` against it. Two scores: **bands**, as in run 1 and L3: RMS and
worst band of the 1/3-octave bands above 100 Hz (8 points, an octave
apart, 125 Hz - 16 kHz), relative to 1 kHz; "model error" is the largest
|after - predicted| among them. **Dense**, added in this run: the
1/6-octave response every 1/6 octave from 100 Hz to the top of the
passband the auto-EQ finds (16.1 kHz here), relative to its mean level
(see the findings on why).

| Curve | Filters | Bands: RMS after (predicted) | Bands: worst | Model error | Dense: RMS after (predicted) | Dense: worst |
|---|---|---|---|---|---|---|
| none (before) | -- | **4.39 dB** | 10.75 dB at 62 Hz; 7.55 dB at 8 kHz above 100 Hz | -- | **4.54 dB** | 10.58 dB |
| graphic, 10 bands Q 1 (`eqapo --mode graphic`, run 1's solver kind) | 10 | 2.36 dB (2.44) | 4.13 dB | 0.53 dB | 2.75 dB (2.89) | 8.30 dB |
| parametric (`autoeq`, the default) | 19 | 1.28 dB (1.27) | 2.51 dB | 0.48 dB | 1.81 dB (1.81) | 5.76 dB |
| fir (at most 4 bells + a 16384-tap FIR) | 4 + FIR | 1.80 dB (1.70) | 4.49 dB | 1.86 dB | **0.90 dB** (0.86) | **3.68 dB** |
| inverse (the FIR alone) | FIR | 3.20 dB (3.29) | 6.75 dB | 0.63 dB | 2.09 dB (2.19) | 8.55 dB |
| **parametric, pass 1 + pass 2** | 19 + 17 | **0.84 dB** (0.97) | **1.23 dB** | 0.63 dB | 1.47 dB (1.46) | 4.37 dB |

- Run 1 (same room and chain, old 10-band solver, sweep): 4.19 -> 1.61 ->
  0.90 dB, worst band 8.70 -> 3.16 -> 1.78 dB. On the same score this
  run's parametric auto-EQ gets 4.39 -> 1.28 -> 0.84 dB, worst band 2.51
  -> 1.23 dB.
- Every curve measured as predicted: the band model error is 0.5-0.6 dB
  but for FIR mode (1.86 dB at 125 Hz, in a dip deeper than
  the 12 dB of boost allowed), and
  the dense after/predicted pairs agree within 0.15 dB.
- The scores disagree on which curve is flattest. FIR mode is within about
  +-1 dB of 0 from 280 Hz to 13 kHz on the plot and best on the dense
  score, but its 125 / 250 Hz bands fall in dips deeper than 12 dB of
  boost and 16 kHz on the speaker's roll-off (-4.49 dB), so the band score ranks it
  third. Inverse is flat within about +-0.5 dB from 300 Hz to 12 kHz only
  outside the notches it leaves; the one at 1 kHz lowers the reference, so
  the 500 Hz and 2-8 kHz bands read 2.3-3.4 dB high and it scores 3.20 dB on the bands.
  (Corrected 2026-12-22 from the curves in the reports.) The parametric second pass (17 filters, 12 of them at Q 4-12) is
  best on the bands and second on the dense score.
- The curves' preamps (-2.5 to -12 dB) lower the level at the same
  -20 dBFS, so the takes after them had 9-25 dB SNR against 20-32 before.
- Plots, one per curve on the same axes: `20261210-room4\plots\`.
- The curves as Equalizer APO profiles: `Documents\SystemEqualizer\Profiles\20261210-room4\`.
- The daemon counted 1 more underrun during the series (2 in the session),
  before the first curve was applied; 0 overruns.

### Findings

- **F27 — an endpoint unplugged after the streams ran stopped the
  daemon's audio for good.** The reopen found no device matching
  `--sink`; `RunStreams` treated that as fatal, `Open()` returned, and the
  process stayed up with its pipe answering and no audio loop: silence until
  restarted by hand. `MatchDevice` now tells *missing* (nothing matches) from
  *ambiguous* (still fatal), and `Open()` waits out a missing device once
  the streams have run, or from the start with `--wait-for-devices`
  (logged once, checked every 1 s). The GUI's sign-in command passes it, as
  the DAC may be plugged in after sign-in. Its test also exposed an abort
  at shutdown (`Open()` and `Close()` both joined the control thread);
  `Open()` owns it now. Fixed in `2965f96`, with tests.
- **F28 — MLS and noise were smeared by the clock drift between the DAC
  and the microphone.** Two devices, two clocks: -70 ppm here. Circular
  correlation assumes each recorded MLS period is exactly 65535 samples;
  4.6 samples short, the IR is smeared over them, a low-pass: 16-23 dB low
  from 4 to 16 kHz and 20.6 dB spread between three takes. H1 noise loses
  the same way in its Welch segments. The sweep only shifts in frequency.
  `excitation.timing` fits a line through the lags of 32 PHAT-weighted
  8192-sample windows (the first searched within one MLS period, since a
  window matches every period) and `excitation.undrift` resamples the
  recording at the exact ratio with a windowed sinc (an FFT resample moves
  in steps of 1/length, about 2 ppm, and 0.35 ppm already costs H1 1.4 dB
  at 15 kHz). `capture.py` does both for MLS and noise and reports
  `drift_ppm`. Fixed in `ed102e3`, with tests at +255 and -180 ppm.
- **F29 — a dropped buffer in the measuring stream.** One take came back
  480 samples (10 ms, one buffer) short half way through; the drift fit
  read it as +1939 ppm and the IR was 5 dB wrong at 500 Hz. The daemon's
  counters did not move: the gap was in the measuring tool's own stream.
  A window more than 16 samples off the fitted line now makes the take
  broken (`jump_samples`), and `capture.measure_take` plays it again, up to
  3 times. Fixed in `ed102e3`, with a test on a faked device.

- **F30 — Windows notifications reached the measurement through the
  bridge.** The Windows default output is CABLE Input, the daemon's source,
  so every notification sound was mixed into the test signal and played by
  the speakers, at full scale against the test's -20 dBFS: four takes
  clipped at +17 dBFS (float input), with the silence before them at
  +5 dBFS. Muting the DAC's own sounds does not help; Do Not Disturb did.
  `capture.measure_take` now also replays a take that clips or whose
  silence is within 3 dB of its signal (`RETAKE_SNR_DB`), as it does a
  dropped buffer; it fired four times in the clean series. Fixed in
  `615c018`, with a test.
- **The band score misjudges curves that leave narrow notches alone.**
  It reads 8 points an octave apart relative to 1 kHz and includes the
  16 kHz roll-off every curve leaves alone, so a notch on one of the 8
  points (or at 1 kHz, which moves all of them) weighs an eighth of the
  score. `compare` now adds the dense score (`data.<label>.dense`) beside
  it; the band score stays the headline. In `615c018`, with tests.

### Not run

- L7.6 (the GUI flow with the microphone) and a real sign-in test of the
  autostart.
- Pink noise is still 2.3 / 9.2 dB low at 8 / 16 kHz against the sweep
  (little energy up there, and a drift estimate 4.6 ppm off the MLS take's
  next to it). Not the default method; not looked into further.
- No microphone calibration; the sweep was not repeated as the room method
  (the method comparison, rows 4-5, is from the first room series).

---

## Run 17 — 2026-12-14, live: own speaker in the anechoic chamber, the in-repo APO, checked with an NTi XL2 class 1 meter

**Setup:** anechoic chamber, one speaker (Silvercrest SLXL20 A1) on output L
of the ESI MAYA44 USB (4 ch, 48 kHz), the measurement microphone 1 m from the
speaker, on its Line input 1, no microphone
calibration file. Engine: the in-repo APO (`Equalizer.dll`) on the MAYA44.
The second instrument: NTi Audio XL2 (FW4.21 Type Approved); its
report headers name an M2230 microphone, user calibrated 2025-11-12, but the
model is not confirmed. The software used the same microphone in the same
place, and both analysed the same recorded excitations; per NTi's specifications
class 1 of IEC 61672, 1/3-octave filters class 1 of IEC 61260. **Files:**
`Documents\SystemEqualizer\LiveTests\20261214-112240\` (107 steps) and the
meter's own reports (21 SLM records, 8 FFT), not in the repo. The comparison
is `thesis/figures/przebieg17.py` -> `przebieg17.json`.

### Results

| # | Test | Verdict | Numbers |
|---|---|---|---|
| 1 | Before (MLS, -5 dBFS, step 08) | ❌ FAIL (borderline) | spread above 100 Hz 0.15 dB (limit 0.1), mean 0.06; SNR 43 dB |
| 2 | After, inverse mode, first three tries (steps 11-16) | ❌ FAIL | the response was the uncorrected one, model error over 8 dB: the curve was not reaching the speaker. The cause is not in the log |
| 3 | After, inverse, flat target (steps 17-18) | ✅ PASS | dense RMS 100 Hz-13.5 kHz 3.85 -> **1.74 dB** (predicted 1.69); model error 0.29 dB; spread 0.01 dB |
| 4 | After, inverse, Harman target (steps 20-21) | ✅ PASS | model error 0.28 dB; dense score against the Harman curve 4.24 -> **1.51 dB** (predicted 1.46; `thesis/figures/petle.py`) |
| 5 | XL2 against the software, no correction (step 91) | ✅ agree | 20 bands 125 Hz-10 kHz: MLS **0.26 dB** RMS, max -0.63 (6.3 kHz); pink 0.25, max +0.57 (8 kHz) |
| 6 | XL2 against the software, corrected (step 103 take 3) | ✅ agree | MLS **0.16 dB** RMS, max -0.34 (10 kHz); pink 0.18, max -0.44 (160 Hz) |
| 7 | Flatness by the XL2 | ℹ️ | 3.36 -> **0.13 dB** RMS (MLS), 3.31 -> 0.18 (pink); the software says 3.19 -> 0.10 |
| 8 | On minus off by the XL2 against the FIR | ✅ agree | 0.20 dB RMS (MLS), 0.21 (pink), max 0.56 at 6.3 kHz |

**How they were compared:** the same MLS and pink noise were played for both (the
meter's own audio recordings correlate with the software's played signals in
all 18 records). The meter gives A-weighted 1/3-octave levels, the software an
impulse response. Its power spectrum is multiplied by
the excitation's spectrum and the A curve and summed in the same bands; one constant
aligns each pair, so this checks the shape, not dB SPL.

### Limits

- Whether the correction was on in a meter record was read from its spectrum
  (the other state fits over 2.5 dB RMS worse): the logged switches do not
  explain every record, and the meter's clock runs about 1 h ahead.
- Of the three corrected software takes (step 103, pink noise) one had no
  signal and one clipped; one is used. It matches step 91 times the FIR to
  0.32 dB per band.
- Meter records are 3-14 s; the 3 s one is 0.39 dB RMS off, the rest 0.14-0.27.
- At 100 Hz and 16 kHz, on the speaker's slopes, the XL2 reads 0.8-1.3 dB lower.
- Three more records (014-016, octave bands or another level) were not used.
- The microphone is common to both, so its own response is not checked: an error
  in it would not show in the difference.
- The microphone's model is not confirmed. NTi's class 1 statement is for the XL2
  with its M2230.

---

## Appendix — capture tooling

Written for this run and **now part of the repo**, at
[`CurveGen/tools/`](../../CurveGen/tools) — `sweep.py` (sweep generation and Farina
deconvolution) and `capture.py` (play, record, write the IR). See
[`curvegen-tools.md`](curvegen-tools.md) for requirements, usage,
and the offline validation numbers.

It lived only in this appendix for a while. That is why it is committed now: the
Phase 3 result above is not reproducible without it, and a copy of the source
inline here would drift from the copy that actually runs.
