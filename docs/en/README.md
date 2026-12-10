# System Equalizer

*English · [Polski](../pl/README.md)*

A cross-platform system-level equalizer with three cooperating modules:

| Module | Language | Purpose |
|--------|----------|---------|
| **DSP / daemon** (`daemon/`, `DSP/`) | C++ 17 | Real-time audio processing, IPC server |
| **GUI** (`GUI/`) | C# / Avalonia | 10-band visualiser + settings |
| **CurveGen** (`CurveGen/`) | Python 3.11+ | Room-correction curve generation |

The Windows **APO DLL** (`Equalizer/` → compiled to `Equalizer.dll`) provides the
existing Windows Audio Engine hook. On Linux the daemon uses a **PipeWire filter node**.

> The whole project in one file: [`DOCUMENTATION.md`](DOCUMENTATION.md).
>
> New to this repo? [`ARCHITECTURE.md`](ARCHITECTURE.md) walks through how
> the modules actually fit together (data flow, RT-safety model, IPC
> protocol, known gaps) in more depth than this README.

---

## Build

### Everything at once (Windows): `build.ps1`

```powershell
.\build.ps1          # build into dist\
.\build.ps1 -Test    # ... and run every test suite
.\build.ps1 -Clean   # from scratch (deletes build\msvc\ and dist\ only)
```

It creates or updates `.venv` with CurveGen (editable) plus `sounddevice` and
`soundcard`, finds Visual Studio with `vswhere` and loads its x64 build
environment for that run only, builds the CMake targets in `build\msvc\` and
`Equalizer.dll`, and publishes the GUI. Everything ends up in `dist\`:
`GUI\EqualizerGUI.exe`, `bin\` (`eq-daemon.exe`, `WavEqTest.exe`), `apo\`
(`Equalizer.dll`) and a `README.txt`. Keep `dist\` inside the repo: the GUI
finds CurveGen and `.venv` by walking up from its own folder. Needs Python
3.11+, Visual Studio with "Desktop development with C++" and the .NET 8 SDK.
No administrator rights. It does **not** register the APO or change any audio
setting: that stays a deliberate step ([`LOCAL_TEST_GUIDE.md`](LOCAL_TEST_GUIDE.md)).
`-SkipPython`, `-SkipNative` and `-SkipGui` leave a part out. The sections
below are the same steps one by one, and the only way on Linux.

### C++ daemon + DSP (Linux)

```bash
sudo apt install cmake libpipewire-0.3-dev
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j$(nproc)
# Outputs: build/eq-daemon  and  build/WavEqTest
```

### C++ APO DLL (Windows — Visual Studio)

Open `Equalizer.sln` → build **Equalizer** project (Release|x64).

### GUI (cross-platform, requires .NET 8 SDK)

```bash
cd GUI
dotnet run          # development
dotnet publish -c Release   # production
dotnet test ../GUI.Tests    # view-model / service tests (fake tools, plays nothing)
```

#### Running the live tests from the GUI (Windows)

The **Measure & Test** tab runs [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) L2
(digital loopback) and L3 (acoustic loop) from buttons. You choose the
devices, check the level, measure L and R (sweep, MLS or noise), then
generate, apply and re-measure a curve. Every plot and verdict comes from the
tools' JSON reports.

The **EQ** tab stacks the best-fit auto-EQ, an ISO graphic EQ (10/15/31
bands) and your own filters (any of Equalizer APO's: peaking, shelves, LP/HP
up to 48 dB/oct, band-pass, notch, all-pass) into one Equalizer APO config.

Safety:

- Nothing plays at startup or without a confirmation.
- The level starts at −30 dBFS and is capped at −6 dBFS.
- `config.txt` is only changed through a backed-up test session (`Include:
  live_test.txt`).

The operator checklist is [`GUI_LIVE_TESTS.md`](GUI_LIVE_TESTS.md).

### Python CurveGen

```bash
cd CurveGen
pip install -e ".[dev]"
eq-curvegen --help
```

---

## Quick Start (Linux)

```bash
# 1. Start the daemon (will attach to PipeWire)
./build/eq-daemon &

# 2. Generate a room-correction preset from a measurement
eq-curvegen measure --input my_room.wav --output my_preset.json --harman

# 2b. (optional) Validate the curve visually: recorded input, generated
#     curve, mathematically-expected output, and (if you have it) a
#     second real post-correction measurement -- each as both FFT and
#     1/3-octave (CPB) views.
eq-curvegen visualize --input my_room.wav --output validation_report.png

