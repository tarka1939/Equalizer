# Plan testów

*[English](../en/TEST_PLAN.md) · Polski*

Plan weryfikacji System Equalizer od początku do końca, od czystego checkoutu
po prawdziwą akustyczną pętlę korekcji pomieszczenia.

Każde polecenie i każdy oczekiwany wynik poniżej zostały wykonane na
Windows 11 z Visual Studio 2026 Community (MSVC 14.51) na commicie scalającym
`72a146eb`. Liczby podane jako oczekiwane wyjście są **zmierzone**, a nie
szacowane.

Powiązane dokumenty:

- [`LOCAL_TEST_GUIDE.md`](LOCAL_TEST_GUIDE.md) — ręczna procedura instalacji /
  rejestracji / weryfikacji / odinstalowania APO, do której odwołuje się
  faza 4.
- [`ARCHITECTURE.md`](ARCHITECTURE.md) §7 — znane luki, z odwołaniami niżej.
- [`README.md`](README.md) — przegląd budowania.
- [`TEST_RESULTS.md`](TEST_RESULTS.md) — co faktycznie się stało przy
  wykonaniu tego planu, łącznie z liczbami fazy 3.
- [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) — weryfikacja na działającym
  silniku audio. Fazy 0–2 stąd są jego bramką; jego cyfrowe kontrole przez
  loopback dają fazom 3 i 4 dokładne kryterium zaliczenia.

---

## Zakres

| Faza | Czego dowodzi | Potrzebny sprzęt | Czas |
|---|---|---|---|
| 0 | Narzędzia nadają się do użytku | — | 5 min |
| 1 | Wszystko się buduje i wszystkie testy jednostkowe przechodzą | — | 10 min |
| 2 | Matematyka generowania krzywych jest poprawna (deterministycznie) | — | 5 min |
| 3 | **Prawdziwa korekcja pomieszczenia działa od początku do końca** | Mikrofon + głośniki | 45 min |
| 4 | Repozytoryjne APO dla Windows ładuje się i przetwarza dźwięk | Urządzenie audio Windows | 30 min |
| 5 | Ścieżka demona linuksowego | Linux + PipeWire | dziś niewykonalne |

Fazy 0–2 nie potrzebują sprzętu i powinny przejść w 100%. Faza 3 to
prawdziwy rezultat. Faza 4 jest opcjonalna i zmienia globalny dla maszyny
stan rejestru.

### Co nie jest objęte i dlaczego

| Obszar | Stan |
|---|---|
| `daemon/pipewire_backend.cpp` | Nigdy niekompilowany — na żadnej dotychczas używanej maszynie nie było `libpipewire-0.3-dev`. Nieudowodniony. |
| Dźwięk demona na Windows | `wasapi_backend.cpp` przechwytuje loopback jednego wyjścia i odtwarza na drugie. Ma testy jednostkowe (dopasowanie urządzeń, bufor dryfu), ale jeszcze nie przetworzył prawdziwego dźwięku — `LIVE_TEST_PLAN.md` L7. |
| IPC na Windows (demon ↔ GUI) | Potok nazwany po obu stronach (`ARCHITECTURE.md` §7.2), testowany z prawdziwym demonem z `--no-audio`. |
| Ścieżka FIR / splotu | Jej jedynym producentem jest warstwa krzywej projektu EQ (`curvegen/fir.py`, minimalnofazowy, domyślnie 16384 współczynniki, najwyżej 65536), wysyłana przez `eq-curvegen send` i **Apply to eq-daemon** w GUI. Współczynniki są projektowane dla jednej częstotliwości próbkowania. Sama korekcja pomieszczenia nadal idzie przez filtry, nie przez FIR. |
| Dekonwolucja sweepu | Niezaimplementowana. Zob. ostrzeżenie w fazie 3. |

---

## Faza 0 — Środowisko

### 0.1 Aktywuj narzędzia MSVC

Ani MSVC, ani CMake, ani Ninja nie są na `PATH`. Każdy krok C++ poniżej
zakłada powłokę przygotowaną w ten sposób. Uruchom z wiersza **`cmd`** w
katalogu głównym repozytorium:

```cmd
call "C:\Program Files\Microsoft Visual Studio\18\Community\VC\Auxiliary\Build\vcvars64.bat"
set "PATH=C:\Program Files\Microsoft Visual Studio\18\Community\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin;C:\Program Files\Microsoft Visual Studio\18\Community\Common7\IDE\CommonExtensions\Microsoft\CMake\Ninja;%PATH%"
```

