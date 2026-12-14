# CLAUDE.md
This file gives Claude (and other AI coding agents) the context needed to work in this repo. Keep it up to date as the project evolves — treat it like code review feedback the next session shouldn't have to re-learn.

## Project overview

System Equalizer is a cross-platform, system-level audio equalizer with a room-correction module. It has three cooperating pieces plus a legacy Windows hook:

| Module | Path | Language | Purpose |
|---|---|---|---|
| DSP core / daemon | `DSP/`, `daemon/` | C++17 | Real-time audio processing, IPC server |
| GUI | `GUI/` | C# / Avalonia | 10-band sliders, "Measure & Test" (L2/L3 live tests) and "EQ" (layered project) tabs |
| CurveGen | `CurveGen/` | Python 3.11+ | Room-correction curve generation from measurements; live-test tools |
| APO DLL (Windows) | `Equalizer/` | C++ | The in-repo Windows Audio Processing Object: runs `DSP::EqPipeline`, reads `apo_preset.json` |

On Linux, the daemon runs as a PipeWire filter node. On Windows it runs as a WASAPI loopback-capture -> render bridge (`daemon/wasapi_backend.cpp`): what plays on one output (the source, e.g. a virtual cable) is equalised and rendered to another (the DAC). Both use the same `DSP::EqPipeline` and the same JSON-line IPC (Unix socket / named pipe `\\.\pipe\eq-daemon`).

The project goal is creating of audio processing sopftware that would allow for automated room correction curve generation, applying it and refining, in one swift package.
It is targeted for audiophiles and music enjoyers that want to enhance their music listening experience. 

For deeper architectural context (data flow, RT-safety model, IPC protocol, known gaps), see [`docs/en/ARCHITECTURE.md`](docs/en/ARCHITECTURE.md).

## Repository map

```
Equalizer/
├── build.ps1               # Windows: .venv + CMake + Equalizer.dll + GUI publish into dist\ (-Test runs every suite)
├── CMakeLists.txt          # Root build: DSP lib + daemon + WavEqTest
├── DSP/                    # Platform-agnostic DSP (C++), the `dsp` static library
│   ├── FilterBank.{h,cpp}  # The IIR engine every host runs: up to 128 biquads (Equalizer APO's 8 types), double, RT-safe swap
│   ├── EqPipeline.{h,cpp}  # FIR (PartitionedConvolver) then FilterBank; what the PipeWire backend and the APO drive
│   ├── PresetFile.{h,cpp}  # Strict JSON reader for preset_schema.json v1/v2 (the APO's preset file)
│   ├── PartitionedConvolver.{h,cpp} # Uniformly partitioned overlap-add FFT convolution: the FIR stage of EqPipeline (up to 65536 taps)
│   ├── PartitionedConvolverOls.{h,cpp} # The same, overlap-save: a proof of concept, not in the signal path; tested by the same file
│   ├── OverlapAdd.{h,cpp}  # Single-block FFT convolution; the reference PartitionedConvolver is tested against
│   ├── Biquad.{h,cpp}, Equalizer10Band.{h,inline.h} # The old float 10-band engine FilterBank replaced; still
│   │                        # built and tested (dsp_tests), BandCount used by SetBandsPeaking; response.py mirrors Biquad
│   └── tests/              # One executable per class (own CHECK / RUN_TEST macros, no test framework), all in ctest
├── daemon/                 # Cross-platform audio daemon (C++)
│   ├── main.cpp            # eq-daemon entry: backend + IPC server
│   ├── eq_state.h          # Lock-free RT <-> non-RT state
│   ├── audio_backend.h     # Abstract backend interface
│   ├── ipc_server.{h,cpp}  # JSON-line server: Unix socket (POSIX), named pipe (Windows)
│   ├── pipewire_backend.{h,cpp}
│   ├── wasapi_backend.{h,cpp} # Windows: loopback/input capture -> EqPipeline -> render; --list-devices
│   ├── drift_buffer.h      # FIFO between the capture and render clocks (target fill, drop / silence)
│   └── tests/              # eq_state, drift_buffer anywhere; ipc_server POSIX; ipc_pipe, wasapi_backend Windows
├── GUI/                    # Avalonia C# GUI (MVVM: Views / ViewModels / Services)
│   ├── Views/MainWindow.axaml   # Tabs: "Equalizer" (10 sliders, EqCurveView, KnobControl), "Measure & Test", "EQ"
│   ├── Views/MeasureView.axaml  # "Measure & Test" tab: L2/L3 live tests from buttons
│   ├── Views/EqLayersView.axaml # "EQ" tab: auto-EQ + ISO graphic + user filters + curve points (curvegen/layers.py)
│   ├── Views/PlotView.cs        # Draws any tool report's plots (no plotting package); PNG export
│   ├── ViewModels/              # MainViewModel (sliders, eq-curvegen measure), MeasureViewModel, EqLayersViewModel
│   ├── Models/LiveTestReport.cs # The "eq-livetest-report/1" JSON every tool writes with --json
│   ├── Models/EqProject.cs      # EQ project JSON, edited in place (unknown keys kept; GUI state under "gui")
│   ├── Models/EnginePreset.cs   # Version-2 filter preset (layers --preset) the EQ tab sends to eq-daemon / the in-repo APO
│   └── Services/                # LiveTestService (tool calls), EqApoSession (config.txt backup +
│                                # Include: live_test.txt), ResultsStore (timestamped run folders), ProcessRunner,
│                                # ApoPresetFile (the in-repo APO's apo_preset.json: install / remove, never delete),
│                                # ApoSession (that file saved aside / flat / restored: the Windows APO engine's session),
│                                # IpcClient (IDaemonClient: eq-daemon's JSON lines), DialogService,
│                                # LiveTestSettings (+ LiveTestSafety level caps, ToolLocator)
│                                # DaemonHost (IDaemonHost: start / stop eq-daemon), DaemonApply (a preset to the daemon),
│                                # DaemonAutostart (IAutostart: the HKCU Run key)
├── GUI.Tests/              # xUnit: view models + services against TestSupport's FakeRunner / FakeDaemon /
│                            # FakeDialogs and a TempDir per test (nothing plays, no real tool starts)
├── CurveGen/                # Python acoustic curve generator (package eq-curvegen, pyproject.toml)
│   ├── curvegen/
│   │   ├── measurement.py  # WAV / impulse-response loading, PSD, fractional + variable smoothing, mic calibration
│   │   ├── loaders.py      # Measurement-format registry (only WAV today)
│   │   ├── excitation.py   # MLS + two-channel pink/white noise (H1) -> IR; method comparison
│   │   ├── flatten.py      # Graphic solver (gains on a fixed 10-band grid), passband / roll-off, target curve
│   │   ├── layers.py       # EQ project: auto-EQ + ISO graphic (10/15/31) + user filters + curve points -> one APO config
│   │   ├── eqapo_export.py # Equalizer APO config writer (`eqapo`): filter lines, Preamp, per-channel blocks, `_format_hz`
│   │   ├── eqapo_import.py # Equalizer APO config / REW filter export -> an EQ project's user + curve layers
│   │   ├── filters.py      # Filter types: the engine's 8 biquads, corner shelves LS/HS, Butterworth LP/HP; Equalizer APO's Filter syntax both ways
│   │   ├── fir.py          # The curve layer: log-f interpolation (= GraphicEQ) and its minimum-phase FIR for set_fir
│   │   ├── target.py       # Target / house curve ('Hz dB' file, REW format) the auto-EQ aims for instead of flat
│   │   ├── parametric.py   # Parametric solver: chooses Fc, Q and gain (and LSC / HSC shelves) per filter
│   │   ├── channels.py     # Channel layouts + per-channel curve containers
│   │   ├── response.py     # Biquad cascade response model (mirrors DSP/Biquad.cpp)
│   │   ├── export.py       # JSON preset write/read (v1 bands, v2 filters / channel gains / FIR)
│   │   ├── daemon_ipc.py   # eq-daemon client (Unix socket / named pipe) for `send` and loopback.py --daemon
│   │   ├── visualize.py    # 4-stage validation report (visualize / plot)
│   │   └── cli.py          # measure / eqapo / autoeq / layers / import / visualize / plot / send
│   ├── tests/              # pytest, one file per module or defect (547 tests collected on 2026-12-09)
│   └── tools/              # Scripts, not part of the package (tests put tools/ on sys.path):
│                            # capture.py + sweep.py: sweep capture + Farina deconvolution (needs sounddevice);
│                            # (MLS / noise H1 deconvolution: curvegen/excitation.py);
│                            # loopback.py: digital check of the live audio engine (needs soundcard)
│                            # livetest.py: the L2/L3 steps the GUI runs (devices / level / capture /
│                            #   compare-methods / predict / compare / l2configs), each with a --json report
│                            # report.py: that report schema
├── Equalizer/               # Windows APO DLL (the in-repo APO)
│   ├── Equalizer.{h,cpp}   # The APO class: hand-written aggregatable IUnknown, EqPipeline m_eq, apo_preset.json watcher
│   ├── ComExports.cpp      # Class factory, DllGetClassObject / DllCanUnloadNow / Dll(Un)RegisterServer
│   ├── Diagnostics.h       # Opt-in file log (EQUALIZER_ENABLE_FILE_LOG)
│   ├── BandEqualizer.{h,cpp} # 10-band table: the APO's built-in default curve (ApplyDefaultCurve), Tools/WavEqTest
│   ├── ApoDsp.{h,cpp}      # Per-block gain/EQ/clamp math, extracted from APOProcess for testability (cross-platform)
│   ├── RegistryUtil.{h,cpp} # Registry helpers behind Dll(Un)RegisterServer, parameterized by root HKEY (Windows-only)
│   └── tests/              # test_band_equalizer.cpp / test_apo_dsp.cpp (CMake, cross-platform)
│                            # live/host_l4.ps1 (+ _restore): L4 on the real DC04U, elevated, self-undoing
│                            # test_registry_util.cpp / test_com_exports.cpp (Windows-only .vcxproj, in Equalizer.sln)
├── docs/
│   ├── en/                 # All documentation, English (README, ARCHITECTURE, test plans/results, ipc_protocol, vm, curvegen-tools, ...)
│   ├── pl/                 # The same files in Polish -- keep in step with en/
│   └── diagrams/           # SVGs the docs embed
├── installer/                # install_apo.ps1 / uninstall_apo.ps1: the in-repo APO on one device for everyday
│                            # use (backups under %ProgramData%\SystemEqualizer\install\); INF files
├── shared/
│   └── preset_schema.json  # JSON Schema for preset files
├── thesis/                 # The engineering thesis, Polish only: Pandoc markdown -> praca.docx + praca.pdf
│                            # (build.ps1; Pandoc + Tectonic); title/ is gitignored (personal data); thesis/README.md
├── Tools/WavEqTest.cpp     # Standalone WAV processor
└── vm/                      # Disposable VirtualBox test VMs (see docs/en/vm.md)
    ├── linux/              # eq-linux: build + ctest + pytest + daemon in a live PipeWire graph (L5)
    └── windows/            # eq-win: Equalizer APO + in-repo APO in audiodg, measured by WASAPI loopback (L2, L4)
```

