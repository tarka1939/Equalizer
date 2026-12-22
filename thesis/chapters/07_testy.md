# TESTY I WERYFIKACJA

## Strategia

O tym, czy korektor systemowy działa, decydują trzy własności: czy silnik
rzeczywiście przetwarza dźwięk, czy stosuje krzywą zgodnie z modelem i czy
korekcja poprawia charakterystykę w miejscu odsłuchu. Można je sprawdzić dopiero
na działającym systemie dźwięku, a ostatnią - tylko pomiarem akustycznym. Takie
testy są jednak powolne, zależą od sprzętu i zmieniają konfigurację systemu.
Przyjęto więc strategię wielopoziomową (tabela 7.1): szybkie testy automatyczne
sprawdzają kod bez sprzętu, a kolejne poziomy L0-L7 (ang. *level*) - działający
system. Każdy poziom sprawdza to, czego nie potrafi poprzedni, i ma kryterium
zaliczenia ustalone przed wykonaniem.

| Poziom | Co sprawdza | Kryterium | Gdzie |
|---------------|------------------------------------|--------------------------|-----------------------|
| automatyczne | matematyka DSP, odczyt plików, protokół IPC, algorytmy CurveGen, logika GUI | wszystkie testy zaliczone | każdy komputer, bez sprzętu audio |
| L0 | spis urządzeń, zainstalowanych APO i stanu rejestru | stan zapisany przed zmianami | komputer testowy |
| L1 | gotowość do testów na żywo: testy automatyczne, poziom sygnału | wszystkie zaliczone | komputer testowy, VM |
| L2 | Equalizer APO z konfiguracjami CurveGen | błąd do 0,25 dB | komputer testowy, VM Windows |
| L3 | pętla akustyczna: pomiar, korekcja, ponowny pomiar | powtarzalność 0,1 dB; błąd modelu do 1,2 dB; mniejsze odchylenie niż przed korekcją | pomieszczenie, komora bezechowa |
| L4 | własne APO wewnątrz `audiodg.exe` | błąd do 0,25 dB, krzywa nałożona raz | komputer testowy, VM Windows |
| L5 | demon w działającym grafie PipeWire | błąd do 0,05 dB | VM Linux |
| L6 | obsługa GUI w Windows według listy kroków | wszystkie kroki wykonalne | nie wykonano |
| L7 | demon jako most WASAPI, kroki L7.0-L7.6: urządzenia, obejście, krzywa, FIR, przesunięcie zegarów, powrót po odłączeniu urządzenia, przebieg w GUI | błąd do 0,25 dB, brak przerw | komputer testowy; bez L7.6 |

: Tabela 7.1. Poziomy weryfikacji (VM - maszyna wirtualna)

Kryterium powtarzalności 0,1 dB w L3 oznacza największą różnicę między kolejnymi
pomiarami niezmienionego toru powyżej 100 Hz. Ma zapewnić, że różnice „przed” i
„po” pochodzą z korekcji, a nie z rozrzutu pomiaru.

Poziomy L2, L4 i L7 korzystają z **cyfrowej pętli zwrotnej** (*loopback*,
podrozdział 6.3): sygnał testowy jest odtwarzany przez silnik audio, a nagrywany
jest strumień, który silnik wysyła do przetwornika - po wszystkich obiektach APO,
cyfrowo i bez mikrofonu. Z nagrania wyznacza się charakterystykę i porównuje z
charakterystyką obliczoną przez model CurveGen dla danej konfiguracji. Każdy krok
wykonuje się co najmniej dwa razy, a wynik jest ważny tylko wtedy, gdy oba
nagrania są zgodne; pozwala to odróżnić błąd silnika od zakłócenia pomiaru.

Każde wykonanie testów na żywo ma w dokumentacji projektu numer przebiegu i opis z
pełnymi wynikami (`docs/pl/TEST_RESULTS.md`, przebiegi 1-17). W tym rozdziale podano
numery tych przebiegów, z których pochodzą przytaczane liczby.

## Testy automatyczne

Testy C++ są programami z własnymi makrami `CHECK` i `RUN_TEST`, zarejestrowanymi
w CTest, narzędziu uruchamiającym testy projektów CMake; nazwa każdego testu
opisuje sprawdzane zachowanie (np. `LowCornerAtHighRate_IsAccurate`). Testy
Pythona używają biblioteki pytest, a testy GUI - xUnit. Liczby wynikają z zasady,
że test powstaje dla każdego modułu i dla każdego naprawionego defektu, a nie z
założonej z góry wartości. Stan na dzień oddania pracy przedstawia tabela 7.2.

| Zestaw | Liczba testów | Co sprawdza |
|----|----|----------|
| C++ (CTest) | 13 programów w Windows, 12 w Linuksie; razem ok. 170 testów | filtry, splot partycjonowany, odczyt presetu, przetwarzanie bloku w APO, stan demona, bufor przesunięcia, IPC (gniazdo Unix lub potok nazwany), wybór urządzeń WASAPI i oczekiwanie na brakujące urządzenie |
| C++, tylko Windows (Visual Studio) | 2 programy: 4347 i 42 sprawdzenia | wywołania COM i agregacja, `APOProcess()` z prawdziwymi strukturami silnika, obserwator presetu; funkcje rejestru na kluczu roboczym |
| Python (pytest) | 574 | metody pomiaru (w tym korekta przesunięcia zegarów i powtarzanie zakłóconych podejść), solvery, tryby i zakres korekcji, składnia Equalizer APO, eksport i import, warstwy, FIR, naprawione defekty |
| C# (xUnit) | 108 | modele widoku i usługi GUI z atrapami procesu, demona i okien; ograniczenia poziomu; sesja `config.txt` |

: Tabela 7.2. Testy automatyczne

Przy pisaniu testów przyjęto cztery zasady:

- **Testy przez prawdziwe interfejsy.** Testy IPC łączą się z serwerem przez
  rzeczywiste gniazdo lub potok, a nie wywołują funkcji obsługi bezpośrednio;
  część testów Pythona uruchamia prawdziwy demon z opcją `--no-audio`; testy COM
  wywołują `APOProcess()` z rzeczywistymi strukturami `APO_CONNECTION_PROPERTY`.
