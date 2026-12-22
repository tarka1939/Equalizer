# WSTĘP I CEL PRACY

## Motywacja

Praca dotyczy odsłuchu muzyki z zestawów głośnikowych ustawionych w
pomieszczeniu mieszkalnym. Przy odsłuchu słuchawkowym wpływ pomieszczenia
jest pomijalny i problem opisany niżej nie występuje.

Zestaw głośnikowy i słuchacz znajdują się w tym samym pomieszczeniu, które
wyznacza przestrzeń propagacji fali dźwiękowej. Dźwięk docierający do
słuchacza jest sumą fali bezpośredniej i fal odbitych od ścian, podłogi,
sufitu i wyposażenia. Wzajemne położenie głośnika i słuchacza tworzy więc
określoną, niepowtarzalną relację, którą opisuje funkcja przejścia od sygnału
elektrycznego doprowadzonego do głośnika do ciśnienia akustycznego w miejscu
odsłuchu; zmienia się ona przy każdej zmianie położenia głośnika lub
słuchacza [@toole2018]. Przedmiotem pracy jest charakterystyka amplitudowa
tej funkcji przejścia, mierzona w jednym, wybranym punkcie odsłuchu.

Na kształt tej charakterystyki wpływają dwa czynniki. Pierwszym jest sam
zestaw głośnikowy, którego charakterystyka amplitudowa nie jest płaska w
całym paśmie przenoszenia, a najsilniej odbiega od płaskiej na jego krańcach.
Drugim jest pomieszczenie, które zachowuje się jak układ rezonansowy: odbicia
od przegród tworzą fale stojące, czyli mody własne pomieszczenia, a te
powodują podbicia i dołki charakterystyki sięgające kilkunastu decybeli
[@garrett2020; @toole2018]. W zakresie częstotliwości, w którym mody są
rzadkie i dobrze rozdzielone - w typowym pokoju mieszkalnym poniżej ok.
200-400 Hz (podrozdział 2.2) - każdy z nich jest w charakterystyce widoczny
osobno. Powyżej tego zakresu mody nakładają się gęsto, a charakterystykę
kształtuje interferencja fali bezpośredniej z wieloma odbiciami. W efekcie
ten sam zestaw głośnikowy daje w różnych pomieszczeniach, a nawet w różnych
miejscach jednego pomieszczenia, wyraźnie różne charakterystyki.

Na charakterystykę w miejscu odsłuchu można wpływać na dwa sposoby. Pierwszym
są środki fizyczne: wybór położenia głośników i miejsca odsłuchu oraz zmiana
właściwości pochłaniających i rozpraszających pomieszczenia, do których
należą zarówno elementy wyposażenia (regały, dywany, zasłony), jak i
specjalne ustroje akustyczne. Drugim jest **korekcja cyfrowa**, czyli
filtr wstawiony w tor sygnału przed przetwornikiem cyfrowo-analogowym,
którego charakterystyka amplitudowa jest w przybliżeniu odwrotnością
zmierzonej nierównomierności. Korekcja cyfrowa nie wymaga zmian w
pomieszczeniu, można ją zmieniać i wyłączać, a jej wynik da się zmierzyć i
przewidzieć. Nie usuwa jednak przyczyn zjawisk akustycznych: działa w
punkcie pomiaru, nie poprawia dołków wynikających z interferencji
[@toole2018] i nie zastępuje środków fizycznych, lecz je uzupełnia.

Narzędzia umożliwiające cyfrową korekcję charakterystyki amplitudowej można
podzielić na trzy grupy. Pierwszą stanowią programy do pomiaru i analizy
warunków akustycznych, np. Room EQ Wizard [@rew]; wynikiem ich działania są
parametry filtrów korygujących. Drugą grupę stanowią programy korekcji dźwięku
w systemie operacyjnym, np. Equalizer APO [@eqapo], które przetwarzają cały
dźwięk odtwarzany przez system, a do działania wymagają skonfigurowania
filtrów. Przy korzystaniu z narzędzi obu grup użytkownik przenosi wyniki
pomiaru z jednego programu do drugiego i sam sprawdza, czy korekcja
przyniosła zamierzony skutek. Trzecią grupę stanowią systemy zintegrowane,
np. Dirac Live [@dirac], które łączą pomiar i korekcję w jednym, płatnym
produkcie o zamkniętym kodzie. Szczegółowy przegląd tych narzędzi zawiera
rozdział 3.

