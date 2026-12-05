# PRZEGLĄD ISTNIEJĄCYCH ROZWIĄZAŃ

## Korektory systemowe

**Equalizer APO** [@eqapo; @eqapo_config] jest otwartym korektorem systemowym
dla Windows, zrealizowanym jako obiekt Audio Processing Object wstawiany w łańcuch
przetwarzania wybranego urządzenia. Konfiguracja jest plikiem tekstowym
(`config.txt`) z poleceniami `Preamp`, `Filter` (osiem typów sekcji
dwukwadratowych, m.in. PK, LSC, HSC, LP, HP), `GraphicEQ` (dowolna krzywa
realizowana jako minimalnofazowy filtr FIR), `Convolution` (splot z plikiem
WAV), `Channel` (zawężenie do kanałów) i `Include` (dołączenie innego pliku).
Equalizer APO jest dojrzały i powszechnie używany, ale niczego nie mierzy, a
jego format ma nieoczywiste reguły - na przykład częstotliwość zapisana z
dokładnie trzema cyframi po kropce jest interpretowana jako liczba z
separatorem tysięcy (rozdział 7). W projekcie Equalizer APO pełni dwie role:
jest jednym z silników, do których eksportowana jest korekcja, i niezależnym
wzorcem do weryfikacji krzywych.

**Easy Effects** [@easyeffects] jest zestawem efektów dla aplikacji
korzystających z PipeWire w systemie Linux, z korektorem parametrycznym i
splotem. **CamillaDSP** [@camilladsp] jest wieloplatformowym silnikiem IIR/FIR
sterowanym plikiem YAML i protokołem websocket, popularnym w systemach
audio opartych na komputerach jednopłytkowych. Oba narzędzia stosują filtry,
ale pomiar i projektowanie korekcji pozostawiają innym programom.

## Programy pomiarowe

**Room EQ Wizard (REW)** [@rew] jest de facto standardem amatorskich pomiarów
akustycznych: mierzy sweepem odpowiedź impulsową, wyświetla charakterystyki,
wodospady i czasy pogłosu, a moduł EQ automatycznie dobiera filtry
parametryczne i eksportuje je m.in. do formatu Equalizer APO. Korekcja nie
jest jednak stosowana przez sam program, a sprawdzenie jej efektu wymaga
ręcznego przeniesienia pliku, ponownego pomiaru i porównania. Projekt
importuje eksport filtrów z REW, więc oba narzędzia mogą współpracować.

**AutoEq** [@autoeq] automatycznie wyznacza korekcję słuchawek na podstawie
opublikowanych pomiarów i krzywych docelowych. Zawiera dopracowany solver
filtrów parametrycznych, ale dotyczy słuchawek, a nie pomieszczeń, i nie
wykonuje własnych pomiarów.

## Rozwiązania zintegrowane

**Dirac Live** [@dirac] i podobne systemy wbudowane w amplitunery kina
domowego realizują całą pętlę: pomiar w kilku punktach z dołączonym,
skalibrowanym mikrofonem, projekt filtrów (w tym korekcję fazy) i ich
zastosowanie w urządzeniu. Są to jednak rozwiązania komercyjne, zamknięte i
związane z konkretnym sprzętem lub licencją.

## Porównanie i wnioski

Tabela 3.1 zestawia omówione narzędzia z cechami wymaganymi w tym projekcie.

| Cecha | Equalizer APO | Easy Effects / CamillaDSP | REW | Dirac Live | Projekt |
|----------------|-----------|-----------|-----------|-----------|------------|
| pomiar odpowiedzi impulsowej | nie | nie | tak | tak | tak (3 metody) |
| automatyczne generowanie korekcji | nie | nie | tak | tak | tak |
| przetwarzanie dźwięku całego systemu | tak (Windows) | tak (Linux / różne) | nie | tak (urządzenie) | tak (Windows, Linux) |
| weryfikacja ponownym pomiarem i przewidywanie | nie | nie | ręcznie | tak | tak, automatycznie |
| otwarty kod, bez specjalnego sprzętu | tak | tak | bezpłatny, zamknięty | nie | tak |
| sterowanie programowe (IPC) | plik | plik / websocket | - | - | JSON przez gniazdo / potok |

: Tabela 3.1. Porównanie istniejących rozwiązań z celem projektu

Żadne z bezpłatnych narzędzi nie łączy pomiaru, generowania, zastosowania i
weryfikacji w jednej pętli. Projekt nie konkuruje z Equalizer APO ani z REW,
lecz z nimi współpracuje: korekcja może trafić do Equalizer APO, a
konfiguracje i eksporty REW można wczytać. Własne silniki projektu (APO i demon)
pozwalają natomiast zamknąć pętlę także tam, gdzie Equalizer APO nie jest
zainstalowany, oraz w systemie Linux.