# 3. Launch the GUI
cd GUI && dotnet run

# 4. In the GUI: "Open Preset" → my_preset.json
#    Or click "Room Correction" to run CurveGen from inside the GUI.
```

## Quick Start (Windows, without Equalizer APO)

eq-daemon equalises what plays to a virtual cable and renders it to your
DAC ([`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) L7: within 0.1 dB of the
model, no glitch in 10 minutes).

1. Install a virtual cable (VB-CABLE) and make **CABLE Input** the Windows
   default output.
2. `.\build.ps1`, then start `dist\GUI\EqualizerGUI.exe`.
3. **Measure & Test**: output device **CABLE Input**, engine **eq-daemon**,
   **eq-daemon renders to** your DAC. Measure, generate and apply a curve
   (or build one on the **EQ** tab and **Apply to eq-daemon**).
4. Tick **Start eq-daemon at sign-in**: from then on it starts with the
   last curve you applied.

By hand: `dist\bin\eq-daemon.exe --source "CABLE Input" --sink "<DAC>"
[--preset curve.json]`, and `eq-curvegen send --preset curve.json` (then
`set_enabled true`, as `send` leaves a bypassed daemon bypassed).

## Windows: the in-repo APO for everyday use

The project's own APO runs inside the Windows audio engine, with no virtual
cable and no extra buffer. `installer\install_apo.ps1` installs it on one
playback device and leaves it there across reboots;
`installer\uninstall_apo.ps1` puts everything back.

```powershell
.\build.ps1                                         # dist\apo\Equalizer.dll
.\installer\install_apo.ps1 -List                   # devices, read-only
.\installer\install_apo.ps1 -Device "Speakers" -DryRun
Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File "<repo>\installer\install_apo.ps1" -Device "Speakers"'
```

