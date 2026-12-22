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
| L7 | demon jako most WASAPI: przezroczystość, krzywa, FIR, przesunięcie zegarów, powrót po odłączeniu urządzenia, przebieg w GUI | host Windows |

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
| C++ (CTest) | 13 programów w Windows, 12 w Linuksie | DSP (w tym oba warianty splotu partycjonowanego), parser presetu, matematyka bloku APO, stan demona, bufor przesunięcia, IPC (gniazdo Unix lub potok nazwany), dopasowanie urządzeń WASAPI i oczekiwanie na brakujące urządzenie |
| C++, tylko Windows (Visual Studio) | 2 projekty: 236 i 42 kontrole | punkty wejścia COM, agregacja, `APOProcess()` z prawdziwymi strukturami silnika, obserwator presetu; funkcje rejestru na kluczu roboczym |
| Python (pytest) | 572 | pomiar, metody pobudzenia (w tym korekta przesunięcia zegara i powtarzanie zepsutych podejść), solvery (w tym ograniczenia powyżej częstotliwości przejściowej), tryby auto-EQ i zakres korekcji, filtry i składnia Equalizer APO, eksport i import, warstwy, FIR, regresje defektów |
| C# (xUnit) | 96 | modele widoku i usługi GUI z atrapami procesu, demona i okien; bezpieczeństwo poziomów; sesja `config.txt` |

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
błędnie (defekt F20, tabela 7.5).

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
W przebiegu 16 kroki L7.0-L7.3 powtórzono z przetwornikiem iBasso DC04U jako
wyjściem (pętla zwrotna 32-bit float): obejście, krzywa osobna dla kanałów i
FIR o 16 384 współczynnikach zmieściły się każde w 0,001 dB od modelu.
Test L7.5 (odłączenie i ponowne podłączenie przetwornika) za pierwszym razem
nie przeszedł: po odłączeniu demon na dobre przestawał przetwarzać dźwięk,
choć jego proces i potok działały dalej (F27, tabela 7.5). Po poprawce demon
uruchomiony bez przetwornika czekał na niego, sprawdzając co 1 s, a po
podłączeniu otworzył strumień, przy czym krzywa z FIR wysłana w międzyczasie
nadal działała.

## Wyniki pętli akustycznej

### Pomieszczenie rzeczywiste
<!-- WIP -->
**Pierwszy pomiar (przebieg 1) - zapis historyczny.** Najwcześniejszy pomiar
w pracy wykonano w tym samym pomieszczeniu mieszkalnym 10-pasmowym korektorem
graficznym, zanim powstały solver kaskadowy, solver parametryczny, wykrywanie
pasma głośnika i progu szumu, krzywe docelowe, warstwy i etap FIR
(rozdział 6), więc nie mierzy obecnej wersji programu. Przytacza się go,
ponieważ uwidocznił błędy ówczesnego programu i wyznaczył potrzebne zmiany.
Tor tworzyły przetwornik iBasso DC04U, głośniki i nieskalibrowana macierz
mikrofonów laptopa, przy 48 kHz; mierzono sweepem wykładniczym, a korekcję
stosował Equalizer APO. Najpierw zmierzono powtarzalność: trzy kolejne
pomiary niezmienionego pomieszczenia różniły się powyżej 100 Hz najwyżej o
0,09 dB (średnio 0,04 dB), jedynie pasmo 31 Hz miało rozrzut 1,00 dB, więc
różnice „przed-po” były sygnałem, a nie rozrzutem. Dwa przejścia pętli
obniżyły odchylenie RMS powyżej 100 Hz z 4,19 do 1,61 i 0,90 dB, a najgorsze
pasmo z 8,70 do 3,16 i 1,78 dB; dwa największe defekty - +6,85 dB przy
62 Hz i +8,70 dB przy 8 kHz - zmniejszyły się do +1,43 i -0,32 dB. Model
przewidział wynik pierwszego przejścia z błędem średnio 0,46 dB (najwyżej
1,19 dB).

Liczby te ukrywały jednak błąd: korekcja przy 62 Hz pogorszyła pasma 125 i
250 Hz (z +1,40 na -3,16 dB i z +0,28 na -1,79 dB), ponieważ ówczesny solver
wyznaczał wzmocnienia pasmo po paśmie, choć sąsiednie filtry o $Q = 1$
silnie na siebie zachodzą. Drugie przejście naprawiło to iteracyjnie, ale
właściwą poprawką był solver kaskadowy (rozdział 6). Nieskalibrowany
mikrofon sprawiał ponadto, że korekcja obejmowała również jego własną
charakterystykę, więc wynik weryfikował pętlę, a nie wyznaczał krzywej do
słuchania. Pomiar należało powtórzyć wersją programu z poprawionym solverem
i dokładniejszymi filtrami.