- **Wzorce powstałe poza testowanym kodem.** Filtry porównuje się z osobną
  implementacją przepisaną z kodu Equalizer APO, splot partycjonowany - ze splotem
  bezpośrednim, a wyznaczone odpowiedzi impulsowe - z filtrami o odpowiedzi znanej
  ze wzoru.
- **Każdy naprawiony defekt ma test, który nie przechodzi na starym kodzie.**
  Dotyczy to także błędów projektowych: dawny solver, wyznaczający wzmocnienia
  punktowo, pozostał w kodzie wyłącznie po to, by test pokazywał jego błąd.
- **Testy nie zmieniają systemu.** Testy GUI domyślnie używają atrap i nigdy nie
  odtwarzają dźwięku, a ścieżki do konfiguracji Equalizer APO i presetu APO
  kierują do katalogów tymczasowych. Nieliczne testy, włączane przez
  `build.ps1 -Test`, uruchamiają prawdziwe `eq-curvegen` (bez dźwięku) i demona z
  opcją `--no-audio`.

W Windows całość buduje i sprawdza jedno polecenie, `build.ps1 -Test`. W Linuksie
część C++ buduje się przez `cmake` i sprawdza przez `ctest`, a testy Pythona
uruchamia się osobno (załącznik C).

## Jednorazowe maszyny wirtualne

Testy L2, L4 i L5 zmieniają konfigurację systemu (rejestr, usługi audio,
instalację APO), dlatego najpierw wykonywano je w maszynach wirtualnych
VirtualBox, przywracanych przed każdym przebiegiem do zapisanego czystego stanu.
Maszyna `eq-linux` (Ubuntu 24.04, PipeWire 1.0.5 ze sterownikiem zastępującym
kartę dźwiękową) buduje cały projekt i uruchamia demona w działającym grafie
PipeWire, w którym sygnał odtwarzają i nagrywają programy korzystające z
interfejsu JACK. Maszyna `eq-win` (Windows 11 z Equalizer APO 1.4.2 i wirtualną
kartą dźwiękową) instaluje Equalizer APO i własne APO oraz mierzy je cyfrową
pętlą zwrotną. Dopiero po zaliczeniu w maszynie wirtualnej testy L2 i L4
wykonywano na komputerze autora.

## Wyniki weryfikacji silników

Rysunek 7.1 zestawia największe zmierzone odchylenia każdego silnika od modelu w
testach cyfrowych. Wszystkie wartości na rysunku mieszczą się w progach z tabeli 7.1; dwa przypadki o większym odchyleniu, sygnał o pełnej skali i strome krzywe `GraphicEQ` w Equalizer APO, omówiono poniżej.

![Rys. 7.1. Największy błąd silników względem modelu CurveGen w testach cyfrowych (próg 0,25 dB dla L2, L4 i L7, 0,05 dB dla L5)](figures/out/rys_weryfikacja.png){width=100%}

**L2 - Equalizer APO.** W maszynie wirtualnej i na komputerze autora (przetwornik
iBasso DC04U) Equalizer APO zastosował konfiguracje złożone z filtrów -
graficzną, parametryczną i osobną dla kanałów - z odchyleniem od modelu poniżej
0,001 dB. Zgodna z modelem była także konfiguracja celowo błędna, bez końcowej
linii `Channel: all`, której ustawienie kanału obejmuje wtedy kolejny dołączony
plik. Przy pełnej skali odchylenie wyniosło 0,135 dB; przypisano je ogranicznikowi
szczytów (*limiter*), którym silnik dźwięku Windows zabezpiecza sumę strumieni
przed przesterowaniem. Krzywe zapisane linią `GraphicEQ`, używaną w trybach z
FIR, sprawdzono tylko w maszynie wirtualnej: łagodna zgadzała się z modelem do
0,025 dB, a krzywa o bardzo stromych zboczach do 0,78 dB, ponieważ Equalizer APO
nie odtwarza jej dokładnie jako interpolacji punktów, którą zakłada model. Test L2 wykrył ponadto, że wcześniej
Equalizer APO błędnie odczytywał konfiguracje parametryczne (defekt F20,
podrozdział 7.6).

**L4 - własne APO.** W maszynie wirtualnej i na komputerze autora `Equalizer.dll`
załadowane przez `audiodg.exe` zastosowało wbudowaną krzywą dokładnie raz, z
odchyleniem 0,014 dB; po cofnięciu instalacji charakterystyka urządzenia była
płaska (odchylenie poniżej 0,001 dB). Sprawdzono też możliwe układy wpisów w
rejestrze. Poprawny jest wpis wyłącznie w slocie efektu strumienia: wpis także w
slocie efektu trybu stosuje krzywą dwukrotnie, a sama lista efektów w nowszym
formacie Windows 11 nie powoduje załadowania biblioteki. Preset parametryczny
wczytany podczas odtwarzania został zastosowany z dokładnością 0,006 dB, a FIR o
4096 współczynnikach - 0,014 dB. Preset z FIR przeznaczonym dla innej
częstotliwości próbkowania niż używana przez silnik został zgodnie z założeniem
odrzucony.

**L5 - demon w PipeWire.** Po usunięciu defektów F8-F10 demon zaliczył wszystkie
18 scenariuszy. W obejściu przenosi sygnał bit w bit, a efekt każdego polecenia
IPC mieści się w 0,03 dB od modelu, także po zmianie częstotliwości próbkowania
grafu. Sprawdzono listy filtrów, krzywe osobne dla kanałów i FIR. Podczas 28 zmian
krzywej w trakcie odtwarzania tonu 1 kHz nie wystąpiła żadna przerwa.

