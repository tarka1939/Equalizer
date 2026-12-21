# WYMAGANIA I ZAŁOŻENIA PROJEKTOWE

## Wymagania funkcjonalne

Wymagania wyprowadzono z celu pracy (rozdział 1) i z wytycznych projektowych
W1-W10 (podrozdział 2.8); przy każdym wymaganiu podano wytyczne, z których
wynika. Wymagania funkcjonalne:

- **WF1 - pomiar.** System odtwarza sygnał testowy wybraną metodą (sweep
  wykładniczy, MLS, szum), nagrywa go mikrofonem z wybranego wejścia i wyznacza
  odpowiedź impulsową oraz widmo tła. Przesunięcie zegarów przetwornika i mikrofonu
  jest usuwane przed analizą, a podejście zepsute (przesterowane, zagłuszone
  głośnym zdarzeniem w tle lub ze zgubionym buforem) jest odtwarzane ponownie.
  Kilka pomiarów można porównać, by ocenić ich powtarzalność (W8, W9).
- **WF2 - generowanie korekcji.** Z odpowiedzi impulsowej system wyznacza
  zestaw filtrów: graficzny (stałe pasma ISO), parametryczny (dowolna
  częstotliwość, dobroć i wzmocnienie, z półkami), FIR albo hybrydowy (kilka
  szerokich filtrów i FIR), do krzywej płaskiej, nachylonej albo wczytanej z
  pliku. Korekcja nie obejmuje pasma poza zakresem głośnika ani zakresu o
  niskim stosunku sygnału do szumu; użytkownik może ją dodatkowo ograniczyć
  do wybranego zakresu częstotliwości (w GUI domyślnie 20-300 Hz, poniżej
  obszaru przejściowego pomieszczenia). Filtry IIR mają swobodnie dobieraną
  częstotliwość i dobroć, a filtr FIR - rozdzielczość wystarczającą do
  odwzorowania modów pomieszczenia (W1-W5, W9, W10).
- **WF3 - korekcja osobna dla kanałów.** Każdy głośnik może mieć własną
  krzywą; wspólny preamp chroni przed przesterowaniem bez przesuwania obrazu
  stereo.
- **WF4 - zastosowanie w czasie rzeczywistym.** Korekcja obejmuje cały dźwięk
  systemu: w Windows przez własne APO, przez demona pracującego jako most
  WASAPI albo przez Equalizer APO; w Linuksie przez demona w grafie PipeWire.
  Zmiana krzywej nie wymaga restartu usługi audio i nie powoduje przerw w
  dźwięku.
- **WF5 - weryfikacja.** Przed zastosowaniem system przewiduje
  charakterystykę po korekcji; po zastosowaniu mierzy ją ponownie i porównuje
  z przewidywaniem (W7).
- **WF6 - edycja ręczna.** Użytkownik może dodać własne filtry, korektor
  graficzny i dowolne punkty krzywej oraz zaimportować konfigurację Equalizer
  APO lub eksport z REW.
- **WF7 - sterowanie programowe.** Działający silnik przyjmuje nową krzywą i
  zwraca swój stan przez udokumentowany protokół, z którego korzystają GUI i
  narzędzia wiersza poleceń.

## Wymagania niefunkcjonalne

- **WN1 - bezpieczeństwo czasu rzeczywistego.** Kod wykonywany w wywołaniu
  zwrotnym audio nie może alokować pamięci, blokować się na muteksach ani
  wykonywać wywołań systemowych o nieograniczonym czasie, ponieważ każde
  przekroczenie czasu bufora oznacza słyszalną przerwę.
- **WN2 - dokładność.** Silnik ma stosować krzywą zgodnie z modelem z
  dokładnością co najmniej 0,25 dB w zakresie 20 Hz-20 kHz (próg testów L2,
  L4 i L7), a w stanie obejścia (*bypass*) być przezroczysty.
- **WN3 - opóźnienie.** Etap IIR nie dodaje opóźnienia; etap FIR - co najwyżej
  jeden blok (255 próbek, 5,3 ms przy 48 kHz), niezależnie od długości
  filtru (W6). Most WASAPI utrzymuje konfigurowalny bufor między dwoma
  zegarami (domyślnie 40 ms). Przy odtwarzaniu muzyki opóźnienie samo w
  sobie nie jest istotne, lecz dźwięk odtwarzany przez system towarzyszy
  też obrazowi (filmy, gry); wymaganie ogranicza więc opóźnienie dodawane
  przez korekcję do pojedynczych milisekund, a w przypadku mostu - do
  wartości, którą użytkownik może dobrać.
- **WN4 - bezpieczeństwo słuchu i sprzętu.** Nic nie jest odtwarzane bez
  kliknięcia i potwierdzenia, które podaje urządzenie, metodę i poziom. Testy
  akustyczne zaczynają się od -30 dBFS, poziom jest ograniczony do -6 dBFS i
  oznaczany jako głośny powyżej -20 dBFS. Automatyczny preamp gwarantuje, że
  suma filtrów nie przesteruje sygnału.
- **WN5 - nieinwazyjność.** Program nie może trwale zmieniać konfiguracji
  użytkownika: zmiany w `config.txt` Equalizer APO odbywają się w ramach sesji
  testowej z kopią zapasową i przywróceniem, a zmiany rejestru przy instalacji
  APO są zapisywane i cofane.
- **WN6 - przenośność.** Rdzeń DSP i protokół sterujący nie zależą od
  platformy; zależne od systemu są wyłącznie backendy audio i instalacja APO.
