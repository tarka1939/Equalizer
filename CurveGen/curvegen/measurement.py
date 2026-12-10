"""
measurement.py — Load and analyse audio measurements for room correction.

Supported inputs:
  - ``load_wav``: any WAV recording (mono or stereo; one channel selected).
    Returns the Welch PSD of the recording as-is.
  - ``load_impulse_response``: a WAV already containing an impulse response
    (e.g. exported from REW). Windows it and takes the magnitude spectrum.

All functions return:
    freqs        : np.ndarray of shape (N,)  — frequency axis in Hz
    magnitude_db : np.ndarray of shape (N,)  — average magnitude in dB
    sample_rate  : int

.. warning::

   **These are raw spectra of the recording, not room transfer functions.**
   Neither loader divides out the excitation signal, so whatever spectrum the
   test signal itself had is baked into the result -- and ``flatten.py`` will
   dutifully "correct" it.

   Concretely: pink noise falls at -3 dB/octave by definition. Measure a
   perfectly flat room with pink noise and ``load_wav`` reports a -3 dB/octave
   slope, which inverts into a +3 dB/octave boost. The generated curve is
   audibly wrong (very bright), and nothing in the current pipeline detects it.

   Until a reference-aware path exists, the usable inputs are:
     - an impulse response measured elsewhere (REW etc.), via
       ``load_impulse_response``, which is already deconvolved; or
     - a ``load_wav`` measurement of a signal that is flat by construction
       (white noise), accepting that this is a poor room-measurement stimulus.

   Reference-aware measurement lives elsewhere and produces impulse
   responses, which ``load_impulse_response`` then reads: the log sweep
   (``tools/sweep.py``, Farina deconvolution), MLS and two-channel pink/white
   noise H1 (``curvegen/excitation.py``). ``load_wav`` is kept for old
   recordings only; it is the single-channel Welch PSD described above.
"""
from __future__ import annotations

import numpy as np
from scipy.io import wavfile
from scipy.signal import welch, get_window
from typing import Tuple


FreqResponse = Tuple[np.ndarray, np.ndarray, int]


# ── Public API ────────────────────────────────────────────────────────────────

def channel_count(path: str) -> int:
    """How many channels a WAV file has.

    Needed before a channel spec like `L,R` can be resolved, because the
    acronym-to-index mapping depends on the layout (see curvegen/channels.py).
    Reads the file rather than guessing; `scipy.io.wavfile` gives a 1-D array
    for mono and (frames, channels) otherwise.
    """
    _, data = wavfile.read(path)
    return 1 if data.ndim == 1 else int(data.shape[1])


def load_wav(path: str, channel: int = 0) -> FreqResponse:
    """
    Load a WAV file and compute its magnitude frequency response via Welch's
    power spectral density estimate.

    Parameters
    ----------
    path    : path to WAV file (16-bit int, 24-bit int, or 32-bit float)
    channel : which channel to use (0 = left)

    Returns
    -------
    freqs, magnitude_db, sample_rate
    """
    sr, data = wavfile.read(path)

    # Normalise to float32 in [-1, 1]
    data = _norm_audio(data)

    # Select channel
    if data.ndim == 2:
        data = data[:, channel % data.shape[1]]

    freqs, psd = welch(data, fs=sr, nperseg=4096, noverlap=2048,
                       window='hann', scaling='density')

    # Convert PSD to dB (add tiny floor to avoid log(0))
    magnitude_db = 10.0 * np.log10(psd + 1e-12)

    return freqs, magnitude_db, sr