**L7 - demon jako most WASAPI.** Na laptopie autora (wyjście Realtek, kabel
wirtualny VB-CABLE jako domyślne wyjście systemu, 48 kHz) odchylenie wyniosło
0,050 dB w obejściu, 0,097 dB dla krzywej parametrycznej osobnej dla kanałów (5
filtrów, wzmocnienia kanałów, preamp -5,86 dB) i 0,052 dB dla FIR o 16 384
współczynnikach. Wartości te wynikają z 16-bitowego zapisu strumienia zwrotnego
tego urządzenia: po powtórzeniu z przetwornikiem iBasso DC04U, którego strumień
zwrotny jest zmiennoprzecinkowy (32 bity), wszystkie trzy spadły do 0,001 dB. FIR
przeznaczony dla 44,1 kHz odrzuciło zarówno narzędzie wysyłające, jak i sam
demon. W dziesięciominutowym teście (szum różowy, aktywny FIR) bufor przesunięcia
utrzymał 40 ms bez żadnego niedopełnienia ani przepełnienia.

Test L7.5 (odłączenie i ponowne podłączenie przetwornika) za pierwszym razem nie
przeszedł: po odłączeniu demon na dobre przestawał przetwarzać dźwięk, choć jego
proces nadal odpowiadał na polecenia (F27). Po poprawce sprawdzono start bez
przetwornika: demon czekał na niego, a po podłączeniu otworzył strumień z krzywą
wysłaną w międzyczasie. Odłączenia przetwornika w trakcie odtwarzania po poprawce
nie powtórzono; ten przypadek obejmują testy automatyczne.

## Wyniki pętli akustycznej

Testy akustyczne (poziom L3) sprawdzają całą pętlę: pomiar toru mikrofonem,
wyznaczenie korekcji, jej zastosowanie i ponowny pomiar. Wykonano cztery przebiegi,
zebrane w tabeli 7.3. Różnią się celem: przebiegi w pomieszczeniu mieszkalnym
sprawdzają system w warunkach, do których jest przeznaczony, a przebiegi w
komorze bezechowej, gdzie nie ma odbić ani hałasu, pozwalają oddzielić błąd metody
od wpływu pomieszczenia. Układ pomiarowy dwóch głównych przebiegów przedstawia
rysunek 7.2.

| Przebieg | Data i miejsce | Tor i mikrofon | Sygnał i poziom szczytowy | Kto stosuje korekcję | Cel |
|-------------|----------------------|------------------------|----------------|---------------|--------------------|
| 1 | 1 września 2026 r., pomieszczenie mieszkalne | iBasso DC04U, głośniki autora; mikrofony laptopa | sweep, -20 dBFS (drugie przejście -9 dBFS) | Equalizer APO | pierwsze zamknięcie pętli, solver punktowy |
| 14 | 30 listopada 2026 r., komora bezechowa | ESI MAYA44 USB, jeden głośnik; mikrofon pomiarowy | sweep, -30 dBFS | program, na sygnale testowym | zgodność trzech metod pomiaru i wyniku z modelem |
| 16 | 10 grudnia 2026 r., pomieszczenie jak w przebiegu 1 | jak w przebiegu 1 | MLS, -20 dBFS | demon `eq-daemon` | porównanie trybów korekcji |
| 17 | 14 grudnia 2026 r., komora bezechowa | ESI MAYA44 USB, Silvercrest SLXL20 A1 w odległości 1 m; mikrofon pomiarowy | MLS i szum różowy, -5 dBFS | własne APO | sprawdzenie programu przyrządem zewnętrznym |

: Tabela 7.3. Przebiegi akustyczne

![Rys. 7.2. Układ pomiarowy: (a) pomieszczenie mieszkalne, przebieg 16; (b) komora bezechowa, przebieg 17. Linie ciągłe - sygnał elektryczny lub cyfrowy, przerywane - dźwięk w powietrzu](figures/out/diagram_stanowisko.png){width=100%}

Wszystkie pomiary wykonano przy 48 kHz i bez pliku kalibracji mikrofonu. Korekcja
obejmuje więc także charakterystykę mikrofonu, a wyniki pokazują działanie pętli,
nie zaś krzywą zalecaną do słuchania. Odchylenia podano według ocen pasmowej i
gęstej, zdefiniowanych w podrozdziale 5.2.

### Pomieszczenie rzeczywiste

**Pierwszy pomiar (przebieg 1).** Pomiar ten wykonano wczesną wersją programu,
która miała tylko korektor 10-pasmowy i solver wyznaczający wzmocnienie każdego
pasma osobno. Nie mierzy on więc obecnego programu, ale wyznaczył kierunek jego
zmian. Trzy kolejne pomiary niezmienionego pomieszczenia różniły się powyżej
100 Hz najwyżej o 0,09 dB. Dwa przejścia pętli obniżyły odchylenie RMS w ocenie
pasmowej z 4,19 do 1,61 i 0,90 dB, a najgorsze pasmo z 8,70 do 3,16 i 1,78 dB.
Model przewidział wynik pierwszego przejścia z błędem średnio 0,46 dB, najwyżej
1,19 dB.

Poprawa wartości RMS ukrywała jednak błąd: korekcja maksimum przy 62 Hz pogorszyła
sąsiednie pasma 125 Hz (z +1,40 na -3,16 dB) i 250 Hz (z +0,28 na -1,79 dB),
ponieważ sąsiednie filtry o $Q = 1$ silnie na siebie zachodzą. Drugie przejście
zmniejszyło ten błąd, ale właściwym rozwiązaniem był solver wyznaczający wszystkie
wzmocnienia łącznie (podrozdział 6.4.4).

**Porównanie trybów (przebieg 16).** W tym samym pomieszczeniu i torze sprawdzono
obecną wersję programu. Korekcję stosował demon jako most WASAPI, więc pomiar
„przed” to demon w obejściu, a „po” - krzywa nałożona przez demona. Celem była
charakterystyka płaska. Korygowano całe pasmo głośnika, a nie domyślny w GUI zakres
20-300 Hz, ponieważ oba kryteria oceny obejmują całe pasmo; wyniki pokazują więc
możliwości solverów, a nie ustawienie zalecane do słuchania. Sygnałem była sekwencja MLS (rząd 16, 4 okresy), czyli domyślna
metoda programu.

