# PODSTAWY TEORETYCZNE

## Tor odsłuchowy jako układ liniowy

Tor od próbki cyfrowej do ciśnienia akustycznego w miejscu odsłuchu
(przetwornik cyfrowo-analogowy, wzmacniacz, głośnik, pomieszczenie i mikrofon
pomiarowy) przy umiarkowanych poziomach można z dobrym przybliżeniem traktować
jako układ liniowy i niezmienny w czasie. Taki układ jest w pełni opisany przez
odpowiedź impulsową $h[n]$, a jego wyjście jest splotem wejścia z tą
odpowiedzią [@oppenheim1975]:

$$
y[n] = \sum_{k=0}^{\infty} h[k]\, x[n-k].
$$

Transformata Fouriera odpowiedzi impulsowej daje charakterystykę
częstotliwościową $H(f)$, której moduł wyrażony w decybelach,
$20\log_{10}|H(f)|$, jest **charakterystyką amplitudową** - wielkością, którą
korektor ma wyrównać. Dla kaskady układów (np. kilku filtrów połączonych
szeregowo) funkcje przejścia się mnożą, a więc ich charakterystyki amplitudowe w
decybelach **sumują się**. Ta prosta własność jest podstawą całego modelu
przewidywania w projekcie: charakterystyka po korekcji to zmierzona
charakterystyka plus suma charakterystyk filtrów.

## Akustyka pomieszczenia odsłuchowego

### Mody własne

Powietrze w zamkniętym pomieszczeniu jest układem drgającym, podobnie jak
struna lub piszczałka organowa. Fala odbita od ścian nakłada się na falę
padającą, a przy pewnych częstotliwościach suma tworzy **falę stojącą**:
rozkład ciśnienia, którego miejsca największej amplitudy (strzałki) i miejsca
zerowe (węzły) pozostają w ustalonych punktach pomieszczenia. Każdy taki
rozkład, wraz z jego częstotliwością, nazywa się **modem własnym**
(rezonansem) pomieszczenia. W pomieszczeniu prostopadłościennym o sztywnych
ścianach i wymiarach $L_x, L_y, L_z$ mody występują przy częstotliwościach
[@garrett2020]:

$$
f_{n_x n_y n_z} = \frac{c}{2}\sqrt{\left(\frac{n_x}{L_x}\right)^2 + \left(\frac{n_y}{L_y}\right)^2 + \left(\frac{n_z}{L_z}\right)^2},
$$

gdzie $c \approx 343$ m/s jest prędkością dźwięku, a $n_x, n_y, n_z$ są
nieujemnymi liczbami całkowitymi. Dla pokoju o długości 5 m pierwszy mod osiowy
leży przy ok. 34 Hz. W zakresie niskich częstotliwości mody są rzadkie i
dobrze rozdzielone, więc każdy z nich wytwarza w charakterystyce wąskie
podbicie lub - w węźle fali stojącej - dołek. Granicę tego zakresu wyznacza
częstotliwość przejściowa (Schroedera)

$$
f_S \approx 2000\sqrt{\frac{T_{60}}{V}},
$$

gdzie $V$ jest objętością w m³, a $T_{60}$ - **czasem pogłosu** w sekundach,
czyli czasem, w którym po wyłączeniu źródła energia dźwięku w pomieszczeniu
maleje o 60 dB (milion razy). Czas pogłosu wynika z objętości pomieszczenia i
z tego, ile energii pochłaniają jego powierzchnie przy każdym odbiciu; opisuje
to wzór Sabine'a $T_{60} \approx 0{,}16\,V/A$, gdzie $A$ jest równoważną
powierzchnią pochłaniania w m² [@garrett2020]. Duże, puste pomieszczenie o
twardych ścianach ma długi pogłos, a mały pokój z meblami, zasłonami i
dywanem - krótki. Powyżej $f_S$ mody nakładają się gęsto i pole akustyczne
ma charakter statystyczny. Wzór na $f_S$ wynika
z warunku, by w paśmie połówkowej mocy jednego modu, o szerokości
$\Delta f \approx 2{,}2/T_{60}$, mieściły się co najmniej trzy mody
[@garrett2020]. Zakłada on jednak pole dyfuzyjne, którego mały, wytłumiony
pokój mieszkalny nie ma, dlatego $f_S$ należy traktować jako środek obszaru
przejściowego, a nie ostrą granicę. Dla typowego pokoju mieszkalnego obszar
ten leży w okolicy 200-400 Hz [@toole2018].

Z tej samej szerokości pasma wynika dobroć pojedynczego modu [@garrett2020]:

$$
Q = \frac{f}{\Delta f} \approx \frac{f\,T_{60}}{2{,}2}
$$

Mod przy 40 Hz w pokoju o czasie pogłosu 0,4 s ma więc
$Q \approx 7$ - znacznie więcej niż filtry korektora graficznego ($Q$ rzędu
1-4), co uzasadnia zakres dobroci solvera parametrycznego (0,5-12, rozdział 6).

### Konsekwencje dla korekcji

Z rozróżnienia tego wynikają trzy reguły, które projekt stosuje:

