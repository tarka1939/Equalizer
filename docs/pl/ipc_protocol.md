# Protokół IPC — demon Equalizera

*[English](../en/ipc_protocol.md) · Polski*

Demon udostępnia protokół JSON-line przez:
- **Linux**: gniazdo domeny Unix `/tmp/eq-daemon.sock`
- **Windows**: potok nazwany `\\.\pipe\eq-daemon` — tylko klienci lokalni i
  tylko użytkownik, jako który działa demon (oraz SYSTEM). Jeden demon na
  nazwę: drugi nie wystartuje.

`eq-daemon --ipc ŚCIEŻKA` używa innej ścieżki gniazda albo nazwy potoku
(testy tak robią, więc działający demon nigdy nie jest ruszany). Klienci:
`curvegen.daemon_ipc` (`eq-curvegen send --socket`, `loopback.py --daemon`
albo zmienna środowiskowa `EQ_DAEMON_ENDPOINT`) i `IpcClient` w GUI.

Każda wiadomość to pojedynczy obiekt JSON w UTF-8 zakończony znakiem `\n`
(`\r\n` też jest akceptowane). Jedna linia może mieć do 4 MiB, dość na
`set_fir` z 65536 współczynnikami.

---

## Klient → demon

### `set_bands`
Ustawia wzmocnienia wszystkich 10 pasm (dB). Zmiany działają natychmiast
(atomowa zamiana, bezpieczna dla wątku czasu rzeczywistego).
```json
{ "cmd": "set_bands", "gains_db": [0.0, 1.5, -2.0, 0.0, 0.0, 3.0, 0.0, 0.0, -1.0, 0.0] }
```
Wszystkie dziesięć wartości musi być skończonych. `NaN` lub `Infinity` jest
odrzucane: inaczej trafiłoby do biquada, zapisało się w historii filtra i
każda kolejna próbka wyjściowa byłaby już na zawsze `NaN` — żadna późniejsza
poprawna krzywa nie jest w stanie tego odwrócić.

Pasma to 10 filtrów szczytowych o częstotliwościach środkowych podanych na
końcu tej strony, wszystkie z Q 1. Do wszystkiego innego — innych
częstotliwości, osobnego Q dla każdego filtra, półek, więcej niż dziesięciu
filtrów — służy `set_filters`.

### `set_filters`
Zastępuje krzywą listą do **128** filtrów, z których każdy ma własny typ,
częstotliwość, Q i wzmocnienie (`DSP::FilterBank`). Tą drogą do demona
trafia parametryczny auto-EQ, graficzny EQ na pasmach ISO (15 lub 31) i
własne filtry użytkownika — zakładka EQ w GUI, `eq-curvegen layers --preset`.
```json
{ "cmd": "set_filters", "filters": [
    { "type": "PK",  "fc": 1000.0, "q": 2.0, "gain_db": 6.0 },
    { "type": "LSC", "fc": 80.0,   "q": 0.7, "gain_db": 4.0 },
    { "type": "HSC", "fc": 8000.0, "q": 0.7, "gain_db": -3.0, "enabled": false } ] }
```
- `type`: jeden z biquadów Equalizer APO, z jego wzorami
  (`filters/BiQuad.cpp`; `curvegen/filters.py`): `PK` (szczytowy), `LSC` /
  `HSC` (półka dolna / górna według częstotliwości środkowej, z Q), `LP` /
  `HP` (dolno- / górnoprzepustowy 12 dB/okt.; Q 0,7071 to Butterworth), `BP`
  (pasmowoprzepustowy, 0 dB przy Fc), `NO` (notch), `AP` (wszechprzepustowy).
  Tylko wielkie litery. `gain_db` nadal jest wymagane dla każdego typu, ale
  używają go tylko `PK` i półki. Inne pisownie Equalizer APO (półki narożne
  `LS 12dB`, `LPQ`, `BW Oct`) i bardziej strome LP / HP nie są poleceniami:
  CurveGen rozwija je w te typy (`eq-curvegen layers --preset`).
- `fc`, `q`, `gain_db`: wymagane liczby skończone, przy czym
  `0 < fc < Nyquist` dla częstotliwości, z którą demon właśnie pracuje,
  `0 < q ≤ 100` i `|gain_db| ≤ 30`.
- `enabled`: opcjonalne, domyślnie `true`. Wyłączony filtr jest zachowany
  (i zgłaszany przez `get_state`), ale nie działa.
- `channels`: opcjonalne, niepusta tablica indeksów kanałów liczonych od 0
  (0 = lewy, 1 = prawy, dalej w kolejności Equalizer APO; każdy 0–31), do
  których filtr jest zawężony, tak jak `Channel:` w Equalizer APO. Bez niej
  filtr działa na każdy kanał.
- Pusta lista to płaska krzywa. Kolejność nie zmienia charakterystyki
  amplitudowej.

