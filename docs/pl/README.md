# System Equalizer

*[English](../en/README.md) · Polski*

Wieloplatformowy equalizer na poziomie systemu, złożony z trzech
współpracujących modułów:

| Moduł | Język | Przeznaczenie |
|--------|----------|---------|
| **DSP / demon** (`daemon/`, `DSP/`) | C++ 17 | Przetwarzanie dźwięku w czasie rzeczywistym, serwer IPC |
| **GUI** (`GUI/`) | C# / Avalonia | 10-pasmowa wizualizacja + ustawienia |
| **CurveGen** (`CurveGen/`) | Python 3.11+ | Generowanie krzywych korekcji pomieszczenia |

Windowsowa **DLL APO** (`Equalizer/` → kompilowana do `Equalizer.dll`)
zapewnia istniejące podpięcie do Windows Audio Engine. Na Linuksie demon
używa **węzła filtra PipeWire**.

> Cały projekt w jednym pliku: [`DOCUMENTATION.md`](DOCUMENTATION.md).
>
> Pierwszy raz w tym repozytorium? [`ARCHITECTURE.md`](ARCHITECTURE.md)
> pokazuje, jak moduły faktycznie do siebie pasują (przepływ danych, model
> bezpieczeństwa czasu rzeczywistego, protokół IPC, znane luki), dokładniej
> niż ten README.

---

## Budowanie

### Wszystko naraz (Windows): `build.ps1`

```powershell
.\build.ps1          # zbuduj do dist\
.\build.ps1 -Test    # ... i uruchom wszystkie zestawy testów
.\build.ps1 -Clean   # od zera (usuwa tylko build\msvc\ i dist\)
```

Tworzy albo aktualizuje `.venv` z CurveGen (edytowalnie) oraz `sounddevice` i
`soundcard`, znajduje Visual Studio przez `vswhere` i wczytuje jego środowisko
budowania x64 tylko na czas tego uruchomienia, buduje cele CMake w
`build\msvc\` i `Equalizer.dll`, a potem publikuje GUI. Wszystko trafia do
`dist\`: `GUI\EqualizerGUI.exe`, `bin\` (`eq-daemon.exe`, `WavEqTest.exe`),
`apo\` (`Equalizer.dll`) i `README.txt`. Trzymaj `dist\` wewnątrz
repozytorium: GUI znajduje CurveGen i `.venv`, idąc w górę od własnego
folderu. Wymaga Pythona 3.11+, Visual Studio z „Desktop development with C++"
i .NET 8 SDK. Bez uprawnień administratora. **Nie** rejestruje APO ani nie
zmienia żadnego ustawienia dźwięku: to zostaje osobnym, świadomym krokiem
([`LOCAL_TEST_GUIDE.md`](LOCAL_TEST_GUIDE.md)). `-SkipPython`, `-SkipNative`
i `-SkipGui` pomijają część. Sekcje niżej to te same kroki po kolei i jedyna
droga na Linuksie.

### Demon C++ + DSP (Linux)

```bash
sudo apt install cmake libpipewire-0.3-dev
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j$(nproc)
# Wynik: build/eq-daemon  i  build/WavEqTest
```

### DLL APO w C++ (Windows — Visual Studio)

Otwórz `Equalizer.sln` → zbuduj projekt **Equalizer** (Release|x64).

### GUI (wieloplatformowe, wymaga .NET 8 SDK)

```bash
cd GUI
dotnet run          # rozwój
dotnet publish -c Release   # wersja produkcyjna
dotnet test ../GUI.Tests    # testy view modeli / serwisów (atrapy narzędzi, nic nie gra)
```

#### Testy na żywo z GUI (Windows)

Zakładka **Measure & Test** uruchamia z przycisków L2 (cyfrowy loopback) i L3
(pętla akustyczna) z [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md). Wybierasz
urządzenia, sprawdzasz poziom, mierzysz L i R (sweep, MLS albo szum), a potem
generujesz, stosujesz i ponownie mierzysz krzywą. Każdy wykres i werdykt
pochodzi z raportów JSON narzędzi.

Zakładka **EQ** składa dopasowany auto-EQ, korektor graficzny ISO
(10/15/31 pasm) i Twoje własne filtry (dowolne z Equalizer APO: szczytowe,
półki, LP/HP do 48 dB/okt., pasmowoprzepustowe, notch, wszechprzepustowe) w jedną konfigurację
Equalizer APO.

Bezpieczeństwo:

- Nic nie gra przy starcie ani bez potwierdzenia.
- Poziom zaczyna się od −30 dBFS i jest ograniczony do −6 dBFS.
- `config.txt` jest zmieniany tylko w sesji testowej z kopią zapasową
  (`Include: live_test.txt`).

Lista kontrolna operatora to [`GUI_LIVE_TESTS.md`](GUI_LIVE_TESTS.md).

### CurveGen w Pythonie

```bash
cd CurveGen
pip install -e ".[dev]"
eq-curvegen --help
```

---

## Szybki start (Linux)

```bash
# 1. Uruchom demona (podłączy się do PipeWire)
./build/eq-daemon &