It copies the DLL to `C:\Program Files\SystemEqualizer\`, registers it,
sets the device's stream-effect slot (`{d04e05a6-...},5`) to our CLSID (the
key's values saved first, under `%ProgramData%\SystemEqualizer\install\`),
lets local users write `%ProgramData%\SystemEqualizer\` and restarts
Windows Audio. Windows loads an unsigned APO only with
`DisableProtectedAudioDG = 1`; if it is not set already (Equalizer APO's
installer sets it), the script stops unless given
`-AllowUnprotectedAudioDG`, and the uninstaller puts the old value back.
Whatever held the slot before (a vendor effect, Equalizer APO) is off until
uninstall. The curve is `%ProgramData%\SystemEqualizer\apo_preset.json`:
the GUI's **EQ** tab writes it (**Apply to Windows APO**); without it the
APO plays its built-in default curve. `Equalizer\tests\live\host_l4.ps1`
is the measured test of the same install, which undoes itself.

## Offline validation via Equalizer APO

The in-repo Windows APO and daemon both have known gaps that make them
unsuitable, today, for validating the curve-generation math against real
playback (see [`ARCHITECTURE.md` §7.1–§7.3](ARCHITECTURE.md#7-known-issues-and-discrepancies)).
As a workaround, `eq-curvegen eqapo` writes the same generated curve as an
[Equalizer APO](https://equalizerapo.com) config file instead of this
project's own JSON preset format:

```bash
eq-curvegen eqapo --input my_room.wav --output my_curve.txt --harman
```

Instead of flat or Harman you can aim for your own target (house) curve, a
text file of `Hz dB` lines in the format REW uses (`measure`, `eqapo`,
`autoeq` and `visualize` all take it; the GUI has a picker in Measure & Test):

```bash
eq-curvegen eqapo --input my_room.wav --ir --target house_curve.txt --output my_curve.txt
```

By default this is a **best-fit auto-EQ**: the solver chooses each filter's
centre frequency, Q and gain (`--mode parametric`, `--filters` caps the count).
`--mode graphic` writes ten filters on the fixed ISO band centres at a shared
Q instead — the shape `DSP::Equalizer10Band` can apply:

```bash
eq-curvegen eqapo --input my_room.wav --ir --filters 8 --output my_curve.txt
eq-curvegen eqapo --input my_room.wav --ir --mode graphic --output my_graphic_curve.txt
```

That fits real defects far better — a narrow room mode at 90 Hz that the fixed
grid leaves 6.7 dB out is corrected to 0.6 dB by a single filter — but the
result needs free centre frequencies and Qs. Equalizer APO applies it, and
so does this project's own daemon, which runs any list of up to 128 of
Equalizer APO's biquads (`DSP::FilterBank`). Write it as a filter preset and send it:

```bash
eq-curvegen layers --project eq.json --preset engine.json
eq-curvegen send --preset engine.json        # set_preamp + set_filters
```

`measure`'s JSON preset is still the 10-band graphic one. See
[`ARCHITECTURE.md` §6](ARCHITECTURE.md#6-curvegen-curvegen).

The in-repo Windows APO takes the same preset from a file instead of a
socket: copy it to `%ProgramData%\SystemEqualizer\apo_preset.json` (or press
the GUI EQ tab's **Apply to Windows APO**) and the
APO picks it up within about a second, while audio plays; delete the file
for the built-in curve. A curve layer's FIR must be designed at the
endpoint's mix rate (`eq-curvegen import --sample-rate`, or the project's
`sample_rate`), or the APO refuses the file. Anyone who can write that
folder sets the EQ every user hears; see
[`ARCHITECTURE.md` §3](ARCHITECTURE.md#3-windows-apo-equalizer).

### Layered EQ: auto-EQ + ISO graphic EQ + your own filters

For tuning by ear on top of the correction, CurveGen keeps an **EQ project**
(JSON, `curvegen/layers.py`) with four layers, combined into one Equalizer
APO config with a single auto preamp:

1. **Auto-EQ** — the best-fit correction above, fitted to a measurement.
2. **Graphic EQ** — ISO bands, selectable 10 (1/1-octave), 15 (2/3-octave) or
   31 (1/3-octave, the default), ±12 dB each.
3. **User parametric EQ** — your own filters: `PK`, `LSC` / `HSC`, corner
   shelves `LS` / `HS` with a slope, `LP` / `HP` up to 48 dB/oct, `BP`, `NO`,
   `AP`, written in Equalizer APO's own spelling.
4. **Curve** — any shape, as frequency / gain points (a REW-style `Hz dB`
   file, or typed in the GUI). Equalizer APO gets it as a `GraphicEQ` line,
   this project's daemon as a minimum-phase FIR.

```bash
eq-curvegen autoeq --ir room_L.wav --mic-cal umik.txt --project eq.json --eqapo eq.txt --json plot.json
eq-curvegen layers --project eq.json --bands 15 --eqapo eq.txt     # after editing eq.json
eq-curvegen layers --project eq.json --curve my_curve.txt --eqapo eq.txt --preset engine.json
```

Re-running `autoeq` on an existing project replaces only the auto layer; your
graphic and parametric settings stay. `--json` writes a plot report (each
layer, their sum, measured and predicted response) that the GUI draws.

`autoeq --mode hybrid` splits the correction the other way: at most four wide
bells (Q 0.4 to 1.4) for the broad shape, and the precise rest (room modes)
as curve points that this project's engine runs in its FIR and Equalizer APO
as a second `GraphicEQ` line. `--fir-max-hz 300` keeps the precise part to
the bass, where a correction holds across the listening area. It is not the
default yet: it has not been measured in a room
([`ARCHITECTURE.md` §6.4](ARCHITECTURE.md#64-filter-realization-biquads-fir-and-phase)).
`--mode fir` puts the whole correction in that FIR, narrow notches left
alone; `--mode inverse` flips the measured response itself, every dip
filled (`--fit-smoothing none`: unsmoothed). `--correct-range 20 300`
corrects only that range (the GUI's default) and leaves the rest at 0 dB.

An EQ you already have comes in with `import`: an Equalizer APO config, or a
Room EQ Wizard filter-settings text file (first line `Filter Settings file`). Its
filters join the user layer and its `GraphicEQ` the curve layer, read by
Equalizer APO's own rules. A file with a different EQ per speaker needs
`--channel L` or `R`, since a project is one curve. Anything a project
cannot hold (`Delay`, `Convolution`, ...) refuses the whole file and the
project is left alone.

```bash
eq-curvegen import --input rew_filters.txt --project eq.json --eqapo eq.txt --preset engine.json
eq-curvegen import --input "C:/Program Files/EqualizerAPO/config/config.txt" --channel L --project eq.json
```

### Measurement methods

Every method produces an impulse response, so all of the above works with any
of them: the **log sweep** (`tools/sweep.py`), **MLS** (the default) and
**two-channel pink or white noise** (H1, with coherence) in
`curvegen/excitation.py`, plus a comparison that overlays them. See
[`curvegen-tools.md`](curvegen-tools.md).

### Per-channel (left/right) correction

Speakers rarely sit in symmetric positions, so they rarely need the same
curve. Measure each speaker on its own — the capture tooling can play the
sweep through one channel at a time:

```bash
cd CurveGen/tools && python capture.py --channels L,R --prefix room
```

then generate one correction per channel:

```bash
eq-curvegen eqapo --channel-input L=room_L.wav --channel-input R=room_R.wav \
                  --ir --mode parametric --output my_curve.txt
