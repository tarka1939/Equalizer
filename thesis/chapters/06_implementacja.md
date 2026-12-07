# IMPLEMENTACJA

Rozdział opisuje implementację modułów w kolejności od rdzenia przetwarzania
do interfejsu użytkownika. Kod źródłowy liczy ok. 34 tys. wierszy: rdzeń DSP
ok. 4,8 tys., demon ok. 4,9 tys., APO ok. 3,2 tys. (bez dołączonej biblioteki
KissFFT), GUI ok. 6,4 tys. i CurveGen ok. 15,4 tys. (łącznie z testami i
narzędziami). Repozytorium jest zarządzane systemem Git; każda zmiana
powstawała na osobnej gałęzi i trafiała do gałęzi głównej przez *pull request*.

## Rdzeń przetwarzania sygnałów

### FilterBank - kaskada filtrów dwukwadratowych

Klasa `DSP::FilterBank` przechowuje listę do 128 specyfikacji filtrów
(`FilterSpec`: typ, częstotliwość, dobroć, wzmocnienie, flaga włączenia, maska
kanałów) i projektuje z nich współczynniki. Wzory ośmiu typów przepisano z
kodu źródłowego Equalizer APO (`BiQuad.cpp`), a test
`EveryType_IsEqualizerApoBiquad_AtEveryRate` porównuje wynik próbka po próbce
z niezależną implementacją wzorcową przy 48, 96 i 192 kHz. Dzięki temu własny
silnik projektu i Equalizer APO stosują dokładnie te same filtry, a konfiguracja
zweryfikowana w jednym z nich jest wiarygodna w drugim.

Metoda `SetFilters()` najpierw sprawdza całą listę (wartości skończone,
długość, niepusta maska, zakresy wzmocnień) i przy dowolnym błędzie odrzuca ją
w całości. Projekt współczynników odbywa się do tablicy nieaktywnej, po czym
metoda `Publish()` udostępnia ją wątkowi audio jednym zapisem atomowym:

```cpp
void FilterBank::Publish() noexcept {
    const uint32_t inactive = m_active.load(std::memory_order_relaxed) ^ 1u;
    // ... współczynniki zaprojektowano wcześniej w m_tables[inactive] ...
    m_active.store(inactive, std::memory_order_release);
}

void FilterBank::Process(const float* in, float* out,
                         uint32_t frames, uint32_t channels) noexcept {
    const Table& t = m_tables[m_active.load(std::memory_order_acquire)];
    // cały bufor jednym, spójnym zestawem współczynników t
}
```

Przetwarzanie odbywa się filtr po filtrze w postaci bezpośredniej I, ze
współczynnikami i stanem w podwójnej precyzji oraz próbkami zaokrąglanymi do
float między filtrami - tak jak w Equalizer APO. Kanał spoza maski filtru
przechodzi przez niego bez zmian, a jego stan pozostaje nietknięty; tak
realizowana jest korekcja osobna dla każdego głośnika. Po filtrach stosowane
są wzmocnienia kanałów (do 8). Ponowne wywołanie `Prepare()` przy innej
częstotliwości próbkowania przeprojektowuje te same specyfikacje, więc
zmiana częstotliwości strumienia nie zmienia położenia filtrów.

### PartitionedConvolver - etap FIR

Klasa `DSP::PartitionedConvolver` realizuje jednolicie partycjonowany splot
metodą *overlap-add* z linią opóźniającą w dziedzinie częstotliwości
(podrozdział 2.5). Każdy nowy blok $B$ próbek jest dopełniany zerami do $N$
punktów; po transformacji odwrotnej pierwsze $B$ próbek wraz z „ogonem”
przeniesionym z poprzednich bloków tworzy wyjście, a pozostałe $N - B$ próbek
jest dodawane do ogona dla kolejnych bloków. Przy bloku $B = 256$ ramek filtr jest dzielony na
$P = \lceil M/256 \rceil$ fragmentów, transformowanych raz, poza wątkiem audio,
FFT o rozmiarze $N \ge 2B$. Na każdy blok i kanał wątek audio wykonuje jedną
FFT w przód, mnożenie z akumulacją przez fragmenty, które filtr rzeczywiście
wypełnia, i jedną FFT odwrotną; dla filtru o 65 536 współczynnikach jest to
ok. 257 zespolonych mnożeń z dodawaniem na próbkę. Opóźnienie wynosi
$B - 1 = 255$ ramek (5,3 ms przy 48 kHz) niezależnie od długości filtru.

