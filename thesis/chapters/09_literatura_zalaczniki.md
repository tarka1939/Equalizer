# WYKAZ LITERATURY {.unnumbered}

::: {#refs}
:::

# WYKAZ RYSUNKÓW {.unnumbered}

| Nr | Tytuł |
|-|---------------|
| 2.1 | Model pokoju: odpowiedź impulsowa i charakterystyka amplitudowa |
| 2.2 | Charakterystyki amplitudowe sekcji dwukwadratowych |
| 2.3 | Sygnały pobudzenia |
| 2.4 | Dopasowanie prostej do opóźnień okien przy przesunięciu zegarów |
| 2.5 | Interpolacja sygnału między próbkami |
| 5.1 | Moduły systemu i przepływ danych między nimi |
| 5.2 | Pętla korekcji z akustycznym sprzężeniem zwrotnym |
| 5.3 | Przekazywanie konfiguracji między wątkami i tor sygnału |
| 6.1 | Demon jako most WASAPI |
| 6.2 | Krzywa docelowa korekcji bez ograniczenia pasma i z wygaszeniem poza pasmem głośnika |
| 6.3 | Krzywa docelowa Harman w projekcie |
| 6.4 | Charakterystyka pomieszczenia syntetycznego przed korekcją i po korekcji trzema solverami |
| 6.5 | Ograniczenie powyżej częstotliwości przejściowej na pomieszczeniu syntetycznym (model) |
| 6.6 | Karta Measure & Test: raport porównania metod pomiaru |
| 6.7 | Karta EQ: warstwowy projekt korekcji |
| 7.1 | Największy błąd silników względem modelu CurveGen w testach cyfrowych |
| 7.2 | Układ pomiarowy przebiegów 16 i 17 |
| 7.3 | Odchylenie RMS w pomieszczeniu rzeczywistym przed korekcją i po każdej krzywej (przebieg 16) |
| 7.4 | Charakterystyki w pomieszczeniu rzeczywistym przed korekcją i po nałożeniu każdej krzywej (przebieg 16) |
| 7.5 | Miernik NTi XL2 a pomiar programem w komorze bezechowej (przebieg 17) |
| 7.6 | Pętla korekcji programu w komorze bezechowej, cel płaski i krzywa Harman (przebieg 17) |

# WYKAZ TABEL {.unnumbered}

| Nr | Tytuł |
|-|---------------|
| 3.1 | Porównanie istniejących rozwiązań z celem projektu |
| 4.1 | Zastosowane technologie |
| 5.1 | Polecenia protokołu sterującego eq-daemon |
| 6.1 | Liczba wierszy kodu źródłowego według modułów |
| 6.2 | Warstwy projektu korekcji |
| 7.1 | Poziomy weryfikacji |
| 7.2 | Testy automatyczne |
| 7.3 | Przebiegi akustyczne |
| 7.4 | Pętla korekcji w pomieszczeniu rzeczywistym (przebieg 16) |
| 7.5 | Charakterystyka głośnika w komorze bezechowej według miernika XL2 i według programu (przebieg 17) |
| 7.6 | Defekty wykryte w testach na żywo, do których odwołuje się praca |
| 7.7 | Spełnienie wymagań |

# Załącznik A: Protokół sterujący eq-daemon {#zalacznik-a .unnumbered}

Każda wiadomość jest pojedynczym obiektem JSON w kodowaniu UTF-8 zakończonym
znakiem nowej linii; linia może mieć do 4 MiB, co wystarcza na polecenie
`set_fir` z 65 536 współczynnikami. Transport: gniazdo Unix
`/tmp/eq-daemon.sock` (Linux) lub potok nazwany `\\.\pipe\eq-daemon`
(Windows); opcja `--ipc` wybiera inną nazwę.

Przykładowe polecenia i odpowiedzi (dłuższe wiadomości złamano tu dla
czytelności; w protokole każda zajmuje jedną linię, a trzy współczynniki FIR są
tylko ilustracją zapisu):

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
{"gains_db":[0,0,0,0,0,0,0,0,0,0],"preamp_db":-6.5,"enabled":true,
 "sample_rate":48000,"channels":2,"fir_length":3,
 "fir":{"taps":3,"sample_rate":48000,"dropped_for_rate":0},
 "running":true,"underruns":0,"overruns":0,"latency_frames":1920,
 "curve":"filters","filters":[
   {"type":"PK","fc":62.4,"q":4.2,"gain_db":-6.1,"enabled":true},
   {"type":"LSC","fc":80,"q":0.7,"gain_db":3,"enabled":true,
    "channels":[0]}],
 "channel_gains_db":[0,-1.5]}
{"cmd":"clear_fir"}
{"ok":true}
{"cmd":"set_bands","gains_db":[0,0,0,"x"]}
{"ok":false,"error":"invalid gains_db array"}
```

Reguły:

- `set_bands` i `set_filters` ustawiają tę samą krzywą IIR; obowiązuje
  ostatnie z nich, a `get_state` podaje które (`"curve"`).
- Lista filtrów z jednym błędnym wpisem (nieznany typ, wartość nieskończona,
  częstotliwość poza zakresem, pusta lista kanałów) jest odrzucana w całości.
- `set_fir` z podanym polem `sample_rate`, które różni się od bieżącej
  częstotliwości strumienia, jest odrzucane; FIR zainstalowany wcześniej jest usuwany, gdy strumień zmieni
  częstotliwość, co `get_state` zgłasza jako `fir.dropped_for_rate`.
- `set_preamp` przyjmuje wartości od -60 do +20 dB; wartości nieskończone są
  odrzucane, bo zniekształciłyby cały sygnał.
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
jest opcjonalne; jego `sample_rate` musi być równe częstotliwości strumienia, a
trzy współczynniki w przykładzie są tylko ilustracją zapisu.
Ten sam plik przyjmuje demon (`eq-curvegen send`, `--preset`) i własne APO
(`%ProgramData%\SystemEqualizer\apo_preset.json`).

# Załącznik C: Budowanie i uruchomienie {#zalacznik-c .unnumbered}

Kod źródłowy znajduje się w repozytorium
<https://github.com/tarka1939/Equalizer> [@equalizer_repo]. Stan opisany w
pracy pobiera się poleceniem:

```
git clone --branch praca-inzynierska https://github.com/tarka1939/Equalizer.git
```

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
./build/daemon/eq-daemon
```

**CurveGen**:

```
cd CurveGen
pip install -e ".[dev]"
pytest tests/
eq-curvegen eqapo --input pomiar_ir.wav --ir --output korekcja.txt \
    --preset korekcja_preset.json
eq-curvegen send --preset korekcja_preset.json
eq-curvegen autoeq --ir pomiar_ir.wav --mode fir --correct-range 20 300 \
    --project eq.json --eqapo eq.txt --preset eq_preset.json
```

`autoeq --mode` wybiera jeden z czterech trybów korekcji automatycznej
(`parametric` - domyślny, `hybrid`, `fir`, `inverse`), a `--correct-range`
ogranicza korekcję do podanego zakresu częstotliwości (poza nim 0 dB);
ten sam argument przyjmuje `eqapo`.

**Własne APO w Windows** (konsola PowerShell z uprawnieniami administratora; `-List` i `-DryRun`
nie zmieniają systemu, a skrypt przed instalacją prosi o potwierdzenie):

```
.\installer\install_apo.ps1 -List
.\installer\install_apo.ps1 -Device "Speakers" -DryRun
.\installer\install_apo.ps1 -Device "Speakers"
.\installer\uninstall_apo.ps1      # przywraca poprzednie ustawienia
```

**Demon jako most WASAPI** (kabel wirtualny ustawiony jako domyślne wyjście
systemu):

```
eq-daemon --list-devices
eq-daemon --source "CABLE Input" --sink "Realtek" --latency-ms 40
eq-daemon --source "CABLE Input" --sink "Realtek" --preset korekcja_preset.json \
    --wait-for-devices
```

Z `--wait-for-devices` demon czeka na źródło lub ujście, którego jeszcze
nie ma (np. przetwornik USB podłączony po zalogowaniu), zamiast kończyć się
błędem; na urządzenie odłączone w trakcie pracy czeka zawsze. Tak uruchamia
go polecenie autostartu zapisywane przez GUI.

Pełna dokumentacja (w językach polskim i angielskim) oraz zapisy wszystkich
przebiegów testów znajdują się w tym samym repozytorium, w katalogu `docs/`.