def load_impulse_response(path: str, channel: int = 0) -> FreqResponse:
    """
    Treat the WAV file as an impulse response (e.g. from REW or similar).
    Computes the magnitude spectrum via FFT with a Hann window.

    The IR is circularly shifted to put its peak at the centre of the buffer
    before windowing. This is not cosmetic: a Hann window is 0 at index 0 and
    1 at the centre, so windowing an IR *in place* attenuates it by however
    far its peak happens to sit from the file's midpoint. An exported IR
    normally has its peak at or near the start of the file, which is exactly
    where the window is zero -- the direct sound gets multiplied away and the
    resulting "response" is mostly the window's own shape. Measured against a
    known synthetic room, the un-shifted version was wrong by up to 13.7 dB
    (worst at peak-at-sample-0, tapering to ~0 only when the peak already
    happened to land mid-file); with the shift it is within 0.2 dB regardless
    of where the peak sits. A circular shift changes only the phase of the
    spectrum, never ``abs()`` of it, so this cannot distort the magnitude
    result it is protecting.

    It does *not* time-gate the IR: late reflections and the recording's
    noise floor are all still included. On a measurement with a poor noise
    floor (~-40 dB) that alone costs a couple of dB of accuracy.
    """
    sr, data = wavfile.read(path)
    data = _norm_audio(data)
    if data.ndim == 2:
        data = data[:, channel % data.shape[1]]

    freqs, magnitude_db = spectrum_of_ir(data, sr)
    return freqs, magnitude_db, sr


