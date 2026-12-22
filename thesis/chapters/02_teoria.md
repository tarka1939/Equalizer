# PODSTAWY TEORETYCZNE

Rozdział przedstawia zjawiska akustyczne i metody przetwarzania sygnałów, od
których zależy korekcja charakterystyki amplitudowej toru odsłuchowego:
właściwości toru jako układu liniowego (podrozdział 2.1), akustykę
pomieszczenia (2.2), wygładzanie charakterystyk (2.3), filtry cyfrowe IIR i FIR
wraz z metodami ich realizacji (2.4-2.5), metody pomiaru odpowiedzi
impulsowej (2.6) oraz pojęcie krzywej docelowej (2.7). Z przedstawionych
zależności wynikają wytyczne projektowe, zebrane w podrozdziale 2.8; na nie
powołują się wymagania (rozdział 4), a ich realizację opisano w rozdziale 6.

## Tor odsłuchowy jako układ liniowy

Tor od próbki cyfrowej do ciśnienia akustycznego w miejscu odsłuchu tworzą:
przetwornik cyfrowo-analogowy, wzmacniacz, zestaw głośnikowy, pomieszczenie
oraz - przy pomiarze - mikrofon i przetwornik analogowo-cyfrowy. Przy
umiarkowanych poziomach sygnału tor ten można z dobrym przybliżeniem
traktować jako układ liniowy i niezmienny w czasie. Taki układ jest w pełni
opisany przez odpowiedź impulsową $h[n]$, czyli odpowiedź na pojedynczy impuls
jednostkowy, a sygnał wyjściowy $y[n]$ jest splotem sygnału wejściowego $x[n]$
z tą odpowiedzią [@oppenheim1975]:

$$
y[n] = \sum_{k=0}^{\infty} h[k]\, x[n-k]. \label{eq:splot}
$$

Transformata Fouriera odpowiedzi impulsowej jest charakterystyką
częstotliwościową toru $H(f)$ (funkcją przejścia wyznaczoną na okręgu
jednostkowym). Jej moduł wyrażony w decybelach,

$$
L(f) = 20\log_{10}|H(f)|\ \text{[dB]}, \label{eq:charakterystyka}
$$

jest **charakterystyką amplitudową** - wielkością, którą korektor ma
wyrównać. Dla układów połączonych szeregowo (np. toru i filtrów korekcyjnych)
funkcje przejścia się mnożą, więc ich charakterystyki amplitudowe w
decybelach się sumują:

$$
L_{\text{po}}(f) = L_{\text{tor}}(f) + \sum_{j} L_{j}(f), \label{eq:suma}
$$

gdzie $L_{\text{tor}}$ jest charakterystyką zmierzoną, a $L_j$ -
charakterystyką $j$-tego filtru. Zależność [@eq:suma] pozwala wyznaczyć
charakterystykę toru po korekcji, zanim korekcję zastosowano, i porównać ją
później z wynikiem pomiaru.

## Akustyka pomieszczenia odsłuchowego

### Mody własne

Fala dźwiękowa w zamkniętym pomieszczeniu odbija się od przegród. Przy
częstotliwościach, dla których odległość między przegrodami jest
wielokrotnością połowy długości fali, fala odbita nakłada się na falę padającą
zgodnie w fazie i suma obu fal tworzy **falę stojącą**: rozkład ciśnienia, w
którym miejsca największej amplitudy (strzałki) i miejsca zerowe (węzły)
pozostają w ustalonych punktach pomieszczenia. Każdy taki rozkład, wraz z
jego częstotliwością, nazywa się **modem własnym** pomieszczenia
[@garrett2020]. W pomieszczeniu prostopadłościennym o sztywnych ścianach i
wymiarach $L_x, L_y, L_z$ [m] mody występują przy częstotliwościach
[@garrett2020]:

$$
f_{n_x n_y n_z} = \frac{c}{2}\sqrt{\left(\frac{n_x}{L_x}\right)^2 + \left(\frac{n_y}{L_y}\right)^2 + \left(\frac{n_z}{L_z}\right)^2}, \label{eq:mody}
$$

gdzie $c \approx 343$ m/s jest prędkością dźwięku, a $n_x, n_y, n_z$ są
nieujemnymi liczbami całkowitymi, nie wszystkimi równymi zeru. Mody, dla
których niezerowa jest jedna z tych liczb, nazywa się osiowymi (fala odbija
się między dwiema równoległymi przegrodami), dwie - stycznymi (czterema
przegrodami), trzy - ukośnymi (wszystkimi sześcioma). Na
przykład w pokoju o wymiarach 5 × 4 × 2,5 m (objętość 50 m³) pierwsze mody
osiowe leżą przy 34,3 Hz (długość), 42,9 Hz (szerokość) i 68,6 Hz
(wysokość).

Każdy mod ma skończoną szerokość pasma, wynikającą z pochłaniania energii
przez przegrody. Miarą pochłaniania jest **czas pogłosu** $T_{60}$ [s],
czyli czas, w którym po wyłączeniu źródła energia dźwięku w pomieszczeniu
maleje o 60 dB. Opisuje go wzór Sabine'a [@garrett2020]:

$$
T_{60} \approx 0{,}16\,\frac{V}{A}, \label{eq:sabine}
$$

gdzie $V$ jest objętością pomieszczenia [m³], a $A$ - jego chłonnością
akustyczną [m²], czyli sumą iloczynów powierzchni przegród i ich
współczynników pochłaniania. Szerokość pasma połówkowej mocy modu i jego
dobroć wynoszą [@garrett2020]:

$$
\Delta f_m \approx \frac{2{,}2}{T_{60}}, \qquad
Q_m = \frac{f}{\Delta f_m} \approx \frac{f\,T_{60}}{2{,}2}. \label{eq:dobroc-modu}
$$

W pokoju z przykładu, przy czasie pogłosu 0,4 s, szerokość pasma modu wynosi
ok. 5,5 Hz, a mod przy 40 Hz ma dobroć $Q_m \approx 7$.

Przy niskich częstotliwościach mody są rzadkie i dobrze rozdzielone, więc
każdy z nich wytwarza w charakterystyce amplitudowej osobne, wąskie podbicie
lub - w miejscu, w którym leży węzeł fali stojącej - dołek. Wraz z
częstotliwością liczba modów w paśmie rośnie, aż nakładają się one gęsto i
pole akustyczne nabiera charakteru statystycznego. Granicę tych dwóch zakresów
wyznacza częstotliwość przejściowa (Schroedera), wynikająca z warunku, by w
paśmie $\Delta f_m$ jednego modu mieściły się co najmniej trzy mody
[@garrett2020]:

$$
f_S \approx 2000\sqrt{\frac{T_{60}}{V}}. \label{eq:schroeder}
$$

Dla pokoju z przykładu $f_S \approx 180$ Hz. Wzór zakłada pole dyfuzyjne,
którego mały, wytłumiony pokój mieszkalny nie ma, dlatego $f_S$ należy
traktować jako orientacyjne położenie obszaru przejściowego, a nie ostrą
granicę; w typowym pokoju mieszkalnym obszar ten leży w okolicy 200-400 Hz
[@toole2018], a więc nieco wyżej, niż wynika ze wzoru. W dalszej części pracy „zakres modalny” oznacza pasmo poniżej
obszaru przejściowego.

