# IMPLEMENTACJA

Rozdział opisuje implementację modułów w kolejności od rdzenia przetwarzania
do interfejsu użytkownika. Tabela 6.1 podaje rozmiar kodu źródłowego (wiersze
wraz z komentarzami, bez dołączonej biblioteki KissFFT). Kod produkcyjny
liczy ok. 21,6 tys. wierszy, testy automatyczne ok. 15,6 tys., a narzędzia pomiarowe CurveGen ok. 2,5 tys.

| Moduł | Kod produkcyjny | Testy | Narzędzia | Razem |
|----|---:|---:|---:|---:|
| rdzeń DSP (C++) | 2 892 | 2 359 | - | 5 251 |
| demon (C++) | 3 307 | 1 638 | - | 4 945 |
| APO (C++) | 1 700 | 1 660 | - | 3 360 |
| GUI (C#, XAML) | 6 931 | 2 570 | - | 9 501 |
| CurveGen (Python) | 6 809 | 7 370 | 2 542 | 16 721 |
| **razem** | **21 639** | **15 597** | **2 542** | **39 778** |

: Tabela 6.1. Liczba wierszy kodu źródłowego według modułów

Historię zmian przechowuje system kontroli wersji Git. Początkowe zmiany trafiały
bezpośrednio do gałęzi głównej, późniejsze - z nielicznymi wyjątkami - powstawały
na osobnych gałęziach i były dołączane po przeglądzie (*pull request*).

## Rdzeń przetwarzania sygnałów

### FilterBank - kaskada filtrów dwukwadratowych

Klasa `DSP::FilterBank` przechowuje listę do 128 specyfikacji filtrów
(`FilterSpec`: typ, częstotliwość, dobroć, wzmocnienie, flaga włączenia, maska
kanałów) i projektuje z nich współczynniki. Wzory ośmiu typów przepisano z
kodu źródłowego Equalizer APO (`BiQuad.cpp`), a test
`EveryType_IsEqualizerApoBiquad_AtEveryRate` porównuje wynik próbka po próbce
z implementacją wzorcową, napisaną na podstawie tego samego kodu, przy
częstotliwościach próbkowania 48, 96 i 192 kHz. Test potwierdza więc zgodność
transkrypcji: własny silnik projektu i Equalizer APO dla tych samych parametrów
stosują te same filtry.

Metoda `SetFilters()` najpierw sprawdza całą listę (długość, wartości skończone,
niepusta maska, wzmocnienia kanałów w zakresie ±60 dB) i przy dowolnym błędzie
odrzuca ją w całości; ograniczenie wzmocnienia filtru do ±30 dB sprawdzają
wcześniej serwer IPC i parser presetów. Następnie metoda `Publish()` oblicza
współczynniki w nieaktywnej kopii tablicy i przekazuje ją wątkowi audio jednym
zapisem atomowym (podrozdział 5.5):

```cpp
void FilterBank::Publish() noexcept {
    const uint32_t inactive = m_active.load(std::memory_order_relaxed) ^ 1u;
    // ... obliczenie współczynników w m_tables[inactive] ...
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
użyto też do obliczenia rysunku 2.2. Maska kanałów określa, których kanałów filtr dotyczy. Kanał spoza maski
przechodzi przez filtr bez zmian, a jego stan pozostaje nietknięty; tak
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
jest dodawane do ogona dla kolejnych bloków. Przyjęto blok $B = 256$ ramek (ramka to po jednej próbce z
każdego kanału): dłuższy zmniejszyłby koszt obliczeń, ale dał opóźnienie powyżej
kilku milisekund dopuszczonych w wymaganiu WN3. Filtr jest dzielony na
$P = \lceil M/256 \rceil$ fragmentów, transformowanych raz, poza wątkiem audio,
FFT o rozmiarze $N \ge 2B$. Na każdy blok i kanał wątek audio wykonuje jedną
FFT w przód, mnożenie z akumulacją przez fragmenty, które filtr rzeczywiście
wypełnia, i jedną FFT odwrotną; dla filtru o 65 536 współczynnikach jest to
ok. 257 zespolonych mnożeń z dodawaniem na próbkę. Opóźnienie wynosi
$B - 1 = 255$ ramek (5,3 ms przy 48 kHz) niezależnie od długości filtru.

FFT dostarcza dołączona biblioteka KissFFT. Przeanalizowano jej kod pod kątem
alokacji: dla rozmiarów o czynnikach pierwszych 2, 3 i 5 każdy etap
transformacji przechodzi przez wyspecjalizowane procedury o podstawie 2, 3, 4
lub 5, a jedyna ścieżka mogąca alokować pamięć (ogólna procedura dla innych
podstaw) nie jest używana. Rozmiary FFT są dobierane właśnie tak, co sprawdza
osobny test. Para transformacji KissFFT nie jest normalizowana, więc czynnik
$1/N$ wliczono raz do widma filtru, a nie do każdej próbki.

Poprawność sprawdzono porównaniem ze splotem bezpośrednim dla długości 1,
$B-1$, $B$, $B+1$, $3B+7$, 2000 i 20 000 współczynników, przy dowolnym podziale
sygnału na porcje (różnica względna $2{,}7\cdot 10^{-7}$ dla 20 000
współczynników) oraz z wcześniejszym silnikiem `OverlapAdd`, pozostawionym w
repozytorium jako wzorzec.

Do porównania wykonano także wariant oparty na *overlap-save*
(`PartitionedConvolverOls`). Nie dopełnia on bloku zerami, lecz przechowuje ostatnie $N$ próbek
wejścia, a zamiast dodawać ogon, odrzuca początkowe $N - B$ próbek
transformaty odwrotnej. Oba warianty mają ten sam koszt (jedna FFT w przód i jedna
odwrotna o rozmiarze $2B$ oraz $P$ mnożeń widm na blok) i to samo opóźnienie,
a ich wyjścia różnią się tylko błędem zaokrągleń (względnie
$3{,}3\cdot 10^{-7}$ dla filtru o 20 000 współczynników). Różnią się
zachowaniem przy zmianie filtru: w *overlap-save* nowy filtr działa od
następnego bloku, a w *overlap-add* pierwszy blok po zmianie zawiera jeszcze
ogon starego filtru, co daje jednoblokowe (5,3 ms) płynne przejście zamiast
skokowej zmiany. W torze sygnału zastosowano *overlap-add*; wariant
*overlap-save*, objęty tymi samymi testami, nie jest używany przez żaden host.

### EqPipeline

`DSP::EqPipeline` łączy oba etapy: jeśli skonfigurowano FIR, najpierw splot,
potem kaskada IIR. Etap jest pomijany, gdy nie zmienia sygnału - IIR liczy się
jako aktywny, jeśli jakikolwiek włączony filtr zmienia sygnał (filtr ze
wzmocnieniem różnym od zera albo dowolny LP, HP, BP, NO, AP) lub któreś
wzmocnienie kanału jest niezerowe. Płaska krzywa kosztuje więc tylko kopię
bufora, a opóźnienie etapu FIR pojawia się tylko wtedy, gdy jest on używany.
Przed potokiem host stosuje preamp, a po nim obcięcie do zakresu $[-1, 1]$;
demon zamienia przy tym na zero ewentualne wartości nieokreślone (NaN), które
mogą powstać z błędnych danych wejściowych.

### PresetFile - parser presetów

APO czyta preset z pliku, a parser działający wewnątrz systemowego procesu
audio musi być odporny na dowolne dane wejściowe. `DSP::PresetFile` jest
ścisłym parserem JSON napisanym bez zależności zewnętrznych: przestrzega
gramatyki liczb i znaków specjalnych w napisach (zapisywanych z ukośnikiem
wstecznym, np. `\"` - cudzysłów), odrzuca powtórzone klucze, dane po końcu
dokumentu i zbyt głębokie zagnieżdżenie, nie zależy od ustawień regionalnych i
sprawdza każde ograniczenie schematu. Plik niepoprawny w jakimkolwiek miejscu
jest odrzucany w całości, z podaniem numeru wiersza przy błędzie składni albo
ścieżki błędnego pola. Nieznane klucze są pomijane.

## Obiekt Audio Processing Object dla Windows

### Rola APO w silniku audio

Silnik audio Windows (proces `audiodg.exe`) przepuszcza dźwięk każdego
urządzenia przez łańcuch obiektów APO, wskazanych w rejestrze dla danego
urządzenia [@ms_apo]. APO są obiektami COM. COM (*Component Object Model*) to
standard Windows, w którym program korzysta z cudzej biblioteki wyłącznie przez
interfejsy, czyli uzgodnione zestawy funkcji; każdy obiekt ma interfejs
podstawowy `IUnknown`, przez który udostępnia pozostałe i zlicza odwołania do
siebie, a tworzy go osobny obiekt nazywany fabryką klas. Własne APO projektu
(`Equalizer.dll`) implementuje interfejsy `IAudioProcessingObject`,
`IAudioProcessingObjectRT`, `IAudioProcessingObjectConfiguration` i
`IAudioSystemEffects`. Najważniejsze są dwie metody:

- `LockForProcess()` - wywoływana, gdy silnik ustala format; odczytuje
  częstotliwość próbkowania i liczby kanałów, odrzuca wyjście o innej
  częstotliwości niż wejście, przygotowuje `EqPipeline`,
  ustawia krzywą domyślną, wczytuje plik presetu i uruchamia obserwatora pliku;
- `APOProcess()` - wywoływana w wątku czasu rzeczywistego dla każdego bufora;
  stosuje preamp, potok i obcięcie. Obliczenia wydzielono do funkcji
  `ApoDsp::ProcessBlock()`, niezależnej od COM, dzięki czemu testuje się je na
  każdej platformie.

W slocie efektu strumienia, w którym działa APO projektu, silnik tworzy osobną
instancję obiektu dla każdego odtwarzanego strumienia, zanim zostaną one
zmieszane. Wejście ma kanały strumienia, a wyjście - kanały urządzenia, więc ich
liczby mogą się różnić: przetworzony kanał o danym numerze trafia do kanału o tym
samym numerze, a pozostałe są wyciszane. Obiekt zgłasza przy rejestracji brak
limitu instancji oraz wymóg zgodnej częstotliwości i rozmiaru próbki po obu
stronach. Pierwotnie zgłaszał jedną dozwoloną instancję i nie stawiał tego
wymogu, co ujawniło się dopiero w codziennym użyciu na przetworniku MAYA44 USB:
drugiego równoczesnego strumienia nie dało się otworzyć, a strumienie o innej
częstotliwości niż urządzenie były odtwarzane z trzaskami. Poprawkę objęto testami
jednostkowymi; na przetworniku zacznie działać po ponownej instalacji
APO, której jeszcze nie wykonano.

### Agregacja COM

Silnik audio tworzy każde APO jako obiekt **zagregowany**, czyli wbudowany w
obiekt nadrzędny: przekazuje fabryce klas własny interfejs `IUnknown`, do którego
nowy obiekt ma kierować zapytania [@ms_com_aggregation]. Gotowy szablon klasy
`RuntimeClass` z biblioteki WRL (*Windows Runtime C++ Template Library*) agregacji
nie obsługuje. Użyto go w pierwszej wersji i `audiodg.exe` wczytywał bibliotekę,
po czym odtwarzał dźwięk bez niej, bit w bit nieprzetworzony (defekt F17,
podrozdział 7.6). Dlatego klasa `Equalizer` implementuje `IUnknown` ręcznie: metody jej interfejsów delegują do zewnętrznego obiektu, a
wewnętrzny `InnerUnknown` zlicza odwołania i udostępnia interfejsy samego APO. Zachowanie to utrwalają testy jednostkowe
symulujące wywołanie silnika.

### Rejestracja i instalacja

Instalacja wymaga trzech kroków z uprawnieniami administratora: rejestracji
COM i wpisu w katalogu APO (`regsvr32`, klucz
`HKLM\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects`), wpisania
identyfikatora klasy do właściwości `FxProperties` urządzenia (slot efektu
strumienia, `{d04e05a6-…},5`) oraz restartu usługi audio. Trzy szczegóły decydują o
powodzeniu (błędy, które je ujawniły, zebrano w podrozdziale 7.6):

- katalog APO znajduje się wyłącznie pod podanym kluczem; wpis w innym miejscu
  jest pomijany bez komunikatu;
- klucz `FxProperties` odmawia zapisu nawet kontu SYSTEM, więc skrypt otwiera go z
  uprawnieniami kopii zapasowej i przywracania, zapisując wcześniej wszystkie
  oryginalne wartości;
- identyfikator wpisuje się tylko do slotu efektu strumienia, ponieważ wpis
  jednocześnie w slocie efektu trybu powoduje dwukrotne zastosowanie krzywej.

APO bez podpisu cyfrowego może ponadto wymagać wyłączenia ochrony procesu
`audiodg.exe` (wartość rejestru `DisableProtectedAudioDG`). W maszynie wirtualnej
nie było to potrzebne, a na komputerze autora wartość ustawił wcześniej
instalator Equalizer APO.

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
jego katalog. Skryptem zainstalowano APO na przetworniku MAYA44 USB,
na którym wykonano pomiary w komorze bezechowej (podrozdział 7.5.3). Osobny
skrypt testowy `host_l4.ps1` wykonuje tę samą instalację, mierzy jej efekt i
cofa ją w całości.

### Obserwator pliku presetu

APO nie ma kanału IPC; krzywą czyta z pliku `apo_preset.json` w katalogu
`%ProgramData%\SystemEqualizer`. Póki strumień jest aktywny,
wątek obserwatora co 250 ms sprawdza rozmiar i czas modyfikacji pliku i po
zmianie wczytuje go ponownie. Obserwator zmienia krzywą wyłącznie metodami
publikującymi przez podwójny bufor (`SetFilters`, `SetBandsPeaking`, `SetImpulseResponse`,
`ClearImpulseResponse`) oraz atomowym preampem; `Prepare()` pozostaje w
`LockForProcess()`, po zatrzymaniu obserwatora. Odczyty dzieli co najmniej
50 ms, aby dwie publikacje nie trafiły w jedno wywołanie `APOProcess()`. Plik
niepoprawny lub zawierający FIR dla innej częstotliwości niż strumień jest
odrzucany, a dotychczasowa krzywa pozostaje; usunięcie pliku przywraca krzywą
wbudowaną. Test przepisuje plik 40 razy, podczas
gdy inny wątek bez przerwy wywołuje `APOProcess()`, i sprawdza, że wyjście
pozostaje skończone i pełnej długości.

## Demon eq-daemon

### Stan i wątek sterujący

Demon jest samodzielnym procesem: otwiera backend audio, uruchamia serwer IPC
i wątek sterujący. Serwer IPC zapisuje żądaną zmianę w strukturze `EqState` i
budzi wątek sterujący, który projektuje filtry lub widmo FIR i publikuje je
przez podwójne bufory `EqPipeline`. Wątek audio
czyta tylko wartości atomowe, ponieważ projektowanie filtrów wymaga funkcji
trygonometrycznych, a `set_fir` także alokacji i pełnej FFT, czego wymaganie WN1
w tym wątku zabrania.

Protokół JSON-line jest parsowany przez prosty, ręcznie napisany analizator
wyszukujący klucze w linii; wystarcza on dla stałego zestawu poleceń, a
wartości liczbowe są sprawdzane (np. NaN i nieskończoności są odrzucane, bo
zapisane w stanie filtru unieruchomiłyby go na zawsze). Przy starcie demon
może wczytać preset (`--preset PLIK`) tą samą ścieżką kodu co polecenia
`set_*`; plik niepoprawny jest zapisywany w dzienniku, a demon startuje z
płaską krzywą - gdy domyślne wyjście systemu jest skierowane do demona,
odmowa startu oznaczałaby ciszę.

### Backend PipeWire

W systemie Linux demon rejestruje węzeł filtru PipeWire z dwoma portami
wejściowymi i dwoma wyjściowymi [@pipewire]. Wywołanie zwrotne przeplata
kanały zapisane w osobnych buforach w jeden ciąg ramek, przetwarza je potokiem
i rozdziela z powrotem. Porty filtru uzgadniają format bez częstotliwości
próbkowania, dlatego backend odczytuje ją z zegara grafu w każdym cyklu i po
zmianie ponownie przygotowuje potok. Bez tego krzywa zaprojektowana dla 48 kHz
miała w grafie 44,1 kHz błąd 0,9 dB. Zamykanie jest zsynchronizowane z wątkiem
pętli PipeWire, ponieważ jej funkcji nie można wywołać w trakcie
deinicjalizacji. Oba wymagania, a także różnice między wersjami API, ujawniło
dopiero uruchomienie w maszynie wirtualnej (defekty F8-F10, podrozdział 7.6).

### Backend WASAPI - most między urządzeniami

W systemie Windows proces użytkownika nie może wstawić się w strumień innej
aplikacji (do tego służy APO). Demon działa więc jako **most** (rysunek 6.1):
przechwytuje dźwięk
wyjścia źródłowego w trybie *loopback*, w którym Windows udostępnia programowi
cyfrową kopię dźwięku odtwarzanego na danym urządzeniu [@ms_loopback], przetwarza
go i odtwarza na właściwym przetworniku. Źródłem powinien być kabel wirtualny, np.
VB-CABLE [@vbcable], czyli sterownik udający urządzenie odtwarzające, ustawiony
jako domyślne wyjście systemu. Sam nie wydaje dźwięku, więc słychać tylko sygnał
przetworzony.

![Rys. 6.1. Demon jako most WASAPI między kablem wirtualnym a przetwornikiem](figures/out/diagram_wasapi.png){width=100%}

Przechwytywanie i odtwarzanie są taktowane dwoma niezależnymi zegarami, więc
jeden zawsze jest nieco szybszy. Rozdziela je bufor przesunięcia
(`DriftBuffer`) utrzymujący docelowe wypełnienie, domyślnie 40 ms. Gdy próbek jest
za dużo, nadmiar jest odrzucany (przepełnienie, *overrun*); gdy bufor się
opróżni, odtwarzana jest cisza, dopóki nie napełni się ponownie (niedopełnienie,
*underrun*). Przechwytywanie
*loopback* nie dostarcza pakietów, gdy nic nie gra, dlatego wyczerpanie bufora
po zatrzymaniu źródła jest traktowane jako bezczynność, a nie błąd. Liczniki
zdarzeń są dostępne w `get_state`, a narzędzie pomiarowe powtarza pomiar, jeśli
któryś z nich zmienił się w jego trakcie - zakłócenie nie może więc stać się
częścią krzywej. Strumień, który zawiedzie (odłączenie urządzenia, zmiana
formatu), jest zamykany i otwierany ponownie po 1 s.

Jeśli przy ponownym otwarciu urządzenia nie ma (przetwornik USB odłączony),
demon czeka na nie, sprawdzając co 1 s, o ile strumienie już wcześniej
działały; z opcją `--wait-for-devices` czeka także przy starcie, gdy
urządzenie nie zostało jeszcze podłączone. Demon kończy pracę z błędem
tylko wtedy, gdy czekanie nic by nie dało: nazwa urządzenia jest niejednoznaczna,
źródło i ujście są tym samym urządzeniem (powstałoby sprzężenie) albo urządzenia
nie ma przy pierwszym uruchomieniu bez tej opcji. Czekanie na przetwornik
wprowadzono po teście L7.5, w którym jego odłączenie na stałe przerywało
dźwięk (defekt F27, podrozdział 7.6).

## CurveGen - pomiar i generowanie korekcji

### Pomiar

Narzędzia pomiarowe (`CurveGen/tools/`) odtwarzają i nagrywają dźwięk za pomocą
biblioteki `sounddevice`, a narzędzie do pomiarów cyfrowych `loopback.py` - za
pomocą `soundcard`, która udostępnia przechwytywanie *loopback*. Ponieważ
niektóre interfejsy audio (np. czterokanałowy ESI MAYA44 USB) otwierają strumień
tylko z pełną liczbą kanałów, narzędzia próbują kilku liczb kanałów, w tym
zgłaszanej przez urządzenie, i używają pierwszej działającej. Odpowiedź impulsową wyznaczają trzy metody z
podrozdziału 2.6 (wytyczna W8), zaimplementowane w module `excitation.py` i
`sweep.py`. Domyślną jest MLS (wymaganie WF1). Ciąg MLS ma domyślnie rząd $m = 16$, czyli okres 65 535 próbek
(1,49 s przy 44,1 kHz), dłuższy od czasu pogłosu pokoju mieszkalnego (rzędu
0,3-0,5 s); funkcja `excitation.mls_ir` odrzuca pierwszy okres i uśrednia
pozostałe. Przed każdym pomiarem narzędzie nagrywa 2 s ciszy, z których
wyznacza widmo tła (wytyczna W9, podrozdział 6.4.2).
Każdą metodę sprawdzono najpierw bez użycia dźwięku: sygnał przepuszczano przez filtr o
znanej odpowiedzi, a odzyskaną odpowiedź porównywano z wzorcem; trzy metody
zgadzają się w granicach 0,5 dB w zakresie 40 Hz-16 kHz.

Zegary przetwornika i mikrofonu na stanowisku pomiarowym w pomieszczeniu różniły
się o ok. -70 ppm, co rozmywa odpowiedź wyznaczaną z MLS i z szumu (podrozdział
7.5.1). Dla tych metod przesunięcie zegarów jest więc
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
  i zawyżało odczyt (-78 do -83 ppm zamiast -70);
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
  ze sweepem po usunięciu przesunięcia, w granicach 0,35 dB powyżej 100 Hz
  (podrozdział 7.5.1).

Poza zgubionym buforem powtórzenie pomiaru (łącznie najwyżej trzy próby)
wywołują dwa zdarzenia: przesterowanie wejścia oraz sytuacja, w której 2 s ciszy nagrywane przed pomiarem mają poziom w granicach 3 dB od sygnału, co oznacza
głośne zdarzenie w tle, np. dźwięk powiadomienia systemu.

### Pasmo korekcji

Zgodnie z wytycznymi W3 i W9 korekcja obejmuje tylko pasmo przenoszenia
głośnika i zakres, w którym pomiar przewyższa szum tła. Funkcja
`flatten.passband` wyznacza pasmo głośnika: poziomem odniesienia jest mediana w
zakresie 200 Hz-2 kHz, który typowy zestaw przenosi w całości, a granicami -
częstotliwości, przy których poziom wygładzony do 1/3 oktawy jest o 10 dB niższy.
Wartość 10 dB jest wyborem projektowym: większy spadek wymagałby podbicia bliskiego
granicy 12 dB przyjętej dla filtrów. Odcinek poniżej tego poziomu
kończy pasmo jednak tylko wtedy, gdy trwa dłużej niż 1/3 oktawy albo sięga
końca danych; krótszy jest wąskim dołkiem. W pomiarze
wygładzonym do 1/24 oktawy bez tego warunku dołek przy 4-5 kHz zakończyłby pasmo
przy 3,8 kHz, choć głośnik przenosił dźwięk do 15,2 kHz. Przy krawędziach korekcja zanika na
odcinku 1/3 oktawy: w trybie graficznym i trybach z FIR przez wygaszenie krzywej
docelowej, a w parametrycznym przez pominięcie okolicy krawędzi w
dopasowaniu. Dodatkowo `measurement.snr_range`
ogranicza zakres do częstotliwości, w których pomiar jest co najmniej 10 dB
ponad tłem; błąd poziomu nie przekracza wtedy ok. 0,4 dB (podrozdział 2.6.5).
Znaczenie ograniczenia pokazał pomiar głośnika, którego poziom wynosił -33 dB przy
20 Hz i -60 dB przy 20 kHz: bez niego korekcja składała się z dziesięciu filtrów
+12 dB na krańcach pasma, a preamp -56 dB praktycznie wyciszał głośnik.
Rysunek 6.2 pokazuje działanie reguły na modelu głośnika.

![Rys. 6.2. Krzywa docelowa korekcji bez ograniczenia pasma i z wygaszeniem poza pasmem głośnika (szare obszary)](figures/out/rys_pasmo.png){width=100%}

### Wygładzanie i krzywa docelowa

Pomiar jest przed dopasowaniem wygładzany ułamkowooktawowo (podrozdział 2.3)
funkcją `measurement.smooth`: o stałej szerokości pasma (1/3, 1/6, 1/12, 1/24
oktawy) albo zmiennie, w wariancie programu REW (1/48 oktawy do 100 Hz, 1/3
oktawy od 10 kHz i przejście pomiędzy nimi) [@rew_smoothing]. Stopień
wygładzenia zależy od trybu korekcji (podrozdział 6.4.6) i może go zmienić
użytkownik (`--fit-smoothing`).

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
ustawia go suwak, domyślnie na 1, ponieważ wybór krzywej Harman jest tam osobną
decyzją użytkownika.

![Rys. 6.3. Krzywa docelowa Harman w projekcie: 11 zapisanych punktów, krzywa interpolowana i krzywa pośrednia (harman_blend = 0,5)](figures/out/rys_harman.png){width=95%}

### Solver korekcji graficznej

Korekcja graficzna ma dziesięć filtrów szczytowych o stałych częstotliwościach
środkowych co oktawę i wspólnej dobroci $Q = 1$. Jest najprostszą z metod i
punktem odniesienia dla pozostałych. Ustawienie wzmocnienia każdego filtru na
odwrotność poziomu zmierzonego w jego środku byłoby błędne, ponieważ filtr o
$Q = 1$ ma szerokość ok. 1,4 oktawy, a sąsiednie są oddalone o oktawę, więc silnie
się nakładają. W pierwszym pomiarze akustycznym korekcja -6,85 dB przy 62 Hz
obniżyła przy okazji poziom przy 125 Hz i zamiast +1,40 dB było tam po korekcji
-3,16 dB (podrozdział 7.5.1). Solver
`solve_cascade_gains` rozwiązuje więc wszystkie wzmocnienia naraz, jako zadanie
najmniejszych kwadratów z ograniczeniami:

$$
\min_{\mathbf g}\; \lVert \mathbf K \mathbf g - \mathbf t \rVert^2 + \lambda \lVert \mathbf g \rVert^2
\quad\text{przy}\quad |g_j| \le G_{\max}, \label{eq:solver}
$$

gdzie $\mathbf g$ jest wektorem szukanych wzmocnień $g_j$ w decybelach, $\mathbf t$ -
żądaną korekcją na logarytmicznej siatce częstotliwości, a kolumna $j$ macierzy
$\mathbf K$ - charakterystyką filtru $j$ przy wzmocnieniu 1 dB. Składnik z małym
współczynnikiem $\lambda = 10^{-3}$ wybiera spośród niemal równoważnych rozwiązań
to o najmniejszych wzmocnieniach, a $G_{\max}$ = 12 dB ogranicza zużycie zapasu
wysterowania. Ponieważ kształt zboczy filtru szczytowego zależy
nieco od jego wzmocnienia, rozwiązanie jest następnie poprawiane iteracjami
Gaussa-Newtona względem dokładnej odpowiedzi kaskady; zbiega w czterech
iteracjach. Do rozwiązania zadania z ograniczeniami użyto funkcji
`scipy.optimize.lsq_linear` [@virtanen2020].

Korektor graficzny w projekcie jest kaskadą sekcji dwukwadratowych, także jako warstwa `graphic` projektu warstwowego (tabela 6.2). Equalizer APO
realizuje swoje polecenie `GraphicEQ` inaczej: jako filtr FIR o stałej
długości 16 384 współczynników, minimalnofazowy (wyznaczany metodą
składania cepstrum rzeczywistego z widma interpolowanego liniowo w decybelach
po logarytmie częstotliwości), z oknem półkosinusowym i splatany jednolicie
partycjonowanym splotem o bloku równym blokowi hosta [@eqapo_src]. Podobnie,
filtrem FIR o tej samej długości wyznaczanym z cepstrum, projekt realizuje
swoją warstwę krzywej; różni się oknem (wygaszenie tylko na końcu filtru) i
stałym blokiem splotu $B = 256$ (podrozdział 6.4.6).

### Solver parametryczny

Mody pomieszczenia nie leżą w środkach pasm ISO, a wąski mod wymaga filtru o
dużej dobroci umieszczonego dokładnie na nim (wytyczna W4). Domyślny zakres dobroci
solvera, 0,5-12, obejmuje dobroć pojedynczych modów w pokoju mieszkalnym do ok.
66 Hz przy $T_{60}$ = 0,4 s; wyżej mody się nakładają i solver koryguje ich
wspólną obwiednię. Solver parametryczny
(`parametric.py`) wybiera dla każdego filtru częstotliwość, dobroć i
wzmocnienie. Działa zachłannie, czyli dodaje filtry po jednym, a na końcu
dopracowuje je łącznie:

1. umieszcza filtr w punkcie największego pozostałego odchylenia, z dobrocią
   oszacowaną z szerokości odchylenia w połowie wysokości;
2. powtarza krok 1, dopóki kolejny filtr zmniejsza odchylenie RMS o co najmniej
   0,02 dB (wartość dobrana na czterech pomieszczeniach syntetycznych: mniejsza
   nie poprawiała wyniku w żadnym z nich) i nie osiągnięto limitu liczby filtrów
   (domyślnie 20); limit jest więc górną granicą, a nie liczbą docelową;
3. dopasowuje łącznie wszystkie parametry (`scipy.optimize.least_squares`),
   z częstotliwością w skali $\log_{10}$, by zakresy parametrów były
   porównywalne;
4. scala filtry o zbliżonych częstotliwościach i usuwa zbędne.

Odchylenie jest liczone względem swojej średniej, ponieważ stałe przesunięcie w
decybelach oznacza zmianę głośności, a nie kształtu charakterystyki. Kryterium
zatrzymania nie obejmuje filtrów, które wyraźnie zmniejszają wąski dołek o
głębokości co najmniej 1 dB: taki dołek prawie nie wpływa na RMS całego pasma,
więc bez wyjątku zostałby pominięty.

Domyślne ustawienie odbiega tu od wytycznej W2. Solver nie odróżnia dołka
interferencyjnego od modalnego i wypełnia oba, o ile pozwalają na to ograniczenia
wzmocnienia i dobroci. Daje to charakterystykę bardziej płaską w punkcie pomiaru,
kosztem zapasu wysterowania i poziomu w innych punktach pomieszczenia. Wytyczną
W2 spełnia się opcją `--notch-depth` (np. 6 dB), domyślną w trybie FIR
(podrozdział 6.4.6): dołek co najmniej tak głęboki względem średniej z oktawy i
nie szerszy niż 1/3 oktawy jest wtedy dla dopasowania zastąpiony tą średnią.
Solver próbuje też wariantu z półką dolną i górną (LSC, HSC)
dla szerokiego kształtu i wybiera lepszy wynik. Rysunek 6.4 porównuje trzy
podejścia na syntetycznym
pomieszczeniu z dwoma modami i kilkoma szerszymi nierównomiernościami; wykres
policzono kodem projektu. Charakterystykę tę złożono z filtrów tego samego typu,
jakich używa solver parametryczny, więc jest to dla niego przypadek najłatwiejszy;
wyniki dla rzeczywistego pomieszczenia podano w podrozdziale 7.5.1.

![Rys. 6.4. Charakterystyka pomieszczenia syntetycznego przed korekcją i po korekcji trzema solverami (model)](figures/out/rys_solvery.png){width=100%}

Korektor graficzny, niezależnie od solvera, nie jest w stanie stłumić wąskich
modów (RMS ok. 1,8 dB), natomiast korekcja parametryczna sprowadza odchylenie
do ok. 0,1 dB. Przewaga solvera kaskadowego nad punktowym jest na tym
przykładzie niewielka, lecz na rzeczywistym pomiarze, gdzie
największe odchylenia leżały w sąsiednich pasmach, decydowała o poprawności
wyniku (podrozdział 7.5.1). Dla pomieszczeń syntetycznych o znanej odpowiedzi solver
parametryczny osiąga największy błąd 0,56 dB dla modu +10 dB przy 90 Hz
($Q = 6$) wobec 6,70 dB dla stałej siatki.

Zgodnie z wytyczną W1 solver może też opcjonalnie ograniczać korekcję
powyżej częstotliwości przejściowej pomieszczenia (`--transition-hz`,
proponowana wartość 300 Hz). Powyżej niej filtry szczytowe mają dobroć co
najwyżej 2 (`--above-max-q`), a podbicie filtrów szczytowych i półki górnej wynosi co najwyżej +3 dB (`--above-max-boost`); ograniczenia narastają w
ciągu jednej oktawy, by nie tworzyć progu. Są to wartości przyjęte w projekcie:
mają dopuszczać tylko szerokie i łagodne zmiany w zakresie, w którym
nierównomierności zależą głównie od miejsca pomiaru. Solver dopasowuje wtedy dobroć i
wzmocnienie jako ułamki wartości dopuszczalnych przy danej częstotliwości, a
przy wyłączonej opcji wynik jest identyczny jak bez niej.

Opcję sprawdzono na syntetycznym pomieszczeniu z testu
`tests/test_transition.py` (rysunek 6.5): dwa pomieszczenia (A i B), w każdym
pięć punktów odsłuchu (0-4) z tymi samymi modami i odbiciami o różnych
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
20 Hz w górę dla krzywej testowej (`test_curve_layer.py`) odbiega od niej o mniej
niż 0,016 dB przy 44,1 i 48 kHz.
Długość 16 384 jest kompromisem opisanym w podrozdziale 2.5.2
(wytyczna W5) i daje rozdzielczość 2,9 Hz przy 48 kHz. Na końcu filtru
stosowane jest łagodne wygaszenie typu podniesiony cosinus na ostatniej 1/16
długości, które zapobiega skokowi na końcu odpowiedzi. Długość projektowana
jest stała, niezależnie od częstotliwości próbkowania, więc przy 96 kHz
rozdzielczość wynosi 5,9 Hz; silnik przyjmuje filtry do 65 536
współczynników, co pozwoliłoby zachować rozdzielczość 2,9 Hz do 192 kHz, ale
CurveGen nie dobiera jeszcze długości do częstotliwości próbkowania, a użytkownik
nie może jej zmienić bez użycia zewnętrznego programu (podrozdział 8.3). Rozdzielczość zależną od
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
  głębokich i nie szerszych niż 1/3 oktawy), zgodnie z wytyczną W2;