- **Poniżej $f_S$** odpowiedź jest zdominowana przez mody, które są w dobrym
  przybliżeniu układami minimalnofazowymi. Podbicie modu można więc skutecznie
  stłumić filtrem o odwrotnej charakterystyce, umieszczonym dokładnie na jego
  częstotliwości i o podobnej dobroci. Ponieważ układ jest minimalnofazowy,
  filtr usuwa nie tylko podbicie amplitudy, lecz także przedłużone
  wybrzmiewanie modu, co widać na wykresach kaskadowych (*waterfall*) przed i
  po korekcji [@toole2018; @toole2026].
- **Głębokie, wąskie dołki** wynikają zwykle z interferencji (znoszenia się
  fali bezpośredniej i odbitej). Takiego dołka nie da się „wypełnić”
  podbiciem: podbicie zwiększa obie składowe jednakowo, nie usuwając
  znoszenia się, a zużywa zapas wysterowania. Co więcej, dołek istnieje
  tylko w punkcie pomiaru, a podbicie wprowadza rezonans słyszalny w całym
  pomieszczeniu [@toole2018]. Korekcja powinna je omijać.
- **Powyżej $f_S$** charakterystyka zmienia się istotnie przy przesunięciu
  mikrofonu o kilkanaście centymetrów, dlatego precyzyjna korekcja w jednym
  punkcie przestaje mieć sens; właściwe jest ograniczenie się do szerokich
  trendów oraz wygładzanie pomiaru.

Ostatnia reguła wymaga rozwinięcia, bo wyznacza granice całej metody. Powyżej
obszaru przejściowego charakterystyka zmierzona jednym mikrofonem w miejscu
odsłuchu jest sumą dźwięku bezpośredniego i wielu odbić, a jej kształt zależy
w równym stopniu od charakterystyki głośnika, jak od jego kierunkowości i
właściwości pochłaniających pomieszczenia. Słuchacz natomiast oddziela dźwięk
bezpośredni od odbić i ocenia przede wszystkim ten pierwszy. Odpowiedź
pomieszczenia z odbiciami na ogół nie jest minimalnofazowa: w symulacji
Neely'ego i Allena była taka tylko przy współczynniku odbicia ścian poniżej
ok. 37%, podczas gdy typowe ściany odbijają 70-90% [@neely1979]. Filtr nie
może więc takiej odpowiedzi odwrócić; „wyrównanie” jej
charakterystyki zmienia dźwięk bezpośredni i może pogorszyć brzmienie dobrego
głośnika [@toole2018; @toole2013]. Projekt łagodzi ten problem na kilka
sposobów: koryguje tylko w paśmie głośnika i w zakresie wiarygodnego pomiaru,
domyślnie wygładza pomiar przed dopasowaniem, ogranicza liczbę filtrów i w
trybie FIR pomija wąskie dołki (rozdział 6). Korekcję można też ograniczyć do
wybranego zakresu częstotliwości; w interfejsie graficznym jest to domyślnie
20-300 Hz, czyli zakres poniżej obszaru przejściowego (rozdział 6).
Opcjonalnie stosuje też
ograniczenie zależne od częstotliwości: powyżej podanej częstotliwości
przejściowej dopuszcza tylko szerokie filtry o małym podbiciu, a w trybie
parametrycznym może pomijać wąskie dołki tak jak w trybie FIR. Oba
ograniczenia są domyślnie wyłączone (rozdział 6).

Osobną kwestią jest **naturalny spadek charakterystyki głośnika** na krańcach
pasma (np. poniżej 45 Hz dla małego głośnika). Korekcja, która próbowałaby go
wyrównać, wymagałaby podbicia o kilkadziesiąt decybeli, a w rezultacie
ogromnego ujemnego wzmocnienia wstępnego (preampu) dla całego sygnału. Projekt
wykrywa więc pasmo przenoszenia głośnika i nie koryguje niczego poza nim
(rozdział 6).

## Wygładzanie ułamkowooktawowe

Surowa charakterystyka otrzymana z FFT odpowiedzi impulsowej ma rozdzielczość
stałą na skali liniowej (np. 2,9 Hz dla 16 384 próbek przy 48 kHz), co na skali
logarytmicznej oznacza tysiące punktów w zakresie wysokich częstotliwości i
silne poszarpanie wynikające z interferencji. Słuch ma natomiast w przybliżeniu
stałą rozdzielczość względną. Dlatego charakterystyki akustyczne ogląda się i
koryguje po **wygładzeniu ułamkowooktawowym** (CPB, *constant percentage
bandwidth*): wartość w punkcie $f$ jest średnią z pasma od
$f\cdot 2^{-1/(2N)}$ do $f\cdot 2^{1/(2N)}$, gdzie $1/N$ to szerokość
pasma w oktawach (uśrednianie do pasm 1/3 i 1/6 oktawy opisuje
[@everest2009], s. 416-417; wzór na granice pasma wynika z tej definicji). Typowe wartości to 1/3
oktawy do oceny ogólnego kształtu i 1/12-1/24 oktawy do korekcji szczegółowej.
Stosuje się też **wygładzanie zmienne**, wąskie w basie i szerokie w górze
pasma, odpowiadające opisanemu wyżej podziałowi na zakres modalny i
statystyczny; projekt implementuje wariant znany z programu REW: 1/48 oktawy do
100 Hz, 1/3 oktawy od 10 kHz i przejście pomiędzy nimi [@rew_smoothing].

