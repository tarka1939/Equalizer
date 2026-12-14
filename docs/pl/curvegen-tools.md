# Narzędzia do przechwytywania pomiarów

*[English](../en/curvegen-tools.md) · Polski*

Przechwytywanie i dekonwolucja wykładniczym sweepem sinusoidalnym (Farina):
odtwórz sweep logarytmiczny, nagraj go i odzyskaj odpowiedź impulsową, którą
potrafi wczytać `eq-curvegen ... --ir`.

Istnieją, bo [REW](https://www.roomeqwizard.com/) to narzędzie, które zakłada
`TEST_PLAN.md` §3.1, a nie jest zainstalowane na każdej maszynie używanej w
projekcie. Napisano je na potrzeby przebiegu fazy 3 opisanego w
[`TEST_RESULTS.md`](TEST_RESULTS.md) i trzymamy je tutaj, żeby ten przebieg
był powtarzalny.

**Celowo *nie* są częścią pakietu `curvegen`.** `curvegen` czyta pliki
pomiarowe; nie dotyka sprzętu audio i nie zależy od `sounddevice`. Trzymanie
przechwytywania osobno zachowuje ten podział — potok da się testować bez
karty dźwiękowej.

## Wymagania

`sweep.py` potrzebuje tylko `numpy`. `capture.py` potrzebuje dodatkowo
`scipy` i `sounddevice`, które **nie** jest zadeklarowaną zależnością
`eq-curvegen`:

```bash
pip install sounddevice
```

## Użycie

Wypisz urządzenia WASAPI, a potem mierz, podając urządzenie odtwarzające i
mikrofon dowolnym unikalnym fragmentem ich nazw:

```bash
python capture.py --list
python capture.py room_before.wav 0.10 --out-dev DC04U --in-dev "Zestaw mikrofonów"
```

Drugi argument to amplituda odtwarzania. `--out-dev` / `--in-dev` mają
domyślnie nazwy `OUT_DEV` / `IN_DEV` z początku `capture.py`. Urządzenia są
dopasowywane po nazwie, a nie po indeksie, bo indeksy są przydzielane od nowa
za każdym razem, gdy pojawi się lub zniknie jakiekolwiek urządzenie —
nieaktualny indeks po cichu mierzy nie ten głośnik.

Sweep jest odtwarzany z częstotliwością miksu urządzenia odtwarzającego
(pokazuje ją `--list`) i z tą samą częstotliwością zapisywana jest IR. Dzięki
temu w testowanym łańcuchu nie ma resamplingu, a skoro CurveGen modeluje
krzywą z częstotliwością pliku wejściowego, wyliczona krzywa odpowiada temu,
co faktycznie uruchamia Equalizer APO. Jeśli częstotliwość mikrofonu jest
inna, Windows przelicza stronę nagrywania.

### Pomiar jednego głośnika naraz

Krzywa korekcji jest osobna dla każdego głośnika, więc sweep musi wychodzić z
jednego głośnika. Odtworzenie go przez oba naraz mierzy ich *sumę* przy
mikrofonie, gdzie dwa sygnały tworzą filtr grzebieniowy — wynik, który nie
opisuje żadnego z głośników.

```bash
python capture.py room_L.wav --channel L      # jeden głośnik
python capture.py --channels L,R --prefix room  # oba, po kolei
```

Druga forma pyta między nagraniami i zapisuje `room_L.wav` i `room_R.wav`, a
to dokładnie to, co przyjmuje

```bash
eq-curvegen eqapo --channel-input L=room_L.wav --channel-input R=room_R.wav --ir --output curve.txt
```

`--channel` przyjmuje `L`, `R`, `C`, `LFE`, `RL`, `RR`, `SL`, `SR`, numer
liczony od 1 albo `all`. Liczby kanałów są wykrywane (plug and play):
strumienie otwierane są bez konwersji formatu, więc działają tylko własne
formaty urządzeń, a ani zgłaszana liczba kanałów, ani sprawdzenie ustawień w
PortAudio nie mówi, jakie to są. Zanim cokolwiek zagra, narzędzia otwierają (i
zamykają, bez uruchamiania) strumień odtwarzania z nagrywaniem z liczbą kanałów
wyjścia zgłaszaną przez urządzenie, potem 2, a wejście z 1, jego zgłaszaną
liczbą, potem 2, i używają pierwszej pary, która się otworzy; `--out-channels`
wymusza liczbę kanałów wyjścia. MAYA44 USB otwiera się tylko ze wszystkimi 4
wejściami Line. Mikrofon to wejście 1 albo `--in-channel N`; sprawdzenie
poziomu podaje szczyt każdego wejścia i mówi, jeśli mikrofon wydaje się być na
innym. Pozycja jest umieszczana według układu Equalizer APO dla liczby kanałów
wyjścia, więc przy 4 kanałach `RL` i `RR` to wyjścia 3 i 4 (w 7.1 to 5 i 6), a
pozycja, z którą urządzenie się nie otwiera, jest odrzucana, zanim cokolwiek
zagra. `livetest.py devices` podaje, z iloma kanałami otwiera się każde wyjście
(`playable_channels`); zakładka Measure & Test w GUI oferuje `RL`, `RR` i
*L, R, RL, RR* tylko dla wyjścia, które otwiera się z 4, oraz wybór *Microphone
is on*.

Sweep biegnie od 20 Hz do 0,95 x Nyquista (22,8 kHz przy 48 kHz), a jego
wyciszenie obejmuje tylko ostatnie 2% częstotliwości. Wcześniej kończył się
dokładnie na 20 kHz z wyciszeniem 50 ms, które dekonwolucja podnosi do
kwadratu: płaski układ dawał -59 dB przy 20 kHz, a auto-EQ brał to za
głośnik.

O kanałach wie tylko routing odtwarzania — generowanie i dekonwolucja w
`sweep.py` są nietknięte, więc opisana niżej walidacja nadal obejmuje to, co
ważne. Celuj w szczyt wejścia w okolicy −6 dBFS bez przesterowania;
`capture.py` wypisuje szczyt i SNR po każdym nagraniu i sygnalizuje
przesterowanie. Jeśli żaden poziom nie daje jednocześnie odpowiedniego
szczytu i SNR, szum tła jest za wysoki — mierz, gdy jest ciszej, zamiast
podnosić poziom.

Każde nagranie zaczyna się od 2 s ciszy (`capture.SILENCE_S`; `livetest.py
capture --silence SEK`). Jej widmo względem widma nagrania podczas sygnału
trafia obok IR jako `<nazwa>.snr.json`, a auto-EQ (`eq-curvegen eqapo /
measure / autoeq`, `--min-snr`, domyślnie 10 dB) nie koryguje żadnej
częstotliwości, na której głośnik nie był o tyle ponad nią.
Obok IR każde nagranie zapisuje też `<nazwa>.played.wav` (bufor wyjścia
tak, jak został odtworzony: wszystkie kanały, cisza, pobudzenie, pre-EQ) i
`<nazwa>.recorded.wav` (surowe wejście z kanału mikrofonu), float32
(`capture.write_signals`); `loopback.py` robi to samo obok `--json` albo w
`--save PREFIKS`, jedno nagranie na podejście.
`livetest.py capture --min-snr DB` rysuje martwe strefy raportu przy tym
samym progu (0 = żadnych); GUI przekazuje wszystkim trzem jedną wartość.
Kopiując lub zmieniając nazwę IR, zabierz ten plik razem z nią.

Uruchamiaj z tego katalogu: `capture.py` importuje `sweep` jako moduł
sąsiedni.

Wynikowy WAV to odpowiedź impulsowa, więc podaj `--ir`:

```bash
eq-curvegen eqapo --input room_before.wav --ir --output room_curve.txt
```

### Cyfrowy loopback: co faktycznie stosuje silnik audio

`loopback.py` odtwarza sweep na urządzenie odtwarzające i nagrywa jego
*loopback* WASAPI — miks po przetworzeniu przez jego APO — a potem porównuje
zmierzoną transmitancję z odpowiedzią, jaką powinna dać konfiguracja
Equalizer APO. Nie ma mikrofonu ani pomieszczenia, a poziom bezwzględny jest
zachowany, więc sprawdzana jest też linia `Preamp:`:

```bash
python loopback.py --list                                 # urządzenia i częstotliwości miksu
python loopback.py --device DC04U                         # oczekuj płaskiej: nic nie zainstalowano
python loopback.py --device DC04U --expect curve.txt      # oczekuj dokładnie tej konfiguracji
# eq-daemon na Windows: graj na jego źródło, nagrywaj jego ujście, oceniaj względem presetu
python loopback.py --device "CABLE Input" --record DAC --daemon --expect-preset curve.json
```

`--record URZĄDZENIE` nagrywa loopback innego wyjścia niż to, na którym
gra (ujście demona). `--expect-preset` przyjmuje preset w wersji 1 albo 2
(filtry z ich kanałami i wzmocnieniami kanałów oraz FIR, który musi być dla
częstotliwości strumienia) zamiast konfiguracji Equalizer APO. `--daemon
[ENDPOINT]` czyta `get_state` przed każdym nagraniem i po nim i powtarza
każde, w czasie którego demon policzył underrun albo overrun.

Kończy się kodem niezerowym, chyba że każdy punkt od 30 Hz do 16 kHz mieści
się w `--tolerance` (0,25 dB). Oba strumienie dostają bufor WASAPI długi na
całe nagranie, więc spóźniony wątek Pythona nie może ani zagłodzić
odtwarzacza, ani przepełnić rejestratora, a pakiety loopbacku są czytane w
miarę napływania, a nie przez `record()` z soundcard, które każde czekanie
wypełnia zerami. Zanim cokolwiek oceni, sprawdza każde nagranie i powtarza
je, jeśli cyfrowa cisza przerwie sweep, jeśli przechwytywanie stanęło na
ponad 2 s albo jeśli nagranie skończyło się za wcześnie. Flagi „data
discontinuity” z WASAPI są tylko raportowane: nagrania, które je miały,
wracały bit w bit. Dwa czyste nagrania muszą się też zgadzać do 0,02 dB
(`--takes 1` to pomija). Jeśli w ciągu `--max-takes` (8) nie przyjdzie żadne
wiarygodne nagranie, wypisuje `RIG FAILURE` i kończy się kodem **2**, co nic
nie mówi o silniku; kod 1 to prawdziwa niezgodność. Na bezczynnym pulpicie
przechodzą pierwsze dwa nagrania; obciążona VM tego potrzebowała
(`LIVE_TEST_PLAN.md` F13). To cyfrowa połowa
[`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md): dowodzi, że w torze audio jest
właściwa krzywa, zanim pomiar akustyczny oceni, co ta krzywa robi z
pomieszczeniem.

Potrzebuje `pip install soundcard` (loopback WASAPI, którego build PortAudio
w `sounddevice` nie udostępnia) oraz `sounddevice`. Urządzenia są wybierane
po fragmencie nazwy, nigdy po indeksie, a sweep jest odtwarzany z
częstotliwością miksu urządzenia, więc silnik nigdy nie resampluje. Obie
decyzje naprawiają awarie z żywego testu: zob. ustalenia F1 i F2 w
`LIVE_TEST_PLAN.md`.

Dzieli widma bezpośrednio zamiast używać `deconvolve()`. Na ścieżce cyfrowej
dzielenie jest dokładne, a okienkowanie IR nie — `deconvolve()` nadal
zostawia ~0,1 dB przy 31–62 Hz (zob. „Co zostało zweryfikowane”).
Zwalidowane offline na symulowanym silniku, przy 44,1 i 48 kHz, z
przesunięciem opóźnienia i różnymi krzywymi na L i R: maksymalny błąd
0,0001 dB. Celowo błędne oczekiwanie (zamienione L i R) nie przechodzi o
9,2 dB. Na prawdziwym sprzęcie ominięty DC04U zmierzył 0,000 dB.

### Dla GUI: `livetest.py` i raporty `--json`

Zakładka **Measure & Test** w GUI (`GUI_LIVE_TESTS.md`) uruchamia te
narzędzia jako podprocesy i nigdy nie parsuje ich tekstu. `livetest.py`
opakowuje każdy krok żywego testu i zapisuje raport JSON (`report.py`
dokumentuje schemat: wykresy, kryteria zaliczenia, zapisane pliki);
`loopback.py --json PATH` zapisuje taki sam raport obok swojego zwykłego
wyjścia i kodu wyjścia.

```bash
python livetest.py devices --json d.json                     # urządzenia WASAPI + częstotliwości miksu
python livetest.py level   --out-dev DC04U --in-dev UMIK --amp 0.03 --channel L --json l.json
python livetest.py capture --out-dev DC04U --in-dev UMIK --amp 0.03 --channel L --takes 3 \
                           --prefix run/before_L --mic-cal umik.txt --json c.json
python livetest.py analyze --ir a.wav b.wav c.wav --json a.json      # L3.1 powtarzalność
python livetest.py predict --config curve.txt --channel-ir L=before_L_take1.wav --json p.json
python livetest.py compare --config curve.txt --before-ir L=b.wav --after-ir L=a.wav --json r.json
python livetest.py l2configs --out-dir run --json g.json             # konfiguracje L2.1-L2.3
# inne pobudzenia (zob. „Inne metody pomiaru” niżej):
python livetest.py capture ... --method mls [--mls-order 16]
python livetest.py capture ... --method noise --noise pink|white [--noise-dur 10]
python livetest.py compare-methods --out-dev DC04U --in-dev UMIK --amp 0.03 --channel L \
                           --methods sweep,mls,noise --prefix run/methods_L --json m.json
```

`level`, `capture` i `compare-methods` odtwarzają dźwięk i odmawiają `--amp`
powyżej 0,708 (−3 dBFS; −6 do 2026-12-14). `--amp` to szczyt dla każdej metody; MLS jest
odtwarzane o kolejne 3 dB ciszej (`excitation.pick_level`).
`compare-methods` bierze jedną IR na metodę (`<prefix>_<method>.wav`),
nakłada je na siebie (`excitation.compare_responses`), rysuje różnicę każdej
od sweepu, widmo każdej przy mikrofonie na tle ciszy przed nią i, dla
szumu, koherencję; nie ma progu zaliczenia (metody różnią
się z założenia), tylko informacyjnie największą różnicę pasm powyżej
100 Hz. Odtwarzaniem zajmuje się `capture.measure_take(method=...)`, analizą
`capture.recover_ir`. Podejście, które się przesterowało, którego cisza jest w
3 dB od sygnału (głośne zdarzenie: powiadomienia Windows, TEST_RESULTS,
przebieg 16) albo którego nagranie przeskakuje, jest odtwarzane ponownie, do
3 razy (`attempts` w jego statystykach).
Każdy inny krok jest offline. Werdykty idą za L3 z `LIVE_TEST_PLAN.md` i są
liczone tak, jak liczył je przebieg 1 (wartości pasm 1/3 oktawy, odniesione
do 1 kHz, RMS pasm powyżej 100 Hz). `compare` podaje też drugą, informacyjną
ocenę (`dense` w danych, wiersz w podsumowaniu): charakterystykę wygładzoną do
1/6 oktawy, co 1/6 oktawy od 100 Hz do górnej granicy pasma przenoszenia,
względem jej średniego poziomu, która nie karze krzywej za wycięcie zostawione
w jednym z ośmiu pasm. `--smoothing` zmienia tylko wykresy.
`--mic-cal` przyjmuje zwykły plik kalibracji `Hz dB [faza]` i go odejmuje
(`eq-curvegen measure/eqapo --mic-cal` robi to samo przed rozwiązywaniem).
`predict` i `compare` przyjmują `--target PLIK` (ten sam format `Hz dB`,
krzywa docelowa): każda wartość RMS i najgorszego pasma jest wtedy
odchyleniem od tej krzywej zamiast od płaskiej, a „flatter” oznacza „bliżej
krzywej docelowej”. Sprawdzenie modelu (L3.3) od niej nie zależy.
Kody wyjścia: 0 zaliczone/informacyjne, 1 niezaliczone, 2 błąd, a raport
mówi dlaczego. Testowane bez urządzenia w `tests/test_livetest.py`
(syntetyczne IR, atrapa `sounddevice`, syntetyczne nagrania loopbacku).

### Nigdy nie analizuj surowego sweepu ani jego nagrania

`capture.py` zapisuje zdekonwolwowaną odpowiedź impulsową i tylko to powinien
widzieć CurveGen. **Surowy sweep — albo jego nagranie — nie jest poprawnym
wejściem, z `--ir` czy bez.**

Sweep logarytmiczny jest *różowy*, a nie płaski. Jego amplituda w dziedzinie
czasu jest stała (każda częstotliwość grana jest na tym samym poziomie,
szczyt 1,0 przez cały czas), ale spędza równy *czas* na każdą oktawę i przez
to oddaje równą *energię* na oktawę — a każda kolejna oktawa jest dwa razy
szersza w hercach, więc energia na herc spada o połowę. Zmierzone na tym
sweepie: każda oktawa od 31 Hz do 16 kHz niesie tę samą energię z
dokładnością do 0,01 dB, a widmo opada o **−3,02 dB/oktawę** (teoria:
−3,01).

To nachylenie to cały sens konstrukcji: stały poziom sterowania chroni zapas
wzmacniacza, a równa energia na oktawę daje najwięcej energii w niskich
częstotliwościach, gdzie szum pomieszczenia jest najgorszy, a SNR najtrudniej
uzyskać. `inverse_filter` rośnie dokładnie o +3,01 dB/oktawę, żeby to
zniwelować — iloczyn obu jest płaski do −0,00 dB/dekadę, dlatego dekonwolucja
daje deltę.

Ale CurveGen nie ma jak odróżnić nachylonego *pobudzenia* od nachylonego
*pomieszczenia*. Przeanalizuj surowy sweep, a pewnie odwróci własną
konstrukcję sweepu w krzywą: −12,00 dB przy 31 Hz, +12,00 dB przy 16 kHz,
dwa pasma przyklejone do limitu ±12 dB. Zob. tabelę wejść w
[`TEST_PLAN.md`](TEST_PLAN.md) §3.

## Inne metody pomiaru: MLS i szum (H1)

`livetest.py capture` i GUI domyślnie używają MLS (od 2026-12-04, zgodnie
z preferencją promotora; `--method sweep` dla sweepu), a `capture.py` /
`loopback.py` grają sweep. `curvegen/excitation.py` zamienia dwa inne
pobudzenia w ten sam rodzaj odpowiedzi impulsowej, więc wszystko dalej jest
bez zmian, a trzy metody da się porównać na jednym wykresie
(`excitation.compare_responses`):

| Metoda | Sygnał | Dekonwolucja | Uważaj na |
|---|---|---|---|
| Sweep | `sweep.make_sweep` | `sweep.deconvolve` (Farina) | -- (zniekształcenia są odseparowane) |
| MLS | `excitation.make_mls(order)`, odtwarzane >= 2 okresy jeden po drugim | `excitation.mls_ir` (pierwszy okres = rozgrzewka) | Zniekształcenia rozmazują się po całej IR; dryf zegara też by się rozmazał, ale `capture.py` najpierw go mierzy i usuwa (`excitation.timing` / `undrift`, także dla szumu; `drift_ppm` podejścia), a podejście, którego nagranie przeskakuje, odtwarza ponownie (`jump_samples`); 3 dB więcej energii niż sweep przy tym samym szczycie (`pick_level`) |
| Szum | `excitation.make_noise("pink"\|"white", n, sr, seed)` | `excitation.h1_ir` (H1 = Gxy/Gxx, plus koherencja) | Potrzebuje dokładnie odtworzonego sygnału (zachowaj seed); segmenty Welcha krótsze niż wybrzmiewanie pomieszczenia zaniżają wynik -- mówi o tym niska koherencja |

W odróżnieniu od `measurement.load_wav`, który ma tylko nagranie, H1 dzieli
przez widmo samego odtworzonego sygnału, więc różowy szum mierzy płaskie
pomieszczenie jako płaskie. Zwalidowane offline w `tests/test_excitation.py`:
na znanym pomieszczeniu z biquadów wszystkie trzy zgadzają się do 0,5 dB od
40 Hz do 16 kHz.

## Co zostało zweryfikowane

Dekonwolucja `sweep.py` jest walidowana offline — zsyntetyzuj sweep, przepuść
go przez kaskadę biquadów o znanej w postaci zamkniętej odpowiedzi,
zdekonwolwuj i porównaj z `curvegen.response.evaluate_eq_response_db`. Błąd
odzyskania, odniesiony do 1 kHz:

| | 31 Hz | 62 Hz | ≥ 125 Hz |
|---|---|---|---|
| Błąd | −1,5 dB | −1,3 dB | ≤ 0,35 dB |

Bez zmian aż do SNR −20 dB. Ten błąd niskich częstotliwości przypisywano
długości IR (IR o 16384 próbkach przy 48 kHz to 341 ms). **W większości
było to jednak okno:** `deconvolve()` zachowywało tylko 256 próbek przed
szczytem IR, co obcina niskoczęstotliwościowe wstępne dzwonienie impulsu o
ograniczonym paśmie. Zmierzone ponownie przez `load_impulse_response` +
wygładzanie 1/3 oktawy względem znanego pomieszczenia (62,5 Hz Q 4 +6 dB,
125 Hz +8 dB, 2 kHz −6 dB), z prawdą wygładzoną identycznie, żeby został
tylko błąd samej dekonwolucji:

| Okno przed szczytem | 31 Hz | 62 Hz | 125 Hz | ≥ 250 Hz |
|---|---|---|---|---|
| 256 (przedtem) | 0,79 dB | 0,52 dB | 0,14 dB | ≤ 0,07 dB |
| **4096 (teraz)** | **0,10 dB** | **0,13 dB** | **0,01 dB** | ≤ 0,02 dB |

Tak samo przy SNR 20 dB (poziom przebiegu 1). 4096 próbek to wciąż daleko
przed produktami zniekształceń harmonicznych, które lądują ~0,6 s przed
szczytem; mocno miękko przesterowane wejście mierzy się tak samo z każdym
oknem. Zob. F4 w `LIVE_TEST_PLAN.md`. Pomiary przechwycone przed tą zmianą —
cały przebieg 1 — mają większy błąd niskich częstotliwości.

`capture.py` nie da się zwalidować bez sprzętu; to opakowanie
sweep/nagrywanie/zapis wokół części, którą się da.

> **Dwie pułapki, w które wpadła ta kontrola — obie warte poznania.**
>
> Porównuj z odpowiedzią **kaskady**, a nie pojedynczego filtra — ten błąd
> dał pozorny stały błąd ~1,85 dB, który wyglądał dokładnie jak prawdziwe
> systematyczne przesunięcie.
>
> Wyśrodkuj szczyt IR przed okienkowaniem. Pełnej długości okno Hanna ma ~0
> przy indeksie 0, a zdekonwolwowana IR ma szczyt blisko początku, więc
> okienkowanie w miejscu wymnaża dźwięk bezpośredni do zera: powtórzenie tej
> kontroli bez kroku wyśrodkowania pokazuje 19 dB błędu przy 31 Hz i 4,4 dB
> przy 125 Hz. `measurement.load_impulse_response` już robi to poprawnie —
> każdy harness, który na nowo implementuje ścieżkę FFT, musi zrobić to samo.