- **tryb odwrotny** (`inverse`) - bez filtrów: zmierzona odpowiedź odwrócona
  względem celu, w 1/24 oktawy, domyślnie z wypełnieniem każdego dołka, w granicach
  maksymalnego podbicia. Pomijanie dołków można włączyć opcją `--notch-depth`.
  Tryb służy głównie do porównań: pokazuje, co daje korekcja możliwie dokładna w
  punkcie pomiaru.

Trybem domyślnym jest parametryczny, ponieważ jego krzywą można obejrzeć i
poprawić filtr po filtrze, nie wnosi opóźnienia i można go zastosować w każdym z
trzech silników niezależnie od częstotliwości próbkowania. Wyniki pomiarów
wszystkich trybów poza FIR podano w podrozdziale 7.5.1.

Każdy tryb pomija zakresy poza pasmem głośnika i poniżej progu szumu (dalej:
martwe strefy) i ogranicza podbicia do maksymalnego wzmocnienia; tryby bez filtrów
ograniczają cięcia do 24 dB. Liczba filtrów trybów parametrycznego i
hybrydowego jest ustawieniem użytkownika (`--filters N` polecenia `autoeq`,
a w GUI pole liczby filtrów na obu kartach, opisanych dalej), z wartością
domyślną zależną od trybu. Jest to górna granica (podrozdział 6.4.5).