Przed serią pomiarów porównano MLS ze sweepem, co ujawniło trzy defekty samej
metody. Najpoważniejsze było przesunięcie zegarów przetwornika i mikrofonu o ok.
-70 ppm (F28): przed poprawką wynik MLS odbiegał od sweepu powyżej 100 Hz najwyżej
o 22,73 dB (RMS 11,37 dB), a po niej o 0,35 dB (RMS 0,19 dB). Pozostałe dwa to
zgubiony bufor nagrania, odczytany jako przesunięcie +1939 ppm (F29), oraz
dźwięki powiadomień Windows, które trafiały do tego samego wyjścia co sygnał
testowy i przesterowały cztery podejścia (F30). Program powtarza teraz takie
podejścia automatycznie, a pomiary wykonywano w trybie „Nie przeszkadzać”.
Wyniki pochodzą z jednej serii końcowej. Trzech wcześniejszych nie uwzględniono:
dwie zakłóciły powiadomienia, a pierwszą, poprawną, z której pochodzi porównanie
metod, powtórzono przy głośniej ustawionym wzmacniaczu.

W serii końcowej trzy pomiary niezmienionego pomieszczenia różniły się powyżej
100 Hz najwyżej o 0,27 dB (średnio 0,10 dB), przy stosunku sygnału do szumu
20-32 dB. Kryterium 0,1 dB nie zostało więc spełnione, ale rozrzut jest
wielokrotnie mniejszy od zmian wprowadzanych przez korekcję. Każdą krzywą
wyznaczono z pierwszego z tych pomiarów, nałożono przez demona, zmierzono
dwukrotnie i porównano z przewidywaniem (tabela 7.4, rysunek 7.3). Trybu FIR nie
mierzono; od hybrydowego różni się on brakiem filtrów IIR i pomijaniem wąskich
dołków.

| Krzywa | Filtry | Pasmowa: RMS po (model) | Pasmowa: najgorsze | Błąd modelu | Gęsta: RMS po (model) | Gęsta: najgorsze |
|------------|-----|--------|----------|-------|--------|-------|
| brak (przed) | - | **4,39 dB** | 7,55 dB przy 8 kHz | - | **4,54 dB** | 10,58 dB |
| graficzna, 10 pasm, $Q$ = 1 | 10 | 2,36 dB (2,44) | 4,13 dB | 0,53 dB | 2,75 dB (2,89) | 8,30 dB |
| parametryczna (domyślna) | 19 | 1,28 dB (1,27) | 2,51 dB | 0,48 dB | 1,81 dB (1,81) | 5,76 dB |
| hybrydowa | 4 + FIR | 1,80 dB (1,70) | 4,49 dB | 1,86 dB | **0,90 dB** (0,86) | **3,68 dB** |
| odwrotna | FIR | 3,20 dB (3,29) | 6,75 dB | 0,63 dB | 2,09 dB (2,19) | 8,55 dB |
| parametryczna, dwa przejścia | 19 + 17 | **0,84 dB** (0,97) | **1,23 dB** | 0,63 dB | 1,47 dB (1,46) | 4,37 dB |

: Tabela 7.4. Pętla korekcji w pomieszczeniu rzeczywistym (przebieg 16) według oceny pasmowej i gęstej; w nawiasach wartości przewidziane przez model; „błąd modelu” to największa różnica między zmierzonym a przewidzianym poziomem w ocenie pasmowej

![Rys. 7.3. Odchylenie RMS w pomieszczeniu rzeczywistym przed korekcją i po każdej krzywej, w obu ocenach; kreski - przewidywanie modelu (przebieg 16)](figures/out/rys_przebieg16.png){width=100%}

Każdy tryb zmniejszył odchylenie, a wynik był zgodny z przewidywaniem: w ocenie
gęstej wartości RMS zmierzone i przewidziane różnią się najwyżej o 0,15 dB, a w
ocenie pasmowej błąd modelu wyniósł 0,5-0,6 dB. Wyjątkiem jest tryb hybrydowy, w
którym sięgnął 1,86 dB przy 125 Hz, na zboczu głębokiego dołka. Prawdopodobną przyczyną jest słaby sygnał w dołku: oba
podejścia z tą krzywą różniły się przy 125 Hz o 1,1 dB, a w drugim stosunek
sygnału do szumu wyniósł tylko 9 dB.

Oceny różnią się co do tego, który tryb jest najlepszy, a powód widać na
charakterystykach (rysunek 7.4):

- **Tryb hybrydowy** daje najbardziej płaską charakterystykę: od 280 Hz do 13 kHz
  mieści się ona w ok. ±1 dB. W ocenie pasmowej jest dopiero trzeci, ponieważ trzy
  z ośmiu punktów tej oceny trafiają w miejsca, których nie skorygował: 125 i
  250 Hz leżą w dołkach głębszych, niż pozwala wypełnić maksymalne podbicie
  12 dB, a 16 kHz - na spadku charakterystyki głośnika.
- **Tryb odwrotny** pomijał w tym przebiegu wąskie dołki o głębokości od 6 dB
  (obecnie domyślnie je wypełnia, podrozdział 6.4.6). Poza nimi charakterystyka
  jest od 300 Hz do 12 kHz płaska w ok. ±0,5 dB. Jeden z pozostawionych dołków
  leży jednak przy 1 kHz, czyli przy poziomie odniesienia oceny pasmowej, przez co
  pasma 500 Hz oraz 2, 4 i 8 kHz wypadają w niej o 2,3-3,4 dB za wysoko.
- **Tryb parametryczny** jest najlepszy w ocenie pasmowej, a po drugim przejściu
  (17 dodatkowych filtrów) także drugi w gęstej. Zostawia nierównomierności węższe
  niż filtry, które może dobrać.
- **Tryb graficzny** poprawia tylko ogólny kształt charakterystyki, bo jego
  filtry są szersze niż większość nierównomierności.

![Rys. 7.4. Charakterystyki w pomieszczeniu rzeczywistym zmierzone programem przed korekcją i po nałożeniu każdej krzywej (przebieg 16), wygładzone do 1/6 oktawy; 0 dB - średni poziom w zakresie oceny gęstej, w tytułach RMS w tej ocenie, szare pola - częstotliwości poza nią](figures/out/rys_przebieg16_krzywe.png){width=100%}

