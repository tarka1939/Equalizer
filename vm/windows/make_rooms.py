"""Write the synthetic room impulse responses the Windows VM tests correct.

  python make_rooms.py <out-dir>

synthetic_ir.wav   TEST_PLAN.md 2.1: +8 dB at 125 Hz, -6 dB at 2 kHz
room_L.wav         LIVE_TEST_PLAN.md L2.3: +8 dB at 125 Hz Q1, -6 dB at 2 kHz Q1
room_R.wav         LIVE_TEST_PLAN.md L2.3: +6 dB at 80 Hz Q3, +4 dB at 5 kHz Q2

Each is a cascade of known peaking biquads, delayed 120 samples like a real
export and normalised to a 1.0 peak, so CurveGen sees what a measurement would
give it and the correct answer is known exactly.
"""
import sys
from pathlib import Path

import numpy as np
import scipy.io.wavfile as wav
import scipy.signal as sg

from curvegen.response import _peaking_biquad_coeffs

SR, N = 48000, 16384
ROOMS = {
    "synthetic_ir": [(125.0, 1.0, 8.0), (2000.0, 1.0, -6.0)],
    "room_L": [(125.0, 1.0, 8.0), (2000.0, 1.0, -6.0)],
    "room_R": [(80.0, 3.0, 6.0), (5000.0, 2.0, 4.0)],
}


def main(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for name, room in ROOMS.items():
        ir = np.zeros(N)
        ir[0] = 1.0
        for fc, q, g in room:
            b0, b1, b2, a1, a2 = _peaking_biquad_coeffs(fc, q, g, SR)
            ir = sg.lfilter([b0, b1, b2], [1.0, a1, a2], ir)
        ir = np.concatenate([np.zeros(120), ir])[:N]
        wav.write(out / f"{name}.wav", SR, (ir / np.max(np.abs(ir))).astype(np.float32))
        print(f"wrote {out / name}.wav  {room}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