- **WN7 - testowalność.** Każdy moduł ma testy automatyczne niewymagające
  sprzętu audio; to, czego nie da się sprawdzić bez sprzętu, jest objęte
  udokumentowanymi testami na żywo z kryteriami liczbowymi.
- **WN8 - odporność na awarie.** Utrata urządzenia audio nie może trwale
  wyłączyć korekcji: demon w Windows (most WASAPI) po odłączeniu urządzenia
  czeka na jego powrót i
  wznawia przetwarzanie bez ponownego uruchamiania, a niepoprawny plik
  presetu przy starcie powoduje start z płaską krzywą, nie odmowę startu.

## Założenia i ograniczenia

- Mikrofon pomiarowy może nie mieć pliku kalibracji. Wtedy krzywa koryguje
  łącznie mikrofon, głośnik i pomieszczenie; do pętli weryfikacji wystarczy
  jednak, by mikrofon był powtarzalny, a nie dokładny. Plik kalibracji można
  wczytać.
- Pomiar odbywa się w jednym punkcie. Uśrednianie przestrzenne jest możliwe
  przez wykonanie kilku pomiarów, ale nie jest automatyzowane.
- Korekcja jest minimalnofazowa; faza nadmiarowa nie jest korygowana.
  Odpowiedź toru można zapisać jako iloczyn części minimalnofazowej i
  wszechprzepustowej, $H = M \cdot A$ [@neely1979]. Część minimalnofazowa jest
  wyznaczona przez sam moduł i to ją odwraca korekcja amplitudowa. Część
  wszechprzepustowa, czyli faza nadmiarowa, ma płaski moduł i bierze się z
  opóźnień: z drogi dźwięku od głośnika do mikrofonu (czyste opóźnienie,
  nieszkodliwe), z silnych odbić, które sumują się z dźwiękiem bezpośrednim
  (podrozdział 2.2.3), oraz z filtrów zwrotnicy głośnika. Odwrotność tej części
  jest niestabilna albo nieprzyczynowa [@neely1979], więc dałoby się ją
  przybliżyć tylko filtrem FIR z dodatkowym opóźnieniem, sprzecznym z
  wymaganiem WN3. Byłaby też ważna tylko w punkcie pomiaru: to, czy odpowiedź
  pomieszczenia jest minimalnofazowa, zależało w symulacji Neely'ego i Allena
  od odbijalności ścian i od położenia źródła i odbiornika [@neely1979], a
  projekt mierzy w jednym punkcie. Po odwróceniu samej części minimalnofazowej
  odpowiedzi niebędącej minimalnofazową zostaje to, czego filtr nie usunął; w
  ich eksperymencie było to słyszalne jako ton „jak dzwonek” w tle
  [@neely1979]. Dlatego projekt koryguje tylko moduł, w ograniczonym paśmie i
  po wygładzeniu (wytyczne W1-W3, podrozdział 2.8).
- Instalacja własnego APO wymaga uprawnień administratora i, wobec braku
  podpisu cyfrowego, wyłączenia ochrony procesu `audiodg` (rozdział 6).

## Wybór technologii

| Moduł | Technologia | Uzasadnienie |
|----|-----|----------|
| Rdzeń DSP, APO, demon | C++17, CMake, MSVC / GCC | deterministyczny czas wykonania bez garbage collectore'a; interfejsy COM i PipeWire są w C/C++; jedna biblioteka dla wszystkich hostów |
| FFT | KissFFT [@kissfft] (licencja BSD) | mała, dołączana w źródłach; nie alokuje pamięci w trakcie transformacji, jeśli rozmiar FFT rozkłada się na czynniki pierwsze 2, 3 i 5 (np. $512 = 2^9$, $480 = 2^5 \cdot 3 \cdot 5$), a projekt dobiera taki rozmiar funkcją `kiss_fftr_next_fast_size_real` |
| Backend Linux | PipeWire [@pipewire] | współczesny serwer dźwięku Linuksa, węzeł filtra wstawiany w graf |
| Backend Windows | WASAPI [@ms_wasapi], APO [@ms_apo] | natywne interfejsy silnika audio Windows |
| CurveGen | Python 3.11+, NumPy, SciPy [@virtanen2020], Matplotlib | szybkie prototypowanie algorytmów numerycznych, optymalizacja z ograniczeniami (`lsq_linear`, `least_squares`) |
| GUI | C# / .NET 8, Avalonia 11 [@avalonia], ReactiveUI | wieloplatformowy interfejs w modelu MVVM: widok połączony z modelem widoku wiązaniami danych (*data binding*), więc logikę interfejsu można testować bez otwierania okien |
| Testy | własne makra C++ i CTest, pytest, xUnit | testy bez zewnętrznego frameworka po stronie C++, uruchamiane jednym poleceniem |
| Środowiska testowe | VirtualBox, jednorazowe maszyny Ubuntu i Windows | powtarzalny stan początkowy dla testów modyfikujących system |

: Tabela 4.1. Zastosowane technologie

Podział na języki wynika z różnych wymagań modułów. Ścieżka audio musi być
deterministyczna i działać wewnątrz procesów systemowych (`audiodg.exe`), co
przesądza o C++. Algorytmy pomiaru i dopasowania korzystają z bogatych
bibliotek numerycznych i zmieniały się najczęściej, co przemawia za Pythonem.
Interfejs graficzny powinien działać na obu platformach i być testowalny bez
uruchamiania okien, co zapewnia Avalonia z wzorcem MVVM. Moduły komunikują się
wyłącznie przez dobrze zdefiniowane granice: pliki JSON, protokół JSON-line i
wywołania wiersza poleceń z raportem JSON.