Obie oceny zaczynają się powyżej 100 Hz, a najsilniejszy mod pomieszczenia leży
niżej, przy ok. 62 Hz. Na charakterystyce wygładzonej do 1/6 oktawy poziom przy tej
częstotliwości, względem średniego, wynosił przed korekcją +7,9 dB, a po niej:
-1,8 dB w trybie graficznym, -0,1 dB w parametrycznym (+0,3 dB po dwóch
przejściach), +0,7 dB w hybrydowym i +0,8 dB w odwrotnym. Mod został więc
usunięty we wszystkich trybach, a najmniej dokładnie w graficznym, którego
filtr ma stałą częstotliwość i dobroć.

Przebieg pokazał też trzy ograniczenia metody:

- **Czułość na położenie mikrofonu.** Gdy przed kolejną serią przesunięto laptop o
  kilka centymetrów, charakterystyka bez korekcji zmieniła się o ok. 3 dB RMS, a na
  pojedynczych częstotliwościach o 10 dB, podczas gdy pomiary w obrębie serii
  zgadzały się do 0,3 dB. Korekcja całego pasma na podstawie jednego punktu
  dopasowuje się więc także do szczegółów właściwych tylko temu punktowi.
  Uzasadnia to wytyczną W1 i domyślne ograniczenie korekcji w GUI do 300 Hz.
  Rozwiązaniem byłoby uśrednianie pomiarów z kilku miejsc (podrozdział 8.4).
- **Wczesne odbicia.** W nowym położeniu odbicie opóźnione o ok. 16 próbek było
  równie silne jak dźwięk bezpośredni i zaburzało wyznaczanie przesunięcia zegarów.
  Z tego powodu prostą dopasowuje się teraz metodą odporną na takie wartości
  (podrozdział 6.4.1).
- **Szum różowy.** Pomiar szumem różowym zgadzał się ze sweepem w granicach 0,4 dB
  tylko od 62 Hz do 4 kHz; przy 8 kHz był o 2,3 dB, a przy 16 kHz o 9,2 dB za niski.
  Szum różowy ma w tym zakresie mało energii, a przesunięcie zegarów oszacowano z
  niego mniej dokładnie. Nie jest to metoda domyślna i przyczyny nie badano dalej.

Przebieg sterowano z wiersza poleceń. Tej samej pętli z demonem nie wykonano
jeszcze w całości z interfejsu graficznego (krok L7.6).

### Komora bezechowa: zgodność z modelem

Przebieg 14 miał sprawdzić samą metodę, bez wpływu pomieszczenia. Korekcję
nakładał program na sygnał testowy przed odtworzeniem, z tymi samymi
współczynnikami, których używa silnik; prawdziwe były więc głośnik, mikrofon i
droga akustyczna, a nie sprawdzano silnika systemowego. Oprócz samego głośnika
zmierzono głośnik z dodatkowymi filtrami symulującymi pomieszczenie: sześcioma
szczytowymi od 63 Hz do 4,5 kHz i półką przy 8 kHz. Wyniki w ocenie pasmowej:

- trzy metody pomiaru (sweep, MLS i szum różowy) dały charakterystyki zgodne w
  granicach 0,2 dB od 50 Hz do 20 kHz;
- odchylenie RMS samego głośnika zmalało z 1,31 dB do **0,49 dB** po korekcji
  parametrycznej (9 filtrów, preamp -5,37 dB), przy przewidywaniu 0,48 dB;
- odchylenie głośnika z symulowanym pomieszczeniem zmalało z 3,94 dB do 1,09 dB
  po korekcji graficznej i do 1,33 dB po parametrycznej, przy przewidywaniach
  1,06 i 1,32 dB.

Wartości RMS różniły się od przewidywanych najwyżej o 0,03 dB, a błąd modelu w
pojedynczym paśmie wyniósł 0,10-0,11 dB oraz 0,52 dB dla korekcji parametrycznej
symulowanego pomieszczenia. Pętla działa więc na rzeczywistym głośniku zgodnie z
modelem.

Przebieg ujawnił jednak dwa problemy. Przy poziomie -30 dBFS powtarzalność wyniosła
0,12 dB zamiast wymaganych 0,1 dB (F24). Ponadto solver parametryczny dał
wynik gorszy niż graficzny, ponieważ na spadku w górze pasma zużył dwa filtry,
które wzajemnie się znosiły (F23). Po tym przebiegu solver otrzymał filtry półkowe
i pomija krawędzie pasma głośnika. Przewidywany wynik dla tych samych danych
spadł przez to z 1,32 do 0,36 dB; jest to wartość obliczona, której nie
potwierdzono osobnym pomiarem.

### Komora bezechowa: porównanie z analizatorem NTi Audio XL2

W poprzednich przebiegach skutek korekcji oceniał ten sam program, który ją
wyznaczył, więc wspólny błąd pomiaru mógłby pozostać niezauważony. W przebiegu 17
charakterystykę zmierzono dlatego także przyrządem niezależnym od projektu.

**Układ pomiarowy.** W komorze bezechowej ustawiono jeden głośnik, Silvercrest
SLXL20 A1, zasilany z wyjścia L interfejsu ESI MAYA44 USB, a w odległości 1 m od
niego mikrofon pomiarowy (rysunek 7.2b). Przyrządem odniesienia był analizator NTi
Audio XL2. Oba przyrządy korzystały z tego samego mikrofonu, który przez całe
porównanie stał w tym samym miejscu; program nagrywał jego sygnał z wejścia
liniowego interfejsu. Według nagłówków raportów miernik miał oprogramowanie 4.21 w
wersji „Type Approved” (z zatwierdzeniem typu), a tor z mikrofonem był ostatnio
kalibrowany przez użytkownika 12 listopada 2025 r. Producent podaje, że miernik w
tej wersji, w zestawie z przewidzianym do niego mikrofonem, spełnia wymagania
klasy 1 (najwyższej klasy dokładności) normy IEC 61672 dla mierników poziomu
dźwięku, a jego filtry tercjowe, czyli o szerokości 1/3 oktawy - klasy 1 normy IEC
61260 [@ntixl2]. Modelu użytego mikrofonu nie ustalono, więc klasy całego zestawu
nie można tu potwierdzić.