Stopień wygładzenia nie jest obojętny dla korekcji. Charakterystyka
wygładzona do 1/3 oktawy dobrze pokazuje ogólny balans tonalny, lecz do
analizy szczegółowej pasma 1/3 oktawy nie są optymalne [@toole2018]. W
zakresie modalnym dopiero pomiar o wysokiej rozdzielczości (np. 1/20 oktawy)
ujawnia rzeczywisty kształt rezonansu, a dopasowanie dobroci filtru
parametrycznego do dobroci modu skraca jego wybrzmiewanie; nadmierne
wygładzenie ukrywa rezonans, a korektor graficzny o stałych pasmach nie jest
w stanie go skutecznie stłumić [@toole2026]. Stąd w projekcie przejście od
10-pasmowego korektora graficznego do solvera parametrycznego (rozdział 6).

## Filtry cyfrowe IIR: sekcja dwukwadratowa

### Równanie różnicowe

Podstawowym elementem korektora jest filtr IIR drugiego rzędu, nazywany
**sekcją dwukwadratową** (*biquad*), opisany równaniem różnicowym

$$
y[n] = b_0 x[n] + b_1 x[n-1] + b_2 x[n-2] - a_1 y[n-1] - a_2 y[n-2]
$$

i funkcją przejścia

$$
H(z) = \frac{b_0 + b_1 z^{-1} + b_2 z^{-2}}{1 + a_1 z^{-1} + a_2 z^{-2}}.
$$

Każda sekcja wymaga pięciu mnożeń i czterech dodawań na próbkę oraz czterech
zmiennych stanu na kanał. Kaskada 128 sekcji (górna granica w projekcie) przy
48 000 próbek na sekundę w dwóch kanałach to $128 \cdot 5 \cdot 48\,000
\cdot 2 \approx 6{,}1\cdot 10^7$ mnożeń na sekundę - około stu razy mniej niż
bezpośredni splot z filtrem FIR o 65 536 współczynnikach (podrozdział 2.5.2),
a typowa korekcja z 10-15 filtrami potrzebuje jeszcze dziesięciokrotnie
mniej.

### Filtr szczytowy i półki

Współczynniki projektuje się z parametrów zrozumiałych dla użytkownika:
częstotliwości środkowej $f_c$, dobroci $Q$ i wzmocnienia $G$ w decybelach.
Standardem w dziedzinie są wzory R. Bristow-Johnsona [@rbj], których używa
także Equalizer APO. Dla filtru szczytowego (PK) przy częstotliwości
próbkowania $f_s$:

$$
\omega_0 = \frac{2\pi f_c}{f_s},\qquad \alpha = \frac{\sin\omega_0}{2Q},\qquad A = 10^{G/40},
$$

$$
b_0 = 1 + \alpha A,\quad b_1 = -2\cos\omega_0,\quad b_2 = 1 - \alpha A,\quad
a_0 = 1 + \frac{\alpha}{A},\quad a_1 = -2\cos\omega_0,\quad a_2 = 1 - \frac{\alpha}{A},
$$

a wszystkie współczynniki dzieli się przez $a_0$. Przy $G = 0$ dB jest $A = 1$,
więc licznik i mianownik są identyczne i filtr jest dokładnie przepustem -
własność, na której opierają się testy (rozdział 7). Analogiczne wzory
opisują półki (LSC, HSC), filtry dolno- i górnoprzepustowe (LP, HP),
pasmowoprzepustowy (BP), zaporowy (*notch*, NO) i wszechprzepustowy (AP).
Rysunek 2.1 przedstawia charakterystyki wybranych typów, policzone kodem
projektu: funkcją `filters.biquad_response_db` z modułu
`CurveGen/curvegen/filters.py`, wywołaną przez skrypt
`thesis/figures/make_figures.py` (funkcja `fig_biquads`). Te same wzory
realizuje silnik C++ (`DSP/FilterBank.cpp`).

![Rys. 2.1. Charakterystyki amplitudowe sekcji dwukwadratowych: filtr szczytowy przy różnych dobrociach (z lewej), półki oraz filtry LP / HP (z prawej); fs = 48 kHz](figures/out/rys_biquady.png){width=100%}

Dobroć określa szerokość pasma: przy $Q = 1{,}414$ filtr ma szerokość
ok. jednej oktawy, przy $Q = 4{,}318$ - jednej trzeciej oktawy (te wartości
odpowiadają korektorom graficznym 10- i 31-pasmowym, których częstotliwości
środkowe (31,5; 63; 125 Hz itd.) wymienia [@everest2009], s. 14; zależność dobroci od szerokości
pasma w oktawach podaje [@rbj]). Wąskie mody pomieszczenia wymagają dobroci rzędu 5-10.

### Precyzja numeryczna

Przy niskiej częstotliwości granicznej i wysokiej częstotliwości próbkowania
bieguny filtru leżą bardzo blisko okręgu jednostkowego, a $\cos\omega_0$
różni się od jedności dopiero na dalekich miejscach po przecinku. Pojedyncza
precyzja (float) okazuje się wtedy niewystarczająca: w projekcie zmierzono, że
filtr górnoprzepustowy 20 Hz ze współczynnikami float odbiega od wzorca o
0,15 dB przy częstotliwości próbkowania 96 kHz i o 0,7 dB przy 192 kHz. Dlatego współczynniki i stan
filtrów liczone są w podwójnej precyzji (double).

### Faza minimalna