# 2. Wygeneruj preset korekcji pomieszczenia z pomiaru
eq-curvegen measure --input my_room.wav --output my_preset.json --harman

# 2b. (opcjonalnie) Sprawdź krzywą wizualnie: nagrane wejście, wygenerowana
#     krzywa, matematycznie oczekiwane wyjście i (jeśli je masz) drugi,
#     prawdziwy pomiar po korekcji -- każde jako widok FFT i 1/3 oktawy (CPB).
eq-curvegen visualize --input my_room.wav --output validation_report.png

# 3. Uruchom GUI
cd GUI && dotnet run

# 4. W GUI: "Open Preset" → my_preset.json
#    Albo kliknij "Room Correction", żeby uruchomić CurveGen z GUI.
```

## Szybki start (Windows, bez Equalizer APO)

eq-daemon korektuje to, co gra na wirtualny kabel, i odtwarza to na
przetworniku ([`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) L7: w 0,1 dB od
modelu, bez zakłóceń przez 10 minut).

1. Zainstaluj wirtualny kabel (VB-CABLE) i ustaw **CABLE Input** jako
   domyślne wyjście Windows.
2. `.\build.ps1`, potem uruchom `dist\GUI\EqualizerGUI.exe`.
3. **Measure & Test**: urządzenie wyjściowe **CABLE Input**, silnik
   **eq-daemon**, **eq-daemon renders to** twój przetwornik. Zmierz,
   wygeneruj i zastosuj krzywą (albo zbuduj ją w karcie **EQ** i
   **Apply to eq-daemon**).
4. Zaznacz **Start eq-daemon at sign-in**: od tej pory demon startuje z
   ostatnią zastosowaną krzywą.

Ręcznie: `dist\bin\eq-daemon.exe --source "CABLE Input" --sink "<DAC>"
[--preset krzywa.json]` i `eq-curvegen send --preset krzywa.json` (potem
`set_enabled true`, bo `send` zostawia demona w obejściu w obejściu).

## Windows: własne APO do codziennego użytku

Własne APO projektu działa wewnątrz silnika audio Windows, bez wirtualnego
kabla i dodatkowego bufora. `installer\install_apo.ps1` instaluje je na
jednym urządzeniu odtwarzającym i zostawia na stałe, także po restarcie;
`installer\uninstall_apo.ps1` przywraca wszystko.

```powershell
.\build.ps1                                         # dist\apo\Equalizer.dll
.\installer\install_apo.ps1 -List                   # urządzenia, tylko odczyt
.\installer\install_apo.ps1 -Device "Głośniki" -DryRun
Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File "<repo>\installer\install_apo.ps1" -Device "Głośniki"'
```