FFT dostarcza dołączona biblioteka KissFFT. Przeanalizowano jej kod pod kątem
alokacji: dla rozmiarów o czynnikach pierwszych 2, 3 i 5 każdy etap
transformacji przechodzi przez wyspecjalizowane procedury o podstawie 2, 3, 4
lub 5, a jedyna ścieżka mogąca alokować pamięć (ogólny „motylek” dla innych
podstaw) nie jest używana. Rozmiary FFT są dobierane właśnie tak, co sprawdza
osobny test. Para transformacji KissFFT nie jest normalizowana, więc czynnik
$1/N$ wliczono raz do widma filtru, a nie do każdej próbki.

Poprawność sprawdzono porównaniem ze splotem bezpośrednim dla długości 1,
$B-1$, $B$, $B+1$, $3B+7$, 2000 i 20 000 współczynników, przy dowolnym podziale
sygnału na porcje (różnica względna $2{,}7\cdot 10^{-7}$ dla 20 000
współczynników) oraz z wcześniejszym silnikiem `OverlapAdd`, pozostawionym w
repozytorium jako wzorzec.

W repozytorium pozostawiono także wariant tej samej metody oparty na
*overlap-save* (`PartitionedConvolverOls`), który był pierwszą wersją etapu
FIR. Nie dopełnia on bloku zerami, lecz przechowuje ostatnie $N$ próbek
wejścia, a zamiast dodawać ogon, odrzuca początkowe $N - B$ próbek
transformaty odwrotnej. Oba warianty mają ten sam koszt (jedna FFT w przód i jedna
odwrotna o rozmiarze $2B$ oraz $P$ mnożeń widm na blok) i to samo opóźnienie,
a ich wyjścia różnią się tylko błędem zaokrągleń (względnie
$3{,}3\cdot 10^{-7}$ dla filtru o 20 000 współczynników). Różnią się
zachowaniem przy zmianie filtru: w *overlap-save* nowy filtr działa od
następnego bloku, a w *overlap-add* pierwszy blok po zmianie zawiera jeszcze
ogon starego filtru, co daje jednoblokowe (5,3 ms) płynne przejście zamiast
skokowej zmiany. W torze sygnału zastosowano *overlap-add*; wariant
*overlap-save* jest objęty tymi samymi testami i służy jako dowód koncepcji.

### EqPipeline

`DSP::EqPipeline` łączy oba etapy: jeśli skonfigurowano FIR, najpierw splot,
potem kaskada IIR. Etap jest pomijany, gdy nie zmienia sygnału - IIR liczy się
jako aktywny, jeśli jakikolwiek włączony filtr zmienia sygnał (filtr ze
wzmocnieniem różnym od zera albo dowolny LP, HP, BP, NO, AP) lub któreś
wzmocnienie kanału jest niezerowe. Płaska krzywa kosztuje więc tylko kopię
bufora, a nikt nie płaci opóźnienia FIR, jeśli go nie używa. Przed potokiem
host stosuje preamp, a po nim obcięcie do zakresu $[-1, 1]$, które zamienia też
ewentualne wartości NaN na zero.

### PresetFile - parser presetów

APO czyta preset z pliku, a parser działający wewnątrz systemowego procesu
audio musi być odporny na dowolne dane wejściowe. `DSP::PresetFile` jest
ścisłym parserem JSON napisanym bez zależności zewnętrznych: przestrzega
gramatyki liczb i sekwencji ucieczki, odrzuca powtórzone klucze, dane po końcu
dokumentu i zbyt głębokie zagnieżdżenie, nie zależy od ustawień regionalnych i
sprawdza każde ograniczenie schematu. Plik niepoprawny w jakimkolwiek miejscu
jest odrzucany w całości z podaniem ścieżki błędnego pola.

## Obiekt Audio Processing Object dla Windows

### Rola APO w silniku audio