Filtr ze wzmocnieniem (PK, LSC, HSC) ma zera i bieguny wewnątrz okręgu
jednostkowego, jest więc **minimalnofazowy**; minimalnofazowa jest też każda
ich kaskada. Dla układu minimalnofazowego faza jest jednoznacznie wyznaczona
przez moduł (przez transformatę Hilberta logarytmu modułu [@oppenheim1975]).
Wynika z tego wniosek ważny dla projektu: kaskada nawet kilkudziesięciu
biquadów ma dokładnie tę samą fazę co minimalnofazowy filtr FIR o tej samej
charakterystyce amplitudowej, a więc „zbyt wiele biquadów” nie jest samo w
sobie źródłem błędu fazy. Projekt weryfikuje to testem
(`test_a_long_biquad_chain_has_exactly_the_minimum_phase_of_its_curve` w
`CurveGen/tests/test_filters.py`): łańcuch pięćdziesięciu losowych filtrów
PK, LSC i HSC o wzmocnieniach do ±12 dB jest porównywany z odpowiedzią
minimalnofazową wyznaczoną z samego modułu tego łańcucha. Fazy różnią się o
mniej niż $10^{-6}$ stopnia w paśmie 20 Hz-20 kHz, czyli tylko o błąd
zaokrągleń. Wniosek jest praktyczny: zastąpienie filtrów IIR minimalnofazowym
filtrem FIR o tej samej charakterystyce amplitudowej nie zmieniłoby fazy ani
odpowiedzi impulsowej toru. Przewaga filtru FIR leży gdzie indziej -
w rozdzielczości w zakresie basu, w możliwości odwzorowania dowolnej krzywej
oraz w możliwości projektowania filtrów o fazie liniowej lub mieszanej
(podrozdział 2.5.1).

## Filtry FIR i szybki splot

### Filtr FIR

Filtr o skończonej odpowiedzi impulsowej realizuje bezpośrednio splot z
$M$-elementowym wektorem współczynników. Może mieć dowolną charakterystykę
amplitudową (np. odwrotność zmierzonej odpowiedzi), a jego rozdzielczość
częstotliwościowa jest w przybliżeniu odwrotnością długości: 16 384
współczynniki przy 48 kHz to ok. 341 ms, czyli rozdzielczość ok. 2,9 Hz,
a 65 536 współczynników - ok. 0,73 Hz. To właśnie potrzebne jest do korekcji
wąskich modów basowych. Filtr FIR projektuje się w projekcie jako
**minimalnofazowy** metodą cepstrum rzeczywistego [@oppenheim1975], dzięki
czemu nie wprowadza on opóźnienia równego połowie swojej długości, jakie
miałby filtr liniowofazowy (dla 65 536 współczynników byłoby to 0,68 s).

Długość filtru jest stała (domyślnie 16 384 współczynniki), a jedynym oknem
jest łagodne wygaszenie typu podniesiony cosinus na ostatniej 1/16 długości,
które zapobiega skokowi na końcu odpowiedzi. Stała długość daje
rozdzielczość stałą na skali liniowej (ok. 2,9 Hz), więc względnie
najdokładniejszą w zakresie wysokich częstotliwości.

Ta duża dokładność może sopranom zaszkodzić, choć nie bezpośrednio.
Odpowiedź impulsowa zmierzona w długim oknie czasowym zawiera w górze pasma
wiele odbić, które w charakterystyce tworzą gęste, wąskie podbicia i dołki
(filtrację grzebieniową) zależne od położenia mikrofonu (podrozdział 2.2.2).
Filtr o rozdzielczości kilku herców potrafi je wiernie odwzorować, więc jeśli
krzywa korekcji zawiera ich odwrotność, filtr wprowadzi w górze pasma wiele
wąskich podbić i wycięć: poprawi charakterystykę w punkcie pomiaru, a
pogorszy ją w każdym innym. Ponadto wąski szczegół charakterystyki o
szerokości $\Delta f$ odpowiada w czasie wybrzmiewaniu trwającemu rzędu
$1/\Delta f$ (por. zależność $\Delta f \approx 2{,}2/T_{60}$ dla modów,
podrozdział 2.2.1), więc takie podbicia dzwonią. Szkodzi zatem nie sama
długość filtru, lecz szczegółowość krzywej, którą ma odwzorować. Dlatego
w projekcie rozdzielczość zależną od częstotliwości uzyskuje się na etapie
wyznaczania krzywej: jest ona liczona z charakterystyki wygładzonej
ułamkowooktawowo (domyślnie 1/12 oktawy w trybach hybrydowym i FIR oraz
1/24 oktawy w trybie odwrotnym, opcjonalnie wygładzaniem zmiennym,
podrozdział 2.3). Pasmo o stałej
szerokości względnej jest w górze pasma szerokie w hercach (1/24 oktawy przy
10 kHz to ok. 290 Hz), więc gęsta filtracja grzebieniowa zostaje uśredniona,
a w basie wąskie (ok. 3 Hz przy 100 Hz), więc mody pozostają widoczne.
Dodatkowo tryb FIR pomija wąskie, głębokie dołki, a wszystkie tryby
ograniczają podbicia (rozdział 6). Tryb odwrotny wypełnia każdy dołek
odpowiedzi wygładzonej do 1/24 oktawy, a po wyłączeniu wygładzania odwraca
surową odpowiedź; ten ostatni wariant służy do pokazania, dlaczego
pozostałe tryby wymagają wygładzenia.

