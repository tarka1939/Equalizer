# ARCHITEKTURA SYSTEMU

## Przegląd modułów

System składa się z czterech modułów rozwijanych w jednym, publicznie
dostępnym repozytorium [@equalizer_repo] (rysunek 5.1). Stan opisany w pracy
oznaczono w nim tagiem `praca-inzynierska`. Odpowiedzialności modułów są rozdzielone tak, aby każdy dało się
zbudować i przetestować niezależnie:

- **Rdzeń DSP** (`DSP/`, C++17) - biblioteka statyczna bez zależności od
  systemu operacyjnego: na wejściu i wyjściu ma wyłącznie bufory próbek.
  Zawiera silnik IIR `FilterBank`, silnik FIR `PartitionedConvolver`, łączący
  je potok `EqPipeline` oraz ścisły parser plików presetów `PresetFile`.
- **Hosty czasu rzeczywistego**: własne APO dla Windows (`Equalizer/`,
  biblioteka `Equalizer.dll` ładowana przez proces `audiodg.exe`) oraz demon
  `eq-daemon` (`daemon/`) z backendem PipeWire (Linux) lub WASAPI (Windows) i
  serwerem protokołu sterującego. Oba hosty są niezależne - nie dzielą
  procesu, stanu ani kanału komunikacji - i oba linkują ten sam rdzeń DSP.
- **CurveGen** (`CurveGen/`, Python) - pomiar, analiza, generowanie korekcji,
  eksport i narzędzia testów na żywo; dostępny jako polecenie `eq-curvegen` i
  zestaw skryptów.