Rysunek 2.1 ilustruje te zależności na modelu pokoju z przykładu:
charakterystyka amplitudowa jest sumą odpowiedzi wszystkich modów o
częstotliwościach z wzoru [@eq:mody] i szerokościach z wzoru
[@eq:dobroc-modu], wyznaczoną dla jednego położenia źródła (0,6; 0,5; 0,9 m)
i odbiornika (3,3; 1,7; 1,1 m). U dołu wykresu zaznaczono częstotliwości
wszystkich modów poniżej $f_S$, z indeksami $n_x n_y n_z$ dla najniższych. Udział
modu w charakterystyce zależy od tego, jak blisko strzałki lub węzła jego
fali stojącej leżą źródło i odbiornik: w modelu odpowiedź modu jest mnożona
przez wartości jego rozkładu ciśnienia, iloczynu funkcji $\cos(n_x\pi
x/L_x)\cos(n_y\pi y/L_y)\cos(n_z\pi z/L_z)$, w obu tych punktach. Dlatego nie każdy mod
daje widoczne podbicie: mod 010 (42,9 Hz) jest słaby, bo odbiornik stoi
0,3 m od jego węzła w połowie szerokości pokoju, a podbicie przy ok. 55 Hz
pochodzi od modu stycznego 110, a nie od modu osiowego. Powyżej ok. 70 Hz mody
leżą coraz gęściej, a ich odpowiedzi się nakładają, więc pojedyncze
podbicie jest sumą kilku modów. Powyżej $f_S$ charakterystyka ma gęstą,
nieregularną strukturę. Odpowiedź impulsowa modelu (z lewej) zanika
wykładniczo z szybkością wyznaczoną czasem pogłosu.

![Rys. 2.1. Model pokoju 5 × 4 × 2,5 m, $T_{60}$ = 0,4 s (suma modów): odpowiedź impulsowa (z lewej) i charakterystyka amplitudowa w jednym punkcie odsłuchu (z prawej) z zaznaczoną częstotliwością przejściową; u dołu częstotliwości modów osiowych, stycznych i ukośnych poniżej $f_S$](figures/out/rys_pomieszczenie.png){width=100%}

### Interferencja fali bezpośredniej i odbitej

Do miejsca odsłuchu dociera fala bezpośrednia i fale odbite od przegród,
opóźnione względem niej. Dla pojedynczego odbicia o współczynniku odbicia
$r$ ($0 < r < 1$) i opóźnieniu $\tau$ [s] funkcja przejścia ma postać

$$
H(f) = 1 + r\,e^{-j2\pi f \tau}, \label{eq:interferencja}
$$

a jej moduł zmienia się między $1 + r$ (fale zgodne w fazie, przy $f =
k/\tau$) a $1 - r$ (fale w przeciwfazie, przy $f = (2k+1)/(2\tau)$, $k = 0,
1, \dots$). Charakterystyka ma więc regularnie rozmieszczone dołki, w
odstępach $1/\tau$, tym głębsze, im $r$ jest bliższe jedności; zjawisko to
nazywa się filtracją grzebieniową. Opóźnienie $\tau$ zależy od położenia
głośnika i słuchacza względem przegród, więc położenie dołków zmienia się przy
przesunięciu punktu odsłuchu. Z zależności [@eq:interferencja] wynika też, że
filtr w torze sygnału nie usuwa przyczyny takiego dołka: zmienia jednakowo obie
składowe, więc nadal się one znoszą. Podbiciem o czynnik $1/(1 - r)$ można
wyrównać charakterystykę najwyżej w jednym punkcie, w pozostałych punktach
pomieszczenia podbicie zwiększa wtedy poziom ponad pożądany, a do tego zużywa
zapas wysterowania, czyli odstęp sygnału od pełnej skali [@toole2018]. Dla
$r = 0{,}9$ byłoby to podbicie aż o 20 dB.

### Odbicia i faza minimalna

Układ jest **minimalnofazowy**, gdy jego zera i bieguny leżą wewnątrz okręgu
jednostkowego; wtedy charakterystyka fazowa jest jednoznacznie wyznaczona przez
amplitudową, a odwrotność układu jest stabilna i przyczynowa
[@oppenheim1975]. Pojedynczy mod w zakresie modalnym jest w dobrym przybliżeniu
układem minimalnofazowym, więc filtr o odwrotnej charakterystyce,
umieszczony na częstotliwości modu i o podobnej dobroci, zmniejsza zarówno
podbicie charakterystyki amplitudowej, jak i wydłużone wybrzmiewanie modu
[@toole2018; @toole2026].

Odpowiedź pomieszczenia z wieloma odbiciami na ogół nie jest
minimalnofazowa. Neely i Allen badali, czy odpowiedź impulsową pomieszczenia
można odwrócić filtrem: dla odpowiedzi symulowanego pomieszczenia sprawdzali,
czy jest ona minimalnofazowa, przy różnych współczynnikach odbicia ścian i
położeniach źródła i odbiornika. Odpowiedź była minimalnofazowa tylko przy
współczynniku odbicia ścian poniżej ok. 37%, podczas gdy typowe ściany
odbijają 70-90% energii [@neely1979]. Odpowiedź niebędącą minimalnofazową
można zapisać jako iloczyn części minimalnofazowej i wszechprzepustowej
[@neely1979]:

$$
H(f) = H_{\min}(f)\, H_{\mathrm{ap}}(f), \qquad |H_{\mathrm{ap}}(f)| = 1. \label{eq:rozklad}
$$

Część minimalnofazową $H_{\min}$ wyznacza sam moduł charakterystyki i to ją
odwraca filtr korygujący charakterystykę amplitudową. Część wszechprzepustowa
$H_{\mathrm{ap}}$ nie zmienia amplitud, a jedynie fazy; tę dodatkową fazę nazywa
się **fazą nadmiarową**. Bierze się ona z opóźnień: z drogi dźwięku od głośnika do
mikrofonu (czyste opóźnienie, nieszkodliwe), z silnych odbić sumujących się z
dźwiękiem bezpośrednim oraz z filtrów zwrotnicy, które dzielą sygnał między
przetworniki głośnika. Odwrotność części wszechprzepustowej jest niestabilna albo
nieprzyczynowa [@neely1979], więc można ją przybliżyć tylko filtrem FIR
wnoszącym dodatkowe opóźnienie. Byłaby też ważna tylko w punkcie pomiaru,
ponieważ to, czy odpowiedź jest minimalnofazowa, zależało w badaniu Neely'ego i
Allena także od położenia źródła i odbiornika. Po odwróceniu samej części
minimalnofazowej pozostaje to, czego filtr nie usunął; w ich eksperymencie było
to słyszalne jako ton „jak dzwonek” w tle [@neely1979].

W zakresie powyżej obszaru przejściowego charakterystyka zmierzona jednym
mikrofonem jest sumą dźwięku bezpośredniego i wielu odbić, a jej kształt
zależy zarówno od charakterystyki głośnika, jak i od jego kierunkowości i
właściwości pochłaniających pomieszczenia. Zmienia się ona istotnie przy
przesunięciu mikrofonu o kilkanaście centymetrów, a słuchacz ocenia przede
wszystkim dźwięk bezpośredni; „wyrównanie” takiej charakterystyki w jednym
punkcie zmienia dźwięk bezpośredni i może pogorszyć brzmienie dobrego
głośnika [@toole2018; @toole2013].

### Pasmo przenoszenia głośnika

Charakterystyka amplitudowa zestawu głośnikowego opada poza jego pasmem
przenoszenia, np. poniżej kilkudziesięciu herców dla małej obudowy. Spadek
ten nie jest skutkiem pomieszczenia i nie da się go skompensować bez
wielokrotnego zwiększenia mocy doprowadzanej do głośnika: wyrównanie spadku o
30 dB wymagałoby podbicia o 30 dB, a żeby sygnał po korekcji nie przekroczył
pełnej skali cyfrowej, cały sygnał trzeba by wtedy osłabić o tyle samo.