Łączenie filtrów obu rodzajów jest dostępne jako tryb hybrydowy solvera
(rozdział 6): szerokie kształty realizują co najwyżej cztery filtry IIR o
dobroci do 1,4, a szczegóły - filtr FIR. Rozważyć można też kilka filtrów FIR
o różnych długościach dla różnych zakresów częstotliwości (długi dla basu,
krótkie dla wyższych pasm) albo jeden filtr projektowany z rozdzielczością
zależną od częstotliwości. Takie rozwiązanie ogranicza szczegółowość korekcji
w górze pasma po stronie samego filtru: krótki filtr z natury nie odwzoruje
wąskich szczegółów i nie wprowadzi długiego wybrzmiewania, nawet gdy krzywa
je zawiera, a długi filtr zachowuje rozdzielczość w basie. Projekt tego nie
stosuje z trzech powodów. Po pierwsze, ten sam efekt daje opisane wyżej
wygładzanie krzywej przed projektem filtru. Po drugie, podział na pasma
wymagałby rozdzielenia sygnału zwrotnicą i ponownego zsumowania pasm, co jest
dodatkowym źródłem błędów amplitudy i fazy w okolicy częstotliwości podziału.
Po trzecie, dzięki splotowi partycjonowanemu jeden długi filtr jest tani
(rozdział 6), więc podział nie przyniósłby istotnej oszczędności obliczeń.
Nie zostało to jednak sprawdzone pomiarem i pozostaje możliwym kierunkiem
rozwoju.

### Splot blokowy i partycjonowany

Splot bezpośredni kosztuje $M$ mnożeń na próbkę - dla $M = 65\,536$ i
48 000 próbek na sekundę w dwóch kanałach jest to ponad $6\cdot 10^9$ mnożeń
na sekundę. Szybki splot wykorzystuje FFT: sygnał dzieli się na bloki po $B$
próbek, transformuje, mnoży przez widmo filtru i transformuje odwrotnie, a
nakładające się „ogony” bloków sumuje (metoda *overlap-add*) lub odrzuca
(*overlap-save*) [@oppenheim1975]. Przy jednym bloku FFT o rozmiarze
co najmniej $B + M - 1$ koszt obliczeń na próbkę rośnie jednak z długością
filtru jak $O(M \log M)$ przy stałym bloku audio $B$; obniża go dopiero
wydłużenie bloku, a więc większe opóźnienie ([@wefers2015], rozdz. 4,
s. 76-80 i 103; [@battenberg2011]). Rozwiązaniem jest **splot
partycjonowany**, w którym filtr dzieli się na krótsze fragmenty, a opóźnienie
spada z długości filtru do długości fragmentu [@battenberg2011]. W wariancie jednorodnym,
użytym w projekcie, filtr dzieli się na $P = \lceil M/B \rceil$ fragmentów po
$B$ współczynników; widma ostatnich $P$ bloków wejścia przechowuje się w linii
opóźniającej w dziedzinie częstotliwości i na każdy blok wykonuje się jedną FFT
w przód, $P$ mnożeń zespolonych z akumulacją oraz jedną FFT odwrotną
(linia opóźniająca w dziedzinie częstotliwości, FDL; [@wefers2015], p. 5.2,
s. 108-111; [@battenberg2011]). Koszt na próbkę jest wtedy proporcjonalny do
długości filtru, $O(M)$, ze stałą znacznie mniejszą niż przy splocie
bezpośrednim; dotyczy to zarówno wariantu *overlap-save*, jak i *overlap-add*
([@wefers2015], s. 113). W implementacji projektu opóźnienie wynosi $B - 1$
próbek niezależnie od długości filtru.

## Metody pomiaru odpowiedzi impulsowej

Wszystkie trzy metody zaimplementowane w projekcie polegają na odtworzeniu
znanego sygnału pobudzenia, nagraniu odpowiedzi toru i wyznaczeniu z obu
sygnałów odpowiedzi impulsowej. Różnią się odpornością na szum,
nieliniowość i przesunięcie częstotliwości zegarów; przegląd metod i ich porównanie podają
[@muller2008] oraz, dla pomiarów w warunkach wysokiego tła, [@tomczyk2010],
który pokazuje też, że MLS i sweep dają w praktyce zbliżone wyniki. Rysunek
2.2 pokazuje przebiegi czasowe trzech sygnałów.

![Rys. 2.2. Sygnały pobudzenia stosowane w projekcie: sweep wykładniczy, ciąg MLS i szum różowy](figures/out/rys_pobudzenia.png){width=95%}

### Sweep wykładniczy (metoda Fariny)

Sygnałem jest sinusoida o częstotliwości rosnącej wykładniczo od $f_1$ do
$f_2$ w czasie $T$:

$$
x(t) = \sin\!\left[\frac{2\pi f_1 T}{\ln(f_2/f_1)}\left(e^{\frac{t}{T}\ln(f_2/f_1)} - 1\right)\right].
$$

