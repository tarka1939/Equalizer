# Live-environment test plan

*English · [Polski](../pl/LIVE_TEST_PLAN.md)*

How to verify System Equalizer **on a real machine's audio stack** — the
running Windows audio engine, real endpoints, real APOs — rather than in unit
tests. [`TEST_PLAN.md`](TEST_PLAN.md) proves the code builds and the math is
right; this plan proves the *installed system* does what that math says.

The machine this was written against is described in
[§1](#1-system-under-test). Results of executing it go in
[`TEST_RESULTS.md`](TEST_RESULTS.md) (Run 2 onward).

---

## 0. Strategy

**Digital before acoustic.** Every processing stage is first verified by a
**loopback** measurement: play a sweep to an endpoint, record that endpoint's
WASAPI loopback (the mix *after* its APOs), divide one spectrum by the other.
Over a digital path this is exact — the harness is transparent to 0.000 dB
(L2.1) — so a curve in the live engine can be held to **±0.25 dB**, including
its Preamp. Only once a stage is digitally proven does an acoustic measurement
(±1 dB at best, mic and room included) get to judge it. This splits "is the
right curve in the audio path?" from "does that curve fix the room?", which
Run 1 could not separate.

WASAPI loopback is **not** a hardware loopback or a "Stereo Mix" input, and
the device doesn't need one. The Windows audio engine offers it on every render
endpoint, USB DACs included: a client opens the *render* endpoint with
`AUDCLNT_STREAMFLAGS_LOOPBACK` and gets a copy of the samples the engine is
about to hand to the driver. That fixes what it can and cannot see. It sees
everything inside the engine, which is where Equalizer APO and this repo's APO
both run. It sees nothing past the driver: the device's own DSP, its DAC, the
analogue stage, the speakers, the room. Those belong to L3. That the tap sits
after the APOs is shown on this machine by L2.1b; L2.2 is the direct check for
Equalizer APO.

Tool: [`CurveGen/tools/loopback.py`](../../CurveGen/tools/loopback.py).

**Who runs what.** Each step is tagged:

- **[agent]** — no admin, no physical action; can run unattended.
- **[you]** — needs admin rights, a reboot, `sudo`, or hands on hardware.

**Rules that apply to every phase**

1. Back up before mutating anything machine-global, and know the restore
   command before running the change.
2. Digital tests need no transducer. **Unplug headphones/speakers from the DAC
   (or switch the amp off) for any step that plays above −26 dBFS.** A USB DAC
   stays enumerated with nothing plugged into its jack, and loopback is
   captured before the DAC.
3. Keep other audio off the endpoint under test; loopback records the whole
   mix. `loopback.py` flags a pre-roll above −90 dBFS.
4. Model at the device's real sample rate. A 48 kHz model of the in-repo APO's
   default curve differs from the same filters running at 44.1 kHz by up to
   **0.54 dB at 13 kHz** (0.21 dB for the Phase 2 synthetic curve) — more than
   the pass threshold. `loopback.py` reads the endpoint's mix rate and models
   at that rate.

---

## 1. System under test

Snapshot taken 2026-10-13 by L0. Re-run L0 at the start of every session —
endpoint GUIDs, device indices and mix rates all changed between Run 1 and
this snapshot without anything in the repo changing.

| Endpoint | GUID | Mix rate | APO chain | Role |
|---|---|---|---|---|
| Głośniki (DC04U) — iBasso USB DAC | `{4c1a4f76-…-5c3bf75337a3}` | **44.1 kHz** | none | **Device under test** |
| Głośniki (Realtek(R) Audio) — default output | `{60fc3e98-…-c15c4bf559e1}` | 48 kHz | composite: Nahimic SFX; Nahimic + `{0EAC8EA6…}` MFX; Nahimic + Realtek EFX | Excluded — see F6 |
| Zestaw mikrofonów (Realtek) | `{fb972bb4-…}` | 48 kHz | Realtek capture chain | Measurement mic (L3) |

The APO column was corrected on 2026-11-11. The first version read
`{d3993a3f…},5/6/7`, which hold *processing modes* (`{C18E2F7E…}` is
`AUDIO_SIGNALPROCESSINGMODE_DEFAULT`), not APOs, so it showed a "Windows
default" APO on the DC04U that was never there.

**Re-read 2026-11-11 (read-only), before the VM runs.** The DC04U enumerated
under a new GUID again, `{e65277d7-80ae-4c58-9cf9-143fa4f98ca6}`, and now
carries Equalizer APO: `{d04e05a6…},5` = EqualizerAPO Pre-Mix, `,7` =
EqualizerAPO Post-Mix. It is in `EqualizerAPO\Child APOs`, and
`DisableProtectedAudioDG` = 1. So F3's *attachment* half looks resolved on
the host. `config.txt`'s `# Device:` comment still names two other endpoints
(Equalizer APO itself does not read it). L2.2 on the host has not been
re-run, so it is not yet shown that the APO runs there.

**Re-read 2026-11-28 (Run 5).** New GUID again,
`{9178ae2c-b58a-44f5-b12b-67e2d0374366}`, 44.1 kHz, Equalizer APO on `,5`/`,7`,
`DisableProtectedAudioDG` = 1. L2.2–L2.4 then passed on it at 0.000 dB, so
Equalizer APO does run there.

| Component | State |
|---|---|
| Equalizer APO | 1.4.2 installed. Attached **only** to `{ef214aba}` (Realtek headphones, *unplugged*). **Not on any active endpoint** — see F3. |
| In-repo APO (`{8E259F55…}`) | Not registered; old placeholder CLSID not registered either. Clean. |
| WSL | Ubuntu 24.04, PipeWire 1.0.5 runtime. No compiler, cmake, pkg-config or `libpipewire-0.3-dev`. `sudo` needs a password. **Not used:** L5 runs in the disposable `eq-linux` VM instead (`vm.md`). |
| Python | 3.14 (`py -3.14`); `python` on `PATH` is the Store stub. |

---

## 2. Phases

| Phase | Proves | Runs as | Status (2026-11-27) |
|---|---|---|---|
| L0 | Inventory: what is actually installed and active | agent | ✅ done |
| L1 | Offline gate — `TEST_PLAN.md` phases 0–2 | agent | ✅ pass |
| L2.1 | Loopback harness is transparent on the DUT | agent | ✅ pass, 0.000 dB |
| L2.1b | Characterise the default (Realtek) output | agent | ✅ done — F6 |
| L2.2 | Equalizer APO applies a CurveGen curve exactly | you → agent | ✅ pass in the `eq-win` VM, 0.000 dB (`TEST_RESULTS.md` Run 4); ✅ pass on the host DC04U, 0.000 dB (Run 5) |
| L2.3 | Parametric and per-channel configs, in the live engine | agent | ✅ pass in `eq-win`, 0.000 dB each — after fixing F20 (silence before); same on the host (Run 5) |
| L2.4 | Auto-preamp prevents clipping in the live engine | agent + you | ✅ pass in `eq-win`, 0.135 dB at full scale — peak criterion replaced (F22); host 0.135 dB too (Run 5) |
| L2.5 | `GraphicEQ:` (curve layer, auto-EQ as FIR) in the live engine | agent, in the `eq-win` VM | ⏳ steps in the `eqapo` suite, not yet run |
| L3 | Acoustic loop with the current solvers | you + agent | ⛔ after L2.2 (F1, F2, F4 fixed) |
| L4 | **In-repo `Equalizer.dll` processes live audio** | agent, in the `eq-win` VM | ✅ pass in `eq-win` with the legacy `,5` key, 0.014 dB — after fixing F15–F17 (Run 4); composite key alone not loaded; ✅ **pass on the host DC04U, 0.014 dB** (Run 6) |
| L5 | Linux daemon: first compile, then a live PipeWire graph | agent, in the `eq-linux` VM | ✅ pass — after fixing F8–F10 (`TEST_RESULTS.md` Run 3) |
| L6 | GUI smoke on Windows | agent | ⏳ |
| L7 | **eq-daemon on Windows** (WASAPI): transparency, a curve, a FIR, drift, recovery, the GUI flow | you (routing) → agent | ✅ L7.0-L7.4 passed on the laptop's Realtek output via VB-CABLE: within 0.1 dB, no glitch in 10 minutes (`TEST_RESULTS.md`, run 15); ✅ L7.0-L7.3 again and L7.5 on an iBasso DC04U, after a fix (F27, run 16); ⏳ L7.6 |

---

### L0 — Inventory [agent]

Read-only. Answers: which endpoints are active, at what rate, with which APOs,
and where Equalizer APO is attached.

```powershell
$fx5 = "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},13"  # PKEY_CompositeFX_StreamEffectClsid (REG_MULTI_SZ)
$sfx = "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5"   # PKEY_FX_StreamEffectClsid (legacy)
# Not {d3993a3f…},5/6/7: those list processing modes, not APOs.
$fn  = "{a45c254e-df1c-4efd-8020-67d146a850e0},2"; $if = "{b3f8fa53-0004-438e-9003-51a46e139bfc},6"
$eq  = (Get-ChildItem "HKLM:\SOFTWARE\EqualizerAPO\Child APOs" -ErrorAction SilentlyContinue).PSChildName
Get-ChildItem "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render" | ForEach-Object {
  $p = Get-ItemProperty "$($_.PSPath)\Properties"; $f = Get-ItemProperty "$($_.PSPath)\FxProperties" -ErrorAction SilentlyContinue
  [PSCustomObject]@{ Guid=$_.PSChildName; State=(Get-ItemProperty $_.PSPath).DeviceState; Name="$($p.$fn) / $($p.$if)"
                     EqAPO=($eq -contains $_.PSChildName); CompositeSFX=($f.$fx5 -join '|'); LegacySFX=$f.$sfx }
} | Where-Object State -eq 1 | Format-Table -AutoSize
```

Then the rates, from the tool that will use them:

```cmd
cd CurveGen\tools
..\..\.venv\Scripts\python.exe loopback.py --list
```

**Record:** the DUT's GUID and mix rate, and whether Equalizer APO is attached
to it. An `EqAPO=True` row proves only that it was *installed* there — L2.2 is
what proves it *runs*.

### L1 — Offline gate [agent]

`TEST_PLAN.md` phases 0–2, unchanged. Nothing below is worth running if this
is red. Current expected numbers: ctest **7/7**, four DLL configurations,
**28** + **42** Windows checks, pytest **188 passed, 2 warnings**, GUI 0/0,
`eq-daemon --no-audio` answers on its pipe (`build.ps1 -Test` runs that), Phase 2 synthetic curve
**−9.01 dB @ 125 Hz / +4.84 dB @ 2 kHz / preamp −4.07 dB**.

Requires `pip install soundcard sounddevice` in the venv for everything below.

### L2 — Digital loopback verification of the live engine

> **GUI route.** **Measure & Test** tab: **Start test session (bypass)**, then
> the loopback row: **L2.1 bypass**, **L2.2 10-band**, **L2.3 parametric** /
> **per-channel** / **negative control**, **L2.4 full scale**. The GUI:
>
> - writes the configs with `livetest.py l2configs`;
> - does the session copy-and-include below;
> - writes each config to `live_test.txt` and waits 3 s;
> - runs `loopback.py --expect` at that test's fixed level (−40, −26 and
>   0 dBFS, the last after a "disconnect the speaker" confirmation);
> - draws its JSON report.
>
> Pass marks are the ones below. Operator steps: [`GUI_LIVE_TESTS.md`](GUI_LIVE_TESTS.md).