Niniejsza praca dotyczy przypadku, w którym użytkownik chce połączyć pomiar,
wyznaczenie korekcji, jej zastosowanie i sprawdzenie wyniku w jednym pakiecie
o publicznie dostępnym kodzie źródłowym, działającym w systemach Windows i
Linux, przy użyciu posiadanego sprzętu (przetwornika cyfrowo-analogowego,
zestawu głośnikowego i mikrofonu).

## Cel i zakres pracy

Celem pracy było zaprojektowanie i wykonanie oprogramowania, które w jednym
pakiecie realizuje korekcję charakterystyki amplitudowej toru odsłuchowego z
**akustycznym sprzężeniem zwrotnym**, tj. procedurę złożoną z czterech
kroków:

1. **pomiar** - odtworzenie sygnału pomiarowego przez zestaw głośnikowy,
   zarejestrowanie go mikrofonem w miejscu odsłuchu i wyznaczenie odpowiedzi
   impulsowej toru;
2. **wyznaczenie korekcji** - automatyczne wyznaczenie, na podstawie
   zmierzonej odpowiedzi impulsowej, filtrów, które sprowadzają
   charakterystykę amplitudową toru do zadanej krzywej docelowej;
3. **zastosowanie** - filtrowanie strumienia dźwięku odtwarzanego przez
   system operacyjny wyznaczonymi filtrami, w czasie rzeczywistym;
4. **weryfikacja** - ponowny pomiar i porównanie jego wyniku z wynikiem
   przewidzianym przed zastosowaniem korekcji; w razie potrzeby kolejne
   powtórzenie procedury.

Odbiorcami oprogramowania są osoby słuchające muzyki w domu, które nie są
specjalistami w dziedzinie akustyki. Wynikają z tego założenia rozwinięte w
rozdziale 4: obsługa przez graficzny interfejs, bezpieczne poziomy sygnałów
pomiarowych, automatyczny dobór parametrów filtrów oraz potwierdzenie
poprawności każdego kroku pomiarem.

Zakres prac obejmował:

- analizę zjawisk akustycznych i metod przetwarzania sygnałów, z których
  wynikają wytyczne projektowe (rozdział 2), oraz przegląd istniejących
  narzędzi (rozdział 3);
- sformułowanie wymagań i projekt architektury systemu (rozdziały 4 i 5);
- implementację procedury korekcji strumienia dźwiękowego w czasie
  rzeczywistym dla systemów Windows i Linux;
- implementację pomiaru odpowiedzi impulsowej metodami korelacyjnymi (sygnał
  sinusoidalny o wykładniczo narastającej częstotliwości oraz sekwencja MLS)
  i metodą odpowiedzi w stanie ustalonym dla szumu różowego, a także
  algorytmów wyznaczania filtrów korekcyjnych;
- implementację graficznego interfejsu użytkownika prowadzącego przez
  wszystkie kroki procedury (rozdział 6);
- weryfikację poprawności oprogramowania testami automatycznymi i pomiarami
  w pomieszczeniu rzeczywistym oraz w komorze bezechowej (rozdział 7).

Praca dotyczy korekcji charakterystyki amplitudowej w jednym punkcie
odsłuchu. Podstawy tego założenia omówiono w rozdziałach 2 i 4, a wynikające z
niego ograniczenia i kierunki dalszego rozwoju - w rozdziale 8.

## Układ pracy

Praca składa się z ośmiu rozdziałów i trzech załączników. W rozdziale 2
przedstawiono zjawiska akustyczne i metody przetwarzania sygnałów istotne dla
korekcji charakterystyki amplitudowej i sformułowano wynikające z nich
wytyczne projektowe. Rozdział 3 zawiera przegląd istniejących narzędzi do
pomiaru i korekcji. W rozdziale 4 zebrano wymagania funkcjonalne i
niefunkcjonalne oraz założenia projektowe i uzasadniono wybór technologii.
Rozdział 5 opisuje architekturę systemu: moduły, przepływ danych w procedurze
korekcji, format plików konfiguracyjnych i protokół sterowania. Rozdział 6
dotyczy implementacji poszczególnych modułów. W rozdziale 7 przedstawiono
sposób weryfikacji oprogramowania i jej wyniki, w tym wyniki pomiarów w
pomieszczeniu rzeczywistym i w komorze bezechowej. Rozdział 8 podsumowuje
pracę, jej ograniczenia i kierunki dalszego rozwoju. Załączniki zawierają opis
protokołu sterującego, przykładowy plik konfiguracyjny oraz instrukcję
budowania i uruchomienia oprogramowania.
