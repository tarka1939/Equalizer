# Architektura

*[English](../en/ARCHITECTURE.md) · Polski*

Ten dokument opisuje, jak System Equalizer faktycznie działa w środku:
przepływ danych przez każdy moduł, model współbieżności i bezpieczeństwa
czasu rzeczywistego (RT), protokół IPC oraz konfigurację budowania i testów.
Jest przeznaczony dla kogoś, kto nigdy wcześniej nie widział kodu. Polecenia
budowania i listę katalogów zawiera [README.md](README.md). Opracowanie
akademickie i uzasadnienie projektu zawiera raport projektu.

---

## 1. Mapa systemu

Projekt to w rzeczywistości **dwa oddzielne systemy dzielące rdzeń DSP**,
plus narzędzie w Pythonie, które dostarcza im obu presety:

```
                    ┌─────────────────────────┐
                    │   DSP/  (C++ header lib)  │
                    │   Biquad + Equalizer10Band │
                    └───────────┬────────────┬──┘
                                │            │
              ┌─────────────────┘            └─────────────────┐
              ▼                                                 ▼
  ┌───────────────────────────┐                 ┌───────────────────────────┐
  │  Equalizer/  (Windows)     │                 │  daemon/  (cross-platform) │
  │  Windows Audio Processing  │                 │  Unix socket / named pipe  │
  │  Object (APO), COM, WASAPI │                 │  IPC server + PipeWire     │
  │  → Equalizer.dll           │                 │  (Linux) backend           │
  └───────────────────────────┘                 └──────────────┬────────────┘
                                                                  │ JSON-line IPC
                                                                  ▼
                                                    ┌───────────────────────────┐
                                                    │  GUI/  (Avalonia / C#)     │
                                                    │  10-band sliders, presets  │
                                                    └───────────────────────────┘

              ┌───────────────────────────┐
              │  CurveGen/  (Python)       │   measurement → smoothing →
              │  mic recording → preset    │   inversion → JSON preset,
              │  JSON, independent of      │   optionally pushed to the
              │  which host runs the DSP   │   daemon over the same IPC
              └───────────────────────────┘   protocol (`eq-curvegen send`)
```