**Przebieg 16.** Pętlę korekcji w pomieszczeniu mieszkalnym wykonano ponownie, wersją programu
z solverami i trybami auto-EQ opisanymi w rozdziale 6, w przebiegu 16
(10 grudnia 2026 r.), w tym samym pomieszczeniu i z tym samym torem co pierwszy pomiar:
przetwornik iBasso DC04U (48 kHz) zasilał głośniki, a w miejscu odsłuchu
nagrywała nieskalibrowana macierz mikrofonów laptopa (kanał 1); krzywą
docelową była charakterystyka płaska. Korekcję stosował tym razem demon
`eq-daemon` jako most WASAPI (wirtualne wyjście VB-CABLE → DC04U, bufor
40 ms), więc pomiar „przed” to demon w obejściu, a „po” - krzywa nałożona
przez demona. Equalizer APO pozostał zainstalowany na DC04U, ale z całą
konfiguracją zakomentowaną (test L7.1 zmierzył przez niego 0,001 dB).
Sygnałem pomiarowym była sekwencja MLS (rząd 16, 4 okresy) o poziomie
szczytowym -20 dBFS, poprzedzona 2 s ciszy do oszacowania szumu tła.

Zanim pomiar w pomieszczeniu dał wiarygodne liczby, ujawnił trzy defekty
samej metody (tabela 7.5). Najpoważniejsze było przesunięcie zegarów (F28): przetwornik
i mikrofon to dwa urządzenia o zegarach różniących się o około -70 ppm, co
rozmywało odpowiedź impulsową z MLS. Przed poprawką MLS odbiegał od sweepu
powyżej 100 Hz najwyżej o 22,73 dB (RMS 11,37 dB), a szum różowy o 13,34 dB
(RMS 9,05 dB); po wprowadzeniu pomiaru przesunięcia i przepróbkowania nagrania
MLS zgadzał się ze sweepem do 0,35 dB (RMS 0,19 dB). Pojedyncze podejście, w
którym strumień nagrywający zgubił bufor 10 ms, przesunięcie odczytywał jako
+1939 ppm (F29), a dźwięki powiadomień systemu Windows, kierowane na to samo
wirtualne wyjście co sygnał testowy, przesterowały cztery podejścia przy
+17 dBFS (F30). Narzędzie pomiarowe powtarza teraz takie podejścia
automatycznie, a pomiary wykonywano z włączonym trybem „Nie przeszkadzać”.
Trzy serie wykonane przed tymi poprawkami nie są uwzględniane w wynikach.

W serii końcowej trzy kolejne pomiary niezmienionego pomieszczenia różniły
się powyżej 100 Hz najwyżej o 0,27 dB (średnio 0,10 dB), przy szczycie
nagrania -6,6 dBFS i SNR 20-32 dB. To więcej niż próg 0,1 dB narzędzia
pomiarowego, ale kilkakrotnie mniej niż zmiany wprowadzane przez korekcję.
Każdą krzywą wyznaczono z pierwszego z tych pomiarów, nałożono przez demona,
zmierzono dwukrotnie (podejścia zgadzały się powyżej 100 Hz w 0,2-0,4 dB,
poza drugim podejściem trybu hybrydowego przy SNR 9 dB: 1,1 dB przy 125 Hz) i
porównano z przewidywaniem modelu. Wyniki oceniano na dwa sposoby:

- **ocena pasmowa**, ta sama co w przebiegu 1: RMS i najgorsze pasmo
  w 8 punktach od 125 Hz do 16 kHz, co oktawę (wygładzenie 1/3 oktawy),
  względem poziomu przy 1 kHz;
- **ocena gęsta**, dodana w tym przebiegu: charakterystyka wygładzona do 1/6
  oktawy, oceniana co 1/6 oktawy od 100 Hz do górnej granicy pasma
  przenoszenia głośnika (tu 16,1 kHz), względem jej średniego poziomu.


