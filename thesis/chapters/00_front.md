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
modów pomieszczenia), dwóch programów stosujących korekcję w czasie rzeczywistym (obiektu Audio Processing
Object ładowanego przez silnik audio Windows oraz działającego w tle procesu
`eq-daemon`, współpracującego z systemami dźwięku PipeWire w Linuksie i WASAPI w
Windows), narzędzia CurveGen w Pythonie
(pomiar metodami sweepu wykładniczego, MLS i dwukanałowego szumu z estymatorem
H1, z kompensacją przesunięcia zegarów przetwornika i mikrofonu; automatyczna korekcja
w trybach parametrycznym, hybrydowym, FIR i odwrotnym oraz korekcja graficzna,
w wybranym zakresie częstotliwości; eksport do Equalizer APO) oraz interfejsu
graficznego w C#/Avalonia. Poprawność weryfikowano na kilku poziomach: ponad 800
testami automatycznymi, testami w jednorazowych maszynach wirtualnych oraz
pomiarami sygnału przetwarzanego przez działający system dźwięku. W testach
cyfrowych własne silniki projektu stosowały zadaną korekcję z odchyleniem do
0,1 dB od modelu. W
rzeczywistym pomieszczeniu, z korekcją nakładaną przez `eq-daemon` na
przetworniku USB, dwa przejścia pętli korekcji parametrycznej zmniejszyły
odchylenie RMS charakterystyki od płaskiej, liczone w ośmiu punktach co oktawę
od 125 Hz do 16 kHz przy wygładzeniu do 1/3 oktawy, z 4,39 dB
do 1,28 dB, a następnie do 0,84 dB (najgorszy punkt 1,23 dB), a poziomy zmierzone po korekcji różniły się od przewidzianych najwyżej o 0,63 dB. W komorze
bezechowej charakterystyka głośnika zmierzona programem zgadzała się ze wskazaniami
analizatora NTi Audio XL2, korzystającego z tego samego mikrofonu, z różnicą do
0,26 dB RMS w pasmach 1/3 oktawy od 125 Hz do 10 kHz. Praca opisuje
również defekty wykryte dopiero przez pomiary działającego systemu i sposób ich usunięcia.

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
room's modes), two programs that apply the
correction in real time (an Audio Processing Object loaded by the Windows audio
engine and the background process `eq-daemon`, which works with the PipeWire
sound system on Linux and WASAPI on Windows), the CurveGen tool in Python (measurement by exponential sweep, MLS
and two-channel noise with the H1 estimator, with the clock offset between the
DAC and the microphone compensated; automatic correction in parametric, hybrid,
FIR and inverse modes and a graphic correction, over a chosen frequency range;
export to Equalizer APO) and a C#/Avalonia graphical user interface.
Correctness was verified at several levels: more than 800 automated tests, tests
in disposable virtual machines and measurements of the signal processed by the
running audio system. In the digital tests the project's own engines applied the
requested correction to within 0.1 dB of the model. In a real room, with the correction applied by `eq-daemon` on a USB DAC,
two passes of the parametric correction loop reduced the RMS deviation of the
response from flat, taken at eight octave-spaced points from 125 Hz to 16 kHz with
1/3-octave smoothing, from 4.39 dB to 1.28 dB and then to
0.84 dB (worst point 1.23 dB), and the levels measured after correction were within
0.63 dB of the predicted ones. In an anechoic chamber the loudspeaker response measured by the software
agreed with an NTi Audio XL2 analyzer using the same microphone to within
0.26 dB RMS in the 1/3-octave bands from 125 Hz to 10 kHz. The thesis also describes the defects that only measurements of the running system revealed and how they were removed.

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
| $A_G$, $\alpha$ | wielkości pomocnicze we wzorach na współczynniki sekcji dwukwadratowej |
| $B$ | rozmiar bloku przetwarzania [próbki] |
| $\beta$ | parametr okna Kaisera |
| $c$ | prędkość dźwięku [m/s] |
| $\Delta f$ | rozdzielczość częstotliwościowa filtru FIR [Hz] |
| $\Delta f_m$ | szerokość pasma połówkowej mocy modu [Hz] |
| $\varepsilon$ | względna różnica częstotliwości zegarów, podawana w ppm (we wzorach jako ułamek) |
| $f$ | częstotliwość [Hz] |
| $f_c$, Fc | częstotliwość środkowa lub graniczna filtru [Hz] |
| $f_s$ | częstotliwość próbkowania [Hz] |
| $f_S$ | częstotliwość przejściowa (Schroedera) pomieszczenia [Hz] |
| $G$ | wzmocnienie filtru [dB] |
| $H(z)$, $H(f)$ | funkcja przejścia, charakterystyka częstotliwościowa |
| $h[n]$ | odpowiedź impulsowa |
| $I_0$ | zmodyfikowana funkcja Bessela pierwszego rodzaju rzędu zerowego |
| $2K$ | liczba wyrazów interpolacji przy przepróbkowaniu |
| $L(f)$ | charakterystyka amplitudowa [dB] |
| $M$ | długość filtru FIR [współczynniki] |
| $N$ | długość transformaty Fouriera [próbki]; przy filtrach Butterwortha - rząd filtru |
| $N_{\mathrm{MLS}}$ | okres ciągu MLS [próbki] |
| $P$ | liczba fragmentów filtru w splocie partycjonowanym |
| $Q$, $Q_m$ | dobroć filtru, dobroć modu (stosunek częstotliwości środkowej do szerokości pasma) |
| $r$, $\tau$ | współczynnik odbicia i opóźnienie fali odbitej; $\tau$ także opóźnienie w korelacji wzajemnej |
| $T$, $T_s$ | czas trwania sweepu [s], okres próbkowania [s] |
| $T_{60}$ | czas pogłosu [s] |
| $V$ | objętość pomieszczenia [m³] |
| $\gamma^2(f)$ | funkcja koherencji |
| $\omega$ | pulsacja unormowana względem częstotliwości próbkowania [rad/próbkę] |
| A/C | przetwornik analogowo-cyfrowy |
| AP | filtr wszechprzepustowy (*all-pass*) |
| API | interfejs programowania aplikacji (*application programming interface*) |
| APO | obiekt przetwarzania dźwięku, wtyczka silnika audio Windows (*Audio Processing Object*) |
| BP | filtr pasmowoprzepustowy (*band-pass*) |
| C/A | przetwornik cyfrowo-analogowy (*digital-to-analog converter*, DAC) |
| CLI | interfejs wiersza poleceń (*command-line interface*) |
| COM | model obiektów komponentowych Windows (*Component Object Model*) |
| dBFS | decybele względem pełnej skali cyfrowej (*decibels relative to full scale*) |
| DLL | biblioteka ładowana dynamicznie w Windows (*dynamic-link library*) |
| DSP | cyfrowe przetwarzanie sygnałów (*digital signal processing*) |
| F1-F30 | numery ustaleń (defektów) z testów na żywo, tabela 7.6 |
| FDL | linia opóźniająca w dziedzinie częstotliwości (*frequency-domain delay line*) |
| FFT | szybka transformata Fouriera (*fast Fourier transform*) |
| FIR | filtr o skończonej odpowiedzi impulsowej (*finite impulse response*) |
| GUI | graficzny interfejs użytkownika (*graphical user interface*) |
| H1 | estymator charakterystyki toru z widm wzajemnych wejścia i wyjścia |
| HP, LP | filtr górno- i dolnoprzepustowy (*high-pass*, *low-pass*) |
| IIR | filtr o nieskończonej odpowiedzi impulsowej (*infinite impulse response*) |
| IPC | komunikacja międzyprocesowa (*inter-process communication*) |
| IR | odpowiedź impulsowa (*impulse response*) |
| ISO | tu: znormalizowany szereg częstotliwości środkowych pasm korektora graficznego |
| JSON | tekstowy format danych (*JavaScript Object Notation*) |
| L0-L7 | poziomy testów na żywo, tabela 7.1 |
| LSC, HSC | półka dolna i górna (*low / high shelf*) |
| MLS | ciąg o maksymalnej długości (*maximum length sequence*) |
| MMCSS | usługa Windows podnosząca priorytet wątków multimedialnych (*Multimedia Class Scheduler Service*) |
| MVVM | wzorzec architektury interfejsu model - widok - model widoku (*Model-View-ViewModel*) |
| NO | filtr zaporowy (*notch*) |
| PHAT | ważenie fazowe uogólnionej korelacji wzajemnej (*phase transform*) |
| PK | filtr szczytowy (*peaking*) |
| ppm | części na milion (*parts per million*) |
| REW | program do pomiarów akustycznych Room EQ Wizard |
| RMS | wartość skuteczna (*root mean square*) |
| RT | czas rzeczywisty (*real time*) |
| SNR | stosunek sygnału do szumu (*signal-to-noise ratio*) |
| SPL | poziom ciśnienia akustycznego (*sound pressure level*) |
| USB | uniwersalna magistrala szeregowa (*Universal Serial Bus*) |
| VM | maszyna wirtualna (*virtual machine*) |
| W1-W10 | wytyczne projektowe, podrozdział 2.8 |
| WASAPI | interfejs programowy sesji audio Windows (*Windows Audio Session API*) |
| WF, WN | wymagania funkcjonalne i niefunkcjonalne, rozdział 4 |
| WRL | biblioteka szablonów C++ do obiektów COM (*Windows Runtime C++ Template Library*) |