Niezależnie od trybu użytkownik może zawęzić **zakres korekcji** (wytyczna W1)
(`--correct-range LO HI` poleceń `autoeq` i `eqapo`). Zakres zawęża przedział
wiarygodnego pomiaru, więc poza nim każdy tryb zostawia 0 dB, tak jak w
martwej strefie, a dopasowanie jest nadal oceniane w całym paśmie - filtr nie
może więc niepostrzeżenie wyjść poza krawędź zakresu (półka górna przy
250 Hz zmieniłaby całe wysokie tony). Na pomiarze z rzeczywistego
pomieszczenia przy zakresie 20-300 Hz tryby z FIR mają powyżej 300 Hz
dokładnie 0 dB, a tryb parametryczny mieści się w 0,65 dB w paśmie
300-400 Hz. W wierszu poleceń zakres domyślnie nie jest ograniczony; w GUI
domyślnie wynosi 20-300 Hz, czyli obejmuje zakres modalny i sięga środka typowego
obszaru przejściowego (podrozdział 2.2).

### Eksport do Equalizer APO i import

Moduł `eqapo_export.py` zapisuje korekcję w składni Equalizer APO. Przykładowa
konfiguracja z osobną korekcją dla dwóch kanałów:

```
Preamp: -5.37 dB
Channel: L
Filter 1: ON PK Fc 62.37 Hz Gain -6.10 dB Q 4.20
Channel: R
Filter 1: ON PK Fc 118.4 Hz Gain -3.20 dB Q 6.00
Channel: all
```

