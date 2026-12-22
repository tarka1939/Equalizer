# WYMAGANIA I ZAŁOŻENIA PROJEKTOWE

## Wymagania funkcjonalne

Wymagania wyprowadzono z celu pracy (rozdział 1) i z wytycznych projektowych
W1-W10 (podrozdział 2.8). Tam, gdzie wymaganie wynika z teorii, wytyczne podano w
nawiasie; pozostałe wynikają z celu pracy i sposobu użycia programu. Spełnienie
każdego wymagania sprawdzono w podrozdziale 7.7. Wymagania funkcjonalne:

- **WF1 - pomiar.** System odtwarza sygnał testowy wybraną metodą, nagrywa go
  mikrofonem z wybranego wejścia i wyznacza odpowiedź impulsową oraz widmo tła.
  Domyślną metodą jest MLS, która przy danym poziomie szczytowym dostarcza
  najwięcej energii, co jest ważne przy cichym pomiarze (podrozdział 2.6.2).
  Metodą odniesienia jest sweep wykładniczy: oddziela zniekształcenia nieliniowe
  od odpowiedzi liniowej i jest najmniej wrażliwy na przesunięcie zegarów
  (podrozdział 2.6.1). Trzecią możliwością jest pomiar szumem. Przesunięcie zegarów
  przetwornika i mikrofonu jest usuwane przed analizą tam, gdzie wpływa na wynik.
  Pojedyncze odtworzenie i nagranie sygnału, nazywane dalej podejściem, jest
  powtarzane, jeśli zostało zakłócone (przesterowanie, głośne zdarzenie w tle,
  utrata fragmentu nagrania). Kilka pomiarów można porównać, by ocenić ich
  powtarzalność (W8, W9).
- **WF2 - generowanie korekcji.** Z odpowiedzi impulsowej system wyznacza
  zestaw filtrów w jednym z pięciu trybów:
  graficznym (dziesięć filtrów o stałych częstotliwościach środkowych co oktawę,
  od 31 Hz do 16 kHz, według szeregu ISO), parametrycznym (dowolna częstotliwość,
  dobroć i wzmocnienie, z półkami), hybrydowym (kilka szerokich filtrów i FIR),
  FIR albo odwrotnym (FIR odwracający charakterystykę wygładzoną słabiej niż w
  trybie FIR). Celem jest charakterystyka płaska, nachylona albo wczytana z pliku. Korekcja nie obejmuje pasma poza zakresem głośnika ani zakresu o
  niskim stosunku sygnału do szumu; użytkownik może ją dodatkowo ograniczyć
  do wybranego zakresu częstotliwości (w interfejsie graficznym domyślnie 20-300 Hz, co obejmuje zakres modalny i sięga
  środka typowego obszaru przejściowego). Filtr FIR ma rozdzielczość
  nie gorszą niż ok. 3 Hz przy częstotliwości próbkowania do 48 kHz, czyli 16 384
  współczynniki; silnik przyjmuje też filtry o innej długości, do 65 536
  współczynników, więc użytkownik może zastosować filtr zaprojektowany
  innym programem (W1-W6, W9, W10).
- **WF3 - korekcja osobna dla kanałów.** Każdy głośnik może mieć własną
  krzywą; wzmocnienie wstępne (preamp) jest wspólne, więc chroni przed
  przesterowaniem bez zmiany proporcji poziomów między kanałami.
- **WF4 - zastosowanie w czasie rzeczywistym.** Korekcja obejmuje dźwięk
  wszystkich programów, a nie tylko jednego odtwarzacza, w systemach Windows i
  Linux. Zmiana krzywej nie wymaga ponownego uruchomienia systemu dźwięku i nie
  powoduje przerw w odtwarzaniu.
- **WF5 - weryfikacja.** Przed zastosowaniem system przewiduje
  charakterystykę po korekcji; po zastosowaniu mierzy ją ponownie i porównuje
  z przewidywaniem (W7).