> ⚠️ **Wpisz to jako dwie osobne linie.** Nie łącz ich przez `&` w jednej
> linii i nie opakowuj w `cmd /c "... & ..."`. `cmd` rozwija `%PATH%`, gdy
> *parsuje* linię, a nie gdy ją wykonuje, więc jednolinijkowiec podstawia
> PATH sprzed uruchomienia `vcvars64.bat` i po cichu odrzuca wszystko, co
> dodał plik wsadowy — wtedy `cl` i `msbuild` nie są znajdowane. Ta sama
> pułapka czasu parsowania dotyczy `%errorlevel%`:
> `somecommand & echo %errorlevel%` zgłasza kod z *poprzedniego* polecenia.
> Używaj osobnych linii albo pliku `.bat` (parsowanego linia po linii).

**Oczekiwane:** `cl`, `msbuild`, `cmake` i `ninja` są znajdowane.

```cmd
where cl & where msbuild & where cmake & where ninja
```

Sprawdzone ścieżki wyjścia: `...\VC\Tools\MSVC\14.51.36231\bin\Hostx64\x64\cl.exe`,
`...\MSBuild\Current\Bin\amd64\MSBuild.exe` i dwa dołączone wpisy
`...\CommonExtensions\Microsoft\CMake\...`. `INFO: Could not find files for
the given pattern(s)` dla `cl` lub `msbuild` oznacza, że narzędzia się nie
aktywowały — przeczytaj ponownie ostrzeżenie wyżej.

> Do buildów 32-bitowych użyj zamiast tego `vcvars32.bat`. 32-bitowe APO nie
> może się załadować w silniku audio x64, więc Win32 to tylko kontrola
> kondycji builda, nigdy cel wydania.

### 0.2 Utwórz środowisko Pythona

```cmd
python -m venv .venv && .venv\Scripts\python.exe -m pip install -q -e "CurveGen[dev]"
```

**Oczekiwane:** kod wyjścia 0. Potwierdź:

```cmd
.venv\Scripts\python.exe -c "import numpy,scipy,matplotlib,jsonschema,pytest; print('deps ok')"
```

**Oczekiwane:** `deps ok`

### 0.3 .NET

```cmd
dotnet --version
```

**Oczekiwane:** SDK 8.0 lub nowszy. GUI celuje w `net8.0`; nowszy SDK
działa bez problemu (sprawdzone na 10.0.302).

---

## Faza 1 — Bramka budowania i testów jednostkowych

Każdy krok tutaj musi przejść, zanim dotkniesz sprzętu. Porażka oznacza:
zatrzymaj się i napraw; nie przechodź do fazy 3.

### 1.1 Wieloplatformowy build CMake + ctest

```cmd
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release && cmake --build build && ctest --test-dir build --output-on-failure
```

**Oczekiwane:**

```
100% tests passed, 0 tests failed out of 7
```

Te 7 to `dsp_tests`, `overlap_add_tests`, `eq_pipeline_tests`,
`band_equalizer_tests`, `apo_dsp_tests`, `eq_state_tests`,
`wasapi_backend_tests`.

> `ipc_server_tests` **celowo nie ma na Windows** — steruje prawdziwym
> gniazdem domeny Unix i jest osłonięty przez `if(NOT PLATFORM_WINDOWS)`. Na
> Linuksie powinieneś zobaczyć 8 testów, a nie 7.

### 1.2 DLL APO — wszystkie cztery konfiguracje

```cmd
for %C in (Release Debug) do for %P in (x64 Win32) do msbuild Equalizer\Equalizer.vcxproj /p:Configuration=%C /p:Platform=%P /v:minimal /nologo
```

**Oczekiwane:** cztery linie `Equalizer.vcxproj -> ...\Equalizer.dll`, bez
błędów.

> Ten krok pilnuje dwóch historycznych pułapek. Nagłówki muszą zostać w
> `<ClInclude>` — nagłówek w `<ClCompile>` dawał `Equalizer.obj`, który
> kolidował z prawdziwym i powodował, że linkowanie zawodziło
> **sporadycznie**. A oba pliki `.vcxproj` potrzebują
> `<LanguageStandard>stdcpp17</LanguageStandard>` oraz `runtimeobject.lib`.
> Zob. pułapki w [`CLAUDE.md`](../../CLAUDE.md).

### 1.3 Zestawy testów tylko dla Windows

```cmd
msbuild Equalizer\tests\EqualizerRegistryUtilTests.vcxproj /p:Configuration=Release /p:Platform=x64 /v:minimal /nologo && msbuild Equalizer\tests\EqualizerComExportsTests.vcxproj /p:Configuration=Release /p:Platform=x64 /v:minimal /nologo
```

Potem uruchom oba:

```cmd
Equalizer\tests\x64\Release\EqualizerRegistryUtilTests.exe & Equalizer\tests\x64\Release\EqualizerComExportsTests.exe
```

**Oczekiwane:**

