# PRZEGLĄD ISTNIEJĄCYCH ROZWIĄZAŃ

Przegląd obejmuje narzędzia, za pomocą których użytkownik komputera może dziś
zmierzyć tor odsłuchowy i go skorygować. Podzielono je na trzy grupy: programy
stosujące korekcję w całym systemie, programy wyznaczające ją oraz rozwiązania
łączące oba zadania.

## Korektory systemowe

**Equalizer APO** [@eqapo; @eqapo_config] jest korektorem systemowym dla Windows
o otwartym kodzie. Ma postać obiektu przetwarzania dźwięku (*Audio Processing
Object*, APO), czyli biblioteki, którą silnik dźwięku Windows wczytuje i której
przekazuje próbki odtwarzane na wybranym urządzeniu. Konfiguracja jest plikiem
tekstowym (`config.txt`), a jej najważniejsze polecenia to:

- `Preamp` - wspólne wzmocnienie lub tłumienie przed filtrami (dalej:
  wzmocnienie wstępne lub *preamp*);
- `Filter` - sekcja dwukwadratowa jednego z typów opisanych w podrozdziale 2.4,
  m.in. filtr szczytowy (PK), półki (LSC, HSC), filtr dolno- i górnoprzepustowy
  (LP, HP);
- `GraphicEQ` - dowolna krzywa wzmocnienia zadana punktami, realizowana jako
  minimalnofazowy filtr FIR;
- `Convolution` - splot z odpowiedzią impulsową z pliku WAV;
- `Channel` i `Include` - ograniczenie kolejnych poleceń do wybranych kanałów
  oraz dołączenie innego pliku.

Program stosuje podaną korekcję, ale nie wykonuje pomiarów i nie wyznacza filtrów.

**Easy Effects** [@easyeffects] jest zestawem efektów dźwiękowych dla aplikacji
korzystających z PipeWire, serwera dźwięku w systemie Linux; zawiera m.in.
korektor parametryczny i splot. **CamillaDSP** [@camilladsp] jest silnikiem
filtrów IIR i FIR dla systemów Linux, Windows i macOS, przenoszącym dźwięk z
urządzenia źródłowego do docelowego. Konfiguruje się go plikiem w formacie YAML
(tekstowy zapis struktur danych), a w czasie pracy steruje się nim przez
połączenie sieciowe typu WebSocket. Oba narzędzia stosują filtry, natomiast
pomiar i projektowanie korekcji pozostawiają innym programom.

## Programy wyznaczające korekcję

**Room EQ Wizard (REW)** [@rew] jest bezpłatnym programem do pomiarów
akustycznych o zamkniętym kodzie. Mierzy sweepem odpowiedź impulsową, wyświetla
charakterystyki, wykresy kaskadowe (widmo wygasającego dźwięku w kolejnych
chwilach) i czasy pogłosu, a jego moduł EQ dobiera filtry parametryczne i zapisuje
je m.in. w formacie Equalizer APO. Program nie stosuje jednak korekcji do dźwięku
systemu: sprawdzenie jej efektu wymaga przeniesienia pliku do korektora,
ponownego pomiaru i porównania. Czynności te można częściowo zautomatyzować przez
interfejs programowy REW, przy czym automatyczne wykonywanie pomiarów wymaga
płatnego rozszerzenia [@rew_api].

**AutoEq** [@autoeq] wyznacza korekcję słuchawek na podstawie opublikowanych
pomiarów i krzywych docelowych. Zawiera algorytm dobierający filtry
parametryczne (w dalszej części pracy algorytm taki nazywany jest solverem), ale
dotyczy słuchawek, a nie pomieszczeń, i nie wykonuje własnych pomiarów.

## Rozwiązania zintegrowane

**Dirac Live** [@dirac] obejmuje pomiar w kilku punktach pomieszczenia za pomocą
mikrofonu pomiarowego, projekt filtrów korygujących zarówno charakterystykę
amplitudową, jak i odpowiedź w dziedzinie czasu, oraz ich zastosowanie w
urządzeniu (np. amplitunerze) albo w programie działającym na komputerze. Jest to
rozwiązanie komercyjne o zamkniętym kodzie: działania algorytmu nie da się
sprawdzić ani zmienić, a korzystanie wymaga licencji lub urządzenia, które ją
zawiera.

## Porównanie i wnioski

Tabela 3.1 zestawia omówione narzędzia pod względem kolejnych kroków pętli
korekcji. Określenie „nie” oznacza, że program nie ma danej funkcji, a „b.d.” - że
nie potwierdzono jej w przejrzanych materiałach.

| Narzędzie | Pomiar toru | Wyznaczanie korekcji | Przetwarzanie dźwięku całego systemu | Ponowny pomiar i porównanie z przewidywaniem | Dostępność |
|---------|----------|----------|----------|----------|---------|
| Equalizer APO | nie | nie | Windows | nie | otwarty kod |
| Easy Effects | nie | nie | Linux | nie | otwarty kod |
| CamillaDSP | nie | nie | Linux, Windows, macOS | nie | otwarty kod |
| REW | tak | tak | nie | ręcznie | bezpłatny, kod zamknięty |
| AutoEq | nie | tak, dla słuchawek | nie | nie | otwarty kod |
| Dirac Live | tak, w kilku punktach | tak, także w dziedzinie czasu | tak | b.d. | płatny, kod zamknięty |
| Niniejszy projekt | tak, w jednym punkcie | tak, tylko charakterystyka amplitudowa | Windows, Linux | tak | kod publicznie dostępny |

: Tabela 3.1. Omówione narzędzia a kroki pętli korekcji

Żadne z omówionych bezpłatnych narzędzi nie łączy pomiaru, wyznaczenia korekcji,
jej zastosowania i weryfikacji. Tę lukę ma wypełnić projekt. Dirac Live realizuje
całą pętlę i w dwóch sprawach obejmuje więcej: uśrednia pomiary z kilku punktów
oraz koryguje przebieg czasowy odpowiedzi; projekt ogranicza się do jednego
punktu i charakterystyki amplitudowej, co uzasadniono w podrozdziałach 2.2.3 i 4.3.

Projekt nie zastępuje programów Equalizer APO i REW, lecz z nimi współpracuje:
wyznaczona korekcja może zostać zapisana w formacie Equalizer APO, a
konfiguracje tego programu i filtry wyeksportowane z REW można wczytać. Własne
silniki działają także bez Equalizer APO i w systemie Linux.