**Korekcja.** Zastosowano tryb odwrotny z płaską krzywą docelową: jeden filtr FIR o
16 384 współczynnikach. Nakładało go na dźwięk systemu własne APO projektu, czyli
docelowa droga przetwarzania w Windows. W komorze bezechowej nie ma dołków
interferencyjnych od ścian, więc można odwrócić całą charakterystykę głośnika, a
płaski wynik najłatwiej sprawdzić miernikiem.

**Sposób porównania.** Miernik i program mierzyły te same sygnały pobudzające -
sekwencję MLS, której widmo jest płaskie, i szum różowy - ale w osobnych
nagraniach. To, że sygnały były te same, potwierdza korelacja nagrań dźwięku
zapisanych przez miernik z sygnałami odtwarzanymi przez program. Różny jest sposób
analizy. Miernik podaje równoważny poziom dźwięku w pasmach 1/3 oktawy z
ważeniem A, czyli z poprawką naśladującą mniejszą czułość słuchu na niskie i
bardzo wysokie częstotliwości, a program wyznacza z nagrania odpowiedź impulsową. Wynik programu
sprowadzono więc do postaci wyniku miernika: widmo mocy odpowiedzi pomnożono przez
widmo pobudzenia i krzywą ważenia A, a następnie zsumowano w tych samych pasmach.
Filtr tercjowy miernika przybliżono pasmowoprzepustowym filtrem Butterwortha
trzeciego rzędu (podrozdział 2.4.3), który dla pasma o częstotliwości środkowej
$f_c$ ma postać

$$
|H(f)|^2 = \frac{1}{1 + \left[Q_t\left(\dfrac{f}{f_c} - \dfrac{f_c}{f}\right)\right]^{6}},\qquad
Q_t = \frac{1}{10^{0{,}05} - 10^{-0{,}05}} \approx 4{,}33, \label{eq:tercja}
$$

która wynika z podstawienia do wzoru [@eq:butterworth] rzędu $N = 3$ i
przekształcenia pasma dolnoprzepustowego w pasmowe; na granicach tercji,
$f_c \cdot 10^{\pm 0{,}05}$, tłumienie wynosi 3 dB. Program nie zna bezwzględnego
poziomu ciśnienia akustycznego, dlatego w każdej parze wyrównano średni poziom
jedną stałą. Porównanie dotyczy zatem kształtu charakterystyki, na którym opiera
się korekcja, a nie wskazań w dB SPL.

Porównano 20 pasm od 125 Hz do 10 kHz i 18 zapisów miernika: 7 bez korekcji i 11 z
korekcją. Dziennik programu nie odnotował wszystkich przełączeń korekcji, więc jej
stan podczas danego zapisu odczytano z jego widma; drugi możliwy stan pasował do
każdego zapisu o ponad 2,5 dB RMS gorzej, więc przypisanie jest jednoznaczne.
Program zmierzył tor bez korekcji sekwencją MLS i z korekcją szumem różowym; z
każdej z tych odpowiedzi obliczono wynik dla obu pobudzeń.

| Pobudzenie | Stan | Zapisy | Różnica XL2 - program: RMS | Różnica: największa | Odchylenie od płaskiej: XL2 | Odchylenie od płaskiej: program |
|-----|-----|----|----|-------|-----|-----|
| MLS | bez korekcji | 5 | 0,26 dB | -0,63 dB (6,3 kHz) | 3,36 dB | 3,19 dB |
| szum różowy | bez korekcji | 2 | 0,25 dB | +0,57 dB (8 kHz) | 3,31 dB | 3,18 dB |
| MLS | z korekcją | 7 | 0,16 dB | -0,34 dB (10 kHz) | **0,13 dB** | 0,10 dB |
| szum różowy | z korekcją | 4 | 0,18 dB | -0,44 dB (160 Hz) | **0,18 dB** | 0,11 dB |

: Tabela 7.5. Charakterystyka głośnika w komorze bezechowej według miernika XL2 i według programu (przebieg 17; pasma 1/3 oktawy, 125 Hz-10 kHz, średnia z zapisów; odchylenie RMS względem średniego poziomu)

![Rys. 7.5. Miernik NTi XL2 a pomiar programem w komorze bezechowej, wspólny mikrofon pomiarowy: (a) charakterystyka głośnika bez korekcji i z korekcją, (b) różnica obu przyrządów; szare pola - pasma poza oceną (przebieg 17)](figures/out/rys_miernik.png){width=100%}

**Wyniki.** Charakterystyka wyznaczona przez program pokrywa się ze wskazaniami
miernika (tabela 7.5, rysunek 7.5): różnica RMS wynosi 0,16-0,26 dB, a w żadnym z
20 pasm nie przekracza 0,63 dB, podczas gdy poziom głośnika bez korekcji zmienia się
w tym zakresie o ponad 13 dB. Wynikają z tego trzy wnioski:

- **Pomiar jest wiarygodny.** Program odtwarza kształt charakterystyki, łącznie z
  różnicą ponad 10 dB między pasmami 8 i 6,3 kHz, tak jak przyrząd odniesienia.
  Potwierdza to poprawność nagrywania i analizy w programie. Nie jest to natomiast
  sprawdzenie mikrofonu: jego charakterystyka wchodzi jednakowo do obu wyników,
  więc jej ewentualny błąd nie ujawniłby się w różnicy.
- **Korekcja działa akustycznie, a nie tylko w modelu.** Według miernika odchylenie
  od charakterystyki płaskiej zmalało dla MLS z 3,36 do 0,13 dB RMS, a wszystkie
  pasma zmieściły się w ok. ±0,25 dB od średniej. Dla szumu różowego zmalało z 3,31
  do 0,18 dB, z największą odchyłką -0,50 dB przy 160 Hz.
- **Silnik nakłada zadaną krzywą.** Różnica poziomów między stanem z korekcją i bez
  niej, zmierzona wyłącznie miernikiem, zgadza się z charakterystyką filtru FIR do
  0,20 dB RMS dla MLS i 0,21 dB dla szumu różowego (najwięcej 0,56 dB przy
  6,3 kHz). W tym porównaniu mikrofon, głośnik i widmo pobudzenia skracają się.