| Krzywa | Filtry | Pasma: RMS po (model) | Pasma: najgorsze | Błąd modelu | Gęsta: RMS po (model) | Gęsta: najgorsze |
|------------|-----|--------|----------|-------|--------|-------|
| brak (przed) | - | **4,39 dB** | 10,75 dB przy 62 Hz; powyżej 100 Hz 7,55 dB przy 8 kHz | - | **4,54 dB** | 10,58 dB |
| graficzna, 10 pasm, Q 1 | 10 | 2,36 dB (2,44) | 4,13 dB | 0,53 dB | 2,75 dB (2,89) | 8,30 dB |
| parametryczna (domyślna) | 19 | 1,28 dB (1,27) | 2,51 dB | 0,48 dB | 1,81 dB (1,81) | 5,76 dB |
| hybrydowa | 4 + FIR | 1,80 dB (1,70) | 4,49 dB | 1,86 dB | **0,90 dB** (0,86) | **3,68 dB** |
| odwrotna (sam FIR) | FIR | 3,20 dB (3,29) | 6,75 dB | 0,63 dB | 2,09 dB (2,19) | 8,55 dB |
| **parametryczna, przejście 1 + przejście 2** | 19 + 17 | **0,84 dB** (0,97) | **1,23 dB** | 0,63 dB | 1,47 dB (1,46) | 4,37 dB |

: Tabela 7.3. Pętla korekcji w pomieszczeniu rzeczywistym (przebieg 16, seria końcowa); w nawiasach wartości przewidziane przez model; „błąd modelu” to największa różnica między zmierzonym a przewidzianym poziomem w ocenie pasmowej

![Rys. 7.2. Odchylenie RMS w pomieszczeniu rzeczywistym przed korekcją i po każdej krzywej, w obu ocenach; kreski - przewidywanie modelu (przebieg 16)](figures/out/rys_przebieg16.png){width=100%}

Każda krzywa zmierzyła się tak, jak przewidział model: w ocenie pasmowej
błąd modelu wyniósł 0,5-0,6 dB, z wyjątkiem trybu hybrydowego (1,86 dB przy
125 Hz, w wycięciu, które ten tryb celowo zostawia), a w ocenie gęstej
zmierzone i przewidziane wartości zgadzały się w 0,15 dB (tabela 7.3,
rysunek 7.2). Każdy tryb zmniejszył odchylenie, ale obie oceny różnią się co
do tego, który najbardziej. Powody widać na rysunku 7.3, który przedstawia
charakterystyki wyznaczone przez program przed korekcją i po niej. Tryb hybrydowy utrzymał
charakterystykę w około ±1 dB od 280 Hz do 13 kHz i wygrał w ocenie gęstej,
lecz w ocenie pasmowej zajął trzecie miejsce: pasma 125 i 250 Hz wypadają w
pozostawionych wycięciach, a pasmo 16 kHz na spadku głośnika, którego korekcja nie
wypełnia (-4,49 dB). Krzywa odwrotna jest od 300 Hz do 12 kHz płaska w około
±0,5 dB, ale tylko poza wycięciami, które w tej serii pomijała (w tym zakresie około 430 Hz, 1, 5 i 8,5 kHz). Wycięcie przy 1 kHz obniża
poziom odniesienia, więc pasma 500 Hz oraz 2, 4 i 8 kHz wypadają o
2,3-3,4 dB za wysoko i cała krzywa dostała w pasmach
3,20 dB. Ocena pasmowa waży bowiem pojedynczy punkt (a punkt 1 kHz przesuwa
wszystkie pozostałe) jako jedną ósmą wyniku. Drugie przejście parametryczne (17 filtrów, 12 o Q
od 4 do 12) wygrało w ocenie pasmowej i było drugie w gęstej. Przedwzmocnienia
krzywych (od -2,5 do -12 dB) obniżały poziom nagrania, więc pomiary „po”
miały SNR 9-25 dB wobec 20-32 dB przed korekcją. W czasie całej serii demon
nie naliczył żadnego przepełnienia bufora i jedno niedopełnienie, zanim
nałożono pierwszą krzywą.

![Rys. 7.3. Charakterystyki w pomieszczeniu rzeczywistym zmierzone programem przed korekcją i po nałożeniu każdej krzywej (przebieg 16), wygładzone do 1/6 oktawy; 0 dB - średni poziom w zakresie oceny gęstej, w tytułach RMS w tej ocenie, szare pola - częstotliwości poza nią](figures/out/rys_przebieg16_krzywe.png){width=100%}

Kilka rzeczy pozostało otwartych:

