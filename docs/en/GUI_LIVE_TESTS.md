# Live tests from the GUI — operator checklist

*English · [Polski](../pl/GUI_LIVE_TESTS.md)*

The **Measure & Test** and **EQ** tabs of the GUI run
[`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) L2 (digital loopback) and L3
(acoustic loop) from buttons. They do it through the same Python tools as the
command line (`CurveGen/tools/livetest.py`, `loopback.py`, `eq-curvegen`).
Every verdict, criterion and plot comes from the tool's JSON report
(`--json`). The GUI does not judge anything itself.

```
cd GUI
dotnet run
```

## Safety rules

The GUI enforces these, and `GUI.Tests` pins them:

- **Nothing plays at startup.** Startup does not even list devices.
- **Nothing plays without a click and a confirmation.** The dialog names the
  device, channel, method, duration and level. Cancel plays nothing.
- **Level.** Acoustic tests start at **−30 dBFS peak** every time the GUI
  opens, whatever was used last. The slider stops at −3 dBFS (−6 until 2026-12-14; raised so quiet
  speakers can be measured at a usable level), and
  `livetest.py` refuses anything above −3 dBFS again. Above −20 dBFS the
  confirmation is marked loud. For MLS and noise the level is the peak, too.
  Noise is continuous and sounds louder than a sweep of the same peak.
- **Loopback levels are fixed per test.** L2.1 runs at −40 dBFS. L2.2 and
  L2.3 run at −26 dBFS. L2.4 runs at **0 dBFS** and asks you to **disconnect
  the speaker/amplifier** first.
- **Loopback plays through whatever is connected.** Loopback taps the signal
  inside Windows, but it still plays through the DAC and anything on it. In
  the chamber, that means the speaker.
- **config.txt is only touched through a test session.**
  - **Start test session** copies `config.txt` to `config.txt.pre-live-test`
    and makes `config.txt` a single `Include: live_test.txt` line. The include
    starts as bypass.
  - Every Apply or loopback step writes `live_test.txt` only, then waits 3 s
    for Equalizer APO to reload.
  - **End test session** puts the original back.
  - **Always press End test session before you leave.**
- **With eq-daemon or the Windows APO as the engine, config.txt is bypassed the same way.**
  Start session launches `eq-daemon` (after a confirmation naming the source
  and the DAC), bypassed, and, if Equalizer APO is installed, backs up
  `config.txt` and points it at an empty `live_test.txt`: Equalizer APO
  equalises every device it is installed on, so a profile left on used to
  equalise the daemon's DAC on top of the curve under test (found in a live
  test, 2026-12-12). **End test session** stops the daemon and puts
  `config.txt` back; closing the GUI stops the daemon only.
- **Cancel / stop** (bottom right) kills the running tool, and with it the
  playback.

## Before you go (at home, silent)

1. `dotnet build GUI` should report 0 errors. Then run `dotnet test GUI.Tests`.
2. `cd CurveGen` and `pytest tests/`. All tests should pass.
3. Open the GUI, then **Measure & Test → 0. Setup**:
   - **Python**: the repo's `.venv\Scripts\python.exe`. The GUI looks for
     `.venv` next to the `CurveGen` folder; set it by hand if it lives
     elsewhere.
   - **CurveGen folder**: the one that contains `tools\livetest.py`.
   - **Results folder**: defaults to `Documents\SystemEqualizer\LiveTests`.
   - **Equalizer APO config folder**: read from the registry, otherwise
     `C:\Program Files\EqualizerAPO\config`.
   - The settings are remembered in `%APPDATA%\SystemEqualizer\livetest-settings.json`.
     The level is never remembered.
4. Copy the measurement microphone's calibration file onto the laptop.

## In the chamber

| # | Step | Button | Look for |
|---|---|---|---|
| 1 | Devices | **Refresh devices** (plays nothing) | Pick the playback device (DAC), the mic and the loopback device. Mix rates are shown, and the rates of the output and the mic should match. |
| 2 | Engine and session | Engine under test, then **Start test session** | The status shows `live_test.txt: bypass` (eq-daemon: running, bypass, and Equalizer APO bypassed). Chosen first because the level check and every measurement play through it. |
| 3 | Mic calibration | **...** next to *Mic calibration* | Status shows the number of points. An anechoic chamber removes the room, not the mic: without calibration the result corrects mic + speaker. |
| 4 | Level | Slider at −30, then **Level check** | Peak and SNR, the level over time and the spectrum the mic heard (the sweep against the pre-roll silence). Raise the level in small steps only if the SNR is poor. Check the amplifier gain first. |
| 5 | L3.1 Before | Channel *L then R* (*L, R, RL, RR* on a 4-channel interface), takes 3, **Measure BEFORE** | Repeatability PASS: spread ≤ 0.1 dB above 100 Hz. Reposition the mic when asked. Each take starts with 2 s of silence (keep quiet): the report plots every take's spectrum against it, the signal-to-noise ratio per take, and the impulse response; below 10 dB SNR is a dead zone the auto-EQ leaves alone. **Silence (s)** and **Noise threshold (dB SNR)** above the button set both (0 = no dead zones); the threshold is also what Generate curve and the EQ tab's auto-EQ use. |
| 6 | (optional) Methods | **Compare methods**: sweep / MLS / noise | Overlay, difference from the sweep, each method's spectrum at the mic against its silence, and coherence for noise. Information only: no pass mark. |
| 7 | Curve | Mode **Parametric filters** (the default), **Correct: Whole range**, **Generate curve + predicted response** | Predicted plot and RMS. For L3.2 and L3.4, also run it once in **Graphic** mode. **Correct** defaults to 20-300 Hz (below the room's transition region); L3's criteria score 125 Hz-16 kHz, so press **Whole range** for them. **Hybrid**, **FIR** and **Inverse** are the EQ tab's FIR modes (`autoeq`); they fit one curve, so they need one 'before' channel. Optional: a **Target / house curve file** (`Hz dB` lines) instead of flat; the prediction, the EQ tab's auto-EQ and the AFTER comparison then measure the deviation from it, and Harman is ignored. **Harman target** has a **Blend** slider under it: 0 = flat, 1 = the full Harman in-room curve (the default since 2026-12-10; before it the GUI sent eq-curvegen's own 0.5 without showing it). The prediction and the AFTER comparison still judge a Harman curve against flat. |
| 8 | Apply | **Apply curve** (section 6, under Generate curve) | *Applied now: curve ...*. **Take the curve off (bypass)** next to it removes the curve and keeps the session running (an A/B listen, a fresh 'before'); Start test session only ever starts one, already bypassed. |
| 9 | L2.2 check (optional) | **Generated curve** (loopback row) | Max error ≤ 0.25 dB: the curve really is in the audio path. |
| 10 | L3.2–L3.5 After | **Measure AFTER + compare** | The criteria table. L3.4 compares against the last graphic result, so run step 7–10 in graphic mode first. |
| 11 | EQ tab (optional) | see below | Tune by ear on top of the auto-EQ. |
| 12 | Finish | **End test session** | The status says the session is inactive. |

The loopback buttons (L2.1–L2.4) need a test session too. L2.3n is a
negative control and is **expected to fail**.

## Engine under test: Equalizer APO or eq-daemon

**Measure & Test → 2. Engine under test and test session** picks what the curve is applied
with ([`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) L7 for eq-daemon). eq-daemon
is the default since 2026-12-04; a settings file saved earlier keeps the
engine it names.