Opcjonalne pole najwyższego poziomu `"channel_gains_db": [g0, g1, ...]`
(najwyżej 8 wartości, każda w granicach ±60 dB) to wzmocnienie na kanał
stosowane po filtrach: `Preamp` pod linią `Channel:` w Equalizer APO, czyli
to, co zapisuje `eq-curvegen eqapo --match-channels --preset`. Kanały poza
listą dostają 0 dB. Wzmocnienia należą do listy: następne `set_filters` bez
nich je czyści, tak samo `set_bands`.

```json
{ "cmd": "set_filters", "filters": [
    { "type": "PK", "fc": 70,   "q": 5, "gain_db": -9, "channels": [0] },
    { "type": "PK", "fc": 3000, "q": 2, "gain_db": 7,  "channels": [1] } ],
  "channel_gains_db": [0, -2.0] }
```

Cała lista jest sprawdzana, zanim cokolwiek się zmieni: jeden zły filtr
odrzuca polecenie i obecna krzywa zostaje. Błędy wskazują filtr po pozycji,
np. `filter 2: q must be in (0, 100]`; ponad 128 filtrów daje
`too many filters (max 128)`.

`set_bands` i `set_filters` zastępują się nawzajem: krzywą jest to, co
wysłano ostatnio. Oba przechodzą przez to samo przekazanie do wątku
sterującego co `set_fir`, więc zmianę słychać po kilku milisekundach. Po
zmianie częstotliwości próbkowania demon przeprojektowuje listę dla nowej
częstotliwości.

### `set_preamp`
Ustawia globalne wzmocnienie przedwzmacniacza (dB). Musi to być skończona
liczba z zakresu **[-60, +20] dB**; wartość spoza zakresu albo
`NaN`/`Infinity` jest odrzucana z błędem. Ograniczenie istnieje, bo tor audio
zamienia tę wartość na `pow(10, gain_db / 20)`: dostatecznie duże wejście
przepełnia się do `+Inf`, a `Inf * 0` (próbka ciszy) daje `NaN`, które
rozchodzi się potem po całym łańcuchu.
```json
{ "cmd": "set_preamp", "gain_db": -3.0 }
```

### `load_preset`
Wczytuje preset z pliku JSON o podanej ścieżce.
```json
{ "cmd": "load_preset", "path": "/home/user/flat_room.json" }
```

### `set_enabled`
Włącza equalizer albo go omija (bypass).
```json
{ "cmd": "set_enabled", "enabled": true }
```

### `set_fir`
Ustawia współczynniki odpowiedzi impulsowej FIR (korekcja pomieszczenia).
Działa przez to samo przekazanie co `set_bands`: wątek IPC odkłada
współczynniki, a **wątek sterujący** backendu audio (nie czasu
rzeczywistego) odbiera je i instaluje. (Nie dzieje się to w callbacku audio —
obliczenie widma filtra to pełne FFT, które kiedyś alokowało pamięć; zob.
`ARCHITECTURE.md`, sekcja 4.1.) Zmiana zaczyna więc działać w ciągu kilku
milisekund, a nie w najbliższym callbacku.

`taps` musi być niepuste, nie dłuższe niż 65536 próbek
(`EqState::kMaxFirTaps`), a wszystkie wartości skończone (linia polecenia
może mieć do 4 MiB, `IpcServer::kMaxLineBytes`, co tyle mieści); za długie, puste i
nieskończone tablice są odrzucane z błędem. Po ustawieniu stopień FIR staje
się aktywny: kolejność wykonania FIR/IIR opisuje `DSP::EqPipeline` w
`ARCHITECTURE.md` §2.4 (najpierw FIR, potem IIR, gdy skonfigurowane są oba).

Współczynniki nie niosą częstotliwości próbkowania. Warstwa krzywej projektu
EQ trafia tu jako współczynniki zaprojektowane dla jednej częstotliwości
(`"fir"` w presecie w wersji 2, przez `eq-curvegen send` albo GUI) i oba
nadawcy najpierw sprawdzają `sample_rate` w `get_state`. Dlatego demon
zapamiętuje częstotliwość, dla której FIR zaprojektowano: opcjonalne
`sample_rate` w `set_fir` (błąd, jeśli to nie jest częstotliwość zgłaszana
przez `get_state`), a bez niego częstotliwość grafu w chwili nadejścia
polecenia. Jeśli graf zmieni potem częstotliwość, backend **nie** odtwarza
współczynników zaprojektowanych dla innej (ich odpowiedź przesunęłaby się w
częstotliwości o stosunek obu częstotliwości): czyści stopień FIR, loguje to,
a `get_state` to zgłasza (`fir.dropped_for_rate`). Krzywa IIR jest, jak
dotąd, przeprojektowywana dla nowej częstotliwości. Trzeba wysłać FIR od
nowa, zaprojektowany dla nowej częstotliwości.
```json
{ "cmd": "set_fir", "taps": [0.5, 0.3, -0.1], "sample_rate": 48000 }
```

### `clear_fir`
Wyłącza stopień FIR i wraca do samego IIR (albo do przepuszczania sygnału,
jeśli pasma też nie są skonfigurowane).
```json
{ "cmd": "clear_fir" }
```

