# ARCHITEKTURA SYSTEMU

## Przegląd modułów

System składa się z czterech modułów rozwijanych w jednym, publicznie
dostępnym repozytorium [@equalizer_repo] (rysunek 5.1). Stan opisany w pracy
oznaczono w nim tagiem `praca-inzynierska`. Odpowiedzialności modułów
rozdzielono tak, aby każdy dało się zbudować i przetestować niezależnie:

- **Rdzeń DSP** (`DSP/`, C++17) - biblioteka statyczna bez zależności od
  systemu operacyjnego: na wejściu i wyjściu ma wyłącznie bufory próbek.
  Zawiera silnik IIR `FilterBank`, silnik FIR `PartitionedConvolver`, łączący
  je potok `EqPipeline` oraz ścisły parser plików presetów `PresetFile`.
- **Hosty**, czyli programy, w których rdzeń DSP działa w czasie rzeczywistym:
  własne APO dla Windows (`Equalizer/`, biblioteka `Equalizer.dll` wczytywana
  przez proces silnika dźwięku `audiodg.exe`) oraz demon `eq-daemon` (`daemon/`),
  korzystający z PipeWire (Linux) lub WASAPI (Windows) i przyjmujący polecenia
  przez protokół sterujący. Oba hosty są niezależne - nie dzielą procesu, stanu
  ani kanału komunikacji - i oba zawierają ten sam rdzeń DSP.
- **CurveGen** (`CurveGen/`, Python) - pomiar, analiza, generowanie korekcji,
  eksport i narzędzia testów na żywo; dostępny jako polecenie `eq-curvegen` i
  zestaw skryptów.
