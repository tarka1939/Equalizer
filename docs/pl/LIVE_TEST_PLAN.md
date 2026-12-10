# Plan testów w środowisku na żywo

*[English](../en/LIVE_TEST_PLAN.md) · Polski*

Jak zweryfikować System Equalizer **na stosie audio prawdziwej maszyny** —
działającym silniku audio Windows, prawdziwych urządzeniach, prawdziwych APO
— a nie w testach jednostkowych. [`TEST_PLAN.md`](TEST_PLAN.md) dowodzi, że
kod się buduje, a matematyka jest poprawna; ten plan dowodzi, że
*zainstalowany system* robi to, co mówi ta matematyka.

Maszynę, dla której to napisano, opisuje [§1](#1-testowany-system). Wyniki
wykonania trafiają do [`TEST_RESULTS.md`](TEST_RESULTS.md) (od przebiegu 2).

---

## 0. Strategia

**Najpierw cyfrowo, potem akustycznie.** Każdy etap przetwarzania jest
najpierw sprawdzany pomiarem **loopback**: odtwórz sweep na urządzenie,
nagraj jego loopback WASAPI (miks *po* jego APO), podziel jedno widmo przez
drugie. Na ścieżce cyfrowej jest to dokładne — układ pomiarowy jest
przezroczysty do 0,000 dB (L2.1) — więc krzywą w działającym silniku można
rozliczać z **±0,25 dB**, łącznie z jej Preamp. Dopiero gdy etap jest
cyfrowo udowodniony, ocenia go pomiar akustyczny (w najlepszym razie ±1 dB,
z mikrofonem i pomieszczeniem). To oddziela pytanie „czy w torze audio jest
właściwa krzywa?” od „czy ta krzywa naprawia pomieszczenie?”, czego
przebieg 1 nie potrafił rozdzielić.

Loopback WASAPI to **nie** sprzętowa pętla ani wejście „Miks stereo”, i
urządzenie go nie potrzebuje. Silnik audio Windows oferuje go na każdym
urządzeniu odtwarzającym, łącznie z DAC-ami USB: klient otwiera urządzenie
*odtwarzające* z `AUDCLNT_STREAMFLAGS_LOOPBACK` i dostaje kopię próbek, które
silnik zaraz przekaże sterownikowi. To wyznacza, co widzi, a czego nie. Widzi
wszystko wewnątrz silnika, gdzie działają zarówno Equalizer APO, jak i APO z
tego repozytorium. Nie widzi niczego za sterownikiem: własnego DSP
urządzenia, jego DAC-a, stopnia analogowego, głośników, pomieszczenia. To
należy do L3. To, że odczep jest za APO, pokazuje na tej maszynie L2.1b; L2.2
to bezpośrednia kontrola dla Equalizer APO.

Narzędzie: [`CurveGen/tools/loopback.py`](../../CurveGen/tools/loopback.py).

**Kto co uruchamia.** Każdy krok ma oznaczenie:

- **[agent]** — bez uprawnień administratora, bez fizycznych czynności;
  może działać bez nadzoru.
- **[ty]** — wymaga uprawnień administratora, restartu, `sudo` albo rąk na
  sprzęcie.

**Zasady dla każdej fazy**

1. Zrób kopię zapasową przed zmianą czegokolwiek globalnego dla maszyny i
   znaj polecenie przywracające, zanim uruchomisz zmianę.
2. Testy cyfrowe nie potrzebują przetwornika. **Odłącz słuchawki/głośniki od
   DAC-a (albo wyłącz wzmacniacz) przy każdym kroku, który gra powyżej
   −26 dBFS.** DAC USB pozostaje widoczny bez niczego w gnieździe, a
   loopback jest przechwytywany przed DAC-iem.
3. Trzymaj inne dźwięki z dala od testowanego urządzenia; loopback nagrywa
   cały miks. `loopback.py` sygnalizuje poziom przed sygnałem powyżej
   −90 dBFS.
4. Modeluj z prawdziwą częstotliwością próbkowania urządzenia. Model
   48 kHz domyślnej krzywej repozytoryjnego APO różni się od tych samych
   filtrów działających przy 44,1 kHz o nawet **0,54 dB przy 13 kHz**
   (0,21 dB dla syntetycznej krzywej fazy 2) — więcej niż próg zaliczenia.
   `loopback.py` odczytuje częstotliwość miksu urządzenia i modeluje przy
   niej.

---

## 1. Testowany system

Stan zarejestrowany 2026-10-13 przez L0. Uruchamiaj L0 ponownie na początku
każdej sesji — GUID-y urządzeń, indeksy urządzeń i częstotliwości miksu
zmieniły się między przebiegiem 1 a tym stanem, choć w repozytorium nic się
nie zmieniło.

| Urządzenie | GUID | Częstotliwość miksu | Łańcuch APO | Rola |
|---|---|---|---|---|
| Głośniki (DC04U) — DAC USB iBasso | `{4c1a4f76-…-5c3bf75337a3}` | **44,1 kHz** | brak | **Testowane urządzenie** |
| Głośniki (Realtek(R) Audio) — domyślne wyjście | `{60fc3e98-…-c15c4bf559e1}` | 48 kHz | złożony: Nahimic SFX; Nahimic + `{0EAC8EA6…}` MFX; Nahimic + Realtek EFX | Wykluczone — zob. F6 |
| Zestaw mikrofonów (Realtek) | `{fb972bb4-…}` | 48 kHz | łańcuch przechwytywania Realtek | Mikrofon pomiarowy (L3) |

Kolumnę APO poprawiono 2026-11-11. Pierwsza wersja czytała
`{d3993a3f…},5/6/7`, które przechowują *tryby przetwarzania*
(`{C18E2F7E…}` to `AUDIO_SIGNALPROCESSINGMODE_DEFAULT`), a nie APO, więc
pokazywała na DC04U „domyślne APO Windows”, którego tam nigdy nie było.

**Ponowny odczyt 2026-11-11 (tylko do odczytu), przed uruchomieniami VM.**
DC04U znów pojawił się pod nowym GUID,
`{e65277d7-80ae-4c58-9cf9-143fa4f98ca6}`, i ma teraz Equalizer APO:
`{d04e05a6…},5` = EqualizerAPO Pre-Mix, `,7` = EqualizerAPO Post-Mix. Jest w
`EqualizerAPO\Child APOs`, a `DisableProtectedAudioDG` = 1. Połowa F3
dotycząca *podpięcia* wygląda więc na rozwiązaną na hoście. Komentarz
`# Device:` w `config.txt` nadal wymienia dwa inne urządzenia (sam Equalizer
APO go nie czyta). L2.2 na hoście nie zostało powtórzone, więc nie wykazano
jeszcze, że APO tam działa.

**Ponowny odczyt 2026-11-28 (przebieg 5).** Znów nowy GUID,
`{9178ae2c-b58a-44f5-b12b-67e2d0374366}`, 44,1 kHz, Equalizer APO na
`,5`/`,7`, `DisableProtectedAudioDG` = 1. L2.2–L2.4 przeszły potem na nim z
0,000 dB, więc Equalizer APO tam działa.

| Składnik | Stan |
|---|---|
| Equalizer APO | 1.4.2 zainstalowany. Podpięty **tylko** do `{ef214aba}` (słuchawki Realtek, *odłączone*). **Nie jest na żadnym aktywnym urządzeniu** — zob. F3. |
| Repozytoryjne APO (`{8E259F55…}`) | Niezarejestrowane; stary zastępczy CLSID też nie. Czysto. |
| WSL | Ubuntu 24.04, środowisko uruchomieniowe PipeWire 1.0.5. Bez kompilatora, cmake, pkg-config i `libpipewire-0.3-dev`. `sudo` wymaga hasła. **Nieużywany:** L5 działa zamiast tego w jednorazowej VM `eq-linux` (`vm.md`). |
| Python | 3.14 (`py -3.14`); `python` na `PATH` to zaślepka ze Store. |

---

## 2. Fazy

| Faza | Czego dowodzi | Kto uruchamia | Stan (2026-11-27) |
|---|---|---|---|
| L0 | Inwentaryzacja: co jest faktycznie zainstalowane i aktywne | agent | ✅ zrobione |
| L1 | Bramka offline — fazy 0–2 z `TEST_PLAN.md` | agent | ✅ zaliczone |
| L2.1 | Układ loopback jest przezroczysty na testowanym urządzeniu | agent | ✅ zaliczone, 0,000 dB |
| L2.1b | Charakterystyka domyślnego wyjścia (Realtek) | agent | ✅ zrobione — F6 |
| L2.2 | Equalizer APO dokładnie stosuje krzywą CurveGen | ty → agent | ✅ zaliczone w VM `eq-win`, 0,000 dB (`TEST_RESULTS.md`, przebieg 4); ✅ zaliczone na DC04U hosta, 0,000 dB (przebieg 5) |
| L2.3 | Konfiguracje parametryczne i osobne dla kanałów, w działającym silniku | agent | ✅ zaliczone w `eq-win`, 0,000 dB każda — po naprawie F20 (wcześniej cisza); tak samo na hoście (przebieg 5) |
| L2.4 | Automatyczny preamp zapobiega przesterowaniu w działającym silniku | agent + ty | ✅ zaliczone w `eq-win`, 0,135 dB przy pełnej skali — kryterium szczytu zastąpione (F22); host też 0,135 dB (przebieg 5) |
| L2.5 | `GraphicEQ:` (warstwa krzywej, auto-EQ jako FIR) w działającym silniku | agent, w VM `eq-win` | ⏳ kroki w zestawie `eqapo`, jeszcze nieuruchomione |
| L3 | Pętla akustyczna z obecnymi solverami | ty + agent | ⛔ po L2.2 (F1, F2, F4 naprawione) |
| L4 | **Repozytoryjny `Equalizer.dll` przetwarza dźwięk na żywo** | agent, w VM `eq-win` | ✅ zaliczone w `eq-win` z przestarzałym kluczem `,5`, 0,014 dB — po naprawie F15–F17 (przebieg 4); sam klucz złożony — nie załadowane; ✅ **zaliczone na DC04U hosta, 0,014 dB** (przebieg 6) |
| L5 | Demon linuksowy: pierwsza kompilacja, potem działający graf PipeWire | agent, w VM `eq-linux` | ✅ zaliczone — po naprawie F8–F10 (`TEST_RESULTS.md`, przebieg 3) |
| L6 | Smoke test GUI na Windows | agent | ⏳ |
| L7 | **eq-daemon na Windows** (WASAPI): przezroczystość, krzywa, FIR, dryf, powrót po awarii, przebieg w GUI | ty (trasa) → agent | ✅ L7.0-L7.4 zaliczone na wyjściu Realtek laptopa przez VB-CABLE: w 0,1 dB, bez zakłóceń przez 10 minut (`TEST_RESULTS.md`, przebieg 15); ✅ L7.0-L7.3 ponownie i L7.5 na iBasso DC04U, po poprawce (F27, przebieg 16); ⏳ L7.6 |

---

### L0 — Inwentaryzacja [agent]

Tylko do odczytu. Odpowiada na pytania: które urządzenia są aktywne, przy
jakiej częstotliwości, z którymi APO i gdzie jest podpięty Equalizer APO.

```powershell
$fx5 = "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},13"  # PKEY_CompositeFX_StreamEffectClsid (REG_MULTI_SZ)
$sfx = "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5"   # PKEY_FX_StreamEffectClsid (legacy)
# Not {d3993a3f…},5/6/7: those list processing modes, not APOs.
$fn  = "{a45c254e-df1c-4efd-8020-67d146a850e0},2"; $if = "{b3f8fa53-0004-438e-9003-51a46e139bfc},6"
$eq  = (Get-ChildItem "HKLM:\SOFTWARE\EqualizerAPO\Child APOs" -ErrorAction SilentlyContinue).PSChildName
Get-ChildItem "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render" | ForEach-Object {
  $p = Get-ItemProperty "$($_.PSPath)\Properties"; $f = Get-ItemProperty "$($_.PSPath)\FxProperties" -ErrorAction SilentlyContinue
  [PSCustomObject]@{ Guid=$_.PSChildName; State=(Get-ItemProperty $_.PSPath).DeviceState; Name="$($p.$fn) / $($p.$if)"
                     EqAPO=($eq -contains $_.PSChildName); CompositeSFX=($f.$fx5 -join '|'); LegacySFX=$f.$sfx }
} | Where-Object State -eq 1 | Format-Table -AutoSize
```

Potem częstotliwości, z narzędzia, które będzie ich używać:

```cmd
cd CurveGen\tools
..\..\.venv\Scripts\python.exe loopback.py --list
```

**Zapisz:** GUID i częstotliwość miksu testowanego urządzenia oraz to, czy
jest do niego podpięty Equalizer APO. Wiersz `EqAPO=True` dowodzi tylko, że
został tam *zainstalowany* — to L2.2 dowodzi, że *działa*.

### L1 — Bramka offline [agent]

Fazy 0–2 z `TEST_PLAN.md`, bez zmian. Nic poniżej nie ma sensu, jeśli to jest
czerwone. Obecne oczekiwane liczby: ctest **7/7**, cztery konfiguracje DLL,
**28** + **42** kontrole Windows, pytest **188 passed, 2 warnings**, GUI 0/0,
`eq-daemon --no-audio` odpowiada na swoim potoku (`build.ps1 -Test` to uruchamia), syntetyczna krzywa fazy 2
**−9,01 dB @ 125 Hz / +4,84 dB @ 2 kHz / preamp −4,07 dB**.

Wszystko poniżej wymaga `pip install soundcard sounddevice` w venv.

### L2 — Cyfrowa weryfikacja działającego silnika przez loopback

> **Ścieżka przez GUI.** Zakładka **Measure & Test**: **Start test session
> (bypass)**, potem wiersz loopbacku: **L2.1 bypass**, **L2.2 10-band**,
> **L2.3 parametric** / **per-channel** / **negative control**,
> **L2.4 full scale**. GUI:
>
> - zapisuje konfiguracje przez `livetest.py l2configs`;
> - wykonuje opisane niżej skopiowanie sesji i dołączenie;
> - zapisuje każdą konfigurację do `live_test.txt` i czeka 3 s;
> - uruchamia `loopback.py --expect` przy stałym poziomie danego testu (−40,
>   −26 i 0 dBFS, ostatni po potwierdzeniu „odłącz głośnik”);
> - rysuje jego raport JSON.
>
> Progi zaliczenia są takie jak niżej. Kroki operatora:
> [`GUI_LIVE_TESTS.md`](GUI_LIVE_TESTS.md).

#### L2.1 Przezroczystość układu pomiarowego [agent]

```cmd
..\..\.venv\Scripts\python.exe loopback.py --device DC04U --amp 0.01
```

**Zaliczone:** oba kanały płaskie w granicach 0,25 dB, przesunięcie ≈ 0,
poziom przed sygnałem poniżej −90 dBFS. Płaski wynik na urządzeniu, które
*powinno* być przetwarzane, oznacza, że APO nie działa — co samo w sobie
jest ustaleniem (zob. F3).

#### L2.1b Charakterystyka domyślnego wyjścia [agent, informacyjnie]

To samo polecenie z `--device Realtek`. To nie test zaliczony/niezaliczony;
zapisuje, co łańcuch producenta robi ze wszystkim, co gra przez urządzenie
domyślne, i pokazuje, że loopback odbiera sygnał *po* APO urządzenia
(inaczej niepłaski wynik byłby niemożliwy).

#### L2.2 Equalizer APO dokładnie stosuje krzywą CurveGen

Warunek wstępny **[ty]**: podepnij Equalizer APO do testowanego urządzenia —
uruchom `C:\Program Files\EqualizerAPO\Configurator.exe` jako administrator,
zaznacz **Głośniki (DC04U)** na karcie Playback devices, OK, **restart**.
Uruchom ponownie L0: wiersz DC04U powinien pokazywać `EqAPO=True`.

> Twój obecny `config.txt` dołącza `1060C.txt` (EQ słuchawkowy) dla każdego
> urządzenia. Gdy Equalizer APO będzie na DC04U, ten EQ zacznie tam działać —
> czego zapewne chcesz na co dzień, a czego nie oczekuje test. Sesja testowa
> podmienia `config.txt` i potem go przywraca.

Przygotowanie sesji **[agent, za Twoją zgodą]** — folder konfiguracji jest
zapisywalny przez użytkownika, nie trzeba uprawnień administratora:

```cmd
set EQ=C:\Program Files\EqualizerAPO\config
copy "%EQ%\config.txt" "%EQ%\config.txt.pre-live-test"
(echo # LIVE TEST SESSION -- original saved as config.txt.pre-live-test& echo Include: live_test.txt)> "%EQ%\config.txt"
```

Każdy test zapisuje potem testowaną konfigurację do `%EQ%\live_test.txt`
(Equalizer APO przeładowuje po zapisie) i ją mierzy. Najpierw syntetyczna
krzywa fazy 2:

```cmd
copy synthetic_config.txt "%EQ%\live_test.txt"
..\..\.venv\Scripts\python.exe loopback.py --device DC04U --expect synthetic_config.txt
```

**Zaliczone:** maks. |błąd| ≤ 0,25 dB na obu kanałach, przesunięcie w
granicach ±0,05 dB (linia Preamp jest częścią oczekiwania, więc zły preamp
pokazuje się jako przesunięcie).

**Przywróć po zakończeniu sesji:**

```cmd
copy /y "%EQ%\config.txt.pre-live-test" "%EQ%\config.txt"
```

**Ten krok sprawdza też hipotezę o dawnych awariach APO (F5).** Ta wersja
Equalizer APO podpina się przez *przestarzałe* klucze `PKEY_FX_*` nawet na
urządzeniach, które mają też klucze `PKEY_CompositeFX_*` z Windows 11. Jeśli
L2.2 przejdzie, przestarzałe klucze są honorowane na DC04U, a to nie klucze
złożone blokowały repozytoryjne APO.

#### L2.3 Konfiguracje parametryczne i osobne dla kanałów w działającym silniku [agent]

To wyjścia CurveGen, które stosuje Equalizer APO (oba rodzaje przyjmuje
teraz także demon, jako listę filtrów: parametryczne w L5.4i/j, osobne dla
kanałów w L5.4m/n),
i do tej pory były sprawdzone tylko jako *tekst*. Wygeneruj je z dwóch syntetycznych
pomieszczeń:

```python
# make_room_pair.py -- two different, known rooms for L and R
import numpy as np, scipy.signal as sg, scipy.io.wavfile as wav
from curvegen.response import _peaking_biquad_coeffs
SR, N = 48000, 16384
for name, room in [("room_L", [(125, 1.0, 8.0), (2000, 1.0, -6.0)]),
                   ("room_R", [(80, 3.0, 6.0), (5000, 2.0, 4.0)])]:
    ir = np.zeros(N); ir[0] = 1.0
    for fc, q, g in room:
        b0, b1, b2, a1, a2 = _peaking_biquad_coeffs(fc, q, g, SR)
        ir = sg.lfilter([b0, b1, b2], [1, a1, a2], ir)
    ir = np.concatenate([np.zeros(120), ir])[:N]
    wav.write(f"{name}.wav", SR, (ir / np.max(np.abs(ir))).astype(np.float32))
```

```cmd
eq-curvegen eqapo --input room_L.wav --ir --mode parametric --output param.txt
eq-curvegen eqapo --channel-input L=room_L.wav --channel-input R=room_R.wav --ir --mode parametric --match-channels --output perch.txt
```

Zmierz każdą z `--expect`, po skopiowaniu jej do `live_test.txt`.

**Zaliczone:** każda ≤ 0,25 dB. Dla `perch.txt` L i R muszą się *różnić* o
zaprojektowane wartości — `loopback.py` modeluje każdy kanał osobno, więc
zastosowanie obu krzywych do obu kanałów albo ich zamiana nie przechodzi o
kilka dB (sprawdzone offline: zamienione oczekiwanie nie przechodzi o
9,2 dB).

**Kontrola negatywna — pułapka kolejności, na żywo.** `CLAUDE.md` mówi, że
plik bez końcowego `Channel: all` przenosi swój wybór kanału na to, co
następuje dalej. Udowodnij to w silniku, a nie w tekście: weź `perch.txt`,
usuń ostatnią linię `Channel: all` i dopisz
`Filter: ON PK Fc 1000 Hz Gain 6 dB Q 1`. `loopback.py` modeluje ten wyciek
(dodatkowy filtr trafia tylko na R). **Zaliczone** = zgadza się — czyli
silnik naprawdę przenosi wybór, więc końcowy reset naprawdę jest istotny.

#### L2.4 Automatyczny preamp zapobiega przesterowaniu [ty: odłącz przetworniki]

Wysteruj syntetyczną krzywą pełną skalą i sprawdź, że nic nie wychodzi z
silnika powyżej 0 dBFS:

```cmd
..\..\.venv\Scripts\python.exe loopback.py --device DC04U --expect synthetic_config.txt --amp 1.0
```

**Zaliczone:** odpowiedź nadal ≤ 0,25 dB. Kryterium szczytu, które podawała
kiedyś ta sekcja (`loopback peak` ≤ 0,0 dBFS, przy założeniu, że silnik
zmiennoprzecinkowy pokaże brak preampu jako szczyt powyżej 0), **nie może
nie przejść** na Windows 11 (F22): ogranicznik wyjściowy silnika trzyma
loopback na −0,1 dBFS nawet po usunięciu preampu i przy +4,84 dB podbicia.
Brak preampu widać zamiast tego jako ogranicznik zmieniający kształt
odpowiedzi, więc testem jest próg odpowiedzi; szczyt jest zapisywany, a nie
oceniany.

#### L2.5 `GraphicEQ:` w działającym silniku [agent, `eq-win`]

Warstwa krzywej i precyzyjna część `autoeq --mode fir` trafiają do
Equalizer APO jako linie `GraphicEQ:`. `loopback.parse_eqapo` modeluje je
przez `fir.curve_db` (dB liniowo w log-f, końce trzymane, kilka linii
sumowanych), odczytane ze źródeł Equalizer APO, ale nigdy niezmierzone.
Trzy kroki w zestawie `eqapo` VM `eq-win` (`vm/windows/run_tests.py`):

- `graphiceq` — łagodna warstwa krzywej (`import`, potem `layers`).
  **Zaliczone:** ≤ 0,25 dB, jak L2.2.
- `graphiceq_steep` — wahania o 12 dB co oktawę w basie, skok o 16 dB w
  obrębie kwinty, półka −10 dB: tam, gdzie o wyniku decyduje interpolacja.
  Informacyjny, dopóki nie zobaczymy, że się trzyma.
- `autoeq_fir` — `autoeq --mode fir --fir-max-hz 500` na `room_modes.wav`
  (szeroki garb i spadek plus trzy mody, Q 6–10, 65536 próbek;
  `make_rooms.py`), potem mała warstwa krzywej, więc konfiguracja ma
  szerokie dzwony i dwie linie `GraphicEQ:`, jedną z 223 punktów. Na
  początku informacyjny. Jeśli chybi, prawdopodobną przyczyną jest długość
  FIR, który Equalizer APO sam buduje z linii `GraphicEQ:`, za krótka dla
  modu szerokiego na kilka Hz; zanim zmienisz model, porównaj błąd w
  funkcji częstotliwości.

### L3 — Pętla akustyczna na działającym systemie [ty + agent]

Faza 3 z `TEST_PLAN.md`, powtórzona z solverami, które pojawiły się po
przebiegu 1 (kaskadowy, parametryczny, osobny dla kanałów) — **żaden z nich
nie działał jeszcze na sprzęcie.**

Warunki wstępne: L2.2 zielone, więc wiadomo, że krzywa w torze audio to
dokładnie ta wygenerowana. Przechwytuj przez
`capture.py --out-dev DC04U --in-dev "Zestaw mikrofonów"` (F1, F2, F4 są
naprawione, więc to pierwszy przebieg akustyczny bez nieaktualnego indeksu
urządzenia, ścieżki z resamplingiem i błędu okna niskich częstotliwości).

| Krok | Kryterium zaliczenia |
|---|---|
| L3.1 Powtarzalność, 3 nagrania | rozrzut ≤ 0,1 dB powyżej 100 Hz (przebieg 1: 0,09) |
| L3.2 Kaskadowy graficzny, **jedno** przejście | odchylenie RMS powyżej 100 Hz poniżej **1,61 dB** — tyle, ile solver punktowy osiągnął po jednym przejściu w przebiegu 1; najgorsze pasmo ≤ 3,2 dB |
| L3.3 Kontrola modelu | `przed + kaskada` względem zmierzonego, maks. ≤ 1,2 dB powyżej 100 Hz (przebieg 1: 1,19) |
| L3.4 Parametryczny, jedno przejście | RMS ≤ wynik L3.2 |
| L3.5 Osobno dla kanałów | każdy głośnik zmierzony ponownie sam; każdy bardziej płaski niż jego własne „przed” |

**Ścieżka przez GUI.** Użyj zakładki **Measure & Test**:

- **Measure BEFORE (bypass)** z *L then R* i 3 nagraniami daje L3.1
  (`livetest.py capture`).
- **Generate curve + predicted response** generuje krzywą i jej
  przewidywanie. Domyślnie używa auto-EQ (parametrycznego), albo
  graficznego.
- **Apply curve** ją stosuje.
- **Measure AFTER + compare (L3.2-L3.5)** mierzy ponownie i uruchamia
  `livetest.py compare` z powyższymi kryteriami.

L3.4 jest oceniane względem RMS ostatniego porównania *graficznego*, więc
najpierw wykonaj przejście graficzne. Warstwową konfigurację z zakładki
**EQ** (auto-EQ + graficzny ISO + filtry użytkownika) można zastosować
zamiast wygenerowanej krzywej i jest wtedy porównywana jako parametryczna.
Poziom zaczyna się od −30 dBFS szczytu i jest ograniczony do −6 dBFS.
Kalibrację mikrofonu, metodę (sweep / MLS / szum) i wygładzanie ustawia się w
tej samej zakładce.

Mikrofon to macierz Realtek, nieskalibrowana i za łańcuchem przechwytywania
producenta. To samo zastrzeżenie co w przebiegu 1: wynik koryguje mikrofon +
głośnik + pomieszczenie i nie jest presetem do słuchania. Bramka
powtarzalności wyłapuje zmienne w czasie przetwarzanie przechwytywania (AGC,
tłumienie szumów); nie wyłapie statycznego zabarwienia, które po prostu
staje się częścią „mikrofonu”.

### L4 — Repozytoryjne APO w działającym silniku audio [ty (administrator) → agent]

Własnego APO projektu nigdy nie widziano przetwarzającego dźwięk na żywo.
Wcześniejsze próby celowały w urządzenie Realtek, którego łańcuch producenta
jest zablokowany
([`REPORT_APO_INSTALL_ATTEMPTS.md`](REPORT_APO_INSTALL_ATTEMPTS.md)). Ta faza
celuje w **DC04U**: urządzenie USB Audio Class na ogólnym sterowniku
Microsoftu, bez APO producenta — najbardziej przyjazne urządzenie na
maszynie.

Warunki wstępne: L1 zielone, zwłaszcza
`ApoProcess_AppliesTheCurveConfiguredByLockForProcess`. Equalizer APO **nie**
podpięty do DC04U albo podpięty z pustym `config.txt` — inaczej jego krzywa i
nasza się nałożą.

Procedura **[ty]**, z podniesionymi uprawnieniami:
[`LOCAL_TEST_GUIDE.md`](LOCAL_TEST_GUIDE.md) §0 (kopie) → §1 (skopiuj
`Equalizer\x64\Release\Equalizer.dll` do `C:\driver`, `regsvr32`) → §2 z
urządzeniem `{4c1a4f76-4d6a-4bf9-8a73-5c3bf75337a3}` →
`net stop audiosrv` / `net start audiosrv`.

Uruchom to jako eksperyment A/B na kluczu rejestru, bo to, który z nich
honoruje Windows 11, jest właśnie niewiadomą (F5):

- **A** — przestarzały `PKEY_FX_StreamEffectClsid` (`{d04e05a6…},5`) = nasz
  CLSID, *i nic w `,6`*. Przewodnik (§2.3) ustawia też `,6`
  (`PKEY_FX_ModeEffectClsid`) na ten sam CLSID, co prosi silnik o dwie
  instancje APO deklarującego `u32MaxInstances = 1` i zastosowałoby krzywą
  dwa razy, gdyby je dostał. Zmierz ten układ osobno, jako osobny wariant, a
  nie jako domyślny.
- **B** — tylko jeśli A zmierzy płasko: umieść nasz CLSID na początku
  złożonej listy `PKEY_CompositeFX_StreamEffectClsid`, `{d04e05a6…},13`
  (`REG_MULTI_SZ`). *Nie* `{d3993a3f…},5`: to
  `PKEY_SFX_ProcessingModes_Supported_For_Streaming`, a przechowywany tam
  `{C18E2F7E-933D-4965-B7D1-1EEF228D2AF3}` to
  `AUDIO_SIGNALPROCESSINGMODE_DEFAULT`, tryb przetwarzania, a nie APO.
  Wcześniejsza wersja tego planu kazała B zapisywać tam nasz CLSID.

**Na hoście** `Equalizer/tests/live/host_l4.ps1` wykonuje układ A na DC04U od
początku do końca: kontrole wstępne tylko do odczytu (`-DryRun` zatrzymuje
się na nich), wpisane potwierdzenie, potem pomiar, a `host_l4_restore.ps1`
cofa każdą zmianę i to sprawdza. Oba pliki opisują, co robi każdy krok.

Wszystkie trzy układy są oskryptowane w `vm/windows/set_fx.ps1` (`sfx`,
`csfx`, `sfx_mfx`) i uruchamiane w testowej VM Windows (`vm.md`), każdy
mierzony względem bypassu, krzywej raz i krzywej dwa razy.

Weryfikacja **[agent]** — zapisz wkompilowaną krzywą APO
(`Equalizer/BandEqualizer.cpp`, Q 1, bez preampu) jako `inrepo_default.txt`:

```
Preamp: 0 dB
Filter 1: ON PK Fc 31.25 Hz Gain 5 dB Q 1
Filter 2: ON PK Fc 62.5 Hz Gain 3 dB Q 1
Filter 3: ON PK Fc 125 Hz Gain 2 dB Q 1
Filter 4: ON PK Fc 4000 Hz Gain 2 dB Q 1
Filter 5: ON PK Fc 8000 Hz Gain 3 dB Q 1
Filter 6: ON PK Fc 16000 Hz Gain 5 dB Q 1
```

```cmd
..\..\.venv\Scripts\python.exe loopback.py --device DC04U --expect inrepo_default.txt
```

**Zaliczone:** ≤ 0,25 dB na obu kanałach. Zastępuje to stare kryterium
(„bas i soprany powinny wyraźnie wzrosnąć”) dokładnym i jest pierwszym
dowodem od początku do końca, że `Equalizer.dll` działa w `audiodg.exe`.

| Wynik loopbacku | Znaczenie | Dalej |
|---|---|---|
| Zgadza się z `inrepo_default.txt` | Załadowane i poprawne | Zapisz, który klucz (A/B) zadziałał |
| Płasko 0,000 dB | Niezaładowane | Spróbuj B; przebuduj z `EQUALIZER_ENABLE_FILE_LOG`, żeby zobaczyć, czy aktywacja COM w ogóle następuje |
| Cisza / −∞ | Załadowane, zepsute | **Natychmiast przywróć** (§4 przewodnika) |
| Właściwy kształt, zły poziom | Stopień wzmocnienia | Sprawdź `m_gain` i obcinanie w `ApoDsp` |

Wycofanie **[ty]**: `LOCAL_TEST_GUIDE.md` §4–§5, potem L0 + L2.1, żeby
potwierdzić, że urządzenie wróciło do płaskiej, nieprzetwarzanej ścieżki.

### L4.5 — Plik presetu repozytoryjnego APO, na żywo [agent, VM]

APO czyta preset w wersji 1/2 z
`%ProgramData%\SystemEqualizer\apo_preset.json` i wczytuje go ponownie
podczas odtwarzania (`ARCHITECTURE.md` §3). Krok `inrepo_preset` maszyny
`eq-win` (ostatni w zestawie `inrepo`) sprawdza to z repozytoryjnym APO w
gnieździe sfx; każdy przypadek ocenia `loopback.py` względem konfiguracji
Equalizer APO, którą CurveGen napisał dla tej samej korekcji:

| Przypadek | Plik | Oczekiwane |
|---|---|---|
| default | brak | `inrepo_default.txt` |
| perch | parametryczny osobno dla głośników + wzmocnienia kanałów (`eqapo --preset`), wkopiowany podczas odtwarzania | `perch.txt` |
| fir | warstwa krzywej projektu EQ, FIR 16384 współczynników (4096 do 2026-11-29) dla częstotliwości miksu punktu końcowego (`layers --preset`), tak samo | `curve.txt` |
| wrongrate | ten sam FIR dla innej częstotliwości, potem restart audio (świeża blokada) | `inrepo_default.txt`: odrzucony |
| removed | usunięty | `inrepo_default.txt` |

**Zaliczone:** każdy przypadek w granicy 0,25 dB loopbacku. Krok nie
startuje, jeśli plik już istnieje, a w `finally` usuwa go, jego folder
(jeśli go utworzył) i zmianę FxProperties. Na hoście z DC04U to ręczne
uruchomienie z tymi samymi plikami, wymagające najpierw rejestracji z L4 —
niewykonane.

### L5 — Demon linuksowy w VM [agent]

`daemon/pipewire_backend.cpp` nigdy nigdzie nie był kompilowany. Teraz działa
w VM `eq-linux` (Ubuntu 24.04, PipeWire, bez sprzętu audio), za każdym razem
z czystego snapshotu — zob. [`vm.md`](vm.md):

```bash
python vm/linux/run_tests.py --worktree
```

| Krok | Kryterium zaliczenia |
|---|---|
| L5.1 Pierwsza kompilacja | `cmake -G Ninja` + build się udaje. Każdy błąd tutaj to prawdziwy defekt w kodzie, który „poprawiono, czytając API” (`CLAUDE.md`). |
| L5.2 Testy | ctest w całości zielony, łącznie z `ipc_server_tests` (tylko POSIX); pytest CurveGen; `dotnet build` GUI |
| L5.3 Działający graf | `eq-daemon` tworzy węzeł filtra z 2 portami wejściowymi + 2 wyjściowymi; dwa klienty JACK (`pipewire-jack`) łączą odtwarzacz → demon → rejestrator, taktowane atrapowym sterownikiem PipeWire; bypass jest bit w bit; płaska krzywa mierzy się płasko |
| L5.4 IPC w działającym grafie | `set_bands`, `set_preamp`, `set_fir`, `clear_fir` zmieniają zmierzoną odpowiedź dokładnie na zamodelowaną (≤ 0,05 dB); L i R pozostają odizolowane; CurveGen `measure` → `send` koryguje syntetyczne pomieszczenie; 28 przełączeń `set_bands` na żywo pod tonem nie powoduje NaN, przerw ani xrun; wymuszona zmiana częstotliwości grafu (48 → 44,1 kHz) jest śledzona: `get_state` zgłasza nową częstotliwość, a odpowiedź zgadza się z krzywą zaprojektowaną dla niej; **L5.4i** `set_filters` (PK, LSC, HSC, Q 0,7–8, jeden filtr wyłączony) zgadza się z modelem CurveGen, a `get_state` zgłasza `"curve": "filters"`, po czym `set_bands` znowu przejmuje krzywą; **L5.4j** projekt EQ (auto + graficzny ISO 31 pasm + półki użytkownika) → `layers --preset` → `send` → zmierzona odpowiedź zgadza się z sumą rysowaną przez projekt; **L5.4k** warstwa krzywej → `layers --preset` (minimalnofazowy FIR w presecie) → `send` (`set_filters` + `set_fir`) → zmierzona odpowiedź zgadza się ze współczynnikami (≤ 0,05 dB) i z rysowaną krzywą (≤ 0,3 dB), a preset zaprojektowany dla innej częstotliwości jest odrzucany, a demon zostaje bez zmian; **L5.4l** projekt z każdym typem filtra (HP 24 dB/okt., LS 12 dB, PK, NO, BP, AP, HS 6 dB, LP 48 dB/okt., LSC, wyłączony HSC) → `layers --preset` (14 biquadów wszystkich ośmiu typów silnika) → `send` → zgodność z modelem presetu i z rysowaną sumą; **L5.4m** `set_filters` osobno dla kanałów (PK tylko na L, LP tylko na R, półka na obu, R przycięty o 4 dB przez `channel_gains_db`) daje każdemu kanałowi jego własną zamodelowaną odpowiedź, a `get_state` zgłasza zawężenia i wzmocnienia; **L5.4n** inne syntetyczne pomieszczenie dla każdego głośnika → `eqapo --channel-input R=… --channel-input L=… --match-channels --preset` → `send` → każdy kanał zgadza się z modelem presetu i z zapisaną razem z nim konfiguracją Equalizer APO (`parse_eqapo`) |

Scenariusze są w `vm/linux/pw_live_test.py`; każdy werdykt i liczba trafia do
`pw_live_test.json` w folderze wyników przebiegu.

### L6 — Smoke test GUI na Windows [agent]

`dotnet run` z `GUI/`: okno się otwiera; preset zapisany przez
`eq-curvegen measure` się wczytuje i ustawia dziesięć suwaków na swoje
wzmocnienia; **Connect** łączy się z działającym `eq-daemon` (potok nazwany,
`ARCHITECTURE.md` §7.2) i kończy się czytelnym komunikatem, gdy żaden nie
działa. Zakładki
**Measure & Test** i **EQ** renderują się bez uruchamiania żadnego narzędzia
i bez odtwarzania czegokolwiek; ich logikę pokrywa `dotnet test GUI.Tests`
(atrapa uruchamiania procesów i foldery tymczasowe zastępują Pythona i folder
konfiguracji Equalizer APO).

### L7 — eq-daemon na Windows (WASAPI) [ty: trasa → agent]

Celem jest prowadzenie każdego późniejszego testu na żywo przez `eq-daemon`
zamiast Equalizer APO. Backend (`ARCHITECTURE.md` §4.3) przechwytuje loopback
wyjścia **źródłowego** i odtwarza na wyjście **docelowe**, więc test
potrzebuje dwóch urządzeń odtwarzających, a źródła nikt nie powinien słuchać:

- **A — wirtualny kabel (zalecane).** „CABLE Input” z VB-CABLE jako źródło,
  przetwornik jako ujście. Instalacja VB-CABLE to instalacja sterownika:
  **tylko za twoją zgodą**, z vb-audio.com.
- **B — bez nowego sterownika.** Drugie prawdziwe wyjście jako źródło (np.
  głośniki Realtek, ściszone) i przetwornik jako ujście. Jeszcze nie
  wiadomo, czy loopback Windows z wyciszonego endpointu niesie sygnał
  (jest pobierany przed głośnością, ale sprawdź w L7.1).

Nic tu nie dotyka `config.txt` Equalizer APO ani rejestru; demon to zwykły
proces użytkownika, a **Restore / stop eq-daemon** (GUI) albo jego zamknięcie
kończy test. Poziomy zaczynają się od −30 dBFS jak wszędzie.

```cmd
dist\bin\eq-daemon.exe --list-devices
dist\bin\eq-daemon.exe --source "CABLE Input" --sink "nazwa przetwornika" --latency-ms 40
```

| Krok | Kryterium zaliczenia |
|---|---|
| L7.0 Urządzenia | `--list-devices` wymienia oba; demon startuje, `get_state` pokazuje `"running": true`, częstotliwość i kanały strumienia, `underruns` 0 |
| L7.1 Przezroczystość | z obejściem (`set_enabled false`): `loopback.py --device ŹRÓDŁO --record UJŚCIE --daemon` płasko w 0,25 dB na obu kanałach, przesunięcie ≈ 0 (własny resampling Windows, gdy urządzenia mają różne częstotliwości, widać tutaj) |
| L7.2 Krzywa | `eq-curvegen send --preset P` (wersja 2: PK, półki, per kanał) i `set_enabled true` (`send` zostawia demona w bypassie w bypassie), potem `loopback.py ... --daemon --expect-preset P`: maks. \|błąd\| ≤ 0,25 dB, przesunięcie w ±0,05 dB, jak L2.2 |
| L7.3 FIR | preset z FIR warstwy krzywej przy częstotliwości strumienia: to samo kryterium; preset dla innej częstotliwości odrzucają `send` i demon, który zostaje bez zmian |
| L7.4 Dryf | 10 minut programu: `underruns` i `overruns` na minutę zapisane; `loopback.py --daemon` powtarza każde nagranie, w czasie którego któryś się zmienił, więc żaden zgrzyt nie trafia do wyniku |
| L7.5 Powrót | ujście odłączone i podłączone z powrotem (albo zmieniony jego format w ustawieniach dźwięku): demon otwiera je ponownie w ~1 s, krzywa nadal działa |
| L7.6 GUI | Measure & Test, silnik **eq-daemon**: Start session (obejście) → pomiar przed → generowanie → Apply → pomiar po → porównanie, ten sam przebieg co z Equalizer APO; **Apply to eq-daemon** z karty EQ trafia do tego samego demona |

Stan: **L7.0-L7.4 zaliczone** 2026-12-04 (`TEST_RESULTS.md`, przebieg 15:
przezroczystość 0,05 dB, krzywa per kanał 0,10 dB, FIR 0,05 dB, FIR dla
złej częstotliwości odrzucony przez obie strony, żadnego niedopełnienia
ani przepełnienia przez 10 minut z włączonym FIR). Pierwsze przebiegi
znalazły dwa błędy w sprawdzaniu podejść w `loopback.py` na 16-bitowym
urządzeniu (F25, F26), już naprawione. **L7.5 zaliczone** 2026-12-10 na
iBasso DC04U (przebieg 16), po tym jak pierwsza próba zastała demona na
dobre cichego po odłączeniu przetwornika (F27, naprawione: na brakujące
urządzenie się czeka). L7.6 nieuruchomione.

---

## 3. Ustalenia

Znalezione podczas przygotowania i rozpoczęcia tego planu. Każde jest albo
naprawione w tej samej zmianie, albo wymienione wyżej jako otwarta
przeszkoda.

| # | Ustalenie | Skutek | Stan |
|---|---|---|---|
| F1 | `capture.py` ma na sztywno `OUT_DEV, IN_DEV = 13, 15`. Urządzenie 13 to teraz głośniki **Realtek**; DC04U przesunął się na 12. | Uruchomione bez zmian L3 mierzyłoby złe wyjście i nic by o tym nie powiedziało. | **Naprawione** — `--out-dev` / `--in-dev` po nazwie, rozwiązywane i sprawdzane, zanim cokolwiek zagra |
| F2 | Częstotliwość miksu DC04U to teraz **44,1 kHz**; `capture.py` zakładał 48 kHz. | Tryb współdzielony WASAPI odrzuca albo resampluje; model 48 kHz odpływa nawet o 0,54 dB w okolicy 13 kHz. | **Naprawione** — `capture.py` gra i zapisuje IR z częstotliwością miksu wyjścia, a CurveGen modeluje z częstotliwością IR. Smoke test na żywo: DC04U @ 44,1 kHz + mikrofon 48 kHz |
| F3 | Equalizer APO jest podpięty tylko do odłączonego urządzenia. Nagłówek `# Device:` w `config.txt` wymienia dwa urządzenia, które już nie istnieją; DC04U pojawił się pod nowym GUID. L2.1 potwierdza to funkcjonalnie: `1060C.txt` byłby widoczny w loopbacku, a ścieżka jest płaska. | Blokuje L2.2–L3. Oznacza też, że `1060C.txt` **nie jest obecnie stosowany** do niczego, czego słuchasz. | Wymaga Ciebie (Configurator + restart) |
| F4 | `sweep.deconvolve()` zachowuje tylko 256 próbek przed szczytem IR, obcinając niskoczęstotliwościowe wstępne dzwonienie impulsu o ograniczonym paśmie. Offline, przez prawdziwy czytnik: błąd **−0,79 / −0,52 dB** przy 31 / 62 Hz; z 4096 próbkami **+0,10 / −0,13 dB**. `curvegen-tools.md` przypisuje błąd LF zamiast tego długości IR. | Każda dotychczasowa akustyczna IR, łącznie z modem 62 Hz z przebiegu 1, ma ten błąd. | **Naprawione** — `PRE_PEAK = 4096`; ten sam wynik przy SNR 20 dB i bez przecieku zniekształceń |
| F5 | ~~Każde urządzenie ma klucze `PKEY_CompositeFX_*` z Windows 11 (`{d3993a3f…},5/6`)~~ — **zły klucz**: `{d3993a3f…},5/6/7` to tryby przetwarzania obsługiwane przez każdy etap. Złożone listy APO to `{d04e05a6…},13/14/15` i ma je tylko urządzenie Realtek; DC04U używa przestarzałych `,5`/`,7` (Equalizer APO). Niezależnie od tego `LOCAL_TEST_GUIDE.md` nigdy nie ustawia `DisableProtectedAudioDG`, którego potrzebują niepodpisane APO, a jego układ `,5`+`,6` prosi o dwie instancje APO z `u32MaxInstances = 1`. | Każde z tych mogłoby wyjaśnić dawne awarie ładowania repozytoryjnego APO. A/B L4 w VM (`sfx`, `csfx`, `sfx_mfx`) testuje układ. | Poprawione; przetestowane w VM |
| F6 | Domyślne wyjście (Realtek) jest mocno przetwarzane przez łańcuch producenta: w loopbacku lewy kanał przychodzi **~70 dB niżej**, prawy jest przekształcony nawet o ±5 dB, a szczyt jest 10 dB powyżej wejścia. Powtórzone dwa razy z dokładnością do 0,01 dB. | Nie nadaje się na urządzenie testowe; a wszystko odtwarzane na urządzeniu domyślnym jest zmieniane, zanim dotrze do głośników. | Zapisane; testowane urządzenie to DC04U |
| F7 | Oczekiwane liczby w `TEST_PLAN.md` są nieaktualne: pytest to 188 passed / 2 warnings (plan: 88 / 1), a lista zatwierdzeń nadal cytuje wartości fazy 2 sprzed solvera kaskadowego. | Poprawny przebieg wygląda jak porażka. | Naprawione w tej zmianie |
| F8 | `pipewire_backend.cpp` nigdy nie był kompilowany; jego pierwsza kompilacja (PipeWire 1.0.5, GCC 13) nie przeszła na deklaracji zapowiadającej `spa_pod` wewnątrz `namespace eq`, inicjalizatorach desygnowanych w złej kolejności i niestałym argumencie `spa_format_audio_raw_build()`. | Demona linuksowego w ogóle nie dało się zbudować. | **Naprawione** — buduje się bez ostrzeżeń (L5.1) |
| F9 | Demon nigdy nie poznawał częstotliwości grafu: porty DSP `pw_filter` negocjują format bez częstotliwości, więc `param_changed` nigdy jej nie dostarczał, a krzywa pozostawała zaprojektowana dla 48 kHz. | 0,92 dB błędu przy 44,1 kHz (L5.4h), zgodne z współczynnikami 48 kHz uruchomionymi przy 44,1 kHz z dokładnością do 0,06 dB. | **Naprawione** — częstotliwość czytana z `position->clock.rate`; pasma przeprojektowywane po ponownym `Prepare()`. L5.4h: 0,011 dB |
| F10 | Sporadyczny SIGSEGV przy zamykaniu demona: `pw_main_loop_quit()` w `Close()` uruchamiał kod wtyczki SPA na wątku głównym, podczas gdy `pw_deinit()` wątku pętli ją wyładowywał (zrzut pamięci). | Mniej więcej co drugie czyste zamknięcie się wywalało (kod −11). | **Naprawione** — `m_lifecycleMutex` wokół `Close()` i `TearDown()`; od tego czasu 13/13 czystych zakończeń |
| F11 | Układ testowy, nie demon: w VM cykl grafu jest od czasu do czasu pomijany bez xrun. Gdy pomijają go oba testowe klienty JACK, nic nie ginie. Gdy pomija go tylko *rejestrator*, jeden blok 1024 próbek przepada, a wszystko po nim przychodzi o jedno kwantum za wcześnie — do 17 dB „błędu” w wysokich częstotliwościach, choć po wyrównaniu o 1024 próbki wyjście demona zgadzało się z modelem do 1e-4. W próbie 90 nagrań: 6 wspólnych pominięć (jedno w środku sweepu, nieszkodliwe), 2 pominięcia tylko rejestratora, 1 nieudane nagranie — pominięcie tylko rejestratora w środku sweepu. | Losowe fałszywe porażki w dowolnym scenariuszu L5 (widziane w L5.4a i L5.4h). | **Naprawione w układzie testowym** — `pw_live_test.py` porównuje pominięte cykle klientów, powtarza nagranie, gdy się różnią (do 3×), i raportuje `rig_retakes`; nieudany scenariusz zachowuje swoje próbki (`*-fail.npz`) |
| F12 | `eq-curvegen` wypisywał znaki ramek (`─`) w tabelach pasm. Na Windows przekierowany stdout jest kodowany stroną kodową ANSI (cp1252), więc padał z `UnicodeEncodeError`, kod 1 — pod potokiem GUI, przy `> plik` albo w zaplanowanym zadaniu. Każdy wcześniejszy przebieg na Windows miał konsolę UTF-8. | Każda krzywa, o którą prosiło GUI, zawodziła na takiej maszynie; przygotowanie L2.2 w VM `eq-win` nie mogło utworzyć konfiguracji. | **Naprawione** (`9e314ea`) — wyjście jest w ASCII, stdout/stderr używają `errors="replace"`; `tests/test_cli_encoding.py` wymusza cp1252 |
| F13 | Układ testowy, nie silnik: w VM `eq-win` bazowy bypass `loopback.py` wracał nawet 27 dB „obok” na urządzeniu bez niczego zainstalowanego. Domyślne bufory WASAPI z soundcard to jeden 10-milisekundowy okres urządzenia: odtwarzacz miał niedobór (silnik wmiksowywał ciszę w sweep, oznaczoną `AUDCLNT_BUFFERFLAGS_SILENT`), a `record()` wypełnia zerami każde czekanie ponad 40 ms, więc prawdziwe pakiety przychodziły z opóźnieniem za wymyśloną ciszą. Zamrożenie VM po stronie hosta (F14) zepsuło inne nagranie, nie zostawiając żadnych zer. Flagi „data discontinuity” z WASAPI okazały się nieszkodliwe: nagrania z 4–17 takimi flagami były bit w bit. | Każdy werdykt L2/L4 w VM był szumem; pierwsze dwa przebiegi zatrzymały się na bazowym pomiarze. | **Naprawione w układzie testowym** — bufory na całe nagranie w obu strumieniach; pakiety czytane bezpośrednio, bez wypełniania z soundcard; nagranie z ciszą w środku sweepu, zastojem przechwytywania ponad 2 s albo wczesnym końcem jest powtarzane; dwa czyste nagrania muszą się zgadzać do 0,02 dB; brak zgodności w 8 nagraniach kończy się kodem 2 (`RIG FAILURE`), nigdy 1 |
| F14 | Środowisko: host zamroził całą VM `eq-win` trzy razy jednego wieczoru, na 10 s, 553 s i 863 s (`VBox.log`: `TM: Giving up catch-up attempt`, `vmmDevHeartbeatFlatlinedTimer`). Host miał poniżej 2 GB wolnego RAM i 3 GB wolnego commit, a VM WSL2 trzymała 5,7 GB; nie usypiał. | Krok trwa o tyle dłużej; trwający pomiar jest zepsuty (F13). Najpierw wzięte za opóźnienie Harmonogramu zadań. | Zapisane (`vm.md`, wymagania hosta); nie nam to zmieniać na hoście |
| F15 | **Repozytoryjne APO rejestrowało się tam, gdzie silnik audio nigdy nie zagląda.** `DllRegisterServer` zapisywał swój wpis katalogu do `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Audio\AudioEngine\AudioProcessingObjects\{CLSID}`. Ten klucz na Windows nie istnieje. Katalog to `HKLM\SOFTWARE\Classes\AudioEngine\AudioProcessingObjects` (`HKCR\AudioEngine\…`), który na testowanym urządzeniu wymienia 43 APO, w tym Equalizer APO. Zapisywał też tylko 5 z 12 wartości, które ma każdy wpis katalogu (bez liczby połączeń, `MaxInstances`, `NumAPOInterfaces` i `APOInterface0`). `regsvr32` kończył się kodem 0 w obu przypadkach. Znalezione przez `inrepo_register` w `eq-win`, który sprawdza prawdziwy klucz po prawdziwym `regsvr32`. | Każda próba instalacji z `REPORT_APO_INSTALL_ATTEMPTS.md` odbyła się bez APO w katalogu, a `LOCAL_TEST_GUIDE.md` sprawdzał zły klucz, więc wyglądało na zarejestrowane. Testy jednostkowe na roboczym kluczu HKCU nie mogły tego zobaczyć: dostają lokalizację jako argument. | **Naprawione** — `RegistryUtil::kApoCatalogKey`; wpis jest zapisywany w całości z `GetRegistrationProperties()` (`ApoCatalogEntry`); test tylko do odczytu sprawdza, że klucz produkcyjny jest tam, gdzie maszyna wymienia swoje APO; dokumentacja poprawiona. To, czy audiodg teraz ładuje APO, to pytanie L4 |
| F16 | **Klucz `FxProperties` urządzenia odmawia zapisu wszystkim, łącznie z SYSTEM.** W `eq-win` `Set-ItemProperty` jako `nt authority\system` dostało "Requested registry access is not allowed", a `reg delete` "Access is denied". `LOCAL_TEST_GUIDE.md` §2.3 mówił, że wystarczy powłoka SYSTEM (PsExec `-s`); podejścia 3 i 7 z `REPORT_APO_INSTALL_ATTEMPTS.md` stwierdziły, że nie. Device Selector z Equalizer APO obchodzi to, przejmując własność i przepisując ACL. | Żaden udokumentowany sposób wskazania urządzeniu repozytoryjnego APO nie działał, więc L4 nigdy nie mogło zostać wykonane tak, jak opisano. | **Naprawione** — `vm/windows/set_fx.ps1` otwiera klucz z `REG_OPTION_BACKUP_RESTORE` z `SeBackupPrivilege` i `SeRestorePrivilege` (posiadanymi, wyłączonymi, przez administratorów z podniesionymi uprawnieniami i SYSTEM) i zostawia ACL w spokoju; jego pierwsza zmiana zapisuje każdą wartość, a `-Variant restore` je przywraca. Sprawdzone w `eq-win` jako administrator z podniesionymi uprawnieniami i jako SYSTEM: oba zapisy przeszły, oba przywrócenia zgadzały się z oryginalnym kluczem wartość po wartości. §2–§4 przewodnika używają go teraz |
| F17 | **audiodg ładował repozytoryjne APO, a potem działał bez niego.** Po naprawie F15 i F16 L4 w VM `eq-win` pokazało `Equalizer.dll` w audiodg i loopback bit w bit nieprzetworzony (`sfx`: 0,000 dB od bypassu, 6,14 dB od krzywej); z APO w gniazdach stream *i* mode (`sfx_mfx`) każdy strumień kończył się `0x80040110`. Build diagnostyczny logujący każde wywołanie COM pokazał, że silnik tworzy APO *zagregowane* (`CreateInstance(pUnkOuter, IID_IUnknown)`), a fabryka klasy odmawia z `CLASS_E_NOAGGREGATION` (`0x80040110`): `Equalizer` był `RuntimeClass` z WRL, którego nie da się agregować, a test jednostkowy utrwalał tę odmowę jako poprawną. | Repozytoryjne APO nigdy nie przetwarzało dźwięku na żadnej maszynie: każda próba instalacji (`REPORT_APO_INSTALL_ATTEMPTS.md`) trafiłaby na to po F15 i F16. | **Naprawione** — `Equalizer` sam implementuje `IUnknown` i obsługuje agregację oraz odpowiada na `IAudioSystemEffects`; `APOProcess()` ustawia flagi bufora wyjścia i obsługuje ciche wejście (`ARCHITECTURE.md` §7.7). Build diagnostyczny loguje wtedy całą sekwencję audiodg przez `LockForProcess` i `APOProcess`. Zmierzony wynik: `TEST_RESULTS.md`, przebieg 4 |
| F18 | Środowisko: host zasnął na 4 h 55 min w środku przebiegu `eq-win` (`VBox.log`: `Pausing VM execution, reason 'HostSuspend'` ... `HostResume`). Trwający krok, L4 `sfx_dpadg0`, padł po 17 783 s z `VERR_TIMEOUT` guestcontrol, zanim zdążył cofnąć swoje zmiany, a `run_tests.py` przeszedł do następnego wariantu z `DisableProtectedAudioDG` nadal wymuszonym na 0. | Jeden wariant unieważniony; następny zmierzył VM, która nie była w stanie, który zgłaszała. | **Naprawione w układzie testowym** — skrypty VM proszą Windows, żeby nie usypiał hosta z bezczynności, gdy działają (`vbox.keep_host_awake()`, prośba, jaką składa odtwarzacz multimediów; żadne ustawienie się nie zmienia), a `run_tests.py` traktuje awarię guestcontrol jak krok, który nie mógł przywrócić stanu: pomija resztę zestawu |
| F19 | Układ testowy, nie APO: w VM `eq-win` `python.exe` uruchamiający `loopback.py` padał z `0xC000070A` w `ntdll.dll` w 2 nagraniach z 15 w jednym przebiegu L4 (Application Error 1000, ten sam offset błędu za każdym razem). Jego stdout szedł do potoku, buforowany blokowo, więc nagranie nie wypisało niczego, a krok uznał to oczekiwanie za „niezgodne”: `sfx_dpadg1` zgłosił `matched=none`, choć jego dwa pozostałe nagrania pokazują krzywą zastosowaną raz. | Werdykt, który nie wskazuje zgodności, gdy APO się zgadzało. | **Naprawione w układzie testowym** — `guest_tests.ps1` uruchamia `loopback.py` bez buforowania i powtarza, gdy Python padnie (każdy kod inny niż 0/1/2), do trzech prób; potem oczekiwanie jest zgłaszane jako nieprzetestowane, a nie niezaliczone. Pierwotna przyczyna w Pythonie/soundcard niezbadana |
| F20 | **Każda konfiguracja parametryczna wyeksportowana przez CurveGen była źle odczytywana przez Equalizer APO.** `eqapo_export._format_hz` zapisywał częstotliwości z trzema miejscami po przecinku, a Equalizer APO traktuje kropkę, po której następują dokładnie trzy cyfry, jako separator tysięcy (`BiQuadFilterFactory::getFreq`, dla Room EQ Wizard; jego własny `demo.txt` zapisuje 8 kHz jako `Fc 8.000 Hz`). `Fc 124.426 Hz` stawało się 124 426 Hz: powyżej Nyquista i niestabilne przy 44,1 kHz. | W `eq-win` konfiguracje `param`, `perch` i `leak` z L2.3 wychodziły jako cyfrowa cisza (−300 dBFS; `param` w dwóch przebiegach i każda ponownie po restarcie silnika audio), podczas gdy 10-pasmowa konfiguracja L2.2 z okrągłymi częstotliwościami mierzyła 0,000 dB. Około 90% częstotliwości wybieranych przez solver kończy się niezerową trzecią cyfrą po przecinku. Źle odczytany filtr, który akurat jest *stabilny*, jest gorszy: zły filtr przy częstotliwości aliasu i żadnego błędu. | **Naprawione** — dwa miejsca po przecinku. `test_eqapo_export.py` odczytuje każdą wyeksportowaną częstotliwość z powrotem przez port parsera Equalizer APO (wcześniej nie przechodziło 28 799 z 32 000 częstotliwości); `loopback.py` odrzuca `Fc` z trzema miejscami po przecinku i oznacza cichy loopback. **Potwierdzone w silniku** (`eq-win`, `windows-20261127-154038`): własny ślad Equalizer APO zapisał `Fc 124.426 Hz` jako 124426 Hz, a `1991.888` jako 1.99189e+06 Hz; konfiguracja zawierająca tylko stabilny źle odczytany filtr umieściła swoje +5,90 dB przy 7388 Hz zamiast 1992 Hz; z dwoma miejscami po przecinku oba lądują tam, gdzie zapisano. `param`, `perch` i `leak` zmierzone ponownie na `bf20ada`: 0,000 dB każda |
| F21 | Środowisko: gość `eq-win` zawiesił się na dobre sześć minut po rozruchu (heartbeat ustał, oba vCPU pod stałymi adresami), przy 3,3 GB wolnego RAM hosta i 4,3 GB wolnego commit. Po twardym wyłączeniu jego procesy `VBoxHeadless` zostały, trzymając 4 GB, a następny `startvm` się nie udał. | Dwa przebiegi stracone. Prawdopodobnie ta sama przyczyna co F14, nieudowodniona. | **Złagodzone** — `vbox.power_off()` kończy pozostałe procesy VM po twardym wyłączeniu, a `run_tests.py` odmawia uruchomienia VM przy mniej niż 6,5 GB wolnego RAM lub commit |
| F22 | Kryterium testu, nie produkt: L2.4 oceniało brak preampu po `loopback peak` > 0 dBFS, rozumując, że silnik jest zmiennoprzecinkowy. W `eq-win` syntetyczna krzywa przy pełnej skali **z usuniętym preampem** (+4,84 dB przy 2 kHz) nadal miała szczyt −0,1 dBFS, dokładnie jak z preampem i jak płaska konfiguracja; zmieniła się tylko odpowiedź (redukcja wzmocnienia przez ogranicznik). | L2.4 nie mogło nie przejść według swojego kryterium; przechodziło tylko na progu odpowiedzi. | **Naprawione w planie** — L2.4 zalicza się na progu odpowiedzi, szczyt jest tylko zapisywany |