```

That writes a `Channel:` block per speaker. If you already have one
multichannel measurement file, `--input room.wav --channels L,R` splits it
instead. Add `--match-channels` to also trim level differences *between*
speakers — off by default, because with a single microphone a measured
imbalance is often the mic's position rather than the speakers. See
[`ARCHITECTURE.md` §6](ARCHITECTURE.md#6-curvegen-curvegen).

On Linux the same per-speaker correction can go to `eq-daemon` instead: add
`--preset engine.json` and load it with `eq-curvegen send --preset
engine.json`. Each filter is limited to its speaker and the level trims
become per-channel gains (`set_filters`; see
[`ipc_protocol.md`](ipc_protocol.md)).

Then install Equalizer APO and either paste `my_curve.txt`'s contents into
its `config.txt`, or reference it with an `Include: <path>` line. See
[`ARCHITECTURE.md` §6](ARCHITECTURE.md#6-curvegen-curvegen) for why this
exists as a separate path rather than an extension of `measure`.

---

## IPC Protocol

The daemon exposes a JSON-line socket at `/tmp/eq-daemon.sock` (Linux) or
`\\.\pipe\eq-daemon` (Windows, future).  See [`ipc_protocol.md`](ipc_protocol.md).

## Preset Format

EQ presets are JSON files conforming to [`shared/preset_schema.json`](../../shared/preset_schema.json).

## Diagrams

[`docs/diagrams/dsp_execution_pipeline.svg`](../diagrams/dsp_execution_pipeline.svg) and
[`docs/diagrams/curvegen_data_flow_pipeline.svg`](../diagrams/curvegen_data_flow_pipeline.svg)
show the actual execution order through the DSP and CurveGen modules --
see [`ARCHITECTURE.md`](ARCHITECTURE.md#1-system-map) for the walkthrough.

## Visualization

`eq-curvegen visualize` renders a 4-panel report (recorded input, curve
generated, expected output, recorded output) with both an FFT and a
1/3-octave (CPB) view per panel, so a generated correction curve can be
sanity-checked against real measurements without relying on this
project's own Windows APO/daemon (see `ARCHITECTURE.md` §7.1-7.3 for why
that path isn't trustworthy yet). The 4th panel is optional -- omit
`--recorded-output` if you haven't re-measured after applying the
correction. Measurement file formats other than this project's WAV
reader can be added via `curvegen/loaders.py`'s small plugin registry;
see `ARCHITECTURE.md` §6.1-6.2 for the full explanation.

---

## Testing

```bash
# C++ (DSP core, daemon protocol/state, and the Windows-independent parts of
# the APO project — all build without PipeWire or a Windows toolchain installed)
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j$(nproc)
ctest --test-dir build --output-on-failure

# Python (CurveGen)
cd CurveGen && pip install -e ".[dev]" && pytest tests/ -v