### `get_state`
Pobiera pełny bieżący stan.
```json
{ "cmd": "get_state" }
```

---

## Demon → klient

### Odpowiedź ze stanem (na `get_state`)
```json
{
  "gains_db": [0.0, 1.5, -2.0, 0.0, 0.0, 3.0, 0.0, 0.0, -1.0, 0.0],
  "preamp_db": -3.0,
  "enabled": true,
  "sample_rate": 48000,
  "channels": 2,
  "fir_length": 0,
  "fir": { "taps": 0, "sample_rate": 0, "dropped_for_rate": 0 },
  "running": true,
  "underruns": 0,
  "overruns": 0,
  "latency_frames": 1920,
  "curve": "filters",
  "filters": [ { "type": "PK", "fc": 1000, "q": 2, "gain_db": 6, "enabled": true,
                 "channels": [0] } ],
  "channel_gains_db": [0, -2]
}
```
`curve` mówi, które polecenie ustawiło krzywą jako ostatnie: `"bands"`
(`set_bands`; domyślnie po starcie) albo `"filters"` (`set_filters`).
`filters` to lista zainstalowana przez `set_filters`, łącznie z wyłączonymi
filtrami, a `[]`, gdy krzywą są pasma. Filtr zawężony do części kanałów
wymienia je w `channels`; filtr dla wszystkich kanałów nie ma klucza
`channels`. `channel_gains_db` to wzmocnienia kanałów tej listy (`[]`, gdy
ich nie ma, i gdy krzywą są pasma). `channels` najwyższego poziomu to liczba
kanałów strumienia. `gains_db` to w obu przypadkach
ostatnia krzywa z `set_bands`.
`fir_length` to liczba współczynników aktualnie stosowanych przez `set_fir`
(`0`, gdy FIR nie jest skonfigurowany, czyli wywołano `clear_fir` albo nigdy
go nie ustawiono). `fir` powtarza to jako `taps` i dodaje `sample_rate`,
czyli częstotliwość, dla której zaprojektowano działający FIR (`0`, gdy go
nie ma), oraz `dropped_for_rate`: różne od zera, gdy backend usunął FIR
zaprojektowany dla tej częstotliwości, bo graf przeszedł na inną (zostaje do
następnego `set_fir` / `clear_fir`). `fir_length` bez zmian i po takim
usunięciu wynosi `0`.
`running` jest prawdą, gdy backend przenosi dźwięk (węzeł PipeWire w grafie
albo otwarte strumienie przechwytywania i odtwarzania WASAPI); fałszem z
`--no-audio`, przed otwarciem pierwszego strumienia i podczas ponownego
otwierania takiego, który zawiódł. `underruns` i `overruns` liczą od startu
zdarzenia bufora dryfu backendu WASAPI (okres odtwarzania bez
przechwyconego dźwięku do oddania i przechwycony dźwięk wyrzucony, żeby
bufor wrócił do celu); `latency_frames` to ten cel. Wszystkie trzy zostają
`0` na PipeWire, który ma jeden zegar. Klient mierzący przez demona powinien
porównać oba liczniki przed nagraniem i po nim i odrzucić nagranie, jeśli
któryś się zmienił (`loopback.py --daemon` tak robi).
`sample_rate` to częstotliwość, *dla której* DSP jest
obecnie zaprojektowany. Na PipeWire podąża za zegarem grafu: gdy graf zmieni
częstotliwość, demon ponownie się przygotowuje i przeprojektowuje krzywą na
swoim wątku sterującym, zwykle w ciągu 200 ms, i dopiero wtedy zgłasza nową
wartość. Klient, który potrzebuje, żeby zmiana już obowiązywała, powinien
odpytywać `get_state`, aż `sample_rate` się zgodzi.

### Potwierdzenie (na polecenia zmieniające stan)
```json
{ "ok": true }
```

### Odpowiedź z błędem
```json
{ "ok": false, "error": "invalid gains_db array" }
```
Napis `error` jest escapowany zgodnie z JSON. Niektóre komunikaty powtarzają
fragment żądania (`unknown command: <cmd>`), więc cudzysłowy, ukośniki
wsteczne i znaki sterujące z danych klienta są escapowane, a nie wklejane
wprost — wklejanie dawało odpowiedzi, które nie były poprawnym JSON-em.

Połączenie jest też zrywane, jeśli pojedyncza linia polecenia przekroczy
`IpcServer::kMaxLineBytes` (1 MiB) bez kończącego znaku nowej linii.

---

## Częstotliwości środkowe pasm (standardowe 10 pasm)

| Pasmo | Hz    |
|-------|-------|
| 0     | 31    |
| 1     | 62    |
| 2     | 125   |
| 3     | 250   |
| 4     | 500   |
| 5     | 1000  |
| 6     | 2000  |
| 7     | 4000  |
| 8     | 8000  |
| 9     | 16000 |