```
28 checks, 0 failures
42 checks, 0 failures
```

Oba kończą się kodem 0. `RegistryUtilTests` pisze tylko do roboczego klucza
`HKEY_CURRENT_USER` i nie potrzebuje uprawnień administratora.

Najważniejsza kontrola tutaj to
`ApoProcess_AppliesTheCurveConfiguredByLockForProcess` — steruje ścieżką
`LockForProcess()` → `APOProcess()` i sprawdza, że skonfigurowana krzywa jest
faktycznie słyszalna. Jeśli ta nie przejdzie, APO nie stosuje EQ i faza 4 nie
ma sensu.

### 1.4 Zestaw Pythona

```cmd
.venv\Scripts\python.exe -m pytest CurveGen/tests -q
```

**Oczekiwane:**

```
188 passed, 2 warnings
```

Oba ostrzeżenia są oczekiwane i oba oznaczają, że funkcja działa:
`test_output_length_matches_bands` celowo prosi o pasmo 20 Hz z pomiaru,
który zaczyna się od 23,4 Hz, sprawdzając ostrzeżenie o wyjściu poza zakres;
a `test_parametric.py` podaje solverowi parametrycznemu już płaską
odpowiedź, sprawdzając jego ostrzeżenie „nie umieszczono żadnych filtrów”.

### 1.5 GUI

```cmd
dotnet build GUI/GUI.csproj -c Release --nologo
```

**Oczekiwane:** `0 Warning(s)`, `0 Error(s)`.

### 1.6 Smoke test demona (Windows)

```cmd
build\msvc\daemon\eq-daemon.exe --list-devices
build\msvc\daemon\eq-daemon.exe --no-audio
```

**Oczekiwane:** pierwsze wypisuje urządzenia odtwarzające i nagrywające i
kończy się kodem 0. Drugie nie otwiera żadnego urządzenia, nasłuchuje na
`\\.\pipe\eq-daemon` i działa do Ctrl+C; `eq-curvegen send --preset <preset>`
z innego okna dostaje odpowiedź. Jeśli demon już działa, drugi nie
wystartuje (jeden na nazwę potoku). `build.ps1 -Test` sprawdza to samo na
prywatnym potoku (`test_daemon_ipc.py`, `IpcClientTests`).

---

## Faza 2 — Autotest CurveGen ze znaną odpowiedzią

Sprawdza matematykę pomiar → korekcja na syntetycznym pomieszczeniu, którego
odpowiedź jest znana w postaci zamkniętej. Mikrofon nie jest potrzebny.
**Uruchamiaj to przed każdą prawdziwą sesją pomiarową** — trwa sekundy i
natychmiast wyłapuje zepsutą instalację.

> Pracuj w katalogu roboczym poza repozytorium albo licz się z tym, że
> `make_test_ir.py` pokaże się jako nieśledzony. `*.wav` i `build/` są w
> gitignore; zabłąkany `.py` w katalogu głównym repozytorium nie. Jeśli
> uruchamiasz z innego miejsca, wywołuj venv ścieżką bezwzględną zamiast
> pokazanej niżej względnej `.venv\Scripts\...`.

### 2.1 Wygeneruj syntetyczną odpowiedź impulsową

Zapisz jako `make_test_ir.py`:

```python
"""Synthetic IR with a KNOWN response: +8 dB resonance at 125 Hz, -6 dB dip at 2 kHz."""
import numpy as np, scipy.signal as sg, scipy.io.wavfile as wav

SR, N = 48000, 16384

def peaking(fc, q, gain_db, sr=SR):
    A = 10 ** (gain_db / 40); w = 2 * np.pi * fc / sr
    al = np.sin(w) / (2 * q); c = np.cos(w)
    b = np.array([1 + al * A, -2 * c, 1 - al * A])
    a = np.array([1 + al / A, -2 * c, 1 - al / A])
    return b / a[0], a / a[0]

ir = np.zeros(N); ir[0] = 1.0
for fc, q, g in [(125.0, 1.0, 8.0), (2000.0, 1.0, -6.0)]:
    b, a = peaking(fc, q, g)
    ir = sg.lfilter(b, a, ir)

ir = np.concatenate([np.zeros(120), ir])[:N]   # peak ~2.5 ms in, like a real export
ir /= np.max(np.abs(ir))
wav.write("synthetic_ir.wav", SR, ir.astype(np.float32))
print("wrote synthetic_ir.wav")
```

```cmd
.venv\Scripts\python.exe make_test_ir.py
```

### 2.2 Uruchom na niej potok

```cmd
.venv\Scripts\eq-curvegen.exe eqapo --input synthetic_ir.wav --ir --mode graphic --output synthetic_config.txt
```