Metodę spopularyzował Farina [@farina2000]. Odpowiedź impulsową otrzymuje się
przez splot nagrania z filtrem odwrotnym - odwróconym w czasie sweepem. Widmo
sweepu wykładniczego jest różowe (opada o 3 dB na oktawę), więc amplituda
filtru odwrotnego jest modulowana tak, by jego widmo o tyle samo rosło
[@farina2007; @muller2008]. Zaletą metody jest to, że produkty
zniekształceń nieliniowych pojawiają się w wyniku *przed* właściwą
odpowiedzią impulsową i można je odciąć oknem czasowym [@farina2007]. Dzięki
temu sweep można odtwarzać o 15-20 dB głośniej niż szum pseudolosowy przy tym
samym poziomie zniekształceń, co czyni go metodą odpowiednią dla głośnych
pomieszczeń [@muller2008].

### Ciąg o maksymalnej długości (MLS)

MLS to binarny ciąg pseudolosowy $\pm 1$ o długości $L = 2^m - 1$,
generowany rejestrem przesuwnym ze sprzężeniem zwrotnym. Jego kołowa funkcja
autokorelacji jest niemal idealną deltą, więc odpowiedź impulsową otrzymuje się
przez kołową korelację wzajemną nagrania (uśrednionego po okresach) z ciągiem,
dla której istnieje wydajny algorytm w dziedzinie czasu [@muller2008], np. z
użyciem szybkiej transformaty Hadamarda [@tomczyk2010].
Zaletą jest
współczynnik szczytu równy 1 (największa energia przy danym poziomie
szczytowym), wadą - rozmycie zniekształceń i skutków przesunięcia zegarów przetworników po
całej odpowiedzi zamiast ich oddzielenia. Pomiar wymaga dwóch warunków
[@muller2008]: okres ciągu musi być dłuższy od czasu zaniku odpowiedzi
pomieszczenia (inaczej ogon odpowiedzi nakłada się kołowo na jej początek), a
pierwszy okres trzeba odrzucić, bo układ nie jest jeszcze w stanie ustalonym.
Projekt spełnia oba: domyślny rząd $m = 16$ daje okres 65 535 próbek, czyli
1,49 s przy 44,1 kHz, wobec czasu pogłosu pokoju mieszkalnego rzędu 0,3-0,5 s,
a funkcja `excitation.mls_ir` odrzuca pierwszy okres i uśrednia pozostałe;
każde podwojenie liczby uśrednionych okresów poprawia stosunek sygnału do szumu o
3 dB. Wada związana ze zniekształceniami ma tu małe znaczenie, ponieważ
pomiary odbywają się na niskim poziomie (od -30 dBFS), a w komorze
bezechowej trzy metody zgodziły się w granicach 0,2 dB od 50 Hz do 20 kHz
(rozdział 7).

Wada związana z przesunięciem częstotliwości zegarów ma natomiast znaczenie
w każdym pomiarze, w którym sygnał odtwarza jedno urządzenie, a nagrywa
drugie, np. zewnętrzny przetwornik cyfrowo-analogowy i mikrofon laptopa. Oba
pracują z niezależnych zegarów, więc nagranie jest odtworzonym sygnałem
rozciągniętym lub ściśniętym w czasie o stosunek ich częstotliwości. Różnicę
tę podaje się w ppm (*parts per million*, częściach na milion): przesunięcie
-70 ppm oznacza, że na każdy milion próbek odtworzonych mikrofon nagrywa o 70
próbek mniej. Korelacja kołowa zakłada, że każdy nagrany okres ma dokładnie
$L$ próbek. Przy przesunięciu -70 ppm, zmierzonym w projekcie między
przetwornikiem USB a mikrofonem laptopa, okres 65 535 próbek wraca krótszy o
ok. 4,6 próbki, a odpowiedź impulsowa zostaje rozmyta na tylu próbkach, co
działa jak filtr dolnoprzepustowy: w tym pomiarze MLS dawał od 4 do 16 kHz
poziom o 16-23 dB niższy niż sweep. Estymator $H_1$ (następny punkt) traci w
ten sam sposób: dzieli sygnał na odcinki i porównuje odcinek nagrania z
odcinkiem sygnału odtworzonego o tym samym położeniu, a przy przesunięciu
zegarów odcinki te coraz bardziej się rozjeżdżają. Sweep jedynie przesuwa się
w częstotliwości o tę samą względną wartość, co jest pomijalne. Projekt
mierzy więc przesunięcie z samego nagrania i usuwa je przed analizą MLS i
szumu (funkcje `excitation.timing` i `excitation.undrift`) w trzech krokach,
opisanych niżej: wyszukanie fragmentów sygnału w nagraniu, dopasowanie prostej
do ich opóźnień i przepróbkowanie nagrania.

**Wyszukanie fragmentów.** Z sygnału odtworzonego bierze się 32 okna po 8192
próbki i każde wyszukuje w nagraniu korelacją wzajemną. Korelację liczy się w
dziedzinie częstotliwości: iloczyn widm $C_k = X_{1,k}^{*} X_{2,k}$ po
odwrotnej transformacie Fouriera daje korelację wzajemną, której maksimum
wskazuje opóźnienie. W wariancie z ważeniem PHAT (*phase transform*) każdy
prążek iloczynu dzieli się przez jego moduł:

$$
C'_k = \frac{X_{1,k}^{*} X_{2,k}}{\left|X_{1,k}^{*} X_{2,k}\right|}.
$$