**Ważne i łatwe do przeoczenia:** ścieżka APO dla Windows i ścieżka demona
to dwie niezależne implementacje „hostowania rdzenia DSP w czasie
rzeczywistym”, a nie jeden system działający na dwóch platformach. Nie
dzielą procesu, stanu ani IPC — każda linkuje `DSP/` bezpośrednio i działa
po swojemu. GUI i polecenie `send` z CurveGen rozmawiają wyłącznie z
**demonem**, przez gniazdo JSON-line. Na Windows nie ma obecnie żadnego
pomostu między GUI/CurveGen a DLL APO — zob.
[§7 Znane problemy](#7-znane-problemy-i-rozbieżności). CurveGen ma też
trzecią, *offline'ową* ścieżkę wyjścia (`eq-curvegen eqapo`), która całkowicie
omija zarówno APO, jak i demona — zob. §6.

Widok krok po kroku tego, co faktycznie się wykonuje i w jakiej kolejności,
dają dwa diagramy w [`docs/diagrams/`](../diagrams):
[`dsp_execution_pipeline.svg`](../diagrams/dsp_execution_pipeline.svg)
(ścieżka audio RT plus boczne ścieżki APO dla Windows/WavEqTest/OverlapAdd,
§2 i §7.1) oraz
[`curvegen_data_flow_pipeline.svg`](../diagrams/curvegen_data_flow_pipeline.svg)
(pomiar → korekcja → preset, §6, łącznie z dwoma rozszerzeniami z gałęzi
funkcjonalnych, które nie są jeszcze scalone do `main`).

---

## 2. Rdzeń DSP (`DSP/`)

To jedyna część kodu, którą oba hosty faktycznie współdzielą. Nie wie nic o
COM, WASAPI, PipeWire ani gniazdach — tylko bufory float na wejściu i bufory
float na wyjściu.

### 2.1 `Biquad` — jeden filtr szczytowy RBJ

Biquad to filtr IIR drugiego rzędu:

```
y[n] = b0·x[n] + b1·x[n-1] + b2·x[n-2] − a1·y[n-1] − a2·y[n-2]
```

`SetPeaking(centerHz, Q, gainDb)` wyprowadza `{b0,b1,b2,a1,a2}` ze
standardowego wzoru RBJ („Audio EQ Cookbook”) na korektor szczytowy:

```
omega = 2π·centerHz / sampleRate
alpha = sin(omega) / (2·Q)
A     = 10^(gainDb / 40)          # pierwiastek z liniowego wzmocnienia mocy

b0 = 1 + alpha·A       a0 = 1 + alpha/A
b1 = −2·cos(omega)     a1 = −2·cos(omega)
b2 = 1 − alpha·A       a2 = 1 − alpha/A

# zapisane współczynniki są znormalizowane tak, że a0 = 1:
c.b0 = b0/a0,  c.b1 = b1/a0,  c.b2 = b2/a0,  c.a1 = a1/a0,  c.a2 = a2/a0
```

Użyteczna, nieoczywista własność, na której polega zestaw testów
(`DSP/tests/test_biquad.cpp`): przy **wzmocnieniu 0 dB** `A = 1`, co czyni
`b1 == a1` i `b2 == a2` dokładnie (oba to odpowiednio `-2cos(omega)/a0` i
`(1∓alpha)/a0`) — więc licznik i mianownik transmitancji są identyczne, a
`H(z) = 1` dokładnie. Pasmo szczytowe 0 dB jest dowodliwie idealnym
przepustem, a nie tylko „blisko jedności”. Na tym opierają się
`Biquad_ZeroDbPeakingIsPassthrough` i
`Equalizer10Band_AllZeroGainsIsPassthrough`.

**Bezpieczeństwo RT.** `Biquad` jest zaprojektowany tak, żeby można go było
przekonfigurować z wątku spoza czasu rzeczywistego, podczas gdy callback
audio czasu rzeczywistego równolegle wywołuje `Process()`:

- Współczynniki są w dwuelementowej tablicy (`m_coeffs[2]`), podwójnie
  buforowane.
- `SetCoefficients()` (nie-RT) zapisuje do *nieaktywnego* slotu, potem
  atomowo przełącza `m_activeIndex` (`memory_order_release`).
- `Process()` (RT) czyta `m_activeIndex` raz na wywołanie
  (`memory_order_acquire`) i używa tej migawki dla całego bufora — bez
  blokad, bez alokacji, bez rozdartych odczytów zestawu współczynników.
- Historia filtra dla każdego kanału (`x1,x2,y1,y2`) jest w `m_states`,
  rozmiarowana raz w `Prepare()`. `Process()` nigdy nie zmienia rozmiaru ani
  nie alokuje.

To ten sam wzorzec podwójnego bufora z atomowym indeksem, użyty piętro wyżej w
`eq::EqState` dla wzmocnień (§4.1) — cały kod opiera się na tej jednej
technice przekazywania RT/nie-RT zamiast na blokadach.

### 2.2 `Equalizer10Band` — 10 kaskadowych `Biquad`ów

*Żaden host już tego nie uruchamia: APO, demon i `WavEqTest` używają
`FilterBank` (§2.4), który projektuje te same dziesięć pasm i różni się od
tej klasy tylko jej zaokrągleniami float (FilterBank liczy w double). Klasa
zostaje jako wzorzec, z którym porównują je testy.*

Stałe 10 pasm (`BandCount = 10`), standardowe środki w stylu ISO
`{31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000}` Hz, jedno wspólne
`Q` dla wszystkich pasm. `Process()` uruchamia pasma jedno po drugim, wyjście
każdego zasila następne (`m_bands[0].Process(input, output, …)`, potem
`m_bands[i].Process(output, output, …)` dla `i = 1..9`), więc działa
poprawnie niezależnie od tego, czy `input == output` (w miejscu), czy nie —
sprawdzone przez `Equalizer10Band_InPlaceMatchesOutOfPlace`.

**Zachowanie, gdy nigdy nie wywołano `Prepare()`** (`m_channels == 0`):
`Process()` degraduje się do prostego kopiowania wejścia na wyjście
(odpowiednik `memcpy`), *bez* żadnego filtrowania, zamiast się wysypać albo
po cichu nic nie robić. Wygląda to na celowy kod obronny — ale zob. §7.1, bo
dokładnie to zachowanie „nieprzygotowana instancja po cichu nic nie robi”
sprawia, że prawdziwy błąd w APO dla Windows jest niewidoczny.

### 2.3 `OverlapAdd` i `PartitionedConvolver` — splot FFT (silniki FIR)

**Stan: `PartitionedConvolver` jest etapem FIR w `EqPipeline` (§2.4)**, a
więc w każdym hoście, który go uruchamia: backendzie PipeWire, APO dla
Windows (§3) i `WavEqTest`. Zastąpił tam `OverlapAdd` 2026-11-29 (dlaczego,
mówi koniec tej sekcji); `OverlapAdd` zostaje, z testami, jako wzorzec, z
którym porównuje się nowy silnik. Dalszy opis dotyczy `OverlapAdd`; silnik
partycjonowany ma ten sam interfejs, opóźnienie, buforowanie i reguły RT.
`OverlapAdd` istnieje (i pierwotnie został napisany) po to, żeby funkcja filtrów
FIR — zmierzone odpowiedzi impulsowe korekcji pomieszczenia, zwrotnice
liniowofazowe itd. — miała gdzie się podłączyć bez projektowania maszynerii
splotu od zera; projekt APO dla Windows już to sugerował (`Equalizer.h` ma od
dawna zakomentowane `#include "kiss_fftr.h"  // if using real FFT`, a
`kiss_fft.c`/`kiss_fftr.c` były już kompilowane w `Equalizer.vcxproj`, ale
nie w tym wieloplatformowym buildzie CMake, dopóki ich tam po raz pierwszy nie
dodano).

`OverlapAdd` implementuje klasyczny blokowy algorytm splotu FFT
(„Overlap-Add”), zbudowany na dołączonym **KissFFT**
(`Equalizer/kissfft-131.2.0/`, BSD-3-Clause; kompilowane są tylko
`kiss_fft.c`/`kiss_fftr.c`, czyli podzbiór FFT rzeczywistego — nie
`kiss_fftnd`/`kfc`, których nic tu nie potrzebuje):

- Wejście przychodzi jako ciągły strumień i jest wewnętrznie grupowane w
  stałe bloki analizy po `blockSize` (B) ramek.
- Każdy blok jest dopełniany zerami do `fftSize` (N), rozmiaru o czynnikach
  pierwszych tylko z `{2,3,5}` i `N ≥ B + M − 1` (M = najdłuższa odpowiedź
  impulsowa, jaką kiedykolwiek dostanie `SetImpulseResponse()`), a potem
  transformowany przez `kiss_fftr`.
- Przetransformowany blok jest mnożony prążek po prążku przez wstępnie
  obliczone widmo filtra i transformowany odwrotnie (`kiss_fftri`). Ponieważ
  `N ≥ B + M − 1`, ten blokowy splot *kołowy* równa się prawdziwemu splotowi
  *liniowemu* tego bloku z filtrem — bez zawijania.
- „Ogony” kolejnych bloków (te `N − B` próbek każdego wyniku odwrotnej FFT,
  które wychodzą poza bieżący blok) są przenoszone dalej i dodawane do
  wyjścia następnego bloku — to „Add” w Overlap-Add — i to składa ciągły
  splot liniowy z niezależnych blokowych splotów kołowych.

**Normalizacja.** Para `kiss_fftr`/`kiss_fftri` z KissFFT *nie* jest
normalizowana osobno — przejście w przód i z powrotem skaluje każdą próbkę
dokładnie przez N (potwierdzone empirycznie przez skompilowanie dołączonych
źródeł z samodzielnym testem przejścia tam i z powrotem, a nie założone na
podstawie dokumentacji). Zamiast płacić dzieleniem na próbkę na ścieżce RT,
`SetImpulseResponse()` (nie-RT) raz przeskalowuje widmo filtra przez `1/N`:
jeśli `X = kiss_fftr(block)` i `H = kiss_fftr(padded taps)`, to użycie
`H' = H/N` daje `kiss_fftri(X · H') == prawdziwe wyjście splotu liniowego`
bezpośrednio, bez dodatkowej arytmetyki w `Process()`.

**Bezpieczeństwo RT** podąża za tym samym wzorcem co `Biquad` (§2.1):
reprezentacja filtra w dziedzinie częstotliwości jest podwójnie buforowana
(`m_filterSpectrum[2]`) za indeksem `std::atomic<uint32_t>`, zapisywanym z
`memory_order_release` przez `SetImpulseResponse()` (nie-RT) i czytanym z
`memory_order_acquire` raz na ukończony blok przez ścieżkę RT. Sam
`Process()` nigdy nie alokuje — wszystkie bufory (bloki, widma, ogony i
bufory pierścieniowe każdego kanału) są rozmiarowane raz w `Prepare()`.
Same wywołania transformat KissFFT też nie alokują dla każdego realistycznego
`fftSize`, jaki produkuje ta klasa: prześledzenie `kf_factor()`/`kf_work()` w
`kiss_fft.c` pokazuje, że dla dowolnego rozmiaru `{2,3,5}`-gładkiego ≥ 2
każdy etap FFT idzie przez radix 2, 3, 4 lub 5 — nigdy przez jedyną
wewnętrzną ścieżkę KissFFT, która może wywołać `alloca()`/`malloc()` na
transformatę (`kf_bfly_generic()`, używaną tylko dla innych radixów). Jedynym
wyjątkiem jest zdegenerowany przypadek `fftSize == 2`
(`blockSize == maxImpulseLength == 1`), bez znaczenia dla każdego
prawdziwego rozmiaru bloku audio. Jest to sprawdzone linia po linii względem
`kiss_fft.c` i potwierdzone krzyżowo przez
`OverlapAdd_FftSizeIsAlwaysTwoThreeFiveSmooth` w zestawie testów niżej — a
nie tylko stwierdzone w komentarzu.

**Opóźnienie.** `GetLatencySamples()` zwraca dokładnie `blockSize − 1`:
splotu bloku nie da się obliczyć, dopóki nie dotrą wszystkie `blockSize`
jego próbek wejściowych, więc pierwsze `blockSize − 1` próbek wyjścia
strumienia to cisza. `Process(frames, ...)` przyjmuje dowolną, niewyrównaną
do bloku i zmienną między wywołaniami liczbę `frames` — wewnętrzne
buforowanie i mały wyjściowy bufor pierścieniowy (pojemność `4× blockSize`;
zajętość jest ograniczona znacznie poniżej tego, zob. komentarz w
`OverlapAdd::Process()`) pochłaniają różnicę między tym, jak wywołujący tnie
audio, a stałym rozmiarem bloku analizy.

`SetImpulseResponse()` stosuje ten sam FIR do każdego kanału (brak jeszcze
obsługi filtrów osobnych dla kanałów — niepotrzebna, dopóki coś faktycznie
nie podepnie tego silnika do łańcucha sygnałowego).

**`PartitionedConvolver`** (`DSP/PartitionedConvolver.{h,cpp}`) to jednolicie
partycjonowany overlap-add z linią opóźniającą w dziedzinie częstotliwości (UPOLA).
`OverlapAdd` wykonuje na blok jedną FFT o co najmniej
`blockSize + maxImpulseLength − 1` punktach, więc limit 65536 współczynników
oznaczałby FFT 65536-punktową dla każdego bloku 256 ramek, niezależnie od
wczytanego filtra. Silnik partycjonowany tnie filtr na `P = ceil(M / B)`
kawałków po `B` współczynników, każdy przekształcany raz (poza RT) na
`N ≥ 2B` punktach. Na blok i kanał wątek audio wykonuje jedną FFT w przód
nowych `B` próbek dopełnionych zerami do `N`, która trafia do pierścienia
ostatnich `P` widm, potem mnoży i sumuje te widma z kawałkami filtra, potem
jedną FFT odwrotną; jej pierwsze `B` próbek plus ogon przeniesiony z
wcześniejszych bloków to wyjście, a pozostałe `N − B` są dodawane do tego
ogona. Przy podmianie filtra przeniesiony ogon pochodzi jeszcze ze starego
filtra, więc pierwszy blok po niej łączy oba (jeden blok, 5,3 ms: płynne
przejście, nie trzask). Mnożone są tylko kawałki, które
filtr faktycznie wypełnia, więc krótki filtr kosztuje tyle, ile potrzebuje,
65536-współczynnikowy ok. 257 zespolonych mnożeń z dodawaniem na próbkę, a
opóźnienie zostaje `B − 1` ramek przy każdej długości. Filtr jest
podwójnie buforowany i publikowany jednym zapisem atomowym, jak w
`OverlapAdd`. `DSP/tests/test_partitioned_convolver.cpp` porównuje go ze
splotem bezpośrednim (długości 1, B−1, B, B+1, 3B+7, 2000 i 20000,
nieregularne porcje, trzy kanały w miejscu) i z `OverlapAdd` na tym samym
filtrze 4096 współczynników (w granicach 1e-5), plus podmiany w locie,
odmowy i `Reset()`. Do 2026-12-04 był to overlap-save; na zalecenie
promotora pracy przeszedł na overlap-add. Oba kosztują tyle samo (jedna FFT w
przód i jedna odwrotna o 2B punktach oraz `P` mnożeń widm z akumulacją na
blok) i różnią się tylko księgowaniem (pamiętać ostatnie `N` próbek wejścia i
odrzucać początek odwrotnej FFT albo dopełniać zerami i przenosić ogon).
Wersja overlap-save została jako **`PartitionedConvolverOls`**, dowód
koncepcji poza torem sygnału: ten sam plik testów działa też na niej
(`partitioned_convolver_ols_tests`), a `MatchesOverlapSave` porównuje obie
(3,3e-7 względnie dla filtra 20000 współczynników).

### 2.4 `FilterBank` i `EqPipeline` — co hosty faktycznie uruchamiają

**`FilterBank`** (`DSP/FilterBank.{h,cpp}`) to silnik IIR: dowolna lista do
`kMaxFilters = 128` biquadów, każdy opisany przez `FilterSpec {type, fc, q,
gainDb, enabled}`, gdzie `type` to jeden z ośmiu biquadów Equalizer APO:
`Peaking`, `LowShelf`, `HighShelf` (według częstotliwości środkowej, z Q),
`LowPass`, `HighPass` (12 dB/okt.), `BandPass` (0 dB przy Fc), `Notch` i
`AllPass`. Wzory są przepisane z `filters/BiQuad.cpp` Equalizer APO (postać
z Q); `curvegen/filters.py::coeffs` to samo w Pythonie. Wzmocnienia używają
tylko filtr szczytowy i półki, tak jak tam. Dzięki niemu własny silnik
projektu stosuje to, co dopasowuje CurveGen: parametryczny auto-EQ (dowolne
Fc i Q), graficzny EQ na 10, 15 lub 31 pasmach ISO i filtry użytkownika,
zsumowane w jedną listę (§6.3). Wszystko, co Equalizer APO zapisuje inaczej
— półka narożna `LS 12dB`, bardziej strome LP / HP, `BW Oct` — CurveGen
zamienia na te osiem, zanim trafi do silnika.

- **Współczynniki i historia filtra są w `double`**, próbki między filtrami
  w `float`. Ze współczynnikami float niski narożnik przy wysokiej
  częstotliwości próbkowania jest mierzalnie zły — górnoprzepustowy 20 Hz
  odbiega o 0,04 dB przy 48 kHz, 0,15 dB przy 96 kHz i 0,7 dB przy 192 kHz —
  bo `cos(w)` leży tak blisko 1 (`LowCornerAtHighRate_IsAccurate`).
  `EveryType_IsEqualizerApoBiquad_AtEveryRate` sprawdza każdy typ próbka po
  próbce względem wzorca napisanego z `BiQuad.cpp`, przy 48, 96 i 192 kHz.

- **Krzywe osobne dla kanałów.** `FilterSpec` ma też `channelMask`
  (domyślnie `kAllChannels`; bit c to kanał c, 0 = lewy, 1 = prawy, dalej
  w kolejności Equalizer APO): to zawężanie `Channel:` z Equalizer APO. Kanał
  spoza maski filtra przechodzi przez niego bez zmian, a jego historia
  zostaje nietknięta. `SetFilters(specs, n, channelGainsDb, gainCount)`
  przyjmuje też do `kMaxChannelGains = 8` wzmocnień na kanał (|g| ≤ 60 dB),
  stosowanych po filtrach: to `Preamp` pod linią `Channel:` w Equalizer APO,
  np. `--match-channels`. Należą do krzywej, więc są publikowane w tej samej
  tablicy co filtry i zastępowane przez następne `SetFilters()` (gdy ich nie
  podano, nie ma żadnych); same 0 dB nic nie kosztują. Etap FIR (§2.3) to
  nadal jeden filtr dla wszystkich kanałów.
- `SetFilters(specs, n)` najpierw sprawdza całą listę (wartości skończone,
  `n ≤ 128`, niepusta maska, wzmocnienia w zakresie) i przy jakimkolwiek
  złym wpisie odrzuca ją w całości, więc
  krzywa nie może zostać zastosowana w połowie. Przy projektowaniu `fc` jest
  przycinane do `[1 Hz, 0,99 · Nyquist]`, a `q` do `≥ 0,001`. Wyłączone
  filtry zostają w specyfikacji, ale nie trafiają do tablicy współczynników,
  więc nic nie kosztują.
- `SetPeakingBands(centres, gains, n, q)` to przypadek 10 pasm. Na tej samej
  krzywej wynik zgadza się z `Equalizer10Band` z dokładnością do zaokrągleń
  float tamtego silnika (1,3e-4 na chirpie w pełnej skali;
  `DSP/tests/test_filter_bank.cpp`, który pokazuje też, że to FilterBank jest
  bliżej dokładnego wzorca; dla APO
  `ApoProcess_OutputMatchesTheTenBandEngineItReplaced`).
- **Bezpieczeństwo RT** to znowu wzorzec z §2.1: dwie tablice
  współczynników, wątek sterujący zapisuje tę, której `Process()` nie czyta,
  i publikuje ją jednym atomowym zapisem indeksu; `Process()` czyta indeks
  raz na wywołanie. `Prepare()` alokuje historię dla każdego kanału
  (`kMaxFilters × channels` stanów) i nie jest RT.
- **Ponowne `Prepare()` przeprojektowuje krzywą dla nowej częstotliwości.**
  Specyfikacje są zachowane, więc po zmianie częstotliwości próbkowania te
  same filtry są na tych samych częstotliwościach. `Equalizer10Band`
  zachowywał współczynniki starej częstotliwości, dlatego backend PipeWire
  musiał po zmianie częstotliwości ponownie wysyłać pasma (`CLAUDE.md`); to
  obejście zniknęło.
- Limit `128` jest powtórzony w `eq::kMaxFilters` (`daemon/eq_state.h`,
  przypięty `static_assert` w `pipewire_backend.cpp`),
  `curvegen.export.MAX_FILTERS`, `maxItems` schematu i `IpcClient.MaxFilters`
  w GUI — zmieniaj je razem.

**`EqPipeline`** (`DSP/EqPipeline.{h,cpp}`) łączy `PartitionedConvolver` (§2.3) i
`FilterBank` i przy każdym wywołaniu decyduje, co uruchomić:

| IIR skonfigurowane | FIR skonfigurowany | `Process()` uruchamia |
|---|---|---|
| tak | nie | tylko IIR |
| nie | tak | tylko FIR |
| tak | tak | FIR, potem IIR |
| nie | nie | zwykłą kopię |

IIR liczy się jako skonfigurowane, gdy jakiś włączony filtr zmienia sygnał
(filtr szczytowy lub półka z niezerowym wzmocnieniem albo dowolny LP / HP /
BP / NO / AP, które wzmocnienia nie mają) lub jakieś wzmocnienie kanału jest
niezerowe, więc płaska krzywa nic nie kosztuje. Do 2026-11-28 liczyło się
tylko niezerowe wzmocnienie, więc lista samych filtrów pasmowych, wycinających
i wszechprzepustowych była pomijana jak przejście bez zmian
(`EqPipeline_GainlessFiltersAndChannelGainsActivateIir`); FIR — gdy
`SetImpulseResponse()` się powiodło i od tego czasu nie wywołano
`ClearImpulseResponse()`, więc nikt nie płaci za opóźnienie blokowe
FIR, jeśli o nie nie prosił. `Prepare()` ustawia FIR jako
nieaktywny i zachowuje krzywą IIR (przeprojektowaną). Używają go backend
PipeWire, APO dla Windows (§3) i `WavEqTest`.

---

## 3. APO dla Windows (`Equalizer/`)

Windows Audio Processing Object: komponent COM (`CLSID_Equalizer`), który
`audiodg.exe` ładuje bezpośrednio do systemowego silnika audio po jego
zarejestrowaniu (`regsvr32`) i podpięciu do `FxProperties` urządzenia
wyjściowego (pełny taniec z rejestrem opisuje `LOCAL_TEST_GUIDE.md` — to ta
część projektu, która pochłonęła najwięcej wysiłku przy debugowaniu; zob.
`REPORT_APO_INSTALL_ATTEMPTS.md`).

Liczą się dwa punkty wejścia COM:

- **`LockForProcess()`** — wywoływany raz, gdy silnik audio blokuje format.
  Odczytuje wynegocjowaną częstotliwość próbkowania i liczbę kanałów z
  `WAVEFORMATEX`, potem przygotowuje swój `DSP::EqPipeline` (§2.4:
  opcjonalny FIR do 65536 współczynników, potem `FilterBank`), daje mu
  domyślną krzywą w kształcie V z `BandEqualizer`, wczytuje na nią plik
  presetu, jeśli jest poprawny (niżej), i uruchamia obserwatora pliku.
- **`APOProcess()`** — wywoływany na wątku czasu rzeczywistego dla każdego
  bufora audio. Stosuje preamp, przepuszcza sygnał przez ten `EqPipeline`,
  a potem twardo obcina do `[-1, 1]`.

APO używało `Equalizer10Band`, dopóki silnik demona nie został poszerzony;
na tej domyślnej krzywej zamiana zmienia wynik tylko o zaokrąglenia float
(poniżej -60 dB, przypięte w `test_com_exports.cpp`), więc wyniki L4 na
prawdziwym sprzęcie nadal go opisują.

**Plik presetu.** APO przyjmuje ten sam preset w wersji 1 albo 2 co demon
(`shared/preset_schema.json`: to, co piszą `eq-curvegen layers --preset`,
`autoeq --preset`, `eqapo --preset` i GUI), z
`%ProgramData%\SystemEqualizerpo_preset.json`. Dociera wszystko, co
niosą `set_filters` / `set_fir` demona: do 128 filtrów ośmiu typów z
maskami kanałów, wzmocnienia kanałów, preamp i FIR. Parsuje go
`DSP/PresetFile.{h,cpp}`, bez nagłówków Windows, więc build CMake testuje
go na każdej platformie (`preset_file_tests`): ścisły JSON, każde
ograniczenie schematu, nieznane klucze pomijane.

- *Kiedy.* `LockForProcess()` czyta plik; bez niego gra krzywa domyślna,
  jak dotąd. Póki strumień jest zablokowany, wątek obserwatora co 250 ms
  sprawdza rozmiar i czas zapisu pliku i wczytuje go ponownie, gdy się
  zmienią, więc nowa krzywa działa bez restartu audio. Usunięcie pliku
  przywraca krzywą domyślną.
- *Co jest odrzucane.* Plik, który się nie parsuje, łamie ograniczenie
  albo niesie FIR zaprojektowany dla innej częstotliwości niż strumienia
  (współczynniki nie niosą częstotliwości), jest odrzucany w całości, a
  grająca krzywa zostaje. Plik złapany w trakcie zapisu jest czytany
  ponownie przy trzech kolejnych sprawdzeniach, zanim zostanie uznany za
  odrzucony. Silnik blokuje APO ponownie za każdym razem, gdy przebudowuje
  graf punktu końcowego, co może się zdarzyć przy każdym nowym strumieniu;
  każda blokada zaczyna od krzywej domyślnej i czyta plik od nowa, więc
  odrzucony plik oznacza krzywą domyślną od następnej blokady. W maszynie
  `eq-win` częstotliwość miksu to 44,1 kHz i FIR dla 48 kHz został
  odrzucony właśnie tak (Run 11). Projektuj FIR dla częstotliwości miksu
  punktu końcowego (`eq-curvegen import --sample-rate` albo `sample_rate`
  projektu).
- *Odgrodzenie (§7.1).* `Prepare()` realokuje to, co czyta `APOProcess()`,
  więc zostaje w `LockForProcess()`, który najpierw zatrzymuje
  obserwatora; zatrzymują go też `UnlockForProcess()` i destruktor.
  Obserwator zmienia krzywą tylko przez `SetFilters` / `SetBandsPeaking` /
  `SetImpulseResponse` / `ClearImpulseResponse` z `EqPipeline` i atomowy
  preamp: każde projektuje do tablicy, której wątek audio nie czyta, i
  publikuje ją jednym atomowym zapisem, tą samą drogą, której używa wątek
  sterujący demona. Sprawdzenia dzieli co najmniej 50 ms, więc dwie
  publikacje nie trafią w jedno wywołanie `APOProcess()` (zastrzeżenie o
  podwójnym buforze z `FilterBank.h`).
  `PresetFile_ReloadsWhileAudioRuns_StayBounded` przepisuje plik 40 razy,
  podczas gdy inny wątek wywołuje `APOProcess()` bez przerwy.
- *Opóźnienie.* `GetLatency()` zgłasza blok etapu FIR (255 ramek, 5,3 ms
  przy 48 kHz), gdy FIR jest wczytany, a w przeciwnym razie 0.
- *Kto może go zapisać.* audiodg (LocalService) tylko go czyta. Domyślne
  ACL ProgramData pozwala każdemu lokalnemu użytkownikowi utworzyć folder
  `SystemEqualizer` i pliki w nim, więc na współdzielonym komputerze
  zwykły użytkownik mógłby ustawić EQ, które słyszą wszyscy: ograniczone
  (wzmocnienia i preamp w +/-30 dB, wyjście obcięte do pełnej skali), ale
  potencjalnie głośne. Tam, gdzie to ważne, utwórz folder jako
  administrator i daj grupie Users tylko odczyt. Plik to dane, nie kod: nic
  z niego nie jest wykonywane, a każda wartość jest sprawdzana.

Matematyka wzmocnienia/EQ/obcinania z `APOProcess()` znajduje się teraz w
`ApoDsp::ProcessBlock()` (`Equalizer/ApoDsp.{h,cpp}`) — wydzielona właśnie
po to, żeby nie zależała od `APO_CONNECTION_PROPERTY`/COM i dała się testować
jednostkowo na każdej platformie (`Equalizer/tests/test_apo_dsp.cpp`, część
głównego buildu CMake). Sam `APOProcess()` jest teraz cienką otoczką, która
rozpakowuje bufory połączeń i ją wywołuje — bez zmiany zachowania. Podobnie
pomocnicze funkcje zapisu rejestru stojące za
`DllRegisterServer`/`DllUnregisterServer` (`ComExports.cpp`) są teraz w
`Equalizer/RegistryUtil.{h,cpp}`, sparametryzowane głównym `HKEY` i ścieżką
klucza, żeby dało się je testować na kluczu roboczym w `HKEY_CURRENT_USER`
zamiast na prawdziwej rejestracji w `HKEY_LOCAL_MACHINE`. Co faktycznie jest
gdzie sprawdzane, opisuje §9.

§7.1 opisuje konkretne, poważne ustalenie dotyczące tego, czy dostarczany kod
w ogóle stosuje skonfigurowaną krzywą EQ, a §7.7 — dlaczego audiodg w ogóle
nie tworzył instancji APO.

**Model obiektowy COM.** Silnik audio tworzy każde APO *zagregowane*
(`CoCreateInstance` z własnym kontrolującym `IUnknown` i `IID_IUnknown`),
więc `Equalizer` nie jest WRL-owym `RuntimeClass` (tych nie da się
agregować). Implementuje `IUnknown` ręcznie: metody `IUnknown` jego
interfejsów delegują do kontrolującego `IUnknown`, a zagnieżdżony,
niedelegujący `InnerUnknown` posiada licznik referencji i odpowiada na
`QueryInterface` dla `IAudioProcessingObject`, `IAudioProcessingObjectRT`,
`IAudioProcessingObjectConfiguration` i `IAudioSystemEffects`. Każdy
`Equalizer` dolicza się do licznika obiektów modułu WRL, który czyta
`DllCanUnloadNow()`; fabryka klas nadal jest `RuntimeClass`.

---

## 4. Demon (`daemon/`)

Wieloplatformowa alternatywa dla APO: samodzielny proces (`eq-daemon`),
który otwiera własny backend audio i wystawia mały protokół sterujący
JSON-line.

### 4.1 `EqState` — przekazywanie RT/nie-RT

```cpp
struct EqState {
    std::array<float, 10> pending_gains;   // written by IPC thread
    std::atomic<bool>     pending_dirty;
    std::atomic<float>    preamp_db;
    std::atomic<bool>     enabled;

    std::array<float, 10> current_gains;   // for get_state reads only
    float sample_rate; uint32_t channels;

    void SetGains(gains)                 { pending_gains = gains; pending_dirty.store(true, release); }
    bool ConsumePending(std::array&out)  { if (!dirty.load(acquire)) return false;
                                            dirty.store(false, release); out = pending_gains; return true; }
};
```

**Kto to konsumuje i dlaczego to już nie jest bez blokad.** Dawniej opisywano
to jako ten sam wzorzec podwójnego bufora z flagą co zamiana współczynników w
`Biquad`, gdzie *callback audio* odpytywał `ConsumePending()` raz na bufor.
Dwie rzeczy były w tym błędne:

1. To nie był podwójny bufor. Jest jedna tablica `pending_gains` (i jedno
   `pending_ir`), więc drugi `SetGains()` mógł ją nadpisać, gdy czytający był
   w połowie kopiowania — wyścig danych, a nie tylko nieaktualny odczyt.
2. Konsumowanie na wątku RT oznaczało, że wątek RT musiał też *zastosować*
   wynik, a zastosowanie to `SetBandsPeaking()` (10× `sin`/`cos`/`pow`) albo
   `SetImpulseResponse()` (alokacja na stercie i pełna FFT). Obie są
   udokumentowane jako nie-RT. Każde polecenie `set_fir` alokowało wewnątrz
   callbacku audio.

Konsumentem jest więc teraz dedykowany **wątek sterujący**, należący do
backendu audio (`PipeWireBackend::ControlLoop`, §4.3). Callback RT czyta tylko
atomowe `enabled` i `preamp_db`. Skoro oba końce przekazania są poza ścieżką
RT, tablice oczekujących wartości chroni zwykły mutex, a wątek sterujący
blokuje się na `EqState::WaitForUpdate()` zamiast odpytywać. Semantyka
„raz, potem false” `ConsumePending*()` się nie zmieniła.

**Prawdziwy szew, o którym warto wiedzieć** (pokryty wprost przez
`EqState_SetGainsMarksDirtyAndStoresPending` w
`daemon/tests/test_eq_state.cpp`): `SetGains()` dotyka wyłącznie
`pending_gains`. `current_gains` — tablica, którą `get_state` zwraca
klientom — jest aktualizowana osobno, przez `IpcServer::ProcessCommand`, *po*
udanym `set_bands` (`m_state->current_gains = gains;` w `ipc_server.cpp`).
Sam `EqState` nie synchronizuje tych dwóch tablic; jeśli kiedykolwiek
wywołasz `SetGains()` z innego miejsca niż obsługa IPC `set_bands`,
`get_state` będzie po cichu zgłaszać nieaktualne wartości.

### 4.2 `IpcServer` — protokół JSON-line

Pełny opis protokołu: [`ipc_protocol.md`](ipc_protocol.md).
Uwagi implementacyjne nieoczywiste z dokumentu protokołu:

- **Transport**: gniazdo domeny Unix w `/tmp/eq-daemon.sock` na
  Linux/macOS, potok nazwany `\\.\pipe\eq-daemon` na Windows (`--ipc` wybiera
  inny; testy zawsze tak robią). Potok używa nakładanego I/O, więc `Stop()`
  przerywa zablokowane `ConnectNamedPipe` / `ReadFile` przez zdarzenie
  stopu; każdy klient dostaje własną instancję potoku i wątek; klienci zdalni
  są odrzucani (`PIPE_REJECT_REMOTE_CLIENTS`), a DACL dopuszcza tylko
  użytkownika demona i SYSTEM; pierwsza instancja powstaje z
  `FILE_FLAG_FIRST_PIPE_INSTANCE`, więc drugi demon nie przechodzi `Start()`,
  zamiast dzielić nazwę. Uchwyt klienta jest zamykany *bez*
  `DisconnectNamedPipe`, które wyrzuciłoby odpowiedzi jeszcze nieprzeczytane
  (`test_ipc_pipe.cpp` wyłapał to na teście linii 4 MiB). Oba transporty
  dzielą linie w jednym miejscu (`DrainLines`: CRLF akceptowane, limit 4 MiB).
- **Parsowanie JSON jest pisane ręcznie**, nie biblioteką: `ipc_server.cpp`
  ma własne `JsonGetString`/`JsonGetFloat`/`JsonGetBool`/`JsonGetGains`,
  które szukają podciągów zamiast naprawdę parsować. Wystarcza to dla
  stałego, małego zestawu poleceń, który obecnie obsługuje, ale to nie jest
  ogólny parser JSON — zniekształcone, ale wiarygodnie wyglądające wejście
  może go zmylić w sposób, w jaki prawdziwy parser by się nie dał (np. nie
  zna zagnieżdżonych obiektów ani escapowania w łańcuchach).
- **Wątki**: `AcceptLoop()` działa na własnym wątku, odpytując gniazdo
  nasłuchujące co 200 ms (żeby `Stop()` mógł go odblokować); każdy przyjęty
  klient jest obsługiwany na własnym **odłączonym** wątku (`HandleClient`),
  który w pętli czyta polecenia rozdzielone znakami nowej linii, dopóki klient
  się nie rozłączy.
- **`load_preset` to zaślepka.** Sprawdza, czy podano `path`, a potem
  bezwarunkowo zwraca `{"ok":false,"error":"load_preset not yet
  implemented"}` — wczytanie pliku i zastosowanie go to TODO w źródle.
  Pokryte wprost przez `IpcServer_LoadPresetIsNotYetImplemented`, więc ta
  regresja będzie głośna (jako porażka testu, co jest dobrą wiadomością),
  jeśli ktoś to zaimplementuje bez aktualizacji testu.

Sprawdzone od początku do końca w `daemon/tests/test_ipc_server.cpp` przez
faktyczne podłączenie klienta przez prawdziwe gniazdo Unix (a nie przez
bezpośrednie wywołanie `ProcessCommand`, choć to byłoby prostsze) — to
sprawdza prawdziwy kod akceptowania/wątków/gniazd, a nie tylko logikę JSON.

### 4.3 Backendy audio (`audio_backend.h` + `.cpp` dla platformy)

`AudioBackend` to maleńki abstrakcyjny interfejs (`Open()`, `Close()`,
`Name()`); `CreateAudioBackend()` to fabryka zaimplementowana raz dla każdej
platformy, wybierana w czasie kompilacji przez `BACKEND_PIPEWIRE` /
`BACKEND_WASAPI` / `BACKEND_COREAUDIO` (ustawiane przez
`daemon/CMakeLists.txt` na podstawie `PLATFORM_LINUX` / `PLATFORM_WINDOWS` /
`PLATFORM_MAC`).

- **PipeWire (Linux) — zbudowany i uruchomiony na PipeWire 1.0.5.**
  `pipewire_backend.cpp` rejestruje węzeł *filtra* PipeWire z 2 portami
  wejściowymi i 2 wyjściowymi, przeplata planarne bufory, które daje mu
  PipeWire, przepuszcza je przez `EqPipeline` (FIR, potem IIR), stosuje
  preamp i obcinanie `[-1,1]` składające NaN, i rozplata z powrotem na
  wyjście.

  Wątki są podzielone na trzy: callback RT (`OnProcess`) robi audio i nic
  więcej; **wątek sterujący** (`ControlLoop`) posiada każde wywołanie DSP
  spoza RT — `Prepare`, `SetBandsPeaking`, `SetImpulseResponse` — i to on
  konsumuje oczekujące wzmocnienia i IR z `EqState`. Częstotliwość
  próbkowania pochodzi z zegara grafu (`position->clock.rate`), który
  `OnProcess` sprawdza w każdym cyklu i publikuje dwoma zapisami atomowymi,
  gdy się zmieni; wątek sterujący wtedy ponownie wywołuje `Prepare()` *i
  przeprojektowuje pasma* (Prepare zachowuje współczynniki starej
  częstotliwości), więc cała rekonfiguracja dzieje się na jednym wątku. Nie
  `OnParamChanged`: porty DSP filtra negocjują format bez częstotliwości,
  więc przez długi czas demon pozostawał zaprojektowany dla 48 kHz, przy
  jakiejkolwiek częstotliwości działał graf — 0,9 dB błędu na grafie
  44,1 kHz, wychwycone przez test na żywo. Ponieważ `Prepare()` realokuje
  bufory, które czyta `Process()`, działa on za uzgodnieniem
  `BeginReconfigure()` / `EndReconfigure()` (para flag seq_cst w stylu
  Dekkera), podczas którego wątek RT przechodzi na przepust. Nic innego nie
  potrzebuje tego uzgodnienia: pozostałe settery publikują przez istniejące
  atomowe zamiany slotów.

  **Historia.** Przez długi czas żadna maszyna deweloperska nie miała
  `libpipewire-0.3-dev`, więc ten plik był tylko przeglądany względem API (co
  poprawiło obie sygnatury callbacków i pomylenie
  `pw_filter_get_dsp_buffer()` / `pw_filter_dequeue_buffer()`). Jego pierwsza
  prawdziwa kompilacja, w VM `eq-linux` (`vm.md`), i tak nie przeszła na
  trzech kolejnych rzeczach, które przeoczyła lektura: deklaracji
  zapowiadającej `struct spa_pod` wewnątrz `namespace eq`, inicjalizatorach
  desygnowanych w złej kolejności i różnicy w const w
  `spa_format_audio_raw_build()` z PipeWire 1.0. Jego pierwsze
  *uruchomienie* znalazło potem opisany wyżej defekt częstotliwości i
  sporadyczny SIGSEGV przy zamykaniu: `Close()` (wątek główny) wywołuje
  `pw_main_loop_quit()`, które wykonuje kod wtyczki pętli SPA na wątku
  wywołującego, podczas gdy wątek pętli mógł już sprzątać i wywoływać
  `pw_deinit()` — wyładowując tę wtyczkę. `Close()` i jedyna ścieżka
  sprzątania (`TearDown()`) trzymają teraz `m_lifecycleMutex`; zrzut pamięci
  to potwierdził, a wszystkie 13 uruchomień demona od poprawki zakończyło się
  czysto, tam gdzie wcześniej mniej więcej połowa się wysypywała.
  `LIVE_TEST_PLAN.md` L5 jest teraz testem regresji: bypass jest bit w bit, a
  efekt każdego polecenia IPC mierzy się w granicach 0,05 dB od modelu
  CurveGen w działającym grafie PipeWire.
- **WASAPI (Windows) — most między dwoma urządzeniami** (`wasapi_backend.cpp`).
  Windows nie ma „węzła filtra”, który proces trybu użytkownika mógłby
  wstawić w strumień innej aplikacji (do tego służy APO), więc demon
  przechwytuje jeden endpoint i odtwarza na drugi:
  - **Źródło**: *loopback* wyjścia (`--source NAZWA`) albo wejście
    (`--source-input`). Aplikacje grają na źródło; samo powinno być ciche —
    wirtualny kabel — inaczej słychać je także nieprzetworzone. `--source`
    równe `--sink` w trybie loopback jest odrzucane (sprzężenie).
  - **Ujście**: inne wyjście (`--sink NAZWA`), przetwornik, którego się słucha.
  - **Format**: tryb współdzielony, float32 przy częstotliwości miksu i
    liczbie kanałów źródła; `EqPipeline::Prepare()` przy tej częstotliwości.
    Strumień odtwarzania jest otwierany z `AUTOCONVERTPCM |
    SRC_DEFAULT_QUALITY`, więc ujście o innej częstotliwości lub liczbie
    kanałów konwertuje Windows.
  - **Wątki**: zdarzenie endpointu odtwarzania napędza jeden wątek
    strumienia (MMCSS „Pro Audio”), który czyta pakiety przechwytywania do
    `DriftBuffer`, a potem wyjmuje z niego okres odtwarzania przez
    `EqPipeline::Process()`. Settery spoza RT (`SetFilters`,
    `SetBandsPeaking`, `SetImpulseResponse`) działają na wątku sterującym
    budzonym przez `EqState::NotifyUpdate()`, jak na PipeWire. `m_dspMutex`
    szereguje je względem `Prepare()`, które działa tylko między
    strumieniami, nigdy przy otwartym.
  - **Dryf zegarów**: przechwytywanie i odtwarzanie mają dwa zegary.
    `DriftBuffer` (`drift_buffer.h`) trzyma docelowe wypełnienie
    (`--latency-ms`, domyślnie 40): powyżej celu + zapasu wraca do celu
    (overrun); pusty, odtwarza ciszę i napełnia się od nowa (underrun).
    Loopback WASAPI nie wysyła pakietów, gdy nic nie gra, więc wyczerpanie
    liczy się jako underrun tylko wtedy, gdy dane wrócą w ciągu kilku odczytów;
    inaczej źródło jest bezczynne. `get_state` podaje `running`,
    `underruns`, `overruns`, `latency_frames`.
  - **Awarie**: strumień, który zawiedzie (urządzenie odłączone, zmiana
    formatu), jest zamykany i otwierany ponownie po 1 s; FIR jest odtwarzany
    tylko, gdy nowy strumień działa z częstotliwością, dla której go
    zaprojektowano (`EqState::FirRateConflicts`, ta sama ewidencja co w
    PipeWire). Na urządzenie, którego przy ponownym otwarciu *brak*
    (odłączone), demon czeka, sprawdzając co 1 s, jeśli strumienie już
    działały, a z `--wait-for-devices` od początku (polecenie autostartu z
    GUI je przekazuje); krytyczna jest tylko *niejednoznaczna* nazwa. Do F27
    (`TEST_RESULTS.md`, przebieg 16) brakujące ujście kończyło pętlę dźwięku
    na dobre, a proces i jego potok działały dalej.
  - `eq-daemon --list-devices` wypisuje obie listy; nazwa pasuje najpierw
    dokładnie, potem jako jednoznaczny fragment (niejednoznaczny to błąd).
  - **Start** (2026-12-04): `--preset PLIK` instaluje preset w wersji 1
    lub 2 (`DSP::ParsePreset`, parser APO) przez te same
    `IpcServer::InstallFilters` / `InstallPreamp` / `InstallFir`, których
    używają polecenia `set_*`, zanim połączy się jakikolwiek klient;
    częstotliwość projektowa FIR idzie razem z nim, więc backend go
    odrzuca, jeśli strumień działa z inną. Plik, którego nie da się
    odczytać ani sparsować, trafia do logu, a demon startuje płasko, a nie
    wcale: gdy domyślne wyjście Windows jest skierowane do niego, demon,
    który odmówiłby startu, oznaczałby ciszę. `--log PLIK` dopisuje stdout
    i stderr do pliku, bez buforowania; `--detach` zwalnia konsolę
    (Windows). **Start eq-daemon at sign-in** w GUI zapisuje ten wiersz
    poleceń w kluczu Run użytkownika, z ostatnią krzywą, którą zastosowało
    (`daemon_preset.json`, obok jego ustawień), i z `--wait-for-devices`
    (przetwornik USB może zostać podłączony po zalogowaniu).
- **CoreAudio (macOS) — w ogóle go nie ma**: nie istnieje ani
  `coreaudio_backend.cpp`, ani `.h`. Gałąź CMake, która się do nich odwoływała
  (i gałąź zapasowa odwołująca się do równie nieobecnego
  `stub_backend.cpp`), teraz pomija cel `eq-daemon` z komunikatem
  wyjaśniającym, zamiast zawodzić w czasie konfiguracji. Testy jednostkowe
  DSP i IPC nadal się na tych platformach budują i działają.

`eq-daemon` działa więc na Linuksie (PipeWire, zmierzony w działającym
grafie, L5) i na Windows (WASAPI; zmierzony na prawdziwym dźwięku:
L7.0-L7.5, `TEST_RESULTS.md`, przebiegi 15 i 16). macOS nie ma backendu.

---

## 5. GUI (`GUI/`)

Avalonia 11 / .NET 8, MVVM przez ReactiveUI. Rozmawia z demonem tym samym
protokołem IPC co polecenie `send` z CurveGen — to cienki klient, sam nie
linkuje `DSP/`.

- **`IpcClient`** (`Services/IpcClient.cs`): łączy `UnixDomainSocketEndPoint`
  z `/tmp/eq-daemon.sock`, a na Windows `NamedPipeClientStream` z
  `eq-daemon` (limit 2 s). `DaemonHost` uruchamia i zatrzymuje proces
  `eq-daemon` dla silnika demona w karcie Measure & Test; `DaemonApply`
  wysyła preset w wersji 2 (preamp, filtry, FIR z jego częstotliwością) i
  odczytuje z powrotem `get_state`, dla tej karty i dla karty EQ.
- **`MainViewModel`**: trzyma 10 `BandViewModel` (każdy ograniczony do
  ±12 dB) plus preamp (±20 dB) i przełącznik włączenia. Zmiany wzmocnień pasm
  są scalane, **dławione do 120 ms** i wysyłane jako jedno wywołanie
  `set_bands` — więc przeciąganie suwaka nie zalewa demona poleceniem na każdy
  piksel ruchu. Zmiany preampu i włączenia są dławione i wysyłane niezależnie.
- **Wejście/wyjście presetów** to bezpośredni odczyt/zapis pliku JSON przez
  `System.Text.Json` względem `GUI/Models/EqPreset.cs` — nie przechodzi przez
  logikę schematu Pythona z `CurveGen/curvegen/export.py`, ale obie mają być
  zgodne z tym samym
  [`shared/preset_schema.json`](../../shared/preset_schema.json). Nic poza
  ręczną konwencją nie wymusza, żeby te dwa niezależne (de)serializatory
  pozostały zgodne.
- **Przycisk „Room Correction”** (`RunCurveGenAsync`) uruchamia CLI
  `eq-curvegen` jako podproces (`measure --input <wav> --output <tmp>
  --harman`), a potem wczytuje wynikowy preset JSON. To jedyne połączenie
  między GUI a CurveGen — nie ma współpracy z Pythonem w procesie, tylko
  wywołanie CLI i wspólny plik JSON.

---

## 6. CurveGen (`CurveGen/`)

Python 3, potok pomiaru i generowania krzywych korekcji pomieszczenia. Pięć
modułów, każdy dający się testować niezależnie i teraz niezależnie
przetestowany:

```
measurement.py          flatten.py               parametric.py         export.py         eqapo_export.py       cli.py
──────────────          ──────────               ─────────────         ─────────         ───────────────       ──────
load_wav /              compute_correction:      compute_parametric_   write_preset /    write_eqapo_config /  measure / eqapo /
load_impulse_response     target curve             correction:         read_preset /     render_eqapo_config   visualize / plot /
  → (freqs, mag_db, sr)     (invert, ref 1 kHz,    greedy seed +       preset_to_gains                         send
smooth_octave               optional Harman)       joint refine of
                          solve_cascade_gains      (Fc, Q, gain)                         ↑ only these two can
                            (bounded LSQ over    solve_parametric_                         express per-filter Q
                             the whole cascade)    filters                                 and N != 10 filters

                        GRAPHIC: fixed grid,     PARAMETRIC: solver
                        gains only               picks Fc and Q too
```

- **`measurement.py`**: `load_wav` używa metody Welcha
  (`scipy.signal.welch`, `nperseg=4096`) do oszacowania PSD z surowego
  nagrania — jednokanałowo, więc własne widmo pobudzenia zostaje w wyniku
  (szum różowy wygląda jak pomieszczenie o −3 dB/oktawę); zachowane tylko dla
  starych nagrań. `load_impulse_response` robi zamiast tego okienkowaną FFT
  odpowiedzi impulsowej, czyli tego, co daje każda obecna metoda pomiaru (jej
  ciało to `spectrum_of_ir`, wspólne z IR trzymanymi w pamięci).

- **Metody pomiaru** — trzy sposoby uzyskania tej odpowiedzi impulsowej,
  wybierane dla każdego pomiaru i porównywalne obok siebie:
  - *Sweep logarytmiczny* (`tools/sweep.py`, Farina): zniekształcenia
    lądują przed IR i są odcinane. Był domyślny do 2026-12-04; `capture.py`
    i `loopback.py` nadal go używają.
  - *MLS* (`excitation.make_mls` / `mls_ir`): kołowa korelacja wzajemna
    uśrednionych okresów ustalonych (pierwszy okres odrzucany) z ciągiem
    +/-1, dokładna przez `h = (c + sum(c)) / (L+1)`. Zniekształcenia i dryf
    zegara DAC/ADC rozmazują się wzdłuż całej IR, zamiast się oddzielić;
    współczynnik szczytu 1, więc `pick_level` steruje nim 3 dB niżej. Dryf
    jest mierzony z podejścia i usuwany przed analizą, dla MLS i szumu
    (`excitation.timing` / `undrift`, F28 w `TEST_RESULTS.md`, przebieg 16:
    -70 ppm między przetwornikiem USB a mikrofonem laptopa kosztowało MLS
    16-23 dB powyżej 4 kHz); podejście, którego nagranie przeskakuje
    (zgubiony bufor), jest odtwarzane ponownie (F29).
    Domyślny w `livetest.py capture` i w GUI od 2026-12-04, zgodnie z
    preferencją promotora.
  - *Dwukanałowy szum, H1* (`excitation.make_noise` / `h1_ir`): różowy lub
    biały; `H1 = Gxy / Gxx` z uśrednionych metodą Welcha widm wzajemnych i
    własnych względem dokładnie odtworzonego sygnału, więc barwa szumu się
    znosi; zwraca też koherencję kwadratową modułu. Opóźnienie całkowite jest
    najpierw usuwane, z dokładnością do `H1_MARGIN` próbek — opóźnienie
    pozostawione wewnątrz segmentu Welcha zaniża H1 i koherencję
    (~(1 - d/nperseg)^2).
  - `excitation.compare_responses` kładzie dowolny ich zestaw na jednej
    siatce logarytmicznej, odniesiony do 1 kHz, z różnicą każdego od sweepu.

  Oba loadery najpierw normalizują całkowitoliczbowe PCM do float32
  (`_norm_audio`: int16/32 dzielone przez pełną skalę, uint8 przesuwane i
  skalowane, bo 8-bitowe PCM w WAV jest bez znaku). `smooth_octave` stosuje
  uśrednianie ułamkowooktawowe w przestrzeni logarytmu częstotliwości, pasmo
  po paśmie, z twardym pominięciem dla `f ≤ 0` (prążek DC), żeby uniknąć
  `log10(0)`.

- **`flatten.py`**: `compute_correction` buduje *krzywą docelową*, a potem
  **rozwiązuje** wzmocnienia pasm, które ją dają.

  Cel to `target(f) = level(1kHz) − level(f) + blend·harman(f)`
  (`_target_curve`), a z własną krzywą docelową (house curve) `T` zamiast
  płaskiej (`curvegen/target.py`, `--target PLIK`, tekstowy format `Hz dB` z
  REW) `level(1kHz) − level(f) + T(f) − T(1kHz)`. `T` jest interpolowana
  liniowo w skali logarytmicznej częstotliwości i poza zakresem pliku
  trzymana na wartościach końcowych; jej poziom nie ma znaczenia. Krzywa
  docelowa i mieszanie z Harman wykluczają się (podanie obu to błąd).
  Projekty EQ zapisują punkty krzywej w `auto.settings.target`, a
  `livetest predict/compare --target` oceniają odchylenie od niej zamiast od
  płaskiej. Odniesienie do 1 kHz istnieje, bo wyjście
  `measurement.py` jest w *dowolnej, nieskalibrowanej* skali (jednostki PSD
  Welcha albo surowy moduł FFT — nie dBFS ani SPL), więc bez przyjęcia
  konwencji nie ma sensownego bezwzględnego „0 dB”. 1 kHz to standardowy
  punkt odniesienia w inżynierii audio.

  **Prawdziwy defekt leżący dokładnie przy 1 kHz jest dla tego algorytmu z
  konstrukcji niewidoczny** — wszystko jest mierzone *względem* tego punktu,
  więc dostarczona odpowiedź jest tam zawsze ~0 dB, niezależnie od tego, co
  się faktycznie dzieje. To nie tyle błąd, co nieodłączne ograniczenie
  zakotwiczenia w jednej częstotliwości odniesienia bez niezależnej
  kalibracji; jest pokryte wprost przez
  `test_boost_at_reference_frequency_is_self_cancelling` w
  `tests/test_flatten.py`, właśnie po to, żeby to zachowanie pozostało
  widoczne i zamierzone, zamiast być później odkrywane jako niespodzianka.

  **Solver wzmocnień (`solve_cascade_gains`).**

  Oczywista implementacja — i to, co ten moduł robił do niedawna — to
  `gain[i] = target(band_hz[i])`: odczytaj cel w środku każdego pasma i
  poproś dokładnie o to. **To jest poprawne tylko wtedy, gdy pasma są
  niezależne, a nie są.** To kaskada szczytowych biquadów, a przy domyślnym
  Q równym 1,0 każdy ma szerokość około oktawy, podczas gdy środki leżą co
  oktawę, więc korekcja każdego pasma przecieka do sąsiadów.

  Zmierzone na prawdziwym sprzęcie (`TEST_RESULTS.md` i [issue #3]):
  korekcja −6,85 dB przy 62 Hz ściągnęła 125 Hz o dodatkowe ~2–3 dB w dół,
  więc pasmo, które *przed* korekcją mierzyło +1,40 dB, wyszło *po* niej na
  −3,16 dB. Iterowanie przenosiło błąd, zamiast go usuwać.

  `solve_cascade_gains` rozwiązuje zamiast tego cały wektor naraz,

  ```
  minimise ‖A·g − target‖²  +  damping·‖g‖²     subject to |g[j]| ≤ max_gain_db
  ```

  na siatce o logarytmicznym rozstawie, gdzie `A[i][j]` to wkład w dB przy
  częstotliwości siatki `i` pasma `j` przy jednostkowym wzmocnieniu.
  Kaskadowe biquady mnożą się w liniowym module, a więc **dodają się w dB**
  (`response.evaluate_eq_response_db`, §2.2), i to czyni problem liniowym
  względem `g`, pozwalając `scipy.optimize.lsq_linear` bezpośrednio obsłużyć
  ograniczenia.

  Liniowość nie jest całkiem dokładna — kształt *zboczy* filtra szczytowego
  zależy lekko od jego własnego wzmocnienia, więc `A` jest pochodną przy
  jednostkowym wzmocnieniu, a nie bazą niezależną od wzmocnienia — dlatego
  rozwiązanie iteruje w stylu Gaussa-Newtona względem prawdziwej odpowiedzi
  kaskady. Zbiega do 4. iteracji, a zbieżna odpowiedź jest lepsza niż
  dokładne rozwiązanie bez ograniczeń jednorazowego układu liniowego
  (0,564 wobec 0,612 dB RMS na prawdziwym pomiarze), co pokazuje, że
  doprecyzowanie koryguje prawdziwą nieliniowość, a nie poleruje błędy
  zaokrągleń.

  **Konsekwencja warta przyswojenia: wzmocnień pasm nie da się już
  interpretować pojedynczo.** Wzmocnienie −1 dB w paśmie, którego zmierzona
  odpowiedź jest płaska, to nie błąd; to udział tego pasma w krzywej, która
  ma sens tylko jako całość. Oceniaj solver po *dostarczonej* odpowiedzi,
  nigdy przez porównanie jednego wzmocnienia z jedną zmierzoną wartością.

  `solver="pointwise"` nadal wybiera dawne odwracanie pasmo po paśmie.
  Istnieje po to, żeby defekt dał się odtworzyć w testach, a nie jako
  wspierany tryb.

  Obliczanie automatycznego preampu (`response.cascade_peak_db`) już
  wcześniej uwzględniało kaskadę; to wyrównało z nim solver wzmocnień.

  **Naturalny spadek charakterystyki głośnika zostaje nietknięty, a żaden
  punkt nie żąda większego podbicia niż `--max-gain`.** `flatten._target_curve`,
  przez który przechodzi każdy solver i reszta FIR, wygasza żądaną korekcję
  do 0 poza `flatten.passband`: idąc od pasma środkowego (200 Hz - 2 kHz,
  jego mediana jest odniesieniem) na zewnątrz, pierwszym punktem, w którym
  poziom w 1/3 oktawy spada o `ROLLOFF_DB` (10 dB) poniżej niej, z
  wygaszeniem o szerokości 1/3 oktawy *wewnątrz* każdej krawędzi, by nie
  podbijać też samego zbocza. To, co dalej znów rośnie, nie jest głośnikiem:
  wcześniej była to najniższa i najwyższa częstotliwość w granicach 10 dB
  gdziekolwiek, i w pomiarze MLS z 2026-11-30 szum na poziomie -7,5 dB przy
  25 Hz przesunął krawędź głośnika grającego od 45 Hz do 3 Hz, więc auto-EQ
  podbijał zbocze o 12 dB. Dołek wewnątrz pasma środkowego nigdy jej nie
  kończy. Następnie ogranicza
  podbicie celu do `max_gain_db`, bo nakładające się filtry się sumują, a
  preamp płaci za tę sumę. Powód: pierwszy test na żywo z MAYA44 USB
  (2026-11-30). Głośnik zmierzono na -33 dB przy 20 Hz i -60 dB przy 20 kHz,
  solver parametryczny ustawił cztery filtry +12 dB na 20-32 Hz i sześć na
  19-20 kHz, a automatyczny preamp wyszedł -56 dB, czyli wyciszony głośnik.
  Dla tego pomiaru pasmo to 46 Hz - 17 kHz, a preamp -5,3 dB.
  `eqapo --rolloff-db 0` znów koryguje cały zakres; `tests/test_rolloff.py`
  odtwarza ten głośnik.

  **To, czego pomiar nie usłyszał ponad tłem pomieszczenia, też jest martwą
  strefą.** Reguła poziomu nie odróżni dołka głośnika od szumu zmierzonego
  zamiast głośnika. Dlatego `capture.measure_take` przed każdym pomiarem
  nagrywa `SILENCE_S` (2 s, `livetest capture --silence`) ciszy i zapisuje
  obok IR plik `<nazwa>.snr.json` (`measurement.noise_spectra` /
  `write_snr`): widmo tej ciszy i nagrania podczas sygnału testowego, oba
  wygładzone do 1/6 oktawy. `measurement.snr_range` idzie od pasma
  środkowego na zewnątrz, tak jak `passband`, do miejsca, gdzie głośnik jest
  mniej niż `DEFAULT_MIN_SNR_DB` (10 dB) ponad tłem, a
  `flatten.passband(..., valid_hz=)` nigdy nie sięga dalej. Czyta to każde
  dopasowanie: `eqapo` / `measure` przez `--min-snr` (0 = pomiń plik szumu),
  `autoeq` przez `layers.attach_measurement`, które zapisuje stosunek i
  `valid_hz` w pomiarze projektu, oraz `fit_auto`, które używa ich (i zapisuje
  je w ustawieniach warstwy auto) w każdym trybie. Jest to stosunek dla
  nagrania, przed zyskiem przetwarzania dekonwolucji, więc ostrożny: IR jest
  czystsza, niż on wskazuje. Zakres rozłączny z pasmem z reguły poziomu jest
  pomijany (wtedy błędne są dane szumu), a IR bez pliku szumu (każda
  zmierzona przed 2026-12-01) jest dopasowywana jak dotąd.
  `tests/test_noise_floor.py`. Raport pomiaru (capture) pokazuje oba widma i
  stosunek dla każdego pomiaru, a każdy raport pomiarowy (capture i analyze)
  odpowiedź impulsową: sam impuls wokół szczytu i jego krzywą energia-czas
  (`livetest.ir_plots`).

  **Auto-EQ traktuje krawędzie pasma jako „obojętne” i może używać półek.**
  Wygaszenie *celu* do 0 na krawędzi (co nadal robią solver graficzny i reszta
  FIR) zostawia urwisko, a dopasowanie parametryczne za nim goni: w sztucznym
  pomieszczeniu z przebiegu 14 krawędź była przy 18 kHz, przy 15 kHz żądano
  +5,6 dB, a przy 18 kHz 0, i solver wydał parę +9,5 / -8,3 dB przy
  15-16 kHz, przegrywając z korektorem graficznym (L3.4, F23). Dlatego
  `parametric.compute_parametric_correction` bierze niewygaszony cel, 0 dB
  poza pasmem, z wagą (`flatten.passband_fit`), która wynosi 0 na każdej
  prawdziwej krawędzi spadku i 1 od 1/3 oktawy dalej po obu stronach;
  `solve_parametric_filters` ma do tego argument `weight`. Krawędź będąca
  tylko końcem danych nie dostaje takiej strefy. Próbuje też drugiego
  rozwiązania: jednej półki dolnej i jednej górnej (`fit_shelves`: RBJ LSC /
  HSC, Q 0,707, Fc 30-400 Hz i 1,5-16 kHz, zostają powyżej 1 dB) na szeroki
  kształt, filtry szczytowe na resztę, w tej samej liczbie filtrów, i zwraca
  bardziej płaskie, więc półki mogą tylko pomóc. `ParametricCurve.types`,
  `ChannelCurve.types`, konfiguracja, preset w wersji 2 i projekt niosą typ
  każdego filtra; `eqapo --no-shelves` to same filtry szczytowe. Domyślna
  liczba filtrów to 15 (było 10). Na pomieszczeniu z przebiegu 14
  przewidywanie spadło z 1,32 dB RMS do 0,36 dB (graficzny: 1,06 dB); na
  samym głośniku z 0,48 do 0,43 dB, przy preampie głębszym o 1,5 dB (filtr
  +5 dB przy 52 Hz, wewnątrz zakresu głośnika od 45 Hz). Półki wygrywają na
  szerokich kształtach (`tests/test_shelves.py`: półka -6 dB w górze); na
  tamtym pomieszczeniu same filtry szczytowe dały płaściej.
  Od 2026-12-08 domyślnie jest 20, na życzenie użytkownika (to górna
  granica, więc dopasowanie, które potrzebuje mniej, nadal daje mniej);
  jeszcze niezmierzone na żywo.

  *(Uwaga historyczna: krok odniesienia miał kiedyś błąd znaku — `-=` zamiast
  `+=` — który sprawiał, że korekcja każdego pasma na prawdziwych pomiarach
  dochodziła do limitu obcinania. Naprawione; zob. historię git i sekcję
  „Testy” niżej, jak to wychwycono.)*

  [issue #3]: https://github.com/tarka1939/Equalizer/issues/3

- **`parametric.py`**: alternatywa dla stałej siatki — solver wybiera
  **częstotliwość środkową i Q** każdego filtra, a nie tylko wzmocnienie
  (`eq-curvegen eqapo --mode parametric`, **domyślnie od 2026-11-28** —
  „dopasowany auto-EQ”; `--mode graphic` wybiera stałą siatkę, a `measure`,
  które zapisuje 10-pasmowy preset JSON, jest zawsze graficzne). `flatten.py`
  odpowiada na pytanie „jakie wzmocnienia, przy tych dziesięciu pasmach i tym
  Q?”; ten moduł — „jakie filtry?”.

  Istnieje, bo pomieszczenia nie umieszczają swoich defektów w środkach pasm
  ISO, i bo dwa typowe kształty defektów ciągną w przeciwne strony. **Wąski
  mod pomieszczenia** — dominujący problem niskich częstotliwości — wymaga
  filtra o wysokim Q umieszczonego dokładnie na nim; pasmo Q=1 szerokie na
  oktawę wyżłabia szeroką dziurę wokół modu, ledwie go wgniatając.
  **Szerokie nachylenie** to odwrotność: stałe pasma Q=1 zużywają na nie
  kilka filtrów i zostawiają falowanie. Zmierzone na syntetycznych
  pomieszczeniach, których odpowiedź jest znana w postaci zamkniętej:

  | Syntetyczne pomieszczenie | stała siatka 10-pasmowa | parametryczny |
  |---|---|---|
  | +10 dB przy 90 Hz, Q 6 | 6,70 dB najgorsze | **0,56 dB** (1 filtr) |
  | cztery defekty, Q 0,8–5 | 4,25 dB | **0,47 dB** (4 filtry) |
  | pomieszczenie fazy 2 (§ wyżej) | 1,09 dB | **0,01 dB** (2 filtry) |
  | nachylenie −6 dB/dekadę | 5,12 dB | **1,90 dB** (8 filtrów) |

  Nachylenie to uczciwy słaby przypadek: chce *półki*, a filtry szczytowe
  ograniczone do Q ≥ 0,5 mogą ją tylko przybliżyć.

  Metoda to zachłanne rozsiewanie (umieść filtr na największym pozostałym
  odchyleniu, z Q zainicjowanym z szerokości tego odchylenia w połowie
  wysokości), po którym następuje wspólne doprecyzowanie wszystkich
  (Fc, Q, gain) naraz, potem pętla scalania i ponownego doprecyzowania, potem
  przycinanie. Trzy szczegóły są nośne i są szczegółowo wyjaśnione w
  docstringu modułu: Fc jest optymalizowane w **log10** (inaczej zakresy
  parametrów różnią się o trzy dekady, a rozwiązanie się wlecze); reszta jest
  **wycentrowana**, bo stałe przesunięcie w dB to głośność, a nie kształt, i
  pozwolenie solverowi go gonić marnuje filtry; a liczbą filtrów steruje
  **wczesne zatrzymanie**, a nie kara za wzmocnienie — kara L2 nagradza
  dzielenie jednego filtra na kilka, czyli dokładnie tę degenerację, której
  miała zapobiegać. `--filters` jest więc górną granicą. Jeden wyjątek od
  zatrzymania: wybór startowy zaczyna zawsze od najgorszego punktu, więc
  dołek, którego granice nie pozwalają wypełnić (głębszy niż `max_gain_db`,
  węższy niż górna granica `q_range`), kończył całe szukanie. Przy
  dopasowaniu w 1/24 oktawy tego samego pomiaru zatrzymało się na 3 z 50
  filtrów na zboczu notcha -13,7 dB przy 2,8 kHz. Teraz próba chybiona
  *dlatego, że trafiła w granicę*, gdy zostało co najmniej `SKIP_MIN_DB`
  (1 dB), odkłada ten punkt i `SKIP_OCT` (1/6 oktawy) wokół niego i próbuje
  następnego najgorszego, do `MAX_MISSES` (4) razy z rzędu; każde inne
  chybienie nadal kończy szukanie.

  **Wąskie dołki i to, jak dokładnie dopasowanie widzi pomiar.** Dwie
  kolejne rzeczy trzymały krzywą po korekcji z dala od celu w bezechowych
  przebiegach z 2026-11-30 (-3 dB przy 900 Hz, między +2 przy 800 Hz a +1
  przy 1 kHz, pozostawione bez zmian). *(1)* Dołek szeroki na 1/6 oktawy
  ledwo rusza RMS na dziesięciu oktawach, więc żaden filtr nigdy nie był wart
  `MIN_IMPROVEMENT_DB`. Teraz filtr zostaje także wtedy, gdy taki dołek
  wypełnia (`min_dip_db`, domyślnie `MIN_DIP_DB` = 1 dB): największy błąd w
  promieniu `DIP_WINDOW_OCT` (1/6 oktawy) od jego punktu spada do
  `DIP_FILL_RATIO` (0,6) tego, czym był, a RMS się nie pogarsza
  (`eqapo` / `autoeq --min-dip`, 0 = wyłączone). *(2)* Każde dopasowanie
  widziało pomiar wygładzony do 1/3 oktawy, co uśrednia taki dołek i szczyt
  obok niego niemal do zera (+0,1 dB przy 900 Hz). Wygładzanie jest teraz
  ustawieniem: `eqapo` / `autoeq --fit-smoothing N|var` (`measurement.smooth`,
  `parse_smoothing`), N dla 1/N oktawy lub `var` (jak w Room EQ Wizard:
  1/48 oktawy do 100 Hz, 1/3 od 10 kHz, szerokość liniowa w log-f
  pomiędzy, `measurement.variable_fraction`). Domyślne zależą od trybu
  (`layers.MODE_SMOOTHING`): parametryczny 1/3 (bez zmian), hybrid i fir
  1/12, inverse 1/24 (tryby według nazw od 2026-12-10, §6.4 krok 2c); `eqapo` zostaje przy 1/3. Na pomiarze z 12:45, ocenianym w
  1/24 oktawy w zakresie 58 Hz-16 kHz, dopasowanie parametryczne przeszło z
  1,19 dB RMS (1/3, bez reguły dołków) do 1,05 (var + reguła dołków, 13
  filtrów); `--mode fir` osiągnął 0,46, a `--mode inverse` 0,10
  (`tests/test_fit_resolution.py`; wykresy w wynikach z 2026-11-30). Ta
  ostatnia liczba jest oceniana w tej samej rozdzielczości, w jakiej
  dopasowano, więc to górna granica tego, co pokaże ponowny pomiar.

  **Co dodaje literatura akustyki pomieszczeń (2026-12-05).** Trzy luki
  wskazane w przeglądzie literatury do pracy dyplomowej (Toole, *Sound
  Reproduction*, wyd. 3 2018 i wyd. 4 2026; Garrett, *Understanding
  Acoustics*, 2020) sprawdzono na syntetycznym pomieszczeniu z wieloma
  miejscami odsłuchu (`tests/test_transition.py`: jeden głośnik z
  nachyleniem wysokich tonów typowym dla krzywej w pomieszczeniu i szerokim
  dołkiem kierunkowości, pięć modów pomieszczenia o Q 3-7 (Q = f·T60/2,2,
  Garrett 13.33), których poziomy różnią się o ±25 % między miejscami, oraz
  trzy odbicia o innych opóźnieniach w każdym miejscu; dopasowanie w jednym
  miejscu, ocena w nim i w czterech innych). Wszystkie trzy są **opcjonalne**;
  żadna wartość domyślna się nie zmieniła.

  *(1) Powyżej częstotliwości przejściowej.* Toole (12.2.3, 13.2.3) twierdzi,
  że powyżej częstotliwości przejściowej pomieszczenia (200-400 Hz w domu)
  krzywa z jednego mikrofonu miesza głośnik z jego kierunkowością i z
  odbiciami, które nie są minimalnofazowe, więc precyzyjna korekcja pasuje
  do jednego punktu i może pogorszyć dobry głośnik wszędzie indziej.
  `transition_hz` (`eqapo` / `autoeq --transition-hz HZ`, domyślnie
  wyłączone; `parametric.TRANSITION_HZ` = 300 to sugerowana wartość)
  ogranicza każdy filtr szczytowy o środku powyżej niej do Q ≤
  `--above-max-q` (2) i podbicia `--above-max-boost` (3 dB), wprowadzanych
  stopniowo w ciągu jednej oktawy (`TRANSITION_FADE_OCT`), żeby nie było
  urwiska; podbicie półki wysokotonowej też jest ograniczone, cięcia nie.
  Dopasowanie optymalizuje Q i wzmocnienie jako ułamki tych pułapów przy Fc
  danego filtra (`parametric._Limits`), więc ograniczenia prostokątne,
  których wymaga `least_squares`, nadal obowiązują, a każdy próbowany filtr
  jest dozwolony; po wyłączeniu parametry to Q i wzmocnienie jak dawniej, a
  dopasowanie jest bit w bit dawnym. Zmierzono: przy wygładzaniu `var`
  pozostałe cztery miejsca skończyły 0,17-0,34 dB RMS bliżej płaskiej
  powyżej 300 Hz (1/6 oktawy), a własna odpowiedź głośnika 0,25-0,45 dB
  bliżej, na czterech pomieszczeniach; przy domyślnej 1/3 oktawy odbicia są
  w większości wygładzone, zanim dopasowanie je zobaczy, i ograniczenie
  zmienia niewiele (0,87 → 0,86 dB). Ceną jest czas: filtry przyparte do
  pułapu sprawiają, że udoskonalanie dochodzi do limitu wywołań, około 15 s
  zamiast 4.

  *(2) Wąskie dołki w trybie parametrycznym.* `MIN_DIP_DB` zatrzymuje filtr
  *dlatego*, że wypełnia dołek, a wycięcia pomijał tylko tryb inverse.
  Toole 13.1: wąski dołek interferencyjny jest lokalny, a jego podbicie
  dodaje rezonans słyszalny wszędzie poza mikrofonem; 8.2.9 radzi to samo
  dla zer modowych. `notch_depth_db` (`autoeq --notch-depth` także w trybie
  parametrycznym, `eqapo --notch-depth`; `layers.MODE_NOTCH_DEPTH`,
  wyłączone = 0 dla parametrycznego, 6 dB dla inverse) uruchamia najpierw na
  pomiarze to samo `find_notches` (teraz w `flatten.py`, reeksportowane
  przez `layers`), więc dopasowanie widzi tam poziom szerokopasmowy;
  wycięcia trafiają do `auto.notches` i zakresów raportu jak dotąd. Wycięcie
  -20 dB o Q 25 przy 2,8 kHz, które pochłaniało około +13 dB filtrów, zostaje
  w spokoju, a reszta pomieszczenia jest nadal korygowana do 0,06 dB RMS.
  Domyślnie wyłączone, bo przy domyślnej 1/3 oktawy wycięcie szerokie na
  1/3 oktawy i tak jest w większości wygładzone; ma znaczenie przy drobnym
  wygładzaniu.

  *(3) Wygładzanie dopasowania a Q modu.* Toole, Olive i Welti (wyd. 4,
  14.5.9): nadmierne wygładzanie nie pozwala filtrowi dopasować Q modu.
  Zmierzono: 1/3 oktawy dopasowuje mod 42 Hz o Q 7 filtrem o Q 3,5 i
  zostawia 0,76 dB RMS (3,4 dB najgorzej) między 30 a 250 Hz w 1/48 oktawy;
  `var` dopasowuje Q 7,6 i zostawia 0,06 dB. Ale `var` pokazuje też
  dopasowaniu odbicia danego miejsca powyżej częstotliwości przejściowej i
  pozostałe miejsca pogorszyły się tam (0,87 → 0,99 dB RMS, średnia z sześciu
  pomieszczeń); z `--transition-hz 300` nie (0,87), a dopasowane miejsce
  zachowało większość zysku poniżej 300 Hz (0,89 → 0,66). `--fit-smoothing
  var --transition-hz 300` jest więc kandydatem na domyślne ustawienie
  parametryczne, a `layers.MODE_SMOOTHING` zostaje przy 1/3, dopóki nie
  zmierzy tego korekcja na żywo w pomieszczeniu (L3).

  **Cel „Harman”** (`flatten._HARMAN_DB`, `--harman`) był opisany jako
  „Harman 2018” bez źródła. Jego wartości to krzywa w pomieszczeniu
  preferowana przez „wytrenowanych słuchaczy” u Olive'a, Weltiego i
  McMullina (AES 135th Convention, 2013, referat 8994), w postaci z rys.
  12.7 w wyd. 3 Toole'a: odczytane z rysunku (tabela nie została
  opublikowana) zgadzają się co do 0,8 dB od 40 Hz do 10 kHz; 20 Hz (+3 dB)
  i 20 kHz (-9 dB) nie pochodzą z rysunku. Wartości się nie zmieniły;
  docstring podaje źródło, a `tests/test_target_sources.py` pilnuje, żeby się go trzymały.
  Między punktami krzywa jest interpolowana liniowo względem logarytmu
  częstotliwości (`flatten.harman_target_db`), tak jak plik krzywej
  docelowej i `fir.curve_db`; do 2026-12-05 było to `np.interp` w hercach,
  które wyginało każdy odcinek oktawowy (-6,66 dB zamiast -7,0 przy
  14,1 kHz).

  **Gdzie krzywa parametryczna może trafić.** Do Equalizer APO (`eqapo`,
  `layers --eqapo`), a od poszerzenia silnika także do demona tego projektu:
  `layers --preset` / `autoeq --preset` zapisują preset w wersji 2 (listę
  filtrów, `shared/preset_schema.json`), `send` dostarcza go poleceniem
  `set_filters`, a uruchamia go `DSP::FilterBank` (§2.4). `measure` nadal
  zapisuje 10-pasmowy preset w wersji 1 i pozostaje tylko graficzne; dziesięć
  suwaków głównego okna i `set_bands` to nadal dziesięć pasm przy jednym Q.
  O to prosiło issue #4.

- **`channels.py`**: tożsamość kanałów i kontener krzywych wielokanałowych.
  Korekcja pomieszczenia jest osobna dla każdego głośnika — lewy głośnik w
  rogu i prawy obok drzwi nie mają wspólnej odpowiedzi, a jedna krzywa nie
  koryguje żadnego z nich. `ChannelCurve` trzyma filtry jednego głośnika;
  `MultiChannelCurve` trzyma ich zestaw.

  Nazewnictwo kanałów odpowiada udokumentowanemu poleceniu `Channel:` z
  Equalizer APO (skróty `L R C LFE RL RR RC SL SR`, numery od 1 albo `all`),
  sprawdzonemu z oficjalną dokumentacją konfiguracji. Uwaga: to `LFE`, nie
  `SUB`.

  Dwie decyzje są tu łatwe do pomylenia:

  **Preamp jest wspólny dla kanałów, a nie osobny dla każdego.** Krzywa
  każdego kanału ma własne wymaganie zapasu, a preamp na kanał pasowałby
  ciaśniej — ale zmieniłby też poziom jednego głośnika względem drugiego, co
  przesuwa obraz stereo. Korekcja osobna dla kanałów ma poprawiać *odpowiedź*
  każdego głośnika, a nie równoważyć parę, więc stosowany preamp to
  najbardziej ujemny, jakiego potrzebuje którykolwiek kanał.

  **Niezrównoważenie poziomów między kanałami to wzmocnienie i domyślnie jest
  wyłączone.** Jeśli lewy głośnik mierzy ogólnie o 2 dB ciszej, *nie* jest to
  korygowane, chyba że podano `--match-channels`. Przy jednym mikrofonie
  zmierzone niezrównoważenie równie dobrze może wynikać z położenia
  mikrofonu, co z głośników, a jego korekcja przesunęłaby obraz na stałe. Gdy
  jest zażądana, `level_offsets_db` ścina głośniejsze kanały do najcichszego
  (nigdy nie podbija, więc dopasowanie nie może wprowadzić przesterowania), a
  przycięcie jest emitowane jako linia `Preamp` *wewnątrz* bloku tego kanału.

  Przycięcie musi być wzmocnieniem, a nie filtrem, a oczywista alternatywa
  nie działa: odniesienie krzywej docelowej każdego kanału do wspólnego
  poziomu nie może wyrazić niezrównoważenia, bo `flatten._target_curve` jest
  niezmiennicze względem stałego przesunięcia wejścia, a
  `parametric.solve_parametric_filters` celowo rzutuje każdą stałą poza swoją
  resztę. Różnica poziomów między głośnikami jest dokładnie taką stałą.

- **`export.py`**: czyta i zapisuje format presetu JSON zdefiniowany przez
  [`shared/preset_schema.json`](../../shared/preset_schema.json) —
  `write_preset` sam nie waliduje względem JSON Schema (brak wywołania
  `jsonschema.validate`, mimo że zależność jest w `pyproject.toml`), tylko
  ręcznie sprawdza, czy `len(gains_db) == len(band_hz)`.

- **`eqapo_export.py`** — **offline'owa ścieżka walidacji w prawdziwym
  świecie.** Zapisuje plik konfiguracji
  [Equalizer APO](https://equalizerapo.com) (`Preamp: <dB>` + linie
  `Filter <n>: ON PK Fc <Hz> Gain <dB> Q <q>`, format sprawdzony z
  [oficjalną dokumentacją konfiguracji Equalizer APO](https://sourceforge.net/p/equalizerapo/wiki/Configuration%20reference/))
  zamiast własnego formatu presetu JSON tego projektu. Typ filtra `PK` w
  Equalizer APO ma ten sam kształt szczytowego biquada, który implementują
  `DSP::Biquad`/`Equalizer10Band` (§2.1), więc to wierny zamiennik własnego
  kształtu filtra projektu, a nie inne przybliżenie. Częstotliwości mają co
  najwyżej dwa miejsca po przecinku: Equalizer APO czyta trzecie jako
  separator tysięcy i mnoży przez 1000 (`_format_hz`; `LIVE_TEST_PLAN.md`
  F20).

  Powód, dla którego to istnieje jako *osobna* ścieżka eksportu, a nie
  rozszerzenie `export.py`: własny kod hostujący audio tego projektu ma
  obecnie prawdziwe luki, które czynią go nieprzydatnym do walidacji
  matematyki generowania krzywych na faktycznym odtwarzaniu na Windows —
  repozytoryjne APO nigdy faktycznie nie stosuje skonfigurowanej krzywej
  (§7.1), a ścieżka IPC Windows demona/GUI była niezaimplementowaną zaślepką
  po obu stronach, bez backendu audio dla Windows (oba już napisano, §7.2,
  §7.3, ale jeszcze nie zmierzono na prawdziwym dźwięku). Equalizer APO to dojrzały, niezależnie zweryfikowany i szeroko
  używany silnik, więc przepuszczenie przez niego wygenerowanej krzywej
  oddziela pytanie „czy matematyka generowania krzywych jest poprawna” od
  „czy własne APO/demon tego projektu działa” — a to dokładnie rozróżnienie
  potrzebne, gdy próbuje się dziś zwalidować poprawność w prawdziwym
  pomieszczeniu, na prawdziwym sprzęcie.

  `render_eqapo_config()` to czysty budowniczy łańcucha (`gains_db`,
  `band_hz`, `preamp_db`, `q` na wejściu → tekst konfiguracji na wyjściu);
  `write_eqapo_config()` zapisuje go na dysk.
  `render_multichannel_eqapo_config()` przyjmuje
  `channels.MultiChannelCurve` i emituje blok `Channel:` dla każdego
  głośnika.

  Dwie własności kolejności w wyjściu wielokanałowym są nośne, bo
  `Channel:` obejmuje **zarówno** `Filter`, jak i `Preamp`:

  - Wspólny preamp jest emitowany **przed pierwszą linią `Channel:`**, więc
    dotyczy każdego kanału. Zapisany wewnątrz bloku tłumiłby jeden głośnik,
    a pozostałe zostawiał przesterowane.
  - Plik **kończy się `Channel: all`**. Zwykle jest dołączany linią
    `Include:`, a wybór kanału przez nią przechodzi, więc bez tego resetu
    cokolwiek użytkownik napisałby dalej, po cichu dotyczyłoby tylko
    ostatniego kanału tego pliku.

  Obie są utrwalone przez `CurveGen/tests/test_eqapo_multichannel.py`, bo
  każdy z tych błędów daje konfigurację, którą Equalizer APO ładuje bez
  zastrzeżeń i stosuje niepoprawnie. Ten moduł tylko *zapisuje* format — nie
  parsuje z powrotem plików konfiguracji Equalizer APO i nie ma żadnego
  związku w czasie działania z własnym DSP projektu; jest generowany raz i w
  całości konsumowany przez oddzielną, zewnętrzną aplikację Equalizer APO.

  `eqapo --preset` zapisuje tę samą korekcję dla własnego silnika projektu
  (preset w wersji 2, `eq-curvegen send`). Przy korekcji osobnej dla kanałów
  `channels.engine_filters` zawęża każdy filtr do jego głośnika
  (`"channels"`, pozycja etykiety w strumieniu odtwarzania: `L` to 0, a `R`
  to 1, nawet gdy `R` podano pierwsze) i zamienia przycięcia
  `--match-channels` na `"channel_gains_db"`, po jednym wspólnym preampie jak
  w konfiguracji. `tests/test_channel_preset.py` sprawdza ją kanał po kanale
  względem konfiguracji odczytanej z powrotem przez `loopback.parse_eqapo`,
  a L5.4n — w działającym demonie.

- **`cli.py`**: `measure` uruchamia cały potok i zapisuje preset; **`eqapo`
  uruchamia dokładnie ten sam potok pomiaru i korekcji** (oba polecenia
  wywołują wspólną funkcję `_analyse()` — celowo, żeby `eqapo` nie mógł po
  cichu zacząć testować innej ścieżki kodu niż ta, którą faktycznie
  dostarcza `measure`) **ale zamiast tego zapisuje konfigurację Equalizer
  APO**; `plot` robi potok plus wykres matplotlib (surowa vs. wygładzona
  odpowiedź, wykres słupkowy wzmocnień pasm); `send` wczytuje preset z
  powrotem i wysyła go do działającego demona przez to samo gniazdo Unix /
  protokół JSON-line co GUI (`set_preamp`, potem `set_bands` dla presetu w
  wersji 1 albo `set_filters` dla presetu filtrów w wersji 2; `--socket`
  wybiera gniazdo), całkowicie
  niezależnie od GUI; `visualize` buduje 4-etapowy raport walidacyjny opisany
  w §6.1.

### 6.1 Narzędzie wizualizacji (`curvegen/visualize.py`, `eq-curvegen visualize`)

Istnieje, żeby odpowiedzieć wizualnie, od początku do końca, na jedno
pytanie: czy wygenerowana krzywa korekcji faktycznie robi to, co mówi
matematyka, gdy zostanie zastosowana w prawdziwym pomieszczeniu? Rysuje
cztery panele, każdy na dwa sposoby:

1. **Nagrane wejście** — pomiar „przed”, prosto z `loaders.load()` (§6.2),
   wygładzony przez `measurement.smooth_octave`.
2. **Wygenerowana krzywa** — ciągła odpowiedź EQ, którą faktycznie dają 10
   kaskadowych pasm szczytowych, obliczona w każdym punkcie syntetycznej
   siatki częstotliwości o logarytmicznym rozstawie (`synthetic_freq_grid`,
   500 punktów, 20 Hz – min(20 kHz, ~Nyquist)) przez
   `evaluate_eq_response_db`, bezpośredni port do Pythona dokładnego wzoru
   RBJ z `DSP::Biquad::SetPeaking` (to samo wyprowadzenie `omega`/`alpha`/`A`
   co w `DSP/Biquad.cpp`, zob. jego komentarze) — nie przybliżenie, więc ten
   panel odzwierciedla tę samą matematykę, którą zastosowałby demon,
   niezależnie od tego, czy demon albo APO faktycznie działa (§7.1–§7.3).
   Pasma są kaskadowane przez **sumowanie dB**, zgodnie z łańcuchem
   jedno-po-drugim w `Equalizer10Band::Process()` (wzmocnienia liniowe się
   mnożą ⇒ wzmocnienia w dB się dodają). Pomarańczowe kropki to *własne*
   żądane wzmocnienie każdego pasma przy *jego własnej* częstotliwości
   środkowej — dokładne z konstrukcji dla izolowanego filtra szczytowego
   RBJ — ale w ogólności **nie** są równe wartości całkowitej krzywej kaskady
   przy tej samej częstotliwości, bo zbocza sąsiednich pasm się nakładają i
   dodają; wykres opisuje je jako „Requested band gains”, zamiast sugerować,
   że leżą na niebieskiej krzywej.
3. **Oczekiwane wyjście** — etap 1 (interpolowany w logarytmie
   częstotliwości na siatkę etapu 2) plus etap 2 plus preamp, obliczone
   matematycznie. To przewidywanie, a nie pomiar.
4. **Nagrane wyjście** — drugi prawdziwy pomiar „po”, jeśli podano
   `--recorded-output`. Opcjonalny: gdy go pominąć, ten panel rysuje
   zastępnik i jest oznaczany `available=False` w obiekcie `Report`, zamiast
   po cichu fałszować dane. Gdy jest obecny, krzywa etapu 3 jest na niego
   nałożona (przerywana), żeby przewidywanie i rzeczywistość dało się
   porównać na oko.

**FFT vs. CPB**, stosowane identycznie do każdego z czterech etapów, który
ma dane: „FFT” to surowy wynik w rozdzielczości prążków, zwrócony przez
loader/ewaluator; „CPB” (Constant Percentage Bandwidth, czyli wygładzanie
ułamkowooktawowe) to te same dane przepuszczone przez istniejące
`measurement.smooth_octave` z konfigurowalnym ułamkiem (`--cpb-fraction`,
domyślnie 1/3 oktawy). Oba są nakładane na każdym panelu — CPB nie zastępuje
FFT, to drugi, standardowy w praktyce widok tej samej krzywej, bo surowy
przebieg FFT jest zwykle zbyt poszarpany, żeby porównać go na oko z gładką
krzywą EQ.

**Z czym to sprawdzono, a z czym nie**: `plot_report()` sprawdzono pod kątem
poprawnego rysowania w tym (bezgłowym, bez ekranu) linuksowym sandboksie,
używając backendu `Agg` matplotlib, na czysto syntetycznych plikach WAV (tło
szumu różowego z wstrzykniętym szczytem rezonansowym i wąskim pikiem,
„skorygowane” drugim syntetycznym WAV z tym szczytem stłumionym) — zob.
`CurveGen/tests/test_visualize.py` i `test_cli_visualize.py`. **Nie**
sprawdzono tego z prawdziwym pomiarem akustycznym ani z prawdziwym wyjściem
Equalizer APO / eq-daemon; sama matematyka biquada to bezpośredni port linia
po linii wzoru z `DSP/Biquad.cpp`, a nie reimplementacja z podręcznika, co
jest najmocniejszą dostępną tu gwarancją poza tym testem sprzętowym od
początku do końca.

### 6.2 Rejestr loaderów pomiarów (`curvegen/loaders.py`)

Mały rejestr wtyczek — `register_loader(name, fn, extensions=[...])` —
dodany po to, żeby `visualize` (a docelowo `measure`/`plot`) mógł czytać
pliki pomiarowe w formatach innych niż oparty na WAV format tego projektu,
bez przebudowy architektury. `load(path, fmt=None, ...)` wybiera loader po
jawnym `fmt`, w przeciwnym razie po rozszerzeniu pliku (`detect_format`), w
przeciwnym razie wraca do `"wav"`. Jedynym obecnie zarejestrowanym loaderem
jest `"wav"`, cienka otoczka wokół istniejących `measurement.load_wav` /
`load_impulse_response`.

**Celowo implementuje to tylko punkt rozszerzenia, a nie drugi format** —
użytkownik ma pomiary w innym, obecnie nieokreślonym formacie, które
zamierza zwizualizować później; zgadywanie tutaj układu kolumn, jednostek i
nagłówków tego formatu groziłoby cichym błędnym odczytem prawdziwych danych.
Dodanie go ma być małe: napisz funkcję zgodną z
`loader(path, channel=0, ir=False) -> (freqs, magnitude_db, sample_rate)` i
wywołaj `register_loader`. Pełny kontrakt, łącznie z tym, że `sample_rate`
może być `None` dla formatów, które jej nie niosą, opisuje docstring modułu
w `curvegen/loaders.py`.

  Przykład: `eq-curvegen eqapo --input room.wav --output config.txt --harman`,
  potem zainstaluj [Equalizer APO](https://equalizerapo.com) i albo wklej
  zawartość `config.txt` do jego głównego `config.txt`, albo odwołaj się do
  niego linią `Include: <path>`.

---


### 6.3 Warstwowy projekt EQ (`curvegen/layers.py`, `eq-curvegen autoeq` / `layers`)

To, co stroi użytkownik, to nie jedna krzywa, lecz cztery warstwy,
zsumowane (kaskadowe filtry dodają się w dB) i zapisane jako jedna
konfiguracja Equalizer APO:

| Warstwa | Filtry | Pochodzi z |
|---|---|---|
| `auto` | `PK`, dowolne Fc/Q/gain | `parametric.compute_parametric_correction` na pomiarze (`autoeq`); włączanie/wyłączanie każdego filtra |
| `graphic` | `PK` w nominalnych środkach ISO 266, stałe Q dla szerokości pasma | 10 (1/1 okt., Q 1,414), 15 (2/3 okt., Q 2,145) albo 31 (1/3 okt., Q 4,318, domyślnie) suwaków, +/-12 dB; pasma 0 dB i pasma >= 0,45 fs nie są zapisywane |
| `user` | dowolny filtr Equalizer APO (`curvegen/filters.py`): `PK`, `LSC` / `HSC` (półka według środka i Q), `LS` / `HS` (półka według narożnika i nachylenia, do 12 dB/okt.), `LP` / `HP` (12 dB/okt. z Q albo 24 / 36 / 48 dB/okt. Butterwortha), `BP`, `NO`, `AP` | użytkownik |
| `curve` | brak: punkty częstotliwość / wzmocnienie (`curvegen/fir.py`), odcinki proste w skali log-częstotliwości, końce trzymane | wpisane ręcznie albo plik `Hz dB` w stylu REW (`layers --curve PLIK`); +/-30 dB, najwyżej 2000 punktów |

Warstwy `user` i `curve` można też wypełnić z konfiguracji Equalizer APO
albo eksportu filtrów z REW (`eq-curvegen import`, niżej).

Preamp to `"auto"` — minus największe podbicie *sumy* w zakresie
10 Hz–20 kHz, więc połączony łańcuch nie może przesterować — albo stała
wartość. Każdy filtr jest zapisywany w pisowni samego Equalizer APO, więc
plik czyta się tak, jak użytkownik go narysował: `LSC Fc .. Gain .. Q ..`,
`LS 12dB Fc .. Gain ..`, `NO Fc .. Q ..`, a strome LP / HP jako komentarz i
po jednej linii `LPQ` / `HPQ` na sekcję Butterwortha. Filtry `OFF` zostają
w pliku, widocznie wyłączone.

Dwa typy projektu to więcej niż jeden biquad silnika i `filters.expand`
zamienia je na biquady, które zbudowałby sam Equalizer APO, więc oba hosty
uruchamiają to samo: **półka narożna** (`LS` / `HS`, `slope_db` w (0, 12])
to jeden `LSC` / `HSC` z S = nachylenie / 12 zamienionym na Q i Fc
przesuniętym z narożnika do środka o 10^(|wzmocnienie| / 80 / S)
(`BiQuadFilter` Equalizer APO, „for DCX2496”); **LP / HP 24 / 36 /
48 dB/okt.** to 2, 3 lub 4 biquady z Q Butterwortha (własne Q filtra nie
jest wtedy używane). Półka, której środek wypada za Nyquistem, jest
odrzucana przy walidacji.

Projekt to plik JSON (schemat w docstringu `layers.py`; nieznane klucze
przetrwają wczytanie i zapis, więc GUI trzyma tam swój stan). Może nieść
pomiar, do którego go dopasowano, odniesiony do 1 kHz na 400-punktowej
siatce logarytmicznej, więc „zmierzone” i „przewidywane = zmierzone + suma”
da się narysować bez pliku WAV. `autoeq` na istniejącym projekcie zastępuje
tylko `auto`; przełączanie zestawów pasm (`layers --bands N`) próbkuje
ponownie *odpowiedź* warstwy graficznej w nowych środkach, więc ogólny
kształt przetrwa 31 -> 10 -> 31.

Każda konfiguracja, jaką zapisuje, musi się parsować przez
`tools/loopback.parse_eqapo`, czyli model, względem którego oceniają L2 oraz
przewidywanie/porównanie w GUI. Jego czytnik `Filter:` to
`filters.parse_eqapo_filter`, napisany z `BiQuadFilterFactory` Equalizer
APO: aliasy `PEQ` / `Modal` (PK) i `LPQ` / `HPQ`, domyślne Q (0,7071 dla
LP / HP / BP, 30 dla NO; PK i AP muszą je mieć), `Q 0` jako brak Q, półka
bez Q i nachylenia z S 0,9 na środku, `LSC x dB` jako nachylenie na środku,
`LS` / `HS` z nachyleniem albo Q jako narożnik, `BW Oct` (na półkach
ignorowane; poza nimi trzymane jako `bw_oct` i zamieniane na Q przy
modelowanej częstotliwości próbkowania, bo to Q od niej zależy) i reguła
tysięcy przy trzech miejscach po kropce. `EqFilter` to nadal 3-krotka dla
starych wywołujących, z `.type` i `.bw_oct`. `IIR` i inne filtry niebędące
biquadami są odrzucane.

Ten sam łańcuch trafia do własnego silnika projektu jako lista filtrów:
`engine_filters(project)` wymienia dokładnie te filtry, które zapisuje
`render_eqapo` (półki narożne i strome LP / HP rozwinięte w ich biquady), w
tej samej kolejności (wyłączone warstwy pominięte, wyłączony
filtr we włączonej warstwie zachowany z `enabled: false`, pasma graficzne z
0 dB pominięte), najwyżej 128; `--preset` zapisuje go jako preset w wersji 2,
a `eq-curvegen send` / przycisk GUI **Apply to eq-daemon** wysyłają go
poleceniem `set_filters`. Test w żywym grafie sprawdza, że demon daje to, co
rysuje projekt (`LIVE_TEST_PLAN.md` L5.4j).

Warstwa krzywej nie jest listą filtrów, więc do każdego hosta trafia inną
drogą. Equalizer APO dostaje jedną linię `GraphicEQ: f g; f g; ...`
(częstotliwości przez `_format_hz`, więc nigdy z trzema miejscami po
przecinku). Kod źródłowy Equalizer APO (`GainIterator::gainAt`)
interpoluje te punkty tak samo jak `fir.curve_db`: liniowo w dB po
log-częstotliwości, z trzymanymi wartościami końcowymi. Realizuje je jako
minimalnofazowy FIR z 16384 współczynnikami. Liczby w `GraphicEQ` nie
podlegają regule trzech miejsc po przecinku z `getFreq`. Nic z tego nie
zostało jeszcze zmierzone w `eq-win`; `loopback.parse_eqapo` modeluje linię
tak samo, więc przebieg L2 pokazałby każdą różnicę. Demon dostaje krzywą jako
współczynniki FIR (`engine_fir`): minimalnofazowe (cepstrum rzeczywiste na
16-krotnie nadpróbkowanej siatce FFT, złożone do części przyczynowej,
przycięte do `DEFAULT_FIR_TAPS` = 16384 współczynników z wygaszeniem
podniesionym kosinusem; silnik przyjmuje do 65536), więc prawie nie dodają
opóźnienia. Od 20 Hz w górę odchodzą od krzywej o mniej niż 0,016 dB przy
44,1 i 48 kHz i o mniej niż 0,061 dB przy 96 kHz, gdzie te same
współczynniki trwają o połowę krócej (4096 współczynników, długość do
2026-11-29: 0,17 i 0,41 dB). Trafiają do presetu w wersji 2 jako
`"fir": {"sample_rate", "taps"}`, a `send` / **Apply to eq-daemon**
instalują je przez `set_fir` (albo `clear_fir`, gdy krzywa jest pusta lub
wyłączona, więc preset określa cały łańcuch). Współczynniki są poprawne
tylko dla jednej częstotliwości próbkowania, więc oba odmawiają, gdy
`get_state` demona zgłasza inną. Późniejszą zmianę częstotliwości grafu
wychwytuje sam demon: `set_fir` zapamiętuje częstotliwość, dla której
współczynniki zaprojektowano (opcjonalne `sample_rate`, a bez niego
częstotliwość grafu w tamtej chwili), a po ponownym `Prepare()` na wątku
sterującym backend PipeWire odtwarza je tylko wtedy, gdy to jest nowa
częstotliwość. W przeciwnym razie zostawia stopień FIR wyczyszczony (tak jak
robi to `Prepare()`), loguje „FIR dropped", a `get_state` zgłasza
`"fir": {"taps": 0, "dropped_for_rate": <stara częstotliwość>}` do
następnego `set_fir` / `clear_fir`; `set_fir` czekający jeszcze w kolejce,
a wysłany dla częstotliwości, którą graf już opuścił, jest odrzucany tak
samo. Krzywa IIR nie jest dotknięta (przeprojektowuje ją FilterBank).
Wcześniej odtwarzano stare współczynniki, a częstotliwości krzywej
skalowały się o stosunek nowa/stara (L5.4k). Decyzję podejmuje
`EqState::FirRateConflicts` (`daemon/eq_state.h`, z testem jednostkowym);
samo odtwarzanie ćwiczy tylko VM `eq-linux`.

**Import konfiguracji (`curvegen/eqapo_import.py`, `eq-curvegen import`).**
W drugą stronę: konfiguracja Equalizer APO albo eksport filtrów z Room EQ
Wizard (Equalizer APO czyta go przez `Include:`) jest wczytywana do projektu.
Linie `Filter` przechodzą przez ten sam `filters.parse_eqapo_filter`, więc
każda pisownia z powyższego jest rozumiana, i trafiają do warstwy `user`
(wyłączone zostają, jako wyłączone; półka narożnikowa przychodzi jako półka
środkowa o tej samej odpowiedzi; `BW Oct` staje się Q przy częstotliwości
projektu). Linie `GraphicEQ` trafiają do warstwy `curve`. Kilka linii się
sumuje, jak w Equalizer APO. Każda jest odcinkowo liniowa w log-f, więc suma
jest dokładnie taką krzywą na sumie zbiorów ich punktów, i import dodaje się
w ten sam sposób do krzywej, która już jest. Linie `Preamp` są sumowane i
zgłaszane; zastępują `"auto"` projektu tylko z `--use-preamp`. `Include:`
jest śledzone względem pliku, który go zawiera, najwyżej 8 poziomów, a cykl
jest odrzucany. Eksport z REW jest rozpoznawany po pierwszej linii
(`Filter Settings file`); jego linie nagłówka i nieużywane miejsca `None`
są pomijane, a plik w cp1252 (REW na Windows) jest tak czytany. Projekt to
jedna krzywa dla wszystkich kanałów. Konfiguracja, której linie `Channel:`
dają kanałom stereo różne łańcuchy, jest odrzucana, chyba że
`--channel L` (albo `R`, albo numer od 1) wybierze jeden. Wszystko inne
(`Delay:`, `Convolution:`, `Copy:`, `Device:`, `Stage:`, `If:`, wtyczka)
jest czymś, czego projekt nie pomieści, więc cały plik jest odrzucany ze
wskazaniem winnej linii; tak samo filtr, którego projekt nie przyjmuje
(wzmocnienie ponad 30 dB, Fc ponad Nyquistem, jak `Fc 124.426 Hz`). Projekt
jest zapisywany dopiero po wczytaniu całego pliku.
`tests/test_eqapo_import.py` sprawdza zaimportowane projekty względem modelu
`loopback.parse_eqapo` tego samego pliku: 1e-6 dB dla eksportu z REW i
konfiguracji dwukanałowej, i tyle samo dla wyrenderowanego projektu ze
wszystkimi warstwami i typami filtrów. Względem oryginalnego projektu ten
render różni się o najwyżej 0,01 dB, czyli zaokrąglenie konfiguracji do
dwóch miejsc po przecinku.

### 6.4 Realizacja filtrów: biquady, FIR i faza

**Co kod robi dziś.** Każda warstwa jest minimalnofazowa. Auto-EQ
(parametryczny, do 128 filtrów), korektor graficzny ISO, filtry użytkownika
i półki to biquady (`DSP::FilterBank`, osiem typów Equalizer APO, w double).
Punkty warstwy krzywej stają się jednym minimalnofazowym FIR o najwyżej
16384 współczynnikach domyślnie i najwyżej 65536 (`curvegen/fir.py`,
składanie rzeczywistego cepstrum), uruchamianym przez `PartitionedConvolver`
przed biquadami. Z `autoeq --mode hybrid`, `fir` lub `inverse` (kroki 2 i 2c niżej) do tego FIR dołącza
precyzyjna część auto-EQ, obok punktów krzywej. Nic nie koryguje fazy:
nigdzie nie powstaje FIR liniowofazowy ani mieszanofazowy, a konfiguracja
Equalizer APO dostaje ten sam wybór (linie `Filter:` i `GraphicEQ:`, obie
minimalnofazowe).

**Dlaczego i ile to kosztuje.**

- *Ta sama faza co FIR.* Biquad ze wzmocnieniem (PK, LSC, HSC) ma zera i
  bieguny wewnątrz okręgu jednostkowego, więc jest minimalnofazowy, i taki
  jest każdy ich łańcuch. Faza układu minimalnofazowego wynika z jego
  modułu. Pięćdziesiąt losowych filtrów PK (25 Hz do 16 kHz, Q 0,7 do 10,
  +/-12 dB, 48 kHz) różni się od minimalnofazowej odpowiedzi własnego
  modułu o 9e-9 stopnia w zakresie 20 Hz do 20 kHz. Minimalnofazowy FIR o
  tym module miałby tę samą fazę, więc „pięćdziesiąt biquadów" nie dodaje
  błędu fazy, którego FIR by uniknął. Pilnuje tego
  `test_a_long_biquad_chain_has_exactly_the_minimum_phase_of_its_curve`
  (`tests/test_filters.py`). Inny jest tylko FIR *liniowo-* albo
  *mieszanofazowy*, a to osobna decyzja (niżej).
- *Rozdzielczość basu.* Q biquada jest dokładne przy każdej częstotliwości.
  FIR rozróżnia mniej więcej odwrotność swojej długości: domyślne 16384
  współczynniki przy 48 kHz to 341 ms, ok. 2,9 Hz; limit 65536 — 0,73 Hz.
  Widać to na spadku -10 dB szerokim na 6 Hz przy 40 Hz, czyli szerokości
  modu pomieszczenia: 4096 współczynników (stary limit) sięga tylko ok.
  -5 dB, 16384 mieszczą się w 0,9 dB, a 65536 w 0,2 dB
  (`test_the_default_length_resolves_a_narrow_bass_dip_4096_taps_could_not`).
- *Opóźnienie.* Biquady i minimalnofazowy FIR nie dodają go praktycznie
  wcale. FIR liniowofazowy opóźnia o połowę swojej długości (65536
  współczynników: 0,68 s przy 48 kHz) i dzwoni przed transjentami.
- *Zgodność z Equalizer APO i CPU.* Linie `Filter:` to to, czym wymieniają
  się Equalizer APO i REW, a L2 sprawdza je względem modelu reguł samego
  Equalizer APO. 128 biquadów kosztuje dużo mniej niż FFT długiego FIR.
- *Mody pomieszczenia są minimalnofazowe* poniżej ok. 200-300 Hz, więc
  korekcja minimalnofazowa ma tam i tak właściwy kształt. Czego korekcja
  minimalnofazowa nie naprawi, to faza *nadmiarowa* (zwrotnica głośnika,
  odbicia, opóźnienie między przetwornikami).

**Zamierzone ustawienie domyślne jest inne.** Projekt według użytkownika to
*precyzyjny FIR dla szczegółowej korekcji plus IIR dla szerokich kształtów*
(półki niskie i wysokie, szerokie różnice w kształcie dzwonu). Domyślny
auto-EQ jest wciąż odwrotny (szczegóły w parametrycznych biquadach, FIR
trzyma tylko ręcznie wpisane punkty krzywej); `--mode fir` to ten projekt,
jeszcze nie domyślny. Kroki w stronę zamierzonego ustawienia, po kolei:

1. **Dłuższy FIR.** *Zrobione 2026-11-29.* `DSP::PartitionedConvolver`
   (jednolite partycje, §2.3) jest etapem FIR w `EqPipeline`, więc demon i
   APO uruchamiają do 65536 współczynników na blokach 256 ramek z tym samym
   opóźnieniem 255 ramek. Limit zmienił się we wszystkich pięciu miejscach
   (`CLAUDE.md`), a limit linii IPC na 4 MiB; CurveGen projektuje 16384
   współczynniki, jeśli nie powiedziano inaczej. Jeszcze niezmierzone na
   działającym silniku: następne przebiegi L4.5 / L5.4k będą pierwszymi z
   nową długością. Partycjonowanie niejednolite (krótkie pierwsze kawałki,
   długie dalsze) obniżyłoby koszt CPU jeszcze bardziej; przy 65536 nic go
   nie wymaga.
2. **Auto-EQ jako FIR.** *Zrobione 2026-11-29 w CurveGen; jeszcze
   niezmierzone.* `eq-curvegen autoeq --mode hybrid`
   (`layers.fit_auto(mode="hybrid")`; do 2026-12-10 `fir`, zob. 2c) dopasowuje najwyżej 4 dzwony o Q od 0,4
   do 1,4 do pomiaru wygładzonego do 1/3 oktawy, czyli szeroki kształt, a
   potem bierze to, co zostaje z wygładzenia 1/12 oktawy względem celu:
   bez średniej, przycięte do `max_gain`, próbkowane co 1/48 oktawy i
   wygaszane na 1/3 oktawy na obu końcach zakresu (`--freq-range`,
   obniżony przez `--fir-max-hz`; powyżej częstotliwości przejściowej
   pomieszczenia precyzyjna korekcja pasuje tylko do jednego miejsca). To
   trafia do projektu jako `auto.residual.points`. Silnik uruchamia to w
   swoim jednym FIR, zsumowane z punktami warstwy krzywej
   (`layers.fir_points`), więc niosą to `--preset` i **Apply to
   eq-daemon**. W syntetycznym pomieszczeniu z pięciu dzwonów, w tym trzech
   wąskich modów (Q 6 do 10), odpowiedź dostarczana przez silnik mieści się
   w 0,09 dB od płaskiej (RMS 0,009) od 30 Hz do 10 kHz; te same cztery
   szerokie dzwony bez FIR zostawiają 4,55 dB (`tests/test_autoeq_fir.py`).
   Przez plik WAV (`autoeq --ir`, 65536 próbek) najgorzej 0,87 dB od 30 do
   400 Hz. Prążki 2,9 Hz odpowiedzi impulsowej o 16384 próbkach zaniżają mod
   45 Hz o 3,4 dB, a tam dzwony, dopóki były dopasowywane do tych samych
   danych 1/12 oktawy co reszta, goniły mody jako znoszącą się parę
   -11 / +12 dB przy 120 Hz; teraz są dopasowywane do ich wygładzenia 1/3
   oktawy (`test_autoeq_mode_fir_bells_do_not_cancel_on_a_short_ir`).
   Mierz długo: mod szeroki na kilka Hz wymaga kilkuset ms odpowiedzi
   impulsowej.
   To pomieszczenie jest zbudowane z biquadów, więc domyślne dopasowanie
   parametryczne odwraca je dokładnie; argumentem za `--mode hybrid` jest
   prawdziwe pomieszczenie, którego szczegóły nie są garścią biquadów, a to
   wymaga L3. *Zmiana względem planu:* Equalizer APO dostaje precyzyjną
   część jako drugą linię `GraphicEQ:`, nie plik WAV dla `Convolution:`.
   `GraphicEQ:` nie zależy od częstotliwości próbkowania (WAV jest właściwy
   tylko przy własnej, a Equalizer APO go przepróbkowuje albo odrzuca), jest
   zwykłym tekstem w konfiguracji, a `loopback.parse_eqapo` już go modeluje,
   sumując kilka linii tak jak Equalizer APO, więc L2 sprawdza całą
   konfigurację. Equalizer APO buduje z niego własny minimalnofazowy FIR,
   więc oba hosty uruchamiają minimalnofazowy FIR tej samej krzywej.
   Domyślnie zostaje parametryczny, dopóki L2 (loopback) i L3
   (pomieszczenie) nie zmierzą `--mode hybrid`.
   **2b. Odwrotność.** *Zrobione 2026-11-30 w CurveGen i GUI; zmierzone w
   przebiegu 16. Od 2026-12-10 to tryb `fir` w 1/12 oktawy (2c).*
   `autoeq --mode inverse` (`layers.fit_auto(mode="inverse")`,
   w zakładce EQ **Mode: Inverse**) nie używał filtrów: cała korekcja, czyli
   zmierzona odpowiedź odwrócona względem celu, trafia do
   `auto.residual.points`, a więc do tego samego FIR / linii `GraphicEQ:` co
   w kroku 2. To `_target_curve` przy domyślnym wygładzeniu 1/24 oktawy, więc
   martwe strefy głośnika (`flatten.passband`) dostają 0 dB, nie podbicie.
   Podbicia są obcinane do `max_gain`, cięcia dopiero do
   `INVERSE_MAX_CUT_DB` (24 dB), bo cięcie nie kosztuje zapasu, a preamp
   bierze największe podbicie. Poziom jest centrowany tylko w paśmie i
   wygaszany za jego krawędziami, więc martwa strefa nie przesuwa się o
   średnią (przy pierwszym dopasowaniu było to -1,8 dB). Dlaczego zwykła
   odwrotność to nie koniec: głęboki wąski dołek to zwykle znoszenie się
   dwóch ścieżek (nakładanie zwrotnicy, odbicie), którego podbicie nie
   wypełnia, a tylko kosztuje zapas; powyżej kilkuset Hz odpowiedź zmienia
   się z położeniem mikrofonu, więc dokładna odwrotność w jednym punkcie
   tworzy obok nowe szczyty; odwrócić bez pre-ringingu da się tylko część
   minimalnofazową. Domyślne 1/24 oktawy, limit podbicia i martwe strefy to
   odpowiedź tego trybu na dwa pierwsze w warunkach bezechowych; prawdziwe
   pomieszczenie wymaga przed nim pomiarów uśrednionych przestrzennie. Z
   pierwszego powodu tryb pomija teraz **notche** (2026-12-01,
   `layers.find_notches`): dołek co najmniej `notch_depth` (6 dB,
   `--notch-depth`, w zakładce EQ **Skip notches**, 0 = wyłączone) poniżej
   średniej odpowiedzi z 1 oktawy i nie szerszy niż 1/3 oktawy jest przed
   odwróceniem zastępowany tą średnią, więc korekcja podąża tam za
   otaczającym kształtem. Szersze dołki to kształt głośnika lub
   pomieszczenia i są wypełniane jak dotąd, a liczą się tylko dołki w
   paśmie. Notche trafiają do `auto.notches`. Na przebiegu 12:45 znajduje
   jeden, 2757-2895 Hz, głęboki na 11,6 dB, który zabierał całe 12 dB
   podbicia: preamp zmienia się z -11,9 na -5,9 dB. Raport warstw
   zacienia je, razem z martwymi strefami, na swoich wykresach
   (`layers.correction_spans`, `"spans"` raportu).
   **2c. Cztery tryby, zakres częstotliwości i błąd zakresu (2026-12-10).**
   Po przebiegu 16 tryby przemianowano, tak by każdy robił to, co mówi
   nazwa: `hybrid` to krok 2 (do tej pory `fir`); `fir` to tryb z kroku 2b
   w 1/12 oktawy zamiast 1/24 (bez filtrów, wąskie notche pominięte,
   wypełniane tylko do poziomu otoczenia); `inverse` to teraz sama
   odpowiedź odwrócona, w 1/24 oktawy, z wypełnieniem każdego dołka
   (`MODE_NOTCH_DEPTH` 0), a `--fit-smoothing none`
   (`measurement.parse_smoothing`) daje mu surową odpowiedź jako pokaz,
   dlaczego każde dopasowanie wygładza. Wszystkie cztery zachowują martwe
   strefy, limit podbicia i limit cięcia. Zakładka EQ oferuje wszystkie
   cztery (**Mode**) oraz **Fit to: none (raw response)**. Zapisane w
   projekcie `"mode"` jest tylko etykietą, więc stary projekt `"fir"` wciąż
   renderuje się tak, jak go dopasowano.
   *Błąd zakresu, naprawiony:* `flatten.passband` szedł w górę od 2 kHz, aż
   poziom pierwszy raz spadł 10 dB poniżej środka pasma. Na pomiarze room5
   z przebiegu 16 w 1/24 oktawy zrobił to wąski dołek 4-5 kHz, więc głośnik
   „kończył się” na 3,8 kHz, a inverse nie korygował niczego powyżej
   4,5 kHz (gęsta ocena 2,77 dB wobec 0,40 trybu FIR); w 1/12 oktawy ten sam
   pomiar dawał 16 kHz. Odcinek poniżej poziomu kończy teraz pasmo tylko,
   jeśli trwa dłużej niż 1/3 oktawy (`PASSBAND_MIN_RUN_OCT`) albo sięga
   końca danych; pomiar room5 daje 15,2 kHz w 1/24 oktawy.
   *Zakres korekcji:* `autoeq --correct-range LO HI`
   (`fit_auto(correct_hz=)`) koryguje tylko między LO a HI. Zawęża
   `valid_hz`, więc poza nim każdy tryb zostawia 0 dB jak w martwej strefie,
   a dopasowanie wciąż jest oceniane w całym zakresie (półka wysoka przy
   250 Hz zmieniłaby inaczej niezauważenie całe wysokie tony); wyrównanie
   poziomu reszty biegnie wewnątrz takiej krawędzi, nie za nią. Na pomiarze
   room5 z 20-300 Hz tryby FIR mają dokładnie 0 dB powyżej 300 Hz, a
   parametryczny mieści się w 0,65 dB od 300 do 400 Hz. Domyślnie w CLI
   bez limitu; suwaki **Correct** zakładki EQ (w skali logarytmicznej)
   mają domyślnie 20-300 Hz, poniżej obszaru przejściowego (Toole, wyd. 3
   12.2.3: 200-400 Hz w pomieszczeniach domowych; 13.2.3: około
   300-400 Hz), z przyciskami **Default (20-300 Hz)** i **Whole range**.
   Zakładka Measure & Test ma te same suwaki (wspólny `FrequencyRange`) i
   tryby: `eqapo --correct-range` dla parametrycznego i graficznego
   (`cli._correct_range` zawęża `valid_hz` tak samo), `autoeq` dla trzech
   trybów FIR, które wymagają jednego kanału 'before'.
3. **Opcjonalna korekcja fazy.** FIR mieszanofazowy projektowany z
   zmierzonej odpowiedzi impulsowej (faza nadmiarowa odwracana tylko tam,
   gdzie jest wiarygodna, z oknem w czasie), z jawnym budżetem opóźnienia,
   który ustawia użytkownik, a GUI pokazuje. Domyślnie wyłączona: wymaga
   pomiaru w miejscu odsłuchu, jest właściwa tylko dla jednego miejsca, a
   jej opóźnienie słychać przy wideo. Eksport tak samo: dłuższy FIR demona i
   plik WAV dla `Convolution:`.
4. **Pomiar uśredniony przestrzennie.** *Pomysł, nierozpoczęty.* Każde
   polecenie bierze jeden pomiar z jednej pozycji mikrofonu, więc korekcja
   dopasowuje także drobne szczegóły tego jednego punktu. Przebieg 16
   pokazał, ile ich jest: laptop przesunął się o kilka centymetrów między
   dwiema seriami w tym samym pomieszczeniu (room4, room5) i odpowiedź bez
   korekcji zmieniła się o około 3 dB RMS, do 10 dB na pojedynczych
   częstotliwościach (zniknęło wcięcie -22 dB przy 250 Hz), podczas gdy
   pomiary w obrębie każdej serii zgadzały się do 0,3 dB. Rozwiązanie jest
   typowe: zmierzyć 5-9 pozycji rozłożonych w promieniu 30-50 cm wokół
   miejsca odsłuchu, uśrednić je (średnia mocy modułów, po odniesieniu
   każdego do jego własnego poziomu w środku pasma) i dopasować korekcję do
   średniej, tak aby spadki przesuwające się między pozycjami uśredniły się,
   a korygowane było tylko to, co wspólne dla obszaru odsłuchu. Narzędzia
   pomiarowe przyjmowałyby listę pomiarów na pozycję, `autoeq` / `eqapo` /
   `measure` kilka plików `--ir`, a rozrzut między pozycjami mógłby ważyć
   dopasowanie (częstotliwość, na której pozycje się nie zgadzają,
   korygowana słabiej). Należy do tego pomiar każdego głośnika osobno
   (`--channel-input L=... R=...`): dwa głośniki grające naraz dodają
   własną, zależną od pozycji interferencję.
5. **Nagranie z innego urządzenia.** *Pomysł, nierozpoczęty.* Krok
   Measure & Test, który przyjmuje plik WAV nagrany na osobnym urządzeniu
   (telefon, rejestrator), gdy program odtwarzał swoje pomiary, i zamienia
   go na te same odpowiedzi impulsowe i raport, co mikrofon podłączony do
   komputera. Zrobiono to raz ręcznie (2026-12-12; skrypty, nie kod w
   repozytorium): telefon w pozycji room5, Easy Voice Recorder z
   wyłączonym przetwarzaniem, 48 kHz, podczas gdy GUI odtwarzało MLS przy
   -33 dBFS na L, potem na R. Czego krok wymaga (wszystko ustalone przy tej
   próbie):
   - **Odnalezienie pomiarów.** Przepróbkowanie do częstotliwości
     odtwarzania, potem początek każdego pomiaru wg poziomu (20 dB ponad
     tło pomieszczenia) i doprecyzowanie korelacją wzajemną w zakresie
     +-0,3 s. Sama korelacja nie wystarcza: MLS jest okresowy, a L i R
     grają tę samą sekwencję, więc trafia w zły okres albo w pomiar
     drugiego kanału.
   - **Przesunięcie zegara z okien, które się zgadzają.**
     `capture.recover_ir` odrzucił każdy pomiar (`excitation.timing`
     widział skoki ok. 3800 próbek): kilka okien na brzegach pomiaru nie
     koreluje z niczym. Dopasowanie prostej tylko przez okna bliskie
     mediany opóźnienia, a potem odrzucenie odstających (8 próbek), dało
     od -58 do -69 ppm przy reszcie 1-4 próbek.
   - **Sprawdzenie okresów MLS.** W kilku pomiarach jeden z trzech
     uśrednianych okresów nie zgadzał się z dwoma pozostałymi (powyżej
     -10 dB względem ich mediany), a w jednym nie zgadzał się żaden.
     Uśrednienie tylko zgodnych okresów i odrzucenie pomiaru bez nich
     zostawiło pięć z sześciu pomiarów, powtarzalnych do 0,66 dB powyżej
     100 Hz (pomiary laptopa w room5: 0,18 dB).
   - **Plik SNR** z 2 s przed każdym pomiarem, tak jak zapisuje `capture`.

   Wynik: SNR ok. 50 dB (mikrofon laptopa: 9-32 dB). Od 100 Hz do 4 kHz
   zgodność z pomiarem 'before' laptopa w room5 do 2,8 dB RMS, mniej więcej
   tyle co room4 względem room5 (2,9 dB). Poniżej 40 Hz telefon pokazał ok.
   12 dB mniej (własny filtr dolnozaporowy telefonu, poniżej aplikacji), a
   powyżej 4 kHz 10-20 dB więcej (wzrost wysokich tonów mikrofonu MEMS
   wobec spadku w zestawie mikrofonów laptopa). Żaden z mikrofonów nie
   jest wzorcem, więc krok nie rozstrzygnąłby, który ma rację; nadal
   rozstrzyga to skalibrowany mikrofon pomiarowy (`--mic-cal`). Dodałby
   drugi, niezależny mikrofon i znacznie lepszy SNR.

## 7. Znane problemy i rozbieżności

Rzeczy warte poznania, zanim zaufa się twierdzeniu o tym, co ten system
robi; znalezione przy pisaniu testów i tego dokumentu, a nie założone na
podstawie raportu.

### 7.1 APO dla Windows nigdy nie stosowało skonfigurowanej krzywej EQ (NAPRAWIONE)

W `Equalizer/Equalizer.cpp`:

```cpp
HRESULT Equalizer::LockForProcess(...) {
    ...
    static DSP::Equalizer10Band s_eq;      // function-local static #1
    s_eq.Prepare(sampleRate, channels);
    s_eq.SetBandsPeaking(centers, gains, 1.0f);
    s_eq.Reset();
    return S_OK;
}

void Equalizer::APOProcess(...) {
    ...
    static DSP::Equalizer10Band s_eq;      // function-local static #2 — DIFFERENT OBJECT
    s_eq.Process(out, out, frameCount, channels);
    ...
}
```

`static` wewnątrz funkcji określa *czas życia* zmiennej, a nie jej
*tożsamość między funkcjami* — `s_eq` z `LockForProcess` i `s_eq` z
`APOProcess` to dwie całkowicie oddzielne instancje `Equalizer10Band`, które
przypadkiem mają tę samą nazwę. Ta, która dostaje faktyczną krzywą pasm
(`LockForProcess`), nigdy więcej nie jest dotykana. Ta, która faktycznie
przetwarza audio (`APOProcess`), nigdy nie dostaje `Prepare()`, więc zgodnie z
udokumentowanym w §2.2 zachowaniem nieprzygotowanej instancji
(`m_channels == 0`) jej wywołanie `Process()` to cicha kopia-przepust — żadne
filtrowanie się nie odbywa. Jedyny słyszalny efekt `APOProcess` to mnożenie
przez preamp i zabezpieczające obcinanie `[-1,1]`.

Znalezione przez uważne czytanie kodu przy pisaniu
`Equalizer10Band_UnpreparedActsAsPassthrough` (w
`DSP/tests/test_biquad.cpp`) — ten test istnieje właśnie po to, żeby
utrwalić, *dlaczego* to zachowanie przepustu dla nieprzygotowanej instancji
ma znaczenie, a nie tylko to, że jest lekko wygodnym zachowaniem domyślnym.
Nie dało się tego sprawdzić na prawdziwym sprzęcie audio Windows w tym
środowisku (brak tu Windows/COM/WASAPI), więc traktuj to jako mocne,
konkretne, sprawdzalne w tekście ustalenie, a nie potwierdzoną obserwację z
terenu — ale kod czyta się jednoznacznie. Jeśli prawdziwe odsłuchy
kiedykolwiek sugerowały, że „krzywa EQ z APO chyba nic nie robi”, to niemal
na pewno dlatego.

**Praktyczne obejście:** dopóki to nie jest naprawione, `eq-curvegen eqapo`
(§6) pozwala nadal walidować algorytm generowania krzywych na prawdziwym
sprzęcie Windows, przepuszczając wygenerowaną krzywą przez Equalizer APO
zamiast przez własne (obecnie niedziałające) APO projektu.

**Naprawione.** EQ to teraz jedno pole, `Equalizer::m_eq`, które
`LockForProcess()` przygotowuje i konfiguruje, a przez które `APOProcess()`
przepuszcza audio. Statyczna zmienna lokalna funkcji była też stanem
współdzielonym w całym procesie przez wszystkie instancje `Equalizer`. Był
to problem uśpiony, dopóki `GetRegistrationProperties()` zgłaszało
`u32MaxInstances = 1`; od §7.8 APO ma jedną instancję na strumień, więc stan
w każdej instancji osobno jest konieczny.

Jedno ograniczenie, które to wprowadza, opisane przy deklaracji pola:
`m_eq.Prepare()` zmienia rozmiar wektora stanu każdego kanału w każdym
`Biquad`, więc realokuje bufory, które czyta `APOProcess()`. Jest to
bezpieczne tylko dlatego, że kontrakt APO ogranicza `APOProcess()` do okresu
między `LockForProcess()` a `UnlockForProcess()` — ten sam kontrakt, który już
pozwala `m_channels` / `m_maxFrameCount` / `m_formatLocked` przechodzić przez
te wywołania bez synchronizacji. To ograniczenie nie istniało, dopóki dwie
zmienne statyczne były oddzielnymi obiektami, więc dodana tu ścieżka
rekonfiguracji w locie wymagałaby najpierw odgrodzenia callbacku RT (zob.
§4.1 i `BeginReconfigure`/`EndReconfigure` w `daemon/pipewire_backend.cpp`).

Sprawdzone na prawdziwym kodzie, a nie przez czytanie:
`ApoProcess_AppliesTheCurveConfiguredByLockForProcess`
(`Equalizer/tests/test_com_exports.cpp`) przechodzi prawdziwą ścieżką —
minimalna zaślepka `IAudioMediaType`, `LockForProcess()` z formatem 48 kHz
float32, potem `APOProcess()` — i sprawdza, że domyślna krzywa
`BandEqualizer` jest słyszalna: ton 62 Hz leży na paśmie +3 dB i musi wyjść
głośniejszy, niż wszedł, a ton 1 kHz leży na paśmie 0 dB i musi wyjść mniej
więcej z jednostkowym wzmocnieniem. Na kodzie sprzed poprawki wszystkie
cztery jego asercje zawodzą. Uwaga: test potrafi odróżnić „krzywa
zastosowana” od „przepust” tylko dlatego, że domyślna krzywa nie jest płaska
(„uśmiech” +5/+3/+2 dB); jeśli ta domyślna krzywa kiedyś zostanie
spłaszczona, test przestanie rozróżniać i będzie potrzebował jawnej krzywej.

### 7.2 NAPRAWIONE — IPC na Windows (potok nazwany, oba końce)

`daemon/ipc_server.cpp::Start()` odmawiał kiedyś startu na `_WIN32`
(`"[IPC] Windows named pipe not yet implemented."`), a
`GUI/Services/IpcClient.cs::ConnectAsync()` na Windows zwracał `false`. Oba
końce już istnieją: serwer na `\\.\pipe\eq-daemon` (§4.2),
`NamedPipeClientStream` w GUI i `curvegen/daemon_ipc.py` dla `send` oraz
`loopback.py --daemon`. Przypinają to `test_ipc_pipe.cpp` (natywny),
`test_daemon_ipc.py` i `IpcClientTests` (prawdziwy demon z `--no-audio` na
prywatnym potoku). DLL APO nadal nie ma IPC; czyta swój plik presetu (§3).

### 7.3 `eq-daemon` na każdej platformie

Ta sekcja mówiła kiedyś, że demon nie buduje się poza Linuksem (gałąź
Windows wymieniała nieistniejący `wasapi_backend.cpp`), a później, że
buduje się na Windows, ale tylko jako zaślepka kończąca się kodem 1 na IPC.
Jedno i drugie to historia:

| Platforma | Konfiguracja | Build/linkowanie | Uruchomienie |
|---|---|---|---|
| Linux | ✅ (wymaga `libpipewire-0.3-dev`) | ✅ (Ubuntu 24.04, GCC 13, PipeWire 1.0.5) | ✅ w działającym grafie PipeWire — `LIVE_TEST_PLAN.md` L5 |
| Windows | ✅ | ✅ (MSVC 14.51) | ✅ IPC (testy z `--no-audio`); strumieniowanie WASAPI jeszcze niezmierzone — `LIVE_TEST_PLAN.md` L7 |
| macOS / inne | ✅ — cel pominięty z komunikatem | n/d | n/d |

Backend Windows (§4.3) to most przechwytywanie -> odtwarzanie, a nie efekt
dla całego systemu: korektuje to, co gra na urządzeniu źródłowym. Dopóki L7
nie zmierzy go na prawdziwym dźwięku, twierdzenie brzmi „buduje się, jego
części mają testy jednostkowe, a IPC działa”, a nie „poprawnie przetwarza
dźwięk”.

### 7.4 Ograniczenie częstotliwości odniesienia w `flatten.py`

Opisane wyżej w §6 — nie powtarzam tego tutaj, tylko odsyłam, żeby nikt
przeglądający „Znane problemy” jako listę tego nie przeoczył. Uwaga: to
ograniczenie *częstotliwości odniesienia*, nieodłączne i nadal obecne. Osobny
defekt nakładania się kaskady, który kiedyś istniał obok niego (wzmocnienia
pasm rozwiązywane niezależnie od siebie), jest naprawiony — zob. „Solver
wzmocnień” w §6.

### 7.5 Dwa niezależne (de)serializatory presetów

`GUI/Models/EqPreset.cs` (`System.Text.Json`) i
`CurveGen/curvegen/export.py` (Pythonowy `json`) oba czytają i zapisują
pliki, które mają być zgodne z `shared/preset_schema.json`, ale żaden
faktycznie nie waliduje względem tego schematu i nie ma wspólnego testu
sprawdzającego, że oba serializatory pozostają zgodne. Zmiana schematu w
jednym miejscu nie ma gwarancji, że zostanie wychwycona w drugim.

### 7.6 `Equalizer::m_gain` miało domyślnie `0.0f`, a nie `80%`, jak twierdził komentarz (NAPRAWIONE)

`Equalizer.h` miał kiedyś:

```cpp
float m_gain = 0.0f; // 80% volume
```

Komentarz mówił `80%` (czyli `0.8f`), ale pole było inicjalizowane na
`0.0f`, a żadna ścieżka kodu w tym repozytorium nigdy go nie ustawiała. W
połączeniu z §7.1 (etap EQ, który faktycznie uruchamiał `APOProcess`, był
nieskonfigurowanym przepustem) dostarczane APO mnożyło każdą próbkę przez
zero i wyprowadzało ciszę.

**Naprawione: wartość domyślna to teraz `1.0f`.** Jedność, a nie `0.8f`.
`0.8f` zgadzałoby się ze starym komentarzem, ale oznaczałoby, że APO po cichu
tłumi o ~1,9 dB, bez możliwości zobaczenia czy zmiany tego przez
użytkownika; każda zmiana poziomu należy do krzywej pasm albo do jawnego
preampu. `ApoProcess_AppliesTheCurveConfiguredByLockForProcess` (§7.1)
utrwala słyszalny wynik.

`ProcessBlock_ZeroGainProducesSilence` (`Equalizer/tests/test_apo_dsp.cpp`)
nadal istnieje i nadal przechodzi — przekazuje `0.0f` do
`ApoDsp::ProcessBlock()` jawnie, więc testuje matematykę wzmocnienia tej
funkcji, a nie zmienioną już wartość domyślną.

### 7.7 audiodg ładował APO, ale nigdy nie tworzył jego instancji: brak agregacji COM (NAPRAWIONE)

Znalezione w VM `eq-win` (`LIVE_TEST_PLAN.md` F17). Gdy APO było już w
prawdziwym katalogu (F15), a slot efektu strumienia urządzenia na nie
wskazywał (F16), audiodg ładował `Equalizer.dll` — a wyjście pozostawało bit
w bit nieprzetworzone (0,000 dB od bypassu, 6,14 dB brakujące do
wkompilowanej krzywej). Z APO zarówno w slocie strumienia, jak i trybu, każdy
strumień nie otwierał się z `0x80040110`.

Build diagnostyczny (`EQUALIZER_ENABLE_FILE_LOG`; loguje każde
`QueryInterface` i każde wywołanie APO) pokazał dlaczego: audiodg wywołuje
`IClassFactory::CreateInstance` z niezerowym `pUnkOuter` i `IID_IUnknown`,
czyli agreguje APO, a fabryka klas odpowiadała `CLASS_E_NOAGGREGATION`
(`0x80040110`). `Equalizer` był WRL-owym `RuntimeClass`, którego nie da się
agregować, a test jednostkowy utrwalał tę odmowę jako poprawną. Silnik
wyrzucał wtedy APO z łańcucha albo, przy APO w dwóch slotach, odrzucał
strumień.

**Naprawione:** `Equalizer` sam implementuje `IUnknown`, z delegującą
zewnętrzną twarzą i niedelegującym `InnerUnknown` (§3, „Model obiektowy
COM”); fabryka przyjmuje agregację, gdy prosi się o `IID_IUnknown`, jak
wymaga COM; klasa odpowiada też na `IAudioSystemEffects`, interfejs
znacznikowy, który implementują APO efektów systemowych. Z tym ten sam build
diagnostyczny loguje całą sekwencję silnika: zagregowane `CreateInstance`,
`QueryInterface` dla czterech interfejsów APO (wszystkie `S_OK`),
`Initialize` (56 bajtów), `IsInputFormatSupported` (44,1 kHz float,
przyjęte), `LockForProcess`, `APOProcess`, `UnlockForProcess`. Przy okazji
naprawiono dwa mniejsze błędy w `APOProcess()`: APO nie działa w miejscu
(`APO_FLAG_NONE`), więc to ono ma ustawiać `u32BufferFlags` połączenia
wyjściowego, a nigdy tego nie robiło; i czytało niezdefiniowaną zawartość
wejścia `BUFFER_SILENT` jako próbki. Teraz dla takiego bloku przepuszcza
przez EQ ciszę i oznacza wyjście jako `BUFFER_VALID`.

Utrwalone przez `ClassFactory_CreateInstance_SupportsAggregation` i
`ClassFactory_CreateInstance_AggregationMustAskForIUnknown`
(`Equalizer/tests/test_com_exports.cpp`), które zastępują test utrwalający
odmowę: sprawdzają delegowanie `AddRef`/`QueryInterface` do obiektu
zewnętrznego, tożsamość COM, to, że wewnętrzny `IUnknown` posiada czas życia,
oraz `DllCanUnloadNow()`.

### 7.8 Jedna instancja i brak wymogu zgodności wejścia z wyjściem: strumienie odrzucane i grane z złą częstotliwością (NAPRAWIONE w kodzie, 2026-12-14; jeszcze nie przeinstalowane)

Znalezione w codziennym użyciu, z APO zainstalowanym na MAYA44 USB przez
`installer/install_apo.ps1` (slot efektu strumienia `,5`): Spotify nie chciał
grać, a dźwięki powiadomień Windows trzeszczały. Ani logi audio Windows, ani
awaria niczego nie pokazały; pokazał to katalog APO. Każde inne APO na tym
urządzeniu (Equalizer APO, własne APO Windows) rejestruje
`MaxInstances = 0xFFFFFFFF` i `Flags = 0xD`; nasze rejestrowało `1` i `0`.

- **`u32MaxInstances = 1`.** Slot efektów strumienia (SFX) przetwarza każdy
  strumień przed miksem, z osobną instancją na strumień. Przy limicie jednej
  instancję dostawał tylko pierwszy strumień, a drugiego, grającego w tym
  samym czasie, nie dało się otworzyć.
- **`APO_FLAG_NONE`.** Bez `APO_FLAG_FRAMESPERSECOND_MUST_MATCH` /
  `SAMPLESPERFRAME_MUST_MATCH` silnik może połączyć wejście i wyjście o różnych
  częstotliwościach i zostawić konwersję APO. `APOProcess()` kopiuje ramka po
  ramce, więc taki strumień gra z złą częstotliwością i opróżnia bufor:
  trzaski.

**Naprawione:** brak limitu instancji, zgodna częstotliwość i rozmiar
próbki (`FRAMESPERSECOND_MUST_MATCH`, `BITSPERSAMPLE_MUST_MATCH`; bez
`APO_FLAG_INPLACE`: wyjście to osobny bufor), a `LockForProcess()` odrzuca
wyjście o innej częstotliwości. Poprawka najpierw ustawiała też
`SAMPLESPERFRAME_MUST_MATCH`, której Equalizer APO nie ma: w slocie strumienia
wejście ma kanały *strumienia*, a wyjście kanały *urządzenia*, więc każdy
strumień stereo na 4-kanałowej MAYA44 nie dawał się otworzyć (znowu Spotify;
przeglądarka, która otwiera 4 kanały urządzenia, grała; ciche strumienie
testowe: 4 kanały otwarte, 2 odrzucone). Teraz liczby kanałów mogą się różnić:
`APOProcess()` przepuszcza EQ przy liczbie kanałów wejścia do bufora
przydzielonego w `LockForProcess()`, a `ApoDsp::MapChannels()` kopiuje go na
wyjście, kanał `c` do kanału `c`, reszta cicha (strumień stereo gra na parze
przedniej, jak Windows bez wypełniania głośników). Utrwalone przez
`Registration_AllowsAnInstancePerStream_AndRequiresMatchingRateAndSampleSize`,
`LockForProcess_RefusesAnOutputAtAnotherRate_ButNotAnotherChannelCount`,
`ApoProcess_StereoIntoFourChannels_EqualisesTheFrontPair_AndSilencesTheRest`
i testy `MapChannels_*` w `test_apo_dsp.cpp`. Katalog zapisuje `regsvr32`,
więc każda zmiana działa dopiero po `uninstall_apo.ps1` i ponownym
`install_apo.ps1`.

---

## 8. System budowania

| Składnik | Narzędzie | Punkt wejścia |
|---|---|---|
| Biblioteka DSP + `eq-daemon` + `WavEqTest` + wszystkie nowe pliki wykonywalne testów | CMake ≥ 3.20 | główny `CMakeLists.txt` → `daemon/CMakeLists.txt` |
| DLL APO dla Windows | MSBuild / Visual Studio | `Equalizer.sln` |
| GUI | .NET 8 SDK | `GUI/GUI.csproj` |
| CurveGen | pip / setuptools | `CurveGen/pyproject.toml` |

Strona CMake ma opcję `EQUALIZER_BUILD_TESTS` (domyślnie `ON`), która dodaje
pliki wykonywalne testów (`dsp_tests`, `overlap_add_tests`,
`eq_pipeline_tests`, `preset_file_tests`, `band_equalizer_tests`, `apo_dsp_tests`,
`eq_state_tests`, `ipc_server_tests` albo na Windows `ipc_pipe_tests` i
`wasapi_backend_tests`, `drift_buffer_tests`) obok istniejących:

```bash
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j$(nproc)
ctest --test-dir build --output-on-failure
```

`dsp_tests` / `overlap_add_tests` / `eq_pipeline_tests` / `preset_file_tests` (rdzeń DSP),
`band_equalizer_tests` / `apo_dsp_tests` (niezależne od Windows części
`Equalizer/`) oraz `eq_state_tests` / `ipc_server_tests` /
`drift_buffer_tests` (protokół i stan demona, bufor dryfu WASAPI; na Windows
`ipc_pipe_tests` i `wasapi_backend_tests` zastępują `ipc_server_tests`)
budują się niezależnie od tego, czy zainstalowano
`libpipewire-0.3-dev` — celowo trzymano je z dala od zależności od PipeWire,
żeby nadal budowały się i działały w minimalnych środowiskach (łącznie z tym,
w którym napisano ten dokument, gdzie nie było w ogóle binarki `cmake`,
pakietu deweloperskiego PipeWire ani prawa zapisu dla menedżera pakietów;
każdy test w tym dokumencie sprawdzono bezpośrednimi wywołaniami
`g++ -std=c++17 -Wall -Wextra`, odwzorowującymi dokładnie to, co deklarują
powyższe cele CMake, a nie założono na podstawie lektury plików CMake).

Dwa kolejne pliki wykonywalne testów są w `Equalizer/tests/` jako
samodzielne projekty Visual Studio (`EqualizerRegistryUtilTests.vcxproj`,
`EqualizerComExportsTests.vcxproj`, oba dodane do `Equalizer.sln`), a nie w
buildzie CMake, bo potrzebują prawdziwych nagłówków COM/rejestru Win32, które
nie istnieją poza Windows. Żadnego z nich nie dało się skompilować ani
uruchomić w środowisku, które je napisało — zbuduj je i uruchom w Visual
Studio, żeby potwierdzić, że przechodzą. Co każdy z nich pokrywa, opisuje §9.

Statyczna biblioteka `dsp` kompiluje teraz też `kiss_fft.c`/`kiss_fftr.c` z
`Equalizer/kissfft-131.2.0` (dołączone, BSD-3-Clause) — zob. §2.3. Naprawione
przy tej samej okazji: `WavEqTest` (`Tools/WavEqTest.cpp`) używa
`BandEqualizer` (`Equalizer/BandEqualizer.{h,cpp}`), ale ten plik źródłowy
nigdy nie został faktycznie dodany do celu CMake `WavEqTest`, więc narzędzie
nigdy nie mogło się zlinkować w buildzie innym niż Windows
(`undefined reference to BandEqualizer::BandEqualizer()`) — wcześniej
istniejąca luka, niezwiązana z podpięciem kissfft, znaleziona przy ponownej
weryfikacji pełnego buildu po jego dodaniu. `BandEqualizer.cpp` jest teraz
częścią celu `WavEqTest`.

---

## 9. Strategia testów: co jest pokryte, a co nie

### Pokryte

| Obszar | Plik(i) | Co sprawdza |
|---|---|---|
| Matematyka biquada | `DSP/tests/test_biquad.cpp` | Tożsamość jedności/przepustu 0 dB, dokładność wzmocnienia RBJ w częstotliwości środkowej (tolerancja liniowa ±0,1–0,15), izolacja stanu między kanałami, czyszczenie stanu sprzężenia przez `Reset()` |
| Kaskada 10 pasm | `DSP/tests/test_biquad.cpp` | Przepust nieprzygotowanej instancji (przyczyna źródłowa z §7.1), przepust przy wszystkich wzmocnieniach zerowych, podbicie jednego pasma, równoważność w miejscu i poza miejscem |
| Przekazywanie wzmocnień RT/nie-RT | `daemon/tests/test_eq_state.cpp` | Stan domyślny, semantyka flagi dirty, jednokrotne konsumowanie, brak synchronizacji `pending_gains`/`current_gains` (§4.1) |
| Silnik listy filtrów | `DSP/tests/test_filter_bank.cpp` | Każdy typ próbka po próbce względem `BiQuad.cpp` Equalizer APO przy 48/96/192 kHz; LP/HP -3,01 dB, BP 0 dB, głęboki notch i płaski all-pass przy Fc; wzmocnienie ignorowane przez typy przepustowe; HP 20 Hz dokładny przy 192 kHz; zgodność z `Equalizer10Band` do jego zaokrągleń float; PK + LSC + HSC zmierzone względem modelu CurveGen z dokładnością 0,02 dB; wyłączone filtry, odrzucenie całej listy przy złym wpisie, 128 filtrów, pusta lista, przeprojektowanie po ponownym `Prepare()`, niezależność kanałów |
| Protokół IPC | `daemon/tests/test_ipc_server.cpp` | `set_filters` (poprawna lista, pusta lista, każdy przypadek złego filtra), `set_bands` (poprawne i o złej długości), `set_preamp`, `set_enabled`, `get_state`, `load_preset` (dokumentuje zaślepkę), nieznane polecenie, pusta linia — wszystko przez prawdziwe gniazdo Unix |
| Metody pomiaru (MLS, szum H1) | `CurveGen/tests/test_excitation.py` | MLS to +/-1 z deltą jako kołową autokorelacją, dokładna skala i opóźnienie na czystym opóźnieniu, odzyskanie znanego pomieszczenia-biquada do <0,5 dB, minimum 2 okresów; H1 z szumem różowym i białym odzyskuje pomieszczenie do <0,5 dB ze zniesioną barwą szumu, bezwzględne wzmocnienie, koherencja >0,99 na czysto i <0,5 zakopana w szumie; nachylenie różowego −3 dB/okt.; ziarna powtarzalne; sweep, MLS i szum zgodne w granicach 0,5 dB, 40 Hz–16 kHz |
| Pomiar WAV/PSD/FFT | `CurveGen/tests/test_measurement.py` | Normalizacja PCM (int16/int32/uint8/float32/float64), dokładność częstotliwości szczytu dla ścieżek Welch-PSD i FFT-IR, wybór kanału mono/stereo łącznie z zawijaniem modulo, wygładzanie ułamkowooktawowe (bezpieczeństwo prążka DC, wygładzanie pików, wrażliwość na ułamek) |
| Kanały i eksport wielokanałowy | `CurveGen/tests/test_channels.py`, `CurveGen/tests/test_eqapo_multichannel.py`, `CurveGen/tests/test_cli_channels.py` | Tabela układów względem udokumentowanych skrótów Equalizer APO (łącznie z `LFE` zamiast `SUB`, mono na `C`, numeryczny fallback), parsowanie specyfikacji kanałów (przecinek/spacja, `all`, numery od 1, kolejność, duplikaty i każda ścieżka odrzucenia), walidacja `ChannelCurve`/`MultiChannelCurve` i wspólny preamp najgorszego przypadku, matematyka przesunięć poziomu (tylko cięcia, nigdy podbicia). Testy eksportu utrwalają dwie własności kolejności — globalny preamp przed pierwszym `Channel:`, końcowe `Channel: all` — plus numerację filtrów w kanałach i przycięcie poziomu wewnątrz bloku. Testy CLI przepuszczają dwa *różne* syntetyczne pomieszczenia (mod 70 Hz po lewej, dołek 3 kHz po prawej) przez obie formy wejścia i oba tryby solvera, sprawdzając, że właściwy filtr ląduje na właściwym głośniku i że oba kanały nie dostają tej samej krzywej. |
| Solver parametryczny (dowolne Fc/Q/gain) | `CurveGen/tests/test_parametric.py`, `CurveGen/tests/test_cli_parametric.py` | Przypadek akceptacyjny z issue #4 (+10 dB przy 90 Hz Q 6: sąsiedzi zaburzeni <1 dB, a stała siatka ma ten sam przypadek *oblać*), odzyskanie pomieszczenia z czterema defektami do <1 dB z filtrem o poprawnym znaku przy każdym defekcie, pokonanie stałej siatki w jej najlepszym przypadku i przy szerokim nachyleniu, zgodność z ograniczeniami wzmocnienia/Q/częstotliwości, budżet filtrów, kolejność, niedodatni preamp, zdegenerowane ścieżki zerowego budżetu i płaskiego pomieszczenia, Harman przechylający dostarczoną krzywą oraz scalanie pokrywających się filtrów. Testy CLI przechodzą przez prawdziwy argparse od początku do końca na odpowiedzi impulsowej w postaci zamkniętej i sprawdzają Fc/Q/gain każdego filtra w wyemitowanej konfiguracji Equalizer APO, plus to, że pominięcie `--mode` daje bajt w bajt to samo co `--mode parametric` (domyślne od 2026-11-28), a `--mode graphic` to dawne wyjście dziesięciopasmowe bez zmian. |
| Ograniczenia z akustyki pomieszczeń (opcjonalne) | `CurveGen/tests/test_transition.py`, `CurveGen/tests/test_target_sources.py` | Syntetyczne pomieszczenie z wieloma miejscami (jeden głośnik, mody o Q 3-7, odbicia inne w każdym z pięciu miejsc): z `transition_hz` żaden filtr powyżej jednooktawowego przejścia nie przekracza Q 2 ani +3 dB, pułapy zmieniają się płynnie i nie ruszają niczego poniżej częstotliwości przejściowej, pozostałe miejsca kończą bliżej płaskiej powyżej 300 Hz niż bez ograniczenia, a dopasowane miejsce zachowuje korekcję niskich częstotliwości, podbicie półki wysokotonowej jest ograniczone; po wyłączeniu parametrami optymalizatora są samo Q i wzmocnienie. Pomijanie wycięć w trybie parametrycznym zostawia wycięcie -20 dB w spokoju i nadal koryguje resztę (biblioteka, `autoeq` i `eqapo`). Wygładzanie `var` dopasowuje mod o Q 7, który 1/3 oktawy dopasowuje filtrem o Q 3,5, a domyślne zostaje 1/3. Wartości celu Harman w granicach 1 dB od krzywej wytrenowanych słuchaczy Olive'a i in. 2013 (Toole rys. 12.7) i podane źródło. |
| Typy filtrów i składnia Filter Equalizer APO | `CurveGen/tests/test_filters.py` | Kształty nowych biquadów przy 44,1–192 kHz, Q Butterwortha i LP/HP 12–48 dB/okt. względem analogowej charakterystyki Butterwortha, półki narożne (wzmocnienie po obu stronach, połowa wzmocnienia w przesuniętym środku, zamiana S/Q w obie strony, odrzucenie za Nyquistem), złe nachylenia, każda reguła `parse_eqapo_filter` (aliasy, domyślne Q, `Q 0`, pisownie półek, BW Oct przy danej częstotliwości, reguła tysięcy, odrzucenia), zapisywane pisownie APO, projekt ze wszystkimi typami odczytany z powrotem przez `loopback.parse_eqapo` do 0,01 dB, `engine_filters` rozwijające się tylko do typów silnika i sumujące się do odpowiedzi projektu |
| Import konfiguracji | `CurveGen/tests/test_eqapo_import.py` | Wyrenderowany projekt ze wszystkimi warstwami i typami filtrów wczytany z powrotem (do 1e-6 dB względem modelu `loopback.parse_eqapo`, 0,01 dB względem źródła), eksport z REW w cp1252 (nagłówek, `None`, `Modal`, `LS 6dB`, `OFF`, `BW Oct`, `8.000` = 8 kHz), `Channel:` odrzucane bez `--channel` i łańcuch każdego kanału z nim, linie `GraphicEQ` sumowane dokładnie, `Include:` śledzone i cykl odrzucany, każde nieobsługiwane polecenie i zła wartość odrzucające cały plik z numerem linii i nietkniętym projektem, `BW Oct` przy częstotliwości projektu, dodawanie a `--replace` oraz CLI (podsumowanie raportu, wyjścia, kody wyjścia) |
| Warstwowy projekt EQ | `CurveGen/tests/test_layers.py` | Zestawy pasm ISO i ich wartości stałego Q, PK identyczny z `response.py`, półki RBJ (pełne wzmocnienie z jednej strony, połowa przy Fc), walidacja filtrów i projektów, przejście tam i z powrotem z zachowaniem nieznanych kluczy, suma warstw i automatyczny preamp, wyłączone warstwy/filtry, przełączenie zestawu pasm z zachowaniem kształtu, pomijanie pasm przy Nyquiście i 0 dB, tekst dla APO (bez Fc z trzema miejscami po przecinku, postać `LSC`, Preamp na początku, `OFF`), odczytanie go z powrotem przez `loopback.parse_eqapo` z półkami zgodnymi z modelem do 0,01 dB, `autoeq` dopasowujący znane pomieszczenie (przewidywane RMS < 0,3× zmierzonego), ponowne dopasowanie zachowujące warstwy użytkownika, `layers --bands` oraz płaskie pomieszczenie zapisujące płaską konfigurację z kodem wyjścia 0 |
| Auto-EQ jako FIR | `CurveGen/tests/test_autoeq_fir.py` | `--mode hybrid` (do 2026-12-10 `fir`): najwyżej 4 dzwony o Q 0,4-1,4 plus reszta; przez silnik (filtry, potem FIR) pomieszczenie z trzema wąskimi modami w 0,09 dB od płaskiego, gdzie same te dzwony zostawiają 4,55; reszta w granicach `max_gain`, wygaszona do 0 na końcach i nieobecna powyżej `--fir-max-hz`; FIR silnika niesie zsumowane warstwę krzywej i resztę; konfiguracja Equalizer APO (dwie linie `GraphicEQ:`) odczytana przez `parse_eqapo` zgodna z modelem projektu do 0,02 dB; ponowne dopasowanie w trybie parametrycznym usuwające resztę; walidacja; CLI zapisujące projekt, konfigurację i preset |
| Matematyka krzywej korekcji | `CurveGen/tests/test_flatten.py` | Płaskie wejście/zerowa korekcja, odwrócenie podbicia, samoznoszenie przy 1 kHz zmierzone na *dostarczonej* odpowiedzi (§6), obcinanie, znak automatycznego preampu, mieszanie z Harmanem, dowolna liczba pasm. Plus `TestCascadeSolver`: pomieszczenie w postaci zamkniętej (dwa filtry szczytowe w środkach pasm) skorygowane do <0,5 dB w najgorszym przypadku, stosunek reszt kaskadowej i punktowej, już płaskie pasmo nieuszkodzone przez dużą korekcję sąsiada, zgodność z ograniczeniami, zgodność z punktowym, gdy pasma są zbyt daleko, by się nakładać, zachowanie przy szerokopasmowym nachyleniu i ograniczenie rzadkich pasm. Kilka testów celowo sprawdza *błędne* odpowiedzi starego solvera, żeby defekt pozostał utrwalony. |
| Serializacja presetów | `CurveGen/tests/test_export.py` | Przejście tam i z powrotem, błędy niezgodności schematu, tworzenie katalogów |
| Rejestr loaderów pomiarów | `CurveGen/tests/test_loaders.py` | Autowykrywanie rozszerzenia (łącznie z wielkimi literami), jawne nadpisanie formatu, fallback `wav` dla nierozpoznanych rozszerzeń, kierowanie flagi `--ir`, komunikat błędu nieznanego formatu, semantyka rejestracji/nadpisania |
| Raport wizualizacji (ewaluacja biquada + budowa 4 etapów + rysowanie) | `CurveGen/tests/test_visualize.py`, `CurveGen/tests/test_cli_visualize.py` | Dokładny przepust przy wzmocnieniu 0 dB, odpowiedź jednego pasma równa jego własnemu wzmocnieniu w jego własnej częstotliwości środkowej (niezależnie od Q), addytywność w dB kaskadowych pasm, granice/monotoniczność `synthetic_freq_grid`, `build_report` z etapem 4 i bez, arytmetyka oczekiwanego wyjścia wobec ręcznego przeliczenia, faktycznie narysowany PNG (z etapem 4 i bez) przez backend `Agg` matplotlib, CLI od początku do końca na syntetycznych WAV |
| Parser pliku presetu (APO) | `DSP/tests/test_preset_file.cpp` | Wersje 1 i 2 wczytane jako filtry silnika (typy, wartości domyślne, listy kanałów na maski, wzmocnienia, częstotliwość i współczynniki FIR), nieznane klucze pominięte, BOM, każde ograniczenie schematu i błąd typu odrzucone ze ścieżką i bez zmiany wyniku, ścisły JSON (gramatyka liczb, sekwencje i surogaty, powtórzone klucze, dane po końcu, głębokość zagnieżdżenia), liczby niezależne od locale |
| Partycjonowany splot FFT (działający etap FIR) | `DSP/tests/test_partitioned_convolver.cpp` | Zgodny ze splotem bezpośrednim opóźnionym o `B − 1` przy długościach 1, B−1, B, B+1, 3B+7, 2000 i 20000 (20000 współczynników na B=256: 2,7e-7 względnie) przy dowolnym podziale na porcje, trzy kanały w miejscu, zgodny z `OverlapAdd` na filtrze 4096 współczynników, odrzucone filtry zostawiają stary, podmiana długiego na krótki nie zostawia ogona, `Reset()` zachowuje filtr |
| Splot blokowy FFT | `DSP/tests/test_overlap_add.cpp` | Walidacja parametrów, `fftSize` zawsze `{2,3,5}`-gładki, opóźnienie == `blockSize − 1` dokładnie, zgodność z bezpośrednim splotem w dziedzinie czasu (jedno wywołanie i dowolne niewyrównane do bloku rozmiary wywołań), niezależność kanałów, `Reset()` czyści przeniesiony ogon, podmiana filtra w locie wpływa tylko na jeszcze nieobliczone bloki |
| Eksport konfiguracji Equalizer APO | `CurveGen/tests/test_eqapo_export.py`, `CurveGen/tests/test_cli_eqapo.py` | Format linii preampu/filtrów przechodzi tam i z powrotem przez parser regex, użyty typ filtra `PK`, numeracja filtrów od 1 po kolei, domyślna i własna lista pasm, Q skalarne i na pasmo, walidacja parametrów, podpolecenie CLI `eqapo` od początku do końca na syntetycznym WAV oraz zgodność `eqapo` i `measure` co do wzmocnień/preampu (wspólny potok `_analyse()`) |
| Połączony potok FIR+IIR | `DSP/tests/test_eq_pipeline.cpp` | Kierowanie tylko-IIR/tylko-FIR/oba/żadne zgodne z tabelą priorytetów (§2.4) bajt w bajt względem samodzielnych instancji wzorcowych `Equalizer10Band`/`PartitionedConvolver`, przepust nieprzygotowanej instancji, wszystkie wzmocnienia zerowe zostawiają IIR nieaktywne, odrzucenie zbyt długich współczynników, `Reset()` zachowuje flagi aktywności, `Prepare()` resetuje FIR, ale zachowuje IIR (łącznie z subtelnością nieaktualnych współczynników po zmianie częstotliwości) |
| DSP bloku w APO (wzmocnienie/EQ/obcinanie) | `Equalizer/tests/test_apo_dsp.cpp` | Brak działania przy zerze ramek, przepust przy jednostkowym wzmocnieniu, wzmocnienie stosowane przed obcinaniem, zerowe wzmocnienie daje ciszę (§7.6), obcinanie dodatniego i ujemnego przekroczenia zakresu, równoważność w miejscu i poza miejscem, liczenie ramek przy wielu kanałach. Na każdej platformie (buduje się i działa bez Windows) — to `ApoDsp::ProcessBlock()`, wydzielone z `Equalizer::APOProcess()` właśnie po to, żeby to umożliwić. |
| Domyślna krzywa `BandEqualizer` | `Equalizer/tests/test_band_equalizer.cpp` | Domyślna liczba/środki/kolejność 10 pasm, przejście tam i z powrotem get/set wzmocnienia, indeks spoza zakresu nic nie robi (a nie wysypuje się), zmiana pasma nie przecieka do częstotliwości środkowej sąsiednich pasm. Na każdej platformie. |
| Backend WASAPI demona | `daemon/tests/test_wasapi_backend.cpp` (tylko Windows) | Dopasowanie nazw urządzeń na sztucznej liście (dokładna nazwa wygrywa, jednoznaczny fragment pasuje, niejednoznaczny i brakujący to błędy), `ListDevices()` na prawdziwej maszynie, `Open()` z nieistniejącym urządzeniem zwraca `false`, a `Close()` po nim jest bezpieczne, fabryka. Nie otwiera żadnego strumienia. |
| Bufor dryfu zegarów | `daemon/tests/test_drift_buffer.cpp` | Napełnianie do celu, stan ustalony, szybkie źródło przycinane do celu (overrun policzony), wolne wyczerpujące bufor (cisza, underrun policzony przy następnym zapisie), źródło, które przestaje grać, liczone jako bezczynne, nie underrun, `Reset()` |
| IPC przez potok nazwany | `daemon/tests/test_ipc_pipe.cpp` (tylko Windows) | Wymiana komunikatów, trzech klientów naraz, drugi serwer odrzucony, `Stop()` z bezczynnymi klientami w mniej niż 2 s, limit linii 4 MiB (odpowiedź czytelna po zamknięciu przez serwer), 20 ponownych połączeń |
| Pomocnicze funkcje rejestru stojące za rejestracją APO | `Equalizer/tests/test_registry_util.cpp` (tylko Windows, `EqualizerRegistryUtilTests.vcxproj`) | Format `GuidToString`, przejście tam i z powrotem wartości string/DWORD, idempotentne usuwanie drzewa, przejście tam i z powrotem rejestracji/wyrejestrowania wpisu katalogu APO ze wszystkimi dwunastoma wartościami wpisu (łącznie z `APOInterface<i>`) — wszystkie zapisy na kluczu roboczym w `HKEY_CURRENT_USER`, nigdy na prawdziwych ścieżkach `HKEY_LOCAL_MACHINE`. Jedna kontrola tylko do odczytu na prawdziwym HKLM: czy `RegistryUtil::kApoCatalogKey` to miejsce, w którym maszyna uruchamiająca test wymienia swoje APO. Przez długi czas nie było (`LIVE_TEST_PLAN.md` F15), a testy na kluczu roboczym nie mogły tego zobaczyć, bo przyjmują lokalizację jako argument. |
| Punkty wejścia COM + bezpośrednie wywołania `APOProcess()` | `Equalizer/tests/test_com_exports.cpp` (tylko Windows, `EqualizerComExportsTests.vcxproj`) | Dopasowanie CLSID w `DllGetClassObject`, `IClassFactory::CreateInstance` (agregacja COM tak, jak robi to audiodg, §7.7; daje działający `IAudioProcessingObjectRT`), `DllCanUnloadNow` śledzi liczenie referencji `LockServer` oraz `APOProcess()` wywoływane bezpośrednio z prawdziwymi strukturami `APO_CONNECTION_PROPERTY` (zachowanie wzmocnienia i obcinania łącznie z przypadkiem ciszy z §7.6, brak działania przy zerze połączeń wejściowych, brak działania przy zerze ramek) oraz plik presetu (§3): wczytany przy blokadzie na krzywą domyślną, brak pliku zostawia domyślną, zmiana podczas blokady zastosowana bez kolejnej blokady, filtry i wzmocnienia osobne dla kanałów, wersja 1, FIR opóźniony o swój blok 255 ramek i `GetLatency()`, które to mówi, FIR dla innej częstotliwości odrzucony oraz 40 przepisań pliku, podczas gdy inny wątek wywołuje `APOProcess()`, bez wartości nieskończonych i z pełną długością. Celowo pomija same `DllRegisterServer`/`DllUnregisterServer` (prawdziwe zapisy do `HKLM`, wymagają administratora — zob. `LOCAL_TEST_GUIDE.md`). Zbudowane i uruchomione z MSVC na hoście Windows (`CLAUDE.md`). |

Uruchomienie wszystkiego:

```bash
# C++ (z katalogu skonfigurowanego buildu CMake)
ctest --output-on-failure
# — albo, bez CMake, skompiluj i zlinkuj każdy plik .cpp testu bezpośrednio
#   ze źródłami, których potrzebuje (dokładne wywołanie g++ użyte do
#   sprawdzenia go w tym środowisku podaje komentarz na początku każdego pliku)

# Python
cd CurveGen && pip install -e ".[dev]" && pytest tests/ -v
```

### Niepokryte (i dlaczego)

- **`Equalizer::LockForProcess()`** — zbudowanie sztucznego
  `IAudioMediaType`/`WAVEFORMATEX`, żeby sprawdzić negocjację formatu,
  wymagałoby znacznie większej powierzchni atrap COM niż podejście z
  bezpośrednim wywołaniem użyte dla `APOProcess()` (`test_com_exports.cpp`
  wywołuje `APOProcess()` bezpośrednio, całkowicie omijając
  `LockForProcess()` — `m_channels` po prostu wraca do domyślnej gałęzi 2).
  Oznacza to, że faktyczna sekwencja wywołań `Prepare()`/`SetBandsPeaking()`
  w `LockForProcess()` i ścieżka prawdziwego `WAVEFORMATEX` są nadal
  nieprzetestowane. Rozsądny kolejny krok, jeśli to ma znaczenie: minimalna
  zaślepka `IAudioMediaType` zwracająca stały `WAVEFORMATEX`.
- **`DllRegisterServer` / `DllUnregisterServer`** (`ComExports.cpp`) —
  przechodzą do prawdziwych zapisów w `HKEY_LOCAL_MACHINE` i wymagają praw
  administratora; logika rejestru, od której zależą (`RegistryUtil.cpp`),
  jest zamiast tego testowana jednostkowo na kluczu roboczym w
  `HKEY_CURRENT_USER` (`test_registry_util.cpp`), ale same te dwa punkty
  wejścia są nadal sprawdzane tylko ręcznie przez `regsvr32` według
  `LOCAL_TEST_GUIDE.md`.
- **`pipewire_backend.cpp`** — wymaga działającego grafu PipeWire (albo
  przynajmniej `libpipewire-0.3-dev` do kompilacji); nieprzetestowany tutaj z
  tego samego powodu, z którego demona nie dało się zbudować od początku do
  końca w tym środowisku.
- **`coreaudio_backend.h`** — dla macOS nie istnieje żadne źródło backendu
  do przetestowania (§7.3).
- **GUI** (`GUI/`) — w środowisku, w którym to napisano, nie było .NET SDK,
  a nie istnieje żaden projekt testów GUI do rozszerzenia. Logika ViewModel
  (dławienie, ograniczanie, przejście presetów tam i z powrotem) to rozsądny
  kolejny cel, jeśli doda się projekt testów.
- **Drugi format pliku pomiarowego** — `curvegen/loaders.py` ma
  zaimplementowany tylko punkt rozszerzenia (§6.2); żaden drugi format nie
  jest jeszcze zarejestrowany ani przetestowany, bo jego dokładny układ nie
  był znany, gdy to pisano.
- **Wyjście `visualize` wobec prawdziwego pomiaru akustycznego albo
  prawdziwego audio z Equalizer APO / eq-daemon** — sprawdzone tylko na
  syntetycznych WAV w tym sandboksie (§6.1); matematyka biquada to
  bezpośredni port `DSP/Biquad.cpp`, co jest najbliższym dostępnym
  zamiennikiem takiego testu sprzętowego od początku do końca.
- **`Tools/WavEqTest.cpp`** — to CLI do ręcznej inspekcji, a nie coś z
  asercjami zaliczone/niezaliczone; nadal przydatne jako szybka kontrola od
  początku do końca (`WavEqTest in.wav out.wav`) i tak jest używane przy
  ręcznych testach w stylu `LOCAL_TEST_GUIDE.md`, ale nie jest częścią
  automatycznego zestawu. Jego wyjście FIR+IIR zostało jednak niezależnie
  sprawdzone krzyżowo poza własnymi testami i narzędziami tego repozytorium —
  względem napisanych od zera wzorcowych implementacji w NumPy/SciPy (splot
  liniowy i samodzielna rekursja biquada RBJ w dziedzinie czasu)
  uruchomionych na wyjściu WAV prawdziwej skompilowanej binarki; maks. błąd
  ~1e-4, zgodny z precyzją float32.
- **Silnik FIR zintegrowany z działającym łańcuchem sygnałowym** —
  pokryty przez `DSP/tests/test_partitioned_convolver.cpp` (a dla silnika
  wzorcowego przez `DSP/tests/test_overlap_add.cpp`) pod kątem
  poprawności i bezpieczeństwa RT samego silnika oraz przez
  `DSP/tests/test_eq_pipeline.cpp` pod kątem połączenia z `Equalizer10Band`
  wewnątrz `EqPipeline` (§2.4). Nadal niepokryte: nic na poziomie
  jednostkowym. `EqPipeline` działa teraz w callbacku PipeWire (zmierzony w
  działającym grafie, `LIVE_TEST_PLAN.md` L5), w APO dla Windows (L4) i w
  backendzie WASAPI (jeszcze niezmierzony, L7); CoreAudio nie ma backendu
  (§4.3).
- **Sam Equalizer APO** — wyjście `eq-curvegen eqapo` sprawdzono względem
  formatu dokumentowanego przez Equalizer APO i względem ręcznie napisanego
  parsera testowego, ale nie przepuszczono go przez faktyczną instalację
  Equalizer APO w tym środowisku (brak tu Windows). Traktuj wygenerowaną
  konfigurację jako poprawną formatowo i spójną z potokiem, a nie jako
  potwierdzoną w działaniu z prawdziwą aplikacją, dopóki ktoś nie zrobi tej
  kontroli na prawdziwym sprzęcie Windows.

---

*Ten dokument opisuje kod według stanu z commitu, w którym go dodano. Jeśli
naprawisz §7.1–§7.3, zaktualizuj ten plik w tej samej zmianie — po to
właśnie trzyma się go obok kodu, a nie w PDF-ie pracy dyplomowej.*