**Oczekiwane — to zmierzone wartości, tolerancja ±0,3 dB:**

```
 Band (Hz)  Correction (dB)
 ─────────  ───────────────
      31    -1.57
      62    -0.92
     125    -9.01      <-- odwraca rezonans pomieszczenia +8 dB
     250    -0.98
     500    -1.00
    1000    -0.90
    2000    +4.84      <-- wypełnia dołek pomieszczenia -6 dB
    4000    -0.97
    8000    -1.30
   16000    -1.99

 Preamp:    -4.07 dB
```

**Kryteria zaliczenia:**

- 125 Hz to duża **ujemna** korekcja (≈ −9 dB) — podbicie pomieszczenia jest
  ścinane.
- 2 kHz to **dodatnia** korekcja (≈ +4,8 dB) — dołek pomieszczenia jest
  wypełniany.
- Każde inne pasmo jest w okolicy **−1 dB**, wszystkie w granicach kilku
  dziesiątych od siebie.
- Preamp jest ujemny i mniej więcej równy najgorszemu podbiciu kaskady.

**Jak czytać płaskie pasma.** Pomieszczenie jest płaskie wszędzie poza
125 Hz i 2 kHz, więc te osiem pasm „powinno” pokazywać 0,00. Zamiast tego
pokazują ≈ −1 dB i to jest poprawne: zbocze dołka przy 2 kHz sięga do 1 kHz,
więc sam punkt odniesienia leży ≈ 0,9 dB niżej, a każde pasmo jest wyrażone
względem niego. Wynikiem jest szerokopasmowe przesunięcie −0,9 dB — stała,
którą pochłania preamp i Twoje pokrętło głośności. Liczy się to, że osiem
płaskich pasm jest *równych sobie*; rozrzut między nimi to defekt
nakładania się kaskady (issue #3).

> **Te liczby zmieniły się, gdy pojawił się solver kaskadowy**, a stare są
> użytecznym kontrastem. Odwracanie punktowe dawało −2,35 / −4,28 / −9,56 /
> −4,21 / −1,92 / 0,00 / +4,09 / +0,05 / −1,41 / −1,72: płaskie pasma
> rozrzucają się na 4,3 dB zamiast trzymać się razem, bo wzmocnienie każdego
> pasma wybierano bez pytania, co już robią jego sąsiedzi. Błąd resztkowy
> względem znanego pomieszczenia spadł z 2,27 dB RMS do 0,11 dB.

- 1 kHz nie pokazuje już dokładnie 0,00. To oczekiwane i nie jest regresją:
  przy nakładających się pasmach *wartość* wzmocnienia w paśmie odniesienia
  nie jest *dostarczaną* tam odpowiedzią, a solver celuje w tę drugą.
  Ograniczenie u podstaw pozostaje bez zmian — defekt położony dokładnie przy
  1 kHz nadal jest niewidoczny, bo wszystko jest mierzone względem niego
  (`ARCHITECTURE.md` §6/§7.4).

**Jeśli 125 Hz wraca w okolicy zera albo ze złym znakiem**, czytnik IR psuje
wejście — to był prawdziwy błąd (pełnej długości okno Hanna niszczyło IR,
których szczyt leżał blisko początku pliku, z błędem do 13,7 dB). Uruchom
ponownie fazę 1.4.

### 2.3 Potwierdź wygenerowaną konfigurację

```cmd
type synthetic_config.txt
```

**Oczekiwane:** linia `Preamp: -4.07 dB`, a po niej dziesięć linii
`Filter N: ON PK Fc <hz> Hz Gain <db> dB Q 1.00`, których wzmocnienia
zgadzają się z tabelą wyżej.

---

## Faza 3 — Prawdziwa pętla akustyczna (właściwy rezultat)

To główna ścieżka. Przepuszcza wygenerowaną krzywą przez **Equalizer APO**
(dojrzały silnik zewnętrzny, <https://equalizerapo.com>), co oddziela pytanie
„czy nasza matematyka generowania krzywych jest poprawna?” od „czy nasze
własne APO działa?”.

> ### Przeczytaj przed pomiarem
>
> **Pakiet `curvegen` nie ma narzędzi do przechwytywania i nie robi
> dekonwolucji.** Tylko *czyta* pliki WAV. To, co mu podasz, ma ogromne
> znaczenie:
>
> | Wejście | Użycie | Wynik |
> |---|---|---|
> | Odpowiedź impulsowa z REW, przez `--ir` | ✅ **Rób tak** | Poprawny |
> | Odpowiedź impulsowa z `CurveGen/tools/capture.py`, przez `--ir` | ✅ **Albo tak** | Poprawny — zwalidowane offline do ≤0,35 dB powyżej 125 Hz |
> | Nagranie białego szumu, bez `--ir` | ⚠️ Do przyjęcia | Poprawny, ale słabe pobudzenie |
> | **Nagranie sweepu, bez `--ir`** | ❌ **Nigdy** | Po cichu błędny i najłatwiejszy błąd do popełnienia teraz, gdy to repozytorium ma narzędzia do sweepu — przeanalizuj *nagranie* zamiast zdekonwolwowanej IR albo pomiń `--ir`, a dostaniesz to. Zmierzone: −12,00 dB przy 31 Hz, +12,00 dB przy 16 kHz, dwa pasma przyklejone do limitu obcinania, preamp −13,16 dB. |
> | **Nagranie różowego szumu, bez `--ir`** | ❌ **Nigdy** | Po cichu błędny — różowy szum z definicji opada o −3 dB/oktawę, co potok „koryguje” w podbicie +3 dB/oktawę. Słyszalnie o wiele za jasno i nic tego nie wykrywa. |
>
> Wiersze sweepu i różowego szumu to *ta sama* porażka przy *tym samym*
> nachyleniu. Sweep logarytmiczny jest z konstrukcji różowy: spędza równy
> czas na oktawę, więc oddaje równą energię na oktawę, więc jego energia na
> herc spada o 3 dB/oktawę. Zmierzone na wyjściu samego `tools/sweep.py`:
> −3,02 dB/oktawę przy teoretycznych −3,01. To poprawne dla sweepu i zabójcze
> dla potoku, który nie ma jak odróżnić nachylonego pobudzenia od nachylonego
> pomieszczenia.
>
> Żaden czytnik nie wydziela sygnału pobudzenia — dekonwolucja musi nastąpić,
> zanim CurveGen zobaczy plik, i to właśnie robią REW i `capture.py`
> (`capture.py` zapisuje IR, nigdy surowe nagranie, więc normalny przebieg
> jest bezpieczny). Zob. blok ostrzeżenia na początku
> `CurveGen/curvegen/measurement.py`.

### 3.1 Przechwyć pomiar „przed”

Każde z poniższych narzędzi daje akceptowalną odpowiedź impulsową. **Przebieg
zapisany w `TEST_RESULTS.md` faktycznie użył opcji B**, bo na tamtej maszynie
nie było zainstalowanego REW.

#### Opcja A — [REW](https://www.roomeqwizard.com/)

1. Skalibruj mikrofon i ustaw poziomy.
2. Wykonaj pomiar sweepem sinusoidalnym w miejscu odsłuchu.
3. **Wyeksportuj odpowiedź impulsową jako WAV** (nie odpowiedź
   częstotliwościową): `File → Export → Export impulse response as WAV`.
   Zapisz jako `room_before.wav`.

#### Opcja B — repozytoryjne przechwytywanie sweepu

```cmd
pip install sounddevice
python capture.py --list
```

Uruchamiaj oba **z `CurveGen/tools`** (`capture.py` importuje `sweep` jako
moduł sąsiedni). Wybierz z tej listy urządzenie odtwarzające i mikrofon
dowolnym unikalnym fragmentem ich nazw (domyślnie: `OUT_DEV` / `IN_DEV` na
początku `capture.py`):

```cmd
python capture.py room_before.wav 0.10 --out-dev DC04U --in-dev "Zestaw mikrofonów"
```

Drugi argument to amplituda odtwarzania. `capture.py` wypisuje szczyt wejścia
i SNR dla każdego nagrania i sygnalizuje przesterowanie — celuj w szczyt w
okolicy −6 dBFS. Wykonaj krótką drabinkę (0,06 / 0,10 / 0,13) i zachowaj
najlepsze. Jeśli nic nie daje jednocześnie odpowiedniego szczytu i SNR,
pomieszczenie jest za głośne; zmierz później, zamiast podnosić poziom. Zob.
[`curvegen-tools.md`](curvegen-tools.md).

**Oczekiwane (każda opcja):** WAV, którego szczyt jest wyraźnie widoczny
blisko początku. Każda pozycja szczytu jest w porządku — czytnik wyśrodkowuje
go wewnętrznie przed okienkowaniem.

> **Zanim zaufasz porównaniom przed/po, zmierz powtarzalność.** Wykonaj trzy
> następujące po sobie pomiary niezmienionego pomieszczenia i porównaj je
> pasmo po paśmie. W zapisanym przebiegu rozrzut powyżej 100 Hz wynosił
> 0,04 dB średnio / 0,09 dB maks., i to sprawia, że późniejsza różnica
> przed/po jest sygnałem, a nie rozrzutem. Nieskalibrowany mikrofon wystarczy
> — musi być tylko powtarzalny, a nie dokładny — ale zob. zastrzeżenie w §3.3.

### 3.2 Wygeneruj krzywą korekcji

```cmd
.venv\Scripts\eq-curvegen.exe eqapo --input room_before.wav --ir --harman --mode graphic --output room_curve.txt
```

(`--mode graphic`, bo ta procedura i każdy zapisany według niej przebieg
używają stałej siatki 10 pasm. Od 2026-11-28 domyślnym trybem `eqapo` jest
`parametric`, opisany niżej dopasowany auto-EQ.)

**Oczekiwane:** tabela pasm plus `room_curve.txt`. Sprawdź ją przed
słuchaniem:

- Korekcje powinny w większości mieścić się w ±12 dB (limit obcinania).
  **Wiele pasm przyklejonych dokładnie do ±12,00 oznacza, że coś jest nie
  tak** — najpewniej wejście niebędące IR albo niezdekonwolwowana IR.
- Pasmo 1 kHz pokaże ≈ 0,00 dB. Oczekiwane, nie błąd.
- Jeśli zobaczysz `UserWarning: Band centre(s) ... lie outside the measured
  range`, Twój pomiar nie obejmuje tych pasm; ich wartości są ekstrapolowane i
  nie należy im ufać.

Dodaj `--max-gain 6` dla łagodniejszej pierwszej próby i `--q <wartość>`,
jeśli zamierzasz zmienić Q — wpływa zarówno na wyliczone wzmocnienia, jak i na
obliczenie zapasu, więc pozostają spójne.

#### Tryb parametryczny (dopasowany auto-EQ, domyślny dla `eqapo`)

Powyższe polecenie dopasowuje dziesięć filtrów do stałych środków pasm ISO ze
wspólnym Q. `--mode parametric` -- domyślny, gdy `--mode` jest pominięte --
pozwala zamiast tego solverowi wybrać częstotliwość środkową i Q każdego
filtra:

```cmd
.venv\Scripts\eq-curvegen.exe eqapo --input room_before.wav --ir --mode parametric --output room_curve.txt
```

**Oczekiwane:** tabela filtrów — zwykle *mniej* niż dziesięć, każdy z własnym
Fc i Q — i konfiguracja, której linie `Filter` mają różne wartości `Q`. To
znacznie lepiej dopasowuje prawdziwe pomieszczenia, zwłaszcza wąskie mody
niskich częstotliwości, na których stała siatka w ogóle nie może umieścić
filtra.

**Stosuje ją Equalizer APO, a także demon.** Preset z `measure` (schemat w
wersji 1) to dziesięć pasm przy jednym wspólnym Q, więc `measure` nie ma
trybu parametrycznego. Żeby krzywa parametryczna trafiła do własnego silnika
projektu, trzeba przejść przez projekt EQ: `eq-curvegen autoeq --ir ...
--project eq.json --preset engine.json` zapisuje dopasowany łańcuch jako
preset filtrów w wersji 2, a `eq-curvegen send --preset engine.json` wczytuje
go poleceniem `set_filters` (`DSP::FilterBank`). Trafia tam też korekcja
osobna dla kanałów: zob. następną sekcję. Zob. `ARCHITECTURE.md` §6.

#### Opcjonalnie: korekcja osobno dla kanałów (lewy/prawy)

Głośniki w niesymetrycznych pozycjach potrzebują różnych krzywych. Zmierz
każdy osobno — sweep musi wychodzić tylko z tego głośnika, inaczej mierzysz
sumę pary przy mikrofonie, a nie którykolwiek głośnik:

```cmd
cd CurveGen\tools
python capture.py --channels L,R --prefix room
```

Potem skoryguj każdy kanał osobno:

```cmd
.venv\Scripts\eq-curvegen.exe eqapo --channel-input L=room_L.wav --channel-input R=room_R.wav --ir --mode parametric --output room_curve.txt
```

**Oczekiwane:** konfiguracja z blokiem `Channel: L` i blokiem `Channel: R`,
których filtry się różnią, jedna linia `Preamp:` *przed* oboma i zamykające
`Channel: all`. Sprawdź wszystkie trzy wzrokowo — każde to właściwość
poprawności, a nie kosmetyka (`ARCHITECTURE.md` §6).

Dodaj `--match-channels`, żeby wyrównać też poziomy głośników między sobą.
Domyślnie wyłączone: przy jednym mikrofonie zmierzona nierównowaga to często
pozycja mikrofonu, a nie głośniki, a jej wyrównanie przesuwa obraz stereo.
Jeśli tego używasz, potwierdź, że korekta pojawia się jako druga linia
`Preamp:` *wewnątrz* bloku głośniejszego kanału i że jest ujemna.

**Mierz ponownie też osobno dla kanałów.** Wspólny ponowny pomiar stereo nie
pokaże, czy każdy głośnik został skorygowany; powtórz 3.1 po jednym głośniku.

### 3.3 Zastosuj ją

1. Zainstaluj Equalizer APO i wybierz swoje urządzenie wyjściowe w jego
   Configuratorze.
2. Dodaj wygenerowany plik do `config.txt` — wybierz `Include` zamiast wklejania,
   żeby ponowne generowanie nie wymagało ponownej edycji:

   ```
   Include: C:\path\to\room_curve.txt
   ```

3. Equalizer APO stosuje zmiany po zapisie; restart nie jest potrzebny.

**Oczekiwane:** słyszalna zmiana na muzyce, skupiona na tym, co Twoje
pomieszczenie robiło źle. Bez przesterowania i zniekształceń w głośnych
fragmentach — wygenerowana linia `Preamp:` istnieje właśnie po to.

> Jeśli słyszysz przesterowanie: granica automatycznego preampu to odpowiedź
> amplitudowa kaskady, która jest ciasna, a nie gwarantowana (jeden
> syntetyczny przypadek zmierzył 0,02 dB ponad). Obniż wartość `Preamp:` o
> kolejne 1–2 dB.

### 3.4 Zmierz ponownie i sprawdź zbieżność

Powtórz 3.1 z **aktywną** korekcją, zapisując jako `room_after.wav`. Potem:

```cmd
.venv\Scripts\eq-curvegen.exe visualize --input room_before.wav --recorded-output room_after.wav --ir --output validation_report.png
```

**Oczekiwane:** 4-panelowy PNG — nagrane wejście, wygenerowana krzywa,
oczekiwane wyjście, nagrane wyjście — każdy z widokiem FFT i 1/3 oktawy.

**Kryteria zaliczenia:** panel 4 (nagrane wyjście) jest wymiernie bardziej
płaski niż panel 1 (nagrane wejście) w korygowanych pasmach i z grubsza
przypomina panel 3 (matematycznie oczekiwane wyjście).

**To jest prawdziwy warunek sukcesu całego projektu.** Rozjazd panelu 3 i
panelu 4 oznacza, że matematyka i fizyczny wynik się nie zgadzają — zbadaj
to, zanim zaufasz jakiejkolwiek krzywej.

### 3.5 Iteruj

Korekcja pomieszczenia jest iteracyjna. Podaj `room_after.wav` z powrotem
przez 3.2, żeby wygenerować korekcję resztkową, albo poszerz `--max-gain`,
gdy zaufasz pętli. Licz się z malejącymi zyskami po dwóch czy trzech
przejściach; głębokich wąskich dołków w ogóle nie da się naprawić EQ, a
próby marnują zapas.

---

## Faza 4 — Repozytoryjne APO dla Windows (opcjonalnie)

Ma sens dopiero teraz, gdy APO faktycznie stosuje swoją krzywą — historycznie
nie mogło (dwa osobne obiekty EQ `static` plus zerowe domyślne wzmocnienie,
`ARCHITECTURE.md` §7.1/§7.6, oba naprawione).

> ⚠️ To zmienia globalny dla maszyny stan `HKEY_LOCAL_MACHINE` i wymaga
> uprawnień administratora. Postępuj dokładnie według
> [`LOCAL_TEST_GUIDE.md`](LOCAL_TEST_GUIDE.md), łącznie z krokiem kopii
> rejestru, i zwróć uwagę na ostrzeżenie o migracji CLSID, jeśli kiedykolwiek
> zarejestrowałeś starszy build.
>
> **Nie** uruchamiaj fazy 4 równocześnie z Equalizer APO na tym samym
> urządzeniu.

### 4.1 Warunki wstępne

Fazy 1.2 i 1.3 muszą być zielone — zwłaszcza
`ApoProcess_AppliesTheCurveConfiguredByLockForProcess`.

### 4.2 Instalacja, weryfikacja, odinstalowanie

Postępuj według `LOCAL_TEST_GUIDE.md` §0 (kopie) → §1 (rejestracja) → §2
(włączenie na urządzeniu) → §3 (weryfikacja załadowania) → §4/§5 (wyłączenie
i odinstalowanie).

**Oczekiwane w §3.1:** `Equalizer.dll` pojawia się w załadowanych modułach
`audiodg.exe`.

**Oczekiwane na słuch:** wbudowana domyślna krzywa to „uśmiech” — +5 dB przy
31 Hz, +3 przy 62, +2 przy 125, płaskie średnie, +2 przy 4 kHz, +3 przy
8 kHz, +5 przy 16 kHz. Bas i soprany powinny wyraźnie wzrosnąć względem
bypassu. To słaby test; [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) L4 mierzy
krzywą przez loopback urządzenia i rozlicza ją z ±0,25 dB.

**Jeśli dźwięk ucichnie**, odblokuj urządzenie i natychmiast przywróć według
§4. Na Windows nie ma IPC do APO. Bez pliku presetu krzywa jest
wkompilowana; żeby ją zmienić w czasie działania, połóż preset w wersji 1/2
w `%ProgramData%\SystemEqualizer\apo_preset.json` (`ARCHITECTURE.md` §3),
który APO podchwyci w około sekundę. Usuń plik, żeby wrócić do krzywej
wkompilowanej.

### 4.3 Znane ograniczenia

- Krzywa APO jest ustalona w czasie budowania (konstruktor
  `BandEqualizer`). Na razie nie da się do niego wczytać presetu CurveGen.
- Śledzenie do pliku jest domyślnie wykompilowane. Przebuduj z
  `EQUALIZER_ENABLE_FILE_LOG`, jeśli potrzebujesz `eq_apo.txt`;
  `LOCAL_TEST_GUIDE.md` §3.2 zakłada, że jest włączone.

---

## Faza 5 — Demon linuksowy (dziś niewykonalna)

Zablokowana: `daemon/pipewire_backend.cpp` nigdy nie był kompilowany, a
ponadto węzeł filtra jest tworzony bez `node.autoconnect` i bez zarządzania
połączeniami, więc nic nie kieruje przez niego dźwięku systemowego. Licz się
z ręcznym łączeniem `pw-link` albo konfiguracją null-sink nawet wtedy, gdy
już się skompiluje.

Gdy dostępna będzie maszyna z Linuksem:

```bash
sudo apt install cmake libpipewire-0.3-dev && cmake -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build -j$(nproc) && ctest --test-dir build --output-on-failure
```

**Oczekiwane:** 8 testów (7 plus `ipc_server_tests`, który buduje się tylko na
POSIX).

---

## Rozwiązywanie problemów

| Objaw | Przyczyna | Działanie |
|---|---|---|
| `'cl' is not recognized` | vcvars nie zostało załadowane | Faza 0.1 |
| `error C7525: inline variables require /std:c++17` | W `.vcxproj` brakuje `<LanguageStandard>` | Dodaj `stdcpp17` do wszystkich czterech konfiguracji |
| `LNK2001: RoOriginateError` | Brak `runtimeobject.lib` | Dodaj do `AdditionalDependencies` |
| `LNK2001: CLSID_Equalizer`, sporadycznie | Nagłówek w `<ClCompile>` | Przenieś do `<ClInclude>` |
| `'sys/socket.h': No such file` | `ipc_server_tests` bez osłony | Powinno być `if(NOT PLATFORM_WINDOWS)` |
| Każde pasmo przyklejone do ±12,00 dB | Wejście niebędące IR albo brak `--ir` | Wyeksportuj ponownie IR z REW |
| Korekcja brzmi o wiele za jasno | Różowy szum podany do `load_wav` | Użyj IR z `--ir` |
| 1 kHz zawsze pokazuje 0,00 dB | Z konstrukcji | To nie błąd — §7.4 |
| „Connect” w GUI nie działa na Windows | Nie działa żaden `eq-daemon` (albo działa innego użytkownika) | Uruchom go albo użyj silnika eq-daemon w karcie Measure & Test |

---

## Lista zatwierdzeń

```
[ ] 0.1  Narzędzia MSVC się aktywują
[ ] 0.2  venv Pythona się instaluje
[ ] 1.1  ctest .................. 7/7 zaliczone (8 na Linuksie)
[ ] 1.2  Equalizer.dll .......... wszystkie 4 konfiguracje się budują
[ ] 1.3  RegistryUtilTests ...... 28 kontroli, 0 porażek
[ ] 1.3  ComExportsTests ........ 42 kontrole, 0 porażek
[ ] 1.4  pytest ................. 188 passed, 2 oczekiwane ostrzeżenia
[ ] 1.5  GUI .................... 0 ostrzeżeń, 0 błędów
[ ] 1.6  eq-daemon ............ --list-devices wypisuje; --no-audio odpowiada na potoku
[ ] 2.2  Syntetyczna krzywa ..... 125 Hz ≈ -9,0, 2 kHz ≈ +4,8, preamp -4,07
[ ] 3.1  IR „przed” przechwycona z REW
[ ] 3.2  Krzywa wygenerowana, żadne pasmo nie jest przyklejone do limitu
[ ] 3.3  Krzywa zastosowana w Equalizer APO, bez przesterowania
[ ] 3.4  Pomiar „po” jest bardziej płaski i zgadza się z oczekiwanym panelem
[ ] 4.x  (opcjonalnie) Repozytoryjne APO ładuje się w audiodg i jest słyszalne
```
