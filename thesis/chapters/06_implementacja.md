# IMPLEMENTACJA

Rozdział opisuje implementację modułów w kolejności od rdzenia przetwarzania
do interfejsu użytkownika. Tabela 6.1 podaje rozmiar kodu źródłowego (wiersze
wraz z komentarzami, bez dołączonej biblioteki KissFFT). Kod produkcyjny
liczy ok. 21,1 tys. wierszy, testy automatyczne ok. 15,2 tys.,
a narzędzia pomiarowe CurveGen ok. 2,5 tys.

| Moduł | Kod produkcyjny | Testy | Narzędzia | Razem |
|----|---:|---:|---:|---:|
| rdzeń DSP (C++) | 2 892 | 2 359 | - | 5 251 |
| demon (C++) | 3 307 | 1 638 | - | 4 945 |
| APO (C++) | 1 612 | 1 538 | - | 3 150 |
| GUI (C#, XAML) | 6 501 | 2 280 | - | 8 781 |
| CurveGen (Python) | 6 809 | 7 336 | 2 507 | 16 652 |
| **razem** | **21 121** | **15 151** | **2 507** | **38 779** |

: Tabela 6.1. Liczba wierszy kodu źródłowego według modułów

Repozytorium jest zarządzane systemem Git; każda zmiana
powstawała na osobnej gałęzi i trafiała do gałęzi głównej przez *pull request*.

## Rdzeń przetwarzania sygnałów

### FilterBank - kaskada filtrów dwukwadratowych

Klasa `DSP::FilterBank` przechowuje listę do 128 specyfikacji filtrów
(`FilterSpec`: typ, częstotliwość, dobroć, wzmocnienie, flaga włączenia, maska
kanałów) i projektuje z nich współczynniki. Wzory ośmiu typów przepisano z
kodu źródłowego Equalizer APO (`BiQuad.cpp`), a test
`EveryType_IsEqualizerApoBiquad_AtEveryRate` porównuje wynik próbka po próbce
z niezależną implementacją wzorcową przy częstotliwościach próbkowania 48, 96
i 192 kHz. Dzięki temu własny
silnik projektu i Equalizer APO stosują dokładnie te same filtry, a konfiguracja
zweryfikowana w jednym z nich jest wiarygodna w drugim.

Metoda `SetFilters()` najpierw sprawdza całą listę (wartości skończone,
długość, niepusta maska, zakresy wzmocnień) i przy dowolnym błędzie odrzuca ją
w całości. Współczynniki nowej listy są obliczane w drugiej kopii tablicy,
której wątek audio w tym czasie nie czyta; gotową tablicę metoda `Publish()`
przekazuje mu jednym zapisem atomowym (tzw. podwójne buforowanie):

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
float między filtrami - tak jak w Equalizer APO. Podwójną precyzję
zastosowano zgodnie z wytyczną W4 (podrozdział 2.4.4): test
`LowCornerAtHighRate_IsAccurate` pokazał, że filtr górnoprzepustowy 20 Hz
liczony ze współczynnikami pojedynczej precyzji odbiega od wzorca o 0,15 dB
przy częstotliwości próbkowania 96 kHz i o 0,7 dB przy 192 kHz. Te same wzory
realizuje po stronie CurveGen funkcja `filters.biquad_response_db`, której
użyto też do obliczenia rysunku 2.2. Kanał spoza maski filtru
przechodzi przez niego bez zmian, a jego stan pozostaje nietknięty; tak
realizowana jest korekcja osobna dla każdego głośnika. Po filtrach stosowane
są wzmocnienia kanałów (do 8). Ponowne wywołanie `Prepare()` przy innej
częstotliwości próbkowania przeprojektowuje te same specyfikacje, więc
zmiana częstotliwości strumienia nie zmienia położenia filtrów.

### PartitionedConvolver - etap FIR

Klasa `DSP::PartitionedConvolver` realizuje jednolicie partycjonowany splot
metodą *overlap-add* z linią opóźniającą w dziedzinie częstotliwości
(podrozdział 2.5.3, wytyczna W6). Każdy nowy blok $B$ próbek jest dopełniany zerami do $N$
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
gramatyki liczb i znaków specjalnych w napisach (zapisywanych z ukośnikiem
wstecznym, np. `\"` - cudzysłów), odrzuca powtórzone klucze, dane po końcu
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
procesu `audiodg` (`DisableProtectedAudioDG`).

Do stałego użytku służy skrypt `installer\install_apo.ps1`. Wybiera urządzenie
odtwarzające po nazwie (`-List` pokazuje dostępne urządzenia i zawartość ich
slotu efektu strumienia, `-DryRun` - plan bez zmian), kopiuje bibliotekę do
`C:\Program Files\SystemEqualizer\`, do której zapisywać może tylko
administrator (nikt inny nie podmieni więc kodu ładowanego przez
`audiodg.exe`), rejestruje ją, zapisuje wszystkie wartości `FxProperties`
urządzenia i dopiero wtedy wpisuje APO do slotu efektu strumienia, nadaje
lokalnym użytkownikom prawo zapisu katalogu presetu i restartuje usługę audio.
`DisableProtectedAudioDG` ustawia tylko na wyraźne żądanie
(`-AllowUnprotectedAudioDG`), bo obniża ochronę silnika audio dla wszystkich
APO; jeśli wartość jest już ustawiona (robi to instalator Equalizer APO), nie
jest zmieniana. Instalacja przetrwa ponowne uruchomienie systemu, a krzywą
zmienia się, zapisując preset - z karty EQ w GUI albo poleceniem
`eq-curvegen layers --preset`. Efekt, który wcześniej zajmował slot (np.
efekt producenta lub Equalizer APO), jest wyłączony do czasu deinstalacji;
`installer\uninstall_apo.ps1` przywraca z kopii wartości wszystkich
zmienionych urządzeń i `DisableProtectedAudioDG`, wyrejestrowuje APO i usuwa
jego katalog. Skrypt testowy `host_l4.ps1` wykonuje tę samą instalację, mierzy
jej efekt i cofa ją w całości; sam skrypt instalacyjny sprawdzono dotąd tylko
w trybach bez zmian (`-List`, `-DryRun`).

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
jeden zawsze jest nieco szybszy. Pomiędzy nimi stoi bufor przesunięcia
(`DriftBuffer`) utrzymujący docelowe wypełnienie (domyślnie 40 ms): przy
nadmiarze ponad cel i zapas odrzuca próbki (*overrun*), a gdy się opróżni,
odtwarza ciszę i napełnia się ponownie (*underrun*). Przechwytywanie
*loopback* nie dostarcza pakietów, gdy nic nie gra, dlatego wyczerpanie bufora
po zatrzymaniu źródła jest traktowane jako bezczynność, a nie błąd. Liczniki
zdarzeń są dostępne w `get_state`, a narzędzie pomiarowe powtarza pomiar, jeśli
któryś z nich zmienił się w jego trakcie - zakłócenie nie może więc stać się
częścią krzywej. Strumień, który zawiedzie (odłączenie urządzenia, zmiana
formatu), jest zamykany i otwierany ponownie po 1 s.

Jeśli przy ponownym otwarciu urządzenia nie ma (przetwornik USB odłączony),
demon czeka na nie, sprawdzając co 1 s, o ile strumienie już wcześniej
działały; z opcją `--wait-for-devices` czeka także przy starcie, gdy
urządzenie nie zostało jeszcze podłączone. Błędem krytycznym pozostaje tylko
niejednoznaczna nazwa urządzenia. Wcześniej brak ujścia przy ponownym
otwarciu był traktowany jako błąd krytyczny: pętla dźwięku kończyła się na
dobre, a proces i jego potok IPC działały dalej, milcząc do ręcznego
restartu (defekt F27, wykryty w teście L7.5 - odłączenie i ponowne
podłączenie przetwornika; rozdział 7).

## CurveGen - pomiar i generowanie korekcji

### Pomiar

Narzędzia pomiarowe (`CurveGen/tools/`) korzystają z biblioteki
`sounddevice`. Ponieważ niektóre interfejsy audio (np. czterokanałowy ESI
MAYA44 USB) otwierają strumień tylko z pełną liczbą kanałów, narzędzia próbują
kolejno liczby kanałów zgłaszanej przez urządzenie, dwóch i jednego, i używają
pierwszej działającej. Odpowiedź impulsową wyznaczają trzy metody z
podrozdziału 2.6 (wytyczna W8), zaimplementowane w module `excitation.py` i
`sweep.py`. Ciąg MLS ma domyślnie rząd $m = 16$, czyli okres 65 535 próbek
(1,49 s przy 44,1 kHz), dłuższy od czasu pogłosu pokoju mieszkalnego (rzędu
0,3-0,5 s); funkcja `excitation.mls_ir` odrzuca pierwszy okres i uśrednia
pozostałe. Przed każdym pomiarem narzędzie nagrywa 2 s ciszy, z których
wyznacza widmo tła (wytyczna W9, podrozdział o paśmie korekcji).
Przed użyciem każdą zweryfikowano offline: sygnał przepuszczano przez filtr o
znanej odpowiedzi, a odzyskaną odpowiedź porównywano z wzorcem; trzy metody
zgadzają się w granicach 0,5 dB w zakresie 40 Hz-16 kHz.

Pomiar w rzeczywistym pomieszczeniu ujawnił, że zegary przetwornika i
mikrofonu różniły się o ok. -70 ppm, co rozmywało odpowiedź wyznaczoną z MLS
i z szumu (rozdział 7). Dla tych metod przesunięcie zegarów jest więc
wyznaczane z nagrania i usuwane metodą z podrozdziału 2.6.4 (funkcje
`excitation.timing` i `excitation.undrift`), z następującymi parametrami:

- **okna** - 32 okna po 8192 próbki, rozmieszczone równomiernie w sygnale
  pobudzenia i wyszukiwane korelacją z ważeniem PHAT; pierwsze w obrębie
  jednego okresu MLS, kolejne w odległości do 4096 próbek od położenia
  wynikającego z pierwszego. Długość okna dobrano doświadczalnie: przy
  16 384 próbkach samo przesunięcie zegarów (w teście 255 ppm) rozciągało
  okno o ok. 4 próbki i zawyżało oszacowanie o 0,7 ppm, a przy 4096 próbkach
  wyszukiwanie zawodziło w pomieszczeniu rzeczywistym. Liczby okien nie
  badano systematycznie; 32 okna dają 496 par do estymatora Theila;
- **prosta** - najpierw estymator Theila, potem ponowne wyszukanie każdego
  okna w odległości do 6 próbek od tej prostej i dopasowanie metodą
  najmniejszych kwadratów. Bez tego wczesne odbicie o sile porównywalnej z
  dźwiękiem bezpośrednim przerzucało maksima korelacji między dwiema drogami
  i zawyżało odczyt (-78 do -83 ppm zamiast -70, rozdział 7);
- **przerwa w strumieniu** - okno odległe od prostej o więcej niż 64
  próbki oznacza zgubiony lub powtórzony bufor (na stanowisku pomiarowym bufor
  miał 480 próbek, a odbicie przesuwało okno o 15-20 próbek), więc pomiar
  jest powtarzany;
- **przepróbkowanie** - interpolacja wzorem [@eq:interpolacja-okno] z $2K$ =
  128 wyrazami i oknem Kaisera o $\beta = 9$, czyli na górnej granicy typowego
  zakresu 4-9 (podrozdział 2.5.1), co daje najsilniejsze tłumienie listków
  bocznych kosztem szerszego pasma przejściowego, leżącego tuż pod
  częstotliwością Nyquista, ponad pasmem korekcji. Innych okien nie
  porównywano pomiarem; o poprawności przepróbkowania świadczy zgodność MLS
  ze sweepem po korekcji, w granicach 0,35 dB powyżej 100 Hz (rozdział 7).

Narzędzie pomiarowe odtwarza ponownie pomiar uszkodzony, łącznie najwyżej
trzy razy: gdy któreś okno odbiega od prostej o więcej niż 64 próbki
(zgubiony lub powtórzony bufor, a nie przesunięcie), gdy wejście się przesteruje
oraz gdy 2 s ciszy nagrywane przed pomiarem są w granicach 3 dB od sygnału
(głośne zdarzenie w pomieszczeniu, np. dźwięk powiadomienia systemu).

### Pasmo korekcji

Zgodnie z wytycznymi W3 i W9 korekcja obejmuje tylko pasmo przenoszenia
głośnika i zakres, w którym pomiar przewyższa szum tła. Funkcja
`flatten.passband` wyznacza zakres, w którym głośnik rzeczywiście gra:
od mediany poziomu w paśmie 200 Hz-2 kHz idzie na zewnątrz, aż poziom
wygładzony do 1/3 oktawy spadnie o 10 dB, a wewnątrz każdej krawędzi stosuje
łagodne wygaszenie szerokie na 1/3 oktawy. Odcinek poniżej tego poziomu
kończy pasmo jednak tylko wtedy, gdy trwa dłużej niż 1/3 oktawy albo sięga
końca danych; krótszy jest dołkiem. Bez tego warunku wąski dołek przy
4-5 kHz w pomiarze wygładzonym do 1/24 oktawy zakończył pasmo przy 3,8 kHz,
więc powyżej 4,5 kHz nic nie było korygowane; z warunkiem ten sam pomiar
daje 15,2 kHz. Dodatkowo `measurement.snr_range`
ogranicza zakres do częstotliwości, w których pomiar jest co najmniej 10 dB
ponad tłem. Reguła ta powstała po pierwszym pomiarze na żywo: głośnik mierzący
-33 dB przy 20 Hz i -60 dB przy 20 kHz otrzymał dziesięć filtrów +12 dB na
krańcach pasma, a automatyczny preamp wyniósł -56 dB, praktycznie wyciszając
głośnik. Rysunek 6.2 pokazuje działanie reguły na modelu głośnika.

![Rys. 6.2. Krzywa docelowa korekcji bez ograniczenia pasma i z wygaszeniem poza pasmem głośnika (szare obszary)](figures/out/rys_pasmo.png){width=100%}

### Wygładzanie i krzywa docelowa

Pomiar jest przed dopasowaniem wygładzany ułamkowooktawowo (podrozdział 2.3)
funkcją `measurement.smooth`: o stałej szerokości pasma (1/3, 1/6, 1/12, 1/24
oktawy) albo zmiennie, w wariancie programu REW (1/48 oktawy do 100 Hz, 1/3
oktawy od 10 kHz i przejście pomiędzy nimi) [@rew_smoothing]. Stopień
wygładzenia zależy od trybu korekcji (podrozdział o warstwach) i może go
zmienić użytkownik (`--fit-smoothing`).

Domyślną krzywą docelową jest charakterystyka płaska (wytyczna W10).
Użytkownik może wybrać zamiast niej krzywą preferencji Harman albo dowolną
krzywą wczytaną z pliku tekstowego (*house curve*, pary częstotliwość -
poziom w decybelach). Wszystkie charakterystyki są odnoszone do poziomu przy
1 kHz. Krzywa Harman jest zapisana jedenastoma punktami w odstępach
oktawowych, od 20 Hz do 20 kHz, a między nimi interpolowana liniowo względem
logarytmu częstotliwości (funkcja `flatten.harman_target_db`), tak jak krzywa
docelowa użytkownika i warstwa krzywej (polecenie `GraphicEQ` programu
Equalizer APO); poza skrajnymi punktami wartość jest stała. Na osi
logarytmicznej odcinki między punktami są więc prostymi (rysunek 6.3).
Liczba punktów jest wyborem projektowym: krzywa jest gładka, więc punkty co
oktawę wystarczają, a publikacje nie podają jej w postaci tabeli. W
zakresie 40 Hz-10 kHz punkty odpowiadają, z dokładnością odczytu z wykresu
(ok. 1 dB), krzywej wybranej przez wytrenowanych słuchaczy w badaniu Olive'a
i in. z 2013 roku, opisanym przez współautorów tego badania w [@toole2026]
(p. 12.3.6, rys. 12.17) i przedstawionej przez Toole'a (rys. 12.7 w
[@toole2018]): ok. +4 dB przy 40 Hz i spadek o 4-5 dB przy 10 kHz
względem 1 kHz. Na krańcach pasma wartości w projekcie odbiegają od tego
wykresu: poniżej ok. 25 Hz krzywa na wykresie gwałtownie opada, a przy
20 kHz kończy się ok. 1,5 dB wyżej niż przyjęte w projekcie -9 dB. Parametr
`harman_blend` (od 0 - krzywa płaska - do 1 - pełna krzywa Harman) pozwala
wybrać krzywą pośrednią; w wierszu poleceń domyślnie wynosi 0,5, a w GUI
ustawia go suwak, domyślnie na 1.

![Rys. 6.3. Krzywa docelowa Harman w projekcie: 11 zapisanych punktów, krzywa interpolowana i krzywa pośrednia (harman_blend = 0,5)](figures/out/rys_harman.png){width=95%}

### Solver korekcji graficznej

Korektor graficzny był pierwszym etapem projektu: jego ograniczenia
pokazały, że potrzebne są filtry o swobodnie dobieranych parametrach (solver
parametryczny) i filtr FIR (warstwa krzywej), opisane w kolejnych
podrozdziałach. Ma dziesięć filtrów szczytowych w stałych pasmach ISO, ze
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

Korektor graficzny w projekcie pozostał kaskadą sekcji dwukwadratowych, także
jako warstwa `graphic` projektu warstwowego (tabela 6.2). Equalizer APO
realizuje swoje polecenie `GraphicEQ` inaczej: jako filtr FIR o stałej
długości 16 384 współczynników, minimalnofazowy (wyznaczany metodą
składania cepstrum rzeczywistego z widma interpolowanego liniowo w decybelach
po logarytmie częstotliwości), z oknem półkosinusowym i splatany jednolicie
partycjonowanym splotem o bloku równym blokowi hosta [@eqapo_src]. Podobnie,
filtrem FIR o tej samej długości wyznaczanym z cepstrum, projekt realizuje
swoją warstwę krzywej; różni się oknem (wygaszenie tylko na końcu filtru) i
stałym blokiem splotu $B = 256$ (podrozdział o warstwach).

### Solver parametryczny

Mody pomieszczenia nie leżą w środkach pasm ISO, a wąski mod wymaga filtru o
dużej dobroci umieszczonego dokładnie na nim (wytyczna W4). Domyślny zakres
dobroci solvera, 0,5-12, obejmuje z zapasem dobroć modów w pokoju
mieszkalnym (ok. 7 dla modu przy 40 Hz, podrozdział 2.2.1). Solver parametryczny
(`parametric.py`) wybiera dla każdego filtru częstotliwość, dobroć i
wzmocnienie. Działa zachłannie z łącznym dopracowaniem:

1. umieszcza filtr w punkcie największego pozostałego odchylenia, z dobrocią
   oszacowaną z szerokości odchylenia w połowie wysokości;
2. dopasowuje łącznie wszystkie parametry (`scipy.optimize.least_squares`),
   z częstotliwością w skali $\log_{10}$, by zakresy parametrów były
   porównywalne;
3. scala filtry o zbliżonych częstotliwościach i przycina zbędne;
4. kończy, gdy kolejny filtr nie poprawia wyniku o zadany próg - liczba
   filtrów (domyślnie 20) jest górną granicą, nie wartością docelową.

Reszta jest centrowana, ponieważ stałe przesunięcie w decybelach to głośność,
a nie kształt. Wyjątkiem od kryterium zatrzymania są filtry wypełniające wąski
dołek - dołek szeroki na 1/6 oktawy ledwie wpływa na RMS całego pasma, lecz
jest słyszalny. Reguła ta pozostaje w napięciu z zasadą omijania dołków
interferencyjnych (wytyczna W2, podrozdział 2.2.2): solver parametryczny wypełnia
dołek o głębokości od 1 dB, o ile mieszczą go ograniczenia wzmocnienia i
dobroci, i nie odróżnia dołka interferencyjnego od modalnego. Dlatego
wykrywanie wąskich wycięć, domyślne w trybie FIR (podrozdział o warstwach),
można włączyć także w trybie parametrycznym (`--notch-depth`, np. 6 dB): dołek co najmniej tak
głęboki względem średniej z oktawy i nie szerszy niż 1/3 oktawy jest wtedy
dla dopasowania zastąpiony tą średnią. Domyślnie opcja jest wyłączona.
Solver próbuje też wariantu z półką dolną i górną (LSC, HSC)
dla szerokiego kształtu i wybiera lepszy wynik. Rysunek 6.4 porównuje trzy
podejścia na syntetycznym pomieszczeniu z dwoma modami basowymi i kilkoma
szerszymi nierównomiernościami; wykres policzono kodem projektu.

![Rys. 6.4. Charakterystyka pomieszczenia syntetycznego przed korekcją i po korekcji trzema solverami (model)](figures/out/rys_solvery.png){width=100%}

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
przy wyłączonej opcji wynik jest identyczny jak bez niej.

Opcję sprawdzono na syntetycznym pomieszczeniu z testu
`tests/test_transition.py` (rysunek 6.5): dwa pomieszczenia (A i B), w każdym
pięć punktów odsłuchu z tymi samymi modami i odbiciami o różnych
opóźnieniach. Korekcję dopasowano w punkcie 0 przy wygładzaniu zmiennym i
oceniono w pozostałych czterech. Bez ograniczenia korekcja odwzorowuje
powyżej 300 Hz wąskie nierównomierności wynikające z odbić w punkcie pomiaru;
z ograniczeniem powyżej ok. 600 Hz (koniec oktawy przejścia) zostają tylko
szerokie, niewielkie podbicia i półka. W siedmiu z ośmiu pozostałych punktów
odchylenie RMS w paśmie 300 Hz-16 kHz (wygładzanie 1/6 oktawy) zmalało,
średnio z 2,24 do 2,06 dB; w jednym (A4) wzrosło z 1,41 do 1,55 dB. W samym
punkcie pomiaru poniżej 300 Hz ograniczenie nie pogorszyło wyniku (RMS
40-300 Hz przy wygładzaniu 1/24 oktawy 0,26 dB wobec 0,44 dB bez niego).
Przy domyślnym wygładzaniu 1/3 oktawy, które usuwa większość śladów odbić,
ograniczenie zmienia niewiele. Pomiaru w rzeczywistym pomieszczeniu jeszcze nie
wykonano, dlatego ograniczenie jest domyślnie wyłączone.

![Rys. 6.5. Ograniczenie powyżej częstotliwości przejściowej na pomieszczeniu syntetycznym: korekcja z punktu A0 bez ograniczenia i z nim (a) oraz odchylenie w pozostałych punktach odsłuchu (b) (model)](figures/out/rys_przejscie.png){width=100%}

### Warstwowy projekt korekcji

Użytkownik nie edytuje jednej krzywej, lecz projekt złożony z czterech warstw,
których odpowiedzi (w decybelach) się sumują:

| Warstwa | Zawartość |
|--|---------|
| `auto` | filtry wyznaczone automatycznie z pomiaru; każdy można wyłączyć |
| `graphic` | korektor graficzny ISO 10, 15 lub 31 pasm (domyślnie 31), ±12 dB |
| `user` | dowolne filtry użytkownika, w tym półki narożne i strome LP / HP do 48 dB/okt. |
| `curve` | dowolna krzywa jako punkty częstotliwość-wzmocnienie, realizowana jako minimalnofazowy FIR |

: Tabela 6.2. Warstwy projektu korekcji

Typy, których silnik nie ma bezpośrednio (np. półka określona częstotliwością
narożną i nachyleniem albo filtr Butterwortha 48 dB/okt., podrozdział 2.4.3), są rozwijane do
sekcji dwukwadratowych dokładnie tak, jak robi to Equalizer APO, więc wszystkie
silniki wykonują ten sam łańcuch. Warstwa krzywej jest interpolowana liniowo w
decybelach po logarytmie częstotliwości (tak jak `GraphicEQ` w Equalizer APO)
i przekształcana w minimalnofazowy filtr FIR o 16 384 współczynnikach metodą
składania cepstrum rzeczywistego na 16-krotnie nadpróbkowanej siatce; od
20 Hz w górę odbiega od krzywej o mniej niż 0,016 dB przy 44,1 i 48 kHz.
Długość 16 384 wynika z wymaganej rozdzielczości w zakresie modalnym
(wytyczna W5, podrozdział 2.5.2): 2,9 Hz przy 48 kHz. Na końcu filtru
stosowane jest łagodne wygaszenie typu podniesiony cosinus na ostatniej 1/16
długości, które zapobiega skokowi na końcu odpowiedzi. Długość projektowana
jest stała, niezależnie od częstotliwości próbkowania, więc przy 96 kHz
rozdzielczość wynosi 5,9 Hz; silnik przyjmuje filtry do 65 536
współczynników, co pozwoliłoby zachować rozdzielczość 2,9 Hz do 192 kHz, ale
CurveGen nie dobiera jeszcze długości do częstotliwości próbkowania, a
użytkownik nie może jej zmienić (rozdział 8). Rozdzielczość zależną od
częstotliwości daje natomiast wygładzanie krzywej przed projektem filtru
(podrozdział 2.5.2): 1/12 oktawy w trybach hybrydowym i FIR oraz 1/24 oktawy
w trybie odwrotnym. Faza minimalna filtrów jest sprawdzana testem
`test_a_long_biquad_chain_has_exactly_the_minimum_phase_of_its_curve`
(`CurveGen/tests/test_filters.py`): łańcuch pięćdziesięciu losowych filtrów
PK, LSC i HSC o wzmocnieniach do ±12 dB jest porównywany z odpowiedzią
minimalnofazową wyznaczoną z samego modułu tego łańcucha; fazy różnią się o
mniej niż $10^{-6}$ stopnia w paśmie 20 Hz-20 kHz (podrozdział 2.4.5).

Warstwę `auto` można zbudować w czterech trybach (`--mode`); domyślny jest
tryb parametryczny:

- **tryb parametryczny** - cała korekcja jako filtry solvera parametrycznego
  (domyślnie najwyżej 20), dopasowane do pomiaru wygładzonego do 1/3 oktawy;
- **tryb hybrydowy** (`hybrid`) - domyślnie najwyżej cztery szerokie filtry
  ($Q$ 0,4-1,4) dla ogólnego kształtu i precyzyjna reszta, wyznaczona z
  pomiaru wygładzonego do 1/12 oktawy, jako FIR;
- **tryb FIR** (`fir`) - bez filtrów: cała korekcja jako FIR dopasowany w
  1/12 oktawy, z pominięciem wąskich dołków (domyślnie co najmniej 6 dB
  głębokich i nie szerszych niż 1/3 oktawy), które są wypełniane tylko do
  poziomu otoczenia, bo pełne podbicie kosztowałoby jedynie zapas
  wysterowania;
- **tryb odwrotny** (`inverse`) - bez filtrów: zmierzona odpowiedź odwrócona
  względem celu, w 1/24 oktawy, z wypełnieniem każdego dołka; z wygładzaniem
  `none` podąża za surową odpowiedzią, co pokazuje, dlaczego pozostałe tryby
  wygładzają pomiar.

Każdy tryb pomija martwe strefy (poza pasmem głośnika i poniżej progu
szumu) i ogranicza podbicia do maksymalnego wzmocnienia; tryby bez filtrów
ograniczają cięcia do 24 dB. Liczba filtrów trybów parametrycznego i
hybrydowego jest ustawieniem użytkownika (`--filters N` polecenia `autoeq`,
a w GUI pole liczby filtrów na obu kartach, opisanych dalej), z wartością
domyślną zależną od trybu. Jest to górna granica, nie liczba dokładna: solver
kończy wcześniej, gdy kolejny filtr nie poprawia już dopasowania w mierzalny
sposób.

Niezależnie od trybu użytkownik może zawęzić **zakres korekcji** (wytyczna W1)
(`--correct-range LO HI` poleceń `autoeq` i `eqapo`). Zakres zawęża przedział
wiarygodnego pomiaru, więc poza nim każdy tryb zostawia 0 dB, tak jak w
martwej strefie, a dopasowanie jest nadal oceniane w całym paśmie - filtr nie
może więc niepostrzeżenie wyjść poza krawędź zakresu (półka górna przy
250 Hz zmieniłaby całe wysokie tony). Na pomiarze z rzeczywistego
pomieszczenia przy zakresie 20-300 Hz tryby z FIR mają powyżej 300 Hz
dokładnie 0 dB, a tryb parametryczny mieści się w 0,65 dB w paśmie
300-400 Hz. W wierszu poleceń zakres domyślnie nie jest ograniczony; w GUI
domyślnie wynosi 20-300 Hz, czyli leży poniżej obszaru przejściowego
pomieszczenia, w którym korekcja na podstawie pomiaru jednym mikrofonem ma
sens (podrozdział 2.2).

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
(`Views/`) są deklaracjami XAML połączonymi z modelami widoku wiązaniami
danych (w większości rozwiązywanymi w czasie działania, w dwóch miejscach
kompilowanymi), logika znajduje się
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
  przewidywaniem (korektor graficzny lub jeden z czterech trybów
  automatycznych; tryby z FIR dopasowują jedną krzywą, więc wymagają pomiaru
  jednego kanału), zastosowanie, ponowny pomiar i porównanie;
- **EQ** - edytor warstwowego projektu korekcji z wyborem trybu
  automatycznego i wygładzania dopasowania (w tym `none`, surowa odpowiedź),
  wykresem charakterystyki zmierzonej, sumy warstw i przewidywanej oraz
  przyciskami zastosowania krzywej do demona, własnego APO lub Equalizer APO.

Obie karty korzystające z automatycznej korekcji mają te same dwa suwaki
zakresu korekcji (klasa `FrequencyRange`): w skali logarytmicznej
częstotliwości, z końcami oddalonymi co najmniej o oktawę, domyślnie
20-300 Hz, z przyciskami przywracającymi wartość domyślną i ustawiającymi
całe pasmo 20 Hz-20 kHz. Obok suwaków są pola liczbowe, w których obie
granice można wpisać z dokładnością do 1 Hz; wpisana wartość jest zachowywana
dokładnie, chyba że znalazłaby się bliżej drugiego końca niż o oktawę - wtedy
jest ograniczana do tej odległości.
Obie karty mają też pole największej liczby filtrów, aktywne w trybach
parametrycznym i hybrydowym; wybór trybu ustawia w nim wartość domyślną
(20 albo 4), którą użytkownik może zmienić w zakresie 1-30.

Rysunek 6.6 przedstawia kartę Measure & Test z otwartą sesją pomiarową: po
lewej kolejne kroki sesji, po prawej lista przebiegów i raport wybranego z nich -
porównanie trzech metod pomiaru (sweep, MLS, szum różowy) dla jednego
głośnika, różnice między metodami oraz koherencję pomiaru szumem.

![Rys. 6.6. Karta Measure & Test: raport porównania metod pomiaru z sesji testowej](figures/out/gui_measure.png){width=100%}

Rysunek 6.7 przedstawia kartę EQ z projektem zbudowanym na pomiarze
pomieszczenia: dziesięć filtrów automatycznego korektora, trzy pasma korektora
graficznego, dwa filtry użytkownika i trzypunktową krzywą. Wykresy pokazują
wkład każdej warstwy i ich sumę oraz charakterystykę zmierzoną i
przewidywaną po korekcji, a pod nimi - wygenerowaną konfigurację Equalizer APO.

![Rys. 6.7. Karta EQ: warstwowy projekt korekcji z wykresami i wygenerowaną konfiguracją](figures/out/gui_eq.png){width=100%}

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
logowaniu, z opcją `--wait-for-devices`, bo przetwornik USB może zostać
podłączony dopiero po zalogowaniu. Jeśli demon już działa, sesja przejmuje go po potwierdzeniu i
oddaje z zapisaną krzywą po zakończeniu.
