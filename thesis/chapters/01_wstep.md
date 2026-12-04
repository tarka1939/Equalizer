# WSTĘP I CEL PRACY

## Motywacja

To, co słuchacz słyszy z głośników, nie jest wyłącznie cechą samych głośników.
Pomiędzy przetwornikiem a uchem znajduje się pomieszczenie odsłuchowe, które
w zakresie niskich częstotliwości zachowuje się jak układ rezonansowy:
mody własne pomieszczenia powodują podbicia i dołki charakterystyki sięgające
kilkunastu decybeli, przy czym ich położenie zależy od wymiarów pokoju,
ustawienia głośników i miejsca odsłuchu [@kuttruff2016; @toole2018]. W zakresie
średnich i wysokich częstotliwości dochodzą do tego odbicia od ścian i
mebli oraz własne nierównomierności charakterystyki głośnika. W efekcie ten sam
zestaw głośników brzmi wyraźnie inaczej w różnych pomieszczeniach, a
nierównomierność charakterystyki amplitudowej w miejscu odsłuchu rzędu
±5-10 dB jest w typowym mieszkaniu zjawiskiem powszechnym.

Klasycznym środkiem zaradczym jest adaptacja akustyczna (ustroje
pochłaniające, pułapki basowe), która jest jednak kosztowna, zajmuje miejsce i
w mieszkaniu często jest niemożliwa. Uzupełnieniem lub alternatywą jest
**korekcja cyfrowa**: filtr wstawiony w tor sygnału przed przetwornikiem
cyfrowo-analogowym, którego charakterystyka jest w przybliżeniu odwrotnością
zmierzonej nierównomierności. Korekcja cyfrowa nie usuwa przyczyn zjawisk
akustycznych i nie poprawi wszystkiego (na przykład głębokich dołków
interferencyjnych [@neely1979]), ale tanio i skutecznie ogranicza
najbardziej słyszalne podbicia, szczególnie w zakresie basu.

Dostępne narzędzia dzielą się na dwie grupy. Programy pomiarowe, takie jak
Room EQ Wizard [@rew], pozwalają zmierzyć charakterystykę i zaprojektować
filtry, lecz nie stosują ich do dźwięku. Korektory systemowe, takie jak
Equalizer APO [@eqapo], stosują filtry do całego dźwięku systemu, lecz same
niczego nie mierzą. Użytkownik musi więc samodzielnie przenosić wyniki między
programami, rozumieć format plików konfiguracyjnych i oceniać, czy krzywa
rzeczywiście zadziałała. Rozwiązania zintegrowane (np. Dirac Live [@dirac])
są komercyjne i zamknięte. Lukę tę wypełnia niniejszy projekt.

## Cel i zakres pracy

Celem projektu było zaprojektowanie i wykonanie oprogramowania, które w jednym
pakiecie realizuje pełną pętlę korekcji charakterystyki amplitudowej toru
odsłuchowego z **akustycznym sprzężeniem zwrotnym**:

1. **pomiar** - odtworzenie sygnału testowego przez głośniki, nagranie go
   mikrofonem i wyznaczenie odpowiedzi impulsowej toru;
2. **generowanie korekcji** - automatyczne wyznaczenie zestawu filtrów, które
   sprowadzają zmierzoną charakterystykę do krzywej docelowej;
3. **zastosowanie** - przetwarzanie całego dźwięku odtwarzanego przez system
   operacyjny przez wyznaczone filtry, w czasie rzeczywistym;
4. **weryfikacja i dopracowanie** - ponowny pomiar, porównanie wyniku z
   przewidywaniem modelu i, w razie potrzeby, kolejne przejście lub ręczna
   korekta.

Odbiorcą są miłośnicy muzyki i audiofile, którzy chcą poprawić odsłuch bez
zostawania specjalistami od akustyki. Wynika z tego kilka wymagań, które
ukształtowały projekt: obsługa przez graficzny interfejs, bezpieczne poziomy
sygnałów testowych, automatyczny dobór parametrów i, przede wszystkim,
mierzalnie potwierdzona poprawność każdego etapu.

Zakres prac obejmował:

- rdzeń cyfrowego przetwarzania sygnałów w C++17: kaskadę filtrów
  dwukwadratowych (do 128 filtrów ośmiu typów, w podwójnej precyzji) i etap
  filtru FIR realizowany splotem partycjonowanym;
- dwa hosty czasu rzeczywistego dla tego rdzenia: obiekt Audio Processing
  Object (APO) ładowany przez silnik audio systemu Windows oraz demon
  `eq-daemon` działający jako węzeł grafu PipeWire w systemie Linux lub jako
  most WASAPI w systemie Windows, sterowany protokołem JSON;
- narzędzie CurveGen w języku Python: trzy metody pomiaru (sweep wykładniczy,
  MLS, dwukanałowy szum z estymatorem H1), solvery korekcji graficznej,
  parametrycznej i FIR, warstwowy projekt korekcji oraz eksport do formatu
  Equalizer APO;
- graficzny interfejs użytkownika w C# z biblioteką Avalonia, prowadzący przez
  pomiar, generowanie, zastosowanie i porównanie;
- wielopoziomową weryfikację: testy jednostkowe, testy w jednorazowych
  maszynach wirtualnych oraz pomiary na żywym silniku audio i w
  pomieszczeniach rzeczywistych, w tym w komorze bezechowej.

Poza zakresem pozostały: korekcja fazy nadmiarowej (np. zwrotnic głośnikowych),
backend dla systemu macOS oraz podpisany cyfrowo sterownik instalowany bez
uprawnień administratora. Do tych tematów wraca rozdział 8.

## Układ pracy

Rozdział 2 przedstawia podstawy teoretyczne: akustykę pomieszczeń w zakresie
potrzebnym do zrozumienia problemu, filtry cyfrowe IIR i FIR, szybki splot oraz
metody pomiaru odpowiedzi impulsowej. Rozdział 3 zawiera przegląd istniejących
rozwiązań i porównanie ich z celem projektu. Rozdział 4 formułuje wymagania i
założenia projektowe, a rozdział 5 opisuje architekturę systemu. Rozdział 6
omawia implementację poszczególnych modułów, a rozdział 7 - metodykę i wyniki
weryfikacji, łącznie z defektami, które wykryły dopiero pomiary na żywo.
Rozdział 8 podsumowuje pracę i wskazuje kierunki dalszego rozwoju. W
załącznikach zebrano opis protokołu sterującego, formatu presetu i instrukcję
uruchomienia.