- **GUI** (`GUI/`, C#/Avalonia) - interfejs graficzny: uruchamia narzędzia
  CurveGen, rysuje ich raporty i przekazuje krzywe silnikom; sam nie przetwarza
  dźwięku.

![Rys. 5.1. Moduły systemu i przepływ danych między nimi](figures/out/diagram_architektura.png){width=100%}

Zewnętrznym elementem architektury jest Equalizer APO. CurveGen potrafi zapisać
korekcję w jego formacie, a ten sam model charakterystyki filtrów opisuje oba
silniki. Pozwoliło to rozdzielić dwa pytania. Zgodność krzywej zmierzonej za
Equalizer APO z modelem świadczy o tym, że model i zapis konfiguracji są
poprawne, bez udziału własnych silników projektu; te sprawdzono osobno względem
tego samego modelu (rozdział 7). Nie jest to wzorzec w pełni niezależny, ponieważ
wzory na współczynniki filtrów przeniesiono do projektu z kodu Equalizer APO:
taka weryfikacja wykrywa błędy zapisu i implementacji, ale nie wykryłaby błędu
wspólnego dla obu programów. Same wzory są jednak powszechnie znane [@rbj].

## Pętla korekcji

Rysunek 5.2 przedstawia pętlę akustycznego sprzężenia zwrotnego realizowaną
przez system. Jej kroki realizują wymagania WF1 (pomiar), WF2 (analiza i
generowanie), WF4 (zastosowanie), WF5 (weryfikacja) i WF6 (dopracowanie ręczne):

![Rys. 5.2. Pętla korekcji z akustycznym sprzężeniem zwrotnym](figures/out/diagram_petla.png){width=100%}

1. **Pomiar.** Narzędzie `livetest.py capture` odtwarza sygnał testowy na
   wybranym wyjściu i nagrywa wybrane wejście. Przed sygnałem nagrywa 2 s
   ciszy. Dla MLS i szumu przesunięcie zegarów między przetwornikiem a mikrofonem jest
   mierzone i usuwane przed dekonwolucją, czyli wyznaczeniem odpowiedzi
   impulsowej z obu sygnałów. Podejście przesterowane, zagłuszone głośnym
   zdarzeniem lub z przeskokiem w nagraniu jest powtarzane (łącznie najwyżej
   trzy próby). Wynikiem jest odpowiedź impulsowa w pliku WAV,
   plik `*.snr.json` z widmami tła i sygnału oraz oba nagrania (odtworzone i
   zarejestrowane).
2. **Analiza.** Odpowiedź impulsowa jest okienkowana i transformowana,
   charakterystyka wygładzana, odnoszona do 1 kHz, a pasmo, w którym korekcja
   ma sens, wyznaczane z poziomu (spadek głośnika) i ze stosunku sygnału do
   szumu; użytkownik może je dodatkowo zawęzić do wybranego zakresu korekcji
   (np. 20-300 Hz), poza którym korekcja wynosi 0 dB.
3. **Generowanie.** Solver wybrany przez użytkownika (graficzny albo jeden z
   czterech trybów automatycznych: parametryczny, hybrydowy, FIR, odwrotny)
   wyznacza filtry, punkty krzywej realizowane jako minimalnofazowy FIR albo
   jedno i drugie, a model przewiduje charakterystykę po korekcji jako sumę
   zmierzonej charakterystyki i charakterystyki korekcji (w decybelach).
   Automatyczny preamp jest równy największemu podbiciu całej korekcji ze znakiem
   minus.
4. **Zastosowanie.** Ta sama korekcja może trafić do trzech silników: do
   demona przez protokół sterujący (`set_filters`, `set_fir`), do własnego APO
   przez plik presetu albo do Equalizer APO przez plik konfiguracyjny
   dołączany do `config.txt`.
5. **Weryfikacja.** Ponowny pomiar jest porównywany z pomiarem „przed” i z
   przewidywaniem; raport podaje odchylenie RMS względem krzywej docelowej i
   błąd modelu. Miarą podstawową jest **ocena pasmowa**: odchylenie
   charakterystyki wygładzonej do 1/3 oktawy w ośmiu punktach co oktawę od 125 Hz
   do 16 kHz, względem poziomu przy 1 kHz. Uzupełnia ją **ocena gęsta**: ta sama
   miara liczona na charakterystyce wygładzonej do 1/6 oktawy w punktach co 1/6
   oktawy, od 100 Hz do górnej granicy pasma głośnika, względem średniego
   poziomu. Ocena gęsta obejmuje wąskie maksima i minima leżące między ośmioma
   punktami oceny pasmowej.
6. **Dopracowanie.** Kolejne przejście mierzy tor z już działającą korekcją
   i dokłada następną; użytkownik może też ręcznie edytować warstwy.

## Format presetu

Wspólnym językiem modułów jest preset JSON opisany schematem JSON Schema
(`shared/preset_schema.json`). Istnieją dwie wersje:

- **wersja 1** - dokładnie 10 pasm graficznych (częstotliwość, wzmocnienie i
  dobroć, przez CurveGen zapisywana jednakowa dla wszystkich) i preamp; odpowiada poleceniu `set_bands`;
- **wersja 2** - lista do 128 filtrów, każdy z typem (PK, LSC, HSC, LP, HP, BP,
  NO, AP), częstotliwością, dobrocią, wzmocnieniem, flagą włączenia i
  opcjonalną listą kanałów; do tego wzmocnienia kanałów (do 8) oraz opcjonalny
  filtr FIR (`"fir": {"sample_rate", "taps"}`, do 65 536 współczynników).

Współczynniki FIR nie niosą informacji o częstotliwości próbkowania, a są
poprawne tylko dla tej, dla której je zaprojektowano. Dlatego preset zapisuje
ją jawnie i żaden odbiorca nie stosuje filtru FIR zaprojektowanego dla innej
częstotliwości niż bieżąca. APO odrzuca wtedy cały plik i zachowuje poprzednią
krzywą, `eq-curvegen send` i GUI nie wysyłają niczego, polecenie `set_fir`
zwraca błąd, a demon uruchamiany z presetem pomija etap FIR i stosuje same
filtry.
Przykładowy preset zawiera [załącznik B](#zalacznik-b).

## Protokół sterujący demona

Demon udostępnia protokół JSON-line: każde polecenie i każda odpowiedź to
jeden obiekt JSON w jednej linii zakończonej znakiem nowej linii. Programy
łączą się z demonem lokalnym kanałem komunikacji między procesami, widocznym w
systemie pod stałą nazwą: w Linuksie gniazdem domeny Unix
(`/tmp/eq-daemon.sock`), a w Windows potokiem nazwanym
`\\.\pipe\eq-daemon`. Polecenia przedstawia tabela 5.1, a pełny opis -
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

Wątek to niezależnie wykonywany ciąg instrukcji programu. Wątek audio, który
przetwarza próbki, musi zdążyć przed końcem bufora, a nową krzywą przygotowują w
tym samym czasie inne wątki. Wymaganie WN1 (brak alokacji i blokad w wątku audio)
zrealizowano jednym wzorcem stosowanym w całym kodzie: **podwójnym buforem z atomowym
indeksem** (rysunek 5.3). Program ma dwie kopie zestawu współczynników
(na rysunku: sloty) i indeks wskazujący kopię aktywną. Wątek sterujący oblicza
nowy zestaw w kopii, której wątek audio nie czyta, a następnie publikuje go,
zmieniając indeks jednym zapisem atomowym, czyli niepodzielnym. Zapis ma
porządek *release*, a odczyt - *acquire*: gwarantuje to, że wątek audio, który
zobaczył nowy indeks, widzi też kompletne nowe współczynniki. Indeks odczytuje on
raz na bufor, więc cały bufor przetwarza jednym, spójnym zestawem. Kosztowne operacje - funkcje
trygonometryczne, FFT widma filtru, alokacje - odbywają się wyłącznie w wątku
sterującym.

![Rys. 5.3. Przekazywanie konfiguracji między wątkami (u góry) i tor sygnału w każdym hoście (u dołu)](figures/out/diagram_rt.png){width=100%}

Wątkiem audio jest w demonie wątek wywołania zwrotnego PipeWire albo wątek
strumienia WASAPI, któremu usługa MMCSS systemu Windows nadaje podwyższony
priorytet („Pro Audio”), a w APO - wątek silnika dźwięku wywołujący funkcję
`APOProcess()`. W demonie obok niego działają wątki serwera IPC, które odbierają
polecenia, i wątek sterujący, który wykonuje obliczenia. W APO oba te zadania
wykonuje jeden wątek, obserwujący plik presetu. Operacja `Prepare()`, która realokuje bufory, nigdy nie
przebiega równolegle z przetwarzaniem: w APO wykonuje się w
`LockForProcess()`, zanim silnik zacznie wywoływać `APOProcess()`, a w demonie -
między strumieniami lub za uzgodnieniem, podczas którego wątek audio
przepuszcza sygnał bez zmian. Zachowanie demona po utracie urządzenia opisano w podrozdziale 6.3.

## Integracja modułów w GUI

Interfejs graficzny nie interpretuje tekstu wypisywanego przez narzędzia.
Każde narzędzie CurveGen sterowane z GUI zapisuje raport JSON w formacie
`eq-livetest-report/1` (wynik, liczby, wykresy jako serie danych), kończy się
kodem 0 (zaliczone), 1 (niezaliczone) lub 2 (błąd), a postęp sygnalizuje
liniami `PROGRESS`. GUI rysuje wykresy z raportu własnym, prostym kodem, bez
zewnętrznej biblioteki wykresów. Projekt korekcji (plik JSON z warstwami) jest
edytowany jako drzewo JSON, dzięki czemu klucze nieznane danej wersji GUI
przetrwają zapis. Dzięki tym granicom każdy moduł można rozwijać i testować
osobno, a GUI - z atrapą, która zamiast uruchamiać narzędzie zwraca przygotowany
raport.