- **Szum różowy.** Nawet po korekcie przesunięcia pomiar szumem różowym (H1) zgadzał
  się ze sweepem w 0,4 dB tylko od 62 Hz do 4 kHz; przy 8 kHz był o 2,3 dB, a
  przy 16 kHz o 9,2 dB za nisko (RMS 3,37 dB). W tym zakresie sygnał ma mało
  energii, a oszacowane przesunięcie różniło się o 4,6 ppm od sąsiedniego podejścia
  MLS. Szum różowy nie jest metodą domyślną i nie badano go dalej; zgodność
  trzech metod do 0,2 dB pozostaje wynikiem z komory bezechowej.
- **Czułość na położenie mikrofonu.** Między serią końcową a następną
  (room5) laptop przesunął się o kilka centymetrów i charakterystyka bez
  korekcji zmieniła się o około 3 dB RMS, na pojedynczych częstotliwościach
  do 10 dB (zniknęło wycięcie -22 dB przy 250 Hz), podczas gdy pomiary w
  obrębie każdej serii zgadzały się do 0,3 dB. Korekcja dopasowana w jednym
  punkcie koryguje więc także szczegóły właściwe tylko temu punktowi;
  odpowiedzią byłby pomiar uśredniony z kilku pozycji wokół miejsca
  odsłuchu.
- **Druga seria ujawniła jeszcze dwa defekty metody**, oba naprawione. W
  nowym położeniu wczesne odbicie, opóźnione o około 16 próbek względem
  dźwięku bezpośredniego, było równie silne jak on, a dopasowanie przesunięcia
  metodą najmniejszych kwadratów odczytywało -78 do -83 ppm zamiast -70, co
  psuło odpowiedź impulsową nawet o 15 dB przy 16 kHz; przesunięcie jest teraz
  dopasowywane odporną prostą Theila-Sena. Ponadto wąskie wycięcie przy
  4-5 kHz kończyło w wygładzeniu 1/24 oktawy wykryte pasmo głośnika na
  3,8 kHz, więc krzywa odwrotna nie korygowała niczego powyżej 4,5 kHz
  (ocena gęsta 2,77 dB); spadek kończy teraz pasmo
  dopiero wtedy, gdy trwa dłużej niż 1/3 oktawy, i ten sam pomiar daje
  15,2 kHz.
- **Bez kalibracji mikrofonu** korekcja obejmuje również charakterystykę
  mikrofonu laptopa, więc wyniki weryfikują pętlę korekcji, a nie wyznaczają
  krzywej do słuchania. Przebieg sterowano narzędziami wiersza poleceń;
  ten sam przebieg z poziomu GUI (L7.6) nie został jeszcze wykonany.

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
parę w górze pasma (F23; oba w tabeli 7.5). Po tym przebiegu solver otrzymał półki oraz wagę
zerową na krawędziach pasma głośnika; przewidywany wynik dla tego samego
pomieszczenia spadł z 1,32 dB do 0,36 dB.

### Komora bezechowa: porównanie z miernikiem klasy 1

Poprzednie pomiary akustyczne oceniały program jego własnymi narzędziami: ten
sam kod wyznaczał korekcję i sprawdzał jej skutek, więc wspólny błąd pomiaru
mógłby pozostać niezauważony. W trzecim przebiegu akustycznym (przebieg 17,
14 grudnia 2026 r.) efekt korekcji zmierzono dlatego także przyrządem
niezależnym od projektu.

**Stanowisko.** W komorze bezechowej ustawiono jeden głośnik,
Silvercrest SLXL20 A1, zasilany z wyjścia L interfejsu ESI MAYA44 USB
(48 kHz), a w odległości 1 m od niego mikrofon pomiarowy. Przyrządem
odniesienia był analizator NTi Audio XL2. Oba przyrządy korzystały z tego
samego mikrofonu, który przez całe porównanie stał w tym samym miejscu;
program nagrywał jego sygnał z wejścia liniowego tego samego interfejsu, bez
pliku kalibracji. Według nagłówków raportów zapisanych przez miernik miał on
oprogramowanie 4.21 w wersji „Type Approved” (z zatwierdzeniem typu), a tor z
mikrofonem był ostatnio kalibrowany przez użytkownika 12 listopada 2025 r.
Według
producenta miernik w tej wersji, w zestawie z przewidzianym do niego
mikrofonem pomiarowym, spełnia wymagania klasy 1 normy IEC 61672 dla mierników poziomu
dźwięku, a jego filtry tercjowe - klasy 1 normy IEC 61260 [@ntixl2].