# Windows-only: COM/registry behavior for the APO DLL (build in Visual Studio)
# Equalizer/tests/EqualizerRegistryUtilTests.vcxproj
# Equalizer/tests/EqualizerComExportsTests.vcxproj
```

For end-to-end verification — from a cold checkout through a real acoustic
room-correction loop — follow [`TEST_PLAN.md`](TEST_PLAN.md);
[`TEST_RESULTS.md`](TEST_RESULTS.md) records what actually happened when it was
run, including the measured convergence (RMS deviation 4.19 → 0.90 dB over two
passes) and the defects the run exposed. Sweep capture and deconvolution
tooling for that loop lives in [`CurveGen/tools/`](../../CurveGen/tools).

See [`ARCHITECTURE.md`](ARCHITECTURE.md#9-testing-strategy-whats-covered-what-isnt)
for exactly what's covered and what isn't. The GUI's live-test and EQ-layer
view models and services are tested in `GUI.Tests` (`dotnet test GUI.Tests`,
against a fake process runner — no tool starts, nothing plays); its original
Equalizer tab is not. The Windows APO/WASAPI paths are now partially covered (the
gain/EQ/clamp math, the WASAPI backend's device matching and drift buffer,
the named-pipe IPC, and COM/registry behavior each have tests) but
`DllRegisterServer`/`DllUnregisterServer` and the WASAPI backend's live
streams are not (`LIVE_TEST_PLAN.md` L7); the PipeWire backend is tested in
the `eq-linux` VM (L5).

---

## Project Structure

```
Equalizer/
├── build.ps1               # Windows: everything into dist\ (-Test, -Clean)
├── CMakeLists.txt          # Root build (DSP lib + daemon + WavEqTest)
├── DSP/                    # Platform-agnostic biquads, FilterBank (≤128 filters), FIR (C++)
│   ├── PartitionedConvolver.{h,cpp} # Partitioned FFT convolution: the FIR stage (up to 65536 taps)
│   └── OverlapAdd.{h,cpp}  # Single-block FFT convolution, kept as its test reference
├── daemon/                 # Cross-platform audio daemon (C++)
│   ├── main.cpp
│   ├── eq_state.h          # Lock-free RT↔non-RT state
│   ├── audio_backend.h     # Abstract backend interface
│   ├── ipc_server.{h,cpp}  # JSON-line server: Unix socket / Windows named pipe
│   ├── pipewire_backend.{h,cpp}  # Linux PipeWire filter
│   ├── wasapi_backend.{h,cpp}    # Windows: capture one output's loopback -> EQ -> render to another
│   └── drift_buffer.h      # FIFO between the two WASAPI clocks
├── GUI/                    # Avalonia C# GUI
│   ├── GUI.csproj
│   ├── Views/
│   │   ├── MainWindow.axaml    # Tabs: Equalizer / Measure & Test / EQ
│   │   ├── MeasureView.axaml   # Live tests (L2/L3) from buttons
│   │   ├── EqLayersView.axaml  # Auto-EQ + ISO graphic + user filters
│   │   ├── PlotView.cs         # Draws a tool report's plots; PNG export
│   │   └── EqCurveView.cs      # Custom curve canvas
│   ├── ViewModels/             # MainViewModel, MeasureViewModel, EqLayersViewModel
│   ├── Models/                 # LiveTestReport (report JSON), EqProject (layers JSON)
│   └── Services/               # IpcClient, LiveTestService, EqApoSession, ResultsStore, ProcessRunner
├── GUI.Tests/              # xUnit tests for the GUI (fake process runner, temp folders)
├── CurveGen/               # Python acoustic curve generator
│   ├── pyproject.toml
│   └── curvegen/
│       ├── measurement.py  # WAV loading, PSD, smoothing
│       ├── excitation.py   # MLS + two-channel pink/white noise (H1) -> IR; method comparison
│       ├── flatten.py      # Graphic solver: gains on a fixed 10-band grid
│       ├── layers.py       # EQ project: auto-EQ + ISO graphic (10/15/31) + user filters + curve -> one APO config
│       ├── filters.py      # The filter types: Equalizer APO's biquads, corner shelves, Butterworth LP/HP; its Filter syntax
│       ├── parametric.py   # Parametric solver: picks Fc, Q and gain per filter
│       ├── channels.py     # Channel layouts + per-channel curve containers
│       ├── response.py     # Biquad cascade response model
│       ├── export.py       # JSON preset write/read
│       ├── loaders.py      # Pluggable measurement-file loader registry
│       ├── visualize.py    # 4-stage FFT+CPB validation report builder
│       ├── eqapo_export.py   # Equalizer APO config export (offline validation)
│       └── cli.py          # measure / eqapo / autoeq / layers / visualize / plot / send
├── Equalizer/              # Windows APO DLL (existing)
│   ├── ApoDsp.{h,cpp}      # Per-block gain/EQ/clamp math (cross-platform, unit tested)
│   ├── RegistryUtil.{h,cpp} # Registry helpers behind Dll(Un)RegisterServer (Windows-only, unit tested)
│   └── tests/              # BandEqualizer/ApoDsp tests (CMake) + COM/registry tests (Windows-only .vcxproj)
├── docs/
│   ├── en/                 # This documentation (English)
│   ├── pl/                 # The same, in Polish
│   └── diagrams/
├── installer/              # install_apo.ps1 / uninstall_apo.ps1 (the in-repo APO, for everyday use); INF files
├── shared/
│   └── preset_schema.json  # JSON Schema for preset files
├── Tools/WavEqTest.cpp     # Standalone WAV processor
└── vm/                     # Disposable test VMs (see vm.md)
```

---

*Author: Krzysztof Tarka · 2026*
