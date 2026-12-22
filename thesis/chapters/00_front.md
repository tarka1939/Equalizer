# STRESZCZENIE {.unnumbered .front}

Celem projektu było opracowanie oprogramowania, które w jednym pakiecie mierzy
charakterystykę toru odsłuchowego (głośniki wraz z pomieszczeniem), automatycznie
wyznacza krzywą korekcji i stosuje ją do całego dźwięku odtwarzanego przez system
operacyjny, a następnie pozwala sprawdzić efekt ponownym pomiarem. Mikrofon
zamyka w ten sposób pętlę akustycznego sprzężenia zwrotnego: głośnik -
pomieszczenie - mikrofon - krzywa korekcji - głośnik. Zrealizowany system składa
się z czterech współpracujących modułów: wspólnego rdzenia cyfrowego
przetwarzania sygnałów w języku C++ (kaskada filtrów dwukwadratowych liczona
w podwójnej precyzji oraz minimalnofazowy filtr FIR realizowany splotem
partycjonowanym, o długości wynikającej z wymaganej rozdzielczości w zakresie
modów pomieszczenia), dwóch hostów czasu rzeczywistego (obiektu Audio Processing
Object ładowanego przez silnik audio Windows oraz demona `eq-daemon` z backendami
PipeWire i WASAPI, sterowanego protokołem JSON), narzędzia CurveGen w Pythonie
(pomiar metodami sweepu wykładniczego, MLS i dwukanałowego szumu z estymatorem
H1, z kompensacją przesunięcia zegarów przetwornika i mikrofonu; automatyczna korekcja
w trybach parametrycznym, hybrydowym, FIR i odwrotnym oraz korekcja graficzna,
w wybranym zakresie częstotliwości; eksport do Equalizer APO) oraz interfejsu
graficznego w C#/Avalonia. Poprawność weryfikowano wielopoziomowo: około 800
testami automatycznymi, testami w jednorazowych maszynach wirtualnych oraz
pomiarami na żywym silniku audio. Każda wygenerowana konfiguracja jest
stosowana przez silniki z dokładnością co najmniej 0,1 dB względem modelu. W
rzeczywistym pomieszczeniu, z korekcją nakładaną przez `eq-daemon` na
przetworniku USB, dwa przejścia pętli korekcji parametrycznej zmniejszyły
odchylenie RMS charakterystyki w pasmach 1/3 oktawy powyżej 100 Hz z 4,39 dB
do 1,28 dB, a następnie do 0,84 dB (najgorsze pasmo 1,23 dB), a zmierzony
wynik obu krzywych różnił się od przewidywanego najwyżej o 0,63 dB. W komorze
bezechowej charakterystyka głośnika zmierzona programem zgadzała się ze wskazaniami
miernika klasy 1 (NTi XL2) z różnicą do 0,26 dB RMS w pasmach od 125 Hz do 10 kHz. Praca opisuje
również defekty wykryte dopiero przez pomiary na żywo i sposób ich usunięcia.

**Słowa kluczowe:** korekcja akustyki pomieszczenia, korektor systemowy, filtr
dwukwadratowy, odpowiedź impulsowa, przetwarzanie w czasie rzeczywistym,
Audio Processing Object, PipeWire.

**Dziedzina nauki i techniki, zgodnie z wymogami OECD:** Nauki inżynieryjne i
techniczne, Elektrotechnika, elektronika, inżynieria informatyczna.

# ABSTRACT {.unnumbered .front}