Największe różnice między przyrządami występują bez korekcji przy 6,3 i 8 kHz, na
zboczach głębokiego dołka charakterystyki głośnika (ok. 6 kHz). Wynik w paśmie
silnie zależy tam od kształtu filtru tercjowego, który w obliczeniach jest tylko
przybliżony (wzór [@eq:tercja]). Różnic o podobnej wielkości w innych
miejscach (dla MLS -0,57 dB przy 125 Hz i -0,45 dB przy 10 kHz) nie wyjaśniono.
Poza ocenianym zakresem, na stromych spadkach przy 100 Hz i 16 kHz, miernik
wskazywał o 0,8-1,3 dB mniej niż program.

**Zastrzeżenia.** Wynik programu z korekcją opiera się na jednym podejściu szumem
różowym: pierwsze z trzech nie zawierało sygnału, a drugie było przesterowane.
Podejście to różni się jednak od iloczynu charakterystyki bez korekcji i filtru FIR
najwyżej o 0,32 dB w pasmach. Powtarzalność pomiarów programem bez korekcji
wyniosła 0,15 dB, czyli nieco więcej niż wymagane 0,1 dB. Zapisy miernika były
krótkie (3-14 s); najkrótszy odbiega od programu o 0,39 dB RMS, pozostałe o
0,14-0,27 dB. Zgodność potwierdzono dla jednego głośnika, jednego kanału i jednego
położenia mikrofonu.

**Pętla programu w tej samej sesji.** Przed użyciem miernika wykonano pełną pętlę w
programie. W ocenie gęstej (od 100 Hz do 13,5 kHz) odchylenie zmalało z 3,85 do
1,74 dB RMS przy przewidywaniu 1,69 dB. Pozostała część pochodzi głównie ze spadków
na krańcach pasma głośnika, których korekcja celowo nie wypełnia. Między nimi, od
115 Hz do 10,8 kHz, charakterystyka mieści się w ±1 dB, a dołek przy ok. 6 kHz,
sięgający wcześniej -11 dB, został wypełniony (rysunek 7.6a). Na samych krańcach
korekcja obniżyła poziom, np. przy 92 Hz z -8,4 do -12,9 dB, zgodnie z
przewidywaniem modelu (-12,5 dB). Drugą krzywą wyznaczono dla krzywej docelowej
Harman (podrozdział 6.4.3; rysunek 7.6b): odchylenie od niej, liczone tak samo,
zmalało z 4,24 do 1,51 dB RMS przy przewidywaniu 1,46 dB. W obu przypadkach błąd
modelu w ocenie pasmowej nie przekroczył 0,3 dB.

![Rys. 7.6. Pętla korekcji programu w komorze bezechowej, tryb odwrotny: (a) cel płaski, (b) cel - krzywa Harman; wygładzenie 1/6 oktawy, 0 dB - średni poziom w zakresie oceny gęstej, szare pola - częstotliwości poza nią (przebieg 17)](figures/out/rys_przebieg17_petla.png){width=100%}

## Defekty wykryte przez testy na żywo

Testy na żywo wykryły defekty, których nie znalazły testy automatyczne, ponieważ
opierały się na tym samym błędnym założeniu co kod. Tabela 7.6 zawiera te, do
których odwołuje się praca. Numery F1-F30 pochodzą z dokumentacji projektu
(F1-F22 z pliku `LIVE_TEST_PLAN.md`, F23-F30 z `TEST_RESULTS.md`), a #3 to numer
zgłoszenia w repozytorium. Ustalenia pominięte w tabeli dotyczą głównie samego
stanowiska testowego i maszyn wirtualnych.

| Nr | Defekt | Skutek | Jak wykryto i naprawiono |
|--|--------|--------|--------|
| #3 | solver graficzny odwracał pomiar pasmo po paśmie | korekcja psuła pasma sąsiednie (+1,40 → -3,16 dB) | pomiar w pomieszczeniu; solver kaskadowy z ograniczeniami |
| F4 | dekonwolucja zachowywała 256 próbek przed szczytem odpowiedzi | błąd -0,79 / -0,52 dB przy 31 / 62 Hz | walidacja offline; okno 4096 próbek |
| F8 | moduł PipeWire nie był wcześniej kompilowany | demona linuksowego nie dało się zbudować (trzy błędy kompilacji z PipeWire 1.0.5) | pierwsza kompilacja w VM; poprawki zgodne z API 1.0 |
| F9 | demon nie śledził częstotliwości grafu PipeWire | 0,92 dB błędu przy 44,1 kHz | L5; częstotliwość z zegara grafu |
| F10 | wywołanie pętli PipeWire w trakcie jej deinicjalizacji | błąd segmentacji przy co drugim zamknięciu | L5, zrzut pamięci; wspólna blokada przy zamykaniu |
| F12 | znaki ramek w wyjściu CLI | błąd kodowania cp1252 przy przekierowaniu, każde wywołanie z GUI kończyło się błędem | VM Windows; wyłącznie ASCII, test z cp1252 |
| F15 | wpis katalogu APO pod kluczem, którego Windows nie czyta | APO nigdy nie trafiało do silnika | L4 w VM; poprawny klucz, test tylko do odczytu na HKLM |
| F16 | klucz `FxProperties` odmawia zapisu także kontu SYSTEM | instrukcja instalacji nie działała | L4 w VM; zapis z uprawnieniami kopii zapasowej |
| F17 | APO odmawiało agregacji COM | `audiodg` ładował DLL i działał bez niej | log diagnostyczny wywołań; ręczny `IUnknown` |
| F20 | częstotliwość zapisana z trzema cyframi po kropce | Equalizer APO mnożył ją przez 1000; filtr za Nyquistem zwykle wyciszał wyjście | L2 w VM; dwa miejsca po przecinku, test z portem parsera |
| F23 | auto-EQ zużywał filtry na znoszącą się parę | gorszy wynik niż korektor graficzny | komora bezechowa; półki i waga krawędzi |
| F24 | powtarzalność pomiaru 0,12 dB przy -30 dBFS | kryterium 0,1 dB nieosiągalne z tym mikrofonem (SNR ok. 20 dB) | komora bezechowa; nierozstrzygnięte: zmienić musi się poziom albo kryterium |
| F25 | cisza 16-bitowa brana za zgubione próbki | fałszywe odrzucenie pomiarów | L7; kryterium względem szczytu, test |
| F27 | odłączone po uruchomieniu strumieni urządzenie uznawane za błąd krytyczny | trwały brak dźwięku mimo działającego procesu | L7.5 na DC04U; na brakujące urządzenie demon czeka, test |
| F28 | przesunięcie zegarów przetwornika i mikrofonu (-70 ppm) nieuwzględnione | MLS do 22,73 dB od sweepu, 20,6 dB rozrzutu między podejściami | pomieszczenie (przebieg 16); pomiar przesunięcia i przepróbkowanie nagrania, testy |
| F29 | zgubiony bufor w strumieniu pomiarowym | przesunięcie odczytane jako +1939 ppm, odpowiedź o 5 dB błędna przy 500 Hz | pomieszczenie (przebieg 16); takie podejście jest powtarzane, test |
| F30 | powiadomienia Windows mieszane z sygnałem testowym przez most | przesterowane podejścia | pomieszczenie (przebieg 16); tryb „Nie przeszkadzać”, powtarzanie przesterowanych i zagłuszonych podejść, test |
| bez numeru | APO zgłaszało limit jednej instancji i nie wymagało zgodnej częstotliwości wejścia i wyjścia | drugi program nie mógł odtwarzać dźwięku, a strumienie 44,1 kHz trzeszczały na urządzeniu 48 kHz | codzienne użycie na MAYA44 (14 grudnia); nowe właściwości rejestracyjne i test, bez ponownej instalacji i pomiaru |