## Wygładzanie ułamkowooktawowe

Charakterystyka wyznaczona dyskretną transformatą Fouriera z odpowiedzi
impulsowej o długości $N$ próbek ma punkty rozmieszczone równomiernie co
$f_s/N$ (np. co 2,9 Hz dla $N$ = 16 384 i $f_s$ = 48 kHz). Na osi
logarytmicznej, na której przedstawia się charakterystyki akustyczne, w
paśmie 10-20 kHz wypada wtedy ok. 3400 punktów, a w paśmie 20-40 Hz - siedem.
W górze pasma charakterystyka jest przy tym silnie poszarpana przez
interferencję fali bezpośredniej z odbiciami, która zależy od położenia
mikrofonu (podrozdział 2.2.2). Charakterystyki akustyczne analizuje się
dlatego w pasmach o stałej szerokości względnej, np. oktawowych i
tercjowych [@everest2009].

**Wygładzanie ułamkowooktawowe** zastępuje wartość charakterystyki w
punkcie $f$ średnią z pasma o szerokości $1/N_o$ oktawy, którego środkiem
(geometrycznym) jest $f$:

$$
\overline{|H(f)|^2} = \frac{1}{f_2 - f_1}\int_{f_1}^{f_2} |H(\nu)|^2\, d\nu,
\qquad f_1 = f\cdot 2^{-1/(2N_o)},\quad f_2 = f\cdot 2^{1/(2N_o)}. \label{eq:wygladzanie}
$$

Uśrednianie charakterystyki do pasm 1/3 i 1/6 oktawy opisuje
([@everest2009], s. 416-417); granice pasma wynikają z jego definicji. Dla
charakterystyki wyznaczonej transformatą Fouriera całkę zastępuje się średnią z
punktów leżących w paśmie. Szerokość pasma rośnie proporcjonalnie do $f$:
przy wygładzaniu 1/24 oktawy wynosi ok. 3 Hz przy 100 Hz i ok. 290 Hz przy
10 kHz. Wygładzanie usuwa więc gęste struktury interferencyjne w górze pasma,
a w zakresie modalnym zachowuje rezonanse.

Stopień wygładzenia nie jest obojętny dla korekcji. Charakterystyka
wygładzona do 1/3 oktawy dobrze pokazuje ogólny balans tonalny, lecz pasma 1/3
oktawy nie są optymalne do analizy szczegółowej [@toole2018]. W zakresie
modalnym dopiero pomiar o wysokiej rozdzielczości (np. 1/20 oktawy) ujawnia
rzeczywisty kształt rezonansu; nadmierne wygładzenie ukrywa rezonans, a
korektor graficzny o stałych pasmach nie jest w stanie go skutecznie stłumić
[@toole2026]. Kompromis daje **wygładzanie zmienne**, wąskie w zakresie
modalnym i szerokie w górze pasma; program REW stosuje np. 1/48 oktawy do
100 Hz, 1/3 oktawy od 10 kHz i płynne przejście pomiędzy nimi
[@rew_smoothing].

## Filtry cyfrowe IIR: sekcja dwukwadratowa

### Równanie różnicowe

Podstawowym elementem korektorów parametrycznych jest filtr o
nieskończonej odpowiedzi impulsowej (IIR) drugiego rzędu, nazywany **sekcją
dwukwadratową** (*biquad*), opisany równaniem różnicowym

$$
y[n] = b_0 x[n] + b_1 x[n-1] + b_2 x[n-2] - a_1 y[n-1] - a_2 y[n-2] \label{eq:biquad}
$$

i funkcją przejścia

$$
H(z) = \frac{b_0 + b_1 z^{-1} + b_2 z^{-2}}{1 + a_1 z^{-1} + a_2 z^{-2}}, \label{eq:biquad-h}
$$

gdzie $b_0, b_1, b_2, a_1, a_2$ są współczynnikami filtru. Sekcja wymaga pięciu
mnożeń na próbkę, niezależnie od tego, jak wąskie pasmo kształtuje; filtr
FIR o porównywalnej rozdzielczości w zakresie modalnym wymaga ich tysięcy
(podrozdział 2.5). Pojedynczy rezonans pomieszczenia można więc skorygować
jedną sekcją przy znikomym koszcie obliczeń.

### Filtr szczytowy i półki

Współczynniki projektuje się z parametrów, którymi posługuje się
użytkownik: częstotliwości środkowej $f_c$, dobroci $Q$ i wzmocnienia $G$ [dB].
Powszechnie stosowane są do tego wzory R. Bristow-Johnsona [@rbj]; korzysta z
nich m.in. Equalizer APO [@eqapo_src]. Dla filtru szczytowego (PK) przy
częstotliwości próbkowania $f_s$:

$$
\omega_0 = \frac{2\pi f_c}{f_s},\qquad \alpha = \frac{\sin\omega_0}{2Q},\qquad A_G = 10^{G/40}, \label{eq:rbj-param}
$$

$$
b_0 = 1 + \alpha A_G,\quad b_2 = 1 - \alpha A_G,\quad b_1 = a_1 = -2\cos\omega_0,\quad
a_0 = 1 + \frac{\alpha}{A_G},\quad a_2 = 1 - \frac{\alpha}{A_G}, \label{eq:rbj-pk}
$$

a wszystkie współczynniki dzieli się przez $a_0$. Przy $G = 0$ dB jest $A_G = 1$,
więc licznik i mianownik są identyczne i filtr nie zmienia sygnału.
Analogiczne wzory opisują półki dolną i górną (LSC, HSC), filtry dolno- i
górnoprzepustowe (LP, HP), pasmowoprzepustowy (BP), zaporowy (NO) i
wszechprzepustowy (AP) [@rbj]. Rysunek 2.2 przedstawia charakterystyki
wybranych typów, obliczone tymi wzorami.

![Rys. 2.2. Charakterystyki amplitudowe sekcji dwukwadratowych: filtr szczytowy przy różnych dobrociach (z lewej), półki oraz filtry LP / HP (z prawej); fs = 48 kHz](figures/out/rys_biquady.png){width=100%}

Dobroć określa szerokość pasma: przy $Q = 1{,}414$ filtr ma szerokość
ok. jednej oktawy, przy $Q = 4{,}318$ - jednej trzeciej oktawy; zależność
dobroci od szerokości pasma w oktawach podaje [@rbj]. Te szerokości mają
korektory graficzne 10- i 31-pasmowe, których częstotliwości środkowe (31,5;
63; 125 Hz itd.) wymienia ([@everest2009], s. 14). Mod pomieszczenia o
dobroci $Q_m \approx 7$ (podrozdział 2.2.1) jest więc węższy niż pasmo
tercjowe i do jego korekcji potrzebny jest filtr o porównywalnej dobroci.

### Filtr Butterwortha

Filtry dolno-, górno- i pasmowoprzepustowe o stromszych zboczach projektuje
się często jako **filtry Butterwortha**. Są to filtry o charakterystyce
amplitudowej maksymalnie płaskiej w paśmie przepustowym: nie ma ona zafalowań,
a poza pasmem opada monotonicznie. Kwadrat charakterystyki analogowego filtru
dolnoprzepustowego rzędu $N$ o częstotliwości granicznej $f_c$ wynosi
([@oppenheim1975], p. 5.2.1, s. 211-212)

$$
|H(f)|^2 = \frac{1}{1 + (f/f_c)^{2N}}. \label{eq:butterworth}
$$

