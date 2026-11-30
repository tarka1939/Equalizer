"""Exponential-sine-sweep generation and deconvolution (Farina method)."""
import numpy as np


def make_sweep(f1=20.0, f2=20000.0, dur=6.0, sr=48000, fade=0.05, fade_out=None):
    """Farina exponential sine sweep, amplitude 1.0, with raised-cosine fades.

    `fade` seconds at the start, `fade_out` (default `fade`) at the end. A
    fade costs the band it covers, squared by the deconvolution: on an
    exponential sweep its frequency span is a ratio, exp(seconds * L).
    """
    n = int(dur * sr)
    t = np.arange(n) / sr
    K = dur * 2 * np.pi * f1 / np.log(f2 / f1)
    L = np.log(f2 / f1) / dur
    x = np.sin(K * (np.exp(t * L) - 1.0))
    nf = max(1, int(fade * sr))
    w = 0.5 * (1 - np.cos(np.pi * np.arange(nf) / nf))
    x[:nf] *= w
    no = max(1, int((fade if fade_out is None else fade_out) * sr))
    wo = 0.5 * (1 - np.cos(np.pi * np.arange(no) / no))
    x[-no:] *= wo[::-1]
    return x.astype(np.float64)


def inverse_filter(x, f1=20.0, f2=20000.0, dur=6.0, sr=48000):
    """Time-reversed sweep with a -6 dB/octave envelope, so sweep * inverse -> delta."""
    n = len(x)
    t = np.arange(n) / sr
    L = np.log(f2 / f1) / dur
    return (x[::-1] * np.exp(-t * L)).astype(np.float64)


# Samples kept ahead of the IR peak. The deconvolved impulse is band-limited to
# the sweep's 20 Hz floor, so it rings for tens of milliseconds on *both* sides
# of its peak; cutting that pre-ringing off removes low-frequency energy. At
# 256 this cost 0.79 / 0.52 dB at 31 / 62 Hz (offline, through
# load_impulse_response); at 4096 (85 ms at 48 kHz) 0.10 / 0.13 dB, with or
# without noise. Harmonic distortion products land ~0.6 s ahead of the peak for
# a 6 s 20 Hz-20 kHz sweep, so this stays well clear of them.
PRE_PEAK = 4096


def deconvolve(recorded, inv, sr=48000, ir_len=16384):
    """Recover the impulse response, keeping ir_len samples around the peak."""
    n = 1
    while n < len(recorded) + len(inv):
        n *= 2
    full = np.fft.irfft(np.fft.rfft(recorded, n) * np.fft.rfft(inv, n), n)
    peak = int(np.argmax(np.abs(full)))
    pre = min(peak, PRE_PEAK)
    ir = full[peak - pre: peak - pre + ir_len]
    if len(ir) < ir_len:
        ir = np.pad(ir, (0, ir_len - len(ir)))
    m = np.max(np.abs(ir))
    return (ir / m if m > 0 else ir), peak
