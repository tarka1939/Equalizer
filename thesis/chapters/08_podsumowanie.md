# PODSUMOWANIE

## Osiągnięte wyniki

Celem pracy było oprogramowanie, które w jednym pakiecie mierzy
charakterystykę toru odsłuchowego, automatycznie wyznacza korekcję, stosuje ją
do całego dźwięku systemu i pozwala sprawdzić jej efekt ponownym pomiarem. Cel
ten został osiągnięty. Zrealizowano:

- wspólny rdzeń przetwarzania sygnałów w C++17: kaskadę do 128 sekcji
  dwukwadratowych ośmiu typów, liczonych w podwójnej precyzji, oraz splot
  partycjonowany dla filtrów FIR do 65 536 współczynników, o opóźnieniu 5,3 ms
  niezależnym od długości filtru;
- trzy drogi zastosowania korekcji do dźwięku systemu: własne APO w silniku
  audio Windows, demona `eq-daemon` w grafie PipeWire oraz tego samego demona jako
  most WASAPI w Windows, a także eksport do Equalizer APO;
- narzędzie CurveGen z trzema metodami pomiaru, które usuwa przesunięcie zegarów
  przetwornika i mikrofonu, powtarza zakłócone podejścia i ogranicza korekcję do
  pasma głośnika oraz zakresu wystarczająco odległego od szumu; wyznacza korekcję w
  pięciu trybach: graficznym, parametrycznym, hybrydowym, FIR i odwrotnym;
- interfejs graficzny prowadzący przez całą pętlę, z ograniczeniami poziomu
  sygnału i przywracaniem konfiguracji użytkownika;
- wielopoziomową weryfikację: ponad 800 testów automatycznych, testy w
  jednorazowych maszynach wirtualnych, pomiary cyfrowe na działającym systemie
  dźwięku i cztery przebiegi akustyczne.

Najważniejsze zmierzone wyniki są następujące:

- **Dokładność silników.** W testach cyfrowych poniżej pełnej skali każdy silnik
  stosował sprawdzone konfiguracje z odchyleniem do 0,1 dB od modelu, przy
  wymaganych 0,25 dB. Wyjątkiem są krzywe `GraphicEQ` o bardzo stromych zboczach w
  Equalizer APO (0,78 dB).
- **Pomieszczenie mieszkalne.** Korekcja parametryczna zmniejszyła odchylenie RMS w
  ocenie pasmowej (podrozdział 5.2) z 4,39 do 1,28 dB po jednym przejściu i do
  0,84 dB po dwóch, a hybrydowa w ocenie gęstej z 4,54 do 0,90 dB. Mod przy ok.
  62 Hz, podnoszący poziom o ok. 8 dB, usunęły wszystkie tryby z błędem do 2 dB, a
  parametryczny, hybrydowy i odwrotny - do 1 dB.
- **Zgodność z przewidywaniem.** W komorze bezechowej wartość RMS po korekcji
  różniła się od przewidywanej o najwyżej 0,03 dB, a największy błąd w
  pojedynczym paśmie wyniósł 0,52 dB. W pomieszczeniu błąd w paśmie wynosił
  0,5-0,6 dB, z wyjątkiem trybu hybrydowego (1,86 dB przy 125 Hz, w głębokim dołku).
- **Potwierdzenie przyrządem zewnętrznym.** Charakterystyka głośnika wyznaczona
  przez program w komorze bezechowej zgadzała się ze wskazaniami analizatora NTi
  Audio XL2, pracującego z tym samym mikrofonem, do 0,16-0,26 dB RMS w zakresie
  125 Hz-10 kHz. Według tego analizatora korekcja nałożona przez własne APO
  zmniejszyła odchylenie od charakterystyki płaskiej z 3,36 do 0,13 dB RMS.

## Wnioski

Pierwszy wniosek dotyczy korekcji. Korektor graficzny o stałych pasmach nie usuwa
dokładnie wąskich modów pomieszczenia: potrzebne są filtry o dobieranej
częstotliwości i dobroci albo długi filtr FIR, a wzmocnienia nakładających się
filtrów trzeba wyznaczać łącznie. Korekcja nie może też być prostym odwróceniem
pomiaru. Bez ograniczenia do pasma głośnika preamp potrafił wyciszyć cały sygnał, a
głębokich dołków w pomieszczeniu nie dało się wypełnić przy podbiciu do 12 dB.
Przesunięcie mikrofonu o kilka centymetrów zmieniało charakterystykę o ok. 3 dB RMS,
więc dokładna korekcja całego pasma w jednym punkcie nie oznacza poprawy w całym
miejscu odsłuchu.

Drugi wniosek dotyczy weryfikacji. Kilka poważnych defektów - APO, które nie
przetwarzało dźwięku, konfiguracje błędnie odczytywane przez Equalizer APO, demon
zaprojektowany dla złej częstotliwości próbkowania i pomiar zniekształcony przez
przesunięcie zegarów - przeszło przez testy automatyczne, ponieważ testy dzieliły z
kodem to samo błędne założenie. Wykrył je dopiero pomiar sygnału, który
rzeczywiście dociera do przetwornika lub mikrofonu. Pomiar cyfrową pętlą zwrotną i
porównanie z innymi narzędziami, Equalizer APO i analizatorem XL2, były więc dla
projektu równie ważne jak sam kod przetwarzania.