Przy $f = f_c$ tłumienie wynosi 3 dB niezależnie od rzędu, a powyżej
$f_c$ zbocze dąży do $6N$ dB na oktawę. Rząd $N$ określa więc stromość zbocza:
im jest wyższy, tym bliżej filtrowi do idealnego, który przepuszcza całe pasmo
i niczego poza nim. Filtr rzędu $N = 2$ to pojedyncza sekcja dwukwadratowa LP o
dobroci $Q = 1/\sqrt{2} \approx 0{,}707$, a filtry wyższych rzędów parzystych są
kaskadą takich sekcji o różnych dobrociach.

### Precyzja numeryczna

Współczynniki filtru zapisane ze skończoną precyzją różnią się od
projektowanych, a ich błąd przesuwa bieguny i zera filtru. Wrażliwość
biegunów na błąd współczynników jest tym większa, im bliżej siebie bieguny
leżą; dotyczy to w szczególności filtrów o wąskim paśmie lub niskiej
częstotliwości granicznej, których bieguny skupiają się w pobliżu punktu
$z = 1$ ([@oppenheim1975], p. 4.6.1, s. 166-168). W sekcji dwukwadratowej
bieguny zbliżają się do $z = 1$, gdy $\omega_0$ maleje, czyli gdy maleje
stosunek $f_c/f_s$. Dla filtru 20 Hz przy $f_s$ = 192 kHz jest $\omega_0
\approx 6{,}5\cdot10^{-4}$, więc współczynnik $a_1 = -2\cos\omega_0$ różni się od
-2 o ok. $4{,}3\cdot10^{-7}$. Liczby zmiennoprzecinkowe pojedynczej precyzji (24
bity mantysy) są w tym miejscu osi rozmieszczone co $1{,}2\cdot10^{-7}$, więc na
zapis całej tej różnicy przypadają niespełna cztery kroki i informacja o
położeniu bieguna zostaje niemal utracona. Podwójna precyzja (53 bity mantysy) zapewnia w tym
przypadku zapas ok. dziewięciu cyfr dziesiętnych.

### Faza minimalna kaskady

Filtry ze wzmocnieniem (PK, LSC, HSC) mają zera i bieguny wewnątrz okręgu
jednostkowego, są więc minimalnofazowe; minimalnofazowa jest też każda ich
kaskada. Dla układu minimalnofazowego faza jest wyznaczona przez moduł
charakterystyki (przez transformatę Hilberta logarytmu modułu
[@oppenheim1975]). Wynika z tego, że kaskada nawet kilkudziesięciu sekcji
dwukwadratowych ma dokładnie tę samą fazę co minimalnofazowy filtr FIR o tej
samej charakterystyce amplitudowej: liczba sekcji nie jest sama w sobie
źródłem błędu fazy, a zastąpienie kaskady IIR takim filtrem FIR nie zmienia
fazy toru. Filtr FIR różni się od kaskady IIR czym innym: rozdzielczością
częstotliwościową wynikającą z jego długości, możliwością odwzorowania
dowolnej krzywej oraz możliwością projektowania filtrów o fazie liniowej
(podrozdział 2.5).

## Filtry FIR i szybki splot

### Filtr FIR

Filtr o skończonej odpowiedzi impulsowej (FIR) o długości $M$ realizuje
bezpośrednio splot [@eq:splot] ze skończonym ciągiem współczynników
$h[0], \dots, h[M-1]$:

$$
y[n] = \sum_{k=0}^{M-1} h[k]\, x[n-k]. \label{eq:fir}
$$

Wymaga to $M$ mnożeń na próbkę. Filtr FIR może mieć dowolną
charakterystykę amplitudową, np. odwrotność zmierzonej charakterystyki toru.
Jego charakterystykę częstotliwościową wyznacza $M$ współczynników, więc jest
ona określona w $M$ punktach rozmieszczonych co

$$
\Delta f = \frac{f_s}{M}, \label{eq:rozdzielczosc}
$$

i nie może zawierać szczegółów węższych niż rząd $\Delta f$
([@oppenheim1975], p. 5.4, s. 237). Wielkość $\Delta f$ nazywa się dalej
rozdzielczością częstotliwościową filtru. Filtr FIR o symetrycznej
odpowiedzi impulsowej ma fazę liniową, czyli opóźnia sygnał o $(M-1)/2$
próbek; filtr minimalnofazowy o tej samej charakterystyce amplitudowej, który można wyznaczyć z cepstrum rzeczywistego, czyli odwrotnej transformaty
Fouriera logarytmu modułu charakterystyki [@oppenheim1975], ma opóźnienie
znacznie mniejsze.

Filtry FIR projektuje się m.in. metodą okien ([@oppenheim1975], p. 5.5,
s. 239-244). Pożądana charakterystyka $H_d$ wyznacza odpowiedź impulsową
$h_d[n]$ o nieskończonej długości; na przykład idealny filtr dolnoprzepustowy
o częstotliwości granicznej $\omega_c$ (wzmocnienie 1 w paśmie $|\omega| \le
\omega_c$, 0 poza nim, z opóźnieniem $D$ próbek) ma odpowiedź impulsową
([@oppenheim1975], s. 244):

$$
h_d[n] = \frac{\sin\left[\omega_c (n-D)\right]}{\pi (n-D)}. \label{eq:idealny-lp}
$$

Filtr o skończonej długości otrzymuje się, mnożąc $h_d[n]$ przez okno
$w[n]$ o długości $M$. Samo obcięcie (okno prostokątne) daje wokół każdej
nieciągłości $H_d$ oscylacje charakterystyki (zjawisko Gibbsa), ponieważ w widmie
tego okna, obok głównego maksimum (listka głównego), występują maksima boczne,
z których pierwsze leży tylko ok. 13 dB niżej; okna
łagodnie wygaszane ku końcom (np. Hanninga, Hamminga, Blackmana) zmniejszają
listki boczne kosztem szerszego listka głównego, czyli szerszego pasma
przejściowego ([@oppenheim1975], s. 242). Kompromis ten można regulować
płynnie oknem Kaisera ([@oppenheim1975], s. 242-244):

$$
w[n] = \frac{I_0\!\left[\beta\sqrt{1 - \left(\dfrac{n-D}{D}\right)^2}\,\right]}{I_0(\beta)},
\qquad 0 \le n \le M-1,\quad D = \frac{M-1}{2}, \label{eq:kaiser}
$$

gdzie $I_0$ jest zmodyfikowaną funkcją Bessela pierwszego rodzaju rzędu
zerowego, a parametr $\beta$ (w zapisie źródła $\omega_a(N-1)/2$, typowo
4-9) ustala kompromis między szerokością listka głównego a poziomem listków
bocznych.

Funkcje Bessela są rozwiązaniami równania różniczkowego Bessela.
Zmodyfikowane funkcje Bessela $I_\nu(z)$ są rozwiązaniami równania
otrzymanego z niego przez zamianę $z$ na $\pm jz$ ([@dlmf], wzór 10.25.1):

$$
z^2 \frac{d^2 u}{dz^2} + z \frac{du}{dz} - \left(z^2 + \nu^2\right) u = 0, \label{eq:bessel}
$$

gdzie $u(z)$ jest szukaną funkcją, a $\nu$ - jej rzędem. Funkcję pierwszego rodzaju przedstawia
szereg potęgowy ([@dlmf], wzór 10.25.2), z którego dla rzędu $\nu = 0$
wynika

$$
I_0(x) = \sum_{k=0}^{\infty} \frac{\left(x^2/4\right)^k}{(k!)^2}
= 1 + \frac{x^2}{4} + \frac{x^4}{64} + \dots, \label{eq:bessel-i0}
$$

a także całka ([@dlmf], wzór 10.32.1)