**Korekcja.** Zastosowano tryb odwrotny z płaską krzywą docelową: jeden filtr
FIR o 16 384 współczynnikach, bez filtrów IIR. Nakładało go na dźwięk systemu
własne APO projektu, a więc docelowa droga przetwarzania w systemie Windows,
a nie cyfrowa symulacja użyta w przebiegu 14.

**Sposób porównania.** Miernik i program analizowały te same nagrane sygnały
pobudzające: sekwencję MLS, której widmo jest białe, oraz szum różowy.
Potwierdza to korelacja nagrań dźwięku zapisanych przez miernik z sygnałami
odtwarzanymi przez program: w każdym z porównywanych zapisów występuje jedna z
tych dwóch sekwencji. Różny jest natomiast sposób analizy. Miernik podaje
równoważny poziom dźwięku z ważeniem A w pasmach 1/3 oktawy, a program
wyznacza z nagrania odpowiedź impulsową. Wynik programu sprowadzono więc do
postaci wyniku miernika: widmo mocy odpowiedzi pomnożono przez widmo
pobudzenia i krzywą ważenia A, a następnie zsumowano w tych samych pasmach. Filtr
tercjowy miernika przybliżono pasmowoprzepustowym filtrem Butterwortha
trzeciego rzędu, czyli filtrem o płaskim paśmie przepustowym i monotonicznie
opadających zboczach (podrozdział 2.4.3). Dla pasma o częstotliwości środkowej
$f_c$ ma on postać

$$
|H(f)|^2 = \frac{1}{1 + \left[Q_t\left(\dfrac{f}{f_c} - \dfrac{f_c}{f}\right)\right]^{6}},\qquad
Q_t = \frac{1}{10^{0{,}05} - 10^{-0{,}05}} \approx 4{,}33, \label{eq:tercja}
$$

która wynika z podstawienia do wzoru [@eq:butterworth] rzędu $N = 3$ i
przekształcenia pasma dolnoprzepustowego w pasmowe; na granicach
tercji, $f_c \cdot 10^{\pm 0{,}05}$, tłumienie wynosi 3 dB. Program nie zna
bezwzględnego poziomu ciśnienia akustycznego, dlatego w każdej parze wyrównano
średni poziom jedną stałą. Porównanie dotyczy zatem kształtu charakterystyki,
czyli tej wielkości, na której opiera się korekcja, a nie wskazań w dB SPL.
Objęto nim 20 pasm od 125 Hz do 10 kHz i 18 zapisów miernika: 7 bez korekcji i
11 z korekcją. Czy podczas danego zapisu korekcja działała, odczytano z jego
widma, ponieważ dziennik programu nie odnotował wszystkich przełączeń; drugi
możliwy stan pasował do każdego zapisu o ponad 2,5 dB RMS gorzej, więc
przypisanie jest jednoznaczne.

| Pobudzenie | Stan | Zapisy | Różnica XL2 - program: RMS | Różnica: największa | Odchylenie od płaskiej: XL2 | Odchylenie od płaskiej: program |
|-----|-----|----|----|-------|-----|-----|
| MLS | bez korekcji | 5 | 0,26 dB | -0,63 dB (6,3 kHz) | 3,36 dB | 3,19 dB |
| szum różowy | bez korekcji | 2 | 0,25 dB | +0,57 dB (8 kHz) | 3,31 dB | 3,18 dB |
| MLS | z korekcją | 7 | 0,16 dB | -0,34 dB (10 kHz) | **0,13 dB** | 0,10 dB |
| szum różowy | z korekcją | 4 | 0,18 dB | -0,44 dB (160 Hz) | **0,18 dB** | 0,11 dB |

: Tabela 7.4. Charakterystyka głośnika w komorze bezechowej według miernika XL2 i według programu (przebieg 17; pasma 1/3 oktawy, 125 Hz-10 kHz, średnia z zapisów; odchylenie RMS względem średniego poziomu)

![Rys. 7.4. Miernik NTi XL2 a pomiar programem w komorze bezechowej, wspólny mikrofon pomiarowy: (a) charakterystyka głośnika bez korekcji i z korekcją, (b) różnica obu przyrządów; szare pola - pasma poza oceną (przebieg 17)](figures/out/rys_miernik.png){width=100%}