def spectrum_of_ir(data: np.ndarray, sr: int) -> Tuple[np.ndarray, np.ndarray]:
    """(freqs, magnitude_db) of an impulse response held in memory.

    The body of ``load_impulse_response``, shared so that IRs produced in
    memory (``excitation.mls_ir``, ``excitation.h1_ir``) get exactly the same
    view as a file does. See that function for why the peak is centred.
    """
    data = np.asarray(data, dtype=np.float64)
    # Centre the peak, then window the IR to reduce spectral leakage.
    if data.size:
        peak_index = int(np.argmax(np.abs(data)))
        data = np.roll(data, data.size // 2 - peak_index)
    win = get_window('hann', len(data))
    windowed = data * win

    spectrum = np.fft.rfft(windowed)
    freqs    = np.fft.rfftfreq(len(windowed), d=1.0 / sr)

    magnitude_db = 20.0 * np.log10(np.abs(spectrum) + 1e-12)
    return freqs, magnitude_db


def smooth_octave(freqs: np.ndarray, magnitude_db: np.ndarray,
                  fraction: float = 1 / 3) -> Tuple[np.ndarray, np.ndarray]:
    """
    Apply fractional-octave smoothing to a magnitude response.

    For each bin, averages every bin whose frequency falls inside
    ``[fc * 2**(-fraction/2), fc * 2**(fraction/2)]``. Bins at or below 0 Hz
    (the DC bin) pass through untouched.

    Parameters
    ----------
    freqs        : frequency axis in Hz, ascending (must be > 0 for all
                   meaningful bins)
    magnitude_db : magnitude in dB
    fraction     : smoothing width in octaves (default: 1/3 octave)

    Returns
    -------
    freqs (the same object that was passed in), smoothed_db

    Performance
    -----------
    O(N log N). The previous implementation built a full-length boolean mask
    per bin, making it O(N^2) in both time and allocations. That was tolerable
    for a Welch PSD (nperseg=4096 -> ~2k bins) but not for the FFT-resolution
    paths: ``load_impulse_response`` returns one bin per two input samples, so
    a 5-second 48 kHz capture is ~120k bins (~3e10 element operations) and a
    30-second sweep is ~720k bins. `--ir` effectively hung. Windowed means now
    come from a prefix sum plus two binary searches per bin.
    """
    freqs_in = freqs
    freqs_arr = np.asarray(freqs, dtype=float)
    mag_arr = np.asarray(magnitude_db)

    smoothed = np.empty_like(mag_arr)
    if mag_arr.size == 0:
        return freqs_in, smoothed

    # searchsorted needs an ascending axis. Measured axes (welch, rfftfreq)
    # and synthetic log grids all are; sort defensively rather than silently
    # producing nonsense if a caller ever passes something else.
    order = None
    if np.any(np.diff(freqs_arr) < 0):
        order = np.argsort(freqs_arr, kind="stable")
        freqs_sorted = freqs_arr[order]
        mag_sorted = mag_arr[order]
    else:
        freqs_sorted = freqs_arr
        mag_sorted = mag_arr

    f_lo = freqs_sorted * 2.0 ** (-fraction / 2.0)
    f_hi = freqs_sorted * 2.0 ** ( fraction / 2.0)

    # Half-open window [lo, hi), matching the old mask exactly:
    # 'left' gives the first index with freq >= f_lo, 'right' the first with
    # freq > f_hi.
    lo = np.searchsorted(freqs_sorted, f_lo, side="left")
    hi = np.searchsorted(freqs_sorted, f_hi, side="right")

    csum = np.concatenate(([0.0], np.cumsum(mag_sorted, dtype=np.float64)))
    counts = hi - lo
    sums = csum[hi] - csum[lo]

    result = np.array(mag_sorted, dtype=np.float64, copy=True)
    valid = (freqs_sorted > 0) & (counts > 0)
    result[valid] = sums[valid] / counts[valid]

    if order is None:
        smoothed[:] = result
    else:
        smoothed[order] = result
    return freqs_in, smoothed


# ── Smoothing as a setting ────────────────────────────────────────────────────

#: Variable smoothing (Room EQ Wizard's "Var"): 1/48 octave up to VAR_LOW_HZ,
#: 1/3 octave from VAR_HIGH_HZ, the width moving linearly in log-f between.
#: Fine where room modes and a speaker's own resonances are, coarse where the
#: response changes over centimetres of mic position.
VAR_LOW_HZ, VAR_HIGH_HZ = 100.0, 10000.0
VAR_FINE, VAR_COARSE = 1 / 48, 1 / 3

#: What every auto-EQ path fitted to before smoothing became a setting.
DEFAULT_FIT_SMOOTHING = "3"


def variable_fraction(freqs: np.ndarray) -> np.ndarray:
    """Smoothing width (octaves) per frequency for "var" smoothing."""
    f = np.maximum(np.asarray(freqs, dtype=float), 1e-9)
    t = np.clip(np.log10(f / VAR_LOW_HZ) / np.log10(VAR_HIGH_HZ / VAR_LOW_HZ), 0.0, 1.0)
    return VAR_FINE + (VAR_COARSE - VAR_FINE) * t


def parse_smoothing(spec) -> str:
    """Normalise a smoothing setting: "var", "none" (the raw response, every
    FFT bin as it is: the inverse mode's demonstration of why every fit
    smooths), or N for 1/N octave ("6", "1/6", 6 and 0.1667 all mean 1/6).
    Raises ValueError on anything else."""
    s = str(spec).strip().lower()
    if s in ("var", "variable"):
        return "var"
    if s in ("none", "raw", "off"):
        return "none"
    if s.startswith("1/"):
        s = s[2:]
    try:
        v = float(s)
    except ValueError:
        raise ValueError(f"smoothing must be 'var', 'none' or N for 1/N octave, got {spec!r}") from None
    n = v if v >= 1 else 1.0 / v if v > 0 else 0.0
    if not 1 <= n <= 96:
        raise ValueError(f"smoothing 1/{n:g} octave is outside 1/1 .. 1/96")
    return f"{n:g}"


def smooth(freqs: np.ndarray, magnitude_db: np.ndarray, smoothing="3") -> Tuple[np.ndarray, np.ndarray]:
    """smooth_octave by a smoothing setting (see parse_smoothing)."""
    s = parse_smoothing(smoothing)
    if s == "none":
        return np.asarray(freqs, dtype=float).copy(), np.asarray(magnitude_db, dtype=float).copy()
    if s == "var":
        f = np.asarray(freqs, dtype=float)
        if np.any(np.diff(f) < 0):
            raise ValueError("variable smoothing needs an ascending frequency axis")
        return smooth_octave(freqs, magnitude_db, fraction=variable_fraction(f))
    return smooth_octave(freqs, magnitude_db, fraction=1.0 / float(s))


# ── Microphone calibration ────────────────────────────────────────────────────

def load_calibration(path: str) -> Tuple[np.ndarray, np.ndarray]:
    """Read a measurement-microphone calibration file.

    The common format shipped with measurement mics (miniDSP UMIK, Dayton
    iMM/EMM, REW's own export, ``.txt`` / ``.frd`` / ``.cal``): one point per
    line, ``frequency_hz  deviation_db  [phase_deg]``, separated by spaces,
    tabs, commas or semicolons. Any line that does not start with two numbers
    is skipped -- that covers ``*`` / ``#`` comments and the quoted
    ``"Sens Factor =..."`` header a UMIK file starts with. A comma is only a
    separator here, never a decimal mark: ``1000,0.5`` is 1 kHz at +0.5 dB.

    The deviation is the *microphone's* response: what it adds to the truth.
    :func:`apply_calibration` subtracts it. The sensitivity factor in a header
    is not used -- every comparison this project makes is relative (referenced
    to 1 kHz), so absolute SPL never matters.

    Returns (freqs_hz, deviation_db), sorted by frequency, duplicates dropped.
    Raises ValueError when fewer than two usable points are found, so a wrong
    file (a WAV, a config) fails loudly instead of calibrating with nothing.
    """
    # The same text format as a target curve file (target.read_freq_db).
    from .target import read_freq_db
    return read_freq_db(path, "calibration data")


def apply_calibration(freqs: np.ndarray, magnitude_db: np.ndarray,
                      calibration: Tuple[np.ndarray, np.ndarray]) -> np.ndarray:
    """Remove a microphone's own response from a measured magnitude.

    Interpolated on a log-frequency axis; outside the calibrated range the
    nearest end value is held (``np.interp``'s behaviour), which is the usual
    convention and keeps a short file from inventing a slope. Bins at or below
    0 Hz pass through unchanged.
    """
    cal_hz, cal_db = calibration
    freqs = np.asarray(freqs, dtype=float)
    out = np.array(magnitude_db, dtype=float, copy=True)
    pos = freqs > 0
    out[pos] -= np.interp(np.log10(freqs[pos]), np.log10(cal_hz), cal_db)
    return out


# ── Helpers ───────────────────────────────────────────────────────────────────

def _norm_audio(data: np.ndarray) -> np.ndarray:
    """Normalise integer PCM to float32 in [-1, 1]."""
    if data.dtype == np.int16:
        return data.astype(np.float32) / 32768.0
    if data.dtype == np.int32:
        return data.astype(np.float32) / 2_147_483_648.0
    if data.dtype == np.uint8:
        return (data.astype(np.float32) - 128.0) / 128.0
    # Already float
    return data.astype(np.float32)


# -- background noise: the silence recorded before each take -----------------
#
# capture.measure_take records SILENCE_S of silence before it plays anything
# and writes, next to the IR, "<ir stem>.snr.json": the spectrum of that
# silence and of the recording while the excitation played, both 1/6-octave
# smoothed, in the same (relative) units. Where the two are within
# DEFAULT_MIN_SNR_DB of each other the speaker is not heard above the room,
# so whatever the IR shows there is noise: a dead zone the auto-EQ must not
# correct (flatten.passband's valid_hz). The ratio is the recording's, before
# the deconvolution's processing gain, so it is the cautious one: the IR itself
# is cleaner than this says.

SNR_SUFFIX = ".snr.json"
SNR_SCHEMA = "eq-snr/1"
DEFAULT_MIN_SNR_DB = 10.0


def snr_sidecar_path(ir_path: str) -> str:
    import os
    return os.path.splitext(ir_path)[0] + SNR_SUFFIX


def noise_spectra(silence: np.ndarray, signal: np.ndarray, sr: int) -> dict:
    """1/6-octave spectra (dB, same relative units) of the silence before a
    take and of the recording while the excitation played, and their ratio."""
    silence = np.asarray(silence, dtype=np.float64)
    signal = np.asarray(signal, dtype=np.float64)
    n = int(min(8192, len(silence), len(signal)))
    if n < 256:
        raise ValueError("too little silence to measure the background noise "
                         f"({len(silence)} samples)")
    f, pn = welch(silence, fs=sr, nperseg=n)
    _, ps = welch(signal, fs=sr, nperseg=n)
    keep = f > 0
    f, pn, ps = f[keep], pn[keep] + 1e-30, ps[keep] + 1e-30
    fs_, noise_db = smooth_octave(f, 10 * np.log10(pn), fraction=1 / 6)
    _, signal_db = smooth_octave(f, 10 * np.log10(ps), fraction=1 / 6)
    # What the speaker added above the noise (the recording holds both).
    excess = np.maximum(10 ** ((signal_db - noise_db) / 10) - 1.0, 1e-3)
    return {"freqs": fs_, "signal_db": signal_db, "noise_db": noise_db,
            "snr_db": 10 * np.log10(excess)}


def write_snr(ir_path: str, spectra: dict, silence_s: float) -> str:
    """Write `noise_spectra`'s result next to the IR; returns the path."""
    import json
    path = snr_sidecar_path(ir_path)
    g = np.geomspace(10.0, float(spectra["freqs"][-1]), 600)

    def on(key):
        return [round(float(v), 2) for v in
                np.interp(np.log10(g), np.log10(spectra["freqs"]), spectra[key])]
    doc = {"schema": SNR_SCHEMA, "silence_s": float(silence_s),
           "freqs": [round(float(v), 2) for v in g],
           "signal_db": on("signal_db"), "noise_db": on("noise_db"), "snr_db": on("snr_db")}
    with open(path, "w", encoding="ascii") as fh:
        json.dump(doc, fh)
    return path


def load_snr(ir_path: str):
    """The IR's noise sidecar as {freqs, signal_db, noise_db, snr_db} arrays,
    or None when there is none (IRs measured before 2026-12-01, or elsewhere)."""
    import json
    import os
    path = snr_sidecar_path(ir_path)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    if doc.get("schema") != SNR_SCHEMA:
        raise ValueError(f"{path}: not an {SNR_SCHEMA} file")
    out = {k: np.asarray(doc[k], dtype=float) for k in ("freqs", "signal_db", "noise_db", "snr_db")}
    out["silence_s"] = float(doc.get("silence_s", 0.0))
    return out


def snr_range(freqs: np.ndarray, snr_db: np.ndarray,
              min_snr_db: float = DEFAULT_MIN_SNR_DB) -> Tuple[float, float]:
    """(low, high): the range around the mid band (200 Hz - 2 kHz) where the
    speaker is heard at least `min_snr_db` above the background, found the
    way flatten.passband finds the roll-off: walking outward from the mid
    band to the first point (1/3-octave smoothed) that falls short. Whatever
    comes back above the threshold past that point is not trusted. If even
    the mid band falls short, the whole range is returned: then the noise
    recording, not the speaker, is what is wrong."""
    f = np.asarray(freqs, dtype=float)
    s = np.asarray(snr_db, dtype=float)
    ok = f > 0
    f, s = f[ok], s[ok]
    grid = np.geomspace(max(f.min(), 1.0), f.max(), int(np.log2(f.max() / max(f.min(), 1.0)) * 12) + 2)
    lvl = np.interp(np.log10(grid), np.log10(f), s)
    lvl = np.convolve(np.pad(lvl, 2, mode="edge"), np.ones(5) / 5, mode="valid")  # ~1/3 octave
    good = lvl >= float(min_snr_db)
    mid = np.nonzero((grid >= 200) & (grid <= 2000) & good)[0]
    if mid.size == 0:
        return float(grid[0]), float(grid[-1])
    lo_i, hi_i = int(mid[0]), int(mid[-1])
    while lo_i > 0 and good[lo_i - 1]:
        lo_i -= 1
    while hi_i < grid.size - 1 and good[hi_i + 1]:
        hi_i += 1
    return float(grid[lo_i]), float(grid[hi_i])