#### L2.1 Harness transparency [agent]

```cmd
..\..\.venv\Scripts\python.exe loopback.py --device DC04U --amp 0.01
```

**Pass:** both channels flat within 0.25 dB, offset ≈ 0, pre-roll floor below
−90 dBFS. A flat result on an endpoint that *should* be processed means the
APO is not running — which is itself the finding (see F3).

#### L2.1b Default output characterisation [agent, informational]

Same command with `--device Realtek`. Not a pass/fail test; it records what
the OEM chain does to everything played through the default device, and shows
loopback taps the signal *after* the endpoint's APOs (a non-flat result is
impossible otherwise).

#### L2.2 Equalizer APO applies a CurveGen curve exactly

Precondition **[you]**: attach Equalizer APO to the DUT — run
`C:\Program Files\EqualizerAPO\Configurator.exe` as administrator, tick
**Głośniki (DC04U)** on the Playback devices tab, OK, **reboot**. Re-run L0:
the DC04U row should show `EqAPO=True`.

> Your current `config.txt` includes `1060C.txt` (a headphone EQ) for every
> device. Once Equalizer APO is on the DC04U, that EQ applies there — which is
> probably what you want day to day, and is not what a test expects. The test
> session swaps `config.txt` out and restores it afterwards.

Session setup **[agent, with your go-ahead]** — the config folder is
user-writable, no admin needed:

```cmd
set EQ=C:\Program Files\EqualizerAPO\config
copy "%EQ%\config.txt" "%EQ%\config.txt.pre-live-test"
(echo # LIVE TEST SESSION -- original saved as config.txt.pre-live-test& echo Include: live_test.txt)> "%EQ%\config.txt"
```

Each test then writes the config under test to `%EQ%\live_test.txt` (Equalizer
APO reloads on save) and measures it. First, the Phase 2 synthetic curve:

```cmd
copy synthetic_config.txt "%EQ%\live_test.txt"
..\..\.venv\Scripts\python.exe loopback.py --device DC04U --expect synthetic_config.txt
```

**Pass:** max |error| ≤ 0.25 dB on both channels, offset within ±0.05 dB (the
Preamp line is part of the expectation, so a wrong preamp shows up as offset).

**Restore when the session ends:**

```cmd
copy /y "%EQ%\config.txt.pre-live-test" "%EQ%\config.txt"
```

**This step also tests a hypothesis about the old APO failures (F5).** This
version of Equalizer APO attaches through the *legacy* `PKEY_FX_*` keys even
on endpoints that also carry Windows 11 `PKEY_CompositeFX_*` keys. If L2.2
passes, legacy keys are honoured on the DC04U, and the composite keys were not
what blocked the in-repo APO.

#### L2.3 Parametric and per-channel configs in the live engine [agent]

These are CurveGen outputs Equalizer APO applies (the daemon now takes both
too, as a filter list: parametric in L5.4i/j, per-channel in L5.4m/n), and
until now they are verified only as *text*. Generate them from two synthetic rooms:

```python
# make_room_pair.py -- two different, known rooms for L and R
import numpy as np, scipy.signal as sg, scipy.io.wavfile as wav
from curvegen.response import _peaking_biquad_coeffs
SR, N = 48000, 16384
for name, room in [("room_L", [(125, 1.0, 8.0), (2000, 1.0, -6.0)]),
                   ("room_R", [(80, 3.0, 6.0), (5000, 2.0, 4.0)])]:
    ir = np.zeros(N); ir[0] = 1.0
    for fc, q, g in room:
        b0, b1, b2, a1, a2 = _peaking_biquad_coeffs(fc, q, g, SR)
        ir = sg.lfilter([b0, b1, b2], [1, a1, a2], ir)
    ir = np.concatenate([np.zeros(120), ir])[:N]
    wav.write(f"{name}.wav", SR, (ir / np.max(np.abs(ir))).astype(np.float32))
```

```cmd
eq-curvegen eqapo --input room_L.wav --ir --mode parametric --output param.txt
eq-curvegen eqapo --channel-input L=room_L.wav --channel-input R=room_R.wav --ir --mode parametric --match-channels --output perch.txt
```

Measure each with `--expect`, after copying it to `live_test.txt`.

**Pass:** each ≤ 0.25 dB. For `perch.txt`, L and R must *differ* by the
designed amounts — `loopback.py` models each channel separately, so applying
both curves to both channels, or swapping them, fails by several dB (verified
offline: a swapped expectation fails by 9.2 dB).

**Negative control — the ordering gotcha, live.** `CLAUDE.md` says a file
without a trailing `Channel: all` leaks its channel selection into whatever
follows. Prove it in the engine rather than in text: take `perch.txt`, delete
the final `Channel: all` line and append
`Filter: ON PK Fc 1000 Hz Gain 6 dB Q 1`. `loopback.py` models the leak (the
extra filter lands on R only). **Pass** = it matches — i.e. the engine really
does leak, so the trailing reset really is load-bearing.

#### L2.4 Auto-preamp prevents clipping [you: disconnect transducers]

Drive the synthetic curve at full scale and check nothing leaves the engine
above 0 dBFS:

```cmd
..\..\.venv\Scripts\python.exe loopback.py --device DC04U --expect synthetic_config.txt --amp 1.0
```

**Pass:** response still ≤ 0.25 dB. The peak criterion this section used to
give (`loopback peak` ≤ 0.0 dBFS, on the theory that a float engine shows a
missing preamp as a peak above 0) **cannot fail** on Windows 11 (F22): the
engine's output limiter holds the loopback at −0.1 dBFS even with the preamp
removed and +4.84 dB of boost. A missing preamp shows instead as the limiter
reshaping the response, so the response bar is the test; the peak is
recorded, not judged.

#### L2.5 `GraphicEQ:` in the live engine [agent, `eq-win`]

The curve layer, and the precise part of `autoeq --mode fir`, reach
Equalizer APO as `GraphicEQ:` lines. `loopback.parse_eqapo` models them by
`fir.curve_db` (dB linear in log-f, ends held, several lines summed), read
from Equalizer APO's source but never measured. Three steps in the `eq-win`
VM's `eqapo` suite (`vm/windows/run_tests.py`):

- `graphiceq` — a gentle curve layer (`import` then `layers`). **Pass:**
  ≤ 0.25 dB, like L2.2.
- `graphiceq_steep` — octave-apart 12 dB swings in the bass, a 16 dB step
  across a fifth, a −10 dB shelf: where the interpolation decides the
  answer. Informational until it has been seen to hold.
