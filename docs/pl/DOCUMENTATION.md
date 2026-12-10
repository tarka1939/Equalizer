# System Equalizer — dokumentacja projektu

*[English](../en/DOCUMENTATION.md) · Polski*

Ten dokument opisuje cały projekt w jednym pliku: do czego służy, jak jest
zbudowany, jak go zbudować, uruchomić i przetestować, co zostało
sprawdzone, a co nie. Każda sekcja kończy się odnośnikiem do szczegółowego
dokumentu, który streszcza. Gdy się różnią, ufaj szczegółowemu dokumentowi i
[`TEST_RESULTS.md`](TEST_RESULTS.md).

Stan na 2026-11-28.

---

## Spis treści

1. [Cel i odbiorcy](#1-cel-i-odbiorcy)
2. [Co jest w repozytorium](#2-co-jest-w-repozytorium)
3. [Jak części do siebie pasują](#3-jak-części-do-siebie-pasują)
4. [Rdzeń DSP](#4-rdzeń-dsp)
5. [APO dla Windows](#5-apo-dla-windows)
6. [Demon i IPC](#6-demon-i-ipc)
7. [CurveGen: pomiar i korekcja](#7-curvegen-pomiar-i-korekcja)
8. [GUI](#8-gui)
9. [Budowanie](#9-budowanie)
10. [Korekcja pomieszczenia krok po kroku](#10-korekcja-pomieszczenia-krok-po-kroku)
11. [Testy](#11-testy)
12. [Co zostało sprawdzone](#12-co-zostało-sprawdzone)
13. [Znane ograniczenia](#13-znane-ograniczenia)
14. [Pułapki dla współtwórców](#14-pułapki-dla-współtwórców)
15. [Słowniczek](#15-słowniczek)
16. [Spis dokumentów](#16-spis-dokumentów)

---

## 1. Cel i odbiorcy

System Equalizer to systemowy korektor dźwięku z modułem korekcji
pomieszczenia. Ma robić trzy rzeczy w jednym pakiecie:

1. **Zmierzyć** pomieszczenie odsłuchowe: odtworzyć sygnał testowy przez
   głośniki i nagrać go mikrofonem.
2. **Wygenerować** z tego pomiaru krzywą korekcji, automatycznie.
3. **Zastosować i dopracować** ją: puścić przez nią cały dźwięk systemu,
   zmierzyć ponownie i poprawić.

Jest przeznaczony dla audiofilów i miłośników muzyki, którzy chcą lepszego
odsłuchu bez zostawania ekspertami od akustyki.

Silnikiem, który dziś stosuje krzywą, jest
[Equalizer APO](https://equalizerapo.com), dojrzały zewnętrzny korektor dla
Windows. Własne silniki projektu (APO dla Windows i demon dla Linuksa)
działają, ale są ograniczone do 10 stałych pasm. Ich poszerzenie to
planowany kolejny krok (zob. §13).

---

## 2. Co jest w repozytorium

| Moduł | Ścieżka | Język | Cel |
|---|---|---|---|
| Rdzeń DSP | `DSP/` | C++17 | Filtry biquad, `FilterBank` (do 128 biquadów Equalizer APO: PK LSC HSC LP HP BP NO AP, w double), splot FFT (FIR) |
| Demon | `daemon/` | C++17 | Proces audio czasu rzeczywistego z serwerem IPC JSON-line; backend PipeWire na Linuksie |
| APO dla Windows | `Equalizer/` | C++ | Audio Processing Object (COM) ładowany przez silnik audio Windows |
| GUI | `GUI/` | C# / Avalonia (.NET 8) | 10 suwaków, karta Measure & Test, karta warstw EQ |
| CurveGen | `CurveGen/` | Python 3.11+ | Pomiar, generowanie krzywych, eksport do Equalizer APO, narzędzia testów na żywo |
| Wspólny schemat | `shared/preset_schema.json` | JSON Schema | Format presetu: v1 10 pasm, v2 lista filtrów |
| Testowe VM | `vm/` | Python / PowerShell | Jednorazowe maszyny VirtualBox do testów na Linuksie i Windows |
| Narzędzie WAV | `Tools/WavEqTest.cpp` | C++ | Przepuszcza plik WAV przez EQ offline |
| Dokumentacja | `docs/en/`, `docs/pl/` | Markdown | Cała dokumentacja, po angielsku i po polsku |

Dokładniejsza mapa repozytorium: [`README.md`](README.md) i główny
`CLAUDE.md`.

---

## 3. Jak części do siebie pasują

Projekt to **dwa oddzielne hosty czasu rzeczywistego dzielące jedną
bibliotekę DSP**, plus narzędzie w Pythonie, które dostarcza im krzywe:

```
                 DSP/  (FilterBank, PartitionedConvolver, EqPipeline)
                   |                         |
        Equalizer/ (APO dla Windows)  daemon/ (PipeWire na Linuksie)
        ładowane przez audiodg.exe     sterowany przez IPC JSON-line
                                               |
                                       GUI/  i  eq-curvegen send

        CurveGen/ -- pomiar -> korekcja -> preset albo
                     konfiguracja Equalizer APO (eq-curvegen eqapo / layers)
```

Kluczowe fakty:

- APO i demon są **niezależne**. Nie dzielą procesu, stanu ani IPC; każde
  linkuje `DSP/` bezpośrednio.
- Suwaki korektora w GUI i `eq-curvegen send` rozmawiają **wyłącznie z
  demonem**: przez gniazdo Unix na Linuksie, przez potok nazwany
  `\\.\pipe\eq-daemon` na Windows.
- Ścieżka, która dziś działa na Windows od początku do końca, omija oba
  silniki: CurveGen zapisuje **konfigurację Equalizer APO**, a Equalizer APO
  ją stosuje. Korzystają z niej karty Measure & Test i EQ w GUI.

Diagramy: [`../diagrams/dsp_execution_pipeline.svg`](../diagrams/dsp_execution_pipeline.svg),
[`../diagrams/curvegen_data_flow_pipeline.svg`](../diagrams/curvegen_data_flow_pipeline.svg).
Szczegóły: [`ARCHITECTURE.md`](ARCHITECTURE.md) §1.

---

## 4. Rdzeń DSP

- **`Biquad`** to jeden filtr szczytowy RBJ (IIR drugiego rzędu). Jego
  współczynniki są podwójnie buforowane za atomowym indeksem. Wątek sterujący
  zapisuje nieaktywny zestaw i przełącza indeks; wątek audio czyta indeks
  raz na bufor. Na ścieżce audio nie ma blokad ani alokacji. Przy 0 dB filtr
  jest matematycznie dokładnym przepustem.
- **`Equalizer10Band`** łączy kaskadowo 10 biquadów przy
  31, 62, 125, 250, 500, 1k, 2k, 4k, 8k i 16k Hz, z jednym Q wspólnym dla
  wszystkich pasm. Instancja, na której nigdy nie wywołano `Prepare()`,
  kopiuje wejście na wyjście bez zmian.
- **`PartitionedConvolver`** to splot FFT dla filtrów FIR do 65536
  współczynników, pociętych na kawałki po 256, więc praca na blok rośnie z
  filtrem, a nie z jedną ogromną FFT; zbudowany na dołączonym KissFFT. Ma
  opóźnienie `blockSize − 1` próbek przy każdej długości i nigdy nie
  alokuje na ścieżce audio. **`OverlapAdd`**, silnik z jedną FFT, który
  zastąpił, zostaje jako wzorzec do testów.
- **`EqPipeline`** łączy etapy FIR i IIR. Używają go demon linuksowy, APO
  dla Windows i `WavEqTest`.

**Zasada czasu rzeczywistego:** kod na ścieżce callbacku audio nie może
alokować, blokować ani czekać. `SetBandsPeaking()` i `SetImpulseResponse()`
wyglądają na proste settery, ale nie są bezpieczne dla RT; wywołuj je z
wątku sterującego.

Szczegóły: [`ARCHITECTURE.md`](ARCHITECTURE.md) §2.

---

## 5. APO dla Windows

`Equalizer.dll` to obiekt COM (`CLSID_Equalizer`), który silnik audio
Windows (`audiodg.exe`) ładuje do łańcucha odtwarzania urządzenia
wyjściowego.

- `LockForProcess()` odczytuje format i konfiguruje EQ wbudowaną krzywą
  albo presetem z `%ProgramData%\SystemEqualizer\apo_preset.json`, jeśli
  jest poprawny; obserwator wczytuje ten plik ponownie podczas odtwarzania
  (`ARCHITECTURE.md` §3).
  `APOProcess()` stosuje do każdego bufora preamp, EQ i obcinanie do ±1.
  Matematyka bloku jest w `ApoDsp::ProcessBlock()`, żeby dało się ją
  testować na każdej platformie.
- Silnik audio tworzy każde APO **zagregowane** (przekazuje własny
  `IUnknown`). Dlatego `Equalizer` implementuje `IUnknown` ręcznie, a nie
  jako WRL-owy `RuntimeClass`.
- Instalacja wymaga trzech zmian w rejestrze:
  1. Uruchom `regsvr32`, który zapisuje klasę COM i wpis katalogu APO w
     `HKLM\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects`.
  2. Wpisz nasz CLSID do `FxProperties` urządzenia, pod
     `{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5`. Ten klucz odmawia zapisu
     nawet SYSTEM-owi, więc `vm/windows/set_fx.ps1` zapisuje go z
     uprawnieniami kopii/przywracania i najpierw zachowuje stare wartości.
  3. Zrestartuj usługę audio.
- Używaj **tylko** slotu `,5` (efekt strumienia). Ustawienie jednocześnie
  `,5` i `,6` tworzy dwie instancje i stosuje krzywą dwa razy.
- Krzywa jest wkompilowana. Nie da się jej zmienić w czasie działania i nie
  ma IPC do APO.

`Equalizer/tests/live/host_l4.ps1` instaluje to wszystko na maszynie
testowej, mierzy i w całości cofa. Wymaga uprawnień administratora, a każdą
zmienianą wartość zachowuje i przywraca.

Szczegóły: [`ARCHITECTURE.md`](ARCHITECTURE.md) §3 i §7.1/§7.7,
[`LOCAL_TEST_GUIDE.md`](LOCAL_TEST_GUIDE.md),
[`REPORT_APO_INSTALL_ATTEMPTS.md`](REPORT_APO_INSTALL_ATTEMPTS.md).

---

## 6. Demon i IPC

`eq-daemon` to samodzielny proces hostujący DSP w czasie rzeczywistym.

- **Linux / PipeWire:** demon rejestruje węzeł filtra PipeWire z dwoma
  wejściami i dwoma wyjściami. Używa trzech wątków:
  - callbacku czasu rzeczywistego, który tylko przetwarza audio;
  - wątku sterującego, który przeprojektowuje filtry i wczytuje odpowiedzi
    FIR;
  - wątku pętli PipeWire.

  Częstotliwość próbkowania jest odczytywana z zegara grafu, a pasma są
  przeprojektowywane przy każdej jej zmianie. Zbudowany i przetestowany na
  PipeWire 1.0.5.
- **Windows:** most WASAPI między dwoma urządzeniami: przechwytuje loopback
  wyjścia źródłowego (najlepiej wirtualnego kabla, na który grają
  aplikacje), korektuje go i odtwarza na przetwornik. Między dwoma zegarami
  stoi bufor dryfu (`--latency-ms`, underruny i overruny w `get_state`). IPC
  przez potok nazwany. Ma testy jednostkowe i IPC; jeszcze nie zmierzony na
  prawdziwym dźwięku (`LIVE_TEST_PLAN.md` L7).
- **macOS:** brak backendu; cel jest pomijany.

**Protokół IPC:** JSON rozdzielany znakami nowej linii przez gniazdo Unix
`/tmp/eq-daemon.sock`. Polecenia to `set_bands` (10 wzmocnień),
`set_filters` (lista do 128 filtrów PK / LSC / HSC / LP / HP / BP / NO / AP, każdy z własnym Fc, Q i
wzmocnieniem), `set_preamp`, `set_enabled`, `set_fir`, `clear_fir` i
`get_state`. Krzywą jest to, co przyszło ostatnie: `set_bands` albo
`set_filters`, a `get_state` mówi które (`"curve"`). `load_preset` to
zaślepka, która zawsze odpowiada błędem.

```
{"cmd":"set_bands","gains_db":[3,2,0,0,0,0,0,1,2,3]}
{"ok":true}
{"cmd":"set_filters","filters":[{"type":"PK","fc":90,"q":5,"gain_db":-6},{"type":"LSC","fc":80,"q":0.7,"gain_db":3}]}
{"ok":true}
```

Za oboma stoi silnik `DSP::FilterBank` (`ARCHITECTURE.md` §2.4); APO dla
Windows też go używa, za tym samym etapem FIR (`DSP::EqPipeline`), z
wbudowaną krzywą 10 pasm albo presetem w wersji 1/2 z pliku presetu.

Szczegóły: [`ARCHITECTURE.md`](ARCHITECTURE.md) §4,
[`ipc_protocol.md`](ipc_protocol.md).

---

## 7. CurveGen: pomiar i korekcja

Instalacja: `cd CurveGen && pip install -e ".[dev]"`. Polecenie to
`eq-curvegen`.

### 7.1 Metody pomiaru

Wszystkie trzy dają odpowiedź impulsową (IR), z której liczona jest
charakterystyka częstotliwościowa:

| Metoda | Jak działa | Mocne i słabe strony |
|---|---|---|
| Sweep logarytmiczny (Farina) | Wykładniczy sweep sinusoidalny, dekonwolucja | Zniekształcenia oddzielają się przed IR. |
| MLS | Ciąg o maksymalnej długości, kołowa korelacja wzajemna | Domyślna (preferencja promotora). Współczynnik szczytu 1, więc gra o 3 dB ciszej. Zniekształcenia i dryf zegara rozmazują się po całej IR. |
| Szum, H1 | Szum różowy lub biały; `H1 = Gxy / Gxx` względem odtworzonego sygnału | Barwa szumu się znosi. Daje też koherencję, miarę jakości dla każdej częstotliwości. |

Porównanie metod nakłada wszystkie trzy, odniesione do 1 kHz, z różnicą
każdej od sweepu.

### 7.2 Korekcja

Cel jest płaski, opcjonalnie przechylony w stronę krzywej Harmana (Olive i in. 2013), albo
jest to własna krzywa docelowa (house curve) z pliku `Hz dB` w stylu REW
(`--target`; `curvegen/target.py`). Wszystko jest odniesione do 1 kHz, bo mikrofon nie jest skalibrowany co do
bezwzględnego poziomu. Istnieją dwa solvery:

- **Graficzny** (`flatten.py`): wzmocnienia dla 10 stałych pasm. Pasma się
  nakładają (Q 1, szerokość oktawy, co oktawę), więc wszystkie dziesięć
  wzmocnień jest **rozwiązywanych razem** względem prawdziwej odpowiedzi
  kaskady metodą najmniejszych kwadratów z ograniczeniami. Wzmocnienie
  jednego pasma nic więc samo w sobie nie znaczy; oceniaj dostarczoną
  odpowiedź.
- **Parametryczny** (`parametric.py`, dopasowany auto-EQ, **domyślny** dla
  `eqapo`): solver wybiera też częstotliwość środkową i Q każdego filtra.
  Jest znacznie lepszy na wąskich modach pomieszczenia. Na syntetycznym
  modzie +10 dB przy 90 Hz, Q 6, najgorszy pozostały błąd to 0,56 dB, wobec
  6,70 dB dla stałej siatki.

Krzywa parametryczna trafia do **Equalizer APO** albo, jako preset filtrów
w wersji 2 (`layers --preset`, `autoeq --preset`), do demona przez `send`
(`set_filters`). Preset JSON z `measure` i suwaki głównego okna to nadal 10
wzmocnień przy jednym wspólnym Q.

### 7.3 Kanały

`--channels L,R` albo osobne nagranie dla każdego głośnika z
`--channel-input L=left.wav` daje blok `Channel:` dla każdego głośnika.
Preamp jest wspólny i zapisany przed pierwszą linią `Channel:`, a plik
kończy się `Channel: all`. Dopasowanie poziomów między głośnikami
(`--match-channels`) jest domyślnie **wyłączone**, bo przy jednym mikrofonie
niezrównoważenie często wynika z położenia mikrofonu, a nie z głośników.

### 7.4 Warstwy EQ

Projekt EQ (plik JSON, `curvegen/layers.py`) to cztery warstwy, zsumowane i
zapisane jako jedna konfiguracja Equalizer APO:

| Warstwa | Filtry |
|---|---|
| `auto` | parametryczny auto-EQ z pomiaru, każdy filtr można włączyć lub wyłączyć |
| `graphic` | korektor graficzny ISO z 10, 15 albo **31** (domyślnie) pasmami, każde ±12 dB |
| `user` | własne filtry użytkownika, dowolne z Equalizer APO: `PK`, półki według środka i Q (`LSC` / `HSC`) albo narożnika i nachylenia (`LS` / `HS`), `LP` / `HP` do 48 dB/okt., `BP`, `NO`, `AP` |
| `curve` | dowolna krzywa jako punkty częstotliwość / wzmocnienie, wpisane albo zaimportowane z pliku `Hz dB` w stylu REW; dla Equalizer APO linia `GraphicEQ`, dla demona minimalnofazowy FIR (`set_fir`) |

Preamp domyślnie jest `auto`: ustawiany na minus największe podbicie
połączonej krzywej, więc wynik nie może przesterować.

`eq-curvegen import` (i **Import Equalizer APO / REW file...** na karcie EQ)
wczytuje istniejącą konfigurację Equalizer APO albo eksport filtrów z Room
EQ Wizard do warstw `user` i `curve`, według reguł samego Equalizer APO, i
odrzuca w całości plik, którego nie da się pomieścić (`ARCHITECTURE.md` §6.3).

### 7.5 Polecenia

| Polecenie | Co robi |
|---|---|
| `eq-curvegen measure` | WAV z pomiaru → 10-pasmowy preset JSON (graficzny) |
| `eq-curvegen eqapo` | pomiar → konfiguracja Equalizer APO (domyślnie parametryczna; `--mode graphic`) |
| `eq-curvegen autoeq` | IR → warstwa auto projektu EQ (`--project`); `--mode hybrid`: szerokie dzwony + precyzyjna reszta jako FIR; `fir` / `inverse`: całość jako FIR; `--correct-range LO HI` |
| `eq-curvegen layers` | projekt EQ → konfiguracja Equalizer APO, wykres, zmiana zestawu pasm (`--bands`) |
| `eq-curvegen import` | konfiguracja Equalizer APO / eksport filtrów z REW → warstwy user i curve projektu EQ |
| `eq-curvegen visualize` | 4-etapowy raport: zmierzone, krzywa, przewidywane, zmierzone po |
| `eq-curvegen plot` | wykres odpowiedzi i korekcji |
| `eq-curvegen send` | wysyła preset JSON do działającego demona |

Narzędzia testów na żywo w `CurveGen/tools/` to `livetest.py` (`devices`,
`level`, `capture`, `compare-methods`, `analyze`, `predict`, `compare`,
`l2configs`), `loopback.py`, `sweep.py` i `capture.py`. Każde narzędzie może
zapisać raport `--json` w formacie `eq-livetest-report/1`, który rysuje GUI.

Szczegóły: [`ARCHITECTURE.md`](ARCHITECTURE.md) §6,
[`curvegen-tools.md`](curvegen-tools.md).

---

## 8. GUI

`cd GUI && dotnet run`. Są trzy karty:

- **Equalizer:** 10 suwaków (±12 dB), preamp i włącznik, wysyłane do
  demona. Wymaga działającego `eq-daemon` (Linux albo Windows).
- **Measure & Test:** uruchamia testy na żywo L2 (cyfrowy loopback) i L3
  (pętla akustyczna) przyciskami i rysuje raport każdego narzędzia. Kroki:
  konfiguracja → urządzenia → kontrola poziomu → nagranie → porównanie
  metod → krzywa i przewidywanie → zastosowanie → ponowny pomiar →
  porównanie.
- **EQ:** trzy warstwy z §7.4. Ma auto-EQ z pomiaru, suwaki graficzne ISO,
  tabelę filtrów użytkownika i wykres krzywych zmierzonej, połączonej i
  przewidywanej.

**Zasady bezpieczeństwa,** utrwalone przez `GUI.Tests`:

- Nic nie gra przy starcie i nic nie gra bez kliknięcia i potwierdzenia,
  które podaje urządzenie, metodę i poziom.
- Testy akustyczne za każdym razem zaczynają od **−30 dBFS**. Poziom jest
  ograniczony do −6 dBFS i oznaczany jako głośny powyżej −20 dBFS.
- GUI zmienia `config.txt` Equalizer APO tylko w ramach **sesji
  testowej**. Sesja robi kopię `config.txt`, a potem zastępuje go jedną
  linią `Include: live_test.txt`. **Restore config.txt** przywraca
  oryginał.
- **Cancel / stop** zabija działające narzędzie i jego odtwarzanie.

Wyniki są zapisywane w folderach przebiegów z datą i godziną w
`Documents\SystemEqualizer\LiveTests`.

Szczegóły: [`GUI_LIVE_TESTS.md`](GUI_LIVE_TESTS.md).

---

## 9. Budowanie

**Linux (DSP, demon, testy):**

```bash
sudo apt install cmake libpipewire-0.3-dev
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j$(nproc)
ctest --test-dir build --output-on-failure
```

**Windows (DLL APO):** otwórz `Equalizer.sln` w Visual Studio i zbuduj
**Equalizer** dla Release|x64. Testy COM i rejestru, tylko dla Windows, to
projekty **EqualizerRegistryUtilTests** i **EqualizerComExportsTests** w
tym samym rozwiązaniu. Build CMake też działa na Windows po uruchomieniu
`vcvars64.bat`.

**GUI:** `dotnet build GUI`, potem `dotnet test GUI.Tests`. Testy używają
sztucznego uruchamiacza procesów i folderów tymczasowych i nigdy nie
odtwarzają dźwięku.

**CurveGen:** `cd CurveGen`, `pip install -e ".[dev]"`, potem
`pytest tests/`. Narzędzia na żywo potrzebują też `sounddevice` i
`soundcard`.

Wymagania i szczegóły: [`README.md`](README.md),
[`TEST_PLAN.md`](TEST_PLAN.md), fazy 0–1.

---

## 10. Korekcja pomieszczenia krok po kroku

Przebieg, który działa dziś na Windows z zainstalowanym Equalizer APO:

1. **Zmierz** pomieszczenie kartą Measure & Test w GUI albo
   `livetest.py capture`. Każda metoda się nada; domyślna jest MLS. Zrób
   co najmniej dwa pomiary i sprawdź, czy się powtarzają.
2. **Wygeneruj** krzywą:
   `eq-curvegen eqapo --input room_ir.wav --ir --output room_curve.txt`.
   W GUI użyj **Auto-EQ from this IR** na karcie EQ.
3. **Zastosuj** ją: dodaj `Include: room_curve.txt` do `config.txt`
   Equalizer APO. GUI robi to w ramach sesji testowej.
4. **Zmierz ponownie** i porównaj z przewidywaniem.
5. **Dopracuj:** poprawiaj warstwy graficzną i użytkownika na ucho albo na
   podstawie pomiaru. Możesz też wykonać kolejne przejście, zostawiając
   wcześniejszą krzywą na miejscu.

W prawdziwym pomieszczeniu w przebiegu 1 dwa przejścia sprowadziły
odchylenie RMS powyżej 100 Hz z 4,19 dB do 0,90 dB.

**Nieskalibrowany mikrofon** koryguje mikrofon, głośnik i pomieszczenie
razem. Do krzywej, której będziesz słuchać, użyj mikrofonu pomiarowego z
jego plikiem kalibracji.

Szczegóły: [`TEST_PLAN.md`](TEST_PLAN.md), faza 3,
[`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) L3.

---

## 11. Testy

| Poziom | Co | Gdzie |
|---|---|---|
| Jednostkowe | Matematyka DSP, PartitionedConvolver, OverlapAdd, EqPipeline, matematyka bloku APO, EqState, IPC przez prawdziwe gniazdo (POSIX) albo potok nazwany (Windows), bufor dryfu i dopasowanie urządzeń WASAPI (ctest); prawdziwy demon z `--no-audio` (pytest, xUnit); COM i rejestr (projekty Visual Studio); CurveGen (pytest); modele widoków i usługi GUI (xUnit) | każda maszyna |
| L0 | Inwentaryzacja: urządzenia, zainstalowane APO, rejestr | maszyna testowa |
| L1 | Bramka offline: wszystko powyżej przechodzi | maszyna testowa, VM |
| L2 | **Cyfrowy loopback:** odtwarzanie przez działający silnik Windows i nagranie po APO. Sprawdza, czy Equalizer APO dokładnie stosuje każdą konfigurację z CurveGen; próg to 0,25 dB. | host, VM `eq-win` |
| L3 | **Pętla akustyczna:** głośnik → mikrofon → krzywa → zastosowanie → ponowny pomiar | użytkownik przy głośnikach |
| L4 | Repozytoryjne APO wewnątrz `audiodg.exe`, mierzone loopbackiem | host (administrator), VM `eq-win` |
| L5 | Demon w działającym grafie PipeWire; próg to 0,05 dB od modelu | VM `eq-linux` |
| L6 | Test dymny GUI na pulpicie Windows | jeszcze niewykonany |
| L7 | eq-daemon na Windows (WASAPI): przezroczystość, krzywa, FIR, dryf, powrót po awarii, przebieg w GUI | jeszcze niewykonany |

VM to jednorazowe maszyny VirtualBox, przywracane z czystego snapshotu przed
każdym przebiegiem: `python vm/linux/run_tests.py` i
`python vm/windows/run_tests.py`. Zob. [`vm.md`](vm.md).

Szczegóły: [`ARCHITECTURE.md`](ARCHITECTURE.md) §9,
[`TEST_PLAN.md`](TEST_PLAN.md), [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md).

---

## 12. Co zostało sprawdzone

Streszczenie [`TEST_RESULTS.md`](TEST_RESULTS.md); liczby są zmierzone, a
nie wymodelowane.

| Co | Wynik | Przebieg |
|---|---|---|
| Pętla korekcji pomieszczenia na prawdziwym sprzęcie | RMS powyżej 100 Hz: 4,19 → 1,61 → **0,90 dB** w dwóch przejściach; powtarzalność 0,09 dB | 1 |
| Demon w działającym grafie PipeWire | 12/12 scenariuszy; każda odpowiedź w granicach 0,05 dB od modelu; bypass bit w bit | 3 |
| Equalizer APO stosujący konfiguracje z CurveGen (VM i host) | **0,000 dB** dla graficznej, parametrycznej, osobnej dla kanałów i kontroli negatywnej z wyciekiem | 4, 5 |
| L2.4 przy pełnej skali | 0,135 dB; szczyt ustala ogranicznik wyjściowy Windows | 4, 5 |
| Repozytoryjne APO w `audiodg.exe` (VM i host) | wkompilowana krzywa zastosowana raz, w granicach **0,014 dB** | 4, 6 |
| Plik presetu repozytoryjnego APO, wczytany podczas odtwarzania (VM) | parametryczny osobno dla głośników w granicach **0,006 dB**, FIR 4096 współczynników w granicach **0,014 dB**; FIR dla złej częstotliwości odrzucony | 11 |
| Testy jednostkowe | pytest 291, GUI.Tests 47, ctest 8 (Linux) / 7 (Windows); projekty testów COM i rejestru przechodzą | najnowszy |

Defekty znalezione w tych przebiegach i naprawione (numerowane F1–F22 w
[`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) §3):

- EQ w APO nigdy nie przetwarzał dźwięku, a jego wzmocnienie domyślnie
  wynosiło zero.
- Rejestracja APO zapisywała katalog do klucza, którego Windows nie czyta
  (F15).
- APO odmawiało agregacji COM, więc audiodg działał bez niego (F17).
- Wartości `Fc` z trzema miejscami po przecinku Equalizer APO czytał jako
  tysiące, co wyciszało każdą konfigurację parametryczną (F20).
- Demon się nie kompilował, trzymał stały projekt dla 48 kHz i wysypywał
  się przy zamykaniu (F8–F10).
- `eq-curvegen` padał na konsoli w cp1252 (F12).
- Solver pasm działał pasmo po paśmie, a teraz rozwiązuje je razem (#3).

---

## 13. Znane ograniczenia

- **Krzywe osobne dla kanałów docierają do demona tylko jako lista
  filtrów.** Krzywe parametryczne, korektor graficzny ISO 15/31-pasmowy,
  półki i korekcje osobne dla głośników (filtry zawężone do kanałów,
  wzmocnienia kanałów) docierają do niego przez `set_filters`, ale jego etap
  FIR (warstwa krzywej projektu EQ) to jeden filtr dla wszystkich kanałów,
  a sam projekt EQ nie ma jeszcze warstwy osobnej dla kanałów. APO dla
  Windows bierze ten sam preset z pliku (filtry, wzmocnienia kanałów,
  preamp, FIR); zapisuje go **Apply to Windows APO** w karcie EQ, a IPC
  nie jest potrzebne, bo APO sprawdza plik samo. FIR musi tam być
  zaprojektowany dla częstotliwości miksu punktu końcowego, inaczej
  zostaje odrzucony.
- **Brak korekcji fazy, a precyzyjna część to IIR.** Każda warstwa jest
  minimalnofazowa; szczegółowy auto-EQ to biquady, a FIR (domyślnie 16384
  współczynniki, ok. 2,9 Hz rozdzielczości przy 48 kHz; do 65536 od
  silnika partycjonowanego) trzyma tylko warstwę krzywej. Zamierzone
  ustawienie domyślne to precyzyjny FIR plus IIR dla półek i szerokich
  dzwonów; kroki w tę stronę (dłuższy FIR partycjonowany, zrobiony;
  auto-EQ jako FIR; opcjonalna korekcja mieszanofazowa z
  budżetem opóźnienia) są w `ARCHITECTURE.md` §6.4.
- **Windows:** demon korektuje wyjście jednego urządzenia na drugie, a nie
  cały system (to robi APO), a jego strumieniowania jeszcze nie zmierzono
  (`LIVE_TEST_PLAN.md` L7). Repozytoryjne APO nie ma IPC; krzywą czyta z
  pliku presetu (`ARCHITECTURE.md` §3).
- **macOS:** brak backendu audio.
- **Odniesienie do 1 kHz:** defekt dokładnie przy 1 kHz jest z konstrukcji
  niewidoczny dla korekcji.
- **Niskie częstotliwości:** poniżej ok. 62 Hz niepewność pomiaru to
  ok. ±1 dB.
- **Dwa serializatory presetów** (C# i Python) są zgodne tylko z
  konwencji.
- **Jeszcze niewykonane:** L3 w komorze bezechowej (zaplanowane na
  2026-11-30), L6, sprawdzenie półek LSC/HSC z Equalizer APO na loopbacku i
  drugi format plików pomiarowych (istnieje tylko punkt rozszerzenia
  loadera).

Szczegóły: [`ARCHITECTURE.md`](ARCHITECTURE.md) §7.

---

## 14. Pułapki dla współtwórców

Pełna lista jest w głównym `CLAUDE.md`. Te, które kosztowały najwięcej:

- Nie trzymaj stanu DSP w statycznej zmiennej lokalnej funkcji w APO i nie
  rekonfiguruj `m_eq` w locie bez odgrodzenia callbacku czasu
  rzeczywistego.
- Nie rób z `Equalizer` z powrotem WRL-owego `RuntimeClass`; audiodg go
  agreguje.
- Nigdy nie zapisuj `Fc` dla Equalizer APO z dokładnie trzema miejscami po
  przecinku.
- Każda konfiguracja zapisywana przez CurveGen musi się parsować przez
  `tools/loopback.parse_eqapo`. Nowy typ filtra dodawaj do zapisu i parsera
  jednocześnie.
- Wyjście `eq-curvegen` musi pozostać w ASCII (potoki na Windows używają
  cp1252).
- W konfiguracjach wielokanałowych zapisuj preamp przed pierwszą linią
  `Channel:` i kończ plik `Channel: all`.
- Nie oceniaj krzywej graficznej po wzmocnieniu jednego pasma; oceniaj
  dostarczoną odpowiedź.
- Rejestr urządzenia: `{d04e05a6…}` wymienia APO, `{d3993a3f…}` wymienia
  tryby przetwarzania. Zapisuj `FxProperties` tylko przez
  `vm/windows/set_fx.ps1`.
- `.vcxproj`: nagłówki idą do `<ClInclude>`, a każda konfiguracja
  potrzebuje `stdcpp17` i `runtimeobject.lib`.
- Dokumentacja: zmieniaj `docs/en/` i `docs/pl/` w tym samym commicie.

---

## 15. Słowniczek

| Termin | Znaczenie |
|---|---|
| APO | Audio Processing Object: wtyczka COM, którą silnik audio Windows uruchamia na dźwięku urządzenia |
| audiodg | `audiodg.exe`, proces silnika audio Windows, który hostuje APO |
| Biquad | filtr IIR drugiego rzędu, podstawowy element każdego EQ tutaj |
| Filtr szczytowy (PK) / półka (LSC, HSC; LS, HS według narożnika) | filtr podbijający lub tłumiący wokół jednej częstotliwości / poniżej lub powyżej jednej częstotliwości |
| LP / HP / BP / NO / AP | filtr dolnoprzepustowy, górnoprzepustowy, pasmowoprzepustowy, notch (wąskie głębokie wycięcie) i wszechprzepustowy (zmienia tylko fazę) |
| Q | ostrość filtra; wyższe Q to węższe pasmo |
| IR | odpowiedź impulsowa, z której liczona jest charakterystyka częstotliwościowa |
| Sweep / MLS / H1 | trzy metody pomiaru (§7.1) |
| Koherencja | 0–1 dla każdej częstotliwości: jaką część nagrania wyjaśnia odtworzony sygnał |
| Loopback | nagrywanie tego, co silnik audio wysyła do urządzenia, cyfrowo, po APO |
| RT, bezpieczny dla RT | czas rzeczywisty; kod, który nigdy nie alokuje, nie blokuje i nie czeka na wątku audio |
| Preamp | stałe wzmocnienie przed filtrami, zwykle ujemne, żeby zostawić zapas |
| dBFS | decybele względem cyfrowej pełnej skali |
| Korektor graficzny / parametryczny | stałe pasma z regulowanym wzmocnieniem / filtry z dowolną częstotliwością, Q i wzmocnieniem |
| Krzywa Harman | krzywa preferencji słuchaczy z łagodnym podbiciem basu i opadającymi wysokimi |
| Krzywa docelowa (house curve) | odpowiedź, jaką chcesz mieć po korekcji: płaska, Harman albo z własnego pliku |

---

## 16. Spis dokumentów

| Dokument | Zawartość |
|---|---|
| [`README.md`](README.md) | szybki start, budowanie, struktura |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | przepływ danych, model bezpieczeństwa RT, szczegółowo każdy moduł, znane problemy, pokrycie testami |
| [`ipc_protocol.md`](ipc_protocol.md) | opis poleceń IPC |
| [`curvegen-tools.md`](curvegen-tools.md) | narzędzia nagrywania i testów na żywo |
| [`GUI_LIVE_TESTS.md`](GUI_LIVE_TESTS.md) | lista kontrolna operatora dla testów w GUI i warstw EQ |
| [`TEST_PLAN.md`](TEST_PLAN.md) | weryfikacja od początku do końca, od świeżego checkoutu do prawdziwego pomieszczenia (fazy 0–5) |
| [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) | testy na działającym silniku audio (L0–L6), ustalenia F1–F22 |
| [`TEST_RESULTS.md`](TEST_RESULTS.md) | każdy przebieg, z liczbami |
| [`LOCAL_TEST_GUIDE.md`](LOCAL_TEST_GUIDE.md) | ręczne testy lokalne |
| [`vm.md`](vm.md) | testowe VM |
| [`REPORT_APO_INSTALL_ATTEMPTS.md`](REPORT_APO_INSTALL_ATTEMPTS.md) | historia problemów z instalacją APO |
| [`report.md`](report.md) | raport techniczny ze stycznia 2026 |
