# Wyniki testów

*[English](../en/TEST_RESULTS.md) · Polski*

Zapisy wykonanych przebiegów testów. Wykonywana procedura to
[`TEST_PLAN.md`](TEST_PLAN.md); ten plik zapisuje, co faktycznie się stało
przy jej wykonaniu, łącznie z liczbami.

---

## Przebieg 1 — 2026-09-01, fazy 0–3

**Commit:** `6180710` (gałąź `claude/code-review-2ed8ee`, czyste drzewo
robocze)
**Wynik:** fazy 0–2 zaliczone. **Faza 3 zaliczona** — pętla korekcji się
zamknęła i była zbieżna w dwóch iteracjach na prawdziwym sprzęcie.

| Metryka (powyżej 100 Hz) | Przed | Po przejściu 1 | Po przejściu 2 |
|---|---|---|---|
| Odchylenie RMS | 4,19 dB | 1,61 dB | **0,90 dB** |
| Najgorsze pasmo | 8,70 dB | 3,16 dB | **1,78 dB** |

Spadek odchylenia RMS o 79%, poprawa monotoniczna.

Faza 4 (instalacja repozytoryjnego APO) i faza 5 (demon linuksowy) **nie**
były wykonywane.

---

### Środowisko

| Składnik | Wersja |
|---|---|
| System | Windows 11 |
| Narzędzia | Visual Studio 2026 Community, MSVC 14.51 |
| Python | 3.14.3, venv w `.venv` |
| .NET SDK | 10.0.302 |
| Equalizer APO | zainstalowany, `C:\Program Files\EqualizerAPO` |
| REW | **niezainstalowany** — zob. „Odstępstwa” niżej |

### Fazy 0–2

| Krok | Oczekiwane | Faktyczne |
|---|---|---|
| 0.1 Narzędzia | cl / msbuild / cmake / ninja są znajdowane | ✅ MSVC 14.51 |
| 0.2 venv Pythona | `deps ok` | ✅ |
| 0.3 .NET | SDK 8.0+ | ✅ 10.0.302 |
| 1.1 ctest | 7/7 zaliczone | ✅ 7/7 |
| 1.2 DLL APO | 4 konfiguracje się budują | ✅ wszystkie 4 |
| 1.3 RegistryUtilTests | 28 kontroli, 0 porażek | ✅ |
| 1.3 ComExportsTests | 42 kontrole, 0 porażek | ✅ |
| 1.4 pytest | 88 passed, 1 warning | ✅ |
| 1.5 GUI | 0 ostrzeżeń, 0 błędów | ✅ |
| 1.6 eq-daemon | kończy się kodem 1 na zaślepce IPC | ✅ kod 1 |
| 2.2 Syntetyczna krzywa | −9,56 @125 Hz, +4,09 @2 kHz | ✅ każde pasmo co do miejsca po przecinku |

Wykonanie planu ujawniło też dwa defekty **w samym planie**, naprawione w
`6180710`: zepsute polecenie weryfikacji 0.1 i pułapkę rozwijania w czasie
parsowania przez `cmd` (`%PATH%` / `%errorlevel%` są rozwijane, gdy linia
jest *parsowana*, więc aktywacja narzędzi w jednej linii jest po cichu
odrzucana).

---

### Odstępstwa od planu

Faza 3.1 zakłada przechwycenie odpowiedzi impulsowej przez REW. REW nie jest
zainstalowany na tej maszynie, więc **przechwytywanie sweepu i dekonwolucję
zbudowano na potrzeby tego przebiegu** (teraz zacommitowane w
[`CurveGen/tools/`](../../CurveGen/tools)) zamiast użyć udokumentowanego
narzędzia.

Dwa dalsze odstępstwa, oba przyjęte świadomie:

- **Nieskalibrowany mikrofon.** Jedyne dostępne wejścia to macierz
  mikrofonów Realtek w laptopie i wejście mikrofonowe iBasso DC04U. Zmierzona
  krzywa koryguje więc mikrofon + głośnik + pomieszczenie *łącznie* i nie
  jest poprawnym presetem do słuchania. Przyjęto to, bo celem przebiegu było
  sprawdzenie, że **kolejne pomiary są spójne, a pętla zbieżna** — do czego
  mikrofon musi być tylko powtarzalny, a nie dokładny. Powtarzalność
  zmierzono, a nie założono (zob. niżej).
- **Płaski cel, nie Harman.** `--harman` celowo pominięto, żeby kryterium
  sukcesu było jednoznaczne: poprawna pętla prowadzi zmierzoną odpowiedź w
  stronę 0 dB.

---

### Nowe narzędzia i ich walidacja offline

Napisano ścieżkę przechwytywania i dekonwolucji wykładniczym sweepem
sinusoidalnym (Farina), zastępującą REW. Ponieważ to nowy kod na ścieżce
krytycznej dla zaufania — subtelnie błędna dekonwolucja daje pewnie błędną
krzywą — został on **zwalidowany offline, zanim skierowano go na sprzęt**:
zsyntetyzuj sweep, przepuść go przez filtr o znanej w postaci zamkniętej
odpowiedzi, zdekonwolwuj i porównaj.

Błąd odzyskania względem znanej kaskady, odniesiony do 1 kHz:

| Częstotliwość | 31 Hz | 62 Hz | 125 Hz | 250 Hz | 500 Hz | 2 kHz | 4 kHz | 8 kHz |
|---|---|---|---|---|---|---|---|---|
| Błąd | −0,87 | −0,69 | +0,18 | −0,05 | +0,14 | +0,09 | +0,02 | +0,04 |

Maks. 0,87 dB, średnio 0,26 dB, bez zmian przy SNR −60 i −40 dB; pogarsza
się tylko do 1,05 dB maks. przy SNR −20 dB. Błąd niskich częstotliwości jest
oczekiwany: IR o 16384 próbkach przy 48 kHz to 341 ms, co ogranicza
rozdzielczość przy 31 Hz.

> **Późniejsza poprawka (przebieg 2):** błąd niskich częstotliwości wynikał
> głównie z tego, że `deconvolve()` zachowywało tylko 256 próbek przed
> szczytem IR, a nie z długości IR. Poszerzenie tego okna do 4096 sprowadza
> 31 / 62 Hz z 0,79 / 0,52 dB do 0,10 / 0,13 dB offline. Każdy pomiar
> przebiegu 1 jest sprzed poprawki, więc jego wartości przy 31 i 62 Hz mają to
> obciążenie — `LIVE_TEST_PLAN.md` F4.

> Pierwsza wersja skryptu walidacyjnego zgłaszała pozorny stały błąd
> ~1,85 dB. Błędny był skrypt, a nie dekonwolucja — porównywał odpowiedź
> *pojedynczego* filtra z odpowiedzią *kaskady*. Zapisane tutaj, bo ta
> porażka wyglądała dokładnie jak prawdziwe systematyczne przesunięcie.

---

### Konfiguracja łańcucha pomiarowego

| Ustawienie | Wartość |
|---|---|
| Wyjście | urządzenie WASAPI 13, `Głośniki (DC04U)` — DAC USB iBasso DC04U → głośniki |
| Wejście | urządzenie WASAPI 15, `Zestaw mikrofonów (Realtek(R) Audio)` |
| Częstotliwość próbkowania | 48 kHz |
| Sweep | 20 Hz – 20 kHz, 6 s, 0,5 s rozbiegu, 1,0 s ogona |
| Długość IR | 16384 próbek |

#### Dobór poziomu

Pierwszą drabinkę poziomów wykonano, gdy w domu było głośno, i nie dała
żadnego użytecznego ustawienia — wejście przesterowywało się, zanim osiągnęło
użyteczny SNR:

| Amplituda odtwarzania | Szczyt wejścia | SNR |
|---|---|---|
| 0,30 | 2,368 (przesterowane) | 20,3 dB |
| 0,15 | 1,004 (przesterowane) | 14,6 dB |
| 0,06 | 0,448 | 4,7 dB |
| 0,02 | 0,177 | 3,0 dB |

Przebieg przerwano i wznowiono, gdy w domu zrobiło się cicho, a poziom tła
spadł z ≈ −33 dBFS do ≈ −44 dBFS:

| Amplituda odtwarzania | Szczyt wejścia | SNR |
|---|---|---|
| 0,06 | −6,1 dBFS | 15,3 dB |
| **0,10** | **−2,2 dBFS** | **21,8 dB** |
| 0,13 | −0,9 dBFS | 19,3 dB |

Do pomiarów „przed” i przejścia 1 użyto `amp = 0.10`. Przejście 2 użyło
`amp = 0.35`, żeby zrównoważyć dodatkowe −4,13 dB preampu; to bezpieczne, bo
każde porównanie jest odniesione do 1 kHz, a więc niezależne od poziomu.

#### Badanie AGC — hipoteza odrzucona

Płaski poziom szumu przy różnych poziomach odtwarzania początkowo wyglądał
na automatyczną regulację wzmocnienia, która unieważniłaby porównanie
przed/po, czyniąc tor wejściowy zmiennym w czasie. Sprawdzono to
bezpośrednio, nagrywając ciszę i obserwując, czy poziom tła rośnie: dryf
wyniósł +4,3 dB w ciągu 6 s w jednym przebiegu i −7,9 dB w innym — co nie
pasuje do regulacji wzmocnienia. **Hipoteza była błędna**; przyczyną był
zwykły hałas domowy. Poniższy wynik powtarzalności rozstrzyga to ostatecznie.

---

### Powtarzalność — bramka tego przebiegu

Trzy identyczne, następujące po sobie pomiary niezmienionego pomieszczenia,
`amp = 0.10`, każdy przetworzony prawdziwą ścieżką CurveGen
(`load_impulse_response` → `smooth_octave` → interpolacja pasm, odniesione
do 1 kHz):

| Pasmo | pomiar 1 | pomiar 2 | pomiar 3 | rozrzut |
|---|---|---|---|---|
| 31 Hz | −2,39 | −1,39 | −1,69 | 1,00 |
| 62 Hz | +6,85 | +6,78 | +6,84 | 0,07 |
| 125 Hz | +1,40 | +1,38 | +1,47 | 0,09 |
| 250 Hz | +0,28 | +0,31 | +0,33 | 0,06 |
| 500 Hz | −0,31 | −0,39 | −0,33 | 0,07 |
| 2 kHz | −3,94 | −3,96 | −3,96 | 0,02 |
| 4 kHz | −2,94 | −2,92 | −2,92 | 0,02 |
| 8 kHz | +8,70 | +8,69 | +8,71 | 0,02 |
| 16 kHz | −6,18 | −6,26 | −6,18 | 0,08 |

**Powyżej 100 Hz: maks. rozrzut 0,09 dB, średnio 0,04 dB.** Różnice między
pomiarami przed i po są więc sygnałem, a nie rozrzutem. 31 Hz to jedyne
słabe pasmo (1,00 dB) — mało energii sweepu i to tam żyje szum pomieszczenia;
traktuj najniższe pasmo jako ±1 dB.

---

### Wyniki fazy 3

Wszystkie wartości w dB, odniesione do 1 kHz. „Przed” to nieskorygowane
pomieszczenie z wyłączonym DSP Equalizer APO.

| Pasmo | Przed | Przejście 1 | Przejście 2 |
|---|---|---|---|
| 31 Hz | −2,39 | −3,73 | +0,53 |
| 62 Hz | +6,85 | −0,27 | +1,43 |
| 125 Hz | +1,40 | −3,16 | **+0,32** |
| 250 Hz | +0,28 | −1,79 | **+0,77** |
| 500 Hz | −0,31 | −1,18 | −0,01 |
| 1 kHz | 0,00 | 0,00 | 0,00 |
| 2 kHz | −3,94 | −0,38 | −0,87 |
| 4 kHz | −2,94 | −1,16 | −1,78 |
| 8 kHz | **+8,70** | +1,27 | **−0,32** |
| 16 kHz | −6,18 | −1,78 | −1,32 |

Zastosowane krzywe: przejście 1 preamp −5,14 dB, przejście 2 preamp
−4,13 dB (łącznie −9,27 dB). Przejście 2 zastosowano *dodatkowo* do
przejścia 1, bo resztę zmierzono z aktywnym przejściem 1 — obie linie
`Include:` działały.

Powtarzalność przejścia 2 w jego dwóch pomiarach: 0,22 dB maks. powyżej
100 Hz.

Dwa największe defekty — +6,85 dB przy 62 Hz i +8,70 dB przy 8 kHz — zostały
zmniejszone do +1,43 i −0,32 dB.

---

### Kontrola modelu

Czy model DSP przewiduje fizyczny wynik? Porównanie `przed + kaskada₁`
(obliczonego przez `response.evaluate_eq_response_db()`) ze zmierzonym
wynikiem przejścia 1:

**Błąd modelu powyżej 100 Hz: maks. 1,19 dB, średnio 0,46 dB.**

Łańcuch zachowuje się tak, jak mówi model, więc poniższe reszty można
przypisać solverowi, a nie błędowi modelowania czy pomiaru.

Ten sam model przewidział przejście 2 na 0,52 dB RMS; zmierzony wynik to
0,90 dB (błąd na pasmo maks. 0,92 dB, średnio 0,29 dB). Wystarczająco dobre,
żeby się nim kierować, ale nie dość precyzyjne, żeby ufać mu jako ostatecznej
odpowiedzi.

---

### Znaleziony defekt: nakładanie się kaskady → [#3](https://github.com/tarka1939/Equalizer/issues/3)

`flatten.py` wylicza wzmocnienie każdego pasma, odwracając zmierzoną
odpowiedź *tylko w środku tego pasma*, ale pasma to kaskada nakładających
się filtrów szczytowych Q=1. Żądane wzmocnienie to nie dostarczone
wzmocnienie:

| Pasmo | Żądane | Dostarczone | Różnica |
|---|---|---|---|
| 125 Hz | −1,40 | **−4,72** | **−3,32** |
| 250 Hz | −0,28 | −2,30 | −2,02 |
| 4 kHz | +2,94 | **+0,59** | **−2,35** |
| 16 kHz | +6,18 | +3,78 | −2,40 |

Zaobserwowane skutki:

- **Płaskie pasma są aktywnie psute.** 125 Hz zmieniło się z +1,40 na −3,16,
  a 250 Hz z +0,28 na −1,79 w przejściu 1, bo korekcja −6,85 dB przy 62 Hz
  ciągnie sąsiada w dół.
- **Iterowanie przenosi błąd, zamiast go usuwać.** 4 kHz zmieniło się z
  −1,16 na −1,78 w przejściu 2, gdy korekcja przy 8 kHz się przesunęła i
  pociągnęła je za sobą.

Iterowanie to obejście. Naprawą jest wyliczanie wzmocnień względem
odpowiedzi kaskady — problem najmniejszych kwadratów z ograniczeniami —
zamiast odwracania punktowego.

### Powiązane ograniczenie → [#4](https://github.com/tarka1939/Equalizer/issues/4)

Generowanie krzywych jest ograniczone do dziesięciu środków pasm ISO ze
wspólnym Q równym 1,0. Format eksportu, schemat JSON i model odpowiedzi już
obsługują dowolne Fc i Q na filtr; nie robią tego tylko solver i CLI. Zależy
od #3, bo swobodne rozmieszczanie filtrów czyni nakładanie się bardziej, a nie
mniej istotnym.

---

### Co ten przebieg ustala, a czego nie

**Ustalone:**

- Przechwytywanie sweepu i dekonwolucja Fariny działają (<0,2 dB powyżej
  125 Hz offline, potwierdzone na sprzęcie).
- Wczytywanie IR w `measurement.py` jest poprawne na prawdziwych IR, łącznie
  z poprawką wyśrodkowania szczytu — prawdziwe eksporty mają szczyt blisko
  początku pliku, co niszczyło dawne okno Hanna na całą długość.
- Generowanie korekcji i automatyczny preamp w `flatten.py` dają krzywą,
  która wymiernie wypłaszcza prawdziwą odpowiedź.
- Wyjście `eqapo_export.py` jest przyjmowane przez Equalizer APO bez zastrzeżeń
  i stosowane tak, jak zapisano.
- Pętla jest **zbieżna** w kolejnych iteracjach, zamiast oscylować.

**Nieustalone:**

- **Bezwzględna dokładność akustyczna.** Mikrofon jest nieskalibrowany, więc
  krzywa koryguje mikrofon + głośnik + pomieszczenie razem. To nie jest preset
  do słuchania i nie należy go oceniać na ucho.
- Cokolwiek o repozytoryjnym APO dla Windows na żywej ścieżce audio (faza 4
  niewykonana).
- Cokolwiek o demonie Linux/PipeWire (faza 5 niewykonalna).
- Zachowanie poniżej ~62 Hz, gdzie niepewność pomiaru to ±1 dB.

---

### Odtworzenie

Faza 3 w tej postaci wymaga [`CurveGen/tools/`](../../CurveGen/tools),
`sounddevice` (`pip install sounddevice`) i indeksów urządzeń z
`python -c "import sounddevice; print(sounddevice.query_devices())"`.

Kolejność: zmierz z wyłączonym DSP → `eq-curvegen eqapo --input <ir> --ir
--output room_curve.txt` → dodaj `Include: room_curve.txt` do `config.txt`
Equalizer APO → zmierz ponownie → powtórz, **dodając** każdą nową krzywą obok
poprzednich, zamiast je zastępować.

---

## Przebieg 2 — 2026-10-13, środowisko na żywo: L0–L2.1

**Procedura:** [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md).
**Commit:** `aadbbc5` plus `CurveGen/tools/loopback.py` z commitu, który
dodaje ten wpis.
**Wynik:** bramka offline zielona; układ loopback jest bit w bit na
testowanym urządzeniu; **L2.2 i dalej zablokowane**, bo Equalizer APO nie
jest podpięty do żadnego aktywnego urządzenia (F3).

### L1 — bramka offline (fazy 0–2 z `TEST_PLAN.md`)

| Krok | Oczekiwane | Faktyczne |
|---|---|---|
| 1.1 ctest | 7/7 | ✅ 7/7 |
| 1.2 DLL APO | 4 konfiguracje | ✅ wszystkie 4 (tylko wcześniej istniejące ostrzeżenia `C4003` / `C4267`) |
| 1.3 RegistryUtilTests | 28 kontroli, 0 porażek | ✅ |
| 1.3 ComExportsTests | 42 kontrole, 0 porażek | ✅ |
| 1.4 pytest | 188 passed, 2 warnings | ✅ — plan nadal mówił 88 / 1 (F7, naprawione) |
| 1.5 GUI | 0 ostrzeżeń, 0 błędów | ✅ |
| 1.6 eq-daemon | kończy się kodem 1 na zaślepce IPC | ✅ |
| 2.2 Syntetyczna krzywa | −9,01 @ 125 Hz, +4,84 @ 2 kHz, preamp −4,07 | ✅ każde pasmo co do miejsca po przecinku |

Środowisko: venv Pythona 3.14, .NET SDK 10.0.302, Equalizer APO 1.4.2,
`soundcard` i `sounddevice` 0.5.6 (PortAudio V19.7.0-devel).

### L2.1 — układ loopback na testowanym urządzeniu

`loopback.py --device DC04U --amp 0.01`, przy częstotliwości miksu
urządzenia 44,1 kHz:

| | maks. \|błąd\| | przesunięcie | tło przed sygnałem | szczyt |
|---|---|---|---|---|
| L | 0,000 dB | −0,000 dB | −300 dBFS | −40,0 dBFS (= wejście) |
| R | 0,000 dB | −0,000 dB | | |

Ścieżka jest przezroczysta bit w bit, przy wzmocnieniu jednostkowym. To
dowodzi też, że Equalizer APO **nie** działa na tym urządzeniu: `config.txt`
dołącza `1060C.txt` (preamp −11 dB plus trzynaście filtrów), co byłoby tu nie
do przeoczenia.

### L2.1b — domyślne wyjście (Realtek), informacyjnie

To samo polecenie, `--device Realtek`, 48 kHz, uruchomione dwa razy:

| | 31 Hz | 125 Hz | 250 Hz | 500 Hz | 1 kHz | 4 kHz | 16 kHz |
|---|---|---|---|---|---|---|---|
| L | −92,8 | −73,5 | −72,3 | −70,2 | −69,0 | −61,7 | −60,0 |
| R | +2,65 | +2,19 | +5,67 | +5,20 | −3,25 | −1,77 | −0,60 |

Szczyt −30,3 dBFS ze sweepu −40,0 dBFS. R powtarza się z dokładnością do
0,01 dB w obu przebiegach, więc to deterministyczne przetwarzanie producenta,
a nie szum; `soundcard` zgłaszał też na tym urządzeniu nieciągłości danych
loopbacku (na DC04U żadnych). Dwie konsekwencje: to urządzenie nie może
służyć jako cel testów, a loopback ewidentnie odbiera sygnał *po* APO
urządzenia — i to właśnie nadaje sens płaskiemu wynikowi L2.1.

### Niewykonane

L2.2–L2.4 i L3 (zablokowane przez F3), L4 (wymaga uprawnień administratora),
L5 (wymaga `sudo apt install` w WSL), L6.

---

## Przebieg 3 — 2026-11-11/12, testowe VM: L1 i L5 w `eq-linux`

**Procedura:** L1 i L5 z [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md),
uruchamiane przez [`vm/linux/run_tests.py`](../../vm/linux/run_tests.py) w
jednorazowej VM VirtualBox przywracanej za każdym razem z czystego snapshotu
([`vm.md`](vm.md)).
**Commit:** `b76b15e` (wyniki w `D:/VMs/results/linux-20261112-001431/`).
**Wynik:** demon linuksowy się buduje, przechodzi każdy test jednostkowy i
poprawnie przetwarza dźwięk w działającym grafie PipeWire: **12/12
scenariuszy zaliczonych, a każda zmierzona odpowiedź mieści się w 0,05 dB od
modelu CurveGen**. Dotyczy to jednak dopiero stanu **po naprawie trzech
znalezionych tu defektów demona** (F8–F10) plus jednego artefaktu układu
testowego (F11). VM Windows (L2, L4) jest oskryptowana, ale **nie została
zbudowana**. Potrzebuje ok. 45 GB wolnego na `D:`, a było 15–25 GB.

### Środowisko

| Składnik | Wersja |
|---|---|
| Host | Windows 11 Home 26200, VirtualBox 7.2.8 działający przez Hyper-V (NEM) |
| Gość | Ubuntu 24.04.5 LTS, jądro 6.8.0-147, 1 vCPU, 4 GB |
| Narzędzia | GCC 13.3.0, CMake 3.28.3, .NET SDK 8.0.134, Python 3.12.3 |
| Audio | PipeWire 1.0.5, WirePlumber 0.4.17, atrapowy sterownik, bez sprzętu audio |

### L1 w VM

| Krok | Wynik |
|---|---|
| konfiguracja + build (Release) | ✅ 2 s + 25 s, **0 ostrzeżeń** (po F8) |
| ctest | ✅ 8/8 w 4,1 s, łącznie z `ipc_server_tests` |
| pytest CurveGen | ✅ 188 passed, 2 warnings |
| `dotnet build` GUI | ✅ 0 ostrzeżeń, 0 błędów |
| IPC `eq-daemon --no-audio` | ✅ `get_state` odpowiada; zniekształcone `set_bands` odrzucone |
| demon w działającym grafie PipeWire | ✅ 12/12 scenariuszy, 0 xrun, 0 powtórzeń nagrań |

`ipc_server_tests` jest tylko dla POSIX i nie buduje się na hoście Windows,
więc VM to jedyne miejsce, gdzie tu działa.

### L5: demon w działającym grafie PipeWire

Dwa klienty JACK łączą `eq-test-play → eq-daemon → eq-test-rec`. Każdy
scenariusz ustawia demona przez IPC, odtwarza sweep logarytmiczny
20 Hz–20 kHz i porównuje zdekonwolwowaną odpowiedź z `curvegen.response` dla
tej samej krzywej. Ścieżka jest cyfrowa od początku do końca, więc próg to
0,05 dB od 20 Hz do 20 kHz.

| Scenariusz | | Maks. \|błąd\| / wynik |
|---|---|---|
| L5.3a węzeł się pojawia, 2 wej. + 2 wyj., połączenia | ✅ | graf 48 kHz |
| L5.3b bypass | ✅ | bit w bit (maks. różnica próbek 0), opóźnienie 4096 próbek (5120 w innych przebiegach: o jedno kwantum więcej lub mniej, zależnie od harmonogramu grafu) |
| L5.3c włączony, płaska krzywa | ✅ | 9,6e-15 dB |
| L5.4a `set_bands`, krzywa 10-pasmowa | ✅ | 0,0203 dB |
| L5.4b `set_preamp` −6 dB | ✅ | 0,0226 dB |
| L5.4c `set_fir` 3 współczynniki, potem IIR | ✅ | 0,0185 dB |
| L5.4d `clear_fir` | ✅ | 0,0203 dB |
| L5.4e separacja L/R | ✅ | przesłuch −600 dBFS (cyfrowa cisza) |
| L5.4f CurveGen `measure` → `send` → demon | ✅ | 0,0130 dB względem presetu; odchylenie RMS pomieszczenia 3,29 → 0,63 dB |
| L5.4g zmiany krzywej na żywo pod tonem 1 kHz | ✅ | 28 zmian, najdłuższy ciąg zer 0, 0 xrun |
| L5.4h graf wymuszony 48 → 44,1 kHz | ✅ | 0,0105 dB (0,915 dB przed F9); względem projektu 48 kHz 0,241 dB |
| demon kończy się na SIGINT | ✅ | kod 0 |