Silnik audio Windows (proces `audiodg.exe`) przetwarza strumień każdego
urządzenia przez łańcuch obiektów APO, będących obiektami COM wskazanymi w
rejestrze dla danego punktu końcowego [@ms_apo]. Własne APO projektu
(`Equalizer.dll`) implementuje interfejsy `IAudioProcessingObject`,
`IAudioProcessingObjectRT`, `IAudioProcessingObjectConfiguration` i
`IAudioSystemEffects`. Najważniejsze są dwie metody:

- `LockForProcess()` - wywoływana, gdy silnik ustala format; odczytuje
  częstotliwość próbkowania i liczbę kanałów, przygotowuje `EqPipeline`,
  ustawia krzywą domyślną, wczytuje plik presetu i uruchamia obserwatora pliku;
- `APOProcess()` - wywoływana w wątku czasu rzeczywistego dla każdego bufora;
  stosuje preamp, potok i obcięcie. Obliczenia wydzielono do funkcji
  `ApoDsp::ProcessBlock()`, niezależnej od COM, dzięki czemu testuje się je na
  każdej platformie.

### Agregacja COM

Silnik audio tworzy każde APO jako obiekt **zagregowany**: wywołuje fabrykę klas
z własnym, zewnętrznym interfejsem `IUnknown` [@ms_com_aggregation]. Pierwsza
wersja klasy była zbudowana na szablonie `RuntimeClass` biblioteki WRL, który
agregacji nie obsługuje, a fabryka odpowiadała błędem
`CLASS_E_NOAGGREGATION`. W efekcie `audiodg.exe` ładował bibliotekę, po czym
uruchamiał punkt końcowy bez niej - dźwięk był bit w bit nieprzetworzony
(defekt F17, rozdział 7). Klasa `Equalizer` implementuje obecnie `IUnknown`
ręcznie: metody jej interfejsów delegują do zewnętrznego obiektu, a
zagnieżdżony, niedelegujący `InnerUnknown` posiada licznik referencji i
odpowiada na `QueryInterface`. Zachowanie to utrwalają testy jednostkowe
symulujące wywołanie silnika.

### Rejestracja i instalacja

Instalacja wymaga trzech kroków z uprawnieniami administratora: rejestracji
COM i wpisu w katalogu APO (`regsvr32`, klucz
`HKLM\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects`), wpisania
identyfikatora klasy do właściwości `FxProperties` urządzenia (slot efektu
strumienia, `{d04e05a6-…},5`) oraz restartu usługi audio. Każdy z tych kroków
okazał się źródłem błędu (rozdział 7): wcześniejsza wersja zapisywała wpis
katalogu pod kluczem, którego Windows nie czyta; klucz `FxProperties` odmawia
zapisu nawet kontu SYSTEM, więc skrypt instalacyjny otwiera go z uprawnieniami
kopii zapasowej i przywracania, zapisując wcześniej wszystkie oryginalne
wartości; wpisanie APO jednocześnie do slotu strumienia i trybu powoduje dwukrotne
zastosowanie krzywej. Niepodpisane APO wymaga ponadto wyłączenia ochrony
procesu `audiodg` (`DisableProtectedAudioDG`). Skrypt testowy
`host_l4.ps1` wykonuje instalację, pomiar i pełne cofnięcie zmian.

### Obserwator pliku presetu

APO nie ma kanału IPC; krzywą czyta z pliku `apo_preset.json` w katalogu
`%ProgramData%\SystemEqualizer`. Póki strumień jest aktywny,
wątek obserwatora co 250 ms sprawdza rozmiar i czas modyfikacji pliku i po
zmianie wczytuje go ponownie. Obserwator zmienia krzywą wyłącznie metodami
publikującymi przez podwójny bufor (`SetFilters`, `SetImpulseResponse`,
`ClearImpulseResponse`) oraz atomowym preampem; `Prepare()` pozostaje w
`LockForProcess()`, po zatrzymaniu obserwatora. Odczyty dzieli co najmniej
50 ms, aby dwie publikacje nie trafiły w jedno wywołanie `APOProcess()`. Plik
niepoprawny lub zawierający FIR dla innej częstotliwości niż strumień jest
odrzucany, a grająca krzywa pozostaje. Test przepisuje plik 40 razy, podczas
gdy inny wątek bez przerwy wywołuje `APOProcess()`, i sprawdza, że wyjście
pozostaje skończone i pełnej długości.

