# TESTY I WERYFIKACJA

## Strategia

Weryfikacja systemu audio napotyka trudność: najważniejsze własności - czy
silnik rzeczywiście przetwarza dźwięk, czy robi to zgodnie z modelem i czy
korekcja poprawia odsłuch - ujawniają się dopiero na żywym silniku audio, w
rzeczywistym pomieszczeniu. Takie testy są jednak powolne, zależne od sprzętu
i modyfikują konfigurację systemu. Przyjęto więc strategię wielopoziomową
(tabela 7.1): każdy poziom sprawdza to, czego nie potrafi poprzedni, i ma
liczbowe kryterium zaliczenia ustalone przed wykonaniem.

| Poziom | Co sprawdza | Gdzie |
|---|------------|-----|
| jednostkowe | matematyka DSP, parsery, protokół IPC przez prawdziwe gniazdo / potok, algorytmy CurveGen, modele widoku GUI z atrapami | każda maszyna, bez sprzętu audio |
| L0 | inwentaryzacja: urządzenia, zainstalowane APO, stan rejestru | maszyna testowa |
| L1 | bramka offline: wszystkie testy jednostkowe zaliczone | maszyna testowa, VM |
| L2 | cyfrowy loopback: Equalizer APO stosuje każdą konfigurację CurveGen zgodnie z modelem (próg 0,25 dB) | host, VM Windows |
| L3 | pętla akustyczna: głośnik → mikrofon → krzywa → zastosowanie → ponowny pomiar | pomieszczenie, komora bezechowa |
| L4 | własne APO wewnątrz `audiodg.exe`, mierzone loopbackiem | host (administrator), VM Windows |
| L5 | demon w działającym grafie PipeWire (próg 0,05 dB) | VM Linux |
| L7 | demon jako most WASAPI: przezroczystość, krzywa, FIR, dryf zegarów | host Windows |

: Tabela 7.1. Poziomy weryfikacji

Kluczowym narzędziem poziomów L2, L4 i L7 jest **cyfrowy loopback**: sygnał
testowy jest odtwarzany przez silnik audio, a nagrywany jest strumień
*loopback* urządzenia, czyli dokładnie to, co silnik wysyła do przetwornika -
po wszystkich obiektach APO, cyfrowo, bez mikrofonu i bez wpływu głośności
systemowej. Nagranie dekonwoluje się do charakterystyki i porównuje z
charakterystyką przewidzianą przez model CurveGen dla danej konfiguracji. Każdy
krok wykonuje się co najmniej dwa razy, a wynik jest ważny tylko wtedy, gdy
dwa nagrania zgadzają się ze sobą, co odróżnia błąd silnika od zakłócenia
pomiaru.

## Testy automatyczne

Testy C++ są zwykłymi programami z własnymi makrami `CHECK` i `RUN_TEST`,
zarejestrowanymi w CTest; nazwa każdego testu opisuje utrwalane zachowanie
(np. `LowCornerAtHighRate_IsAccurate`). Testy Pythona używają pytest, testy
GUI - xUnit. Stan na dzień oddania pracy przedstawia tabela 7.2.

| Zestaw | Liczba testów | Zakres |
|----|----|----------|
| C++ (CTest) | 17 programów, 179 przypadków | DSP (w tym oba warianty splotu partycjonowanego), parser presetu, matematyka bloku APO, stan demona, bufor przesunięcia, IPC (gniazdo Unix lub potok nazwany), dopasowanie urządzeń WASAPI |
| C++, tylko Windows (Visual Studio) | 2 projekty: 236 i 42 kontrole | punkty wejścia COM, agregacja, `APOProcess()` z prawdziwymi strukturami silnika, obserwator presetu; funkcje rejestru na kluczu roboczym |
| Python (pytest) | 547 | pomiar, metody pobudzenia, solvery (w tym ograniczenia powyżej częstotliwości przejściowej), filtry i składnia Equalizer APO, eksport i import, warstwy, FIR, regresje defektów |
| C# (xUnit) | 94 | modele widoku i usługi GUI z atrapami procesu, demona i okien; bezpieczeństwo poziomów; sesja `config.txt` |

: Tabela 7.2. Testy automatyczne

Kilka zasad zwiększyło wartość tych testów:

- **Testy przez prawdziwe interfejsy.** Testy IPC łączą się z serwerem przez
  rzeczywiste gniazdo lub potok, a nie wywołują funkcji obsługi bezpośrednio;
  testy w Pythonie uruchamiają prawdziwy demon z opcją `--no-audio`; testy
  COM wywołują `APOProcess()` z rzeczywistymi strukturami
  `APO_CONNECTION_PROPERTY`.
- **Wzorce niezależne od testowanego kodu.** Filtry porównywane są z
  implementacją przepisaną z kodu Equalizer APO, splot partycjonowany - ze
  splotem bezpośrednim, odzyskane odpowiedzi impulsowe - z filtrami o
  odpowiedzi znanej w postaci zamkniętej.
- **Każdy naprawiony defekt ma test, który nie przechodzi na starym kodzie.**
  Dotyczy to także defektów projektowych: na przykład dawny solver punktowy
  pozostał dostępny wyłącznie po to, by test utrwalał jego błędne zachowanie.
- **Testy nie dotykają systemu.** Testy GUI nigdy nie uruchamiają prawdziwych
  narzędzi ani nie odtwarzają dźwięku, a ścieżki do konfiguracji Equalizer APO
  i presetu APO kierują do katalogów tymczasowych.

Całość buduje i uruchamia jedno polecenie (`build.ps1 -Test` w Windows,
`cmake` i `ctest` w Linuksie).

## Jednorazowe maszyny wirtualne

Testy L2, L4 i L5 zmieniają konfigurację systemu (rejestr, usługi audio,
instalację APO), dlatego najpierw wykonywano je w maszynach wirtualnych
VirtualBox przywracanych przed każdym przebiegiem do czystego snapshota. Maszyna
`eq-linux` (Ubuntu 24.04, PipeWire 1.0.5 z atrapowym sterownikiem) buduje cały
projekt, uruchamia testy i demona w działającym grafie PipeWire, w którym
klienty JACK odtwarzają i nagrywają sygnał. Maszyna `eq-win` (Windows 11 z
Equalizer APO 1.4.2 i wirtualną kartą HDA) instaluje Equalizer APO i własne
APO oraz mierzy je loopbackiem. Skrypty sterujące zapisują wszystkie wyniki na
hoście. Dopiero po zaliczeniu w VM te same testy wykonywano na komputerze
użytkownika.

## Wyniki weryfikacji silników

Rysunek 7.1 zestawia największe zmierzone odchylenia każdego silnika od modelu.

![Rys. 7.1. Największy błąd silników względem modelu CurveGen w testach cyfrowych (próg 0,25 dB dla L2, L4, L7; dla L5 próg 0,05 dB)](figures/out/rys_weryfikacja.png){width=100%}

**L2 - Equalizer APO.** W maszynie wirtualnej i na komputerze użytkownika
(przetwornik iBasso DC04U) Equalizer APO zastosował każdy rodzaj konfiguracji
generowanej przez CurveGen - graficzną, parametryczną i osobną dla kanałów -
z odchyleniem 0,000 dB od modelu, w tym kontrolę negatywną (konfigurację bez
końcowego `Channel: all`, która zgodnie z modelem „przecieka” na kolejną).
Przy pełnej skali odchylenie wyniosło 0,135 dB, co przypisano ogranicznikowi
wyjściowemu silnika Windows, a nie projektowi. Dopiero ten test ujawnił, że
wcześniej każda konfiguracja parametryczna była przez Equalizer APO czytana
błędnie (defekt F20, tabela 7.4).

**L4 - własne APO.** W maszynie wirtualnej i na komputerze użytkownika
`Equalizer.dll` załadowane przez `audiodg.exe` zastosowało wbudowaną krzywą
dokładnie raz, z odchyleniem 0,014 dB (RMS 0,003 dB); po cofnięciu instalacji
urządzenie mierzyło płasko (0,000 dB). Test układów rejestru pokazał, że APO
działa wyłącznie w slocie efektu strumienia, a wpisanie go do slotów strumienia
i trybu jednocześnie stosuje krzywą dwukrotnie. Preset parametryczny wczytany
przez obserwatora podczas odtwarzania został zastosowany z dokładnością
0,006 dB, a FIR o 4096 współczynnikach - 0,014 dB; FIR zaprojektowany dla
innej częstotliwości niż 44,1 kHz silnika maszyny wirtualnej został zgodnie z
założeniem odrzucony.