Kolejność ma znaczenie: polecenie `Channel:` zawęża zarówno filtry, jak i
preamp, dlatego wspólny preamp musi poprzedzać pierwszą linię `Channel:`, a
plik z korekcją osobną dla kanałów musi kończyć się `Channel: all`, inaczej zawężenie przeniosłoby się na
konfigurację dołączaną po nim. Częstotliwości są zapisywane z co najwyżej
dwoma miejscami po przecinku, ponieważ Equalizer APO interpretuje kropkę z
dokładnie trzema cyframi jako separator tysięcy (defekt F20). Każda
generowana konfiguracja musi dać się wczytać parserem `loopback.parse_eqapo`,
który odtwarza reguły interpretacji Equalizer APO i jest modelem, względem
którego oceniane są testy. Import konfiguracji Equalizer APO i eksportów REW do
warstw `user` i `curve` korzysta z tej samej funkcji czytającej linie `Filter`
(`filters.parse_eqapo_filter`); plik zawierający
cokolwiek, czego projekt nie potrafi wiernie odwzorować, jest odrzucany w
całości.

## Interfejs graficzny

### Struktura

GUI zbudowano w architekturze MVVM (podrozdział 4.4) z biblioteką ReactiveUI.
Widoki (`Views/`) opisują wygląd okien w języku XAML, a logika znajduje się w
modelach widoku (`ViewModels/`). W kartach Measure & Test i EQ wszystko, co
uruchamia proces, komunikuje się z demonem lub wyświetla okno dialogowe, jest
dostępne przez interfejsy programistyczne (`IProcessRunner`, `IDaemonClient`,
`IDaemonHost`, `IDialogService`, `IAutostart`). Ich implementacje przekazuje się
przez konstruktory lub właściwości, dzięki czemu testy podstawiają atrapy zamiast
prawdziwych narzędzi.

