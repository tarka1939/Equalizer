# WYKAZ LITERATURY {.unnumbered}

::: {#refs}
:::

# WYKAZ RYSUNKÓW {.unnumbered}

| Nr | Tytuł |
|---|---|
| 2.1 | Charakterystyki amplitudowe sekcji dwukwadratowych |
| 2.2 | Sygnały pobudzenia stosowane w projekcie |
| 2.3 | Krzywa docelowa Harman w projekcie |
| 5.1 | Moduły systemu i przepływ danych między nimi |
| 5.2 | Pętla korekcji z akustycznym sprzężeniem zwrotnym |
| 5.3 | Przekazywanie konfiguracji między wątkami i tor sygnału |
| 6.1 | Demon jako most WASAPI |
| 6.2 | Krzywa docelowa bez ograniczenia pasma i z wygaszeniem |
| 6.3 | Pomieszczenie syntetyczne przed i po korekcji trzema solverami |
| 6.4 | Ograniczenie powyżej częstotliwości przejściowej (model) |
| 6.5 | Karta Measure & Test: raport porównania metod pomiaru |
| 6.6 | Karta EQ: warstwowy projekt korekcji |
| 7.1 | Największy błąd silników względem modelu |
| 7.2 | Pętla korekcji w pomieszczeniu rzeczywistym |

# WYKAZ TABEL {.unnumbered}

| Nr | Tytuł |
|---|---|
| 3.1 | Porównanie istniejących rozwiązań z celem projektu |
| 4.1 | Zastosowane technologie |
| 5.1 | Polecenia protokołu sterującego eq-daemon |
| 6.1 | Liczba wierszy kodu źródłowego według modułów |
| 6.2 | Warstwy projektu korekcji |
| 7.1 | Poziomy weryfikacji |
| 7.2 | Testy automatyczne |
| 7.3 | Pętla korekcji w pomieszczeniu rzeczywistym |
| 7.4 | Wybrane defekty wykryte w testach na żywo |
| 7.5 | Spełnienie wymagań |

# Załącznik A: Protokół sterujący eq-daemon {#zalacznik-a .unnumbered}

Każda wiadomość jest pojedynczym obiektem JSON w kodowaniu UTF-8 zakończonym
znakiem nowej linii; linia może mieć do 4 MiB, co wystarcza na polecenie
`set_fir` z 65 536 współczynnikami. Transport: gniazdo Unix
`/tmp/eq-daemon.sock` (Linux) lub potok nazwany `\\.\pipe\eq-daemon`
(Windows); opcja `--ipc` wybiera inną nazwę.

Przykładowe polecenia i odpowiedzi:

```
{"cmd":"set_filters","filters":[
   {"type":"PK","fc":62.4,"q":4.2,"gain_db":-6.1},
   {"type":"LSC","fc":80,"q":0.7,"gain_db":3,"channels":[0]}],
 "channel_gains_db":[0,-1.5]}
{"ok":true}
{"cmd":"set_preamp","gain_db":-6.5}
{"ok":true}
{"cmd":"set_fir","taps":[0.98,0.012,-0.004],"sample_rate":48000}
{"ok":true}
{"cmd":"set_enabled","enabled":true}
{"ok":true}
{"cmd":"get_state"}
{"preamp_db":-6.5,"enabled":true,"sample_rate":48000,"channels":2,
 "fir":{"taps":3,"sample_rate":48000,"dropped_for_rate":0},
 "running":true,"underruns":0,"overruns":0,"latency_frames":1920,
 "curve":"filters","filters":[...],"channel_gains_db":[0,-1.5], ...}
{"cmd":"set_bands","gains_db":[0,0,0,"x"]}
{"ok":false,"error":"invalid gains_db array"}
```

Reguły:

- `set_bands` i `set_filters` ustawiają tę samą krzywą IIR; obowiązuje
  ostatnie z nich, a `get_state` podaje które (`"curve"`).
- Lista filtrów z jednym błędnym wpisem (nieznany typ, wartość nieskończona,
  częstotliwość poza zakresem, pusta lista kanałów) jest odrzucana w całości.
- `set_fir` z częstotliwością inną niż bieżąca częstotliwość strumienia jest
  odrzucane; FIR zainstalowany wcześniej jest usuwany, gdy strumień zmieni
  częstotliwość, co `get_state` zgłasza jako `fir.dropped_for_rate`.
- `set_preamp` przyjmuje wartości od -60 do +20 dB; wartości nieskończone są
  odrzucane, bo przeniosłyby się do całego toru jako NaN.
- Liczniki `underruns` / `overruns` (most WASAPI) pozwalają klientowi odrzucić
  pomiar wykonany w trakcie zakłócenia.

# Załącznik B: Przykładowy preset w wersji 2 {#zalacznik-b .unnumbered}

```
{
  "version": 2,
  "name": "Pokój dzienny, przejście 1",
  "preamp_db": -5.4,
  "filters": [
    { "type": "PK",  "fc": 62.4,  "q": 4.2,  "gain_db": -6.1 },
    { "type": "PK",  "fc": 118.0, "q": 6.0,  "gain_db": -3.2, "channels": [0] },
    { "type": "HSC", "fc": 8000,  "q": 0.71, "gain_db": -2.5, "enabled": false }
  ],
  "channel_gains_db": [0, -1.0],
  "fir": { "sample_rate": 48000, "taps": [0.97, 0.021, -0.006] }
}
```

Pole `channels` zawęża filtr do wymienionych kanałów (0 - lewy, 1 - prawy,
dalej w kolejności Equalizer APO); brak pola oznacza wszystkie kanały.
`channel_gains_db` to wzmocnienia kanałów stosowane po filtrach. Pole `fir`
jest opcjonalne; jego `sample_rate` musi być równe częstotliwości strumienia.
Ten sam plik przyjmuje demon (`eq-curvegen send`, `--preset`) i własne APO
(`%ProgramData%\SystemEqualizer\apo_preset.json`).

# Załącznik C: Budowanie i uruchomienie {#zalacznik-c .unnumbered}

**Windows** (Visual Studio 2022 lub nowsze z MSVC i Windows SDK, .NET 8 SDK,
Python 3.11+):

```
.\build.ps1 -Test     # środowisko Python, CMake, Equalizer.dll, GUI -> dist\,
                      # następnie wszystkie zestawy testów
dist\GUI\EqualizerGUI.exe
```

**Linux** (CMake, kompilator C++17, `libpipewire-0.3-dev`):

```
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j$(nproc)
ctest --test-dir build --output-on-failure
./build/eq-daemon
```

**CurveGen**:

```
cd CurveGen
pip install -e ".[dev]"
pytest tests/
eq-curvegen eqapo --input pomiar_ir.wav --ir --output korekcja.txt
eq-curvegen send --preset korekcja_preset.json
```

**Demon jako most WASAPI** (kabel wirtualny ustawiony jako domyślne wyjście
systemu):

```
eq-daemon --list-devices
eq-daemon --source "CABLE Input" --sink "Realtek" --latency-ms 40
```

Kod źródłowy, pełna dokumentacja (w językach polskim i angielskim) oraz zapisy
wszystkich przebiegów testów znajdują się w repozytorium projektu.
