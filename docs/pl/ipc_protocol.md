# Protokół IPC — demon Equalizera

*[English](../en/ipc_protocol.md) · Polski*

Demon udostępnia protokół JSON-line przez:
- **Linux**: gniazdo domeny Unix `/tmp/eq-daemon.sock`
- **Windows**: potok nazwany `\\.\pipe\eq-daemon`

Każda wiadomość to pojedynczy obiekt JSON w UTF-8 zakończony znakiem `\n`.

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

`taps` musi być niepuste, nie dłuższe niż 4096 próbek
(`EqState::kMaxFirTaps`), a wszystkie wartości skończone; za długie, puste i
nieskończone tablice są odrzucane z błędem. Po ustawieniu stopień FIR staje
się aktywny: kolejność wykonania FIR/IIR opisuje `DSP::EqPipeline` w
`ARCHITECTURE.md` §2.4 (najpierw FIR, potem IIR, gdy skonfigurowane są oba).
```json
{ "cmd": "set_fir", "taps": [0.5, 0.3, -0.1] }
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
  "fir_length": 0
}
```
`fir_length` to liczba współczynników aktualnie stosowanych przez `set_fir`
(`0`, gdy FIR nie jest skonfigurowany, czyli wywołano `clear_fir` albo nigdy
go nie ustawiono). `sample_rate` to częstotliwość, *dla której* DSP jest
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