- **WF6 - edycja ręczna.** Użytkownik może dodać własne filtry, korektor
  graficzny (10, 15 albo 31 pasm) i dowolne punkty krzywej oraz zaimportować konfigurację Equalizer
  APO lub eksport z REW.
- **WF7 - sterowanie programowe.** Działający silnik przyjmuje nową krzywą i
  zwraca swój stan przez udokumentowany protokół, z którego korzystają GUI i
  narzędzia wiersza poleceń.

## Wymagania niefunkcjonalne

- **WN1 - bezpieczeństwo czasu rzeczywistego.** System dźwięku co kilka
  milisekund wywołuje funkcję programu, która musi przetworzyć kolejną porcję
  próbek (bufor), zanim skończy się odtwarzanie poprzedniej; przekroczenie tego
  czasu oznacza słyszalną przerwę. Kod tej funkcji, nazywanej wywołaniem
  zwrotnym (*callback*), nie może więc przydzielać pamięci, czekać na blokady
  zajęte przez inne wątki ani wykonywać wywołań systemowych, których czas nie
  jest ograniczony.
- **WN2 - dokładność.** Silnik ma stosować krzywą zgodnie z modelem z
  dokładnością co najmniej 0,25 dB w zakresie 20 Hz-20 kHz, a w stanie obejścia
  (*bypass*) przepuszczać sygnał bez zmian. Próg przyjęto tak, by błąd silnika był o rząd
  wielkości mniejszy od korygowanych nierównomierności, sięgających kilku
  decybeli.
- **WN3 - opóźnienie.** Etap IIR nie dodaje opóźnienia; etap FIR - co najwyżej
  jeden blok (255 próbek, 5,3 ms przy 48 kHz), niezależnie od długości
  filtru (W6). Przy samym odtwarzaniu muzyki opóźnienie nie jest istotne, ale
  korekcja obejmuje cały dźwięk systemu, także towarzyszący obrazowi w filmach i
  grach, dlatego samo filtrowanie może wnieść najwyżej kilka milisekund. Jeżeli
  dźwięk trzeba przenieść między dwoma urządzeniami o niezależnych zegarach,
  potrzebny jest dodatkowy bufor wyrównujący; jego długość (domyślnie 40 ms)
  użytkownik może zmienić, wybierając między opóźnieniem a odpornością na
  przerwy.
- **WN4 - bezpieczeństwo słuchu i sprzętu.** Nic nie jest odtwarzane bez
  kliknięcia i potwierdzenia, które podaje urządzenie, metodę i poziom. Program
  nie zna wzmocnienia wzmacniacza, więc testy akustyczne zaczynają się od niskiego
  poziomu -30 dBFS, który użytkownik podnosi stopniowo. Powyżej -20 dBFS
  potwierdzenie ostrzega, że będzie głośno, a poziomu wyższego niż -3 dBFS nie da
  się ustawić. Preamp jest dobierany automatycznie tak, by wzmocnienie sumy
  filtrów nie przekraczało 0 dB przy żadnej częstotliwości; przekroczenia
  szczytowe, które mimo to powstaną (zmiana faz może podnieść szczyt sygnału),
  są obcinane do pełnej skali.
- **WN5 - nieinwazyjność.** Program nie może trwale zmieniać konfiguracji
  użytkownika: zmiany w `config.txt` Equalizer APO odbywają się w ramach sesji
  testowej z kopią zapasową i przywróceniem, a zmiany rejestru przy instalacji
  APO są zapisywane i cofane.
- **WN6 - przenośność.** Rdzeń DSP i protokół sterujący nie zależą od
  platformy; zależne od systemu są wyłącznie moduły współpracujące z
  systemem dźwięku (dalej: backendy audio) i instalacja korektora w systemie.
- **WN7 - testowalność.** Każdy moduł ma testy automatyczne niewymagające
  sprzętu audio; to, czego nie da się sprawdzić bez sprzętu, jest objęte
  udokumentowanymi testami na działającym systemie, z kryteriami liczbowymi.
  Testów odsłuchowych nie przewidziano: ocena opiera się wyłącznie na pomiarach.