## Demon eq-daemon

### Stan i wątek sterujący

Demon jest samodzielnym procesem: otwiera backend audio, uruchamia serwer IPC
i wątek sterujący. Serwer IPC zapisuje żądaną zmianę w strukturze `EqState` i
budzi wątek sterujący, który projektuje filtry lub widmo FIR i publikuje je
przez podwójne bufory `EqPipeline`. Wątek audio czyta tylko wartości atomowe.
We wczesnej wersji wywołanie zwrotne audio samo konsumowało oczekujące zmiany -
i wtedy wykonywało funkcje trygonometryczne, a dla `set_fir` także alokację i
pełną FFT, łamiąc wymaganie WN1; przeniesienie tej pracy do wątku sterującego
usunęło problem.

Protokół JSON-line jest parsowany przez prosty, ręcznie napisany analizator
wyszukujący klucze w linii; wystarcza on dla stałego zestawu poleceń, a
wartości liczbowe są sprawdzane (np. NaN i nieskończoności są odrzucane, bo
zapisane w stanie filtru unieruchomiłyby go na zawsze). Przy starcie demon
może wczytać preset (`--preset PLIK`) tą samą ścieżką kodu co polecenia
`set_*`; plik niepoprawny jest zapisywany w dzienniku, a demon startuje z
płaską krzywą - gdy domyślne wyjście systemu jest skierowane do demona,
odmowa startu oznaczałaby ciszę.

### Backend PipeWire

W systemie Linux demon rejestruje węzeł filtra PipeWire z dwoma portami
wejściowymi i dwoma wyjściowymi [@pipewire]. Wywołanie zwrotne przeplata
bufory planarne, przetwarza je potokiem i rozplata z powrotem. Kod ten przez
długi czas był jedynie czytany względem dokumentacji API, ponieważ żadna
maszyna deweloperska nie miała bibliotek PipeWire. Pierwsza rzeczywista
kompilacja i uruchomienie w maszynie wirtualnej ujawniły trzy defekty (F8-F10):
błędy kompilacji wynikające z różnic w API PipeWire 1.0, brak śledzenia
częstotliwości próbkowania grafu (porty filtra negocjują format bez
częstotliwości, więc trzeba ją odczytywać z zegara grafu w każdym cyklu; przy
grafie 44,1 kHz krzywa zaprojektowana dla 48 kHz miała 0,9 dB błędu) oraz
sporadyczny błąd segmentacji przy zamykaniu, wynikający z wywołania funkcji
pętli PipeWire z innego wątku w trakcie jej deinicjalizacji. Po poprawkach
demon przechodzi wszystkie testy w działającym grafie PipeWire.

### Backend WASAPI - most między urządzeniami

W systemie Windows proces użytkownika nie może wstawić się w strumień innej
aplikacji (do tego służy APO). Demon działa więc jako **most** (rysunek 6.1):
przechwytuje dźwięk wyjścia źródłowego w trybie *loopback* [@ms_loopback] -
najlepiej cichego kabla wirtualnego, np. VB-CABLE [@vbcable], ustawionego
jako domyślne wyjście systemu - przetwarza go i odtwarza na właściwym
przetworniku.

![Rys. 6.1. Demon jako most WASAPI między kablem wirtualnym a przetwornikiem](figures/out/diagram_wasapi.png){width=100%}

Przechwytywanie i odtwarzanie są taktowane dwoma niezależnymi zegarami, więc
jeden zawsze jest nieco szybszy. Pomiędzy nimi stoi bufor dryfu
(`DriftBuffer`) utrzymujący docelowe wypełnienie (domyślnie 40 ms): przy
nadmiarze ponad cel i zapas odrzuca próbki (*overrun*), a gdy się opróżni,
odtwarza ciszę i napełnia się ponownie (*underrun*). Przechwytywanie
*loopback* nie dostarcza pakietów, gdy nic nie gra, dlatego wyczerpanie bufora
po zatrzymaniu źródła jest traktowane jako bezczynność, a nie błąd. Liczniki
zdarzeń są dostępne w `get_state`, a narzędzie pomiarowe powtarza pomiar, jeśli
któryś z nich zmienił się w jego trakcie - zakłócenie nie może więc stać się
częścią krzywej. Strumień, który zawiedzie (odłączenie urządzenia, zmiana
formatu), jest zamykany i otwierany ponownie po 1 s.

