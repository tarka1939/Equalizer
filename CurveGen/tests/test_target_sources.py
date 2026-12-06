"""
The "Harman" target's numbers against the publication they come from.

`flatten._HARMAN_DB` was labelled "Harman 2018" with no reference, and no
such 2018 source was found. The values match the "trained listeners"
preferred room curve of Olive, Welti and McMullin (AES 135th Convention,
2013, paper 8994), as reproduced in Toole, Sound Reproduction, 3rd ed.,
2018, fig. 12.7. Neither publishes a table: the reference values below were
read off that figure (300 dpi, referenced to 1 kHz), so they carry about
+/-0.5 dB of reading error. This test keeps the code's curve within 1 dB of
the figure from 40 Hz to 10 kHz -- the range the figure covers -- so a later
edit cannot drift away from the cited source unnoticed.
"""
import numpy as np

from curvegen import flatten

# Toole 3rd ed. fig. 12.7, "Trained listeners only (7)", dB re 1 kHz.
FIG_12_7_TRAINED = {
    40: 4.2, 80: 3.3, 160: 1.8, 315: 0.8, 630: 0.6,
    1250: -0.2, 2500: -1.6, 5000: -3.0, 10000: -4.2,
}


def test_harman_target_follows_olive_2013_trained_listeners():
    hz = np.array(sorted(FIG_12_7_TRAINED), dtype=float)
    want = np.array([FIG_12_7_TRAINED[int(h)] for h in hz])
    have = np.interp(hz, flatten._HARMAN_HZ, flatten._HARMAN_DB)
    assert np.max(np.abs(have - want)) <= 1.0, dict(zip(hz, np.round(have - want, 2)))


def test_harman_target_is_referenced_to_1khz_and_tilts_down():
    at_1k = float(np.interp(1000.0, flatten._HARMAN_HZ, flatten._HARMAN_DB))
    assert abs(at_1k) <= 0.5
    # More bass than treble, as every preferred curve in fig. 12.7.
    assert flatten._HARMAN_DB[1] > 0 > flatten._HARMAN_DB[-2]


def test_harman_target_cites_its_source():
    import inspect
    src = inspect.getsource(flatten)
    assert "8994" in src and "12.7" in src


def test_harman_target_is_interpolated_in_log_frequency():
    """Halfway between two points in octaves is halfway in dB. It used to be
    np.interp in Hz, which put -6.66 dB at 14.1 kHz instead of -7.0."""
    mid = float(np.sqrt(10000.0 * 20000.0))
    assert abs(float(flatten.harman_target_db(mid)) - (-7.0)) < 1e-9
    assert np.allclose(flatten.harman_target_db(flatten._HARMAN_HZ), flatten._HARMAN_DB)
    # Held at the ends, and what the target curve itself adds (flat room, blend 1).
    assert flatten.harman_target_db(10.0) == flatten._HARMAN_DB[0]
    freqs = np.geomspace(10, 24000, 4000)
    at = np.array([30.0, 3536.0, mid])
    want = flatten._target_curve(at, freqs, np.zeros_like(freqs), True, 1.0, rolloff_db=None)
    assert np.allclose(want, flatten.harman_target_db(at), atol=1e-9)