- **WN8 - odporność na awarie.** Utrata urządzenia audio nie może trwale
  wyłączyć korekcji: po odłączeniu urządzenia program czeka na jego powrót i
  wznawia przetwarzanie bez ponownego uruchamiania. Niepoprawny plik z zapisaną
  krzywą (dalej: preset) powoduje start z płaską krzywą, a nie odmowę startu,
  ponieważ brak silnika oznaczałby ciszę.

## Założenia i ograniczenia

- Mikrofon pomiarowy może nie mieć pliku kalibracji. Wtedy krzywa koryguje
  łącznie mikrofon, głośnik i pomieszczenie; do pętli weryfikacji wystarczy
  jednak, by mikrofon był powtarzalny, a nie dokładny. Plik kalibracji można
  wczytać.
- Pomiar odbywa się w jednym punkcie. Uśrednianie przestrzenne jest możliwe
  przez wykonanie kilku pomiarów, ale nie jest automatyzowane.
- Korekcja jest minimalnofazowa; faza nadmiarowa nie jest korygowana.
  Jej
  korekcja wymagałaby dodatkowego opóźnienia, sprzecznego z wymaganiem WN3, i
  byłaby ważna tylko w punkcie pomiaru (podrozdział 2.2.3). Dlatego projekt
  koryguje sam moduł charakterystyki, w ograniczonym paśmie i po wygładzeniu
  (W1-W3).
- Korektor działający wewnątrz silnika dźwięku Windows (własne APO) wymaga do
  instalacji uprawnień administratora. Biblioteka nie ma podpisu cyfrowego, więc
  może być też konieczne wyłączenie ochrony procesu `audiodg.exe`, w którym działa
  silnik dźwięku (podrozdział 6.2).

## Wybór technologii

Wybrane technologie zestawiono w tabeli 4.1. Demonem nazywa się w niej i dalej
program działający w tle, bez okna, który stosuje korekcję; silniki korekcji
działają w Windows jako APO (podrozdział 3.1) albo jako demon korzystający z
interfejsu dźwięku WASAPI, a w Linuksie - jako demon dołączony do serwera
dźwięku PipeWire.

| Moduł | Technologia | Uzasadnienie |
|----|-----|----------|
| Rdzeń DSP, APO, demon | C++17, CMake, MSVC / GCC | deterministyczny czas wykonania bez automatycznego odzyskiwania pamięci, które mogłoby wstrzymać wątek dźwięku; interfejsy COM i PipeWire są w C/C++; jedna biblioteka dla wszystkich silników |
| FFT | KissFFT [@kissfft] (licencja BSD) | mała, dołączana w źródłach; nie alokuje pamięci w trakcie transformacji, jeśli rozmiar FFT rozkłada się na czynniki pierwsze 2, 3 i 5 (np. $512 = 2^9$, $480 = 2^5 \cdot 3 \cdot 5$), a projekt dobiera taki rozmiar funkcją `kiss_fftr_next_fast_size_real` |
| Backend Linux | PipeWire [@pipewire] | współczesny serwer dźwięku Linuksa, filtr dołączany do grafu połączeń między programami a urządzeniami |
| Backend Windows | WASAPI [@ms_wasapi], APO [@ms_apo] | natywne interfejsy silnika audio Windows |
| CurveGen | Python 3.11+, NumPy, SciPy [@virtanen2020], Matplotlib | szybkie prototypowanie algorytmów numerycznych, optymalizacja z ograniczeniami (`lsq_linear`, `least_squares`) |
| GUI | C# / .NET 8, Avalonia 11 [@avalonia], ReactiveUI | wieloplatformowy interfejs w modelu MVVM: widok połączony z modelem widoku wiązaniami danych (*data binding*), więc logikę interfejsu można testować bez otwierania okien |
| Testy | własne makra C++ i CTest, pytest, xUnit | testy bez zewnętrznego frameworka po stronie C++; w Windows wszystkie zestawy uruchamia jedno polecenie |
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