## CurveGen - pomiar i generowanie korekcji

### Pomiar

Narzędzia pomiarowe (`CurveGen/tools/`) korzystają z biblioteki
`sounddevice`. Ponieważ niektóre interfejsy audio (np. czterokanałowy ESI
MAYA44 USB) otwierają strumień tylko z pełną liczbą kanałów, narzędzia próbują
kolejno liczby kanałów zgłaszanej przez urządzenie, dwóch i jednego, i używają
pierwszej działającej. Odpowiedź impulsową wyznaczają trzy metody z
podrozdziału 2.6, zaimplementowane w module `excitation.py` i `sweep.py`.
Przed użyciem każdą zweryfikowano offline: sygnał przepuszczano przez filtr o
znanej odpowiedzi, a odzyskaną odpowiedź porównywano z wzorcem; trzy metody
zgadzają się w granicach 0,5 dB w zakresie 40 Hz-16 kHz.

### Pasmo korekcji

Funkcja `flatten.passband` wyznacza zakres, w którym głośnik rzeczywiście gra:
od mediany poziomu w paśmie 200 Hz-2 kHz idzie na zewnątrz, aż poziom
wygładzony do 1/3 oktawy spadnie o 10 dB, a wewnątrz każdej krawędzi stosuje
łagodne wygaszenie szerokie na 1/3 oktawy. Dodatkowo `measurement.snr_range`
ogranicza zakres do częstotliwości, w których pomiar jest co najmniej 10 dB
ponad tłem. Reguła ta powstała po pierwszym pomiarze na żywo: głośnik mierzący
-33 dB przy 20 Hz i -60 dB przy 20 kHz otrzymał dziesięć filtrów +12 dB na
krańcach pasma, a automatyczny preamp wyniósł -56 dB, praktycznie wyciszając
głośnik. Rysunek 6.2 pokazuje działanie reguły na modelu głośnika.

![Rys. 6.2. Krzywa docelowa korekcji bez ograniczenia pasma i z wygaszeniem poza pasmem głośnika (szare obszary)](figures/out/rys_pasmo.png){width=100%}

### Solver korekcji graficznej

Korektor graficzny ma dziesięć filtrów szczytowych w stałych pasmach ISO, ze
wspólną dobrocią $Q = 1$. Naturalna implementacja - ustawienie wzmocnienia
każdego pasma na odwrotność pomiaru w jego środku - jest błędna, ponieważ
pasma o szerokości oktawy, oddalone o oktawę, silnie się nakładają. Na
rzeczywistym sprzęcie korekcja -6,85 dB przy 62 Hz ściągnęła pasmo 125 Hz o
dodatkowe 2-3 dB, zamieniając poprawne +1,40 dB w -3,16 dB. Solver
`solve_cascade_gains` rozwiązuje więc wszystkie wzmocnienia naraz, jako zadanie
najmniejszych kwadratów z ograniczeniami:

$$
\min_{g}\; \lVert A g - t \rVert^2 + \lambda \lVert g \rVert^2
\quad\text{przy}\quad |g_j| \le G_{\max},
$$

gdzie $t$ jest krzywą docelową na logarytmicznej siatce częstotliwości, a
kolumna $j$ macierzy $A$ jest odpowiedzią pasma $j$ przy jednostkowym
wzmocnieniu (w decybelach). Ponieważ kształt zboczy filtru szczytowego zależy
nieco od jego wzmocnienia, rozwiązanie jest następnie poprawiane iteracjami
Gaussa-Newtona względem dokładnej odpowiedzi kaskady; zbiega w czterech
iteracjach. Do rozwiązania zadania z ograniczeniami użyto funkcji
`scipy.optimize.lsq_linear` [@virtanen2020].

### Solver parametryczny