The aim of the project was software that, in one package, measures the
frequency response of a listening chain (loudspeakers together with the room),
automatically derives a correction curve, applies it to all audio played by the
operating system, and lets the user check the result with a new measurement.
The microphone thus closes an acoustic feedback loop: loudspeaker - room -
microphone - correction curve - loudspeaker. The system consists of four
cooperating modules: a shared C++ digital signal processing core (a cascade of
biquad filters computed in double precision and a minimum-phase FIR filter run
by partitioned convolution, its length set by the resolution needed for the
room's modes), two real-time hosts
(an Audio Processing Object loaded by the Windows audio engine and the
`eq-daemon` process with PipeWire and WASAPI back ends, controlled over a JSON
protocol), the CurveGen tool in Python (measurement by exponential sweep, MLS
and two-channel noise with the H1 estimator, with the clock drift between the
DAC and the microphone compensated; automatic correction in parametric, hybrid,
FIR and inverse modes and a graphic correction, over a chosen frequency range;
export to Equalizer APO) and a C#/Avalonia graphical user interface.
Correctness was verified at several levels: about 800 automated tests, tests
in disposable virtual machines and measurements on the live audio engine. Every
generated configuration is applied by the engines to within 0.1 dB of the
model. In a real room, with the correction applied by `eq-daemon` on a USB DAC,
two passes of the parametric correction loop reduced the RMS deviation of the
response in 1/3-octave bands above 100 Hz from 4.39 dB to 1.28 dB and then to
0.84 dB (worst band 1.23 dB), and both curves measured within 0.63 dB of their
prediction. In an anechoic chamber the loudspeaker response measured by the software
agreed with a class 1 sound level meter (NTi XL2) to within 0.26 dB RMS in the
bands from 125 Hz to 10 kHz. The thesis also describes the defects that only the live
measurements revealed and how they were removed.

**Keywords:** room correction, system-wide equalizer, biquad filter, impulse
response, real-time audio processing, Audio Processing Object, PipeWire.

```{=openxml}
<w:p><w:pPr><w:pStyle w:val="TOCHeading"/><w:pageBreakBefore/></w:pPr><w:r><w:t>SPIS TREŚCI</w:t></w:r></w:p>
<w:p><w:r><w:fldChar w:fldCharType="begin" w:dirty="true"/></w:r><w:r><w:instrText xml:space="preserve"> TOC \o "1-3" \h \z \u </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>Kliknij prawym przyciskiem i wybierz „Aktualizuj pole”, aby zbudować spis treści.</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>
```

```{=latex}
\clearpage
\tableofcontents
\clearpage
```

# WYKAZ WAŻNIEJSZYCH OZNACZEŃ I SKRÓTÓW {.unnumbered}

| Oznaczenie | Znaczenie |
|---|--------|
| $A$ | chłonność akustyczna pomieszczenia [m²] |
| $B$ | rozmiar bloku przetwarzania [próbki] |
| $c$ | prędkość dźwięku [m/s] |
| $\Delta f$ | rozdzielczość częstotliwościowa filtru FIR [Hz] |
| $\Delta f_m$ | szerokość pasma połówkowej mocy modu [Hz] |
| $\varepsilon$ | względna różnica częstotliwości zegarów [ppm] |
| $f$ | częstotliwość [Hz] |
| $f_c$, Fc | częstotliwość środkowa lub graniczna filtru [Hz] |
| $f_s$ | częstotliwość próbkowania [Hz] |
| $f_S$ | częstotliwość przejściowa (Schroedera) pomieszczenia [Hz] |
| $G$ | wzmocnienie filtru [dB] |
| $H(z)$, $H(f)$ | funkcja przejścia, charakterystyka częstotliwościowa |
| $h[n]$ | odpowiedź impulsowa |
| $I_0$ | zmodyfikowana funkcja Bessela pierwszego rodzaju rzędu zerowego |
| $L(f)$ | charakterystyka amplitudowa [dB] |
| $M$ | długość filtru FIR [współczynniki] |
| $Q$, $Q_m$ | dobroć filtru, dobroć modu (stosunek częstotliwości środkowej do szerokości pasma) |
| $T_{60}$ | czas pogłosu [s] |
| $V$ | objętość pomieszczenia [m³] |
| $\gamma^2(f)$ | funkcja koherencji |
| AP | filtr wszechprzepustowy (*all-pass*) |
| APO | obiekt przetwarzania dźwięku, wtyczka silnika audio Windows (*Audio Processing Object*) |
| BP | filtr pasmowoprzepustowy (*band-pass*) |
| C/A | przetwornik cyfrowo-analogowy (*digital-to-analog converter*, DAC) |
| COM | model obiektów komponentowych Windows (*Component Object Model*) |
| dBFS | decybele względem pełnej skali cyfrowej (*decibels relative to full scale*) |
| DSP | cyfrowe przetwarzanie sygnałów (*digital signal processing*) |
| FDL | linia opóźniająca w dziedzinie częstotliwości (*frequency-domain delay line*) |
| FFT | szybka transformata Fouriera (*fast Fourier transform*) |
| FIR | filtr o skończonej odpowiedzi impulsowej (*finite impulse response*) |
| GUI | graficzny interfejs użytkownika (*graphical user interface*) |
| H1 | estymator charakterystyki toru z widm wzajemnych wejścia i wyjścia |
| HP, LP | filtr górno- i dolnoprzepustowy (*high-pass*, *low-pass*) |
| IIR | filtr o nieskończonej odpowiedzi impulsowej (*infinite impulse response*) |
| IPC | komunikacja międzyprocesowa (*inter-process communication*) |
| IR | odpowiedź impulsowa (*impulse response*) |
| JSON | tekstowy format danych (*JavaScript Object Notation*) |
| LSC, HSC | półka dolna i górna (*low / high shelf*) |
| MLS | ciąg o maksymalnej długości (*maximum length sequence*) |
| MVVM | wzorzec architektury interfejsu model - widok - model widoku (*Model-View-ViewModel*) |
| NO | filtr zaporowy (*notch*) |
| PHAT | ważenie fazowe uogólnionej korelacji wzajemnej (*phase transform*) |
| PK | filtr szczytowy (*peaking*) |
| ppm | części na milion (*parts per million*) |
| REW | program do pomiarów akustycznych Room EQ Wizard |
| RMS | wartość skuteczna (*root mean square*) |
| RT | czas rzeczywisty (*real time*) |
| SNR | stosunek sygnału do szumu (*signal-to-noise ratio*) |
| USB | uniwersalna magistrala szeregowa (*Universal Serial Bus*) |
| VM | maszyna wirtualna (*virtual machine*) |
| WASAPI | interfejs programowy sesji audio Windows (*Windows Audio Session API*) |