- `autoeq_fir` — `autoeq --mode fir --fir-max-hz 500` on `room_modes.wav`
  (a broad hump and dip plus three modes, Q 6–10, 65536 samples;
  `make_rooms.py`), then a small curve layer, so the config has wide bells
  and two `GraphicEQ:` lines, one of 223 points. Informational at first.
  If it misses, the likely cause is Equalizer APO's own FIR length for a
  `GraphicEQ:` line, too short for a mode a few Hz wide; compare the error
  against frequency before changing the model.

### L3 — Acoustic loop on the live system [you + agent]

`TEST_PLAN.md` Phase 3, re-run with the solvers that landed after Run 1
(cascade, parametric, per-channel) — **none of which has run on hardware.**

Preconditions: L2.2 green, so the curve in the audio path is known to be
exactly the one generated. Capture with
`capture.py --out-dev DC04U --in-dev "Zestaw mikrofonów"` (F1, F2, F4 are
fixed, so this is the first acoustic run without a stale device index, a
resampled path, or the low-frequency window error).

| Step | Pass criterion |
|---|---|
| L3.1 Repeatability, 3 takes | spread ≤ 0.1 dB above 100 Hz (Run 1: 0.09) |
| L3.2 Cascade graphic, **one** pass | RMS deviation above 100 Hz below **1.61 dB** — what the pointwise solver needed one pass to reach in Run 1; worst band ≤ 3.2 dB |
| L3.3 Model check | `before + cascade` vs measured, ≤ 1.2 dB max above 100 Hz (Run 1: 1.19) |
| L3.4 Parametric, one pass | RMS ≤ L3.2's result |
| L3.5 Per-channel | each speaker re-measured alone; each flatter than its own "before" |

**GUI route.** Use the **Measure & Test** tab:

- **Measure BEFORE (bypass)** with *L then R* and 3 takes gives L3.1
  (`livetest.py capture`).
- **Generate curve + predicted response** generates the curve and its
  prediction. It uses auto-EQ (parametric) by default, or graphic.
- **Apply curve** applies it.
- **Measure AFTER + compare (L3.2-L3.5)** re-measures and runs `livetest.py
  compare` with the criteria above.

L3.4 is judged against the RMS of the last *graphic* compare, so run the
graphic pass first. The **EQ** tab's layered config (auto-EQ + ISO graphic +
user filters) can be applied in place of a generated curve, and is then
compared as parametric. The level starts at −30 dBFS peak and is capped at
−6 dBFS. Mic calibration, method (sweep / MLS / noise) and smoothing are set
in the same tab.

The mic is the Realtek array, uncalibrated and behind an OEM capture chain.
Same caveat as Run 1: the result corrects mic + speaker + room and is not a
listening preset. The repeatability gate catches time-varying capture
processing (AGC, noise suppression); it cannot catch static colouration, which
just becomes part of "the mic".

### L4 — In-repo APO in the live audio engine [you (admin) → agent]

The project's own APO has never been seen processing live audio. Earlier
attempts targeted the Realtek endpoint, whose OEM chain is locked
([`REPORT_APO_INSTALL_ATTEMPTS.md`](REPORT_APO_INSTALL_ATTEMPTS.md)). This
phase targets the **DC04U**: a USB Audio Class device on Microsoft's generic
driver, with no OEM APOs — the most permissive endpoint on the machine.

Preconditions: L1 green, especially
`ApoProcess_AppliesTheCurveConfiguredByLockForProcess`. Equalizer APO **not**
attached to the DC04U, or attached with an empty `config.txt` — otherwise its
curve and ours stack.

Procedure **[you]**, elevated: [`LOCAL_TEST_GUIDE.md`](LOCAL_TEST_GUIDE.md) §0
(backups) → §1 (copy `Equalizer\x64\Release\Equalizer.dll` to `C:\driver`,
`regsvr32`) → §2 with endpoint `{4c1a4f76-4d6a-4bf9-8a73-5c3bf75337a3}` →
`net stop audiosrv` / `net start audiosrv`.

Run it as an A/B experiment on the registry key, since which one Windows 11
honours is exactly what is unknown (F5):

- **A** — legacy `PKEY_FX_StreamEffectClsid` (`{d04e05a6…},5`) = our CLSID,
  *and nothing in `,6`*. The guide (§2.3) sets `,6`
  (`PKEY_FX_ModeEffectClsid`) to the same CLSID too, which asks the engine
  for two instances of an APO that declares `u32MaxInstances = 1`, and would
  apply the curve twice if it got them. Measure that layout separately, as
  its own variant, not as the default.
- **B** — only if A measures flat: put our CLSID first in the composite list
  `PKEY_CompositeFX_StreamEffectClsid`, `{d04e05a6…},13` (a `REG_MULTI_SZ`).
  *Not* `{d3993a3f…},5`: that is `PKEY_SFX_ProcessingModes_Supported_For_Streaming`,
  and the `{C18E2F7E-933D-4965-B7D1-1EEF228D2AF3}` it holds is
  `AUDIO_SIGNALPROCESSINGMODE_DEFAULT`, a processing mode, not an APO. An
  earlier version of this plan had B write our CLSID there.

**On the host**, `Equalizer/tests/live/host_l4.ps1` runs layout A on the DC04U
end to end: read-only pre-flight checks (`-DryRun` stops there), a typed
confirmation, then the measurement, and `host_l4_restore.ps1` undoes every
change and verifies it. Both files say what each step does.

All three layouts are scripted in `vm/windows/set_fx.ps1` (`sfx`, `csfx`,
`sfx_mfx`) and run in the Windows test VM (`vm.md`), each measured
against bypass, the curve once and the curve twice.

Verification **[agent]** — save the APO's compiled-in curve
(`Equalizer/BandEqualizer.cpp`, Q 1, no preamp) as `inrepo_default.txt`:

```
Preamp: 0 dB
Filter 1: ON PK Fc 31.25 Hz Gain 5 dB Q 1
Filter 2: ON PK Fc 62.5 Hz Gain 3 dB Q 1
Filter 3: ON PK Fc 125 Hz Gain 2 dB Q 1
Filter 4: ON PK Fc 4000 Hz Gain 2 dB Q 1
Filter 5: ON PK Fc 8000 Hz Gain 3 dB Q 1
Filter 6: ON PK Fc 16000 Hz Gain 5 dB Q 1
```