Dla sygnału opóźnionego o $\tau$ próbek zostaje wtedy sam czynnik fazowy
$e^{\,i 2\pi k \tau / N}$, a jego odwrotna transformata jest pojedynczym
impulsem w miejscu $\tau$ [@itsp2022]. Zwykła korelacja wzajemna ma w tym
miejscu maksimum o szerokości zależnej od widma sygnału (dla szumu różowego,
z przewagą niskich częstotliwości, jest ono szerokie), a każdy prążek waży w
niej proporcjonalnie do swojej mocy; po ważeniu PHAT wszystkie prążki ważą
jednakowo, więc maksimum jest wąskie niezależnie od barwy sygnału i
charakterystyki toru. Pierwsze okno szuka się tylko w obrębie jednego okresu
MLS, bo krótsze od okresu okno pasuje do każdego z nich.

**Dopasowanie prostej.** Opóźnienie $d_i$ okna $i$, położonego w chwili
$t_i$ sygnału odtworzonego, jest przy stałym stosunku zegarów liniową
funkcją $t_i$, a nachylenie tej prostej jest szukanym przesunięciem.
Dopasowanie metodą najmniejszych kwadratów jest tu zawodne, ponieważ jedno
błędnie wyszukane okno - np. gdy wczesne odbicie bliskie siłą dźwiękowi
bezpośredniemu przerzuca maksimum korelacji na inną drogę - przesuwa całą
prostą. Projekt stosuje więc najpierw estymator Theila (w literaturze zwany
estymatorem Theila-Sena). Theil rozpatruje dla każdej pary punktów
$(t_i, d_i)$, $(t_j, d_j)$, $i < j$, nachylenie

$$
\Delta(ij) = \frac{d_j - d_i}{t_j - t_i},
$$

i pokazuje, że gdy odchylenia punktów od prostej mają jednakowy ciągły
rozkład, każda z tych $\binom{n}{2}$ wielkości ma medianę równą prawdziwemu
nachyleniu; za oszacowanie nachylenia przyjmuje więc medianę z próby
wszystkich $\Delta(ij)$ ([@theil1950], cz. I p. 1.3 s. 389-390, cz. III
p. 6.1 s. 1412). Mediana nie zależy od wartości skrajnych: nawet kilka
błędnych okien zmienia ją tylko o jedną-dwie pozycje w uporządkowanym ciągu
nachyleń. Następnie maksimum korelacji każdego okna wyszukuje się ponownie,
tylko w odległości do 6 próbek od tej prostej, i do tak poprawionych opóźnień
dopasowuje się prostą metodą najmniejszych kwadratów, dokładniejszą, gdy
błędnych punktów już nie ma. Okno odległe od prostej o więcej niż 64 próbki
oznacza zgubiony lub powtórzony bufor, a nie przesunięcie zegarów; takiego
nagrania nie da się skorygować, więc pomiar jest powtarzany.

**Przepróbkowanie.** Nagranie jest przeliczane z powrotem do zegara
odtwarzania dokładnie w zmierzonym stosunku, czyli trzeba znać jego wartości
w chwilach leżących między próbkami. Sygnał o ograniczonym paśmie,
próbkowany zgodnie z twierdzeniem o próbkowaniu, wyznaczają jego próbki w
każdej chwili $t$ - wzorem interpolacyjnym ([@oppenheim1975], wzór (1.32),
s. 29):

$$
x(t) = \sum_{n} x[n]\,\frac{\sin\left[\pi (t - nT)/T\right]}{\pi (t - nT)/T},
$$

czyli sumą przesuniętych funkcji $\sin(x)/x$ (*sinc*) ważonych próbkami. Suma
ta jest nieskończona, a funkcja sinc maleje wolno, więc w praktyce bierze się
skończoną liczbę wyrazów wokół $t$ (w projekcie 128) i mnoży je przez okno
czasowe, które łagodnie sprowadza je do zera; samo obcięcie dałoby oscylacje
charakterystyki (zjawisko Gibbsa). Jest to ta sama metoda okien, którą
projektuje się filtry FIR z idealnej odpowiedzi dolnoprzepustowej. Okno
Kaisera ma parametr pozwalający wybrać kompromis między szerokością pasma
przejściowego a tłumieniem listków bocznych i jest bliskie optymalnemu - przy
danym poziomie listków bocznych skupia najwięcej energii w listku głównym
([@oppenheim1975], p. 5.5, s. 242-244). Po korekcji MLS zgodził się ze
sweepem w granicach 0,35 dB powyżej 100 Hz (rozdział 7).

### Dwukanałowy szum i estymator H1

Trzecia metoda wykorzystuje szum (biały lub różowy) i porównuje nagranie z
dokładnie znanym sygnałem odtworzonym. Charakterystykę wyznacza estymator
$H_1$, właściwy, gdy szum występuje głównie na wyjściu toru [@muller2008]:

$$
H_1(f) = \frac{G_{xy}(f)}{G_{xx}(f)},\qquad
\gamma^2(f) = \frac{|G_{xy}(f)|^2}{G_{xx}(f)\,G_{yy}(f)},
$$