Mody pomieszczenia nie leżą w środkach pasm ISO, a wąski mod wymaga filtru o
dużej dobroci umieszczonego dokładnie na nim. Solver parametryczny
(`parametric.py`) wybiera dla każdego filtru częstotliwość, dobroć i
wzmocnienie. Działa zachłannie z łącznym dopracowaniem:

1. umieszcza filtr w punkcie największego pozostałego odchylenia, z dobrocią
   oszacowaną z szerokości odchylenia w połowie wysokości;
2. dopasowuje łącznie wszystkie parametry (`scipy.optimize.least_squares`),
   z częstotliwością w skali $\log_{10}$, by zakresy parametrów były
   porównywalne;
3. scala filtry o zbliżonych częstotliwościach i przycina zbędne;
4. kończy, gdy kolejny filtr nie poprawia wyniku o zadany próg - liczba
   filtrów (domyślnie 15) jest górną granicą, nie wartością docelową.

Reszta jest centrowana, ponieważ stałe przesunięcie w decybelach to głośność,
a nie kształt. Wyjątkiem od kryterium zatrzymania są filtry wypełniające wąski
dołek - dołek szeroki na 1/6 oktawy ledwie wpływa na RMS całego pasma, lecz
jest słyszalny. Reguła ta pozostaje w napięciu z zasadą omijania dołków
interferencyjnych (rozdział 2) [@toole2018]: solver parametryczny wypełnia
dołek o głębokości od 1 dB, o ile mieszczą go ograniczenia wzmocnienia i
dobroci, i nie odróżnia dołka interferencyjnego od modalnego. Dlatego
wykrywanie wąskich wycięć, stałe w trybie odwrotnym, można włączyć także w
trybie parametrycznym (`--notch-depth`, np. 6 dB): dołek co najmniej tak
głęboki względem średniej z oktawy i nie szerszy niż 1/3 oktawy jest wtedy
dla dopasowania zastąpiony tą średnią. Domyślnie opcja jest wyłączona.
Solver próbuje też wariantu z półką dolną i górną (LSC, HSC)
dla szerokiego kształtu i wybiera lepszy wynik. Rysunek 6.3 porównuje trzy
podejścia na syntetycznym pomieszczeniu z dwoma modami basowymi i kilkoma
szerszymi nierównomiernościami; wykres policzono kodem projektu.

![Rys. 6.3. Charakterystyka pomieszczenia syntetycznego przed korekcją i po korekcji trzema solverami (model)](figures/out/rys_solvery.png){width=100%}

Korektor graficzny, niezależnie od solvera, nie jest w stanie stłumić wąskich
modów (RMS ok. 1,8 dB), natomiast korekcja parametryczna sprowadza odchylenie
do ok. 0,1 dB. Przewaga solvera kaskadowego nad punktowym jest na tym
przykładzie niewielka, lecz na rzeczywistym pomiarze, gdzie największe
defekty leżały w sąsiednich pasmach, decydowała o poprawności wyniku
(rozdział 7). Dla pomieszczeń syntetycznych o znanej odpowiedzi solver
parametryczny osiąga największy błąd 0,56 dB dla modu +10 dB przy 90 Hz
($Q = 6$) wobec 6,70 dB dla stałej siatki.

Zgodnie z rozdziałem 2 solver może też opcjonalnie ograniczać korekcję
powyżej częstotliwości przejściowej pomieszczenia (`--transition-hz`,
proponowana wartość 300 Hz). Powyżej niej filtry szczytowe mają dobroć co
najwyżej 2 (`--above-max-q`), a podbicie każdego filtru, także półki górnej,
wynosi co najwyżej +3 dB (`--above-max-boost`); ograniczenia narastają w
ciągu jednej oktawy, by nie tworzyć progu. Solver dopasowuje wtedy dobroć i
wzmocnienie jako ułamki wartości dopuszczalnych przy danej częstotliwości, a
przy wyłączonej opcji wynik jest identyczny jak bez niej. Opcję sprawdzono
testem na syntetycznym pomieszczeniu z kilkoma punktami odsłuchu: korekcja
dopasowana w jednym punkcie, oceniana w pozostałych, była z ograniczeniem
bliższa płaskiej powyżej 300 Hz, a w punkcie pomiaru poniżej 300 Hz prawie
nie traciła. Efekt był wyraźny przy wygładzaniu zmiennym, które ukazuje
odbicia w danym punkcie, a niewielki przy domyślnym wygładzaniu 1/3 oktawy.
Pomiaru w rzeczywistym pomieszczeniu jeszcze nie wykonano, dlatego
ograniczenie jest domyślnie wyłączone.