**L5 - demon w PipeWire.** Po usunięciu defektów F8-F10 demon zaliczył 12 z 12
scenariuszy: w obejściu przenosi sygnał bit w bit, a efekt każdego polecenia
IPC mieści się w 0,05 dB od modelu, także po zmianie częstotliwości grafu.
Kolejne przebiegi rozszerzały zakres o listy filtrów, krzywe osobne dla
kanałów i FIR warstwy krzywej.

**L7 - demon jako most WASAPI.** Na laptopie użytkownika (wyjście Realtek, kabel
wirtualny VB-CABLE jako domyślne wyjście systemu, 48 kHz) demon okazał się
przezroczysty w obejściu (0,050 dB), krzywą parametryczną osobną dla kanałów
(5 filtrów, wzmocnienia kanałów, preamp -5,86 dB) zastosował z dokładnością
0,097 dB, a FIR o 16 384 współczynnikach - 0,052 dB. FIR przeznaczony dla
44,1 kHz został odrzucony zarówno przez narzędzie wysyłające, jak i przez
samego demona. W dziesięciominutowym teście przesunięcia (szum różowy, aktywny FIR)
bufor utrzymał 40 ms przy zerowej liczbie zdarzeń *underrun* i *overrun*.

## Wyniki pętli akustycznej

### Pomieszczenie rzeczywiste
<!-- WIP -->
Ten podrozdział opisuje najwcześniejszy pomiar w pracy i należy go czytać
jako zapis historyczny. Wykonano go 10-pasmowym korektorem graficznym, zanim
powstały solver kaskadowy, solver parametryczny, wykrywanie pasma głośnika i
progu szumu, krzywe docelowe, warstwy i etap FIR (rozdział 6), więc nie
mierzy obecnej wersji programu. Jego wartość polega na tym, co ujawnił: to on
wskazał błąd solvera graficznego i potrzebę dokładniejszych filtrów. Pomiar
trzeba powtórzyć obecną wersją, najlepiej ze skalibrowanym mikrofonem
(rozdział 8).

Pierwszy pełny przebieg pętli korekcji wykonano w pomieszczeniu mieszkalnym, z
przetwornikiem iBasso DC04U, głośnikami i nieskalibrowaną macierzą mikrofonów
laptopa, przy 48 kHz, metodą sweepu wykładniczego; korekcję stosował
Equalizer APO. Najpierw zmierzono powtarzalność: trzy kolejne pomiary
niezmienionego pomieszczenia różniły się powyżej 100 Hz najwyżej o 0,09 dB
(średnio 0,04 dB), więc różnice „przed-po” są sygnałem, a nie rozrzutem.
Jedynie pasmo 31 Hz miało rozrzut 1,00 dB.

| Metryka (powyżej 100 Hz) | Przed | Po przejściu 1 | Po przejściu 2 |
|---|---|---|---|
| odchylenie RMS | 4,19 dB | 1,61 dB | **0,90 dB** |
| najgorsze pasmo | 8,70 dB | 3,16 dB | **1,78 dB** |

: Tabela 7.3. Pętla korekcji w pomieszczeniu rzeczywistym (przebieg 1)

![Rys. 7.2. Poziomy pasm względem 1 kHz przed korekcją i po dwóch przejściach pętli w pomieszczeniu rzeczywistym](figures/out/rys_przebieg1.png){width=100%}

Odchylenie RMS zmalało o 79 %, a dwa największe defekty - +6,85 dB przy 62 Hz
i +8,70 dB przy 8 kHz - zostały zmniejszone do +1,43 dB i -0,32 dB (tabela 7.3,
rysunek 7.2). Model przewidział wynik pierwszego przejścia z błędem średnio
0,46 dB (najwyżej 1,19 dB). Ten przebieg ujawnił też błąd ówczesnego solvera
graficznego: korekcja przy 62 Hz pogorszyła pasma 125 i 250 Hz (z +1,40 na
-3,16 dB i z +0,28 na -1,79 dB), ponieważ wzmocnienia wyznaczano pasmo po
paśmie. Drugie przejście naprawiło to iteracyjnie, ale właściwą poprawką był
solver kaskadowy opisany w rozdziale 6. Wynik ten należy traktować jako
weryfikację pętli, a nie jako krzywą do słuchania: nieskalibrowany mikrofon
sprawia, że korekcja obejmuje również jego własną charakterystykę. Liczby z
tabeli 7.3 opisują więc ówczesny program; jak zachowuje się obecny, pokazuje
przebieg w komorze bezechowej (podrozdział następny), a w rzeczywistym
pomieszczeniu pozostaje to do zmierzenia.

