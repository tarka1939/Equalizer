# System Equalizer

A cross-platform, system-level audio equalizer with automated room correction:
measure a room, generate a correction curve, apply it, refine it — in one
package. For audiophiles and music listeners.

*Wieloplatformowy, systemowy korektor dźwięku z automatyczną korekcją
akustyki pomieszczenia: pomiar, wygenerowanie krzywej korekcji, zastosowanie
i dopracowanie — w jednym pakiecie.*

## What it solves

A room changes what speakers sound like: reflections and standing waves boost
some frequencies and cancel others. Correcting that usually means one program
to measure, another to design the filters and a third to apply them. System
Equalizer does all three:

1. **Measure** the room with a microphone (sweep, MLS or noise).
2. **Generate** a correction curve, flat or towards a target curve you choose.
3. **Apply** it to everything the computer plays, then measure again to check.

*Pomieszczenie zmienia brzmienie głośników: odbicia i fale stojące wzmacniają
jedne częstotliwości, a tłumią inne. Zwykle do pomiaru, zaprojektowania filtrów
i ich zastosowania potrzeba trzech osobnych programów. System Equalizer robi to
wszystko w jednym.*

| Part | Built with |
|---|---|
| Real-time DSP and audio daemon (WASAPI on Windows, PipeWire on Linux) | C++17 |
| Windows audio engine plug-in (APO) | C++ |
| Desktop GUI | C# / Avalonia |
| Measurement analysis and curve generation (CurveGen) | Python |

## Install

There is no packaged release yet, so you build it from source. *Nie ma jeszcze
gotowego wydania, program buduje się ze źródeł.*

**Windows.** You need Python 3.11+, Visual Studio with "Desktop development
with C++" and the .NET 8 SDK.

```powershell
git clone https://github.com/tarka1939/Equalizer.git
cd Equalizer
.\build.ps1          # builds everything into dist\ (-Test also runs every test suite)
.\dist\GUI\EqualizerGUI.exe
```

Building changes no audio settings. To equalize everything you play, pick one
of the two ways: [the daemon with a virtual cable](docs/en/README.md#quick-start-windows-without-equalizer-apo)
or [the project's own APO](docs/en/README.md#windows-the-in-repo-apo-for-everyday-use).

**Linux (PipeWire).** Follow the [build steps](docs/en/README.md#build), then the
[quick start](docs/en/README.md#quick-start-linux).

## Documentation

| | English | Polski |
|---|---|---|
| Overview, build, quick start | [docs/en/README.md](docs/en/README.md) | [docs/pl/README.md](docs/pl/README.md) |
| Whole project in one file | [docs/en/DOCUMENTATION.md](docs/en/DOCUMENTATION.md) | [docs/pl/DOCUMENTATION.md](docs/pl/DOCUMENTATION.md) |
| Architecture | [docs/en/ARCHITECTURE.md](docs/en/ARCHITECTURE.md) | [docs/pl/ARCHITECTURE.md](docs/pl/ARCHITECTURE.md) |
| Test plan (phases 0–5) | [docs/en/TEST_PLAN.md](docs/en/TEST_PLAN.md) | [docs/pl/TEST_PLAN.md](docs/pl/TEST_PLAN.md) |
| Live test plan (L0–L6) | [docs/en/LIVE_TEST_PLAN.md](docs/en/LIVE_TEST_PLAN.md) | [docs/pl/LIVE_TEST_PLAN.md](docs/pl/LIVE_TEST_PLAN.md) |
| Test results | [docs/en/TEST_RESULTS.md](docs/en/TEST_RESULTS.md) | [docs/pl/TEST_RESULTS.md](docs/pl/TEST_RESULTS.md) |
| GUI live-test checklist | [docs/en/GUI_LIVE_TESTS.md](docs/en/GUI_LIVE_TESTS.md) | [docs/pl/GUI_LIVE_TESTS.md](docs/pl/GUI_LIVE_TESTS.md) |
| Local test guide | [docs/en/LOCAL_TEST_GUIDE.md](docs/en/LOCAL_TEST_GUIDE.md) | [docs/pl/LOCAL_TEST_GUIDE.md](docs/pl/LOCAL_TEST_GUIDE.md) |
| Measurement tools | [docs/en/curvegen-tools.md](docs/en/curvegen-tools.md) | [docs/pl/curvegen-tools.md](docs/pl/curvegen-tools.md) |
| Test VMs | [docs/en/vm.md](docs/en/vm.md) | [docs/pl/vm.md](docs/pl/vm.md) |
| IPC protocol | [docs/en/ipc_protocol.md](docs/en/ipc_protocol.md) | [docs/pl/ipc_protocol.md](docs/pl/ipc_protocol.md) |
| APO install attempts | [docs/en/REPORT_APO_INSTALL_ATTEMPTS.md](docs/en/REPORT_APO_INSTALL_ATTEMPTS.md) | [docs/pl/REPORT_APO_INSTALL_ATTEMPTS.md](docs/pl/REPORT_APO_INSTALL_ATTEMPTS.md) |
| Technical report | [docs/en/report.md](docs/en/report.md) | [docs/pl/report.md](docs/pl/report.md) |

*Author: Krzysztof Tarka · 2026*