Okno główne ma trzy karty:

- **Equalizer** - dziesięć suwaków (±12 dB), preamp i przełącznik obejścia;
  zmiana jest wysyłana do demona dopiero 120 ms po ostatnim ruchu suwaka, aby jego
  przeciąganie nie tworzyło setek poleceń;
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

Rysunek 6.6 przedstawia kartę Measure & Test z wczytaną wcześniejszą sesją
pomiarową: po
lewej kolejne kroki sesji, po prawej lista przebiegów i raport wybranego z nich -
porównanie trzech metod pomiaru (sweep, MLS, szum różowy) dla jednego
głośnika w komorze bezechowej, różnice między metodami oraz koherencję pomiaru
szumem. W paśmie głośnika krzywe się pokrywają; rozbieżności poniżej ok. 45 Hz
wynikają z tego, że głośnik prawie nie promieniuje tam dźwięku i pomiar zawiera
głównie szum.

![Rys. 6.6. Karta Measure & Test: raport porównania metod pomiaru z sesji testowej](figures/out/gui_measure.png){width=84%}

Rysunek 6.7 przedstawia kartę EQ z projektem zbudowanym na pomiarze z komory
bezechowej, w którym na sygnał testowy nałożono cyfrowo nierównomierności
sztucznego pomieszczenia: dziesięć filtrów automatycznego korektora, trzy pasma korektora
graficznego, dwa filtry użytkownika i trzypunktową krzywą. Wykresy pokazują
wkład każdej warstwy i ich sumę oraz charakterystykę zmierzoną i
przewidywaną po korekcji, a pod nimi - wygenerowaną konfigurację Equalizer APO.