**Wyniki.** Charakterystyka wyznaczona przez program pokrywa się ze wskazaniami
miernika klasy 1 (tabela 7.4, rysunek 7.4): różnica RMS wynosi 0,16-0,26 dB, a
w żadnym z 20 pasm nie przekracza 0,63 dB, podczas gdy sama charakterystyka
głośnika bez korekcji zmienia się w tym zakresie o ponad 13 dB. Zgodność zachodzi dla obu pobudzeń i w obu stanach korekcji.
Mikrofon i sygnały pobudzające były wspólne, więc różnice mogą pochodzić tylko
z tego, co w obu pomiarach było odrębne: toru nagrywania, sposobu analizy i
warunków kolejnych pomiarów. Wynikają z tego trzy wnioski:

- **Pomiar jest wiarygodny.** Program odtwarza kształt charakterystyki,
  łącznie ze spadkiem o ponad 10 dB między pasmami 8 i 6,3 kHz, tak jak
  przyrząd odniesienia. Potwierdza to poprawność nagrywania i całej
  analizy w programie, od dekonwolucji po uśrednianie w pasmach. Nie jest to
  natomiast sprawdzenie mikrofonu: jego charakterystyka wchodzi jednakowo do
  obu wyników, więc jej ewentualny błąd nie ujawniłby się w różnicy.
- **Korekcja działa w polu akustycznym, a nie tylko w modelu.** Według
  miernika odchylenie charakterystyki od płaskiej zmalało z 3,36 do 0,13 dB
  RMS (MLS), a wszystkie pasma zmieściły się w około ±0,25 dB od średniej.
- **Silnik nakłada zadaną krzywą.** Zmiana poziomów między stanem bez korekcji
  a stanem z korekcją, zmierzona wyłącznie miernikiem, różni się od
  charakterystyki filtru FIR o 0,20 dB RMS dla MLS i 0,21 dB dla szumu różowego (najwięcej 0,56 dB przy 6,3 kHz). W tym porównaniu mikrofon,
  głośnik i widmo pobudzenia skracają się.

Największe różnice występują przy 6,3 i 8 kHz bez korekcji, na zboczach
głębokiego wycięcia charakterystyki głośnika (około 6 kHz). W takim miejscu
wynik w paśmie silnie zależy od kształtu zboczy filtru tercjowego, które w
obliczeniach są tylko przybliżone (wzór [@eq:tercja]); po korekcji, gdy wycięcia nie ma, różnice te maleją.
Poza ocenianym zakresem, na stromych spadkach przy 100 Hz i 16 kHz, miernik
wskazywał o 0,8-1,3 dB mniej niż program.

**Zastrzeżenia.** Pomiar programem z korekcją opiera się na jednym udanym
podejściu szumem różowym: pierwsze z trzech nie zawierało sygnału, a drugie
było przesterowane. Podejście to różni się jednak od iloczynu
charakterystyki bez korekcji i filtru FIR najwyżej o 0,32 dB w pasmach. Zapisy
miernika były krótkie (3-14 s); najkrótszy odbiega od programu o 0,39 dB RMS,
pozostałe o 0,14-0,27 dB. Zgodność potwierdzono dla jednego głośnika, jednego kanału i jednego położenia mikrofonu.

**Pętla programu w tej samej sesji.** Przed użyciem miernika wykonano
pełną pętlę w programie. W ocenie gęstej, czyli liczonej co 1/6 oktawy na
charakterystyce wygładzonej do 1/6 oktawy, względem jej średniego poziomu
(podrozdział 7.5.1), odchylenie w zakresie od 100 Hz do 13,5 kHz zmalało z 3,85 do 1,74 dB RMS przy przewidywaniu 1,69 dB; pozostała część
pochodzi głównie ze spadków na krańcach pasma głośnika, których korekcja nie
wypełnia. Między tymi spadkami, od 115 Hz do 10,8 kHz, zmierzona
charakterystyka mieści się w ±1 dB, a wycięcie około 6 kHz, sięgające
wcześniej -11 dB, zostało wypełnione (rysunek 7.5a). Drugą krzywą wyznaczono dla
krzywej docelowej Harman (podrozdział 6.4.3; rysunek 7.5b): odchylenie od niej, liczone tak
samo, zmalało z 4,24 do 1,51 dB RMS przy przewidywaniu 1,46 dB. W obu
przypadkach błąd modelu w ocenie pasmowej nie przekroczył 0,3 dB.