gdzie $G_{xx}$, $G_{yy}$ są widmowymi gęstościami mocy wejścia i wyjścia, a
$G_{xy}$ - wzajemną gęstością widmową. Wszystkie trzy estymuje się metodą
Welcha ([@oppenheim1975], p. 11.4.3, s. 553-554): sygnał dzieli się na
odcinki o jednakowej długości (mogące na siebie zachodzić), każdy odcinek mnoży
się przez okno czasowe i oblicza jego widmo (zmodyfikowany periodogram), a
widma wszystkich odcinków uśrednia się. Pojedynczy periodogram ma wariancję,
która nie maleje z długością sygnału; uśrednienie wielu odcinków ją zmniejsza
kosztem rozdzielczości częstotliwościowej, wyznaczonej długością odcinka.
Barwa szumu znosi się w ilorazie, a funkcja koherencji
$\gamma^2(f) \in [0, 1]$ mówi, jaką część mocy nagrania w danym paśmie
wyjaśnia sygnał odtworzony - jest więc wbudowaną miarą jakości pomiaru.
Wynika z niej wprost stosunek sygnału do szumu w danym paśmie,
$\gamma^2/(1-\gamma^2)$ [@muller2008].

### Stosunek sygnału do szumu tła

Niezależnie od metody pomiar jest wiarygodny tylko tam, gdzie sygnał jest
wyraźnie głośniejszy od tła pomieszczenia. Projekt nagrywa przed każdym
pomiarem 2 s ciszy i wyznacza widmo tła; zakres częstotliwości, w którym
pomiar nie jest co najmniej 10 dB ponad tłem, jest wyłączany z korekcji.

## Krzywa docelowa

Płaska charakterystyka w miejscu odsłuchu nie jest tym, co słuchacze oceniają
najwyżej. Badania słuchaczy wskazują na preferencję łagodnego nachylenia:
podbicia basu i spadku w górze pasma [@toole2018; @toole2026]. Ma to
uzasadnienie fizyczne: głośnik o płaskiej charakterystyce na osi wypromieniowuje
w górze pasma mniej energii w bok (rośnie jego kierunkowość), więc w
pomieszczeniu, gdzie mikrofon zbiera także odbicia, daje charakterystykę
opadającą ku wysokim częstotliwościom [@toole2018]. Płaska krzywa docelowa w
pomieszczeniu oznacza więc za mało basu i za dużo sopranów. Tymczasem
zalecenia dotyczące pomieszczeń odsłuchowych, ITU-R BS.1116-3 [@itu1116] i
EBU Tech 3276 [@ebu3276], wyznaczają dla charakterystyki zmierzonej szumem
różowym w miejscu odsłuchu (tzw. operacyjnej charakterystyki pomieszczenia)
pole tolerancji wokół stałego poziomu $L_m$, czyli w praktyce płaską krzywą
docelową. Według Toole'a charakterystyka, którą dobry głośnik daje w
pomieszczeniu, odbiega od takiej krzywej o ok. 0,4 dB na oktawę, podczas gdy
próg słyszalności nachylenia wynosi ok. 0,1-0,2 dB na oktawę [@toole2018].
Preferencję
większej ilości basu tłumaczą też krzywe jednakowej głośności
[@garrett2020]: przy niższym poziomie słuch traci czułość na niskie
częstotliwości szybciej niż na średnie, a w domu słucha się zwykle ciszej,
niż nagranie było miksowane [@toole2018]. Projekt
umożliwia więc korekcję do charakterystyki płaskiej, częściowo nachylonej w
stronę krzywej preferencji Harman [@toole2026] albo do dowolnej krzywej docelowej
użytkownika (*house curve*) wczytanej z pliku tekstowego. Ponieważ mikrofon
nie jest skalibrowany co do poziomu bezwzględnego, wszystkie charakterystyki
odnosi się do poziomu przy 1 kHz.

Krzywa Harman jest w projekcie zapisana jedenastoma punktami w odstępach
oktawowych, od 20 Hz do 20 kHz, a między nimi interpolowana liniowo
względem logarytmu częstotliwości (funkcja `flatten.harman_target_db`), tak
jak krzywa docelowa użytkownika i warstwa krzywej (polecenie `GraphicEQ`
programu Equalizer APO); poza skrajnymi punktami wartość jest stała. Na osi
logarytmicznej odcinki między punktami są więc prostymi (rysunek 2.3).
Liczba punktów jest wyborem projektowym: krzywa jest gładka, więc punkty co
oktawę wystarczają, a publikacje nie podają jej w postaci tabeli. Domyślnie
(opcja `--harman`) korekcja dąży do krzywej pośredniej między płaską a krzywą
Harman (`harman_blend = 0,5`). W zakresie 40 Hz-10 kHz punkty odpowiadają, z
dokładnością odczytu z wykresu (ok. 1 dB), krzywej wybranej przez
wytrenowanych słuchaczy w badaniu Olive'a i in. z 2013 roku, opisanym przez
współautorów tego badania w [@toole2026] (p. 12.3.6, rys. 12.17) i przedstawionej
przez Toole'a (rys. 12.7 w [@toole2018]): ok. +4 dB w basie i spadek o 4-5 dB
przy 10 kHz względem 1 kHz. Na krańcach pasma wartości w projekcie odbiegają
od tego wykresu: poniżej ok. 25 Hz krzywa na wykresie gwałtownie opada, a
przy 20 kHz kończy się ok. 1,5 dB wyżej niż przyjęte w projekcie -9 dB.

![Rys. 2.3. Krzywa docelowa Harman w projekcie: 11 zapisanych punktów, krzywa interpolowana i krzywa pośrednia (harman_blend = 0,5)](figures/out/rys_harman.png){width=95%}