### Warstwowy projekt korekcji

Użytkownik nie edytuje jednej krzywej, lecz projekt złożony z czterech warstw,
których odpowiedzi (w decybelach) się sumują:

| Warstwa | Zawartość |
|--|---------|
| `auto` | filtry wyznaczone automatycznie z pomiaru; każdy można wyłączyć |
| `graphic` | korektor graficzny ISO 10, 15 lub 31 pasm (domyślnie 31), ±12 dB |
| `user` | dowolne filtry użytkownika, w tym półki narożne i strome LP / HP do 48 dB/okt. |
| `curve` | dowolna krzywa jako punkty częstotliwość-wzmocnienie, realizowana jako minimalnofazowy FIR |

: Tabela 6.1. Warstwy projektu korekcji

Typy, których silnik nie ma bezpośrednio (np. półka określona częstotliwością
narożną i nachyleniem albo filtr Butterwortha 48 dB/okt.), są rozwijane do
sekcji dwukwadratowych dokładnie tak, jak robi to Equalizer APO, więc wszystkie
silniki wykonują ten sam łańcuch. Warstwa krzywej jest interpolowana liniowo w
decybelach po logarytmie częstotliwości (tak jak `GraphicEQ` w Equalizer APO)
i przekształcana w minimalnofazowy filtr FIR o 16 384 współczynnikach metodą
składania cepstrum rzeczywistego na 16-krotnie nadpróbkowanej siatce; od
20 Hz w górę odbiega od krzywej o mniej niż 0,016 dB przy 44,1 i 48 kHz.

Poza trybem parametrycznym dostępne są dwa tryby automatyczne: **FIR**
(najwyżej cztery szerokie filtry dla ogólnego kształtu i precyzyjna reszta jako
FIR) oraz **odwrotność** (cała korekcja jako FIR, z pominięciem martwych stref
i wąskich dołków interferencyjnych głębszych niż 6 dB, które podbicie tylko
kosztowałoby zapas wysterowania).

### Eksport do Equalizer APO i import

Moduł `eqapo_export.py` zapisuje korekcję w składni Equalizer APO, np.:

```
Preamp: -5.37 dB
Filter 1: ON PK Fc 62.37 Hz Gain -6.10 dB Q 4.20
Filter 2: ON HSC Fc 8000 Hz Gain -2.50 dB Q 0.71
Channel: L
Filter 3: ON PK Fc 118.4 Hz Gain -3.20 dB Q 6.00
Channel: all
```

Kolejność ma znaczenie: polecenie `Channel:` zawęża zarówno filtry, jak i
preamp, dlatego wspólny preamp musi poprzedzać pierwszą linię `Channel:`, a
plik musi kończyć się `Channel: all`, inaczej zawężenie przeniosłoby się na
konfigurację dołączaną po nim. Częstotliwości są zapisywane z co najwyżej
dwoma miejscami po przecinku, ponieważ Equalizer APO interpretuje kropkę z
dokładnie trzema cyframi jako separator tysięcy (defekt F20). Każda
generowana konfiguracja musi dać się wczytać parserem `loopback.parse_eqapo`,
który odtwarza reguły interpretacji Equalizer APO i jest modelem, względem
którego oceniane są testy. Ten sam parser służy do importu konfiguracji
Equalizer APO i eksportów REW do warstw `user` i `curve`; plik zawierający
cokolwiek, czego projekt nie potrafi wiernie odwzorować, jest odrzucany w
całości.

## Interfejs graficzny

### Struktura