![Rys. 7.5. Pętla korekcji programu w komorze bezechowej, tryb odwrotny: (a) cel płaski, (b) cel - krzywa Harman; wygładzenie 1/6 oktawy, 0 dB - średni poziom w zakresie oceny gęstej, szare pola - częstotliwości poza nią (przebieg 17)](figures/out/rys_przebieg17_petla.png){width=100%}

## Defekty wykryte przez testy na żywo

Najcenniejszym wynikiem weryfikacji okazały się defekty, których nie wykryły
testy jednostkowe, ponieważ testy te opierały się na tym samym błędnym
założeniu co kod. Ustalenia testów na żywo są numerowane w dokumentacji
projektu (F1-F22 w tabeli ustaleń pliku `LIVE_TEST_PLAN.md`, F23-F30 w opisach
przebiegów w pliku `TEST_RESULTS.md`); tabela 7.5 zawiera wszystkie, do których odwołuje się ta praca, a pozostałe dotyczą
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
| F27 | odłączone po uruchomieniu strumieni urządzenie uznawane za błąd krytyczny | demon na dobre cichy, choć proces i potok działały | L7.5 na DC04U; na brakujące urządzenie demon czeka, test |
| F28 | przesunięcie zegarów przetwornika i mikrofonu (-70 ppm) nieuwzględnione | MLS do 22,73 dB od sweepu, 20,6 dB rozrzutu między podejściami | pomieszczenie (przebieg 16); pomiar przesunięcia i przepróbkowanie nagrania, testy |
| F29 | zgubiony bufor w strumieniu pomiarowym | przesunięcie odczytane jako +1939 ppm, odpowiedź o 5 dB błędna przy 500 Hz | pomieszczenie (przebieg 16); takie podejście jest powtarzane, test |
| F30 | powiadomienia Windows mieszane z sygnałem testowym przez most | podejścia przesterowane przy +17 dBFS | pomieszczenie (przebieg 16); tryb „Nie przeszkadzać”, powtarzanie przesterowanych i zagłuszonych podejść, test |

: Tabela 7.5. Defekty wykryte w testach na żywo, do których odwołuje się praca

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
| WF1 pomiar | spełnione | zgodność z miernikiem klasy 1 (XL2) do 0,26 dB RMS w pasmach 1/3 oktawy, 125 Hz-10 kHz (przebieg 17); trzy metody zgodne do 0,2 dB w komorze bezechowej; w pomieszczeniu MLS zgodny ze sweepem do 0,35 dB (szum różowy tylko do 4 kHz) |
| WF2 generowanie | spełnione | pomieszczenie rzeczywiste 4,39 → 0,84 dB (przebieg 16); komora 1,31 → 0,49 dB (przebieg 14) i, według miernika XL2, 3,36 → 0,13 dB (przebieg 17) |
| WF3 kanały | spełnione | L2 i L7: krzywe osobne dla kanałów do 0,1 dB |
| WF4 czas rzeczywisty | spełnione | L4, L5, L7; zmiana krzywej bez restartu |
| WF5 weryfikacja | spełnione | pomiary „po” w granicach 0,03 dB od przewidywania (komora, przebieg 14); skutek korekcji potwierdzony miernikiem klasy 1 do 0,21 dB RMS (przebieg 17); w pomieszczeniu błąd modelu 0,5-0,6 dB w pasmach (poza wycięciem trybu hybrydowego), do 0,15 dB w ocenie gęstej |
| WF6 edycja ręczna | spełnione | testy warstw i importu, do 1e-6 dB względem modelu |
| WF7 sterowanie | spełnione | testy IPC na obu platformach |
| WN1 RT | spełnione | przegląd kodu i testy; 10 min bez zdarzeń bufora (L7.4) |
| WN2 dokładność | spełnione | wszystkie silniki poniżej 0,1 dB |
| WN4 bezpieczeństwo | spełnione | testy GUI |
| WN8 odporność na awarie | spełnione | L7.5 w przebiegu 16 (po poprawce F27): demon czeka na odłączony przetwornik i wznawia pracę z tą samą krzywą; test startu z niepoprawnym presetem |

: Tabela 7.6. Spełnienie wymagań

Nie wykonano jeszcze pełnego przebiegu w GUI z demonem i mikrofonem (L7.6)
ani testu uruchamiania przy logowaniu po ponownym starcie systemu. Są one
zaplanowane jako następny krok.
