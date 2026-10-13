# Live-environment test plan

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

Tool: [`CurveGen/tools/loopback.py`](CurveGen/tools/loopback.py).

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
| Głośniki (DC04U) — iBasso USB DAC | `{4c1a4f76-…-5c3bf75337a3}` | **44.1 kHz** | Windows default only (`{C18E2F7E…}`) | **Device under test** |
| Głośniki (Realtek(R) Audio) — default output | `{60fc3e98-…-c15c4bf559e1}` | 48 kHz | Realtek + Nahimic (3 composite SFX) | Excluded — see F6 |
| Zestaw mikrofonów (Realtek) | `{fb972bb4-…}` | 48 kHz | Realtek capture chain | Measurement mic (L3) |

| Component | State |
|---|---|
| Equalizer APO | 1.4.2 installed. Attached **only** to `{ef214aba}` (Realtek headphones, *unplugged*). **Not on any active endpoint** — see F3. |
| In-repo APO (`{8E259F55…}`) | Not registered; old placeholder CLSID not registered either. Clean. |
| WSL | Ubuntu 24.04, PipeWire 1.0.5 runtime. No compiler, cmake, pkg-config or `libpipewire-0.3-dev`. `sudo` needs a password. |
| Python | 3.14 (`py -3.14`); `python` on `PATH` is the Store stub. |

---

## 2. Phases

| Phase | Proves | Runs as | Status (2026-10-13) |
|---|---|---|---|
| L0 | Inventory: what is actually installed and active | agent | ✅ done |
| L1 | Offline gate — `TEST_PLAN.md` phases 0–2 | agent | ✅ pass |
| L2.1 | Loopback harness is transparent on the DUT | agent | ✅ pass, 0.000 dB |
| L2.1b | Characterise the default (Realtek) output | agent | ✅ done — F6 |
| L2.2 | Equalizer APO applies a CurveGen curve exactly | you → agent | ⛔ blocked on F3 |
| L2.3 | Parametric and per-channel configs, in the live engine | agent | ⛔ after L2.2 |
| L2.4 | Auto-preamp prevents clipping in the live engine | agent + you | ⛔ after L2.2 |
| L3 | Acoustic loop with the current solvers | you + agent | ⛔ after L2.2 (F1, F2, F4 fixed) |
| L4 | **In-repo `Equalizer.dll` processes live audio** | you (admin) → agent | ⏳ ready to run |
| L5 | Linux daemon: first compile, then a live PipeWire graph | you (sudo) → agent | ⏳ needs packages |
| L6 | GUI smoke on Windows | agent | ⏳ |

---

### L0 — Inventory [agent]

Read-only. Answers: which endpoints are active, at what rate, with which APOs,
and where Equalizer APO is attached.