$$
I_0(x) = \frac{1}{\pi}\int_0^{\pi} \cosh(x\cos\theta)\, d\theta. \label{eq:bessel-calka}
$$

Z obu postaci wynika, że dla rzeczywistego $x$ funkcja $I_0$ jest parzysta,
przyjmuje wartość 1 dla $x = 0$ i rośnie wraz z $|x|$ coraz szybciej (każdy
wyraz szeregu [@eq:bessel-i0] jest nieujemny). W oknie Kaisera [@eq:kaiser]
argument funkcji $I_0$ maleje od $\beta$ w środku okna do 0 na jego
krańcach, więc okno ma w środku wartość 1, a na krańcach $1/I_0(\beta)$. Dla
$\beta = 0$ jest to okno prostokątne; im większe $\beta$, tym silniej okno
wygasza krańce (dla $\beta = 9$ do ok. 0,0009), a więc tym niższe listki
boczne i szerszy listek główny. W praktyce $I_0$ oblicza się, sumując
kilkadziesiąt pierwszych wyrazów szeregu [@eq:bessel-i0], który dla
argumentów rzędu 10 szybko zbiega. Okna Kaisera są bliskie optymalnym w tym sensie, że przy danym
poziomie listków bocznych skupiają najwięcej energii w listku głównym
([@oppenheim1975], s. 244).

### Wymagana rozdzielczość filtru FIR

Z zależności [@eq:rozdzielczosc] wynika długość filtru potrzebna do korekcji
w zakresie modalnym. Mod o szerokości pasma $\Delta f_m$ (wzór
[@eq:dobroc-modu]) da się odwzorować w charakterystyce filtru, jeśli
rozdzielczość filtru jest kilkakrotnie drobniejsza od tej szerokości; w pracy
przyjęto $\Delta f \le \Delta f_m/2$. Dla pokoi mieszkalnych o czasie pogłosu
0,3-0,5 s szerokość modów wynosi 4,4-7,3 Hz, więc potrzebna rozdzielczość to
ok. 2,2-3,7 Hz, a długość filtru

$$
M \ge \frac{f_s}{\Delta f} = \frac{2\,f_s}{\Delta f_m}, \label{eq:dlugosc-fir}
$$

czyli przy $f_s$ = 48 kHz od ok. 13 000 do ok. 22 000 współczynników.
Leżąca w tym przedziale potęga dwójki, 16 384, daje rozdzielczość 2,9 Hz.
Spełnia ona przyjęte kryterium do czasu pogłosu ok. 0,375 s; przy 0,5 s
rozdzielczość jest o jedną trzecią gorsza od wymaganej, więc długość ta jest
kompromisem między dokładnością dla najwęższych modów a kosztem obliczeń. Przy tej samej
rozdzielczości długość rośnie proporcjonalnie do $f_s$: 32 768
współczynników przy 96 kHz i 65 536 przy 192 kHz.

Stała długość filtru daje stałą rozdzielczość w hercach, a więc względnie
coraz większą ku górze pasma: 2,9 Hz przy 10 kHz to ok. 1/2400 oktawy. Tak
drobnych szczegółów charakterystyka powyżej obszaru przejściowego nie
powinna jednak zawierać, bo są to struktury interferencyjne zależne od
położenia mikrofonu (podrozdział 2.2.2). Wąski szczegół charakterystyki o
szerokości $\Delta f$ odpowiada ponadto w dziedzinie czasu wybrzmiewaniu
trwającemu rzędu $1/\Delta f$ (por. wzór [@eq:dobroc-modu]), więc filtr
odwzorowujący takie struktury wprowadzałby długo wybrzmiewające rezonanse.
Szczegółowość korekcji w górze pasma trzeba więc ograniczyć na etapie
wyznaczania krzywej, którą filtr ma odwzorować - przez wygładzanie
ułamkowooktawowe (podrozdział 2.3) - a nie przez skrócenie filtru, które
odebrałoby mu rozdzielczość w zakresie modalnym.

### Splot blokowy i partycjonowany

Splot bezpośredni [@eq:fir] kosztuje $M$ mnożeń na próbkę; dla $M$ = 16 384
przy 48 000 próbek na sekundę w dwóch kanałach jest to ok. $1{,}6\cdot 10^9$
mnożeń na sekundę. Szybki splot wykorzystuje szybką transformatę Fouriera
(FFT): sygnał dzieli się na bloki po $B$ próbek, transformuje, mnoży przez
widmo filtru i transformuje odwrotnie, a nakładające się „ogony” bloków
sumuje (metoda nakładania z sumowaniem, *overlap-add*) lub odrzuca
(*overlap-save*) [@oppenheim1975]. Przy jednym bloku FFT o rozmiarze co
najmniej $B + M - 1$ koszt obliczeń na próbkę rośnie z długością filtru jak
$O(M \log M)$ przy stałym bloku $B$; obniża go dopiero wydłużenie bloku, a
więc większe opóźnienie ([@wefers2015], rozdz. 4, s. 76-80 i 103;
[@battenberg2011]).

Rozwiązaniem jest **splot partycjonowany**, w którym filtr dzieli się na
krótsze fragmenty, a opóźnienie spada z długości filtru do długości
fragmentu [@battenberg2011]. W wariancie jednorodnym filtr dzieli się na
$P = \lceil M/B \rceil$ fragmentów po $B$ współczynników; widma ostatnich
$P$ bloków wejścia przechowuje się w linii opóźniającej w dziedzinie
częstotliwości (FDL) i na każdy blok wykonuje się jedną FFT w przód, $P$
mnożeń zespolonych z akumulacją oraz jedną FFT odwrotną ([@wefers2015],
p. 5.2, s. 108-111; [@battenberg2011]). Koszt na próbkę jest wtedy przy ustalonym bloku proporcjonalny do długości filtru, $O(M)$, ze stałą znacznie mniejszą niż
przy splocie bezpośrednim, zarówno w wariancie *overlap-save*, jak i
*overlap-add* ([@wefers2015], s. 113), a opóźnienie wynosi jeden blok
niezależnie od długości filtru.

## Metody pomiaru odpowiedzi impulsowej

Odpowiedź impulsową toru wyznacza się, odtwarzając przez tor znany sygnał
pobudzenia i analizując sygnał zarejestrowany mikrofonem. Stosowane metody
można podzielić na dwie grupy [@muller2008]. W metodach korelacyjnych
pobudzeniem jest sygnał deterministyczny o płaskim widmie mocy lub widmie o
znanym kształcie - sygnał sinusoidalny o narastającej częstotliwości (*sweep*)
albo ciąg pseudolosowy MLS - a odpowiedź impulsową otrzymuje się przez
korelację wzajemną (dekonwolucję) nagrania ze znanym pobudzeniem. Energia
pobudzenia jest rozłożona w czasie, więc przy ograniczonym poziomie
szczytowym sygnału można uzyskać wysoki stosunek sygnału do szumu. W metodzie
odpowiedzi w stanie ustalonym pobudzeniem jest szum, a charakterystykę
wyznacza się z widm mocy sygnału odtworzonego i nagranego. Przegląd metod i
ich porównanie podają [@muller2008] oraz, dla pomiarów w warunkach
wysokiego tła, [@tomczyk2010], który pokazuje też, że MLS i sweep dają w
praktyce zbliżone wyniki. Rysunek 2.3 przedstawia przebiegi czasowe trzech
sygnałów pobudzenia.

![Rys. 2.3. Sygnały pobudzenia: sweep wykładniczy, ciąg MLS i szum różowy](figures/out/rys_pobudzenia.png){width=95%}

### Sweep wykładniczy (metoda Fariny)