: Tabela 7.6. Defekty wykryte w testach na żywo, do których odwołuje się praca

Dwa z nich zasługują na komentarz. Defektu F17 nie pokazywała żadna wcześniejsza
obserwacja: rejestracja kończyła się sukcesem, a proces `audiodg.exe` ładował
bibliotekę, co uznawano za dowód działania. Wykryła go dopiero wersja
diagnostyczna, zapisująca każde wywołanie `QueryInterface`; test automatyczny
uznawał odmowę agregacji za zachowanie poprawne. Defekt F20 dotyczył
nieudokumentowanej reguły zewnętrznego programu: testy czytały wygenerowaną liczbę
dosłownie, więc przechodziły, mimo że ok. 90% filtrów parametrycznych było
interpretowanych jako filtry powyżej częstotliwości Nyquista. Oba przypadki
potwierdzają przyjętą strategię: weryfikacja musi kończyć się pomiarem sygnału,
który rzeczywiście dociera do przetwornika.

## Ocena spełnienia wymagań

Tabela 7.7 zestawia wymagania z rozdziału 4 z wynikami, które potwierdzają ich
spełnienie.

| Wymaganie | Ocena | Podstawa |
|-----|----|----------|
| WF1 pomiar | spełnione | zgodność z miernikiem XL2 do 0,26 dB RMS (przebieg 17); trzy metody zgodne do 0,2 dB w komorze bezechowej (przebieg 14); w pomieszczeniu MLS zgodny ze sweepem do 0,35 dB, szum różowy tylko do 4 kHz (przebieg 16) |
| WF2 generowanie | spełnione | mniejsze odchylenie po korekcji we wszystkich czterech zmierzonych trybach (tabela 7.4); według miernika 3,36 → 0,13 dB (przebieg 17); tryb FIR sprawdzono tylko obliczeniowo; wytyczną W2 spełnia domyślnie tylko tryb FIR, pozostałe tryby auto-EQ mają do tego opcję |
| WF3 kanały | spełnione | krzywe osobne dla kanałów w L2, L5 i L7, błąd do 0,1 dB |
| WF4 czas rzeczywisty | spełnione | L4, L5 i L7; 28 zmian krzywej podczas odtwarzania bez przerwy (L5) |
| WF5 weryfikacja | spełnione | RMS po korekcji do 0,03 dB od przewidywania w komorze (przebieg 14), do 0,15 dB w pomieszczeniu (ocena gęsta, przebieg 16) |
| WF6 edycja ręczna | spełnione | testy automatyczne warstw i importu, zgodność z modelem do $10^{-6}$ dB |
| WF7 sterowanie | spełnione | testy IPC w obu systemach |
| WN1 czas rzeczywisty | spełnione | przegląd kodu; 10 min pracy bez niedopełnień i przepełnień bufora (L7.4) |
| WN2 dokładność | spełnione | błąd do 0,1 dB w L2, L4, L5 i L7 poniżej pełnej skali; wyjątkiem są strome krzywe `GraphicEQ` w Equalizer APO (0,78 dB) |
| WN3 opóźnienie | spełnione | testy automatyczne: opóźnienie FIR równe 255 próbkom; bufor 40 ms utrzymany przez 10 min (L7.4) |
| WN4 bezpieczeństwo | spełnione | testy automatyczne GUI i narzędzia pomiarowego |
| WN5 nieinwazyjność | spełnione | `config.txt` po sesji identyczny z oryginałem (suma kontrolna SHA-256, L2); siedem wartości rejestru przywróconych po teście L4 |
| WN6 przenośność | spełnione | ten sam rdzeń zbudowany i sprawdzony kompilatorami GCC (Linux) i MSVC (Windows); L5 i L7 |
| WN7 testowalność | częściowo | testy automatyczne każdego modułu (tabela 7.2) i poziomy L0-L5; nie wykonano L6 i L7.6 |
| WN8 odporność na awarie | częściowo | start bez przetwornika i jego późniejsze podłączenie (L7.5); odłączenie podczas odtwarzania po poprawce sprawdzono tylko testami automatycznymi; start z niepoprawnym presetem - test automatyczny |

: Tabela 7.7. Spełnienie wymagań

Do wykonania pozostały trzy testy: obsługa GUI według pełnej listy kroków (L6), przebieg całej pętli w GUI z demonem i mikrofonem (L7.6) oraz uruchamianie demona przy logowaniu po ponownym starcie systemu.