```powershell
$fx5 = "{d3993a3f-99c2-4402-b5ec-a92a0367664b},5"   # PKEY_CompositeFX_StreamEffectClsid (Win11)
$sfx = "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5"   # PKEY_FX_StreamEffectClsid (legacy)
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
`eq-daemon` exits 1 on the IPC stub, Phase 2 synthetic curve
**−9.01 dB @ 125 Hz / +4.84 dB @ 2 kHz / preamp −4.07 dB**.

Requires `pip install soundcard sounddevice` in the venv for everything below.

### L2 — Digital loopback verification of the live engine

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

These are the CurveGen outputs that only Equalizer APO can apply, and until
now they are verified only as *text*. Generate them from two synthetic rooms:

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

**Pass:** response still ≤ 0.25 dB and `loopback peak` ≤ 0.0 dBFS. The engine
is float, so a missing preamp shows as a peak above 0, not as audible clipping
on the loopback — this is the cleanest place to see it.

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

- **A** — as the guide says: legacy `PKEY_FX_StreamEffectClsid`
  (`{d04e05a6…},5`) = our CLSID.
- **B** — only if A measures flat: put our CLSID first in the composite list
  `{d3993a3f…},5` (a `REG_MULTI_SZ`, currently `{C18E2F7E-933D-4965-B7D1-1EEF228D2AF3}`).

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

### L5 — Linux daemon in WSL [you (sudo) → agent]

`daemon/pipewire_backend.cpp` has never been compiled anywhere. WSL Ubuntu is
the first machine on this project that can.

Precondition **[you]**:

```bash
sudo apt install -y build-essential cmake pkg-config libpipewire-0.3-dev pipewire pipewire-bin wireplumber
```

| Step | Pass criterion |
|---|---|
| L5.1 First compile | `cmake -B ~/eq-build -S <repo> && cmake --build ~/eq-build` succeeds. Any error here is a real defect in code that was "corrected by reading the API" (`CLAUDE.md`). |
| L5.2 Tests | ctest **8/8**, including `ipc_server_tests` (POSIX-only) |
| L5.3 Live graph | headless `pipewire` + `wireplumber` with a null sink; `eq-daemon` creates its filter node; `pw-link` routes a sweep through it via `pw-cat`; the recorded output matches the daemon's default curve (same analysis as L2) |
| L5.4 IPC in a live graph | `set_bands` over the Unix socket changes the measured response to the new curve, with no dropout |

L5.3/L5.4 are outlined, not scripted: the port names and wiring depend on
what the node actually exposes once it builds.

### L6 — GUI smoke on Windows [agent]

`dotnet run` from `GUI/`: the window opens; a preset written by
`eq-curvegen measure` loads and moves the ten sliders to its gains; **Connect**
fails with a clear message (expected, the Windows IPC is a stub on both ends —
`ARCHITECTURE.md` §7.2).

---

## 3. Findings

Found while preparing and starting this plan. Each is either fixed in the same
change or listed as an open blocker above.

| # | Finding | Impact | Status |
|---|---|---|---|
| F1 | `capture.py` hardcodes `OUT_DEV, IN_DEV = 13, 15`. Device 13 is now the **Realtek** speakers; the DC04U moved to 12. | Run as-is, L3 would measure the wrong output and nothing would say so. | **Fixed** — `--out-dev` / `--in-dev` by name, resolved and checked before anything plays |
| F2 | The DC04U's mix rate is now **44.1 kHz**; `capture.py` assumed 48 kHz. | WASAPI shared mode rejects or resamples; a 48 kHz model drifts up to 0.54 dB near 13 kHz. | **Fixed** — `capture.py` plays and writes the IR at the output's mix rate, and CurveGen models at the IR's rate. Smoke-tested live: DC04U @ 44.1 kHz + 48 kHz mic |
| F3 | Equalizer APO is attached only to an unplugged endpoint. `config.txt`'s `# Device:` header names two endpoints that no longer exist; the DC04U re-enumerated under a new GUID. L2.1 confirms it functionally: `1060C.txt` would be visible in the loopback, and the path is flat. | Blocks L2.2–L3. Also means `1060C.txt` is **not currently applied** to anything you listen on. | Needs you (Configurator + reboot) |
| F4 | `sweep.deconvolve()` keeps only 256 samples before the IR peak, clipping the band-limited impulse's low-frequency pre-ringing. Offline, through the real loader: **−0.79 / −0.52 dB** error at 31 / 62 Hz; with 4096 samples, **+0.10 / −0.13 dB**. `tools/README.md` attributes the LF error to IR length instead. | Every acoustic IR so far, including Run 1's 62 Hz room mode, carries this error. | **Fixed** — `PRE_PEAK = 4096`; same result at 20 dB SNR, and no distortion leakage |
| F5 | Every endpoint carries Windows 11 `PKEY_CompositeFX_*` keys (`{d3993a3f…},5/6`); `LOCAL_TEST_GUIDE.md` writes only the legacy `PKEY_FX_*` keys. | Possible contributor to the old APO install failures. **Hypothesis, not established** — L2.2 and L4 A/B test it. | Open |
| F6 | The default output (Realtek) is heavily processed by its OEM chain: in loopback the left channel arrives **~70 dB down**, the right is reshaped by up to ±5 dB, and the peak is 10 dB above the input. Reproduced twice to 0.01 dB. | Unusable as a test endpoint; and anything played on the default device is altered before it reaches the speakers. | Recorded; DUT is the DC04U |
| F7 | `TEST_PLAN.md`'s expected numbers are stale: pytest is 188 passed / 2 warnings (plan: 88 / 1), and its sign-off list still quotes the pre-cascade Phase 2 values. | A correct run looks like a failure. | Fixed in this change |