| | Equalizer APO | eq-daemon |
|---|---|---|
| Where the curve goes | `live_test.txt` (through the session's `config.txt`) | over the named pipe, as the version-2 preset written next to the config |
| Output device (step 1) | the DAC | the daemon's **source**: what plays there is equalised. A device nobody listens to, ideally a virtual cable |
| DAC | the output device | **eq-daemon renders to** (must differ from the output device) |
| Start session | backs up `config.txt`, bypass include | starts `eq-daemon` bypassed, waits until it reports `running`; Equalizer APO, if installed, bypassed as in the other column |
| Bypass / Apply | rewrites `live_test.txt` | `set_enabled false` / the preset, then `set_enabled true` |
| Loopback check | records the DAC's loopback | plays on the source, records the DAC's loopback, judges it against the preset; a take with an underrun or overrun is retaken |
| End test session | puts `config.txt` back | stops `eq-daemon` (one it did not start keeps running, with the saved curve) and puts `config.txt` back |

- **Windows APO** (since 2026-12-14) is the third engine: this repo's
  `Equalizer.dll`, installed on the output device by
  `installer\install_apo.ps1`. Start session copies its preset
  (`%ProgramData%\SystemEqualizer\apo_preset.json`) to
  `apo_preset.json.pre-live-test` (or notes there was none) and writes a
  flat one; Apply writes the curve's version-2 preset (a FIR at another rate
  than the device's mix rate is refused, as the APO would refuse it);
  End test session puts the original back and keeps the session's last
  preset in a `winapo-session-end` run folder. Equalizer APO is bypassed for
  the session too: the installer takes only the stream slot, so Equalizer
  APO still runs in the others. Loopback: L2.1 (flat) and the applied curve,
  judged against its preset; the other L2 checks are Equalizer APO syntax.
- **Buffer (ms)** is the daemon's target latency between the two clocks
  (default 40). Raise it if `underruns` climb in the log.
- The **eq-daemon log** expander shows what it printed: devices, rate,
  refusals.
- Switching the engine during a session asks to end the session first
  (stop the daemon, put `config.txt` back), then switches; declined, nothing
  changes. It used to be refused while the drop-down showed the new engine.
- The EQ tab's **Apply to eq-daemon** sends to the same daemon, switches
  its EQ on, and in a daemon session that becomes the curve **Measure
  AFTER** compares with.
- Every curve applied to eq-daemon (here or from the EQ tab) is also saved
  as `daemon_preset.json` beside the GUI's settings
  (`%APPDATA%\SystemEqualizer\`): the curve the daemon starts with next
  time.
- **Start eq-daemon at sign-in**, after a confirmation, adds one value to
  your user's Run key: at every sign-in the daemon equalises the output
  device onto the DAC above, with the saved curve, logging to
  `eq-daemon.log` beside it. Untick to remove it. For anything to be heard,
  the output device (the virtual cable) must stay the Windows default
  output.
- If a daemon is already running when you press **Start test session**
  (started at sign-in), the session asks to use it instead of starting a
  second one: bypassed for the measurements, and given back with the saved
  curve, still running, by **End test session**. Its routing cannot be read from it,
  so make sure it is the one above.

## EQ tab

The EQ tab has four layers that are summed into one Equalizer APO config. It
plays nothing.

- **Layer 1: Auto-EQ.**
  - Pick a 'before' measurement, or browse for a WAV, then press
    **Auto-EQ from this IR**.
  - The filters are read-only. Each one has an on/off box.
  - Fitting again replaces only this layer.
  - **Mode** picks how the correction is built. **Parametric filters** is
    the default. **Hybrid** fits at most four wide bells and puts the room
    modes in an FIR. **FIR** uses no filters: the whole correction as one
    FIR, fitted at 1/12 octave, narrow notches left alone. **Inverse** uses
    no filters either: the measured response flipped around the target at
    1/24 octave, every dip filled; with **Fit to: none (raw response)** it
    follows the unsmoothed response, which shows why the others smooth.
    Every mode leaves the speaker's dead zones alone, keeps boosts within
    the max gain, and its preamp takes the largest. In the three FIR modes
    the FIR reaches up to **FIR up to (Hz, 0 = all)**, and Equalizer APO
    gets it as a `GraphicEQ` line. Measure AFTER (step 10) with a mode and
    with the default fit before keeping it.
  - **Correct**: two sliders (log frequency) for the only range the
    auto-EQ corrects; outside it the sound stays at 0 dB and no filter
    spills past the edges. Default 20-300 Hz, below the room's transition
    region (Toole, 3rd ed. 12.2.3 / 13.2.3), where a one-microphone
    measurement can be equalised; **Whole range** goes to 20 Hz-20 kHz.
    The two number boxes beside the sliders take either end to the hertz;
    a typed value is kept as typed unless it comes within an octave of the
    other end. The same sliders and boxes are on Measure & Test. **Filters**
    is the most filters parametric and hybrid fit (1-30); picking the mode
    sets it to that mode's default (20 or 4), and Measure & Test's
    **Filters (at most)** does the same there (`autoeq --filters`). It is
    a ceiling: fewer come back when another filter would not improve the fit.
  - **Skip notches (dB, 0 = off)**, FIR and inverse modes: a dip at least
    this deep below its surroundings and at most 1/3 octave wide (usually
    a cancellation, which boost cannot fill) is left alone. Default 6 in
    FIR mode, 0 in inverse mode.
  - The charts shade what the auto-EQ leaves alone: grey for the dead zones
    (the speaker's roll-off and where the measurement was below the noise
    threshold), amber for a skipped notch.
  - **Fit to** sets how finely the fit follows the measurement: 1/3 to
    1/48 octave, variable (1/48 in the bass, 1/3 above 10 kHz), or none
    (the raw response). Mode default is 1/3 for parametric, 1/12 for
    hybrid and FIR, and 1/24 for inverse. Finer follows narrower dips and peaks; the preamp grows with
    what it boosts.
- **Layer 2: Graphic EQ.**
  - ISO bands, 10, 15 or 31 of them (31 by default). Each slider covers
    ±12 dB.
  - Switching the band set keeps the curve's shape. **Flat** resets the
    layer.
- **Layer 3: User parametric EQ.**
  - Rows of filters with Fc, Q, gain and slope: PK, LSC / HSC (shelf by
    centre and Q), LS / HS (shelf by corner and slope, up to 12 dB/oct),
    LP / HP (12 dB/oct with Q, or 24 / 36 / 48 dB/oct Butterworth), BP, NO,
    AP. A field the type does not use is greyed out.
  - **Add filter** and **Remove** change the list.
  - **Import Equalizer APO / REW file...** adds a config's or a REW filter
    export's filters to this list and its `GraphicEQ` to the curve layer
    (`eq-curvegen import`). For a file with a different EQ per channel it
    asks whether to take the left (L) or the right (R) one. Nothing is
    applied or played; a file it cannot hold is refused whole, with the
    reason in the summary, and the project stays as it was.
- **Layer 4: Curve.**
  - Frequency / gain points; straight lines between them on a log-frequency
    axis, held flat beyond the ends. ±30 dB.
  - **Add point** and **Remove** edit up to 64 points here.
    **Import 'Hz dB' file...** replaces the curve with a REW-style text file
    (CurveGen reads it; longer files are thinned to 2000 points and shown as
    a count only). **Clear** empties the layer.
  - Equalizer APO gets it as a `GraphicEQ` line; eq-daemon as a 16384-tap
    minimum-phase FIR designed for the project's sample rate.
- **Preamp.** Auto (minus the sum's largest boost) or a fixed value.

After each edit, the GUI saves the project and runs `eq-curvegen layers` about
0.5 s later. The plot and the config text shown are exactly what would be
written. **Apply to Equalizer APO** needs the test session, renders into a
numbered `eq-apply` run folder, asks for confirmation and writes
`live_test.txt`. **Measure AFTER + compare** then judges that config.

**Apply to eq-daemon** sends the same layered chain to this project's own
daemon instead, as a filter list. It renders into a numbered `eq-daemon` run
folder with a version-2 preset (`engine.json`), asks for confirmation, then
sends `set_preamp`, `set_filters` and `set_fir` (the curve layer) or
`clear_fir`, and reads `get_state` back to check the daemon took them. With a
curve it first checks the daemon's sample rate. If that differs from the
project's, it sends nothing and says so, because the FIR would be wrong
there. It touches nothing of Equalizer APO's. The daemon has no
Windows IPC yet, so on Windows the button only says so.

**Apply to Windows APO** gives the same chain to this repo's own APO
(`Equalizer.dll`, `ARCHITECTURE.md` §3). It renders into a numbered
`eq-winapo` run folder with the same version-2 preset, asks for
confirmation, then puts it at `%ProgramData%\SystemEqualizer\apo_preset.json`
(through a `.part` file and a rename), where the APO picks it up within
about a second. Its rules:

- A file already there is moved into the run folder first
  (`apo_preset.previous.json`), never deleted.
- With a curve layer (a FIR), the selected output's mix rate must be known
  (**Refresh devices**) and equal the project's sample rate. Otherwise
  nothing is written: the APO would refuse the FIR and play its built-in
  curve.
- The confirmation says when `Equalizer.dll` is not in the APO catalog
  (read only). The file does nothing until it is registered on the device
  (`LIVE_TEST_PLAN.md` L4).
- Equalizer APO's files are not touched.

**APO: built-in curve** moves that file into a new `eq-winapo-off` run
folder, after a confirmation, so the APO plays its built-in curve again.

Project files:

- A project made here lives at `<session>\eq\project.json`.
- **Open project...** edits another project file in place.
- Unknown keys are kept. The GUI's own keys go under `"gui"`.

## Results

- The first run after the GUI starts, and **New session**, each create a
  timestamped session folder under the results folder.
- Each run gets a numbered subfolder holding the WAVs, configs,
  `report.json`, `run.json` (the command line, exit code, verdict) and
  `log.txt` (stdout and stderr).
- **Every take keeps its signals, not only the impulse response:**
  `<take>.played.wav` (exactly what was sent to the output, every channel:
  the silence, the test signal at its level, any pre-EQ) and
  `<take>.recorded.wav` (the raw input of the microphone's channel).
  32-bit float, so a take can be re-analysed without playing it again. The
  level check writes `level.played.wav` / `level.recorded.wav`; a loopback
  check `loopback.played.wav` and `loopback_take<n>.recorded.wav` for every
  take, discarded ones included (the report's `recorded` is the one judged).
  At 48 kHz the recording is about 0.2 MB per second of take.
- **Open past session...** reloads every run's plots and verdicts.
- **Export PNG** writes the selected run's plots into its folder, and
  **Folder** opens that folder.
- When a tool fails, its stderr tail is shown in the summary, and the full
  output is in `log.txt`.

## Known limits

- **Curve generation uses take 1** of the 'before' measurement.
- **Mic calibration files** are read as frequency/dB pairs. Commas count as
  separators, and a sensitivity header line is ignored.
- **The L3.2 threshold (1.61 dB) is a Run 1 room baseline.** In an anechoic
  chamber it may mean little, so read the numbers as well as the verdict.
- **"Above 100 Hz" criteria** assume the chamber is anechoic down to
  100 Hz. Check the chamber's cutoff.
- **The loopback verdict also fails if the pre-roll floor is above
  −90 dBFS.** A noisy DAC can fail L2 for that reason alone.