Skrypt kopiuje DLL do `C:\Program Files\SystemEqualizer\`, rejestruje ją,
wpisuje nasz CLSID do slotu efektu strumienia urządzenia
(`{d04e05a6-...},5`; wartości klucza zapisuje wcześniej w
`%ProgramData%\SystemEqualizer\install\`), pozwala lokalnym użytkownikom
zapisywać w `%ProgramData%\SystemEqualizer\` i restartuje usługę Windows
Audio. Windows ładuje niepodpisane APO tylko przy
`DisableProtectedAudioDG = 1`; jeśli ta wartość nie jest już ustawiona
(ustawia ją instalator Equalizer APO), skrypt zatrzymuje się, chyba że
podano `-AllowUnprotectedAudioDG`, a deinstalator przywraca poprzednią
wartość. To, co wcześniej zajmowało slot (efekt producenta, Equalizer APO),
jest wyłączone do deinstalacji. Krzywą jest
`%ProgramData%\SystemEqualizer\apo_preset.json`: zapisuje go karta **EQ**
w GUI (**Apply to Windows APO**); bez niego APO gra wbudowaną krzywą
domyślną. `Equalizer\tests\live\host_l4.ps1` jest zmierzonym testem tej
samej instalacji, który sam ją cofa.

## Walidacja offline przez Equalizer APO

Repozytoryjne APO dla Windows i demon mają znane luki, które dziś
uniemożliwiają użycie ich do sprawdzenia matematyki generowania krzywych na
prawdziwym odtwarzaniu (zob.
[`ARCHITECTURE.md` §7.1–§7.3](ARCHITECTURE.md#7-znane-problemy-i-rozbieżności)).
Obejściem jest `eq-curvegen eqapo`, które zapisuje tę samą wygenerowaną
krzywą jako plik konfiguracyjny [Equalizer APO](https://equalizerapo.com)
zamiast własnego formatu presetu JSON tego projektu:

```bash
eq-curvegen eqapo --input my_room.wav --output my_curve.txt --harman
```

Zamiast płaskiej krzywej albo Harman możesz celować we własną krzywą docelową
(house curve): plik tekstowy z liniami `Hz dB` w formacie, którego używa REW
(przyjmują go `measure`, `eqapo`, `autoeq` i `visualize`; GUI ma wybór pliku
w zakładce Measure & Test):

```bash
eq-curvegen eqapo --input my_room.wav --ir --target house_curve.txt --output my_curve.txt
```

Domyślnie jest to **dopasowany auto-EQ**: solver wybiera częstotliwość
środkową, Q i wzmocnienie każdego filtra (`--mode parametric`, `--filters`
ogranicza ich liczbę). `--mode graphic` zapisuje zamiast tego dziesięć
filtrów na stałych środkach pasm ISO ze wspólnym Q — kształt, który potrafi
zastosować `DSP::Equalizer10Band`:

```bash
eq-curvegen eqapo --input my_room.wav --ir --filters 8 --output my_curve.txt
eq-curvegen eqapo --input my_room.wav --ir --mode graphic --output my_graphic_curve.txt
```

To znacznie lepiej dopasowuje prawdziwe defekty — wąski mod pomieszczenia
przy 90 Hz, który stała siatka zostawia z błędem 6,7 dB, jeden filtr koryguje
do 0,6 dB — ale wynik wymaga dowolnych częstotliwości środkowych i Q.
Stosuje go Equalizer APO, a także własny demon tego projektu, który uruchamia
dowolną listę do 128 biquadów Equalizer APO (`DSP::FilterBank`). Zapisz go jako
preset filtrów i wyślij:

```bash
eq-curvegen layers --project eq.json --preset engine.json
eq-curvegen send --preset engine.json        # set_preamp + set_filters
```

Preset JSON z `measure` to nadal 10-pasmowy preset graficzny. Zob.
[`ARCHITECTURE.md` §6](ARCHITECTURE.md#6-curvegen-curvegen).

Repozytoryjne APO dla Windows bierze ten sam preset z pliku zamiast z
gniazda: skopiuj go do `%ProgramData%\SystemEqualizer\apo_preset.json` (albo
naciśnij **Apply to Windows APO** w karcie EQ w GUI), a
APO podchwyci go w około sekundę, podczas odtwarzania; usuń plik, żeby
wrócić do wbudowanej krzywej. FIR warstwy krzywej musi być zaprojektowany
dla częstotliwości miksu punktu końcowego (`eq-curvegen import
--sample-rate` albo `sample_rate` projektu), inaczej APO odrzuci plik. Kto
może pisać do tego folderu, ustawia EQ, które słyszą wszyscy użytkownicy;
zob. [`ARCHITECTURE.md` §3](ARCHITECTURE.md#3-apo-dla-windows-equalizer).

### Warstwowy EQ: auto-EQ + korektor graficzny ISO + Twoje filtry

Do strojenia na ucho na wierzchu korekcji CurveGen prowadzi **projekt EQ**
(JSON, `curvegen/layers.py`) z czterema warstwami, łączonymi w jedną
konfigurację Equalizer APO z jednym automatycznym przedwzmacniaczem:

1. **Auto-EQ** — opisana wyżej dopasowana korekcja, dopasowana do pomiaru.
2. **Korektor graficzny** — pasma ISO do wyboru: 10 (1/1 oktawy),
   15 (2/3 oktawy) lub 31 (1/3 oktawy, domyślnie), każde ±12 dB.
3. **Parametryczny EQ użytkownika** — Twoje własne filtry: `PK`, `LSC` /
   `HSC`, półki narożne `LS` / `HS` z nachyleniem, `LP` / `HP` do 48 dB/okt.,
   `BP`, `NO`, `AP`, zapisywane w pisowni samego Equalizer APO.
4. **Krzywa** — dowolny kształt jako punkty częstotliwość / wzmocnienie
   (plik `Hz dB` w stylu REW albo wpisane w GUI). Equalizer APO dostaje ją
   jako linię `GraphicEQ`, demon projektu jako minimalnofazowy FIR.

```bash
eq-curvegen autoeq --ir room_L.wav --mic-cal umik.txt --project eq.json --eqapo eq.txt --json plot.json
eq-curvegen layers --project eq.json --bands 15 --eqapo eq.txt     # po edycji eq.json
eq-curvegen layers --project eq.json --curve my_curve.txt --eqapo eq.txt --preset engine.json
```

Ponowne uruchomienie `autoeq` na istniejącym projekcie zastępuje tylko
warstwę auto; Twoje ustawienia graficzne i parametryczne zostają. `--json`
zapisuje raport wykresów (każda warstwa, ich suma, odpowiedź zmierzona i
przewidywana), który rysuje GUI.

`autoeq --mode hybrid` dzieli korekcję odwrotnie: najwyżej cztery szerokie
dzwony (Q od 0,4 do 1,4) na szeroki kształt, a precyzyjna reszta (mody
pomieszczenia) jako punkty krzywej, które silnik tego projektu uruchamia w
swoim FIR, a Equalizer APO jako drugą linię `GraphicEQ`. `--fir-max-hz 300`
ogranicza precyzyjną część do basu, gdzie korekcja trzyma się w całym
obszarze odsłuchu. To jeszcze nie ustawienie domyślne: nie zostało
zmierzone w pomieszczeniu
([`ARCHITECTURE.md` §6.4](ARCHITECTURE.md#64-realizacja-filtrów-biquady-fir-i-faza)).
`--mode fir` kładzie całą korekcję w tym FIR, z pominięciem wąskich
notchy; `--mode inverse` odwraca samą zmierzoną odpowiedź, wypełniając
każdy dołek (`--fit-smoothing none`: bez wygładzania). `--correct-range 20
300` koryguje tylko ten zakres (domyślny w GUI), a resztę zostawia na 0 dB.

EQ, które już masz, wczytuje `import`: konfigurację Equalizer APO albo
tekstowy plik ustawień filtrów z Room EQ Wizard (pierwsza linia `Filter Settings file`). Jego
filtry dołączają do warstwy użytkownika, a `GraphicEQ` do warstwy krzywej,
czytane według reguł samego Equalizer APO. Plik z innym EQ dla każdego
głośnika wymaga `--channel L` albo `R`, bo projekt to jedna krzywa. Cokolwiek,
czego projekt nie pomieści (`Delay`, `Convolution`, ...), odrzuca cały plik,
a projekt zostaje nietknięty.

```bash
eq-curvegen import --input rew_filters.txt --project eq.json --eqapo eq.txt --preset engine.json
eq-curvegen import --input "C:/Program Files/EqualizerAPO/config/config.txt" --channel L --project eq.json
```

### Metody pomiaru

Każda metoda daje odpowiedź impulsową, więc wszystko powyżej działa z każdą z
nich: **sweep logarytmiczny** (`tools/sweep.py`), **MLS** (domyślna) i
**dwukanałowy szum różowy lub biały** (H1, z koherencją) w
`curvegen/excitation.py`, oraz porównanie, które nakłada je na siebie. Zob.
[`curvegen-tools.md`](curvegen-tools.md).

### Korekcja osobno dla kanałów (lewy/prawy)

Głośniki rzadko stoją symetrycznie, więc rzadko potrzebują tej samej krzywej.
Zmierz każdy głośnik osobno — narzędzia przechwytywania potrafią odtwarzać
sweep przez jeden kanał naraz:

```bash
cd CurveGen/tools && python capture.py --channels L,R --prefix room
```

a potem wygeneruj osobną korekcję dla każdego kanału:

```bash
eq-curvegen eqapo --channel-input L=room_L.wav --channel-input R=room_R.wav \
                  --ir --mode parametric --output my_curve.txt