- **GUI** (`GUI/`, C#/Avalonia) - klient umożliwiający uruchomienie narzędzi
  CurveGen z przystępnego interfejsu, rysuje ich raporty i steruje demonem; sam nie zawiera kodu DSP.

![Rys. 5.1. Moduły systemu i przepływ danych między nimi](figures/out/diagram_architektura.png){width=100%}

Zewnętrznym elementem architektury jest Equalizer APO. CurveGen potrafi zapisać
korekcję w jego formacie, a jego dokładnie znane reguły interpretacji
konfiguracji posłużyły jako niezależny wzorzec: jeśli krzywa zastosowana przez
Equalizer APO zgadza się z modelem CurveGen, to poprawność matematyki krzywych
jest oddzielona od poprawności własnych silników projektu. Pozwoliło to
weryfikować oba zagadnienia osobno (rozdział 7).

## Pętla korekcji

Rysunek 5.2 przedstawia pętlę akustycznego sprzężenia zwrotnego realizowaną
przez system. Kolejne kroki odpowiadają wymaganiom WF1-WF5:

![Rys. 5.2. Pętla korekcji z akustycznym sprzężeniem zwrotnym](figures/out/diagram_petla.png){width=100%}

1. **Pomiar.** Narzędzie `livetest.py capture` odtwarza sygnał testowy na
   wybranym wyjściu i nagrywa wybrane wejście. Przed sygnałem nagrywa 2 s
   ciszy. Dla MLS i szumu przesunięcie zegara między przetwornikiem a mikrofonem jest
   mierzone i usuwany przed dekonwolucją, a podejście przesterowane,
   zagłuszone głośnym zdarzeniem lub z przeskokiem w nagraniu jest odtwarzane
   ponownie (do trzech razy). Wynikiem jest odpowiedź impulsowa w pliku WAV,
   plik `*.snr.json` z widmami tła i sygnału oraz oba nagrania (odtworzone i
   zarejestrowane).
2. **Analiza.** Odpowiedź impulsowa jest okienkowana i transformowana,
   charakterystyka wygładzana, odnoszona do 1 kHz, a pasmo, w którym korekcja
   ma sens, wyznaczane z poziomu (spadek głośnika) i ze stosunku sygnału do
   szumu; użytkownik może je dodatkowo zawęzić do wybranego zakresu korekcji
   (np. 20-300 Hz), poza którym korekcja wynosi 0 dB.
3. **Generowanie.** Solver wybrany przez użytkownika (graficzny albo jeden z
   czterech trybów auto-EQ: parametryczny, hybrydowy, FIR, odwrotność)
   wyznacza filtry, punkty krzywej realizowane jako minimalnofazowy FIR albo
   jedno i drugie, a model przewiduje charakterystykę po korekcji jako sumę
   zmierzonej charakterystyki i odpowiedzi korekcji (w decybelach).
   Automatyczny preamp jest równy minus największemu podbiciu sumy warstw
   korekcji.
4. **Zastosowanie.** Ta sama korekcja może trafić do trzech silników: do
   demona przez protokół sterujący (`set_filters`, `set_fir`), do własnego APO
   przez plik presetu albo do Equalizer APO przez plik konfiguracyjny
   dołączany do `config.txt`.
5. **Weryfikacja.** Ponowny pomiar jest porównywany z pomiarem „przed” i z
   przewidywaniem; raport podaje odchylenie RMS względem krzywej docelowej i
   błąd modelu. Podstawowa jest ocena pasmowa: odchylenie charakterystyki
   wygładzonej do 1/3 oktawy w ośmiu punktach co oktawę od 125 Hz do 16 kHz,
   względem poziomu przy 1 kHz. Obok niej raport podaje informacyjnie ocenę
   gęstą: tę samą miarę liczoną na charakterystyce wygładzonej do 1/6 oktawy
   w punktach co 1/6 oktawy, od 100 Hz do górnej granicy pasma głośnika,
   względem średniego poziomu. Gęsta siatka widzi wąskie piki i dołki leżące
   między punktami oceny pasmowej, których ta ostatnia nie zauważa.
6. **Dopracowanie.** Kolejne przejście mierzy tor z już działającą korekcją
   i dokłada następną; użytkownik może też ręcznie edytować warstwy.

## Format presetu

Wspólnym językiem modułów jest preset JSON opisany schematem JSON Schema
(`shared/preset_schema.json`). Istnieją dwie wersje:

- **wersja 1** - dokładnie 10 pasm graficznych (częstotliwość i wzmocnienie),
  wspólna dobroć i preamp; odpowiada poleceniu `set_bands`;
- **wersja 2** - lista do 128 filtrów, każdy z typem (PK, LSC, HSC, LP, HP, BP,
  NO, AP), częstotliwością, dobrocią, wzmocnieniem, flagą włączenia i
  opcjonalną listą kanałów; do tego wzmocnienia kanałów (do 8) oraz opcjonalny
  filtr FIR (`"fir": {"sample_rate", "taps"}`, do 65 536 współczynników).

Współczynniki FIR nie niosą informacji o częstotliwości próbkowania, a są
poprawne tylko dla tej, dla której je zaprojektowano. Dlatego preset zapisuje
ją jawnie, a każdy odbiorca (demon, APO, `eq-curvegen send`, GUI) odrzuca FIR
przeznaczony dla innej częstotliwości niż bieżąca częstotliwość strumienia.
Przykładowy preset zawiera [załącznik B](#zalacznik-b).

## Protokół sterujący demona

Demon udostępnia protokół JSON-line: każde polecenie i każda odpowiedź to
jeden obiekt JSON w jednej linii zakończonej znakiem nowej linii. Transportem
jest gniazdo domeny Unix (`/tmp/eq-daemon.sock`) w Linuksie i potok nazwany
`\\.\pipe\eq-daemon` w Windows. Polecenia przedstawia tabela 5.1, a pełny opis -
[załącznik A](#zalacznik-a).

| Polecenie | Działanie |
|---|---------|
| `set_bands` | ustawia 10 wzmocnień graficznych (krzywa w wersji 1) |
| `set_filters` | zastępuje krzywą listą do 128 filtrów, z maskami kanałów i wzmocnieniami kanałów |
| `set_preamp` | ustawia wzmocnienie wstępne [dB] |
| `set_enabled` | włącza lub wyłącza przetwarzanie (obejście) |
| `set_fir` | instaluje współczynniki FIR, opcjonalnie z częstotliwością projektową |
| `clear_fir` | wyłącza etap FIR |
| `get_state` | zwraca pełny stan: krzywą, preamp, częstotliwość, FIR, liczniki bufora |

: Tabela 5.1. Polecenia protokołu sterującego eq-daemon

`set_bands` i `set_filters` są dwoma sposobami ustawienia jednej krzywej IIR,
a nie dwoma kolejnymi etapami: obowiązuje polecenie wysłane jako ostatnie, a
`get_state` podaje, które to było. Lista filtrów z jakimkolwiek błędnym wpisem
jest odrzucana w całości, więc krzywa nigdy nie zostaje zastosowana w połowie.

Bezpieczeństwo kanału sterującego zapewniają mechanizmy systemowe: gniazdo
Unix jest plikiem z uprawnieniami użytkownika, a potok nazwany odrzuca
klientów zdalnych (`PIPE_REJECT_REMOTE_CLIENTS`), ma listę kontroli dostępu
ograniczoną do użytkownika demona i konta SYSTEM, a pierwsza instancja jest
tworzona z flagą `FILE_FLAG_FIRST_PIPE_INSTANCE`, dzięki czemu drugi demon nie
może przejąć nazwy.

## Model współbieżności

Wymaganie WN1 (brak alokacji i blokad w wątku audio) zostało zrealizowane
jednym wzorcem stosowanym w całym kodzie: **podwójnym buforem z atomowym
indeksem** (rysunek 5.3). Wątek sterujący (nie-RT) projektuje nowy zestaw
współczynników w slocie, którego wątek audio nie czyta, a następnie publikuje
go jednym zapisem atomowym indeksu z semantyką *release*. Wątek audio odczytuje
indeks raz na bufor z semantyką *acquire* i przetwarza cały bufor jednym,
spójnym zestawem współczynników. Kosztowne operacje - funkcje
trygonometryczne, FFT widma filtru, alokacje - odbywają się wyłącznie w wątku
sterującym.

![Rys. 5.3. Przekazywanie konfiguracji między wątkami (u góry) i tor sygnału w każdym hoście (u dołu)](figures/out/diagram_rt.png){width=100%}

Każdy host ma trzy rodzaje wątków: wątek audio (wywołanie zwrotne PipeWire,
wywołanie `APOProcess()` silnika Windows albo wątek strumienia WASAPI o
priorytecie MMCSS „Pro Audio”), wątek sterujący wykonujący wszystkie
operacje nie-RT oraz wątki komunikacji (serwer IPC demona albo obserwator pliku
presetu w APO). Operacja `Prepare()`, która realokuje bufory, nigdy nie
przebiega równolegle z przetwarzaniem: w APO wykonuje się w
`LockForProcess()`, zanim silnik zacznie wywoływać `APOProcess()`, a w demonie -
między strumieniami lub za uzgodnieniem, podczas którego wątek audio
przepuszcza sygnał bez zmian. Strumień WASAPI, który zawiedzie (odłączone
urządzenie, zmiana formatu), jest zamykany i otwierany ponownie po 1 s; na
urządzenie, którego przy ponownym otwarciu brak, demon czeka, sprawdzając je
co sekundę, a z opcją `--wait-for-devices` (przekazywaną przez autostart z
GUI) także przy pierwszym uruchomieniu. Błędem krytycznym pozostaje tylko
niejednoznaczna nazwa urządzenia.

## Integracja modułów w GUI

Interfejs graficzny nie interpretuje tekstu wypisywanego przez narzędzia.
Każde narzędzie CurveGen sterowane z GUI zapisuje raport JSON w formacie
`eq-livetest-report/1` (wynik, liczby, wykresy jako serie danych), kończy się
kodem 0 (zaliczone), 1 (niezaliczone) lub 2 (błąd), a postęp sygnalizuje
liniami `PROGRESS`. GUI rysuje wykresy z raportu własnym, prostym kodem, bez
zewnętrznej biblioteki wykresów. Projekt korekcji (plik JSON z warstwami) jest
edytowany jako drzewo JSON, dzięki czemu klucze nieznane danej wersji GUI
przetrwają zapis. Dzięki tym granicom każdy moduł można rozwijać i testować
osobno, a GUI testować z atrapą procesu, która zwraca przygotowany raport.
