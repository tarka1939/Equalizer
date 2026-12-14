# Testy na żywo z GUI — lista kontrolna operatora

*[English](../en/GUI_LIVE_TESTS.md) · Polski*

Zakładki **Measure & Test** i **EQ** w GUI uruchamiają z przycisków L2
(cyfrowy loopback) i L3 (pętla akustyczna) z
[`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md). Robią to tymi samymi narzędziami
Pythona co wiersz poleceń (`CurveGen/tools/livetest.py`, `loopback.py`,
`eq-curvegen`). Każdy werdykt, kryterium i wykres pochodzi z raportu JSON
narzędzia (`--json`). GUI samo niczego nie ocenia.

```
cd GUI
dotnet run
```

## Zasady bezpieczeństwa

GUI ich pilnuje, a `GUI.Tests` je utrwala:

- **Nic nie gra przy starcie.** Start nawet nie wypisuje urządzeń.
- **Nic nie gra bez kliknięcia i potwierdzenia.** Okno dialogowe podaje
  urządzenie, kanał, metodę, czas trwania i poziom. Anuluj nie odtwarza
  niczego.
- **Poziom.** Testy akustyczne zaczynają się od **−30 dBFS szczytu** za
  każdym otwarciem GUI, niezależnie od tego, czego użyto ostatnio. Suwak
  zatrzymuje się na −3 dBFS (−6 do 2026-12-14; podniesione, by ciche
  głośniki dało się zmierzyć sensownym poziomem), a `livetest.py` jeszcze raz
  odmawia wszystkiego powyżej −3 dBFS. Powyżej −20 dBFS potwierdzenie jest oznaczone jako głośne.
  Dla MLS i szumu poziom też jest szczytowy. Szum jest ciągły i brzmi głośniej
  niż sweep o tym samym szczycie.
- **Poziomy loopbacku są stałe dla każdego testu.** L2.1 działa przy
  −40 dBFS. L2.2 i L2.3 przy −26 dBFS. L2.4 działa przy **0 dBFS** i prosi
  najpierw o **odłączenie głośnika/wzmacniacza**.
- **Loopback gra przez to, co jest podłączone.** Loopback odbiera sygnał
  wewnątrz Windows, ale i tak gra przez DAC i wszystko, co jest do niego
  podłączone. W komorze oznacza to głośnik.
- **config.txt jest dotykany tylko w sesji testowej.**
  - **Start test session** kopiuje `config.txt` do `config.txt.pre-live-test`
    i zamienia `config.txt` na jedną linię `Include: live_test.txt`. Plik
    dołączany zaczyna jako bypass.
  - Każde Apply albo krok loopbacku zapisuje tylko `live_test.txt`, a potem
    czeka 3 s, aż Equalizer APO go przeładuje.
  - **End test session** przywraca oryginał.
  - **Zawsze naciśnij End test session przed wyjściem.**
- **Z eq-daemon albo Windows APO jako silnikiem config.txt jest obchodzony tak samo.**
  Start session uruchamia `eq-daemon` (po potwierdzeniu, które wymienia
  źródło i przetwornik) z obejściem i, jeśli Equalizer APO jest
  zainstalowany, robi kopię `config.txt` i kieruje go na pusty
  `live_test.txt`: Equalizer APO korektuje każde urządzenie, na którym jest
  zainstalowany, więc pozostawiony włączony profil korektował przetwornik
  demona dodatkowo, na wierzchu testowanej krzywej (wykryte w teście na
  żywo, 2026-12-12). **End test session** zatrzymuje demona i przywraca
  `config.txt`; zamknięcie GUI zatrzymuje tylko demona.
- **Cancel / stop** (prawy dolny róg) zabija działające narzędzie, a z nim
  odtwarzanie.

## Przed wyjazdem (w domu, po cichu)

1. `dotnet build GUI` powinien zgłosić 0 błędów. Potem uruchom
   `dotnet test GUI.Tests`.
2. `cd CurveGen` i `pytest tests/`. Wszystkie testy powinny przejść.
3. Otwórz GUI, potem **Measure & Test → 0. Setup**:
   - **Python**: `.venv\Scripts\python.exe` z repozytorium. GUI szuka
     `.venv` obok folderu `CurveGen`; ustaw ręcznie, jeśli leży gdzie
     indziej.
   - **CurveGen folder**: ten, który zawiera `tools\livetest.py`.
   - **Results folder**: domyślnie `Documents\SystemEqualizer\LiveTests`.
   - **Equalizer APO config folder**: odczytywany z rejestru, w przeciwnym
     razie `C:\Program Files\EqualizerAPO\config`.
   - Ustawienia są zapamiętywane w
     `%APPDATA%\SystemEqualizer\livetest-settings.json`. Poziom nigdy nie jest
     zapamiętywany.
4. Skopiuj na laptopa plik kalibracji mikrofonu pomiarowego.

## W komorze

| # | Krok | Przycisk | Na co patrzeć |
|---|---|---|---|
| 1 | Urządzenia | **Refresh devices** (nic nie gra) | Wybierz urządzenie odtwarzające (DAC), mikrofon i urządzenie loopbacku. Pokazane są częstotliwości miksu; wyjście i mikrofon powinny mieć te same. |
| 2 | Silnik i sesja | Engine under test, potem **Start test session** | Status pokazuje `live_test.txt: bypass` (eq-daemon: działa, obejście, a Equalizer APO obejście). Wybierany najpierw, bo kontrola poziomu i każdy pomiar grają przez niego. |
| 3 | Kalibracja mikrofonu | **...** obok *Mic calibration* | Status pokazuje liczbę punktów. Komora bezechowa usuwa pomieszczenie, a nie mikrofon: bez kalibracji wynik koryguje mikrofon + głośnik. |
| 4 | Poziom | Suwak na −30, potem **Level check** | Szczyt i SNR, poziom w czasie i widmo tego, co słyszał mikrofon (sweep na tle ciszy przed nim). Podnoś poziom małymi krokami, tylko jeśli SNR jest słaby. Najpierw sprawdź wzmocnienie wzmacniacza. |
| 5 | L3.1 Przed | Kanał *L then R* (*L, R, RL, RR* w interfejsie 4-kanałowym), nagrania 3, **Measure BEFORE** | Powtarzalność PASS: rozrzut ≤ 0,1 dB powyżej 100 Hz. Przestaw mikrofon, gdy GUI o to poprosi. Każde nagranie zaczyna się od 2 s ciszy (zachowaj ciszę): raport pokazuje widmo każdego nagrania na jej tle, stosunek sygnał-szum dla każdego nagrania i odpowiedź impulsową; poniżej 10 dB SNR jest martwa strefa, której auto-EQ nie koryguje. **Silence (s)** i **Noise threshold (dB SNR)** nad przyciskiem ustawiają jedno i drugie (0 = bez martwych stref); próg stosują też Generate curve i auto-EQ w karcie EQ. |
| 6 | (opcjonalnie) Metody | **Compare methods**: sweep / MLS / szum | Nałożenie, różnica od sweepu, widmo każdej metody przy mikrofonie na tle jej ciszy i koherencja dla szumu. Tylko informacyjnie: bez progu zaliczenia. |
| 7 | Krzywa | Tryb **Parametric filters** (domyślny), **Correct: Whole range**, **Generate curve + predicted response** | Wykres przewidywany i RMS. Dla L3.2 i L3.4 uruchom to też raz w trybie **Graphic**. **Correct** ma domyślnie 20-300 Hz (poniżej obszaru przejściowego pomieszczenia); kryteria L3 oceniają 125 Hz-16 kHz, więc naciśnij dla nich **Whole range**. **Hybrid**, **FIR** i **Inverse** to tryby FIR z zakładki EQ (`autoeq`); dopasowują jedną krzywą, więc potrzebują jednego kanału 'before'. Opcjonalnie: **Target / house curve file** (linie `Hz dB`) zamiast płaskiej; przewidywanie, auto-EQ w zakładce EQ i porównanie AFTER mierzą wtedy odchylenie od niej, a Harman jest pomijany. Pod **Harman target** jest suwak **Blend**: 0 = płaska, 1 = pełna krzywa Harmana dla pomieszczenia (domyślnie od 2026-12-10; wcześniej GUI wysyłało domyślne 0,5 eq-curvegen, nie pokazując tego). Przewidywanie i porównanie AFTER wciąż oceniają krzywą Harmana względem płaskiej. |
| 8 | Zastosowanie | **Apply curve** (sekcja 6, pod Generate curve) | *Applied now: curve ...*. **Take the curve off (bypass)** obok zdejmuje krzywą, a sesja trwa dalej (odsłuch A/B, nowe 'before'); Start test session tylko rozpoczyna sesję, od razu w obejściu. |
| 9 | Kontrola L2.2 (opcjonalnie) | **Generated curve** (wiersz loopbacku) | Maks. błąd ≤ 0,25 dB: krzywa naprawdę jest w torze audio. |
| 10 | L3.2–L3.5 Po | **Measure AFTER + compare** | Tabela kryteriów. L3.4 porównuje z ostatnim wynikiem graficznym, więc najpierw wykonaj kroki 7–10 w trybie graficznym. |
| 11 | Zakładka EQ (opcjonalnie) | zob. niżej | Dostrajanie na ucho na wierzchu auto-EQ. |
| 12 | Koniec | **End test session** | Status mówi, że sesja jest nieaktywna. |

Przyciski loopbacku (L2.1–L2.4) też potrzebują sesji testowej. L2.3n to
kontrola negatywna i **ma nie przejść**.

## Silnik pod testem: Equalizer APO albo eq-daemon

**Measure & Test → 2. Engine under test and test session** wybiera, czym krzywa jest
stosowana ([`LIVE_TEST_PLAN.md`](LIVE_TEST_PLAN.md) L7 dla eq-daemon).
eq-daemon jest domyślny od 2026-12-04; plik ustawień zapisany wcześniej
zachowuje silnik, który wskazuje.

| | Equalizer APO | eq-daemon |
|---|---|---|
| Dokąd idzie krzywa | `live_test.txt` (przez `config.txt` sesji) | przez potok nazwany, jako preset w wersji 2 zapisany obok konfiguracji |
| Urządzenie wyjściowe (krok 1) | przetwornik | **źródło** demona: to, co tam gra, jest korektowane. Urządzenie, którego nikt nie słucha, najlepiej wirtualny kabel |
| Przetwornik | urządzenie wyjściowe | **eq-daemon renders to** (musi się różnić od urządzenia wyjściowego) |
| Start session | kopia `config.txt`, include z obejściem | uruchamia `eq-daemon` z obejściem, czeka, aż zgłosi `running`; Equalizer APO, jeśli zainstalowany, w obejściu jak w drugiej kolumnie |
| Bypass / Apply | przepisuje `live_test.txt` | `set_enabled false` / preset, potem `set_enabled true` |
| Kontrola loopbackiem | nagrywa loopback przetwornika | gra na źródło, nagrywa loopback przetwornika, ocenia go względem presetu; nagranie z underrunem albo overrunem jest powtarzane |
| End test session | przywraca `config.txt` | zatrzymuje `eq-daemon` (demon, którego nie uruchomił, działa dalej z zapisaną krzywą) i przywraca `config.txt` |

- **Windows APO** (od 2026-12-14) to trzeci silnik: `Equalizer.dll` z tego
  repozytorium, zainstalowany na urządzeniu wyjściowym przez
  `installer\install_apo.ps1`. Start session kopiuje jego preset
  (`%ProgramData%\SystemEqualizer\apo_preset.json`) do
  `apo_preset.json.pre-live-test` (albo zapisuje, że go nie było) i zapisuje
  płaski; Apply zapisuje preset krzywej w wersji 2 (FIR o innej
  częstotliwości niż częstotliwość miksu urządzenia jest odrzucany, bo APO by
  go odrzuciło); End test session przywraca oryginał, a ostatni preset sesji
  zostawia w folderze przebiegu `winapo-session-end`. Equalizer APO też jest
  na czas sesji w obejściu: instalator zajmuje tylko slot strumienia, więc
  Equalizer APO działa dalej w pozostałych. Loopback: L2.1 (płasko) i
  zastosowana krzywa, oceniana względem jej presetu; pozostałe kontrole L2
  sprawdzają składnię Equalizer APO.
- **Buffer (ms)** to docelowe opóźnienie demona między dwoma zegarami
  (domyślnie 40). Zwiększ je, jeśli w logu rosną `underruns`.
- Rozwijany **eq-daemon log** pokazuje, co wypisał: urządzenia,
  częstotliwość, odmowy.
- Zmiana silnika w trakcie sesji najpierw pyta o jej zakończenie
  (zatrzymanie demona, przywrócenie `config.txt`), potem przełącza; po
  odmowie nic się nie zmienia. Wcześniej była odrzucana, a lista pokazywała
  już nowy silnik.
- **Apply to eq-daemon** z karty EQ wysyła do tego samego demona, włącza
  jego EQ, a w sesji demona staje się krzywą, z którą porównuje **Measure
  AFTER**.
- Każda krzywa zastosowana w eq-daemon (tutaj albo z karty EQ) jest też
  zapisywana jako `daemon_preset.json` obok ustawień GUI
  (`%APPDATA%\SystemEqualizer\`): to krzywa, z którą demon wystartuje
  następnym razem.
- **Start eq-daemon at sign-in** po potwierdzeniu dodaje jedną wartość do
  klucza Run użytkownika: przy każdym logowaniu demon korektuje urządzenie
  wyjściowe na przetwornik wybrany wyżej, z zapisaną krzywą, z logiem w
  `eq-daemon.log` obok niej. Odznacz, by ją usunąć. Żeby cokolwiek było
  słychać, urządzenie wyjściowe (wirtualny kabel) musi zostać domyślnym
  wyjściem Windows.
- Jeśli po naciśnięciu **Start test session** demon już działa
  (uruchomiony przy logowaniu), sesja pyta, czy go użyć, zamiast
  uruchamiać drugi: na czas pomiarów jest w obejściu, a **End test session** oddaje
  go z zapisaną krzywą, nadal działającego. Jego trasy nie da się z niego
  odczytać, więc upewnij się, że to ta wybrana wyżej.

## Zakładka EQ

Zakładka EQ ma cztery warstwy sumowane w jedną konfigurację Equalizer APO.
Niczego nie odtwarza.

- **Warstwa 1: Auto-EQ.**
  - Wybierz pomiar „przed” albo wskaż plik WAV, potem naciśnij
    **Auto-EQ from this IR**.
  - Filtry są tylko do odczytu. Każdy ma pole włącz/wyłącz.
  - Ponowne dopasowanie zastępuje tylko tę warstwę.
  - **Mode** wybiera, jak budowana jest korekcja. **Parametric filters** to
    ustawienie domyślne. **Hybrid** dopasowuje najwyżej cztery szerokie
    dzwony, a mody pomieszczenia kładzie w FIR. **FIR** nie używa filtrów:
    cała korekcja jako jeden FIR, dopasowany w 1/12 oktawy, z pominięciem
    wąskich notchy. **Inverse** też nie używa filtrów: zmierzona odpowiedź
    odwrócona względem celu w 1/24 oktawy, z wypełnieniem każdego dołka; z
    **Fit to: none (raw response)** podąża za niewygładzoną odpowiedzią, co
    pokazuje, dlaczego pozostałe wygładzają. Każdy tryb pomija martwe strefy
    głośnika, trzyma podbicia w granicach maksymalnego wzmocnienia, a jego
    preamp bierze największe. W trzech trybach FIR filtr sięga do **FIR up
    to (Hz, 0 = all)**, a Equalizer APO dostaje go jako linię `GraphicEQ`.
    Przed zostawieniem trybu zmierz AFTER (krok 10) z nim i z domyślnym
    dopasowaniem.
  - **Correct**: dwa suwaki (częstotliwość w skali logarytmicznej) na
    jedyny zakres, który auto-EQ koryguje; poza nim dźwięk zostaje na 0 dB
    i żaden filtr nie wychodzi za krawędzie. Domyślnie 20-300 Hz, poniżej
    obszaru przejściowego pomieszczenia (Toole, wyd. 3 12.2.3 / 13.2.3),
    gdzie pomiar jednym mikrofonem da się korygować; **Whole range** ustawia
    20 Hz-20 kHz. Dwa pola liczbowe obok suwaków ustawiają każdy koniec z
    dokładnością do herca; wpisana wartość zostaje taka, jak wpisano, chyba
    że zbliży się do drugiego końca bardziej niż o oktawę. Te same suwaki i
    pola są w Measure & Test. **Filters** to największa liczba filtrów
    trybów parametric i hybrid (1-30); wybór trybu ustawia wartość domyślną
    tego trybu (20 albo 4), a **Filters (at most)** w Measure & Test robi
    to samo tam (`autoeq --filters`). To górna granica: wraca mniej
    filtrów, gdy kolejny nie poprawiłby dopasowania.
  - **Skip notches (dB, 0 = off)**, tryby FIR i inverse: dołek co najmniej
    tak głęboki względem otoczenia i nie szerszy niż 1/3 oktawy (zwykle
    znoszenie się ścieżek, którego podbicie nie wypełni) zostaje pominięty.
    Domyślnie 6 w trybie FIR, 0 w trybie inverse.
  - Wykresy zacieniają to, czego auto-EQ nie rusza: na szaro martwe strefy
    (opadanie głośnika i miejsca, gdzie pomiar był poniżej progu szumu), na
    bursztynowo pominięty notch.
  - **Fit to** ustala, jak dokładnie dopasowanie podąża za pomiarem: od 1/3
    do 1/48 oktawy, zmienne (1/48 w basie, 1/3 powyżej 10 kHz) albo none
    (surowa odpowiedź). Domyślnie 1/3 dla parametrycznego, 1/12 dla hybrid
    i FIR oraz 1/24 dla inverse. Drobniejsze podąża za węższymi dołkami i szczytami; preamp
    rośnie z tym, co podbija.
- **Warstwa 2: Korektor graficzny.**
  - Pasma ISO, 10, 15 lub 31 (domyślnie 31). Każdy suwak obejmuje ±12 dB.
  - Zmiana zestawu pasm zachowuje kształt krzywej. **Flat** zeruje warstwę.
- **Warstwa 3: Parametryczny EQ użytkownika.**
  - Wiersze filtrów z Fc, Q, wzmocnieniem i nachyleniem: PK, LSC / HSC
    (półka według środka i Q), LS / HS (półka według narożnika i nachylenia,
    do 12 dB/okt.), LP / HP (12 dB/okt. z Q albo 24 / 36 / 48 dB/okt.
    Butterwortha), BP, NO, AP. Pole, którego typ nie używa, jest wyszarzone.
  - **Add filter** i **Remove** zmieniają listę.
  - **Import Equalizer APO / REW file...** dodaje filtry konfiguracji albo
    eksportu filtrów z REW do tej listy, a jej `GraphicEQ` do warstwy krzywej
    (`eq-curvegen import`). Przy pliku z innym EQ dla każdego kanału pyta,
    czy wziąć lewy (L), czy prawy (R). Nic nie jest stosowane ani
    odtwarzane; plik, którego nie da się pomieścić, jest odrzucany w całości
    z powodem w podsumowaniu, a projekt zostaje bez zmian.
- **Warstwa 4: Krzywa.**
  - Punkty częstotliwość / wzmocnienie; między nimi odcinki proste na osi
    log-częstotliwości, poza końcami wartość trzymana. ±30 dB.
  - **Add point** i **Remove** edytują tu do 64 punktów.
    **Import 'Hz dB' file...** zastępuje krzywą plikiem tekstowym w stylu
    REW (czyta go CurveGen; dłuższe pliki są przerzedzane do 2000 punktów i
    pokazywane tylko jako liczba). **Clear** opróżnia warstwę.
  - Equalizer APO dostaje ją jako linię `GraphicEQ`; eq-daemon jako
    minimalnofazowy FIR z 16384 współczynnikami, zaprojektowany dla
    częstotliwości próbkowania projektu.
- **Preamp.** Auto (minus największe podbicie sumy) albo stała wartość.

Po każdej edycji GUI zapisuje projekt i ok. 0,5 s później uruchamia
`eq-curvegen layers`. Wykres i pokazany tekst konfiguracji to dokładnie to,
co zostałoby zapisane. **Apply to Equalizer APO** potrzebuje sesji testowej,
renderuje do numerowanego folderu przebiegu `eq-apply`, prosi o
potwierdzenie i zapisuje `live_test.txt`. **Measure AFTER + compare** ocenia
potem tę konfigurację.

**Apply to eq-daemon** wysyła ten sam łańcuch warstw do własnego demona
projektu, jako listę filtrów. Renderuje do numerowanego folderu przebiegu
`eq-daemon` z presetem w wersji 2 (`engine.json`), prosi o potwierdzenie,
potem wysyła `set_preamp`, `set_filters` i `set_fir` (warstwa krzywej) albo
`clear_fir`, i odczytuje `get_state`, żeby sprawdzić, że demon je przyjął.
Jeśli jest krzywa, najpierw sprawdza częstotliwość próbkowania demona. Gdy
różni się od częstotliwości projektu, niczego nie wysyła i o tym informuje,
bo FIR byłby tam błędny. Niczego w Equalizer APO nie dotyka. Demon nie
ma jeszcze IPC na Windows, więc tam przycisk tylko o tym informuje.

**Apply to Windows APO** daje ten sam łańcuch własnemu APO repozytorium
(`Equalizer.dll`, `ARCHITECTURE.md` §3). Renderuje do numerowanego folderu
przebiegu `eq-winapo` z tym samym presetem w wersji 2, prosi o
potwierdzenie, potem kładzie go w
`%ProgramData%\SystemEqualizer\apo_preset.json` (przez plik `.part` i
zmianę nazwy), skąd APO podchwyci go w około sekundę. Zasady:

- Plik, który już tam jest, najpierw trafia do folderu przebiegu
  (`apo_preset.previous.json`), nigdy nie jest usuwany.
- Z warstwą krzywej (FIR) częstotliwość miksu wybranego wyjścia musi być
  znana (**Refresh devices**) i równa częstotliwości projektu. Inaczej nic
  nie jest zapisywane: APO odrzuciłoby FIR i grało wbudowaną krzywą.
- Potwierdzenie mówi, gdy `Equalizer.dll` nie ma w katalogu APO (tylko
  odczyt). Plik nic nie robi, dopóki APO nie zostanie zarejestrowane na
  urządzeniu (`LIVE_TEST_PLAN.md` L4).
- Plików Equalizer APO nie dotyka.

**APO: built-in curve** przenosi ten plik do nowego folderu przebiegu
`eq-winapo-off`, po potwierdzeniu, więc APO znów gra wbudowaną krzywą.

Pliki projektu:

- Projekt utworzony tutaj leży w `<sesja>\eq\project.json`.
- **Open project...** edytuje w miejscu inny plik projektu.
- Nieznane klucze są zachowywane. Własne klucze GUI trafiają pod `"gui"`.

## Wyniki

- Pierwszy przebieg po starcie GUI i **New session** tworzą folder sesji ze
  znacznikiem czasu w folderze wyników.
- Każdy przebieg dostaje numerowany podfolder z plikami WAV, konfiguracjami,
  `report.json`, `run.json` (wiersz poleceń, kod wyjścia, werdykt) i
  `log.txt` (stdout i stderr).
- **Każde nagranie zachowuje swoje sygnały, nie tylko odpowiedź impulsową:**
  `<nagranie>.played.wav` (dokładnie to, co wysłano na wyjście, wszystkie
  kanały: cisza, sygnał testowy na swoim poziomie, ewentualny pre-EQ) i
  `<nagranie>.recorded.wav` (surowe wejście z kanału mikrofonu). 32-bitowy float, więc nagranie da się przeanalizować ponownie
  bez odtwarzania. Kontrola poziomu zapisuje `level.played.wav` /
  `level.recorded.wav`; kontrola loopbackiem `loopback.played.wav` i
  `loopback_take<n>.recorded.wav` dla każdego nagrania, także odrzuconych
  (`recorded` w raporcie to to, które oceniono). Przy 48 kHz nagranie to
  około 0,2 MB na sekundę.
- **Open past session...** wczytuje z powrotem wykresy i werdykty każdego
  przebiegu.
- **Export PNG** zapisuje wykresy wybranego przebiegu do jego folderu, a
  **Folder** otwiera ten folder.
- Gdy narzędzie zawiedzie, koniec jego stderr jest pokazany w podsumowaniu, a
  pełne wyjście jest w `log.txt`.

## Znane ograniczenia

- **Generowanie krzywej używa nagrania 1** z pomiaru „przed”.
- **Pliki kalibracji mikrofonu** są czytane jako pary częstotliwość/dB.
  Przecinki liczą się jako separatory, a linia nagłówka z czułością jest
  ignorowana.
- **Próg L3.2 (1,61 dB) to bazowa wartość pomieszczenia z przebiegu 1.** W
  komorze bezechowej może niewiele znaczyć, więc czytaj liczby, a nie tylko
  werdykt.
- **Kryteria „powyżej 100 Hz”** zakładają, że komora jest bezechowa do
  100 Hz. Sprawdź dolną częstotliwość graniczną komory.
- **Werdykt loopbacku nie przechodzi też, gdy poziom tła przed sygnałem jest
  powyżej −90 dBFS.** Zaszumiony DAC może oblać L2 tylko z tego powodu.
