# IPC Protocol — Equalizer Daemon

*English · [Polski](../pl/ipc_protocol.md)*

The daemon exposes a JSON-line protocol over:
- **Linux**: Unix domain socket at `/tmp/eq-daemon.sock`
- **Windows**: Named pipe `\\.\pipe\eq-daemon` — local clients only, and only
  the user the daemon runs as (and SYSTEM) may open it. One daemon per name:
  a second one fails to start.

`eq-daemon --ipc PATH` uses another socket path or pipe name (the tests do,
so a running daemon is never touched). Clients: `curvegen.daemon_ipc`
(`eq-curvegen send --socket`, `loopback.py --daemon`, or the
`EQ_DAEMON_ENDPOINT` environment variable) and the GUI's `IpcClient`.

Each message is a single UTF-8 JSON object followed by `\n` (`\r\n` is
accepted too). One line may be up to 4 MiB, enough for a 65536-tap `set_fir`.

---

## Client → Daemon

### `set_bands`
Set all 10 band gains (dB). Changes are applied immediately (RT-safe atomic swap).
```json
{ "cmd": "set_bands", "gains_db": [0.0, 1.5, -2.0, 0.0, 0.0, 3.0, 0.0, 0.0, -1.0, 0.0] }
```
All ten values must be finite. A `NaN` or `Infinity` is rejected: it would
otherwise reach the biquad, land in the filter history, and make every
subsequent output sample `NaN` forever — no later valid curve can recover
from that.

The bands are 10 peaking filters at the centres listed at the end of this
page, all at Q 1. For anything else — other frequencies, a Q per filter,
shelves, more than ten — use `set_filters`.

### `set_filters`
Replace the curve with a list of up to **128** filters, each with its own
type, frequency, Q and gain (`DSP::FilterBank`). This is how a parametric
auto-EQ, an ISO graphic EQ (15 or 31 bands) and the user's own filters —
the GUI's EQ tab, `eq-curvegen layers --preset` — reach the daemon.
```json
{ "cmd": "set_filters", "filters": [
    { "type": "PK",  "fc": 1000.0, "q": 2.0, "gain_db": 6.0 },
    { "type": "LSC", "fc": 80.0,   "q": 0.7, "gain_db": 4.0 },
    { "type": "HSC", "fc": 8000.0, "q": 0.7, "gain_db": -3.0, "enabled": false } ] }
```
- `type`: one of Equalizer APO's biquads, with its formulas
  (`filters/BiQuad.cpp`; `curvegen/filters.py`): `PK` (peaking), `LSC` /
  `HSC` (low / high shelf by centre frequency, with Q), `LP` / `HP`
  (12 dB/oct low / high-pass; Q 0.7071 is Butterworth), `BP` (band-pass,
  0 dB at Fc), `NO` (notch), `AP` (all-pass). Upper case only. `gain_db` is
  still required for every type but only `PK` and the shelves use it.
  Equalizer APO's other spellings (`LS 12dB` corner shelves, `LPQ`, `BW Oct`)
  and steeper LP / HP are not commands: CurveGen expands them into these
  (`eq-curvegen layers --preset`).
- `fc`, `q`, `gain_db`: required finite numbers, with `0 < fc < Nyquist` of
  the rate the daemon currently runs at, `0 < q ≤ 100` and
  `|gain_db| ≤ 30`.
- `enabled`: optional, default `true`. A disabled filter is kept (and
  reported by `get_state`) but not applied.