```

To zapisuje blok `Channel:` dla każdego głośnika. Jeśli masz już jeden
wielokanałowy plik pomiarowy, `--input room.wav --channels L,R` go rozdzieli.
Dodaj `--match-channels`, żeby wyrównać też różnice poziomów *między*
głośnikami — domyślnie wyłączone, bo przy jednym mikrofonie zmierzona
nierównowaga to często pozycja mikrofonu, a nie głośniki. Zob.
[`ARCHITECTURE.md` §6](ARCHITECTURE.md#6-curvegen-curvegen).

Na Linuksie tę samą korekcję osobną dla głośników można zamiast tego wysłać
do `eq-daemon`: dodaj `--preset engine.json` i wczytaj go przez
`eq-curvegen send --preset engine.json`. Każdy filtr jest zawężony do swojego
głośnika, a przycięcia poziomu stają się wzmocnieniami kanałów
(`set_filters`; zob. [`ipc_protocol.md`](ipc_protocol.md)).

Potem zainstaluj Equalizer APO i albo wklej zawartość `my_curve.txt` do jego
`config.txt`, albo odwołaj się do niego linią `Include: <ścieżka>`. Zob.
[`ARCHITECTURE.md` §6](ARCHITECTURE.md#6-curvegen-curvegen), dlaczego istnieje
to jako osobna ścieżka, a nie rozszerzenie `measure`.

---

## Protokół IPC

Demon udostępnia gniazdo JSON-line pod `/tmp/eq-daemon.sock` (Linux) albo
`\\.\pipe\eq-daemon` (Windows, w przyszłości). Zob.
[`ipc_protocol.md`](ipc_protocol.md).

## Format presetu

Presety EQ to pliki JSON zgodne z
[`shared/preset_schema.json`](../../shared/preset_schema.json).

## Diagramy

[`docs/diagrams/dsp_execution_pipeline.svg`](../diagrams/dsp_execution_pipeline.svg) i
[`docs/diagrams/curvegen_data_flow_pipeline.svg`](../diagrams/curvegen_data_flow_pipeline.svg)
pokazują faktyczną kolejność wykonania w modułach DSP i CurveGen -- omówienie
w [`ARCHITECTURE.md`](ARCHITECTURE.md#1-mapa-systemu).

## Wizualizacja

`eq-curvegen visualize` rysuje 4-panelowy raport (nagrane wejście,
wygenerowana krzywa, oczekiwane wyjście, nagrane wyjście) z widokiem FFT i
1/3 oktawy (CPB) w każdym panelu, dzięki czemu wygenerowaną krzywą korekcji
można sprawdzić względem prawdziwych pomiarów bez polegania na własnym APO
lub demonie tego projektu (zob. `ARCHITECTURE.md` §7.1-7.3, dlaczego ta
ścieżka nie jest jeszcze wiarygodna). Czwarty panel jest opcjonalny --
pomiń `--recorded-output`, jeśli nie mierzyłeś ponownie po zastosowaniu
korekcji. Formaty plików pomiarowych inne niż czytnik WAV tego projektu można
dodać przez mały rejestr wtyczek w `curvegen/loaders.py`; pełne wyjaśnienie
w `ARCHITECTURE.md` §6.1-6.2.

---

## Testy

```bash
# C++ (rdzeń DSP, protokół/stan demona i niezależne od Windows części
# projektu APO — wszystko buduje się bez PipeWire i bez narzędzi Windows)
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j$(nproc)
ctest --test-dir build --output-on-failure