## Ograniczenia

- **Pomiar w jednym punkcie.** Powyżej częstotliwości przejściowej pomieszczenia
  (ok. 200-400 Hz) charakterystyka w jednym punkcie zawiera wpływ głośnika, jego
  kierunkowości i odbić, więc korekcja ma tam ograniczoną wartość i może pogorszyć
  brzmienie dobrego głośnika [@toole2018; @toole2013]. Projekt ogranicza ten skutek
  wygładzaniem i domyślnym zakresem korekcji w GUI (20-300 Hz). Łagodniejsze
  ograniczenie, zależne od częstotliwości, oraz pomijanie wąskich dołków w trybie
  parametrycznym są dostępne, lecz domyślnie wyłączone, bo sprawdzono je tylko na
  pomieszczeniu syntetycznym.
- **Brak kalibracji mikrofonu.** Wszystkie pomiary wykonano bez pliku kalibracji,
  a w pomieszczeniu - mikrofonami laptopa, więc korekcja obejmowała też
  charakterystykę mikrofonu. Porównanie z analizatorem XL2 sprawdza program, a nie
  mikrofon, który był wspólny.
- **Brak oceny odsłuchowej.** Skuteczność oceniono wyłącznie pomiarami. Nie
  sprawdzono, czy i w jakim stopniu słuchacze odbierają korekcję jako poprawę.
- **Tylko charakterystyka amplitudowa.** Korekcja filtrami minimalnofazowymi nie
  usuwa dołków interferencyjnych i fazy nadmiarowej (podrozdział 2.2.3), nie
  wyrównuje czasowo głośników i nie obejmuje wielu miejsc odsłuchu naraz. Może
  uzupełnić ustawienie głośników i ustroje akustyczne, ale ich nie zastąpi.
- **Stała długość filtru FIR.** Filtr ma zawsze 16 384 współczynniki, więc przy
  częstotliwościach próbkowania powyżej 48 kHz jego rozdzielczość jest odpowiednio
  mniejsza.
- **Instalacja.** Własne APO wymaga uprawnień administratora i, jako niepodpisane,
  może wymagać wyłączenia ochrony procesu `audiodg.exe`; demon w Windows wymaga
  kabla wirtualnego. Systemu macOS projekt nie obsługuje.
- **Poziom odniesienia oceny pasmowej.** Ocena ta odnosi poziomy do 1 kHz, więc
  nierównomierność dokładnie przy tej częstotliwości przesuwa wszystkie pozostałe
  pasma; dlatego uzupełniono ją oceną gęstą.
- **Testy niewykonane.** Nie sprawdzono obsługi GUI według pełnej listy kroków (L6), całej pętli z demonem z poziomu GUI (L7.6) ani uruchamiania demona przy logowaniu, a trybu FIR nie zmierzono akustycznie.

## Kierunki dalszego rozwoju

- **Dokończenie pomiarów:** testy L6, L7.6 i uruchamiania przy logowaniu, pomiar trybu
  FIR oraz powtórzenie przebiegu w pomieszczeniu skalibrowanym mikrofonem.
- **Uśrednianie przestrzenne.** Korekcja dopasowana do średniej z kilku pozycji
  mikrofonu (np. 5-9 w promieniu 30-50 cm wokół miejsca odsłuchu, dla każdego
  głośnika osobno) byłaby mniej zależna od lokalnych dołków interferencyjnych, choć
  uśrednianie usuwa też różnice, które słuchacz w danym miejscu słyszy
  [@toole2018].
- **Wybór ustawień domyślnych.** W pomieszczeniu tryb hybrydowy dał najbardziej
  płaską charakterystykę w ocenie gęstej, a parametryczny w pasmowej. O zmianie
  domyślnego trybu, a także o domyślnym włączeniu ograniczenia powyżej
  częstotliwości przejściowej i pomijania dołków, powinny zdecydować dalsze pomiary
  i testy odsłuchowe.
- **Długość filtru FIR** dobierana do częstotliwości próbkowania (65 536
  współczynników przy 192 kHz) i wybierana przez użytkownika. Alternatywą jest
  kilka filtrów o różnych długościach dla różnych zakresów częstotliwości, co
  wymaga jednak podziału sygnału na pasma i może powodować błędy w okolicy
  częstotliwości podziału.
- **Korekcja fazy.** Filtr projektowany bezpośrednio ze zmierzonej odpowiedzi
  impulsowej mógłby korygować także część fazy nadmiarowej, kosztem dodatkowego
  opóźnienia, którego wielkość wybierałby użytkownik.
- **Pomiar szumem różowym:** wyjaśnienie zaniżonych wyników przy 8-16 kHz w
  pomieszczeniu.
- **Instalacja:** podpisane APO instalowane standardową drogą oraz moduł dla
  systemu macOS (CoreAudio).