- `channels`: optional, a non-empty array of 0-based channel indices
  (0 = left, 1 = right, then Equalizer APO's order; each 0–31) the filter is
  limited to, as Equalizer APO's `Channel:` scopes a filter. Without it the
  filter applies to every channel.
- An empty list is a flat curve. The order does not change the magnitude.

An optional top-level `"channel_gains_db": [g0, g1, ...]` (at most 8 values,
each within ±60 dB) is a gain per channel applied after the filters:
Equalizer APO's `Preamp` under a `Channel:` line, which is what
`eq-curvegen eqapo --match-channels --preset` writes. Channels past the list
get 0 dB. The gains belong to the list: the next `set_filters` without them
clears them, and so does `set_bands`.

```json
{ "cmd": "set_filters", "filters": [
    { "type": "PK", "fc": 70,   "q": 5, "gain_db": -9, "channels": [0] },
    { "type": "PK", "fc": 3000, "q": 2, "gain_db": 7,  "channels": [1] } ],
  "channel_gains_db": [0, -2.0] }
```

The whole list is checked before anything changes: one bad filter rejects
the command and the current curve stays. Errors name the filter by its
position, e.g. `filter 2: q must be in (0, 100]`; more than 128 filters
gives `too many filters (max 128)`.

`set_bands` and `set_filters` replace each other: whichever was sent last is
the curve. Both go through the same control-thread handoff as `set_fir`,
so a change is heard within a few milliseconds. After a sample-rate change
the daemon redesigns the list for the new rate.

### `set_preamp`
Set global preamp gain (dB). Must be a finite number in the range
**[-60, +20] dB**; anything outside that, or a `NaN`/`Infinity`, is rejected
with an error. The bound exists because the audio path turns this value into
`pow(10, gain_db / 20)`: a large enough input overflows to `+Inf`, and
`Inf * 0` (a silent sample) is `NaN`, which then propagates through the rest
of the chain.
```json
{ "cmd": "set_preamp", "gain_db": -3.0 }
```

### `load_preset`
Load a preset from a JSON file path.
```json
{ "cmd": "load_preset", "path": "/home/user/flat_room.json" }
```

### `set_enabled`
Enable or bypass the equalizer.
```json
{ "cmd": "set_enabled", "enabled": true }
```

### `set_fir`
Set the FIR (room-correction) impulse response taps. Applied via the same
handoff as `set_bands`: the IPC thread stages the taps and a non-RT **control
thread** in the audio backend picks them up and installs them. (It is not
applied on the audio callback — computing the filter spectrum runs a full FFT
and used to allocate; see `ARCHITECTURE.md` section 4.1.) Changes therefore
take effect within a few milliseconds rather than on the very next callback.

`taps` must be non-empty, no longer than 65536 samples
(`EqState::kMaxFirTaps`), and all values finite (a command line may be up
to 4 MiB, `IpcServer::kMaxLineBytes`, which holds that many); oversized, empty, and
non-finite arrays are rejected with an error. Once set, the FIR stage becomes
active:
see `DSP::EqPipeline` in `ARCHITECTURE.md` §2.4 for the FIR/IIR execution
order (FIR runs first, then IIR, when both are configured).

Taps carry no sample rate. An EQ project's curve layer arrives here as taps
designed for one rate (a version-2 preset's `"fir"`, through
`eq-curvegen send` or the GUI), and both senders check `get_state`'s
`sample_rate` first. The daemon therefore records the rate a FIR was
designed for: the optional `sample_rate` of `set_fir` (refused with an error
if it is not the rate `get_state` reports), else the graph's rate when the
command arrived. If the graph changes rate afterwards, the backend does
**not** replay taps designed for another rate (their response would move in
frequency by the ratio of the rates): it clears the FIR stage, logs it, and
`get_state` reports it (`fir.dropped_for_rate`). The IIR curve is
redesigned for the new rate as before. Send the FIR again, designed for the
new rate.
```json
{ "cmd": "set_fir", "taps": [0.5, 0.3, -0.1], "sample_rate": 48000 }
```

### `clear_fir`
Disable the FIR stage and fall back to IIR-only (or passthrough, if no
bands are configured either).
```json
{ "cmd": "clear_fir" }
```

### `get_state`
Query full current state.
```json
{ "cmd": "get_state" }
```

---

## Daemon → Client

### State response (to `get_state`)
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
`curve` says which command set the curve last: `"bands"` (`set_bands`; the
default at start-up) or `"filters"` (`set_filters`). `filters` is the list
`set_filters` installed, disabled filters included, and `[]` while the curve
is bands. A filter limited to some channels lists them in `channels`; one for
every channel has no `channels` key. `channel_gains_db` is the list's
per-channel gains (`[]` for none, and while the curve is bands). The
top-level `channels` is the stream's channel count. `gains_db` is the last `set_bands` curve either way.
`fir_length` is the number of taps currently applied by `set_fir` (`0` if
no FIR is configured, i.e. `clear_fir` was called or it was never set).
`fir` repeats it as `taps` and adds `sample_rate`, the rate the running FIR
was designed for (`0` if none), and `dropped_for_rate`: non-zero when the
backend removed a FIR designed for that rate because the graph moved to
another one (it stays until the next `set_fir` / `clear_fir`). `fir_length`
is unchanged and stays `0` after such a drop.
`running` is true while the backend is moving audio (a PipeWire node in the
graph, or the WASAPI capture and render streams open); false with
`--no-audio`, before the first stream opens and while a failed one is being
reopened. `underruns` and `overruns` count the WASAPI backend's drift-buffer
events since start-up (a render period with no captured audio to give it,
and captured audio dropped to bring the buffer back to its target);
`latency_frames` is that target. All three stay `0` on PipeWire, which has a
single clock. A client measuring through the daemon should compare the two
counters before and after a take and discard the take if either moved
(`loopback.py --daemon` does).
`sample_rate` is the rate the DSP is currently *designed for*. On PipeWire it
follows the graph clock: after the graph changes rate, the daemon re-prepares
and redesigns the curve on its control thread, normally within 200 ms, and
only then reports the new value. A client that needs the change to have taken
effect should poll `get_state` until `sample_rate` matches.

### Acknowledgement (to mutating commands)
```json
{ "ok": true }
```

### Error response
```json
{ "ok": false, "error": "invalid gains_db array" }
```
The `error` string is JSON-escaped. Some messages echo part of the request
back (`unknown command: <cmd>`), so quotes, backslashes and control
characters in the client's own input are escaped rather than spliced in raw —
splicing them produced replies that were not parseable JSON.

Connections are also dropped if a single command line exceeds
`IpcServer::kMaxLineBytes` (1 MiB) without a terminating newline.

---

## Band Centre Frequencies (standard 10-band)

| Band | Hz    |
|------|-------|
| 0    | 31    |
| 1    | 62    |
| 2    | 125   |
| 3    | 250   |
| 4    | 500   |
| 5    | 1000  |
| 6    | 2000  |
| 7    | 4000  |
| 8    | 8000  |
| 9    | 16000 |