```cmd
..\..\.venv\Scripts\python.exe loopback.py --device DC04U --expect inrepo_default.txt
```

**Pass:** ≤ 0.25 dB on both channels. This replaces the old criterion
("bass and treble should lift noticeably") with an exact one, and is the
first end-to-end proof that `Equalizer.dll` runs in `audiodg.exe`.

| Loopback result | Meaning | Next |
|---|---|---|
| Matches `inrepo_default.txt` | Loaded and correct | Record which key (A/B) worked |
| Flat 0.000 dB | Not loaded | Try B; rebuild with `EQUALIZER_ENABLE_FILE_LOG` to see whether COM activation happens at all |
| Silence / −∞ | Loaded, broken | **Restore immediately** (§4 of the guide) |
| Right shape, wrong level | Gain stage | Check `m_gain` and the clamp in `ApoDsp` |

Rollback **[you]**: `LOCAL_TEST_GUIDE.md` §4–§5, then L0 + L2.1 to confirm the
endpoint is back to a flat, unprocessed path.

### L4.5 — The in-repo APO's preset file, live [agent, VM]

The APO reads a version-1/2 preset from
`%ProgramData%\SystemEqualizer\apo_preset.json` and reloads it while audio
runs (`ARCHITECTURE.md` §3). The `eq-win` VM's `inrepo_preset` step (last in
the `inrepo` suite) checks that with the in-repo APO in the sfx slot, each
case judged by `loopback.py` against the Equalizer APO config CurveGen wrote
for the same correction:

| Case | File | Expect |
|---|---|---|
| default | none | `inrepo_default.txt` |
| perch | per-speaker parametric + channel gains (`eqapo --preset`), copied in while audio runs | `perch.txt` |
| fir | an EQ project's curve layer, a 16384-tap FIR (4096 until 2026-11-29) at the endpoint's mix rate (`layers --preset`), likewise | `curve.txt` |
| wrongrate | the same FIR designed at another rate, then audio restarted (a fresh lock) | `inrepo_default.txt`: refused |
| removed | deleted | `inrepo_default.txt` |

**Pass:** every case within loopback's 0.25 dB. The step refuses to start if
the file already exists, and removes it, its folder (if it made it) and the
FxProperties change in a `finally`. On the DC04U host this is a manual run
of the same files and needs the L4 registration first — not done.

### L5 — Linux daemon in a VM [agent]

`daemon/pipewire_backend.cpp` had never been compiled anywhere. It now runs in
the `eq-linux` VM (Ubuntu 24.04, PipeWire, no audio hardware), from a clean
snapshot every time — see [`vm.md`](vm.md):

```bash
python vm/linux/run_tests.py --worktree
```

| Step | Pass criterion |
|---|---|
| L5.1 First compile | `cmake -G Ninja` + build succeeds. Any error here is a real defect in code that was "corrected by reading the API" (`CLAUDE.md`). |
| L5.2 Tests | ctest all green, including `ipc_server_tests` (POSIX-only); CurveGen pytest; `dotnet build` of the GUI |
| L5.3 Live graph | `eq-daemon` creates its filter node with 2 in + 2 out ports; two JACK clients (`pipewire-jack`) wire a player → the daemon → a recorder, clocked by PipeWire's dummy driver; bypass is bit-exact; a flat curve measures flat |
| L5.4 IPC in a live graph | `set_bands`, `set_preamp`, `set_fir`, `clear_fir` each change the measured response to exactly the modelled one (≤ 0.05 dB); L and R stay isolated; CurveGen `measure` → `send` corrects a synthetic room; 28 live `set_bands` flips under a tone cause no NaN, dropout or xrun; a forced graph-rate change (48 → 44.1 kHz) is followed: `get_state` reports the new rate and the response matches the curve designed at it; **L5.4i** `set_filters` (PK, LSC, HSC, Q 0.7–8, one filter off) matches CurveGen's model and `get_state` reports `"curve": "filters"`, then `set_bands` takes over again; **L5.4j** an EQ project (auto + 31-band ISO graphic + user shelves) → `layers --preset` → `send` → the delivered response matches the project's drawn total; **L5.4k** the curve layer → `layers --preset` (a minimum-phase FIR in the preset) → `send` (`set_filters` + `set_fir`) → the delivered response matches the taps (≤ 0.05 dB) and the drawn curve (≤ 0.3 dB), and a preset designed for another rate is refused with the daemon left as it was; **L5.4l** a project with every filter type (HP 24 dB/oct, LS 12 dB, PK, NO, BP, AP, HS 6 dB, LP 48 dB/oct, LSC, an HSC off) → `layers --preset` (14 biquads of all eight engine types) → `send` → matches the preset's model and the drawn total; **L5.4m** `set_filters` per channel (a PK on L only, an LP on R only, a shelf on both, R trimmed 4 dB with `channel_gains_db`) gives each channel its own modelled response and `get_state` reports the scoping and gains; **L5.4n** a different synthetic room per speaker → `eqapo --channel-input R=… --channel-input L=… --match-channels --preset` → `send` → each channel matches the preset's model and the Equalizer APO config written with it (`parse_eqapo`) |

The scenarios are in `vm/linux/pw_live_test.py`; every verdict and number
goes to `pw_live_test.json` in the run's results folder.

### L6 — GUI smoke on Windows [agent]