L5.4f to cała pętla korekcji pomieszczenia: syntetyczne pomieszczenie (mod
+8 dB przy 62 Hz, +5 dB przy 125 Hz, −6 dB przy 2 kHz, +3 dB przy 8 kHz) jest
renderowane do WAV, potem `eq-curvegen measure` tworzy preset, a
`eq-curvegen send` wysyła go do demona. Demon dostarcza preset z dokładnością
pokazaną w tabeli, a odchylenie RMS pomieszczenia spada z 3,29 do 0,63 dB. To,
co zostaje, to głównie mod 62 Hz, rezonans Q 4, którego pasmo graficzne Q 1
nie może ściąć tak wąsko. To argument za trybem parametrycznym (tylko
Equalizer APO, [#4](https://github.com/tarka1939/Equalizer/issues/4)), a nie
błąd dostarczania.

Stabilność: od poprawki F10 każde uruchomienie demona kończyło się kodem 0:
13 z 13, bez nowych plików core. Przed poprawką mniej więcej co drugie
kończyło się kodem −11. Ani ostatni przebieg, ani trzy pełne przebiegi na
żywo tuż przed nim nie potrzebowały powtórzenia nagrania.

### Znalezione i naprawione defekty

Backend PipeWire nigdy nie był kompilowany na żadnej maszynie używanej w tym
repozytorium, bo żadna nie miała `libpipewire-0.3-dev`. VM dała mu pierwszą
kompilację i pierwszy prawdziwy graf.

- **F8: nie kompilował się.** Nie przeszedł na trzech rzeczach, które
  przeoczyło czytanie kodu. Deklaracja zapowiadająca `struct spa_pod` wewnątrz
  `namespace eq` (nowy typ, więc `OnParamChanged` nie pasował do niczego, co
  deklaruje PipeWire). Inicjalizatory desygnowane `pw_filter_events` w innej
  kolejności niż deklaracje. I niestały argument `spa_format_audio_raw_build()`
  w PipeWire 1.0. Teraz buduje się z 0 ostrzeżeń.
- **F9: krzywa pozostawała zaprojektowana dla 48 kHz.** Porty DSP
  `pw_filter` negocjują format bez częstotliwości, więc `param_changed` nigdy
  jej nie zgłaszał. Częstotliwość pochodzi teraz z `position->clock.rate` w
  `OnProcess`, a pasma są przeprojektowywane na wątku sterującym po ponownym
  `Prepare()`. Przy 44,1 kHz błąd wynosił 0,915 dB, co odpowiada
  współczynnikom 48 kHz uruchomionym przy 44,1 kHz z dokładnością do
  0,06 dB. Po poprawce to 0,0105 dB, a `get_state` zgłasza 44100.
- **F10: SIGSEGV przy zamykaniu, mniej więcej co drugi przebieg.** Zrzut
  pamięci pokazał wątek główny wykonujący niezmapowany kod. `pw_main_loop_quit()`
  w `Close()` uruchamia kod wtyczki pętli SPA, podczas gdy sprzątanie wątku
  pętli mogło dojść do `pw_deinit()` i wyładować tę wtyczkę. `Close()` i
  jedyna ścieżka `TearDown()` dzielą teraz `m_lifecycleMutex`.
- **F11 (układ testowy, nie demon): sporadyczne fałszywe porażki do 17 dB.**
  W VM cykl grafu jest od czasu do czasu pomijany bez xrun. Gdy pomijają go
  oba testowe klienty JACK, nic nie ginie. Gdy pomija go tylko rejestrator,
  brakuje jednego bloku 1024 próbek. Po wyrównaniu o ten blok wyjście demona
  zgadzało się z modelem do 1e-4. Próba 90 nagrań znalazła 6 wspólnych
  pominięć (jedno w środku sweepu, a to nagranie przeszło), 2 pominięcia
  tylko rejestratora i 1 nieudane nagranie, które było pominięciem tylko
  rejestratora w środku sweepu. Układ porównuje teraz pominięte cykle obu
  klientów i powtarza nagranie, gdy się różnią, do 3×. Raportuje
  `rig_retakes` i zachowuje próbki nieudanego scenariusza
  (`live/<id>-fail.npz`).

### Incydent: zapełnił się dysk hosta

Podczas pierwszego pełnego przebiegu na `D:` zostało 88 KB wolnego, a plik
stronicowania hosta urósł do 30,9 GB. VirtualBox wstrzymał VM
(`VERR_DISK_FULL`), co wyglądało na zawieszenie. Skrypty odmawiają teraz
startu poniżej progu wolnego miejsca (6 GB dla Linuksa, 10 GB na przebieg
Windows) i podają przyczynę, gdy VM jest wstrzymana.

### Niewykonane

L2.2–L2.4, L3, L4 i L6. L4 ma teraz VM (`eq-win`), jeszcze niezbudowaną z
braku miejsca na dysku (L2 i L4 wykonano w niej później: przebieg 4). L2.2
jest odblokowane na hoście: Equalizer APO jest znów podpięty do DC04U.

---

## Przebieg 4 — 2026-11-12 do 2026-11-27, testowa VM: L2.2–L2.4 i L4 w `eq-win`

**Procedura:** L2.2–L2.4 i L4 z [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md),
uruchamiane przez [`vm/windows/run_tests.py`](../../vm/windows/run_tests.py)
w jednorazowej VM VirtualBox przywracanej za każdym razem z czystego
snapshotu ([`vm.md`](vm.md)).
**Commity:** L2: `bf20ada` (`D:/VMs/results/windows-20261127-154038/`). L4:
`50be99b` (`D:/VMs/results/windows-20261113-045157/`); od tego czasu żaden
kod źródłowy APO się nie zmienił.
**Wynik:** **każda kontrola L2 i L4 przechodzi w VM**, wszystkie z 0,000 dB
(L2.2, L2.3) albo w granicach 0,014 dB (L4), ale dopiero po naprawie pięciu
znalezionych tu defektów produktu (F12, F15, F16, F17, F20). Dwa ustalenia
zmieniają to, co twierdziły wcześniejsze przebiegi i dokumenty.
Repozytoryjne APO nigdy nigdzie nie przetwarzało dźwięku (F15–F17). Każda
konfiguracja parametryczna lub osobna dla kanałów, jaką CurveGen kiedykolwiek
wyeksportował, zamieniała wyjście Equalizer APO w cyfrową ciszę (F20). Na
hoście L2.2 i L4 nie były wykonywane.

### Środowisko

| Składnik | Wersja |
|---|---|
| Host | jak w przebiegu 3; `Equalizer.dll` zbudowany tam, MSVC 14.51, Release x64 |
| Gość | Windows 11 Pro 26H2, build 26300.9457, nieaktywowany, 2 vCPU, 4 GB |
| Audio | VirtualBox HDA na sterowniku hosta null: jedno aktywne urządzenie, stereo, 44,1 kHz, wbudowany sterownik i APO SFX/MFX |
| Oprogramowanie | Equalizer APO 1.4.2, Python 3.12.10 |

Każda liczba poniżej to własny loopback WASAPI silnika audio, pobrany po APO:
cyfrowo od początku do końca, bez przetwornika, bez mikrofonu. Próg to
0,25 dB od 20 Hz do 20 kHz na obu kanałach. Bazowy bypass mierzył 0,000 dB w
każdym liczonym tu przebiegu.

### L4: repozytoryjny `Equalizer.dll` w `audiodg.exe`, bez udziału Equalizer APO

Każdy układ rejestru jest stosowany przez `vm/windows/set_fx.ps1`, silnik
audio restartowany, a loopback porównywany z trzema oczekiwaniami:
nieprzetworzony, wkompilowana krzywa raz, krzywa dwa razy.

| Układ | Rejestr | audiodg ładuje DLL | Wynik | Maks. \|błąd\| |
|---|---|---|---|---|
| `sfx` | nasz CLSID w `{d04e05a6…},5` | tak | ✅ krzywa zastosowana **raz** | 0,014 dB |
| `csfx` | nasz CLSID w złożonej liście `,13` | **nie** | płasko, nieprzetworzone | 0,000 dB od bypassu |
| `sfx_mfx` | `,5` i `,6` (co mówił kiedyś `LOCAL_TEST_GUIDE.md` §2.3) | tak | krzywa zastosowana **dwa razy** | 0,023 dB od 2× |
| `sfx`, `DisableProtectedAudioDG` = 0 | `,5` | tak | ✅ raz | 0,014 dB |
| `sfx`, `DisableProtectedAudioDG` = 1 | `,5` | tak | ✅ raz | 0,014 dB |

Te dwa przebiegi to pierwszy raz, gdy własne APO projektu zmierzono
przetwarzające dźwięk na żywo. Wcześniejszy, na `40cead1`
(`windows-20261112-201108`), zgadza się co do ostatniej cyfry, poza tym, że
`sfx_dpadg1` został tam przerwany przez F19.

Trzy odpowiedzi, które były otwarte:

- **Który klucz honoruje Windows 11:** przestarzały `,5`. Zapisanie tylko
  złożonej listy `,13` nic nie robi na tym urządzeniu (DLL nawet się nie
  ładuje).
- **`u32MaxInstances = 1` nie jest egzekwowane między gniazdami.** Poproszony
  o APO zarówno w `,5`, jak i w `,6`, silnik utworzył dwa i zastosował
  krzywą dwa razy: do +12,3 dB zamiast +6,1. `LOCAL_TEST_GUIDE.md` nie ustawia
  już obu.
- **`DisableProtectedAudioDG` nie miało tu znaczenia**: niepodpisana DLL
  ładowała się i przetwarzała przy wartości 0 i 1. Dotyczy to tego gościa, w
  którym audiodg w żadnym przypadku nie działał jako chroniony. Nie pokazuje to,
  że ustawienie jest zbędne na maszynie, gdzie audiodg jest chroniony, więc
  dawne awarie na hoście pozostają tym niewyjaśnione.

Przed poprawkami: na `9a864f4` (F15 i F16 naprawione, F17 nie) audiodg ładował
DLL i działał bez niej. `sfx` wracał bit w bit nieprzetworzony, a przy
`sfx_mfx` każdy strumień kończył się `0x80040110`.

### L2: Equalizer APO stosujący wyjście CurveGen

`eq-win` podpina Equalizer APO 1.4.2 przez jego własny Device Selector
(sterowany przez UI Automation, więc rejestr kończy w takim stanie, w jakim
zapisuje go Equalizer APO), restartuje się, a potem wskazuje w `config.txt`
kolejno każdą konfigurację.

| Krok | Konfiguracja | Przed F20 (`50be99b`) | Na `bf20ada` |
|---|---|---|---|
| pytest CurveGen w gościu | — | 204 passed | ✅ 221 passed |
| L2.2 syntetyczna krzywa 10-pasmowa | `synthetic_config.txt` | ✅ 0,000 dB | ✅ 0,000 dB |
| L2.3 parametryczna | `param.txt` | ❌ cisza, −300 dBFS | ✅ 0,000 dB |
| L2.3 osobno dla kanałów, `--match-channels` | `perch.txt` | ❌ cisza | ✅ 0,000 dB, L i R każdy do swojej krzywej |
| L2.3 kontrola negatywna: bez końcowego `Channel: all` | `leak.txt` | ❌ cisza | ✅ 0,000 dB: dodatkowy filtr trafia tylko na R, jak w modelu |
| L2.4 syntetyczna krzywa przy pełnej skali | `synthetic_config.txt`, `--amp 1.0` | ✅ 0,135 dB, szczyt −0,1 dBFS | ✅ 0,135 dB, szczyt −0,1 dBFS |

0,000 dB to nie szczęście w zaokrąglaniu: na tym urządzeniu loopback jest
bit w bit poza filtrami, więc zmierzona odpowiedź *jest* modelem
konfiguracji z CurveGen, co do trzech miejsc po przecinku.

L2.2 odpowiada też na pytanie F5 z planu: ten Equalizer APO podpina się przez
przestarzałe klucze `PKEY_FX_*`, a silnik je honoruje na urządzeniu Windows 11
26H2. L4 mówi to samo o repozytoryjnym APO.

**F20, potwierdzone w silniku.** Z włączonym śladem Equalizer APO sonda
zmierzyła filtry `param.txt` jeden po drugim (wyniki i konfiguracje w
`windows-20261127-154038/probe/`). Własny log Equalizer APO czyta
`Fc 124.426 Hz` jako **124426 Hz**, a `Fc 1991.888 Hz` jako
**1.99189e+06 Hz**. Każda konfiguracja zawierająca pierwszy wychodziła cicha
(−300 dBFS): filtr powyżej Nyquista, niestabilny przy 44,1 kHz. Drugi sam był
stabilny i słyszalny w złym miejscu: +5,90 dB przy 7388 Hz, swoim aliasie, i
+0,42 dB przy 1992 Hz, gdzie miał być. Zapisane z dwoma miejscami po
przecinku oba filtry lądują tam, gdzie zapisano (`124.43 Hz`, −7,87 dB przy
124 Hz; `1991.89 Hz`, +5,90 dB przy 1992 Hz). Poprawka jest w
`eqapo_export._format_hz` (`c6b0a8b`).

**L2.4 nie może nie przejść według kryterium szczytu (F22).** Ta sama sonda
odtworzyła syntetyczną krzywą przy pełnej skali z usuniętym preampem:
+4,84 dB podbicia przy 2 kHz, co nieograniczona ścieżka zmiennoprzecinkowa
pokazałaby jako ok. +4,8 dBFS. Loopback miał szczyt −0,1 dBFS, tak samo jak z
preampem i z płaską konfiguracją. Ogranicznik wyjściowy Windows trzyma go
tam, więc brak preampu widać tylko jako redukcję wzmocnienia ogranicznika w
odpowiedzi. Plan ocenia teraz L2.4 wyłącznie po progu odpowiedzi. 0,135 dB,
które zostaje z preampem na miejscu, jest przy 2 kHz, gdzie krzywa ma szczyt,
a pomiar leży tam *poniżej* modelu (−0,12 dB wobec +0,01 dB). To ogranicznik
przycinający szczyt, który automatyczny preamp zostawia na +0,011 dB
wzmocnienia netto przy 44,1 kHz: CurveGen dobiera preamp dla 48 kHz z pliku
WAV i zaokrągla go do dwóch miejsc po przecinku.

### Znalezione i naprawione defekty

Produkt:

- **F12:** `eq-curvegen` wypisywał znaki ramek i padał przy stdout w cp1252,
  który dostaje od potoku GUI na Windows. Każda krzywa, o którą prosiło GUI,
  zawodziła na takiej maszynie (`9e314ea`).
- **F15:** `DllRegisterServer` zapisywał wpis katalogu APO do klucza, którego
  Windows ani nie tworzy, ani nie czyta, i zapisywał 5 z 12 wartości wpisu,
  a `regsvr32` zgłaszał sukces (`6ee6cc0`).
- **F16:** klucz `FxProperties` urządzenia odmawia zapisu nawet SYSTEM-owi,
  więc żaden udokumentowany sposób wskazania urządzeniu APO nie działał.
  `vm/windows/set_fx.ps1` zapisuje go z uprawnieniami kopii/przywracania i
  najpierw zachowuje każdą wartość (`82ba4ee`).
- **F17:** audiodg tworzy każde APO *zagregowane*; nasze odmawiało agregacji
  (`CLASS_E_NOAGGREGATION`, utrwalone przez test jednostkowy jako poprawne),
  więc audiodg ładował DLL i działał bez niej (`ce95c1a`).
- **F20:** wartości `Fc` z trzema miejscami po przecinku, czytane przez
  Equalizer APO jako tysiące (`c6b0a8b`).

Układ testowy i środowisko (żadne z nich nie jest defektem produktu, wszystko
obsłużone w skryptach): F13 (niedobory i wypełnianie WASAPI w `soundcard`),
F14 (zamrożenia VM po stronie hosta pod presją pamięci), F18 (host spał
4 h 55 min w trakcie przebiegu), F19 (`python.exe` padający z `0xC000070A` w
trakcie nagrania; powtarzane), F21 (gość zawieszony na dobre, zostawiający
`VBoxHeadless`), F22 (kryterium L2.4). W tej rundzie także: `showvminfo` na
chwilę zawodzi, gdy zamyka się sesja VM, co zakończyło jeden przebieg
(`9d668a5`). Device Selector z Equalizer APO raz zignorował każde kliknięcie;
skrypt teraz ponawia i loguje, co ma fokus wejścia (`adff175`). Skrypty
uruchomieniowe odmawiają teraz startu VM na hoście z niedoborem pamięci
(`bf20ada`). Sześć przebiegów stracono: zawieszenie gościa i jego pozostałe
procesy (F21), awaria `showvminfo`, zignorowane kliknięcia i dwa restarty
hosta 2026-11-27. Folder każdego przebiegu ma `ABORTED.txt` z przyczyną.

### Niewykonane

- **L2.2 i L4 na hoście** (L2 wykonano tam później: przebieg 5). L2.2
  zastąpiłoby na czas sesji `config.txt` Equalizer APO użytkownika. L4
  rejestruje niepodpisaną DLL w silniku audio maszyny. Oba czekają na zgodę
  użytkownika.
- **L3** (akustyczne, wymaga użytkownika przy głośnikach) i **L6** (GUI na
  pulpicie Windows).
- Repozytoryjne APO przy częstotliwościach próbkowania innych niż 44,1 kHz i
  na więcej niż jednym urządzeniu: VM ma jedno.

---

## Przebieg 5 — 2026-11-28, host: L2.1–L2.4 na DC04U

**Procedura:** L0, L2.1–L2.4 z [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) na
prawdziwej maszynie, za zgodą użytkownika i bez przetwornika na DAC-u (nic
nie było podłączone do gniazda DC04U; głośność Windows pozostawiono bez
zmian).
**Commit:** `3644f0e`, konfiguracje wygenerowane przez
`vm/windows/make_rooms.py` i `eq-curvegen` na hoście
(`D:/VMs/results/host-20261128-114334/`).
**Wynik:** **każda kontrola L2 przechodzi na hoście, z tymi samymi liczbami
co VM co do trzech miejsc po przecinku.** L4 nie zostało wykonane: powłoka
agenta nie ma podniesionych uprawnień, a rejestracja DLL, zapis
`FxProperties` i restart `audiosrv` wymagają administratora.

**L0.** DC04U znów pojawił się pod nowym GUID,
`{9178ae2c-b58a-44f5-b12b-67e2d0374366}`, 44,1 kHz, z Equalizer APO na
przestarzałych kluczach (`{d04e05a6…},5` i `,7`) i w `Child APOs`;
`DisableProtectedAudioDG` = 1. `config.txt` użytkownika miał wszystkie linie
zakomentowane. Został zachowany, zastąpiony na czas sesji przez
`Include: live_test.txt` i potem przywrócony (SHA-256 identyczny; pliki sesji
usunięto).

| Krok | Konfiguracja | Wynik |
|---|---|---|
| L2.1 bypass, −40 dBFS | pusty `live_test.txt` | ✅ 0,000 dB, tło przed sygnałem −300 dBFS |
| L2.2 syntetyczna krzywa 10-pasmowa | `synthetic_config.txt` | ✅ 0,000 dB (−13,82 dB przy 125 Hz, jak w modelu) |
| L2.3 parametryczna | `param.txt` | ✅ 0,000 dB |
| L2.3 osobno dla kanałów, `--match-channels` | `perch.txt` | ✅ 0,000 dB |
| L2.3 kontrola negatywna, bez końcowego `Channel: all` | `leak.txt` | ✅ 0,000 dB: wycieka jak w modelu |
| L2.4 syntetyczna krzywa przy pełnej skali | `synthetic_config.txt`, `--amp 1.0` | ✅ 0,135 dB, szczyt −0,1 dBFS (F22) |
| Po przywróceniu `config.txt` użytkownika | oryginał | ✅ 0,000 dB płasko |

Każdy krok miał dwa czyste nagrania zgodne do 0,000 dB. Tak więc na
maszynie użytkownika Equalizer APO działa na DC04U i dokładnie stosuje każdy
rodzaj konfiguracji, jaki eksportuje CurveGen, łącznie z parametrycznymi i
osobnymi dla kanałów, które przed F20 grały jako cisza. Reszta L2.4 to te
same 0,135 dB przy 2 kHz co w VM, czyli ogranicznik silnika, a nie
urządzenie.

Głośność Windows nie wpływa na pomiar: loopback WASAPI jest pobierany
wewnątrz silnika, przed urządzeniem, a nagranie bypassu jest bit w bit.

### Niewykonane

- **L4 na hoście** wymaga powłoki z podniesionymi uprawnieniami (UAC), więc
  czeka na użytkownika (wykonano je później tego samego dnia: przebieg 6). VM
  mówi, czego się spodziewać: tylko przestarzały klucz `,5`, nigdy `,5` i `,6`
  razem. Equalizer APO musi być odpięty od DC04U albo jego konfiguracja pusta,
  inaczej obie krzywe się nałożą.
- **L3** i **L6**, jak wcześniej.

---

## Przebieg 6 — 2026-11-28, host: L4 na DC04U

**Procedura:** L4 z [`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md), układ A (tylko
przestarzały `,5`), wykonane przez użytkownika, z podniesionymi
uprawnieniami, przez
[`Equalizer/tests/live/host_l4.ps1`](../../Equalizer/tests/live/host_l4.ps1).
**Commit:** `6961152`; `Equalizer.dll` Release x64 przebudowany z `95bf953`
(SHA-256 `09898C84…3666FB`). Wyniki:
`Equalizer/tests/live/results/host-l4-20261128-130052/` (ignorowane przez
git).
**Wynik:** **własne APO projektu przetwarza dźwięk na żywo na maszynie
użytkownika: wkompilowana krzywa, zastosowana dokładnie raz, w granicach
0,014 dB.** To pierwszy raz, gdy `Equalizer.dll` widziano działające poza VM,
i zgadza się z VM (przebieg 4) co do ostatniej cyfry.

| Krok | Oczekiwanie | Wynik |
|---|---|---|
| 01 przed | płasko | ✅ 0,000 dB |
| 02 po `regsvr32` + `,5` = nasz CLSID + restart audiosrv | krzywa raz | ✅ **0,014 dB** maks., RMS 0,003 |
| | | `Equalizer.dll` załadowany w `audiodg.exe`: tak |
| 03 ten sam stan | płasko | ❌ 6,142 dB obok, jak być musi |
| 04 ten sam stan | krzywa dwa razy | ❌ 6,143 dB obok, jak być musi |
| 05 po cofnięciu | płasko | ✅ 0,000 dB |

Środowisko: DC04U `{9178ae2c-b58a-44f5-b12b-67e2d0374366}`, 44,1 kHz;
`DisableProtectedAudioDG` = 1 (odczytane, niezmienione); APO post-mix z
Equalizer APO zostało w `,7` z `config.txt`, którego wszystkie linie są
zakomentowane.

Cofnięcie zadziałało: wszystkie 7 wartości `FxProperties` zgadzało się z
kopią, `regsvr32 /u` usunął oba klucze, folder testowy został usunięty, a
DC04U znów mierzył płasko. Trzy rzeczy w raportowaniu skryptu były błędne,
wszystkie od tego czasu naprawione:

- Próbował ponownie uruchomić *każdą* usługę, która działała przed testem i
  była zatrzymana po nim. Obejmowało to Klienta zasad grupy (`gpsvc`), który
  zatrzymuje się i uruchamia sam i którego administratorzy mogą nie móc
  uruchomić, więc przebieg zgłosił pozorny „RESTORE PROBLEM”. Restart audio
  go nie dotknął, a kilka minut później znów działał. Teraz brane są pod
  uwagę tylko usługi zależne od `audiosrv`.
- Ten komunikat gubił nazwę usługi (`$_` wewnątrz `catch` to błąd).
- `summary.txt` wychodził w połowie w ASCII, w połowie w UTF-16, bo
  `Tee-Object -Append` z Windows PowerShell 5.1 pisze w UTF-16. Teraz jest
  zapisywany w ASCII.

Wcześniejsza próba tego samego dnia od razu zamknęła swoje okno, niczego nie
zmieniając. Uruchomiony z podniesionymi uprawnieniami z PowerShell 7, Windows
PowerShell 5.1 odziedziczył `PSModulePath` z PowerShell 7, załadował jego
`Microsoft.PowerShell.Utility` i nie miał `Get-FileHash`; błąd wystąpił przed
pauzą skryptu. Skrypty resetują teraz `PSModulePath` pod 5.1 i pauzują przy
każdym nieoczekiwanym błędzie.

---

## Przebieg 7 — 2026-11-28, poszerzony silnik: testy kompilacji i L5 w `eq-linux`

**Co się zmieniło:** własny silnik projektu przeszedł z 10 pasm szczytowych
przy jednym Q na `DSP::FilterBank`, dowolną listę do 128 filtrów PK / LSC / HSC
(`ARCHITECTURE.md` §2.4). Demon przyjmuje ją jako `set_filters`
(`ipc_protocol.md`), CurveGen zapisuje ją jako preset w wersji 2
(`layers --preset`, `autoeq --preset`), a `send` ją dostarcza; zakładka EQ w
GUI ma **Apply to eq-daemon**, a APO dla Windows uruchamia `FilterBank` w
miejsce `Equalizer10Band`. **Commity:** od `ac6fe2f` do `2016c61`.
**Przebieg w VM:** `D:\VMs\results\linux-20261128-160201`.
**Wynik:** wszystko zielone. Demon stosuje listę parametryczną z półkami, a
także cały projekt EQ, z dokładnością do 0,03 dB w żywym grafie PipeWire;
wyjście APO nie zmieniło się ani o bit.

| Zestaw | Gdzie | Wynik |
|---|---|---|
| `ctest` | `eq-linux` (GCC) | ✅ 9/9, z `filter_bank_tests` |
| `ctest` | host (MSVC) | ✅ 8/8 (bez `ipc_server_tests` na Windows) |
| `EqualizerComExportsTests` | host | ✅ 74 sprawdzenia, 0 błędów |
| `EqualizerRegistryUtilTests` | host | ✅ 42 sprawdzenia, 0 błędów |
| CurveGen `pytest` | `eq-linux` | ✅ 304 zaliczone |
| `GUI.Tests` | host | ✅ 51 zaliczonych, z testem prawdziwego CurveGen |
| L5 w żywym grafie | `eq-linux` | ✅ 14/14 scenariuszy, 0 xrunów, 0 powtórek |

Dwa nowe scenariusze na żywo oraz te, które zamiana silnika mogła przesunąć
(ten sam próg co w przebiegu 3: 0,05 dB, 20 Hz–20 kHz):

| Scenariusz | | Maks. \|błąd\| |
|---|---|---|
| L5.4a `set_bands`, krzywa 10 pasm | ✅ | 0,0203 dB (bez zmian względem przebiegu 3) |
| L5.4f CurveGen `measure` → `send` | ✅ | 0,0130 dB (bez zmian) |
| L5.4h graf wymuszony 48 → 44,1 kHz | ✅ | 0,0105 dB, teraz bez ponownego wysyłania pasm przez backend |
| **L5.4i** `set_filters`: PK, LSC, HSC, Q 0,7–8, jeden filtr wyłączony | ✅ | 0,0268 dB względem modelu CurveGen; `get_state` zgłasza `"curve": "filters"` |
| **L5.4j** projekt EQ → `layers --preset` → `send` | ✅ | 0,0135 dB względem presetu; 0,0185 dB względem sumy rysowanej przez projekt |

Zamiana w APO jest przypięta testem, a nie zmierzona:
`ApoProcess_OutputIsBitExactWithTheTenBandEngineItReplaced` przechodzi
prawdziwą ścieżkę `LockForProcess()` → `APOProcess()` i porównuje próbka po
próbce ze starym silnikiem, więc wynik L4 z przebiegu 6 nadal opisuje tę DLL.
Na DC04U nie był powtarzany.

Pierwsza próba w VM (`linux-20261128-155200`) nie przeszła kroków `venv`,
`gui_build` i `pipewire_live` przez awarię DNS w gościu (pip i NuGet nie mogły
rozwiązać nazw); kompilacja i `ctest` przeszły. Powtórka powyżej niczego nie
zmieniała.

### Nie uruchomiono

- Demona na Windows (backend WASAPI to nadal zaślepka).
- Listy filtrów w APO: nadal stosuje tylko wkompilowaną krzywą.
- Akustycznego sprawdzenia krzywej parametrycznej przez demona; L5 jest cyfrowe.

---

## Przebieg 8 — 2026-11-28, krzywe docelowe i warstwa krzywej: L5 w `eq-linux`

**Co się zmieniło:** auto-EQ może celować we własną krzywą docelową / domową
(`--target`, format `Hz dB` z REW) zamiast w płaską, a projekt EQ ma czwartą
warstwę: krzywą podaną jako punkty częstotliwość / wzmocnienie. Equalizer APO
dostaje ją jako linię `GraphicEQ`, demon jako minimalnofazowy FIR z 4096
współczynnikami w presecie w wersji 2 (`"fir"`), wysyłany przez `set_fir` po
sprawdzeniu częstotliwości próbkowania (`ARCHITECTURE.md` §6.3).
**Commity:** od `1a3048c` do `55ad955`; bez zmian w C++.
**Przebieg w VM:** `D:\VMs\results\linux-20261128-214628`.
**Wynik:** wszystko zielone. Demon daje warstwę krzywej z dokładnością
0,0001 dB względem współczynników i 0,21 dB względem rysowanej krzywej, a
preset zaprojektowany dla innej częstotliwości odrzuca, niczego nie zmieniając.

| Zestaw | Gdzie | Wynik |
|---|---|---|
| `ctest` | `eq-linux` (GCC) | ✅ 9/9 |
| CurveGen `pytest` | `eq-linux` | ✅ 349 zaliczonych, łącznie z przypadkami `send` przez gniazdo uniksowe |
| CurveGen `pytest` | host | ✅ 344 zaliczone, 5 pominiętych (przypadki z gniazdem uniksowym) |
| `GUI.Tests` | host | ✅ 59 zaliczonych, łącznie z testem z prawdziwym CurveGen |
| `gui_build` | `eq-linux` | ✅ |
| L5 w żywym grafie | `eq-linux` | ✅ 15/15 scenariuszy |

| Scenariusz | | Wynik |
|---|---|---|
| **L5.4k** warstwa krzywej → `layers --preset` → `send` | ✅ | 4096 współczynników przy 48 kHz, `fir_length` w `get_state` 4096; maks. \|błąd\| 0,0001 dB względem współczynników, 0,2096 dB względem rysowanej krzywej (próg 0,3 dB); preset dla 44,1 kHz odrzucony, demon bez zmian |

Te 0,21 dB to błąd projektu FIR (4096 współczynników nie odtworzy dokładnie
ostrych narożników rysowanej krzywej), a nie silnika; same współczynniki
przechodzą niemal bit w bit.

Strona Equalizer APO jest sprawdzona względem jego kodu źródłowego, jeszcze
nie pomiarem. W `GainIterator::gainAt` Equalizer APO `GraphicEQ` interpoluje
liniowo w dB po log-częstotliwości i trzyma wartości końcowe, czyli tak, jak
modelują to `fir.curve_db` i `parse_eqapo`. Jego liczby nie podlegają regule
trzech miejsc po przecinku z `getFreq`. Equalizer APO realizuje tę linię
własnym minimalnofazowym FIR z 16384 współczynnikami.

### Nie uruchomiono

- Pętli zwrotnej L2 z konfiguracją `GraphicEQ` w `eq-win` ani na DC04U.
- Zmiany częstotliwości grafu z zainstalowanym FIR krzywej: backend odtwarza
  współczynniki, więc krzywa przesunęłaby się w częstotliwości (opisane, nie
  przetestowane).
- Akustycznego sprawdzenia warstwy krzywej.

---

## Przebieg 9 — 2026-11-28, wszystkie typy filtrów Equalizer APO: testy kompilacji i L5 w `eq-linux`

**Co się zmieniło:** silnik (`DSP::FilterBank`) wykonuje wszystkie osiem
biquadów Equalizer APO (PK, LSC, HSC, LP, HP, BP, NO, AP) w double, a
`set_filters` przyjmuje każdy z nich. Warstwa użytkownika w projekcie EQ
przyjmuje też półki narożnikowe zadane nachyleniem (`LS` / `HS`) oraz filtry
LP / HP Butterwortha do 48 dB/okt. `layers` rozwija je na te biquady, które
zbudowałby sam Equalizer APO. `parse_eqapo` czyta całą składnię `Filter`
Equalizer APO (`ARCHITECTURE.md` §2.4, §6.3).
**Commity:** od `44d1c3d` do `56318d3`. **Przebieg w VM:**
`D:\VMs\results\linux-20261128-221751`. Była to pierwsza kompilacja GCC
poszerzonego `FilterBank` i testów IPC dla ośmiu typów.
**Wynik:** wszystko zielone. Projekt z dziesięcioma filtrami wszystkich
typów, rozwinięty do 14 biquadów, dociera do demona z dokładnością
0,00002 dB względem presetu i 0,0003 dB względem krzywej rysowanej na karcie
EQ.

| Zestaw | Gdzie | Wynik |
|---|---|---|
| `ctest` | `eq-linux` (GCC) | ✅ 9/9 |
| CurveGen `pytest` | `eq-linux` | ✅ 401 zaliczonych |
| CurveGen `pytest` | host | ✅ 396 zaliczonych, 5 pominiętych (przypadki z gniazdem uniksowym) |
| `GUI.Tests` | host | ✅ 60 zaliczonych, łącznie z testem z prawdziwym CurveGen |
| `ctest` | host (MSVC) | ✅ 8/8 |
| `gui_build` | `eq-linux` | ✅ |
| L5 w żywym grafie | `eq-linux` | ✅ 16/16 scenariuszy, 0 xrunów |

| Scenariusz | | Wynik |
|---|---|---|
| **L5.4l** wszystkie typy filtrów → `layers --preset` → `send` | ✅ | HP 24 dB/okt, LS 12 dB/okt, PK, NO, BP, AP, HS 6 dB/okt, LP 48 dB/okt, LSC i jeden wyłączony HSC: 14 biquadów, z czego 13 aktywnych, a `get_state` wymienia 14. Maks. \|błąd\| 0,00002 dB względem presetu i 0,0003 dB względem rysowanej krzywej, w obu kanałach |
| L5.4i, L5.4j, L5.4k | ✅ | Bez zmian względem Przebiegu 8 (≤ 0,00003 dB). L5.4k znów daje 0,2096 dB względem rysowanej krzywej, czyli błąd projektu FIR |

### Nie uruchomiono

- Pętli zwrotnej L2 w `eq-win` z konfiguracją, która używa nowych typów.
  Strona Equalizer APO jest sprawdzona względem jego kodu źródłowego
  (`BiQuad.cpp`, `BiQuadFilterFactory`), jeszcze nie pomiarem.
- APO dla Windows z którymkolwiek z nowych typów: nadal wykonuje tylko
  wkompilowaną krzywą 10-pasmową.

---

## Przebieg 10 — 2026-11-28, krzywe osobne dla kanałów w silniku i demonie: testy kompilacji i L5 w `eq-linux`

**Co się zmieniło:** filtr w `DSP::FilterBank` może być zawężony do części
kanałów (`FilterSpec::channelMask`, zawężanie `Channel:` z Equalizer APO),
a lista filtrów może nieść do 8 wzmocnień kanałów (`Preamp` pod `Channel:`
w Equalizer APO), publikowanych i zastępowanych razem z filtrami.
`set_filters` przyjmuje je jako `"channels"` przy filtrze i
`"channel_gains_db"`, a `get_state` zgłasza jedno i drugie. `eqapo --preset`
zapisuje korekcję osobną dla głośników dla demona, a `send` ją przekazuje;
to samo robi **Apply to eq-daemon** w GUI. `EqPipeline` nie pomija już
listy samych filtrów bez wzmocnienia (LP / HP / BP / NO / AP) jak przejścia
bez zmian (`ARCHITECTURE.md` §2.4, §6; `ipc_protocol.md`).
**Commity:** od `f8babc8` do `70a1957`. **Przebieg w VM:**
`D:\VMs\results\linux-20261128-223617`. Była to pierwsza kompilacja nowego
testu IPC (`IpcServer_SetFiltersTakesChannelsAndChannelGains`, tylko POSIX).
**Wynik:** wszystko zielone. W działającym demonie każdy głośnik dostaje
własną korekcję, z dokładnością 0,00003 dB względem presetu i 0,0021 dB
względem zapisanej razem z nim konfiguracji Equalizer APO.

| Zestaw | Gdzie | Wynik |
|---|---|---|
| `ctest` | `eq-linux` (GCC) | ✅ 9/9 |
| CurveGen `pytest` | `eq-linux` | ✅ 417 zaliczonych |
| CurveGen `pytest` | host | ✅ 411 zaliczonych, 6 pominiętych (przypadki z gniazdem uniksowym) |
| `GUI.Tests` | host | ✅ 61 zaliczonych, łącznie z testem z prawdziwym CurveGen |
| `ctest` | host (MSVC) | ✅ 8/8 |
| `EqualizerComExportsTests` | host (MSVC) | ✅ 74 sprawdzenia, 0 błędów |
| `gui_build` | `eq-linux` | ✅ |
| L5 w żywym grafie | `eq-linux` | ✅ 18/18 scenariuszy, 0 xrunów |

| Scenariusz | | Wynik |
|---|---|---|
| **L5.4m** `set_filters` osobno dla kanałów | ✅ | PK 1 kHz +6 dB tylko na L, LP 4 kHz tylko na R, LSC 100 Hz +3 dB na obu i R przycięty o −4 dB przez `channel_gains_db`. Maks. \|błąd\| względem własnego modelu każdego kanału: L 0,000001 dB, R 0,00003 dB. `get_state` zgłasza zawężenia jako `[[0], [1], brak]`, a wzmocnienia jako `[0, -4]` |
| **L5.4n** korekcja osobna dla głośników → `eqapo --preset` → `send` | ✅ | Dwa syntetyczne pomieszczenia (L: mod +9 dB przy 70 Hz i 2 dB ciszej; R: dołek −7 dB przy 3 kHz), R podany pierwszy. Po jednym filtrze na głośnik, filtr L na kanale 0, filtr R na kanale 1. Przycięcia `--match-channels` to `[0, −2,37]` dB, a wspólny preamp −6,62 dB. Maks. \|błąd\|: 0,00003 dB względem presetu; względem konfiguracji Equalizer APO (`parse_eqapo`) 0,0021 dB na L i 0,0007 dB na R |
| L5.4a–l | ✅ | Bez zmian względem Przebiegu 9 |

### Nie uruchomiono

- Pętli zwrotnej L2 w `eq-win` z konfiguracją osobną dla kanałów:
  zawężanie `Channel:` w Equalizer APO jest sprawdzone jako tekst
  (`test_eqapo_multichannel.py`) i zamodelowane przez `parse_eqapo`, jeszcze
  nie zmierzone w Equalizer APO.
- Krzywych osobnych dla kanałów w projekcie EQ i w etapie FIR: oba to nadal
  jedna krzywa dla wszystkich kanałów.

---

## Przebieg 11 — 2026-11-29, plik presetu repozytoryjnego APO: testy kompilacji, L4.5 w `eq-win`, L5 w `eq-linux`

**Co się zmieniło:** repozytoryjne APO uruchamia `DSP::EqPipeline` (FIR,
potem `FilterBank`) i czyta preset w wersji 1/2 z
`%ProgramData%\SystemEqualizer\apo_preset.json`: w `LockForProcess()` i
ponownie przy każdej zmianie pliku, póki strumień jest zablokowany, przez
wątek obserwatora, który używa tylko setterów bezpiecznych dla publikacji.
Zły plik albo FIR zaprojektowany dla innej częstotliwości niż strumienia
jest odrzucany w całości. Parserem jest `DSP/PresetFile.{h,cpp}`, bez
nagłówków Windows (`ARCHITECTURE.md` §3; `LIVE_TEST_PLAN.md` L4.5).
**Commity:** od `ff94ef5` do `6f64e11`. **Przebiegi VM:**
`D:\VMs\results\windows-20261129-015950` i
`D:\VMs\results\linux-20261129-024002`.
**Wynik:** wszystko zielone. Korekcja parametryczna osobna dla głośników i
FIR warstwy krzywej o 4096 współczynnikach, każde wkopiowane podczas
odtwarzania, wyszły z `audiodg` w granicy 0,006 dB i 0,014 dB od
konfiguracji Equalizer APO napisanej dla tej samej korekcji.

Pierwszy przebieg `eq-win` (`windows-20261129-011842`) nie zaliczył
przypadku FIR: punkt końcowy maszyny miksuje przy 44,1 kHz, a testowy FIR
był zaprojektowany dla 48 kHz. Zagrała krzywa domyślna, co do 0,000 dB. APO
odrzuciło plik, jak powinno, a silnik zablokował je ponownie dla
następnego strumienia, co zaczyna od krzywej domyślnej. Krok projektuje
teraz FIR dla częstotliwości miksu punktu końcowego i celowo sprawdza
odrzucenie (`wrongrate`).

| Zestaw | Gdzie | Wynik |
|---|---|---|
| `ctest` | `eq-linux` (GCC) | ✅ 10/10, łącznie z `preset_file_tests`, bez ostrzeżeń |
| CurveGen `pytest` | `eq-linux` | ✅ 436 zaliczonych |
| CurveGen `pytest` | host | ✅ 430 zaliczonych, 6 pominiętych (przypadki z gniazdem uniksowym) |
| `ctest` | host (MSVC) | ✅ 9/9 |
| `EqualizerComExportsTests` | host (MSVC) | ✅ 222 sprawdzenia, 0 błędów (10 powtórzeń czystych) |
| `gui_build` | `eq-linux` | ✅ |
| L5 w żywym grafie | `eq-linux` | ✅ 18/18 scenariuszy, 0 xrunów |
| zestaw `inrepo` | `eq-win` | ✅ każdy krok PASS, `csfx` i `sfx_mfx` INFO jak wcześniej |

| Przypadek L4.5 (sfx, 44,1 kHz) | | Maks. \|błąd\| względem konfiguracji Equalizer APO |
|---|---|---|
| default: brak pliku | ✅ | 0,000 dB (`inrepo_default.txt`) |
| perch: parametryczny osobno dla głośników + wzmocnienia kanałów (`eqapo --preset`), wkopiowany podczas odtwarzania | ✅ | L 0,006 dB, R 0,001 dB (`perch.txt`) |
| fir: warstwa krzywej, 4096 współczynników przy 44,1 kHz (`layers --preset`), tak samo | ✅ | 0,014 dB na obu kanałach (`curve.txt`, linia `GraphicEQ`) |
| wrongrate: ta sama krzywa dla 48 kHz, potem restart audio | ✅ | odrzucony; krzywa domyślna, 0,000 dB |
| removed: plik usunięty | ✅ | krzywa domyślna, 0,000 dB |

### Nie uruchomiono

- L4.5 na hoście z DC04U: wymaga najpierw rejestracji repozytoryjnego APO
  (L4), co wymaga twojej zgody, a urządzenie jest odłączone.
- **Apply to Windows APO** w GUI, dodane po tym przebiegu, pokrywają tylko
  `GUI.Tests` (foldery tymczasowe, 67 zaliczonych); nie zapisało jeszcze
  pliku, który zagrałoby prawdziwe APO.
- Interpolacja `GraphicEQ:` samego Equalizer APO jest nadal modelowana
  (`fir.curve_db`), nie zmierzona w Equalizer APO: przypadek `fir`
  porównuje nasze APO z tym modelem.

---

## Przebieg 12 — 2026-11-29, partycjonowany etap FIR i limit 65536 współczynników: testy kompilacji, L5 w `eq-linux`

**Co się zmieniło:** etapem FIR w `EqPipeline` jest
`DSP::PartitionedConvolver` (jednolite partycje, wcześniej `OverlapAdd`),
limit FIR to 65536 współczynników we wszystkich pięciu miejscach, limit
linii IPC 4 MiB, a CurveGen projektuje 16384 współczynniki
(`ARCHITECTURE.md` §2.3, §6.4 krok 1). **Commity:** `73d7279` do
`b3b37d2` (migawka dla VM `75e5399`). **Przebieg VM:**
`D:\VMs\results\linux-20261129-164053`.
**Wynik:** wszystko zielone. Backend PipeWire po raz pierwszy uruchomił nowy
etap FIR w działającym grafie: warstwa krzywej jako FIR o 16384
współczynnikach (L5.4k), wysłana przez `layers --preset` + `send`, zgodna z
projektem do 0,042 dB, a preset 44,1 kHz został jak wcześniej odrzucony przy
48 kHz.

| Zestaw | Gdzie | Wynik |
|---|---|---|
| `ctest` | `eq-linux` (GCC) | ✅ 11/11, w tym `partitioned_convolver_tests` |
| CurveGen `pytest` | `eq-linux` | ✅ 437 zaliczonych |
| CurveGen `pytest` | host | ✅ 431 zaliczonych, 6 pominiętych (przypadki gniazd Unix) |
| `ctest` | host (MSVC) | ✅ 10/10 |
| `EqualizerComExportsTests` | host (MSVC) | ✅ 236 sprawdzeń, 0 błędów (FIR o 20000 współczynnikach z `apo_preset.json` równy splotowi bezpośredniemu do 1e-7) |
| `GUI.Tests` | host | ✅ 67 zaliczonych |
| `gui_build` | `eq-linux` | ✅ |
| L5 działający graf | `eq-linux` | ✅ 18/18 scenariuszy, 0 xrunów |

### Nie uruchomiono

- L4.5 z dłuższym FIR w `eq-win`: etap FIR repozytoryjnego APO też się
  zmienił, a uruchomiły go tylko testy COM.
- `autoeq --mode fir` (§6.4 krok 2, zatwierdzone po tym przebiegu) nie
  spotkało jeszcze działającego silnika ani pomieszczenia: tylko `pytest`
  (446 zaliczonych) i `GUI.Tests` (69 zaliczonych).

---

## Przebieg 13 — 2026-11-29, Equalizer APO w `eq-win`: kroki GraphicEQ (L2.5)

**Co uruchomiono:** zestaw `eqapo` w maszynie wirtualnej `eq-win`, źródła
`2abf763` (drzewo robocze). **Wyniki VM:**
`D:\VMs\results\windows-20261129-214809`.
**Wynik:** 14 z 16 kroków PASS. Pierwszy pomiar na żywo linii `GraphicEQ:` w
Equalizer APO zgadza się z modelem `fir.curve_db` do 0,025 dB. Krok ze stromą
krzywą GraphicEQ jest informacyjny i różni się o 0,78 dB; krok `autoeq_fir`
nie dał wyniku.

| Krok | Wynik |
|---|---|
| setup, inventory, baseline, `eqapo_attach`, reboot, `eqapo_check` | ✅ PASS |
| CurveGen `pytest` w gościu | ✅ 448 zaliczonych, 6 pominiętych |
| L2.1 syntetyczny, L2 parametryczny, per kanał, przeciek, pełna skala | ✅ PASS |
| L2.5 `graphiceq` | ✅ maks. błąd 0,025 dB, RMS 0,008 dB (L i R) |
| L2.5 `graphiceq_steep` (informacyjny) | ℹ️ maks. błąd 0,776 dB, RMS 0,163 dB: przy stromych krzywych GraphicEQ w Equalizer APO nie jest dokładnie interpolacją w log-f, którą modeluje `fir.curve_db` |
| L2.5 `autoeq_fir` (informacyjny) | ⚠️ **brak wyniku**: sterowanie gościem VirtualBox przekroczyło czas (`VERR_TIMEOUT`) po 2445 s; stan gościa nieznany. Skrypt zgłosił INFO, ale nic nie zmierzono |

### Nie uruchomiono

- `autoeq_fir` trzeba powtórzyć; do tego czasu `autoeq --mode fir` nie
  spotkał się z Equalizer APO.

---

## Przebieg 14 — 2026-11-30, na żywo: MAYA44 USB w komorze bezechowej, L1 i L3 z krzywą nałożoną cyfrowo

**Układ:** komora bezechowa, jeden głośnik na wyjściu 1 (L) interfejsu ESI
MAYA44 USB (4 wyjścia, 4 wejścia, 48 kHz), jeden mikrofon pomiarowy na jego
wejściu Line 1, bez pliku kalibracji mikrofonu. Głośność Windows 100 %; każdy
sygnał testowy miał szczyt **-30 dBFS** (amplituda 0,0316), tylko kanał L.
Equalizer APO jest zainstalowany, a jego `config.txt` dołącza `live_test.txt`,
który przez cały czas zawierał `# bypass: nothing applied`: każde „przed” to
sam głośnik. Na komputerze niczego nie zmieniono. **Kod:** gałąź
`claude/maya44-fixes` (`342172d`). **Pliki:**
`Documents\SystemEqualizer\LiveTests\20261130-claude-maya44\` (każdy raport
jako JSON, każda odpowiedź impulsowa jako WAV, konfiguracje).

**Jak usłyszeć korekcję bez jej instalowania:** `livetest.py capture --pre-eq
CONFIG` przepuszcza sygnał testowy, zanim zagra, przez konfigurację Equalizer
APO (Preamp i filtry dwukwadratowe, te same współczynniki co silnik, w
dziedzinie czasu), a potem skaluje go z powrotem do ustawionego szczytu, jeśli
go przekroczył. Sztuczne pomieszczenie z testu 7 nakładane jest tak samo. To
sprawdza matematykę krzywej z prawdziwym głośnikiem i mikrofonem, ale nie sam
Equalizer APO; to robi L2.

### Co ta sesja najpierw naprawiła (znalezione przez pierwsze przebiegi w GUI tego ranka)

1. **4-kanałowy interfejs się nie otwierał** (`Invalid device`, PaErrorCode
   -9996). Wejście Line w MAYA44 otwiera strumień odtwarzania z nagrywaniem
   tylko ze wszystkimi 4 kanałami; narzędzia zawsze prosiły o 1. Stałe 2
   kanały wyjścia też raz zawiodły, a po zmianie konfiguracji głośników w
   Windows zgłaszane 4 przechodziło sprawdzenie ustawień PortAudio i nadal
   się nie otwierało. Teraz narzędzia otwierają (i zamykają, bez
   uruchamiania) strumień z liczbą kanałów wyjścia zgłaszaną przez
   urządzenie, potem 2, a wejście z 1, jego liczbą, potem 2, i używają
   pierwszej pary, która się otworzy; mikrofon to wejście 1 albo
   `--in-channel N`. Menu kanałów w GUI pokazuje to, z czym otwiera się
   wyjście (RL/RR tylko przy 4), i ma wybór *Microphone is on*.
2. **Preamp auto-EQ -56 dB** (wyciszony głośnik): solver ułożył filtry +12 dB
   w naturalnym spadku głośnika na obu końcach. Teraz korekcja zostaje w
   paśmie samego głośnika, a łączne podbicie jest ograniczone
   (`ARCHITECTURE.md` §6).
3. **Sweep wymyślał spadek powyżej 17 kHz**: kończył się dokładnie na 20 kHz
   z wyciszeniem 50 ms, które dekonwolucja podnosi do kwadratu, więc dawał
   -59 dB przy 20 kHz tam, gdzie MLS i szum dawały -2,6 dB. Teraz biegnie do
   0,95 x Nyquista z krótkim wyciszeniem.

### Wyniki

| # | Test | Werdykt | Liczby |
|---|---|---|---|
| 1 | Spis urządzeń | ✅ | wyjście MAYA44: 4 kan., otwiera się z 4; wejście Line: 4 kan.; oba 48 kHz |
| 2 | L1 sprawdzenie poziomu (sweep, L) | ✅ PASS | otwarte 4 wyj. / 4 wej.; szczyt mikrofonu -36,2 dBFS na wejściu 1 (wejścia 2-4: -78 do -81 dBFS); poziom szumu -64,5 dBFS; SNR 20,9 dB |
| 3 | Metody: sweep, MLS, szum różowy | ✅ zgodne | w granicach 0,2 dB od 50 Hz do 20 kHz; przy 20 kHz sweep -2,4, MLS -2,5, szum -2,6 dB (stary sweep: -59 dB). Poniżej 40 Hz się rozchodzą: głośnik prawie tam nie gra (jego zakres to ok. 45 Hz - 37 kHz) |
| 4 | L3.1 przed, 3 nagrania sweep | ❌ FAIL (na granicy) | rozrzut powyżej 100 Hz maks. **0,12 dB** (limit 0,1), średnio 0,08 dB; SNR 19,5-22 dB |
| 5 | Auto-EQ z nagrania 1 + przewidywanie | ℹ️ | 9 filtrów, preamp **-5,37 dB**; RMS powyżej 100 Hz 1,31 dB -> przewidywane 0,48 dB |
| 6 | L3.3 po, krzywa nałożona przez `--pre-eq` | ✅ PASS | RMS 1,31 -> **0,49 dB** (przewidywane 0,48); najgorsze pasmo 0,89 dB; błąd modelu 0,11 dB (limit 1,2). Powtarzalność nagrań „po” 0,103 dB (tuż ponad 0,1: preamp krzywej -5,4 dB kosztuje SNR) |
| 7 | Sztuczne pomieszczenie, przed | ℹ️ | pomieszczenie: +8 dB 63 Hz Q5, -9 dB 110 Hz Q4, +5 dB 180 Hz Q3, -4 dB 400 Hz Q2, +3 dB 1,8 kHz Q1,5, -5 dB 4,5 kHz Q3, półka -4 dB 8 kHz (`08_room.txt`); zmierzone RMS powyżej 100 Hz **3,94 dB**, najgorzej -6,3 dB przy 16 kHz; sygnał przeskalowany o -7,1 dB, by szczyt został na -30 dBFS, stąd SNR 13-16 dB i rozrzut 0,14 dB |
| 8 | Pomieszczenie: L3.2 graficzny (10 pasm) | ✅ PASS | RMS 3,94 -> **1,09 dB** (przewidywane 1,06, limit 1,61); najgorsze pasmo 1,92 dB (limit 3,2); błąd modelu 0,10 dB |
| 9 | Pomieszczenie: auto-EQ (parametryczny) | ❌ FAIL L3.4 | RMS 3,94 -> **1,33 dB** (przewidywane 1,32), gorzej niż graficzny 1,09; błąd modelu 0,52 dB (L3.3 ✅); lepszy od graficznego w każdym paśmie poza 16 kHz (-3,6 dB) |

Pętla zamyka się na prawdziwym sprzęcie w obu przypadkach: każdy pomiar „po”
trafił w przewidywanie (0,49/0,48, 1,09/1,06, 1,33/1,32 dB). Zawodzi szum przy
-30 dBFS (0,1 dB z L3.1 zakłada wejście blisko -6 dBFS) i solver parametryczny
na pomieszczeniu (niżej).

### Ustalenia

- **F23 — auto-EQ zużył filtry na znoszącą się parę w górze pasma.** Na
  sztucznym pomieszczeniu użył wszystkich 10 filtrów, w tym pary +9,5 dB /
  -8,3 dB przy 15,4 / 16,4 kHz, zostawił pasmo 16 kHz na -3,6 dB i przegrał z
  10-pasmowym korektorem graficznym (L3.4). Półkę -4 dB w górze pasma filtr
  półkowy robi jednym filtrem; solver dopasowuje tylko filtry szczytowe.
  Otwarte: pozwolić auto-EQ dopasowywać półki LSC/HSC (silnik ma obie) i
  przyjrzeć się wygaszaniu przy górnej krawędzi pasma.
- **F24 — 0,1 dB powtarzalności z L3.1 jest nieosiągalne przy -30 dBFS z tym
  mikrofonem** (szczyt wejścia -36 dBFS, SNR ok. 20 dB); nagrania powtarzają
  się do 0,12 dB, średnio 0,08 dB. Ustąpić musi poziom albo kryterium; poziom
  celowo trzymano na -30 dBFS.

### Nie uruchomiono

- **L2 (Equalizer APO, cyfrowa pętla zwrotna) na MAYA44** oraz pomiar „po”
  przez sam Equalizer APO: oba zmieniają `config.txt`, co czeka na zgodę
  użytkownika. Wyniki z `--pre-eq` sprawdzają matematykę krzywej, nie
  przetwarzanie w Equalizer APO.
- R, RL, RR: podłączony był jeden głośnik.
- `autoeq --mode fir`: jego konfiguracja ma linie `GraphicEQ:`, których
  `--pre-eq` nie uruchamia.
- Plik kalibracji mikrofonu: nie użyto; wyniki zawierają charakterystykę
  samego mikrofonu.

---

## Przebieg 15 — 2026-12-04, na żywo: eq-daemon na Windows, L7.0-L7.4 (cyfrowo, laptop w salonie)

**Konfiguracja:** własne wyjście Realtek laptopa (głośniki na gnieździe
słuchawkowym, 48 kHz, 16-bitowy miks w trybie współdzielonym, ulepszenia
dźwięku wyłączone przez użytkownika) jest ujściem demona; **CABLE Input**
z VB-CABLE (zainstalowany na ten przebieg, podpisany sterownik) jest jego
źródłem i domyślnym wyjściem Windows, więc wszystko, co gra laptop, idzie
przez demona. `eq-daemon --source "CABLE Input" --sink Realtek
--latency-ms 40`, 48 kHz stereo. Każde sprawdzenie to cyfrowy loopback
wyjścia Realtek (`loopback.py --device "CABLE Input" --record Realtek
--daemon`), sweep przy -26 dBFS; sweepy było słychać w głośnikach, ale
mikrofon nie był używany. Na hoście nic nie zmieniono poza instalacją
VB-CABLE. **Kod:** gałąź `claude/l7-live`. **Pliki:**
`Documents\SystemEqualizer\LiveTests\20261204-125717-L7\` (raport każdego
kroku, odtworzony sweep i nagranie każdego podejścia; w `work\` presety).

### Wyniki

| # | Test | Werdykt | Liczby |
|---|---|---|---|
| 1 | L7.0 urządzenia, start | ✅ ZALICZONE | `--list-devices` wymienia oba; `running` true, 48 kHz, 2 kan., 1920 ramek (40 ms) w buforze; bez niedopełnień i przepełnień w spoczynku |
| 2 | L7.1 przezroczystość (bypass), pierwszy przebieg | ⚠️ AWARIA UKŁADU | każde podejście odrzucone za "~55 przerw cyfrowej ciszy": fałszywy alarm samego sprawdzenia (F25) |
| 3 | L7.1 przezroczystość, po poprawce | ✅ ZALICZONE | L maks. \|błąd\| **0,050 dB**, R 0,037 dB, przesunięcie -0,004 dB; 8 podejść, by znaleźć dwa zgodne w 0,02 dB (F26) |
| 4 | L7.2 krzywa parametryczna per kanał (`perch_preset.json`: 5 filtrów, wzmocnienia kanałów, preamp -5,86 dB), pierwsze przebiegi | ⚠️ / ❌ | w 8 podejściach żadne dwa w 0,02 dB (F26); potem pomiar płaski: demon był wciąż w bypassie po L7.1, a `send` go nie włącza |
| 5 | L7.2, włączony | ✅ ZALICZONE | L maks. \|błąd\| **0,083 dB**, R 0,097 dB, przesunięcia -0,007 / -0,008 dB (limit 0,25 / ±0,05) |
| 6 | L7.3 FIR warstwy krzywej, 16384 współczynniki przy 48 kHz | ✅ ZALICZONE | L maks. \|błąd\| **0,031 dB**, R 0,052 dB, przesunięcie -0,005 dB |
| 7 | L7.3 ten sam FIR zaprojektowany dla 44,1 kHz | ✅ odrzucony | `send`: "designed for 44100 Hz; the daemon runs at 48000 Hz ... Nothing was sent", kod 1; surowe `set_fir` z `sample_rate` 44100: `ok: false`, a `get_state` nadal pokazuje FIR dla 48 kHz |
| 8 | L7.4 dryf: 10 minut szumu różowego (szczyt -40 dBFS) na CABLE Input, EQ włączony z FIR o 16384 współczynnikach, `get_state` co 30 s | ✅ ZALICZONE | **0** niedopełnień i **0** przepełnień w 600 s (liczniki zostały na 1 / 2 sprzed testu), `running` przez cały czas, 1920 ramek (40 ms) w buforze przy każdym odczycie |

Pierwszy prawdziwy dźwięk demona: w bypassie jest przezroczysty, a krzywa
parametryczna per kanał i FIR o 16384 współczynnikach docierają w granicach
0,1 dB od modelu. Od startu demon naliczył 1 niedopełnienie i 2
przepełnienia, żadnego w trakcie podejścia (`--daemon` powtórzyłby je) i
żadnego w dziesięciu minutach L7.4: dwa zegary (VB-CABLE i Realteka)
mieszczą się w 40-milisekundowym buforze.

### Ustalenia

- **F25 — `loopback.take_defects` brał 16-bitową ciszę za zgubione próbki.**
  Sprawdzenie szuka ciągów dokładnych zer między pierwszą a ostatnią próbką
  powyżej 1e-5. Loopback Realteka zapisuje ciszę wokół sweepu jako +-1 LSB
  z 16 bitów (3e-5), dokładnie zero w 92% próbek, więc ciszę przed i po
  liczono jako "sweep", a jej ciągi zer jako przerwy; wewnątrz sweepu było
  tylko 11 ciągów po najwyżej 26 próbek, wszystkie na jego prawie cichych
  końcach. Zakres to teraz wszystko w granicach 40 dB od szczytu podejścia
  (`LOUD_REL_DB`). Naprawione; `test_loopback_takes.py` ma test z podłogą
  LSB, który nie przechodzi na starym kodzie.
- **F26 — dwa podejścia 16-bitowego loopbacku nie zgodzą się w 0,02 dB.**
  Próg zgodności (`AGREE_DB`) ustalono na ścieżce float VM `eq-win`, która
  jest bit w bit. Tu podejścia różniły się o 0,02-0,07 dB (do 0,13 dB pod
  cięciem krzywej -13,7 dB), wyłącznie szumem: średni poziom między 100 Hz a
  10 kHz zgadzał się do 0,0003 dB. Podejście, którego wszystkie próbki leżą
  na siatce 16 bitów, musi teraz zgadzać się do 0,1 dB (`AGREE_16BIT_DB`),
  wciąż 2,5 raza poniżej progu zaliczenia 0,25 dB. Naprawione, z testem.
- `eq-curvegen send` ustawia krzywą, ale demona w bypassie zostawia w
  bypassie, tak jak `set_filters`. L7.2 w `LIVE_TEST_PLAN.md` każe go teraz
  włączyć.

### Nie uruchomiono

- L7.5 (ujście odłączone i podłączone), L7.6 (przebieg w GUI z
  wbudowanym mikrofonem).
- Nic akustycznego: w tym przebiegu mikrofon nie był używany.

---

## Przebieg 16 — 2026-12-10, na żywo: znów rzeczywiste pomieszczenie (rozdział 7 pracy) i L7.5, na iBasso DC04U

**Układ:** iBasso DC04U (przetwornik USB, wyjście „Głośniki (DC04U)”,
48 kHz, pętla zwrotna 32-bit float) zasila głośniki; własny zestaw
mikrofonów laptopa („Zestaw mikrofonów (Realtek(R) Audio)”, kanał 1, bez
kalibracji) w miejscu odsłuchu, jak w przebiegu 1; cel płaski. Silnikiem
jest eq-daemon: `--source "CABLE Input" --sink DC04U --latency-ms 40
--wait-for-devices` (kompilacja z drzewa roboczego, `2965f96`). Każde
podejście gra do CABLE Input, więc „przed” to demon w obejściu, a „po” to
krzywa nałożona przez demona. Equalizer APO jest też na DC04U, ale każda
linia jego `config.txt` jest zakomentowana (L7.1 zmierzył przez niego
0,001 dB). Poziom -20 dBFS szczytu (`--amp 0.1`, poziom przebiegu 1 dla
„przed” i przejścia 1; wzmacniacz podkręcony ręcznie przed serią końcową), MLS (rząd 16, 4 okresy; domyślny od 2026-12-04),
jeśli nie napisano inaczej, 2 s ciszy przed każdym podejściem. **Kod:**
gałąź `claude/l7-recovery` (`2965f96` demon, `ed102e3` dryf). **Pliki:**
`Documents\SystemEqualizer\LiveTests\20261210-L7-ibasso\` (L7.0-L7.5) i
`...\20261210-room4\` (końcowa seria w pomieszczeniu; `20261210-room` do
`-room3` to wcześniejsze, wiersz 6: każde podejście z odtworzonym i
nagranym WAV-em, raporty; w `curves\` konfiguracje, presety i projekty).

### Wyniki

| # | Test | Werdykt | Liczby |
|---|---|---|---|
| 1 | L7.0-L7.3 na DC04U (cyfrowa pętla zwrotna) | ✅ ZALICZONE | obejście, krzywa per kanał i FIR 16384 współczynników, każde w **0,001 dB**; FIR dla 44,1 kHz odrzucony przez `send` i przez demona |
| 2 | L7.5 odłączony przetwornik, pierwsza próba (kompilacja `5d0719e`) | ❌ NIEZALICZONE (F27) | po 682 s: `Render: 0x88890004`, potem `Sink: no output device matches "DC04U"`; pętla dźwięku się skończyła, proces i jego potok działały dalej, `running` false aż do ręcznego restartu |
| 3 | L7.5 po poprawce | ✅ ZALICZONE | uruchomiony bez przetwornika: „waiting for it (checked every 1 s)”; po podłączeniu strumień się otworzył (CABLE Input -> DC04U, 48 kHz, 2 kan., 40 ms), a wysłana w międzyczasie krzywa z FIR nadal działała |
| 4 | Porównanie sweep, MLS, szum różowy, pierwsza próba | ❌ NIEZALICZONE (F28) | względem sweepu powyżej 100 Hz: MLS maks. **22,73 dB** (RMS 11,37), szum 13,34 dB (9,05) |
| 5 | To samo po poprawce | ✅ MLS, ⚠️ szum | MLS maks. **0,35 dB** (RMS 0,19); szum różowy w 0,4 dB od 62 Hz do 4 kHz, ale -2,3 dB przy 8 kHz i -9,2 dB przy 16 kHz (RMS 3,37); dryf -68,6 / -64,0 ppm |
| 6 | Pomieszczenie, trzy serie, które się nie liczą | ❌ | pierwsza (`20261210-room`, wzmacniacz ciszej: szczyt mikrofonu -14 dBFS) była czysta, ale powtórzono ją przy głośniejszym ustawieniu; w dwóch kolejnych podejścia różniły się do 2,7 i 8,5 dB powyżej 100 Hz, a cztery podejścia przesterowały się przy **+17 dBFS**, z ciszą przed nimi na +5 dBFS: powiadomienia Windows (F30) |
| 7 | Powtarzalność, seria końcowa (`20261210-room4`, włączone „Nie przeszkadzać”): 3 podejścia MLS, demon w obejściu | ✅ (0,27 dB przy progu narzędzia 0,1 dB) | rozrzut powyżej 100 Hz maks. **0,27 dB**, średnio **0,10 dB**; szczyt mikrofonu -6,6 dBFS, SNR 20-32 dB; dryf -72,1 / -68,6 / -68,4 ppm; dwa podejścia powtórzone po głośnym zdarzeniu (sprawdzenie z F30) |
| 8 | Cztery tryby auto-EQ i drugie przejście, każde nałożone przez demona i zmierzone (po 2 podejścia) | niżej | dwa podejścia po każdej krzywej zgadzają się w 0,2-0,4 dB powyżej 100 Hz (głośniejsze podejście 2 trybu fir, SNR 9 dB: 1,1 dB przy 125 Hz) |

Każdą krzywą wyznaczono z podejścia 1 z wiersza 7 i oceniono
`livetest.py compare` względem niego. Dwie oceny: **pasma**, jak w
przebiegu 1 i L3: RMS i najgorsze pasmo w pasmach 1/3 oktawy powyżej
100 Hz (8 punktów co oktawę, 125 Hz - 16 kHz), względem 1 kHz; „błąd
modelu” to największe |po - przewidywane| wśród nich. **Gęsta**, dodana w
tym przebiegu: charakterystyka wygładzona do 1/6 oktawy, co 1/6 oktawy od
100 Hz do górnej granicy pasma przenoszenia, którą znajduje auto-EQ (tu
16,1 kHz), względem jej średniego poziomu (dlaczego: zob. ustalenia).

| Krzywa | Filtry | Pasma: RMS po (przewidywane) | Pasma: najgorsze | Błąd modelu | Gęsta: RMS po (przewidywane) | Gęsta: najgorsze |
|---|---|---|---|---|---|---|
| brak (przed) | -- | **4,39 dB** | 10,75 dB przy 62 Hz; 7,55 dB przy 8 kHz powyżej 100 Hz | -- | **4,54 dB** | 10,58 dB |
| graficzna, 10 pasm Q 1 (`eqapo --mode graphic`, rodzaj solvera z przebiegu 1) | 10 | 2,36 dB (2,44) | 4,13 dB | 0,53 dB | 2,75 dB (2,89) | 8,30 dB |
| parametryczna (`autoeq`, domyślna) | 19 | 1,28 dB (1,27) | 2,51 dB | 0,48 dB | 1,81 dB (1,81) | 5,76 dB |
| fir (najwyżej 4 dzwony + FIR 16384 współczynników) | 4 + FIR | 1,80 dB (1,70) | 4,49 dB | 1,86 dB | **0,90 dB** (0,86) | **3,68 dB** |
| inverse (sam FIR) | FIR | 3,20 dB (3,29) | 6,75 dB | 0,63 dB | 2,09 dB (2,19) | 8,55 dB |
| **parametryczna, przejście 1 + przejście 2** | 19 + 17 | **0,84 dB** (0,97) | **1,23 dB** | 0,63 dB | 1,47 dB (1,46) | 4,37 dB |

- Przebieg 1 (to samo pomieszczenie i tor, stary solver 10 pasm, sweep):
  4,19 -> 1,61 -> 0,90 dB, najgorsze pasmo 8,70 -> 3,16 -> 1,78 dB. Według
  tej samej oceny parametryczne auto-EQ tego przebiegu daje 4,39 -> 1,28 ->
  0,84 dB, najgorsze pasmo 2,51 -> 1,23 dB.
- Każda krzywa zmierzyła się tak, jak przewidywano: błąd modelu w pasmach
  to 0,5-0,6 dB poza trybem fir (1,86 dB przy 125 Hz, w dołku głębszym
  niż dozwolone 12 dB podbicia), a gęste pary po/przewidywane zgadzają się w 0,15 dB.
- Oceny nie zgadzają się, która krzywa jest najbardziej płaska. Tryb fir
  mieści się na wykresie w około +-1 dB wokół 0 od 280 Hz do 13 kHz i
  wygrywa w ocenie gęstej, ale jego pasma 125 / 250 Hz wypadają w dołkach
  głębszych niż 12 dB podbicia, a 16 kHz na spadku głośnika (-4,49 dB), więc
  ocena pasmowa daje mu trzecie miejsce. Inverse jest płaski w około
  +-0,5 dB od 300 Hz do 12 kHz tylko poza wycięciami, które zostawia; to
  przy 1 kHz obniża poziom odniesienia, więc pasma 500 Hz i 2-8 kHz wypadają o
  2,3-3,4 dB za wysoko i dostaje w pasmach 3,20 dB. (Poprawione 2026-12-22 z
  krzywych w raportach.) Drugie przejście parametryczne
  (17 filtrów, 12 z Q 4-12) wygrywa w pasmach i jest drugie w ocenie gęstej.
- Przedwzmocnienia krzywych (-2,5 do -12 dB) obniżają poziom przy tych
  samych -20 dBFS, więc podejścia po nich miały SNR 9-25 dB wobec 20-32
  przed.
- Wykresy, po jednym na krzywą, na tych samych osiach: `20261210-room4\plots\`.
- Krzywe jako profile Equalizer APO: `Documents\SystemEqualizer\Profiles\20261210-room4\`.
- Demon naliczył w czasie serii jeszcze 1 niedopełnienie (2 w całej sesji),
  zanim nałożono pierwszą krzywą; 0 przepełnień.

### Ustalenia

- **F27 — urządzenie odłączone po uruchomieniu strumieni na dobre
  zatrzymywało dźwięk demona.** Ponowne otwarcie nie znajdowało urządzenia
  pasującego do `--sink`; `RunStreams` uznawał to za błąd krytyczny,
  `Open()` wracał, a proces działał dalej z odpowiadającym potokiem i bez
  pętli dźwięku: cisza aż do ręcznego restartu. `MatchDevice` odróżnia teraz
  *brak* (nic nie pasuje) od *niejednoznaczności* (nadal krytyczna), a
  `Open()` czeka na brakujące urządzenie, gdy strumienie już działały, albo
  od początku z `--wait-for-devices` (jeden wpis w logu, sprawdzanie co
  1 s). Polecenie autostartu z GUI je przekazuje, bo przetwornik może zostać
  podłączony po zalogowaniu. Test ujawnił też przerwanie przy zamykaniu
  (`Open()` i `Close()` oba czekały na wątek sterujący); teraz należy on do
  `Open()`. Naprawione w `2965f96`, z testami.
- **F28 — MLS i szum były rozmywane przez dryf zegara między przetwornikiem
  a mikrofonem.** Dwa urządzenia, dwa zegary: tu -70 ppm. Korelacja
  kołowa zakłada, że każdy nagrany okres MLS ma dokładnie 65535 próbek;
  krótszy o 4,6 próbki rozmywa IR na tylu próbkach, co działa jak filtr
  dolnoprzepustowy: 16-23 dB za nisko od 4 do 16 kHz i 20,6 dB rozrzutu
  między trzema podejściami. Szum H1 traci tak samo w segmentach Welcha.
  Sweep jedynie przesuwa się w częstotliwości. `excitation.timing`
  dopasowuje prostą do opóźnień 32 okien po 8192 próbki z ważeniem PHAT
  (pierwsze szukane w obrębie jednego okresu MLS, bo okno pasuje do każdego
  okresu), a `excitation.undrift` przepróbkowuje nagranie dokładnie o ten
  stosunek oknowanym sinc (przepróbkowanie FFT zmienia się skokami 1/długość,
  ok. 2 ppm, a 0,35 ppm kosztuje H1 już 1,4 dB przy 15 kHz). `capture.py`
  robi oba kroki dla MLS i szumu i podaje `drift_ppm`. Naprawione w
  `ed102e3`, z testami przy +255 i -180 ppm.
- **F29 — zgubiony bufor w strumieniu pomiarowym.** Jedno podejście wróciło
  w połowie krótsze o 480 próbek (10 ms, jeden bufor); dopasowanie dryfu
  odczytało to jako +1939 ppm, a IR była o 5 dB błędna przy 500 Hz.
  Liczniki demona się nie zmieniły: przerwa była we własnym strumieniu
  narzędzia pomiarowego. Okno odległe o ponad 16 próbek od dopasowanej
  prostej oznacza teraz zepsute podejście (`jump_samples`), a
  `capture.measure_take` odtwarza je ponownie, do 3 razy. Naprawione w
  `ed102e3`, z testem na podstawionym urządzeniu.

- **F30 — powiadomienia Windows trafiały do pomiaru przez mostek.**
  Domyślnym wyjściem Windows jest CABLE Input, źródło demona, więc każdy
  dźwięk powiadomienia mieszał się z sygnałem testowym i grały go głośniki,
  w pełnej skali wobec -20 dBFS testu: cztery podejścia przesterowały się
  przy +17 dBFS (wejście zmiennoprzecinkowe), z ciszą przed nimi na +5 dBFS.
  Wyciszenie dźwięków samego przetwornika nie pomaga; „Nie przeszkadzać”
  pomogło. `capture.measure_take` powtarza teraz także podejście, które się
  przesterowało albo którego cisza jest w 3 dB od sygnału (`RETAKE_SNR_DB`),
  tak jak przy zgubionym buforze; w czystej serii zadziałało cztery razy.
  Naprawione w `615c018`, z testem.
- **Ocena pasmowa źle ocenia krzywe, które zostawiają wąskie wycięcia.**
  Czyta 8 punktów co oktawę względem 1 kHz i obejmuje spadek przy 16 kHz,
  którego żadna krzywa nie rusza, więc wycięcie w jednym z 8 punktów (albo
  przy 1 kHz, co przesuwa wszystkie) waży jedną ósmą oceny. `compare`
  podaje teraz obok niej ocenę gęstą (`data.<etykieta>.dense`); ocena
  pasmowa pozostaje główna. W `615c018`, z testami.

### Nie uruchomiono

- L7.6 (przebieg w GUI z mikrofonem) i prawdziwy test autostartu przy
  logowaniu.
- Szum różowy jest nadal o 2,3 / 9,2 dB za nisko przy 8 / 16 kHz względem
  sweepu (mało energii w tym zakresie i oszacowanie dryfu o 4,6 ppm różne od
  sąsiedniego podejścia MLS). To nie jest metoda domyślna; nie badano dalej.
- Bez kalibracji mikrofonu; sweepu nie powtórzono jako metody pomiaru
  pomieszczenia (porównanie metod, wiersze 4-5, pochodzi z pierwszej serii w
  pomieszczeniu).

---

## Przebieg 17 — 2026-12-14, na żywo: własny głośnik w komorze bezechowej, APO z repozytorium, sprawdzone miernikiem klasy 1 NTi XL2

**Układ:** komora bezechowa, jeden głośnik (Silvercrest SLXL20 A1) na
wyjściu L interfejsu ESI MAYA44 USB (4 kan., 48 kHz), mikrofon pomiarowy 1 m od
głośnika, na jego wejściu Line 1, bez pliku
kalibracji mikrofonu. Silnik: APO z repozytorium (`Equalizer.dll`) na MAYA44.
Drugi przyrząd: NTi Audio XL2 (FW4.21 Type Approved); nagłówki
jego raportów podają mikrofon M2230, kalibrowany przez użytkownika 2025-11-12,
ale model nie jest potwierdzony. Program używał tego samego mikrofonu w tym
samym miejscu, a oba analizowały te same nagrane pobudzenia; według
specyfikacji NTi klasa 1 IEC 61672, filtry tercjowe klasy 1 IEC 61260.
**Pliki:** `Documents\SystemEqualizer\LiveTests\20261214-112240\` (107 kroków)
i raporty miernika (21 zapisów SLM, 8 FFT), poza repozytorium. Porównanie
liczy `thesis/figures/przebieg17.py` -> `przebieg17.json`.

### Wyniki

| # | Test | Werdykt | Liczby |
|---|---|---|---|
| 1 | Przed (MLS, -5 dBFS, krok 08) | ❌ FAIL (na granicy) | rozrzut powyżej 100 Hz 0,15 dB (limit 0,1), średnio 0,06; SNR 43 dB |
| 2 | Po, tryb odwrotny, pierwsze trzy próby (kroki 11-16) | ❌ FAIL | charakterystyka jak bez korekcji, błąd modelu ponad 8 dB: krzywa nie docierała do głośnika. Przyczyny nie ma w dzienniku |
| 3 | Po, odwrotny, cel płaski (kroki 17-18) | ✅ PASS | ocena gęsta RMS 100 Hz-13,5 kHz 3,85 -> **1,74 dB** (przewidywane 1,69); błąd modelu 0,29 dB; rozrzut 0,01 dB |
| 4 | Po, odwrotny, cel Harman (kroki 20-21) | ✅ PASS | błąd modelu 0,28 dB; ocena gęsta względem krzywej Harman 4,24 -> **1,51 dB** (przewidywane 1,46; `thesis/figures/petle.py`) |
| 5 | XL2 wobec programu, bez korekcji (krok 91) | ✅ zgodne | 20 pasm 125 Hz-10 kHz: MLS **0,26 dB** RMS, maks. -0,63 (6,3 kHz); różowy 0,25, maks. +0,57 (8 kHz) |
| 6 | XL2 wobec programu, z korekcją (krok 103, podejście 3) | ✅ zgodne | MLS **0,16 dB** RMS, maks. -0,34 (10 kHz); różowy 0,18, maks. -0,44 (160 Hz) |
| 7 | Odchylenie od płaskiej według XL2 | ℹ️ | 3,36 -> **0,13 dB** RMS (MLS), 3,31 -> 0,18 (różowy); program podaje 3,19 -> 0,10 |
| 8 | Różnica z korekcją - bez według XL2 wobec FIR | ✅ zgodne | 0,20 dB RMS (MLS), 0,21 (różowy), maks. 0,56 przy 6,3 kHz |

**Jak porównano:** obu przyrządom odtwarzano te same sygnały, MLS i szum różowy
(nagrania audio miernika korelują z sygnałami odtwarzanymi przez program we
wszystkich 18 zapisach). Miernik podaje poziomy z ważeniem A w pasmach
tercjowych, program odpowiedź impulsową. Jej widmo mocy jest mnożone przez
widmo pobudzenia i krzywą A i sumowane w tych samych pasmach; każdą parę wyrównuje
jedna stała, więc sprawdzany jest kształt, a nie dB SPL.

### Ograniczenia

- To, czy w danym zapisie miernika korekcja działała, odczytano z jego widma
  (drugi stan pasuje o ponad 2,5 dB RMS gorzej): zapisane przełączenia nie
  tłumaczą wszystkich zapisów, a zegar miernika spieszy się o ok. 1 h.
- Z trzech podejść programu z korekcją (krok 103, szum różowy) jedno nie miało
  sygnału, a jedno było przesterowane; użyto jednego. Zgadza się z iloczynem
  kroku 91 i FIR do 0,32 dB w paśmie.
- Zapisy miernika trwają 3-14 s; trzysekundowy odbiega o 0,39 dB RMS, pozostałe
  o 0,14-0,27.
- Przy 100 Hz i 16 kHz, na zboczach głośnika, XL2 wskazuje o 0,8-1,3 dB mniej.
- Trzech dalszych zapisów (014-016, pasma oktawowe lub inny poziom) nie użyto.
- Mikrofon jest wspólny, więc jego charakterystyka nie jest sprawdzana: jej błąd
  nie ujawniłby się w różnicy.
- Model mikrofonu nie jest potwierdzony. Klasę 1 NTi podaje dla XL2 z
  mikrofonem M2230.

---

## Załącznik — narzędzia przechwytywania

Napisane na potrzeby tego przebiegu i **teraz część repozytorium**, w
[`CurveGen/tools/`](../../CurveGen/tools) — `sweep.py` (generowanie sweepu i
dekonwolucja Fariny) i `capture.py` (odtwarzanie, nagrywanie, zapis IR).
Wymagania, użycie i liczby walidacji offline opisuje
[`curvegen-tools.md`](curvegen-tools.md).

Przez jakiś czas istniały tylko w tym załączniku. Dlatego są teraz
zacommitowane: powyższego wyniku fazy 3 nie da się bez nich odtworzyć, a kopia
źródła wklejona tutaj rozjechałaby się z kopią, która faktycznie działa.