![Rys. 6.7. Karta EQ: warstwowy projekt korekcji z wykresami i wygenerowaną konfiguracją](figures/out/gui_eq.png){width=84%}

### Bezpieczeństwo użytkownika

Reguły wymagania WN4 (poziom początkowy -30 dBFS, ostrzeżenie powyżej -20 dBFS,
ograniczenie do -3 dBFS, potwierdzenie przed odtworzeniem) wymusza model widoku i
sprawdzają testy; narzędzie pomiarowe ogranicza poziom jeszcze raz, niezależnie od
GUI. Przycisk anulowania kończy narzędzie wraz z odtwarzaniem.

Zgodnie z WN5 plik `config.txt` Equalizer APO jest zmieniany tylko w sesji
testowej: sesja wykonuje jego kopię i zastępuje go linią `Include: live_test.txt`,
a przycisk **End test session** przywraca oryginał. Dzieje się tak również podczas
testowania pozostałych silników, ponieważ aktywny Equalizer APO nałożyłby na ten
sam dźwięk drugą korekcję. Plik presetu własnego APO jest przed zmianą kopiowany
do folderu przebiegu, a przy usuwaniu krzywej tam przenoszony; nigdy nie jest
kasowany. Wyniki (raporty JSON, odpowiedzi impulsowe, nagrania, konfiguracje)
trafiają do folderu sesji z datą i godziną, a w nim do numerowanych folderów
kolejnych kroków.

### Wybór silnika korekcji

Karta Measure & Test pozwala wybrać silnik, który ma stosować badaną krzywą.
Domyślnym jest `eq-daemon`. Rozpoczęcie sesji uruchamia demona w trybie obejścia, z wybranym
przetwornikiem jako wyjściem; zastosowanie krzywej wysyła preset w wersji 2
i odczytuje z niego stan, aby potwierdzić, że krzywa działa. Każda zastosowana krzywa jest zapisywana jako
`daemon_preset.json`, a opcja **Start eq-daemon at sign-in** zapisuje w kluczu
`Run` rejestru użytkownika wiersz poleceń uruchamiający demona z tą krzywą przy
logowaniu, z opcją `--wait-for-devices`, bo przetwornik USB może zostać
podłączony dopiero po zalogowaniu. Jeśli demon już działa, sesja przejmuje go po potwierdzeniu i
oddaje z zapisaną krzywą po zakończeniu.

Drugim silnikiem jest Equalizer APO, a trzecim - własne APO. W sesji z własnym APO
program odkłada kopię `apo_preset.json`, zapisuje w jego miejscu płaską krzywą,
następnie krzywą badaną, a na końcu przywraca kopię.