## Build & test commands

### C++ daemon + DSP (Linux)
```bash
sudo apt install cmake libpipewire-0.3-dev
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j$(nproc)
ctest --test-dir build --output-on-failure
```

### Everything on Windows: `build.ps1`
```powershell
.\build.ps1 -Test     # .venv, build\msvc (CMake), Equalizer.dll, GUI -> dist\, then every test suite
```
It loads Visual Studio's environment itself (vswhere + vcvars64, CMake/Ninja
from VS when not on PATH), needs no admin, and never registers the APO or
touches audio settings; `-Clean` deletes only `build\msvc\` and `dist\`.
`dist\` must stay in the repo: the GUI finds CurveGen and `.venv` by walking
up from its folder (`ToolLocator`). Add any new build output or test suite
here too.

### C++ APO DLL (Windows)
Open `Equalizer.sln` in Visual Studio, build **Equalizer** project (Release|x64).
For the COM/registry unit tests, build and run the **EqualizerRegistryUtilTests**
and **EqualizerComExportsTests** projects in the same solution (Windows-only —
they need real COM/Win32 registry headers, so they can't build via the CMake
path above).

### GUI (.NET 8 SDK required)
```bash
cd GUI
dotnet run                    # dev
dotnet publish -c Release     # production build
dotnet test ../GUI.Tests      # fake process runner + temp folders; never plays audio
```
The Measure & Test / EQ tabs never play anything without a click and a
confirmation, start at −30 dBFS (capped at −3), and touch Equalizer APO's
`config.txt` only through `EqApoSession` (backup + `Include: live_test.txt`),
and the in-repo APO's `apo_preset.json` only through `ApoPresetFile` (the old
file moved into the run folder; settings' `ApoPresetPath` points tests at a
temp dir).
`GUI.Tests` pins all of that — keep it so. Tests must not start real tools or
use the real Equalizer APO folder: point settings at a temp dir. One test runs
the real `eq-curvegen` offline when `EQGUI_PYTHON` and `EQGUI_CURVEGEN` are set.
Operator checklist: [`docs/en/GUI_LIVE_TESTS.md`](docs/en/GUI_LIVE_TESTS.md).

### CurveGen (Python)
```bash
cd CurveGen
pip install -e ".[dev]"
pytest tests/ -v
eq-curvegen --help
```

## Conventions

- C++: standard is C++17 (per CMakeLists.txt; the `.vcxproj` files set it
  explicitly, see gotchas). DSP code lives in `namespace DSP`, the daemon in
  `namespace eq`. Tests are plain executables with their own `CHECK` /
  `CHECK_NEAR` / `RUN_TEST` macros (no gtest/Catch2), named for the behaviour
  they pin (`LowCornerAtHighRate_IsAccurate`); register every new one with
  `add_test` so ctest and `build.ps1 -Test` run it.
- C#: .NET 8, Avalonia 11.1 with ReactiveUI (`ReactiveObject`,
  `RaiseAndSetIfChanged`), `x:DataType` in the `.axaml` -- which does *not*
  make `{Binding}` compiled here (no `AvaloniaUseCompiledBindingsByDefault`):
  a cast like `$parent[ItemsControl].((vm:X)DataContext)` inside a
  `DataTemplate` must be a `{CompiledBinding}`, or the reflection binder
  cannot resolve `vm:` and the app crashes when the first row is drawn (the
  EQ tab did, on any project with a user filter or curve point).
  `Nullable` and `ImplicitUsings` enabled; file-scoped namespaces
  (`EqualizerGUI.*`); `sealed` classes by default. No DI container: services
  come in through constructor parameters with real defaults
  (`MeasureViewModel(IDialogService, IProcessRunner? runner = null,
  Action<Action>? post = null, string? settingsPath = null)`) or settable
  factories (`EqLayersViewModel.DaemonFactory`), so tests pass fakes and the
  app passes nothing. Anything that starts a process, talks to the daemon or
  shows a dialog goes behind an interface (`IProcessRunner`, `IDaemonClient`,
  `IDialogService`). The GUI never parses tool text: Python tools write a
  `--json` report (`Models/LiveTestReport.cs`), and project / preset JSON is
  edited as `JsonObject` so unknown keys survive. Tests: xUnit in `GUI.Tests/`
  (beside `GUI/`, not inside it — `GUI.csproj` compiles every `*.cs` under its
  folder), with `FakeRunner` / `FakeDaemon` / `FakeDialogs` / `TempDir` from
  `TestSupport.cs`. A test never starts a real tool, plays audio, or touches
  the real Equalizer APO folder or `%ProgramData%` preset: point
  `LiveTestSettings` paths (`EqApoConfigDir`, `ApoPresetPath`, ...) at a
  `TempDir`.
- Python: 3.11+, package `eq-curvegen` (`CurveGen/pyproject.toml`, version
  1.0.0; numpy, scipy, jsonschema; matplotlib only for plots), console script
  `eq-curvegen = curvegen.cli:main`. Every module opens with a long docstring
  explaining *why* (sources, formulas, the defect it fixes); library modules
  use `from __future__ import annotations` and type hints on public functions
  (numpy arrays, `Tuple[...]` and quoted `"list[str]"` both occur). Vectorised
  numpy, scipy for signal / optimisation; `@dataclass` for result containers.
  `curvegen/` is the importable library with no audio-device dependency;
  `CurveGen/tools/` are standalone scripts that touch devices (sounddevice /
  soundcard imported lazily inside the functions that need them) and are not
  in the package — tests put `tools/` on `sys.path`. CLI: one `cmd_<name>(args)
  -> int` per subcommand, registered with `sub.add_parser` in `main()` and
  dispatched through a dict; the return value is the exit code. Tools the GUI
  drives use exit codes 0 pass / 1 fail / 2 error, print `PROGRESS ...` lines,
  and write their report with `--json PATH`. Printed output stays ASCII (see
  gotchas). Tests: pytest in `CurveGen/tests/`, one file per module or per
  defect, synthetic signals generated in the test rather than committed WAVs
  (`.gitignore` excludes WAV fixtures); a fixed bug gets a test that fails on
  the old code.
- Commit messages: one long, dense subject line and usually no body — not
  imperative-mood-with-tags. Start with the area (`CurveGen:`, `DSP:`, `GUI:`,
  `APO:`, `DSP + daemon:`, `vm/windows:`, `docs:`, `TEST_RESULTS run N`,
  `CLAUDE.md:`) or the feature, then say what changed, why (the defect, often
  with the measured number that exposed it), the before/after numbers, the
  tests added or changed, and which docs were updated ("ARCHITECTURE 6 EN +
  PL, CLAUDE.md"). `--` and `;` separate clauses. Code, its tests and its docs
  may go in one commit or in a run of commits per area (CurveGen, then GUI,
  then vm, then `docs: ... -- EN + PL`). Merge commits are GitHub's own
  "Merge pull request #N from tarka1939/claude/<topic>". No attribution
  trailers: commits carry no `Co-Authored-By` or "Generated with" lines.
- RT-safety: code in the audio callback path (`DSP/`, `daemon` backends) must not allocate, lock, or block — see `ARCHITECTURE.md` for the RT-safety model before touching this path.

## Git workflow

This repo should be kept clean and current:

- Commit changes regularly with clear, scoped messages — avoid large, unrelated bundles.
- Work on a feature branch named `claude/<topic>` (e.g. `claude/autoeq-dips`,
  `claude/maya44-fixes`), never on `main`, and never push directly to `main`.
  The branch goes to GitHub as a pull request against `main` (`gh pr create`),
  and is merged there as a merge commit ("Merge pull request #N from ...").
- Push, open a PR or merge **only when the user explicitly approves that
  push or merge** — each one; an earlier approval does not carry over. Never
  push code that fails the build/test commands above.
- Before committing, run the relevant build/test command(s) from above for whatever module changed.
- Keep documentation in sync with code changes in the same commit where practical:
  - All docs live in `docs/en/` (English) and `docs/pl/` (Polish), same file
    names in both. **Change both in the same commit** — a Polish file that
    lags its English twin is worse than none. Only `CLAUDE.md` (Claude Code
    loads it from the root; English only) and a short landing `README.md`
    (GitHub shows it; links both languages) stay at the root, and `thesis/`
    (the diploma thesis) is Polish only and has no English twin; `vm/` and
    `CurveGen/tools/` keep one-line READMEs pointing into `docs/`.
  - `docs/*/README.md` — quick start, build instructions, project structure overview
  - `docs/*/ARCHITECTURE.md` — data flow, RT-safety model, IPC protocol, known gaps
  - `docs/*/ipc_protocol.md` — IPC command reference (update when the protocol changes)
  - `CLAUDE.md` (this file) — update when project structure, commands, or conventions change
- `.gitignore` already excludes build artifacts, WAV test fixtures, and IDE files — don't commit generated binaries (`*.exe`, `*.obj`, `*.dll`, `build/`, `bin/`, `obj/`, `x64/`).


## Key docs index

English paths below; every file has a Polish twin under `docs/pl/`.

- [`docs/en/README.md`](docs/en/README.md) — quick start, build, project structure
- [`docs/en/DOCUMENTATION.md`](docs/en/DOCUMENTATION.md) — the whole project in one
  file: a summary of every doc below, with links into them
- [`docs/en/ARCHITECTURE.md`](docs/en/ARCHITECTURE.md) — deep architecture reference
- [`docs/en/LOCAL_TEST_GUIDE.md`](docs/en/LOCAL_TEST_GUIDE.md) — Guide to conducting tests
- [`docs/en/TEST_PLAN.md`](docs/en/TEST_PLAN.md) — end-to-end verification procedure, cold
  checkout through a real acoustic room-correction loop (phases 0–5)
- [`docs/en/GUI_LIVE_TESTS.md`](docs/en/GUI_LIVE_TESTS.md) — operator checklist for running
  L2/L3 and the EQ layers from the GUI, with its safety rules
- [`docs/en/LIVE_TEST_PLAN.md`](docs/en/LIVE_TEST_PLAN.md) — verification against the running
  Windows audio engine (L0–L6): digital loopback first, then acoustic, then the
  in-repo APO and the Linux daemon. Its §1 and findings table record what is
  actually installed and active on the test machine — re-run L0 before
  trusting either.
- [`docs/en/TEST_RESULTS.md`](docs/en/TEST_RESULTS.md) — what happened when it was run, with
  the numbers. Read this before claiming any part of the system works.
- [`docs/en/vm.md`](docs/en/vm.md) — the disposable test VMs: what each one
  runs, the images and their checksums, disk/memory needs, how to build and
  run them.
- [`docs/en/REPORT_APO_INSTALL_ATTEMPTS.md`](docs/en/REPORT_APO_INSTALL_ATTEMPTS.md) — Description of past problems with installation of APO on Windows machine
- [`docs/en/ipc_protocol.md`](docs/en/ipc_protocol.md) — IPC command reference
- [`docs/en/curvegen-tools.md`](docs/en/curvegen-tools.md) — `CurveGen/tools/`:
  sweep capture and deconvolution, loopback, livetest.py and its `--json` reports, MLS / H1
- [`docs/en/report.md`](docs/en/report.md) — the January 2026 technical report
  (translated); historical, where it disagrees ARCHITECTURE / TEST_RESULTS win

## What to avoid / gotchas

- **FIXED — the APO's two-`s_eq` bug and zero default gain.** Historically
  `LockForProcess()` and `APOProcess()` each declared their own function-local
  `static DSP::Equalizer10Band s_eq;` — two *separate* objects sharing a name,
  so the configured curve was never the one processing audio — and
  `m_gain` defaulted to `0.0f` behind a `// 80% volume` comment, zeroing every
  sample. The EQ is now a member (`Equalizer::m_eq`) and `m_gain` defaults to
  `1.0f`. Keep it that way: **don't reintroduce a function-local `static` for
  DSP state here** (it is also process-wide shared state across instances —
  live since `u32MaxInstances` became unlimited, one instance per stream). Note
  `m_eq` brought a constraint the two separate statics did not have:
  `LockForProcess()`'s `m_eq.Prepare()` reallocates buffers `APOProcess()`
  reads, so **don't add on-the-fly reconfiguration here** without fencing the
  RT callback off — see the comment on the member and `ARCHITECTURE.md` §7.1.
  Pinned by
  `ApoProcess_AppliesTheCurveConfiguredByLockForProcess` in
  `Equalizer/tests/test_com_exports.cpp`, which drives the real
  `LockForProcess()` → `APOProcess()` path and asserts the default curve's
  +3 dB at 62 Hz is audible. `ARCHITECTURE.md` §7.1/§7.6 record the history.
- **The audio engine aggregates every APO — don't make `Equalizer` a WRL
  `RuntimeClass` again, and don't refuse aggregation.** audiodg calls
  `CreateInstance(pUnkOuter = its own object, IID_IUnknown)`. The class used
  to be a `RuntimeClass` (not aggregatable) and the factory returned
  `CLASS_E_NOAGGREGATION`, with a unit test pinning that as correct. So
  audiodg *loaded* `Equalizer.dll` and then ran the endpoint without it:
  bit-exact unprocessed audio, and every stream failing (`0x80040110`) with the
  APO in two slots (F17, `ARCHITECTURE.md` §7.7). `Equalizer` now implements
  `IUnknown` by hand (delegating outer face, non-delegating `InnerUnknown`) and
  counts itself in WRL's module for `DllCanUnloadNow()`. "audiodg loaded the
  DLL" proves nothing about processing; to see what the engine actually calls,
  build with `CL=/DEQUALIZER_ENABLE_FILE_LOG` — it logs every
  `QueryInterface` and APO call to `C:\driver\eq_apo.txt`, which must exist
  and be writable by audiodg (LocalService, write-restricted token: grant
  Everyone and `S-1-5-33`).
- **CurveGen band gains are solved against the cascade, not band by band —
  so a single gain value means nothing on its own.** `flatten.compute_correction`
  used to do `gain[i] = -measured(band_hz[i])`, which is wrong because the ten
  Q=1 bands overlap heavily (an octave wide, an octave apart); a correction at
  62 Hz drags 125 Hz with it. On real hardware that pushed an already-flat
  +1.40 dB band to -3.16 dB. `solve_cascade_gains` now solves the whole vector
  at once (bounded least-squares over a log grid, Gauss-Newton refined). Two
  consequences to keep in mind: **(1)** don't "sanity check" a curve by
  comparing one band's gain against the measured level at that frequency —
  they are not supposed to match, and on a flat room every band can read ~-1 dB
  legitimately; judge the *delivered* response via
  `response.evaluate_eq_response_db`. **(2)** `q` and `sample_rate` now change
  the gains, not just the auto-preamp headroom, so they must match what the
  playback chain actually applies. `solver="pointwise"` still selects the old
  behaviour, but only so tests can pin the defect. See `ARCHITECTURE.md` §6
  "The gain solver" and issue #3.
- **Per-channel correction: its config ordering is load-bearing, and the
  engine takes it only as a filter list.** `eq-curvegen eqapo --channels L,R`
  (or `--channel-input L=left.wav --channel-input R=right.wav`) emits a
  `Channel:` block per speaker. `Channel:` scopes **both** `Filter` and
  `Preamp`, so (1) the shared preamp must stay *before* the first `Channel:`
  line or it attenuates one speaker only, and (2) the file must end with
  `Channel: all` or the selection leaks into whatever the user `Include:`s
  next. Both are pinned by `tests/test_eqapo_multichannel.py`. With
  `--preset` the same correction goes to the daemon: each filter carries
  `"channels"` (`FilterSpec::channelMask`; the label's stream position, not
  the order given) and the trims are `"channel_gains_db"` (FilterBank's
  per-channel gains, at most 8, published with the filters and replaced with
  them). Still single-curve: `measure`'s version-1 preset, `set_bands`, the
  main window's sliders, the FIR stage, and an EQ project's layers.
- **The auto-EQ must not fill the speaker's own roll-off.** On the first
  live run (MAYA44 USB) it did: -33 dB at 20 Hz and -60 dB at 20 kHz became
  ten +12 dB bells at the two ends and a -56 dB preamp, a muted speaker.
  `flatten._target_curve` (every solver and the FIR residual) now fades the
  correction to 0 outside `flatten.passband` (`ROLLOFF_DB` below the mid
  band, with a 1/3-octave fade inside each edge) and caps the target's boost
  at `max_gain_db`. Don't build a target that bypasses it; `eqapo
  --rolloff-db 0` is the way to correct the whole range. Pinned by
  `tests/test_rolloff.py`, which fails on the old code with a -51.6 dB preamp.
  The auto-EQ (parametric) does not fade the target there: it fits the
  unfaded target with a 0 weight at each real roll-off edge
  (`flatten.passband_fit`), because a faded target is a cliff it spends a
  cancelling pair on (F23). It may also return LSC / HSC shelves
  (`ParametricCurve.types`): anything that turns its result into filters must
  read the type, not assume PK. Default 20 filters (`parametric.DEFAULT_FILTERS`,
  `EqLayersViewModel.DefaultAutoFilters`; 15 until 2026-12-08).
- **An IR's `<stem>.snr.json` is part of the measurement.** `capture.measure_take`
  records 2 s of silence before every take and writes the background noise
  against the signal next to the IR; `flatten.passband(valid_hz=)` then keeps
  every fit (all modes, `eqapo`, `measure`, `autoeq`; `--min-snr`, 0 = off)
  out of what was not 10 dB above the room. A copied or renamed IR without
  its sidecar is fitted as before, so noise can be "corrected" again. New
  code that finds the speaker's range must take `valid_hz`, not just the
  level rule. `tests/test_noise_floor.py`, `ARCHITECTURE.md` §6. Every
  take also keeps `<stem>.played.wav` (every output channel) /
  `<stem>.recorded.wav` (the mic's channel only, as the user asked), float32,
  `capture.write_signals`, and the level check and `loopback.py`
  theirs next to `--json`: a new tool that plays and records should too.
- **An acoustic take runs on two clocks, and MLS / noise need the drift
  taken out.** DAC and microphone differ by tens of ppm (-70 between the
  iBasso and the laptop mic, run 16); that smeared MLS 16-23 dB low above
  4 kHz. `capture.recover_ir` measures it (`excitation.timing`: PHAT window
  lags, a line fit, the first window searched within one MLS period) and
  undoes it (`undrift`: windowed sinc at the exact ratio -- not an FFT
  resample, whose 1/length steps are too coarse for H1) before `mls_ir` /
  `h1_ir`. A window far off the line is a dropped buffer, not drift: the
  take is played again (`TAKE_ATTEMPTS`). A new method or tool that
  analyses a recording against what was played must go through the same
  path. The sweep is left as it is (drift only shifts it in frequency).
- **Channel level imbalance is a gain, not a filter, and is off by default.**
  `--match-channels` trims louder channels down to the quietest via a `Preamp`
  line inside each channel block. Don't try to implement it by referencing the
  channels' target curves to a shared level — that cannot work:
  `flatten._target_curve` is invariant to a constant offset and
  `parametric.solve_parametric_filters` projects constants out of its residual
  by design. It is off by default because a single mic is rarely equidistant
  from both speakers, so a measured imbalance is often geometry rather than the
  speakers, and "correcting" it moves the stereo image permanently.
- **A parametric curve goes to Equalizer APO or, as a filter list, to the
  daemon — nowhere else.** `curvegen/parametric.py` chooses each filter's
  centre frequency and Q, not just its gain. Since 2026-11-28 the engine is
  widened: `DSP::FilterBank` runs any list of up to 128 PK/LSC/HSC/LP/HP/BP/NO/AP filters,
  the daemon takes it as `set_filters`, the preset schema has a version 2
  (`filters`), and `layers --preset` / `autoeq --preset` write it for `send`
  and the GUI's **Apply to eq-daemon**. What did *not* widen: `measure` and
  its version-1 preset (10 bands, one Q), the main window's ten sliders and
  `set_bands`. The Windows APO takes the same version-2 preset, from
  `%ProgramData%\SystemEqualizer\apo_preset.json` (see the preset-watcher entry below).
  Parametric (best-fit auto-EQ) is `eqapo`'s default, at the user's
  request. See issue #4 and `ARCHITECTURE.md` §2.4, §3 and §6.
- **The 128-filter limit lives in five places — change them together:**
  `DSP::FilterBank::kMaxFilters`, `eq::kMaxFilters` (`daemon/eq_state.h`,
  pinned to the first by a `static_assert` in `pipewire_backend.cpp`),
  `curvegen.export.MAX_FILTERS`, `maxItems` in `shared/preset_schema.json`,
  and `IpcClient.MaxFilters` in the GUI. Only the first two are checked
  against each other at build time.
- **The 65536-tap FIR limit lives in five places:** `EqState::kMaxFirTaps`
  (`daemon/eq_state.h`), `DSP::EnginePreset::kMaxFirTaps`
  (`DSP/PresetFile.h`; the APO sizes its FIR stage from it),
  `curvegen.fir.MAX_FIR_TAPS`, the `fir.taps` `maxItems` in
  `shared/preset_schema.json`, and `EnginePreset.MaxFirTaps` in the GUI.
  Nothing checks them against each other. Two things follow from its size:
  `IpcServer::kMaxLineBytes` (4 MiB) must hold a `set_fir` of that many
  numbers, and a `kMaxFirTaps` buffer is 256 KB, so keep it off the stack
  (`EqState::pending_ir` is a vector allocated once for that reason;
  Windows gives a thread 1 MB). What CurveGen *designs* is
  `curvegen.fir.DEFAULT_FIR_TAPS` (16384), a separate number. It was 4096
  until the FIR stage became `PartitionedConvolver`: `OverlapAdd`'s FFT
  grows with the limit, the partitioned engine's cost with the taps sent.
- **The APO's preset watcher may only use the publish-safe setters.**
  `Equalizer` reloads `apo_preset.json` on a watcher thread while
  `APOProcess()` runs, through `EqPipeline::SetFilters` / `SetBandsPeaking` /
  `SetImpulseResponse` / `ClearImpulseResponse` and the atomic `m_gain` —
  never `Prepare()`, which stays in `LockForProcess()` after
  `StopWatcher()`. Keep polls >= `kMinPollInterval` apart (two publishes
  inside one block reuse the slot being read). A refused file changes
  nothing, a FIR at another rate than the stream's is refused, and the COM
  tests point the default path at a temp folder in `main()` so a real
  `%ProgramData%` preset cannot change what they measure — keep that line.
  `ARCHITECTURE.md` §3.
- **A curve-layer FIR is only right at the rate it was designed for.** Taps
  carry no rate, so the version-2 preset's `"fir"` does, and `send` and the
  GUI's **Apply to eq-daemon** compare it with `get_state`'s `sample_rate`
  and send nothing on a mismatch. Don't drop that check. A *later* graph
  rate change is caught by the daemon: `set_fir` records the design rate
  (optional `"sample_rate"`, else the graph's), and the PipeWire backend,
  after re-`Prepare()`, replays the taps only at that rate; otherwise it
  clears the FIR, logs it, and `get_state` says `fir.dropped_for_rate`
  (`EqState::FirRateConflicts`). Don't go back to replaying them. The Equalizer APO side (`GraphicEQ:`) is
  rate-independent. Its interpolation, read from Equalizer APO's
  `GainIterator::gainAt` (dB linear in log-f, ends held), is what
  `fir.curve_db` models, but it has not been measured in `eq-win` yet.
- **Biquads vs FIR is a recorded decision, not an oversight — and not the
  intended end state.** Every layer is minimum-phase, so a long biquad chain
  has exactly the phase a minimum-phase FIR of the same magnitude would
  (pinned by `test_a_long_biquad_chain_has_exactly_the_minimum_phase_of_its_curve`);
  "too many biquads cause phase error" is not a reason to switch. The real
  differences are bass resolution (FIR length), latency (linear/mixed
  phase) and excess-phase correction. The user's intended default is a
  precise FIR plus IIR for shelves and wide bells. `autoeq --mode hybrid`
  is that (called `fir` until 2026-12-10, when the modes were renamed to
  do what they say; at most 4 bells, Q <= 1.4; the rest as `auto.residual.points`, which
  `layers.fir_points` sums with the curve layer into the one engine FIR and
  `render_eqapo` writes as a second `GraphicEQ:` line, not a
  `Convolution:` WAV, so `parse_eqapo` still models the config), but the
  default stays parametric until L2/L3 measure it. `--mode fir` and
  `--mode inverse` are the other end: no filters, the whole correction
  (the response flipped around the target, dead zones at 0 dB, boosts
  within `max_gain`, cuts to 24 dB) as those same residual points; `fir`
  at 1/12 octave with notches left alone, `inverse` at 1/24 with every dip
  filled (`--fit-smoothing none`, the raw response, is there to show why
  the others smooth). `--correct-range LO HI` (the GUI's **Correct**
  sliders, default 20-300 Hz) narrows `valid_hz`, so nothing outside is
  corrected while the fit is still judged everywhere; don't implement a
  range by narrowing `freq_range`, which only bounds Fc and the judged
  grid (a shelf inside it would change everything outside unseen). And
  `flatten.passband` must not end at a narrow dip: a fine (1/24) fit's
  data once ended the speaker at 3.8 kHz (run 16, room5). Fit
  smoothing is a setting (`--fit-smoothing N|var|none`, defaults per mode in
  `layers.MODE_SMOOTHING`), and the parametric solver keeps a filter that
  fills a dip of `MIN_DIP_DB` or more even below `MIN_IMPROVEMENT_DB` — so
  `--filters` is still a ceiling, not a count. FIR mode leaves narrow
  notches alone (`flatten.find_notches`, re-exported by `layers`;
  `--notch-depth`, 6 dB, <= 1/3 oct, passband only, listed in
  `auto.notches`), and parametric and inverse modes do when asked (`--notch-depth`,
  default 0 = off, `layers.MODE_NOTCH_DEPTH`); the layers report shades them
  and the dead zones as plot `"spans"`, which `PlotView` draws. The plan, in order, is in
  `ARCHITECTURE.md` §6.4 — keep it current when any step lands.
- **The room-acoustics limits on the auto-EQ are opt-in, and their numbers
  are synthetic.** `--transition-hz HZ` (suggested 300) holds peaking
  filters above the room's transition frequency to Q <= 2 and +3 dB of
  boost (Toole 3rd ed. 12.2.3 / 13.2.3); `--notch-depth` in parametric mode
  skips narrow dips (13.1). With the limit on, `solve_parametric_filters`
  optimises Q and gain as *fractions of the ceilings at that Fc*
  (`parametric._Limits.encode/decode`), not clamped values: clamping left
  flat gradients and tripled the solve time. Off, the parameters are Q and
  gain themselves and the fit is bit-identical to the old one -- keep it so.
  `--fit-smoothing var --transition-hz 300` beat the default on the
  multi-seat synthetic room of `tests/test_transition.py` (better modes,
  other seats no worse), but the default stays 1/3 octave, no limit, until
  L3 measures it in a real room. `flatten._HARMAN_DB` is Olive et al. 2013
  (AES paper 8994), trained listeners, as in Toole fig. 12.7 -- not "Harman
  2018"; `tests/test_target_sources.py` keeps it within 1 dB of the figure.
  Read it through `flatten.harman_target_db` (linear in log-frequency, like
  every other curve here), never `np.interp` on Hz.
- **`set_bands` and `set_filters` replace each other — last wins.** They are
  two ways of setting the one IIR curve, not two stacked stages;
  `get_state`'s `"curve"` says which is live. A filter list's channel gains
  go with it. `EqPipeline` skips the IIR stage only when nothing in the list
  changes the signal: an LP / HP / BP / NO / AP counts even at gain 0 (it
  once did not, and a list of only those was passthrough). `FilterBank::SetFilters`
  rejects a list with any bad entry whole, so a curve is never half-applied.
- **Any Equalizer APO config CurveGen writes must parse with
  `tools/loopback.parse_eqapo`.** It is the model the L2 loopback check and
  the GUI's predict/compare judge against, and it raises on any line it does
  not understand rather than guessing. It knows Preamp, `Channel:`,
  `GraphicEQ:` and every biquad `Filter:` Equalizer APO has, by its own rules
  (`filters.parse_eqapo_filter`: aliases, default Qs, shelf slopes and
  corners, `BW Oct`); filters come back as `EqFilter` 3-tuples whose `.type`
  and `.bw_oct` `expected_db` honours. Add a filter type to
  `curvegen/filters.py`'s writer and reader together, or L2 can no longer
  check that config. `curvegen/eqapo_import.py` (`eq-curvegen import`, the
  EQ tab's **Import Equalizer APO / REW file...**) reads the same syntax into
  a project through the same `parse_eqapo_filter`, so a new type reaches it
  too; `test_eqapo_import.py` holds an import to what `parse_eqapo` models.
  It refuses a whole file on anything a project cannot hold (`Delay:`,
  `Convolution:`, `Device:`, a gain past 30 dB, a channel-dependent chain
  without `--channel`) rather than import part of it.
- **Project filter types are not engine types.** A project may hold `LS` /
  `HS` (corner shelves with `slope_db`) and LP / HP with `slope_db` 24-48;
  the engine, the preset schema, `set_filters` and `EnginePreset` take only
  the eight biquads. `layers.engine_filters` expands the rest (`filters.expand`,
  what Equalizer APO builds), and `export.write_filter_preset` /
  `read_preset` refuse a project type (`layers.validate_engine_filter`).
  Don't send a project's filters to the daemon without going through it.
  `EqFilter.Types` (GUI) keeps PK, LSC, HSC as indices 0-2 for old projects.
- **Never write an Equalizer APO `Fc` with exactly three decimals.** It takes
  a point followed by three digits as a thousands separator (a Room EQ Wizard
  workaround in `BiQuadFilterFactory::getFreq`; its own `demo.txt` spells
  8 kHz `Fc 8.000 Hz`), so `Fc 124.426 Hz` is a 124 kHz filter: past Nyquist,
  usually unstable, and then the whole endpoint is silent; when it happens to
  be stable it is a filter at some alias frequency instead, with no error
  either way. `_format_hz` wrote three decimals, so about 90% of parametric
  filters were misread and every parametric or per-channel config was
  affected, while the 10-band export's round centres hid it and the tests
  read the number at face value (F20). It writes two now;
  `test_eqapo_export.py` checks every frequency through a port of that
  parser.
- **The Windows daemon is a bridge between two devices, not a system
  effect.** `WasapiBackend` captures the *loopback* of an output (`--source`;
  or an input with `--source-input`), runs `EqPipeline`, and renders to
  another output (`--sink`). Apps must play to the source, which should be
  silent itself (a virtual cable): with real speakers as the source you hear
  them unprocessed *and* the DAC processed. `source == sink` is refused
  (it would feed back). Shared-mode float32 at the source's rate and
  channel count; the render stream uses `AUTOCONVERTPCM`, so a sink at
  another rate is resampled by Windows. Event-driven by the render
  endpoint, MMCSS "Pro Audio". The non-RT setters run on a control thread
  as on PipeWire; `Prepare()` runs only between streams, under
  `m_dspMutex`, never with a stream open. A stream that fails (device
  unplugged, format change) is reopened after 1 s. It has passed unit
  tests (device matching, no stream opened) and `--no-audio` IPC tests,
  and on real audio L7.0-L7.4 (`TEST_RESULTS.md` run 15: CABLE Input ->
  the laptop's Realtek, bypass 0.05 dB, a per-channel curve 0.10 dB, a FIR
  0.05 dB, no glitch in 10 minutes), and L7.5 (run 16, an iBasso DC04U
  unplugged and back): a *missing* device is waited for (every 1 s) once
  the streams have run, or from the start with `--wait-for-devices` (the
  GUI's sign-in command); only an *ambiguous* name is fatal. It used to end
  the audio loop with the pipe still up (F27) -- keep it waiting. The GUI
  flow (L7.6) is not run yet. `--preset FILE` starts it with a curve (installed
  through `IpcServer::Install*`, the `set_*` commands' own path); a bad
  file is logged and it starts **flat, not at all** -- with the default
  output routed into it, no daemon is silence. Keep that. A real endpoint's loopback may be 16-bit: `loopback.py`
  judges the sweep's extent relative to its peak and lets 16-bit takes
  agree to 0.1 dB (F25, F26). `eq-daemon --list-devices` prints the names
  `--source` / `--sink` match (exact name wins; an ambiguous substring is an
  error, not a guess).
- **`DriftBuffer` (`daemon/drift_buffer.h`) is the only thing between two
  clocks.** Capture and render run on different devices, so one is always
  slightly faster. It holds a target fill (`--latency-ms`, default 40): over
  target + slack it drops back to target (an overrun), empty it renders
  silence and primes again (an underrun). A source that just stops (nothing
  playing; WASAPI loopback sends no packets) is *idle*, not an underrun:
  running dry is judged when data comes back, within `kResumeReads` reads.
  Counters are in `get_state` (`running`, `underruns`, `overruns`,
  `latency_frames`); `loopback.py --daemon` retakes a measurement when
  either count moves during it, so a glitch never becomes a curve.
- **The Windows IPC is the named pipe `\\.\pipe\eq-daemon`** (`--ipc` for
  another; tests always use a private one). Overlapped I/O, so `Stop()`
  interrupts a blocked `ConnectNamedPipe`/`ReadFile`; one instance per
  client; `PIPE_REJECT_REMOTE_CLIENTS`; a DACL for the daemon's user and
  SYSTEM only; `FILE_FLAG_FIRST_PIPE_INSTANCE`, so a second daemon fails
  to start instead of sharing the name. **Don't call
  `DisconnectNamedPipe` before closing a client** — it discards replies the
  client has not read yet; the handle is just closed. Line handling
  (`DrainLines`, CRLF accepted, 4 MiB limit) is shared with the Unix
  socket. Clients: `curvegen.daemon_ipc` (`send`, `loopback.py --daemon`;
  `EQ_DAEMON_ENDPOINT`) and the GUI's `IpcClient`. `build.ps1 -Test` sets
  `EQGUI_DAEMON` so `IpcClientTests` and `test_daemon_ipc.py` run the real
  daemon with `--no-audio` (no device opened).
- **The GUI's Measure & Test tab tests eq-daemon by default** (since
  2026-12-04; Equalizer APO is the other choice: section 2, "Engine under
  test and test session", above the level check that plays through it;
  `LiveTestSettings.Engine`). Every curve applied to the daemon is
  saved as `daemon_preset.json` **beside the settings file** (so a test's
  lands in its `TempDir`); **Start eq-daemon at sign-in** writes the HKCU
  Run key through `IAutostart` (tests: `FakeAutostart`, never the real
  registry); a daemon already on the pipe is taken over by Start session
  and handed back, not stopped, by Restore. Then
  the output device is the daemon's source and the picked DAC its sink;
  Start session launches it bypassed (`set_enabled false`), Apply sends the
  curve's version-2 preset (`--preset` next to the config) through
  `DaemonApply`, End test session stops it. **Equalizer APO is bypassed
  for a daemon session too** (`EqApoSession`: backup + empty
  `live_test.txt`, put back at the end): it equalises every device it is
  on, so a profile left on equalised the daemon's DAC on top of the curve
  under test (2026-12-12) -- don't go back to leaving its folder alone.
  Switching the engine mid-session asks to end the session
  (`SwitchEngineAsync`); the drop-down is put back by a *posted*
  `RaisePropertyChanged` (Avalonia ignores one raised inside the setter its
  binding is calling). `DaemonEngineTests` pin that with a fake `IDaemonHost`.
  The third engine is **Windows APO** (this repo's `Equalizer.dll`,
  `IsWinApoEngine`, settings `"winapo"`): `ApoSession` saves
  `apo_preset.json` aside (or a `.none` marker) and writes a flat preset,
  Apply writes the curve's preset (FIR rate checked), End puts the original
  back; Equalizer APO is bypassed with it. `WinApoEngineTests`, presets in a
  `TempDir` (`ApoPresetPath`), `ApoRegistered` faked.
- **macOS and other platforms skip the `eq-daemon` target** (no CoreAudio
  backend exists), with a message rather than a configure-time failure.
- **`daemon/pipewire_backend.cpp` is only proven against PipeWire 1.0.5.**
  It went years uncompiled (no machine here had `libpipewire-0.3-dev`), was
  "fixed by reading the API", and then *still* failed its first real compile
  in the `eq-linux` VM on three things the reading missed: a `struct spa_pod`
  forward declaration inside `namespace eq` (that declares a *new* type,
  `eq::spa_pod`, so `OnParamChanged` matched nothing PipeWire declares);
  `pw_filter_events` designated initializers out of declaration order; and
  `spa_format_audio_raw_build()` taking a non-const info in 1.0.x. Keep
  PipeWire forward declarations at global scope, and don't use designated
  initializers (C++17 has none; GCC only accepts them as an extension, in
  order). Its first *run* then found it never tracked the graph's sample
  rate — a `pw_filter`'s DSP ports negotiate a format with **no rate in it**,
  so `param_changed` is useless for that; the rate comes from
  `position->clock.rate` in `OnProcess`, and a re-`Prepare()` at the new rate
  follows (`FilterBank` keeps its specs and redesigns them itself; the old
  `Equalizer10Band` kept the old rate's coefficients, so the backend used to
  re-send its bands). And it
  segfaulted at shutdown about every second run: **`pw_main_loop_quit()` is
  not a harmless flag-set** — it runs SPA loop-plugin code on the calling
  thread, and the loop thread's teardown ends in `pw_deinit()`, which unloads
  that plugin. `Close()` and `TearDown()` share `m_lifecycleMutex` for that;
  don't call into a `pw_*` object from another thread without it. It now
  builds warning-free and passes the live-graph tests
  (`LIVE_TEST_PLAN.md` L5); re-run `python vm/linux/run_tests.py --worktree`
  after touching it instead of trusting a read-through.

- **`eq-curvegen`'s printed output must stay ASCII.** On Windows a
  redirected stdout is encoded in the ANSI code page (cp1252 on an English
  install), not UTF-8. That covers the GUI's pipe in
  `MainViewModel.RunCurveGenAsync`, a `> file` and a scheduled task. The CLI's
  box-drawing table rules raised `UnicodeEncodeError` there, so every curve
  the GUI asked for on such a machine failed with exit 1. Every Windows run
  before the `eq-win` VM had a UTF-8 console, so none of them saw it.
  `cli.main()` now also sets `errors="replace"` on stdout/stderr for what it
  echoes back (file names), and `tests/test_cli_encoding.py` forces cp1252.
  Don't put `─`, `→`, `…` and the like back into `print()`.
- **Nothing that allocates or runs an FFT may be called from an audio
  callback**, and this is easy to get wrong indirectly: `EqPipeline::
  SetBandsPeaking()`, `SetFilters()` and `SetImpulseResponse()` look like
  simple setters but are documented non-RT (transcendental math; a full FFT). `pipewire_backend`
  used to call both straight from `OnProcess()`. They belong on the backend's
  control thread — see `ARCHITECTURE.md` section 4.1.

- **`PartitionedConvolver` is the FIR in the live signal path** via
  `DSP::EqPipeline` (`DSP/EqPipeline.{h,cpp}`), which the PipeWire backend
  and the Windows APO (`Equalizer/`) both drive. It replaced `OverlapAdd`
  there (same interface and `B − 1` latency); don't swap `OverlapAdd` back
  in, its FFT size follows the 65536-tap limit. It is partitioned
  *overlap-add* at the thesis supervisor's request (it was overlap-save until
  2026-12-04); keep it so. `PartitionedConvolverOls` is the overlap-save
  version, kept as a proof of concept: same cost, same output
  (`MatchesOverlapSave`), not used by any host -- don't wire it in. Only
  `PartitionedConvolver.cpp` goes in the two `.vcxproj` files. On its default curve the APO matched the
  `Equalizer10Band` it replaced bit for bit until `FilterBank` went to
  double; now it differs by the old engine's float rounding only
  (`ApoProcess_OutputMatchesTheTenBandEngineItReplaced`).
- **`FilterBank` is Equalizer APO's biquad, in double — keep both.** Its
  eight types and their formulas are transcribed from Equalizer APO's
  `BiQuad.cpp`, and `EveryType_IsEqualizerApoBiquad_AtEveryRate` checks it
  sample by sample against a reference written from that file. Don't take
  the coefficients or the filter history back to `float`: a 20 Hz high-pass
  with float coefficients is 0.15 dB off at 96 kHz and 0.7 dB at 192 kHz
  (`LowCornerAtHighRate_IsAccurate`). Equalizer APO's other spellings
  (`LS 12dB` corner shelves, `LSC x dB`, `BW Oct`, `LPQ`) never reach the
  engine: CurveGen converts them to these eight. `daemon/eq_state.h`'s
  `FilterKind` is cast straight to `DSP::FilterType`, so the two must list
  the types in the same order (a `static_assert` in `pipewire_backend.cpp`).
- **MSVC and the Windows SDK *are* available on this machine** — Visual Studio
  2026 Community (`C:\Program Files\Microsoft Visual Studio\18\Community`),
  MSVC 14.51, Windows Kits 10, plus a CMake and Ninja bundled under
  `Common7\IDE\CommonExtensions\Microsoft\CMake\`. None of them are on `PATH`;
  source `VC\Auxiliary\Build\vcvars64.bat` first and prepend the bundled
  CMake/Ninja directories. This entry previously claimed the opposite, and
  that claim caused real bugs to sit unnoticed — the whole Windows build was
  broken and nobody could see it. Verified working: the full CMake build and
  `ctest` (13 tests; 12 on Linux, which builds `ipc_server_tests` instead of `ipc_pipe_tests` and `wasapi_backend_tests`),
  `Equalizer.vcxproj` → `Equalizer.dll`, and both Windows-only test projects
  (`EqualizerRegistryUtilTests` 42 checks, `EqualizerComExportsTests` 236
  checks, 0 failures). `Equalizer.vcxproj` and `EqualizerComExportsTests.vcxproj`
  compile the DSP sources directly (`FilterBank`, `EqPipeline`, `PartitionedConvolver`,
  `PresetFile`, kissfft) — add any new DSP source the APO uses to both. PipeWire dev headers
  are absent on *this* host; `pipewire_backend.cpp` is built and run in the
  `eq-linux` VM instead — see the entry above and `docs/en/vm.md`.
- **Both Windows `.vcxproj` files need `<LanguageStandard>stdcpp17</LanguageStandard>`
  and `runtimeobject.lib`.** MSVC defaults to C++14, so without the first the
  build dies on `Diagnostics.h`'s `inline` variables (`error C7525`); without
  the second it dies at link on `RoOriginateError`, which WRL's
  `<wrl/module.h>` (used by `DllCanUnloadNow`) references. Both are set now in
  all four configurations of each project — don't drop them, and add them to
  any new `.vcxproj`.
- **Headers go in `<ClInclude>`, never `<ClCompile>`, in a `.vcxproj`.**
  `Equalizer.h` sat in `<ClCompile>` for a long time, so MSBuild handed it to
  `cl.exe` as a `/TP` translation unit whose object (`Equalizer.obj`) landed
  on the *same* `/Fo` path as the real one from `Equalizer.cpp`. Whichever was
  written last won, which made the DLL link fail **intermittently** with
  `unresolved external symbol CLSID_Equalizer` (plus the constructor and
  `GetRegistrationProperties`). A full `/t:Rebuild` could succeed while the
  next incremental build failed — easy to misdiagnose as a stale-object fluke.
- **The APO registers no instance limit, rate and sample size must-match,
  and *not* channel count must-match — keep all three.** In the SFX slot the
  engine makes one instance per stream; with `u32MaxInstances = 1` a second
  stream could not open (Spotify on the MAYA44, 2026-12-14), and with
  `APO_FLAG_NONE` the engine may pair a 44.1 kHz input with a 48 kHz output
  for the APO to convert, which `APOProcess()` (frame for frame) does not:
  crackle. `LockForProcess()` also refuses an output at another rate. But
  the input is the stream's channels and the output the device's, so
  `SAMPLESPERFRAME_MUST_MATCH` made every stereo stream on the 4-channel
  MAYA44 fail; `APOProcess()` maps differing counts (`ApoDsp::MapChannels`,
  through `m_mixBuffer`, sized in `LockForProcess()`). The catalog only changes on `regsvr32`,
  so a registration change needs uninstall + install. `ARCHITECTURE.md` §7.8.
- **Endpoint APO registry keys: `{d04e05a6…}` lists APOs, `{d3993a3f…}`
  lists processing modes.** Under an endpoint's `FxProperties`,
  `{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5/6/7` are the legacy SFX/MFX/EFX
  APO CLSIDs and `,13/14/15` the Windows 11 composite (`REG_MULTI_SZ`)
  lists. `{d3993a3f-99c2-4402-b5ec-a92a0367664b},5/6/7` look similar but hold
  the *processing modes* each stage supports — `{C18E2F7E…}` there is
  `AUDIO_SIGNALPROCESSINGMODE_DEFAULT`, not an APO. `LIVE_TEST_PLAN.md`'s L0
  inventory and L4 "variant B" both read or wrote the wrong one for a while.
  Also: `LOCAL_TEST_GUIDE.md` §2.3 sets `,5` *and* `,6` to our CLSID, which
  asks for two instances of an APO with `u32MaxInstances = 1`, and never sets
  `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio\DisableProtectedAudioDG`
  (Equalizer APO's installer does; unsigned APOs need it). Either may explain
  the failures in `REPORT_APO_INSTALL_ATTEMPTS.md` — the `eq-win` VM's
  `inrepo` suite tests the layouts (`vm/windows/set_fx.ps1`).
- **An endpoint's `FxProperties` key denies writes to SYSTEM too** (F16) —
  a SYSTEM shell is not the fix the old guide said it was. Write it through
  `vm/windows/set_fx.ps1`, which opens the key with
  `REG_OPTION_BACKUP_RESTORE` under the backup/restore privileges, leaves
  the ACL alone, and saves every value first (`-Variant restore` puts them
  back). Don't take ownership or rewrite the ACL to get past it — that is a
  lasting change to a system key.
- **The APO catalog is `HKLM\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects`
  (`HKCR\AudioEngine\…`)** — `RegistryUtil::kApoCatalogKey`. Until F15
  (`LIVE_TEST_PLAN.md`) `DllRegisterServer` wrote our entry to
  `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio\AudioEngine\…`, a key
  Windows neither creates nor reads, and only 5 of the 12 values an entry
  carries. `regsvr32` reported success, the docs repeated the path, and every
  install attempt in `REPORT_APO_INSTALL_ATTEMPTS.md` ran with the APO absent
  from the catalog. The HKCU scratch-key tests could not catch it — they take
  the location as an argument — so `test_registry_util.cpp` now also checks,
  read-only, that `kApoCatalogKey` is where the machine lists its APOs, and
  the `eq-win` VM's `inrepo_register` step checks the real key after a real
  `regsvr32`. Write catalog values only through `ApoCatalogEntry`, filled from
  `GetRegistrationProperties()`, so the two cannot disagree.
- **`daemon/tests/test_ipc_server.cpp` is POSIX-only; `test_ipc_pipe.cpp`
  is its Windows twin.** The first drives a real Unix domain socket and is
  guarded by `if(NOT PLATFORM_WINDOWS)` (unguarded, it once broke the whole
  Windows build on `'sys/socket.h'`); the second drives the named pipe and
  is Windows-only. A protocol change needs a check in both, or in
  `test_daemon_ipc.py`, which runs on either.