# Python (CurveGen)
cd CurveGen && pip install -e ".[dev]" && pytest tests/ -v

# Tylko Windows: zachowanie COM/rejestru DLL APO (buduj w Visual Studio)
# Equalizer/tests/EqualizerRegistryUtilTests.vcxproj
# Equalizer/tests/EqualizerComExportsTests.vcxproj
```

Do weryfikacji od początku do końca — od czystego checkoutu po prawdziwą
akustyczną pętlę korekcji pomieszczenia — postępuj według
[`TEST_PLAN.md`](TEST_PLAN.md); [`TEST_RESULTS.md`](TEST_RESULTS.md) zapisuje,
co faktycznie się stało przy jego wykonaniu, łącznie ze zmierzoną zbieżnością
(odchylenie RMS 4,19 → 0,90 dB w dwóch przejściach) i defektami, które
przebieg ujawnił. Narzędzia do przechwytywania sweepu i dekonwolucji dla tej
pętli są w [`CurveGen/tools/`](../../CurveGen/tools).

Dokładnie co jest pokryte, a co nie, opisuje
[`ARCHITECTURE.md`](ARCHITECTURE.md#9-strategia-testów-co-jest-pokryte-a-co-nie).
View modele i serwisy testów na żywo i warstw EQ w GUI są testowane w
`GUI.Tests` (`dotnet test GUI.Tests`, z atrapą uruchamiania procesów —
żadne narzędzie nie startuje, nic nie gra); pierwotna zakładka Equalizer nie
jest. Ścieżki APO/WASAPI dla Windows są teraz częściowo pokryte (matematyka
wzmocnienia/EQ/obcinania, dopasowanie urządzeń i bufor dryfu backendu
WASAPI, IPC przez potok nazwany i zachowanie COM/rejestru mają testy), ale
`DllRegisterServer`/`DllUnregisterServer` i działające strumienie backendu
WASAPI nie są (`LIVE_TEST_PLAN.md` L7); backend PipeWire jest testowany w VM
`eq-linux` (L5).

---

## Struktura projektu

```
Equalizer/
├── build.ps1               # Windows: wszystko do dist\ (-Test, -Clean)
├── CMakeLists.txt          # Główny build (biblioteka DSP + demon + WavEqTest)
├── DSP/                    # Niezależne od platformy biquady, FilterBank (≤128 filtrów), FIR (C++)
│   ├── PartitionedConvolver.{h,cpp} # Partycjonowany splot FFT: etap FIR (do 65536 współczynników)
│   └── OverlapAdd.{h,cpp}  # Splot FFT jednym blokiem, wzorzec do jego testów
├── daemon/                 # Wieloplatformowy demon audio (C++)
│   ├── main.cpp
│   ├── eq_state.h          # Bezblokadowy stan RT↔nie-RT
│   ├── audio_backend.h     # Abstrakcyjny interfejs backendu
│   ├── ipc_server.{h,cpp}  # Serwer JSON-line: gniazdo Unix / potok nazwany Windows
│   ├── pipewire_backend.{h,cpp}  # Filtr PipeWire dla Linuksa
│   ├── wasapi_backend.{h,cpp}    # Windows: loopback jednego wyjścia -> EQ -> odtwarzanie na drugie
│   └── drift_buffer.h      # FIFO między dwoma zegarami WASAPI
├── GUI/                    # GUI w C# / Avalonia
│   ├── GUI.csproj
│   ├── Views/
│   │   ├── MainWindow.axaml    # Zakładki: Equalizer / Measure & Test / EQ
│   │   ├── MeasureView.axaml   # Testy na żywo (L2/L3) z przycisków
│   │   ├── EqLayersView.axaml  # Auto-EQ + korektor graficzny ISO + filtry użytkownika
│   │   ├── PlotView.cs         # Rysuje wykresy z raportu narzędzia; eksport PNG
│   │   └── EqCurveView.cs      # Własne płótno krzywej
│   ├── ViewModels/             # MainViewModel, MeasureViewModel, EqLayersViewModel
│   ├── Models/                 # LiveTestReport (JSON raportu), EqProject (JSON warstw)
│   └── Services/               # IpcClient, LiveTestService, EqApoSession, ResultsStore, ProcessRunner
├── GUI.Tests/              # Testy xUnit GUI (atrapa uruchamiania procesów, foldery tymczasowe)
├── CurveGen/               # Akustyczny generator krzywych w Pythonie
│   ├── pyproject.toml
│   └── curvegen/
│       ├── measurement.py  # Wczytywanie WAV, PSD, wygładzanie
│       ├── excitation.py   # MLS + dwukanałowy szum różowy/biały (H1) -> IR; porównanie metod
│       ├── flatten.py      # Solver graficzny: wzmocnienia na stałej siatce 10 pasm
│       ├── layers.py       # Projekt EQ: auto-EQ + graficzny ISO (10/15/31) + filtry użytkownika + krzywa -> jedna konfiguracja APO
│       ├── filters.py      # Typy filtrów: biquady Equalizer APO, półki narożne, LP/HP Butterwortha; jego składnia Filter
│       ├── parametric.py   # Solver parametryczny: wybiera Fc, Q i wzmocnienie każdego filtra
│       ├── channels.py     # Układy kanałów + kontenery krzywych na kanał
│       ├── response.py     # Model odpowiedzi kaskady biquadów
│       ├── export.py       # Zapis/odczyt presetu JSON
│       ├── loaders.py      # Wymienny rejestr czytników plików pomiarowych
│       ├── visualize.py    # Generator 4-etapowego raportu walidacyjnego FFT+CPB
│       ├── eqapo_export.py   # Eksport konfiguracji Equalizer APO (walidacja offline)
│       └── cli.py          # measure / eqapo / autoeq / layers / visualize / plot / send
├── Equalizer/              # DLL APO dla Windows (istniejąca)
│   ├── ApoDsp.{h,cpp}      # Matematyka wzmocnienia/EQ/obcinania na blok (wieloplatformowa, z testami)
│   ├── RegistryUtil.{h,cpp} # Pomocnicze funkcje rejestru za Dll(Un)RegisterServer (tylko Windows, z testami)
│   └── tests/              # Testy BandEqualizer/ApoDsp (CMake) + testy COM/rejestru (.vcxproj tylko dla Windows)
├── docs/
│   ├── en/                 # Ta dokumentacja (po angielsku)
│   ├── pl/                 # To samo po polsku
│   └── diagrams/
├── installer/              # install_apo.ps1 / uninstall_apo.ps1 (własne APO do codziennego użytku); pliki INF
├── shared/
│   └── preset_schema.json  # Schemat JSON plików presetów
├── Tools/WavEqTest.cpp     # Samodzielny procesor WAV
└── vm/                     # Jednorazowe testowe VM (zob. vm.md)
```

---

*Autor: Krzysztof Tarka · 2026*