### Komora bezechowa
<!-- WIP -->
Drugi przebieg akustyczny wykonano w komorze bezechowej, z jednym głośnikiem na
interfejsie ESI MAYA44 USB i mikrofonem pomiarowym bez pliku kalibracji, przy
poziomie szczytowym -30 dBFS. Korekcję nakładano cyfrowo na sygnał testowy
przed odtworzeniem, tymi samymi współczynnikami, których używa silnik, co
pozwoliło sprawdzić matematykę krzywej z prawdziwym głośnikiem bez zmiany
konfiguracji komputera. Wyniki:

- trzy metody pomiaru zgodziły się w granicach 0,2 dB od 50 Hz do 20 kHz;
- sam głośnik: odchylenie RMS powyżej 100 Hz 1,31 dB, po korekcji
  parametrycznej (9 filtrów, preamp -5,37 dB) **0,49 dB**, przy przewidywaniu
  0,48 dB;
- głośnik z nałożonym syntetycznym „pomieszczeniem” (siedem nierównomierności
  od 63 Hz do 8 kHz): 3,94 dB przed, 1,09 dB po korekcji graficznej i 1,33 dB po
  parametrycznej, każdorazowo w granicach 0,03 dB od przewidywania.

Każdy pomiar „po” trafił w przewidywanie modelu, co potwierdza, że pętla
zamyka się na rzeczywistym sprzęcie. Przebieg ujawnił jednak dwa problemy: przy
-30 dBFS powtarzalność wyniosła 0,12 dB zamiast wymaganych 0,1 dB (F24), a
solver parametryczny przegrał z graficznym, zużywając filtry na znoszącą się
parę w górze pasma (F23; oba w tabeli 7.4). Po tym przebiegu solver otrzymał półki oraz wagę
zerową na krawędziach pasma głośnika; przewidywany wynik dla tego samego
pomieszczenia spadł z 1,32 dB do 0,36 dB.

## Defekty wykryte przez testy na żywo

Najcenniejszym wynikiem weryfikacji okazały się defekty, których nie wykryły
testy jednostkowe, ponieważ testy te opierały się na tym samym błędnym
założeniu co kod. Ustalenia testów na żywo są numerowane w dokumentacji
projektu (plik `LIVE_TEST_PLAN.md`, tabela ustaleń F1-F26); tabela 7.4
zawiera wszystkie, do których odwołuje się ta praca, a pozostałe dotyczą
głównie stanowiska testowego, maszyn wirtualnych i kryteriów samych testów.
Wiersz #3 to zgłoszenie nr 3 w systemie zgłoszeń repozytorium.