GUI zbudowano w architekturze MVVM z biblioteką ReactiveUI. Widoki
(`Views/`) są deklaracjami XAML z wiązaniami kompilowanymi, logika znajduje się
w modelach widoku (`ViewModels/`), a wszystko, co uruchamia proces, komunikuje
się z demonem lub wyświetla okno dialogowe, jest dostępne przez interfejs
(`IProcessRunner`, `IDaemonClient`, `IDialogService`, `IAutostart`). Usługi są
przekazywane przez konstruktory z domyślnymi implementacjami - bez kontenera
wstrzykiwania zależności - dzięki czemu testy podają atrapy, a aplikacja nie
podaje nic.

Okno główne ma trzy karty:

- **Equalizer** - dziesięć suwaków (±12 dB), preamp i przełącznik obejścia;
  zmiany są łączone i wysyłane do demona nie częściej niż co 120 ms, by
  przeciąganie suwaka nie zalewało go poleceniami;
- **Measure & Test** - prowadzi przez sesję testową: wybór urządzeń i silnika,
  kontrolę poziomu, pomiar, porównanie metod, generowanie krzywej z
  przewidywaniem, zastosowanie, ponowny pomiar i porównanie;
- **EQ** - edytor warstwowego projektu korekcji z wykresem charakterystyki
  zmierzonej, sumy warstw i przewidywanej oraz przyciskami zastosowania krzywej
  do demona, własnego APO lub Equalizer APO.

Rysunek 6.4 przedstawia kartę Measure & Test z otwartą sesją pomiarową: po
lewej kolejne kroki sesji, po prawej lista przebiegów i raport wybranego z nich -
porównanie trzech metod pomiaru (sweep, MLS, szum różowy) dla jednego
głośnika, różnice między metodami oraz koherencję pomiaru szumem.

![Rys. 6.4. Karta Measure & Test: raport porównania metod pomiaru z sesji testowej](figures/out/gui_measure.png){width=100%}

Rysunek 6.5 przedstawia kartę EQ z projektem zbudowanym na pomiarze
pomieszczenia: dziesięć filtrów automatycznego korektora, trzy pasma korektora
graficznego, dwa filtry użytkownika i trzypunktową krzywą. Wykresy pokazują
wkład każdej warstwy i ich sumę oraz charakterystykę zmierzoną i
przewidywaną po korekcji, a pod nimi - wygenerowaną konfigurację Equalizer APO.

![Rys. 6.5. Karta EQ: warstwowy projekt korekcji z wykresami i wygenerowaną konfiguracją](figures/out/gui_eq.png){width=100%}

### Bezpieczeństwo użytkownika

Wymaganie WN4 jest egzekwowane w modelu widoku i utrwalone testami: nic nie
jest odtwarzane przy starcie ani bez potwierdzenia, które podaje urządzenie,
metodę i poziom; testy akustyczne zawsze zaczynają się od -30 dBFS, poziom jest
ograniczony do -6 dBFS, a powyżej -20 dBFS oznaczany jako głośny; przycisk
anulowania kończy narzędzie wraz z odtwarzaniem. Zgodnie z WN5 plik
`config.txt` Equalizer APO jest zmieniany tylko w sesji testowej: sesja
wykonuje jego kopię, zastępuje go jedną linią `Include: live_test.txt`, a
**Restore** przywraca oryginał. Plik presetu własnego APO jest przy zmianie
przenoszony do folderu przebiegu, nigdy usuwany. Wyniki każdego przebiegu
(raporty JSON, odpowiedzi impulsowe, nagrania, konfiguracje) trafiają do
folderu z datą i godziną.

### Demon jako silnik domyślny

Od ostatniej iteracji domyślnym silnikiem karty Measure & Test jest
`eq-daemon`. Rozpoczęcie sesji uruchamia demona w trybie obejścia, z wybranym
przetwornikiem jako wyjściem; zastosowanie krzywej wysyła preset w wersji 2
i odczytuje stan zwrotnie. Każda zastosowana krzywa jest zapisywana jako
`daemon_preset.json`, a opcja **Start eq-daemon at sign-in** zapisuje w kluczu
`Run` rejestru użytkownika wiersz poleceń uruchamiający demona z tą krzywą przy
logowaniu. Jeśli demon już działa, sesja przejmuje go po potwierdzeniu i
oddaje z zapisaną krzywą po zakończeniu.