Sygnałem jest sinusoida o częstotliwości chwilowej rosnącej wykładniczo od
$f_1$ do $f_2$ w czasie $T$:

$$
x(t) = \sin\!\left[\frac{2\pi f_1 T}{\ln(f_2/f_1)}\left(e^{\frac{t}{T}\ln(f_2/f_1)} - 1\right)\right],
\qquad f(t) = f_1\, e^{\frac{t}{T}\ln(f_2/f_1)}. \label{eq:sweep}
$$

Metodę spopularyzował Farina [@farina2000]. Odpowiedź impulsową otrzymuje się
przez splot nagrania z filtrem odwrotnym - odwróconym w czasie sweepem.
Sweep wykładniczy przebiega każdą oktawę w tym samym czasie, więc jego widmo
mocy opada o 3 dB na oktawę (widmo różowe), a amplituda filtru odwrotnego jest
modulowana tak, by jego widmo o tyle samo rosło [@farina2007; @muller2008].

Wybór sweepu wykładniczego zamiast liniowego wynika z dwóch jego
właściwości. Pierwsza dotyczy zniekształceń nieliniowych. Gdy częstotliwość
chwilowa sweepu wynosi $f(t)$, $k$-ta harmoniczna zniekształceń ma
częstotliwość $k f(t)$, którą sweep osiągnie później, w chwili $t + \Delta
t_k$. Dla sweepu wykładniczego z wzoru [@eq:sweep] wynika

$$
\Delta t_k = T\,\frac{\ln k}{\ln(f_2/f_1)}, \label{eq:harmoniczne}
$$

czyli opóźnienie niezależne od $t$. Po splocie z filtrem odwrotnym produkty
$k$-tej harmonicznej skupiają się więc w jednym miejscu osi czasu, o $\Delta
t_k$ *przed* właściwą odpowiedzią impulsową, i można je odciąć oknem
czasowym [@farina2007]. Dla sweepu liniowego, $f(t) = f_1 + (f_2 -
f_1)\,t/T$, analogiczne opóźnienie wynosi $(k-1)f(t)\,T/(f_2 - f_1)$ i
zależy od $t$, więc produkty zniekształceń rozkładają się w czasie i nie dają
się oddzielić od odpowiedzi. Dzięki tej właściwości sweep wykładniczy można
odtwarzać głośniej niż szum pseudolosowy przy tym samym poziomie
zniekształceń w wyniku [@muller2008]. Druga właściwość to widmo różowe: sweep
wykładniczy dostarcza tę samą energię do każdej oktawy, a więc więcej energii
w zakresie niskich częstotliwości niż sweep liniowy o płaskim widmie, w
którym połowa czasu przypada na górną oktawę pasma. Zwiększa to stosunek
sygnału do szumu w zakresie modalnym, w którym korekcja jest najważniejsza
(podrozdział 2.2.1).

### Ciąg o maksymalnej długości (MLS)

MLS to binarny ciąg pseudolosowy o wartościach $\pm 1$ i okresie
$N_{\mathrm{MLS}} = 2^m - 1$ próbek, generowany $m$-bitowym rejestrem przesuwnym ze sprzężeniem
zwrotnym. Jego kołowa funkcja autokorelacji jest niemal idealną deltą, więc
odpowiedź impulsową otrzymuje się przez kołową korelację wzajemną nagrania
(uśrednionego po okresach) z ciągiem, dla której istnieje wydajny algorytm
[@muller2008], np. z użyciem szybkiej transformaty Hadamarda [@tomczyk2010].
Zaletą MLS jest współczynnik szczytu równy 1 (największa energia przy danym
poziomie szczytowym), wadą - rozłożenie zniekształceń nieliniowych po całej
odpowiedzi impulsowej zamiast ich oddzielenia. Pomiar wymaga dwóch warunków
[@muller2008]: okres ciągu musi być dłuższy od czasu zaniku odpowiedzi
pomieszczenia (inaczej ogon odpowiedzi nakłada się kołowo na jej początek), a
pierwszy okres trzeba odrzucić, bo układ nie jest jeszcze w stanie ustalonym.
Uśrednienie $R$ okresów, w których szum jest nieskorelowany, zwiększa
stosunek sygnału do szumu $R$-krotnie, czyli o $10\log_{10}R$ dB (o 3 dB przy
każdym podwojeniu liczby okresów).

### Pomiar szumem i estymator H1

W metodzie odpowiedzi w stanie ustalonym pobudzeniem jest szum (biały lub
różowy), którego przebieg jest dokładnie znany, bo jest on zapisywany przy
odtwarzaniu. Charakterystykę wyznacza estymator $H_1$, właściwy, gdy szum
zakłócający występuje głównie na wyjściu toru, a funkcja koherencji
$\gamma^2$ ocenia jakość pomiaru [@muller2008]:

$$
H_1(f) = \frac{G_{xy}(f)}{G_{xx}(f)},\qquad
\gamma^2(f) = \frac{|G_{xy}(f)|^2}{G_{xx}(f)\,G_{yy}(f)}, \label{eq:h1}
$$

gdzie $x$ jest sygnałem odtworzonym, $y$ - nagranym, $G_{xx}$ i $G_{yy}$ są
ich widmowymi gęstościami mocy, a $G_{xy}$ - wzajemną gęstością widmową.
Wszystkie trzy estymuje się metodą Welcha ([@oppenheim1975], p. 11.4.3,
s. 553-554): sygnał dzieli się na odcinki o jednakowej długości (mogące na
siebie zachodzić), każdy odcinek mnoży się przez okno czasowe i oblicza jego
widmo (zmodyfikowany periodogram), a widma wszystkich odcinków uśrednia się.
Pojedynczy periodogram ma wariancję, która nie maleje z długością sygnału;
uśrednienie wielu odcinków ją zmniejsza kosztem rozdzielczości
częstotliwościowej, wyznaczonej długością odcinka. Barwa szumu znosi się w
ilorazie $H_1$, więc widmo pobudzenia nie musi być płaskie.

Funkcja koherencji przyjmuje wartości od 0 do 1 i mówi, jaka część mocy
nagrania w danym paśmie jest liniowo związana z sygnałem odtworzonym: 1
oznacza, że całe nagranie wynika z pobudzenia, 0 - że nagranie jest od
niego niezależne (szum tła, zniekształcenia). Wynika z niej wprost stosunek
sygnału do szumu w danym paśmie, $\gamma^2/(1-\gamma^2)$ [@muller2008].

### Przesunięcie częstotliwości zegarów

Gdy sygnał pobudzenia odtwarza jedno urządzenie (np. zewnętrzny przetwornik
cyfrowo-analogowy), a nagrywa drugie (np. mikrofon wbudowany w komputer),
każde z nich pracuje z własnym zegarem taktującym próbkowanie. Nominalnie
równe częstotliwości próbkowania różnią się w rzeczywistości o względną
wartość $\varepsilon$, podawaną w częściach na milion (ppm, *parts per
million*): przy $\varepsilon = -70$ ppm na każdy milion próbek odtworzonych
przypada 999 930 próbek nagranych. Nagranie jest więc sygnałem odtworzonym
ściśniętym lub rozciągniętym w czasie, a jego opóźnienie względem pobudzenia
zmienia się liniowo:

$$
d(t) = d_0 + \varepsilon\, t, \label{eq:opoznienie}
$$

gdzie $d_0$ jest opóźnieniem na początku nagrania (droga dźwięku i bufory
urządzeń), a $t$ - czasem od początku pobudzenia, oba wyrażone w próbkach.