`dotnet run` from `GUI/`: the window opens; a preset written by
`eq-curvegen measure` loads and moves the ten sliders to its gains; **Connect**
reaches an `eq-daemon` that is running (named pipe, `ARCHITECTURE.md` §7.2)
and fails with a clear message when none is. The **Measure & Test** and **EQ** tabs render
without starting any tool or playing anything; their logic is covered by
`dotnet test GUI.Tests` (a fake process runner and temp folders stand in for
Python and Equalizer APO's config folder).

### L7 — eq-daemon on Windows (WASAPI) [you: routing → agent]

The goal is to run every later live test through `eq-daemon` instead of
Equalizer APO. The backend (`ARCHITECTURE.md` §4.3) captures the loopback of
a **source** output and renders to a **sink** output, so a test needs two
playback devices, and the source should be one nobody listens to:

- **A — virtual cable (recommended).** VB-CABLE's "CABLE Input" as the
  source, the DAC as the sink. Installing VB-CABLE is a driver install:
  **only with your approval**, from vb-audio.com.
- **B — no new driver.** A second real output as the source (e.g. the
  Realtek speakers, turned down) and the DAC as the sink. It is not yet
  known whether Windows' loopback of a muted endpoint carries the signal
  (it is taken before the volume, but check in L7.1).

Nothing here touches Equalizer APO's `config.txt` or the registry; the daemon
is an ordinary user process, and **Restore / stop eq-daemon** (GUI) or
closing it ends the test. Levels start at −30 dBFS as everywhere else.

```cmd
dist\bin\eq-daemon.exe --list-devices
dist\bin\eq-daemon.exe --source "CABLE Input" --sink "DAC name" --latency-ms 40
```

| Step | Pass criterion |
|---|---|
| L7.0 Devices | `--list-devices` lists both; the daemon starts, `get_state` shows `"running": true`, the stream rate and channels, `underruns` 0 |
| L7.1 Transparency | bypassed (`set_enabled false`): `loopback.py --device SOURCE --record SINK --daemon` flat within 0.25 dB on both channels, offset ≈ 0 (Windows' own resampling, if the two devices differ in rate, shows here) |
| L7.2 A curve | `eq-curvegen send --preset P` (version 2: PK, shelves, per-channel) and `set_enabled true` (`send` leaves a bypassed daemon bypassed), then `loopback.py ... --daemon --expect-preset P`: max \|error\| ≤ 0.25 dB, offset within ±0.05 dB, as L2.2 |
| L7.3 A FIR | a preset with the curve layer's FIR at the stream rate: same criterion; one at another rate is refused by `send` and by the daemon, which is left as it was |
| L7.4 Drift | 10 minutes of programme: `underruns` and `overruns` per minute recorded; `loopback.py --daemon` retakes any take during which either moved, so no glitch reaches a result |
| L7.5 Recovery | the sink unplugged and plugged back (or its format changed in Sound settings): the daemon reopens it within ~1 s, the curve still applied |
| L7.6 GUI | Measure & Test, engine **eq-daemon**: Start session (bypass) → measure before → generate → Apply → measure after → compare, the same flow as with Equalizer APO; the EQ tab's **Apply to eq-daemon** lands in the same daemon |

Status: **L7.0-L7.4 passed** on 2026-12-04 (`TEST_RESULTS.md`, run 15:
transparency 0.05 dB, a per-channel curve 0.10 dB, a FIR 0.05 dB, a
wrong-rate FIR refused by both ends, no underrun or overrun in 10 minutes
with the FIR on). The first runs found two faults in `loopback.py`'s take
checks on a 16-bit endpoint (F25, F26), now fixed. **L7.5 passed** on
2026-12-10 on an iBasso DC04U (run 16), after its first try found the
daemon silent for good once the DAC was unplugged (F27, fixed: a missing
device is waited for). L7.6 not run.

---

## 3. Findings

Found while preparing and starting this plan. Each is either fixed in the same
change or listed as an open blocker above.

| # | Finding | Impact | Status |
|---|---|---|---|
| F1 | `capture.py` hardcodes `OUT_DEV, IN_DEV = 13, 15`. Device 13 is now the **Realtek** speakers; the DC04U moved to 12. | Run as-is, L3 would measure the wrong output and nothing would say so. | **Fixed** — `--out-dev` / `--in-dev` by name, resolved and checked before anything plays |
| F2 | The DC04U's mix rate is now **44.1 kHz**; `capture.py` assumed 48 kHz. | WASAPI shared mode rejects or resamples; a 48 kHz model drifts up to 0.54 dB near 13 kHz. | **Fixed** — `capture.py` plays and writes the IR at the output's mix rate, and CurveGen models at the IR's rate. Smoke-tested live: DC04U @ 44.1 kHz + 48 kHz mic |
| F3 | Equalizer APO is attached only to an unplugged endpoint. `config.txt`'s `# Device:` header names two endpoints that no longer exist; the DC04U re-enumerated under a new GUID. L2.1 confirms it functionally: `1060C.txt` would be visible in the loopback, and the path is flat. | Blocks L2.2–L3. Also means `1060C.txt` is **not currently applied** to anything you listen on. | Needs you (Configurator + reboot) |
| F4 | `sweep.deconvolve()` keeps only 256 samples before the IR peak, clipping the band-limited impulse's low-frequency pre-ringing. Offline, through the real loader: **−0.79 / −0.52 dB** error at 31 / 62 Hz; with 4096 samples, **+0.10 / −0.13 dB**. `curvegen-tools.md` attributes the LF error to IR length instead. | Every acoustic IR so far, including Run 1's 62 Hz room mode, carries this error. | **Fixed** — `PRE_PEAK = 4096`; same result at 20 dB SNR, and no distortion leakage |
| F5 | ~~Every endpoint carries Windows 11 `PKEY_CompositeFX_*` keys (`{d3993a3f…},5/6`)~~ — **wrong key**: `{d3993a3f…},5/6/7` are the processing modes each stage supports. The composite APO lists are `{d04e05a6…},13/14/15`, and only the Realtek endpoint has them; the DC04U uses the legacy `,5`/`,7` (Equalizer APO). Separately, `LOCAL_TEST_GUIDE.md` never sets `DisableProtectedAudioDG`, which unsigned APOs need, and its `,5`+`,6` layout asks for two instances of a `u32MaxInstances = 1` APO. | Either could explain the old in-repo APO load failures. The L4 VM A/B (`sfx`, `csfx`, `sfx_mfx`) tests the layout. | Corrected; tested in the VM |
| F6 | The default output (Realtek) is heavily processed by its OEM chain: in loopback the left channel arrives **~70 dB down**, the right is reshaped by up to ±5 dB, and the peak is 10 dB above the input. Reproduced twice to 0.01 dB. | Unusable as a test endpoint; and anything played on the default device is altered before it reaches the speakers. | Recorded; DUT is the DC04U |
| F7 | `TEST_PLAN.md`'s expected numbers are stale: pytest is 188 passed / 2 warnings (plan: 88 / 1), and its sign-off list still quotes the pre-cascade Phase 2 values. | A correct run looks like a failure. | Fixed in this change |
| F8 | `pipewire_backend.cpp` had never been compiled; its first compile (PipeWire 1.0.5, GCC 13) failed on a `spa_pod` forward declaration inside `namespace eq`, out-of-order designated initializers, and a non-const `spa_format_audio_raw_build()` argument. | The Linux daemon could not be built at all. | **Fixed** — builds warning-free (L5.1) |
| F9 | The daemon never learned the graph rate: a `pw_filter`'s DSP ports negotiate a format with no rate, so `param_changed` never delivered one, and the curve stayed designed for 48 kHz. | 0.92 dB of error at 44.1 kHz (L5.4h), matching 48 kHz coefficients run at 44.1 kHz to 0.06 dB. | **Fixed** — rate read from `position->clock.rate`; bands redesigned after re-`Prepare()`. L5.4h: 0.011 dB |
| F10 | Intermittent SIGSEGV at daemon shutdown: `Close()`'s `pw_main_loop_quit()` ran SPA plugin code on the main thread while the loop thread's `pw_deinit()` unloaded it (core dump). | About every second clean shutdown crashed (exit −11). | **Fixed** — `m_lifecycleMutex` around `Close()` and `TearDown()`; 13/13 clean exits since |
| F11 | Test rig, not the daemon: in the VM a graph cycle is now and then skipped without an xrun. When both JACK test clients skip it, nothing is lost. When only the *recorder* does, one 1024-sample block is dropped and everything after it arrives one quantum early — up to 17 dB "error" at high frequencies, though realigned by 1024 samples the daemon's output matched the model to 1e-4. In a 90-take probe: 6 shared skips (one mid-sweep, harmless), 2 recorder-only skips, 1 failed take — the recorder-only skip mid-sweep. | Random false failures in any L5 scenario (seen in L5.4a and L5.4h). | **Fixed in the rig** — `pw_live_test.py` compares the clients' skipped cycles, retakes when they differ (up to 3×) and reports `rig_retakes`; a failed scenario keeps its samples (`*-fail.npz`) |
| F12 | `eq-curvegen` printed box-drawing characters (`─`) in its band tables. On Windows a redirected stdout is encoded in the ANSI code page (cp1252), so it died with `UnicodeEncodeError`, exit 1 — under the GUI's pipe, a `> file` or a scheduled task. Every earlier Windows run had a UTF-8 console. | Every curve the GUI asked for failed on such a machine; the `eq-win` VM's L2.2 setup could not make its configs. | **Fixed** (`9e314ea`) — output is ASCII, stdout/stderr use `errors="replace"`; `tests/test_cli_encoding.py` forces cp1252 |
| F13 | Test rig, not the engine: in the `eq-win` VM, `loopback.py`'s bypass baseline came back up to 27 dB "off" on an endpoint with nothing installed. soundcard's default WASAPI buffers are one 10 ms device period: the player underran (the engine mixed silence into the sweep, marked `AUDCLNT_BUFFERFLAGS_SILENT`), and `record()` pads any wait over 40 ms with zeros, so real packets arrived late behind invented silence. A host-side VM freeze (F14) corrupted another take without leaving any zeros. WASAPI's "data discontinuity" flags turned out to be harmless: takes carrying 4–17 of them were bit-exact. | Every L2/L4 verdict in the VM was noise; the first two runs stopped at the baseline. | **Fixed in the rig** — whole-take buffers on both streams; packets read directly, without soundcard's padding; a take with silence inside the sweep, a capture stall over 2 s, or an early end is retaken; two clean takes must agree to 0.02 dB; no agreement within 8 takes exits 2 (`RIG FAILURE`), never 1 |
| F14 | Environment: the host froze the whole `eq-win` VM three times in one evening, for 10 s, 553 s and 863 s (`VBox.log`: `TM: Giving up catch-up attempt`, `vmmDevHeartbeatFlatlinedTimer`). The host had under 2 GB of RAM and 3 GB of commit free, with WSL2's VM holding 5.7 GB; it did not sleep. | A step takes that much longer; a measurement in progress is corrupted (F13). First mistaken for a Task Scheduler delay. | Recorded (`vm.md`, Host requirements); not ours to change on the host |
| F15 | **The in-repo APO registered itself where the audio engine never looks.** `DllRegisterServer` wrote its catalog entry to `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio\AudioEngine\AudioProcessingObjects\{CLSID}`. That key does not exist on Windows. The catalog is `HKLM\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects` (`HKCR\AudioEngine\…`), which lists 43 APOs on the DUT, Equalizer APO's among them. It also wrote only 5 of the 12 values every catalog entry carries (no connection counts, `MaxInstances`, `NumAPOInterfaces` or `APOInterface0`). `regsvr32` exited 0 either way. Found by `eq-win`'s `inrepo_register`, which checks the real key after a real `regsvr32`. | Every install attempt in `REPORT_APO_INSTALL_ATTEMPTS.md` ran with the APO missing from the catalog, and `LOCAL_TEST_GUIDE.md` checked the wrong key, so it looked registered. The HKCU scratch-key unit tests could not see it: they take the location as an argument. | **Fixed** — `RegistryUtil::kApoCatalogKey`; the entry is written whole from `GetRegistrationProperties()` (`ApoCatalogEntry`); a read-only test checks that the production key is where the machine lists its APOs; docs corrected. Whether audiodg now loads the APO is L4's question |
| F16 | **An endpoint's `FxProperties` key denies writes to everyone, SYSTEM included.** In `eq-win`, `Set-ItemProperty` as `nt authority\system` got "Requested registry access is not allowed" and `reg delete` "Access is denied". `LOCAL_TEST_GUIDE.md` §2.3 said a SYSTEM shell (PsExec `-s`) would do; `REPORT_APO_INSTALL_ATTEMPTS.md` Approaches 3 and 7 found it does not. Equalizer APO's Device Selector gets past it by taking ownership and rewriting the ACL. | No documented way to point an endpoint at the in-repo APO worked, so L4 could never have been run as written. | **Fixed** — `vm/windows/set_fx.ps1` opens the key with `REG_OPTION_BACKUP_RESTORE` under `SeBackupPrivilege` and `SeRestorePrivilege` (held, disabled, by elevated administrators and SYSTEM) and leaves the ACL alone; its first change saves every value, and `-Variant restore` puts them back. Verified in `eq-win` as an elevated admin and as SYSTEM: both writes took, both restores matched the original key value for value. The guide's §2–§4 use it now |
| F17 | **audiodg loaded the in-repo APO and then ran without it.** With F15 and F16 fixed, the `eq-win` VM's L4 showed `Equalizer.dll` in audiodg and the loopback bit-exact unprocessed (`sfx`: 0.000 dB from bypass, 6.14 dB from the curve); with the APO in the stream *and* mode slots (`sfx_mfx`) every stream failed with `0x80040110`. A diagnostic build that logs every COM call showed the engine creating the APO *aggregated* (`CreateInstance(pUnkOuter, IID_IUnknown)`) and the class factory refusing with `CLASS_E_NOAGGREGATION` (`0x80040110`): `Equalizer` was a WRL `RuntimeClass`, which cannot be aggregated, and a unit test pinned the refusal as correct. | The in-repo APO has never processed audio on any machine: every install attempt (`REPORT_APO_INSTALL_ATTEMPTS.md`) would have hit this after F15 and F16. | **Fixed** — `Equalizer` implements `IUnknown` itself and supports aggregation, and answers `IAudioSystemEffects`; `APOProcess()` sets the output's buffer flags and handles silent input (`ARCHITECTURE.md` §7.7). The diagnostic build then logs audiodg's whole sequence through `LockForProcess` and `APOProcess`. Measured result: `TEST_RESULTS.md` Run 4 |
| F18 | Environment: the host went to sleep for 4 h 55 min in the middle of an `eq-win` run (`VBox.log`: `Pausing VM execution, reason 'HostSuspend'` ... `HostResume`). The step in progress, L4 `sfx_dpadg0`, died after 17,783 s with a guestcontrol `VERR_TIMEOUT` before it could undo its changes, and `run_tests.py` went on to the next variant with `DisableProtectedAudioDG` still forced to 0. | One variant voided; the next one measured a VM that was not in the state it reported. | **Fixed in the rig** — the VM scripts ask Windows not to idle-sleep the host while they run (`vbox.keep_host_awake()`, the request a media player makes; no setting changes), and `run_tests.py` treats a guestcontrol failure like a step that could not restore: it skips the rest of the suite |
| F19 | Test rig, not the APO: in the `eq-win` VM, `python.exe` running `loopback.py` died with `0xC000070A` in `ntdll.dll` in 2 takes of 15 in one L4 run (Application Error 1000, same fault offset both times). Its stdout went to a pipe, block-buffered, so the take printed nothing at all, and the step counted that expectation as "did not match": `sfx_dpadg1` reported `matched=none` although its other two takes show the curve applied once. | A verdict that names no match when the APO did match. | **Fixed in the rig** — `guest_tests.ps1` runs `loopback.py` unbuffered and retakes when Python dies (any exit other than 0/1/2), up to three tries; after that the expectation is reported untested, not failed. Root cause in Python/soundcard not investigated |
| F20 | **Every parametric config CurveGen exported was misread by Equalizer APO.** `eqapo_export._format_hz` wrote frequencies with three decimals, and Equalizer APO takes a point followed by exactly three digits as a thousands separator (`BiQuadFilterFactory::getFreq`, for Room EQ Wizard; its own `demo.txt` writes 8 kHz as `Fc 8.000 Hz`). `Fc 124.426 Hz` became 124,426 Hz: past Nyquist and unstable at 44.1 kHz. | In `eq-win`, L2.3's `param`, `perch` and `leak` configs all came out as digital silence (−300 dBFS; `param` in two runs, and each again after an audio-engine restart), while L2.2's round-frequency 10-band config measured 0.000 dB. About 90% of solver-chosen frequencies end in a non-zero third decimal. A misread filter that happens to be *stable* is worse: a wrong filter at an alias frequency, and no error. | **Fixed** — two decimals. `test_eqapo_export.py` reads every exported frequency back through a port of Equalizer APO's parser (28,799 of 32,000 frequencies failed before); `loopback.py` refuses a three-decimal `Fc` and marks a silent loopback. **Confirmed in the engine** (`eq-win`, `windows-20261127-154038`): Equalizer APO's own trace logged `Fc 124.426 Hz` as 124426 Hz and `1991.888` as 1.99189e+06 Hz; a config with only the stable misread filter put its +5.90 dB at 7388 Hz instead of 1992 Hz; with two decimals both land where written. `param`, `perch` and `leak` re-measured at `bf20ada`: 0.000 dB each |
| F21 | Environment: an `eq-win` guest hung for good six minutes after booting (heartbeat flatlined, both vCPUs at fixed addresses), with 3.3 GB of host RAM and 4.3 GB of commit free. After a hard power-off its `VBoxHeadless` processes stayed behind holding 4 GB, and the next `startvm` failed. | Two runs lost. Likely the same cause as F14, not proven. | **Mitigated** — `vbox.power_off()` ends a VM's leftover processes after a hard power-off, and `run_tests.py` refuses to start the VM with less than 6.5 GB of RAM or of commit free |
| F22 | Test criterion, not the product: L2.4 judged a missing preamp by `loopback peak` > 0 dBFS, reasoning that the engine is float. In `eq-win` the synthetic curve at full scale **with its preamp removed** (+4.84 dB at 2 kHz) still peaked at −0.1 dBFS, exactly as with the preamp and as a flat config; only the response changed (the limiter's gain reduction). | L2.4 could not fail on its stated criterion; it passed on the response bar alone. | **Fixed in the plan** — L2.4 passes on the response bar, the peak is recorded only |