| Nr | Defekt | Skutek | Jak wykryto i naprawiono |
|--|--------|--------|--------|
| #3 | solver graficzny odwracał pomiar pasmo po paśmie | korekcja psuła pasma sąsiednie (+1,40 → -3,16 dB) | pomiar w pomieszczeniu; solver kaskadowy z ograniczeniami |
| F4 | dekonwolucja zachowywała 256 próbek przed szczytem odpowiedzi | błąd -0,79 / -0,52 dB przy 31 / 62 Hz | walidacja offline; okno 4096 próbek |
| F8 | backend PipeWire nigdy wcześniej nie był kompilowany | demona linuksowego nie dało się zbudować (trzy błędy kompilacji z PipeWire 1.0.5) | pierwsza kompilacja w VM; poprawki zgodne z API 1.0 |
| F9 | demon nie śledził częstotliwości grafu PipeWire | 0,92 dB błędu przy 44,1 kHz | L5; częstotliwość z zegara grafu |
| F10 | wywołanie pętli PipeWire w trakcie jej deinicjalizacji | błąd segmentacji przy co drugim zamknięciu | L5, zrzut pamięci; wspólny muteks cyklu życia |
| F12 | znaki ramek w wyjściu CLI | błąd kodowania cp1252 przy przekierowaniu, każde wywołanie z GUI kończyło się błędem | VM Windows; wyłącznie ASCII, test z cp1252 |
| F15 | wpis katalogu APO pod kluczem, którego Windows nie czyta | APO nigdy nie trafiało do silnika | L4 w VM; poprawny klucz, test tylko do odczytu na HKLM |
| F16 | klucz `FxProperties` odmawia zapisu także SYSTEM-owi | instrukcja instalacji nie działała | L4 w VM; zapis z uprawnieniami kopii zapasowej |
| F17 | APO odmawiało agregacji COM | `audiodg` ładował DLL i działał bez niej | log diagnostyczny wywołań; ręczny `IUnknown` |
| F20 | częstotliwość z trzema cyframi po kropce | Equalizer APO mnożył ją przez 1000; filtr za Nyquistem zwykle wyciszał wyjście | L2 w VM; dwa miejsca po przecinku, test z portem parsera |
| F23 | auto-EQ zużywał filtry na znoszącą się parę | gorszy wynik niż korektor graficzny | komora bezechowa; półki i waga krawędzi |
| F24 | powtarzalność pomiaru 0,12 dB przy -30 dBFS | kryterium 0,1 dB nieosiągalne z tym mikrofonem (SNR ok. 20 dB) | komora bezechowa; nierozstrzygnięte: zmienić musi się poziom albo kryterium |
| F25 | cisza 16-bitowa brana za zgubione próbki | fałszywe odrzucenie pomiarów | L7; kryterium względem szczytu, test |

: Tabela 7.4. Defekty wykryte w testach na żywo, do których odwołuje się praca

Dwa z nich zasługują na komentarz. Defekt F17 był niewidoczny dla każdego
dostępnego wcześniej sygnału: rejestracja kończyła się sukcesem, a proces
`audiodg.exe` ładował bibliotekę, co dotąd uznawano za dowód działania.
Rozstrzygnęła go dopiero wersja diagnostyczna zapisująca każde wywołanie
`QueryInterface` - a test jednostkowy przez długi czas utrwalał odmowę agregacji
jako zachowanie poprawne. Defekt F20 dotyczył zewnętrznego programu i jego
nieudokumentowanej reguły (obejście dla plików z REW): testy jednostkowe
czytały wygenerowaną liczbę „dosłownie”, więc przechodziły, mimo że ok. 90 %
filtrów parametrycznych było interpretowanych jako filtry powyżej częstotliwości
Nyquista. Oba przypadki potwierdzają przyjętą strategię: weryfikacja musi
kończyć się pomiarem tego, co rzeczywiście dociera do przetwornika.

## Ocena spełnienia wymagań

| Wymaganie | Ocena | Podstawa |
|----|---|----------|
| WF1 pomiar | spełnione | trzy metody zgodne do 0,2 dB w komorze bezechowej |
| WF2 generowanie | spełnione | pomieszczenie rzeczywiste 4,19 → 0,90 dB; komora 1,31 → 0,49 dB |
| WF3 kanały | spełnione | L2 i L7: krzywe osobne dla kanałów do 0,1 dB |
| WF4 czas rzeczywisty | spełnione | L4, L5, L7; zmiana krzywej bez restartu |
| WF5 weryfikacja | spełnione | pomiary „po” w granicach 0,03 dB od przewidywania (komora) |
| WF6 edycja ręczna | spełnione | testy warstw i importu, do 1e-6 dB względem modelu |
| WF7 sterowanie | spełnione | testy IPC na obu platformach |
| WN1 RT | spełnione | przegląd kodu i testy; 10 min bez zdarzeń bufora (L7.4) |
| WN2 dokładność | spełnione | wszystkie silniki poniżej 0,1 dB |
| WN4 bezpieczeństwo | spełnione | testy GUI |

: Tabela 7.5. Spełnienie wymagań

Nie wykonano jeszcze testu odzyskiwania demona po odłączeniu przetwornika
(L7.5), pełnego przebiegu w GUI z demonem i mikrofonem (L7.6) ani testu
uruchamiania przy logowaniu po ponownym starcie systemu. Są one zaplanowane
jako następny krok.