Skutek zależy od metody pomiaru. Korelacja kołowa w metodzie MLS zakłada, że
każdy nagrany okres ma dokładnie $N_{\mathrm{MLS}}$ próbek; przy przesunięciu
$\varepsilon$ okres jest dłuższy lub krótszy o $|\varepsilon| N_{\mathrm{MLS}}$ próbek
(np. o 4,6 próbki dla $N_{\mathrm{MLS}}$ = 65 535 i $\varepsilon = -70$ ppm).
Przesunięcia kolejnych uśrednianych okresów się dodają, więc odpowiedź impulsowa
zostaje rozmyta na ok. $R\,|\varepsilon| N_{\mathrm{MLS}}$ próbkach (ok. 14 przy trzech
okresach), co działa jak filtr dolnoprzepustowy i zaniża wynik w górze pasma.
W metodzie z szumem odcinki nagrania porównywane z odcinkami pobudzenia o
tym samym położeniu coraz bardziej się względem siebie przesuwają, co obniża
koherencję i zaniża $H_1$. Sweep wykładniczy jest na przesunięcie zegarów
niewrażliwy: zmiana skali czasu o $\varepsilon$ przesuwa jego częstotliwość
chwilową o względną wartość tego samego rzędu, co dla $|\varepsilon|$ rzędu $10^{-4}$
jest pomijalne. Pomiar metodą MLS lub szumem przy dwóch urządzeniach wymaga
więc wyznaczenia $\varepsilon$ z nagrania i usunięcia jego skutków przed
analizą. Służą temu trzy kroki, opisane niżej: pomiar opóźnienia fragmentów
nagrania, dopasowanie prostej [@eq:opoznienie] i przepróbkowanie nagrania.

**Pomiar opóźnienia fragmentów.** Z sygnału pobudzenia $x$ wybiera się kilka
lub kilkadziesiąt okien rozmieszczonych w czasie i każde odnajduje w nagraniu
$y$. Opóźnienie okna wskazuje maksimum korelacji wzajemnej

$$
r_{xy}[\tau] = \sum_{n} x[n]\, y[n + \tau], \label{eq:korelacja}
$$

gdzie sumowanie obejmuje próbki okna, a $\tau$ jest sprawdzanym opóźnieniem
[próbki]. Bezpośrednie obliczenie wymaga ok. $N$ mnożeń dla każdego z
sprawdzanych opóźnień; szybciej oblicza się ją w dziedzinie częstotliwości,
jako odwrotną dyskretną transformatę Fouriera iloczynu widm:

$$
r_{xy}[\tau] = \mathcal{F}^{-1}\{C_k\}, \qquad C_k = X_k^{*}\, Y_k,
\qquad k = 0, 1, \dots, N-1, \label{eq:korelacja-fft}
$$

gdzie $X_k$ i $Y_k$ są $N$-punktowymi transformatami Fouriera okna pobudzenia
i odpowiadającego mu fragmentu nagrania (dopełnionych zerami), $k$ - numerem
prążka, a $^{*}$ oznacza sprzężenie zespolone. Maksimum zwykłej korelacji
wzajemnej ma szerokość zależną od widma sygnału: dla szumu różowego, z
przewagą niskich częstotliwości, jest ono szerokie, a każdy prążek waży w
wyniku proporcjonalnie do swojej mocy. W uogólnionej korelacji wzajemnej z
ważeniem PHAT (*phase transform*) każdy prążek iloczynu dzieli się przez jego
moduł:

$$
C'_k = \frac{X_k^{*} Y_k}{\left|X_k^{*} Y_k\right|}. \label{eq:phat}
$$

Dla sygnału opóźnionego o $\tau_0$ próbek zostaje wtedy sam czynnik fazowy
$e^{-j 2\pi k \tau_0 / N}$, a jego odwrotna transformata jest pojedynczym
impulsem w miejscu $\tau_0$ [@itsp2022]. Wszystkie prążki ważą jednakowo,
więc maksimum jest wąskie niezależnie od barwy sygnału i charakterystyki
toru. Długość okna jest kompromisem: dłuższe okno daje wyraźniejsze maksimum
korelacji, ale w jego obrębie samo przesunięcie zegarów zmienia skalę czasu
o $\varepsilon N$ próbek, co poszerza maksimum. Dla sygnału okresowego (MLS)
okno krótsze od okresu pasuje do każdego okresu, więc pierwszego
okna trzeba szukać w obrębie jednego okresu.

**Dopasowanie prostej.** Opóźnienia $d_i$ okien położonych w chwilach $t_i$
leżą zgodnie z [@eq:opoznienie] na prostej o nachyleniu $\varepsilon$.
Dopasowanie metodą najmniejszych kwadratów jest tu zawodne, ponieważ jedno
błędnie wyszukane okno - np. gdy wczesne odbicie, bliskie siłą dźwiękowi
bezpośredniemu, przerzuca maksimum korelacji na inną drogę propagacji -
przesuwa całą prostą. Odporny na takie punkty jest estymator Theila (w
literaturze zwany estymatorem Theila-Sena). Theil rozpatruje dla każdej pary
punktów $(t_i, d_i)$, $(t_j, d_j)$, $i < j$, nachylenie

$$
\Delta(ij) = \frac{d_j - d_i}{t_j - t_i} \label{eq:theil}
$$

i pokazuje, że gdy odchylenia punktów od prostej mają jednakowy ciągły
rozkład, każda z tych $\binom{n}{2}$ wielkości ($n$ - liczba punktów) ma
medianę równą prawdziwemu nachyleniu; za oszacowanie nachylenia przyjmuje
więc medianę z próby wszystkich $\Delta(ij)$ ([@theil1950], cz. I p. 1.3
s. 389-390, cz. III p. 6.1 s. 1412). Mediana nie zależy od wartości
skrajnych. Jeden błędny punkt zmienia tylko $n - 1$ spośród $n(n-1)/2$ nachyleń,
więc przesuwa medianę o niewiele pozycji w uporządkowanym ciągu; estymator
zawodzi dopiero wtedy, gdy błędne są nachylenia ponad połowy par, czyli przy
udziale błędnych punktów przekraczającym ok. 29%. Rysunek 2.4 porównuje oba dopasowania na
przykładzie z jednym błędnym oknem. Gdy prosta jest już znana, maksimum
korelacji każdego okna można wyszukać ponownie, tylko w jej pobliżu, i do
tak poprawionych opóźnień dopasować prostą metodą najmniejszych kwadratów,
dokładniejszą, gdy błędnych punktów już nie ma. Punkt odległy od prostej o
wiele próbek nie wynika z przesunięcia zegarów, lecz z przerwy w strumieniu
danych (zgubionego lub powtórzonego bufora); takiego nagrania nie da się
skorygować przepróbkowaniem.

![Rys. 2.4. Dopasowanie prostej do opóźnień okien przy przesunięciu zegarów -70 ppm (dane syntetyczne z jednym błędnie wyszukanym oknem): metoda najmniejszych kwadratów i estymator Theila](figures/out/rys_przesuniecie.png){width=95%}

**Przepróbkowanie.** Nagranie przelicza się z powrotem do zegara
odtwarzania dokładnie w zmierzonym stosunku, co wymaga znajomości jego
wartości w chwilach leżących między próbkami. Sygnał o ograniczonym paśmie,
próbkowany z okresem $T_s = 1/f_s$ zgodnie z twierdzeniem o próbkowaniu, jest w każdej
chwili $t$ wyznaczony przez swoje próbki $x[n]$ wzorem interpolacyjnym
([@oppenheim1975], wzór (1.32), s. 29):

$$
x(t) = \sum_{n=-\infty}^{\infty} x[n]\,\frac{\sin\left[\pi (t - nT_s)/T_s\right]}{\pi (t - nT_s)/T_s}, \label{eq:interpolacja}
$$

czyli sumą przesuniętych funkcji $\sin(u)/u$ (*sinc*) ważonych próbkami.
Funkcja interpolująca jest odpowiedzią impulsową idealnego filtru
dolnoprzepustowego [@eq:idealny-lp] o częstotliwości granicznej równej
połowie częstotliwości próbkowania, przesuniętą o ułamek próbki. Suma
[@eq:interpolacja] jest nieskończona, a funkcja sinc maleje wolno, więc w
praktyce bierze się $2K$ wyrazów najbliższych chwili $t$ i mnoży je przez
okno, które łagodnie sprowadza je do zera:

$$
x(t) \approx \sum_{n = n_0 - K + 1}^{n_0 + K} x[n]\,
\frac{\sin\left[\pi (t - nT_s)/T_s\right]}{\pi (t - nT_s)/T_s}\; w(t - nT_s),
\qquad n_0 = \lfloor t/T_s \rfloor. \label{eq:interpolacja-okno}
$$

Jest to metoda okien z podrozdziału 2.5.1 zastosowana do funkcji
interpolującej, więc obowiązuje ten sam kompromis: okno prostokątne
(samo obcięcie) daje oscylacje charakterystyki interpolatora, a okna
wygaszane - szersze pasmo przejściowe przy częstotliwości Nyquista. Okno
Kaisera [@eq:kaiser] pozwala ten kompromis ustawić parametrem $\beta$.
Rysunek 2.5 ilustruje wzory [@eq:interpolacja] i [@eq:interpolacja-okno].

![Rys. 2.5. Interpolacja sygnału między próbkami: próbki i przesunięte funkcje sinc ważone próbkami, których suma odtwarza sygnał (z lewej), oraz funkcja interpolująca sinc i jej wersja obcięta do 2K = 16 wyrazów z oknem Kaisera, β = 9 (z prawej)](figures/out/rys_interpolacja.png){width=100%}

### Stosunek sygnału do szumu tła

Niezależnie od metody pomiar jest wiarygodny tylko w tym zakresie
częstotliwości, w którym sygnał pomiarowy jest wyraźnie silniejszy od szumu
tła pomieszczenia. Widmo tła można wyznaczyć z nagrania wykonanego w ciszy,
bezpośrednio przed pobudzeniem, i porównać z widmem nagrania pobudzenia.
Moce sygnału i nieskorelowanego z nim tła się sumują, więc przy stosunku sygnału
do szumu 10 dB tło zawyża zmierzony poziom o $10\log_{10}(1 + 10^{-1}) \approx
0{,}4$ dB, a przy 0 dB już o 3 dB. Stosunek 10 dB można więc przyjąć za dolną
granicę zakresu, w którym korekcja z dokładnością rzędu ułamka decybela ma
podstawy.

## Krzywa docelowa

Krzywa docelowa jest charakterystyką amplitudową, do której korekcja
sprowadza charakterystykę toru. Celem niniejszej pracy jest wyrównanie
charakterystyki, więc podstawową krzywą docelową jest charakterystyka
płaska. Zalecenia dotyczące pomieszczeń odsłuchowych, ITU-R BS.1116-3
[@itu1116] i EBU Tech 3276 [@ebu3276], również wyznaczają dla charakterystyki
zmierzonej szumem różowym w miejscu odsłuchu (tzw. operacyjnej
charakterystyki pomieszczenia) pole tolerancji wokół stałego poziomu.
Badania odsłuchowe wskazują jednak, że słuchacze preferują charakterystykę
łagodnie opadającą ku wysokim częstotliwościom [@toole2018; @toole2026];
dlatego krzywa docelowa powinna być wymienna, a krzywa płaska - domyślna.
Ponieważ mikrofon pomiarowy zwykle nie jest skalibrowany co do poziomu
bezwzględnego, krzywą docelową i charakterystykę zmierzoną porównuje się
względem wspólnego poziomu odniesienia, np. poziomu przy 1 kHz.

## Wnioski i wytyczne projektowe

Z przedstawionych zależności wynikają następujące wytyczne dla projektu.
Wymagania w rozdziale 4 powołują się na nie oznaczeniami W1-W10.

- **W1 - zakres korekcji dokładnej.** Precyzyjna korekcja na podstawie
  pomiaru w jednym punkcie ma sens w zakresie modalnym, poniżej obszaru
  przejściowego (w pokoju mieszkalnym ok. 200-400 Hz). Powyżej niego korekcja
  powinna ograniczać się do szerokich trendów, a jej zakres powinien dać się
  zawęzić (podrozdziały 2.2.1 i 2.2.3).
- **W2 - dołki interferencyjne.** Wąskich, głębokich dołków nie należy
  wypełniać podbiciem (podrozdział 2.2.2).
- **W3 - pasmo głośnika.** Korekcja nie powinna obejmować spadku
  charakterystyki poza pasmem przenoszenia głośnika (podrozdział 2.2.4).
- **W4 - filtry IIR.** Rezonanse modalne korygują sekcje dwukwadratowe o
  swobodnie dobieranej częstotliwości i dobroci, a nie stałe pasma korektora
  graficznego. Dobroć modu rośnie z częstotliwością (przy $T_{60}$ = 0,4 s ok. 7
  przy 40 Hz i 12 przy 66 Hz); wyżej mody zaczynają się nakładać i koryguje się
  ich wspólną obwiednię, więc wystarczają dobroci do ok. 12 (podrozdziały 2.2.1 i
  2.4.2);
  współczynniki i stan filtrów należy liczyć w podwójnej precyzji
  (podrozdział 2.4.4).
- **W5 - filtr FIR.** Filtr FIR do korekcji w zakresie modalnym powinien mieć
  rozdzielczość ok. 3 Hz, czyli 16 384 współczynniki przy 48 kHz i
  proporcjonalnie więcej przy wyższych częstotliwościach próbkowania;
  szczegółowość jego krzywej w górze pasma ogranicza się wygładzaniem
  (podrozdziały 2.3 i 2.5.2).
- **W6 - faza i opóźnienie.** Filtry powinny być minimalnofazowe, a filtr FIR
  realizowany splotem partycjonowanym, którego opóźnienie nie zależy od
  długości filtru (podrozdziały 2.4.5 i 2.5.3).
- **W7 - przewidywanie wyniku.** Charakterystykę po korekcji można
  przewidzieć jako sumę zmierzonej charakterystyki i charakterystyk filtrów
  [@eq:suma]; weryfikacja korekcji powinna porównywać pomiar z tym
  przewidywaniem (podrozdział 2.1).
- **W8 - metoda pomiaru.** System powinien udostępniać metody korelacyjne
  (sweep wykładniczy, MLS) i metodę z szumem, by wyniki można było porównać;
  najmniej wrażliwy na zniekształcenia nieliniowe i przesunięcie zegarów jest
  sweep wykładniczy. Przy pomiarze metodą MLS lub szumem dwoma urządzeniami przesunięcie
  zegarów trzeba wyznaczyć odpornym estymatorem i usunąć przepróbkowaniem, a
  nagranie z przerwą w strumieniu danych - powtórzyć (podrozdział 2.6).
- **W9 - szum tła.** Korekcja powinna pomijać zakres, w którym sygnał
  pomiarowy przewyższa szum tła o mniej niż ok. 10 dB (podrozdział 2.6.5).
- **W10 - krzywa docelowa.** Domyślną krzywą docelową jest charakterystyka
  płaska; inne krzywe są opcją, a charakterystyki porównuje się względem
  wspólnego poziomu odniesienia (podrozdział 2.7).
