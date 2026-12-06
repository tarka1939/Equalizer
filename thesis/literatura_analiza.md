# Analysis of the `biblio/` literature (2026-12-05)

The three archives in `D:\repos\Equalizer\biblio` (`Akustyka.rar`, `Akustyka 1.rar`,
`L01_Literatura.zip`) were extracted next to themselves. The folder is ignored by
git (`.gitignore`, `biblio/`): the books are copyrighted. Only Garrett is open
access (CC BY). The archives are kept, so every removed file can be restored.

## 1. What is there

| File (after renaming) | Notes |
|---|---|
| `L01_Literatura/Muller - Measuring Transfer-Functions and Impulse Responses (...2008).pdf` | Chapter 5 (pp. 65-85) of a Springer handbook, most likely *Handbook of Signal Processing in Acoustics* (Havelock, Kuwano, Vorländer, eds., 2008); confirm the book details before citing. **Highly relevant.** |
| `L01_Literatura/Tomczyk - Zastosowanie metod MLS i swept sine (PITB 2010).pdf` | Prace ITB - Kwartalnik nr 4 (156), 2010, from p. 27. Polish, peer-reviewed. **Relevant.** |
| `L01_Literatura/MLS Theory (notatka).pdf` | 9-page chapter from someone's project report, no author or source. Good explanation, but **not citable**. |
| `Akustyka/Toole - Sound Reproduction (3rd ed., 2018).pdf` | Routledge 2018: already cited as `toole2018`. **Most relevant book.** |
| `Akustyka/Toole, Olive, Welti - Sound Reproduction (4th ed., 2026).pdf` | Routledge 2026, ISBN 978-1-032-76193-0, DOI 10.4324/9781003477495. Newest edition, co-authored by Olive and Welti. |
| `Akustyka/Toole - Sound Reproduction (1st ed., 2008).pdf` | Superseded by the 3rd and 4th editions; don't cite. |
| `Akustyka/Toole - Music, Rooms and Listeners (Acoustics Today, 2013).pdf` | Acoustics Today 9(2), April 2013, pp. 36-43 (the old filename said "ECHOES 2004"; it is the 2013 essay). **Relevant**: a short version of Toole's position on room EQ. |
| `Akustyka 1/Everest, Pohlmann - Master Handbook of Acoustics (5th ed., 2009).pdf` | McGraw-Hill 2009. Room modes, comb filters, measurement software. Background. |
| `Akustyka 1/Everest - Master Handbook of Acoustics (4th ed., 2001).pdf` | Superseded by the 5th edition. |
| `Akustyka/Garrett - Understanding Acoustics (2nd ed., 2020).pdf` | Springer/ASA Press 2020, open access, DOI 10.1007/978-3-030-44787-8. A rigorous derivation of room modes and the Schroeder frequency (section 13.2.2). |
| `Akustyka/Hartmann - Principles of Musical Acoustics (2013).pdf` | Springer 2013. Auditory system, loudness, critical bands. Background only. |
| `Akustyka/Cook (ed.) - Music, Cognition, and Computerized Sound (1999).pdf` | MIT Press 1999. Psychoacoustics. Background only. |
| `Akustyka/Mommertz - Acoustics and Sound Insulation (2008).pdf` | Birkhäuser/Detail 2008. Building acoustics; little overlap with the project. |
| `Akustyka/Sanner, Hoffmann - Pomiar parametrow akustycznych (slajdy).pdf` | Student slides (reverberation time, absorption, insulation); mostly images. **Not citable.** |

**Removed:** 12 byte-identical copies (checked by SHA-256), plus 5 same-edition
duplicates:
- an image-only scan of Everest 4th ed.;
- a second PDF and an EPUB of Toole 4th ed.;
- a reflowed copy and an EPUB of Hartmann.

Different editions were kept.

## 2. For the thesis

Ranked by value. Section numbers refer to the thesis chapters.

1. **Transition (Schroeder) frequency, 2.2.**
   - The thesis says "ok. 150-300 Hz [@toole2018]", but Toole himself gives "200-400 Hz" (3rd ed. 12.2.3) and "about 300-400 Hz" (13.2.3) for domestic rooms, and "around 200-300 Hz" (Acoustics Today 2013).
   - Toole also warns that the formula assumes a diffuse field, which small, absorptive rooms do not have. He calls it a *transition region*, not a sharp frequency (3rd ed. 6.1). The constant 2000 is from Schroeder's 1996 paper; the original was 4000.
   - Suggested fix: "ok. 200-400 Hz", plus one sentence on the caveat.
   - Garrett 13.2.2 derives the formula properly: three modes within one mode's -3 dB bandwidth, Δf = 2.2/T60. That is a better source for the equation than Toole.

2. **Q of room modes, which justifies the parametric Q range, 2.2 / 6.4.** From Garrett (13.33), a mode's Q = f·T60/2.2. A 40 Hz mode in a room with T60 = 0.4 s has Q ≈ 7. That explains why the auto-EQ needs Q up to 10 (`q_range` 0.5-10), and why a fixed graphic EQ with Q ≈ 1-4 cannot match such a mode.

3. **Why EQ works below the transition frequency, 2.4 (minimum phase).** Room modes behave as minimum-phase systems, so matched parametric EQ cuts the peak *and* the ringing. Toole shows this with waterfall plots (3rd ed. 8.2.4; 4th ed. 14.5.9: a 42 Hz mode cut by 14 dB). This is the physical basis for the thesis's minimum-phase argument, which currently cites only signal theory.

4. **Limits of room correction above the transition frequency: missing from the thesis.** Toole (3rd ed. 12.2.3 and 13.2.3; 4th ed. 1.5.4; Acoustics Today 2013) argues that above about 300 Hz:
   - a single-microphone room curve mixes up the loudspeaker's response, its directivity and reflections;
   - reflections are not minimum-phase and cannot be equalised;
   - "correcting" them can make a good loudspeaker worse.

   A reviewer may well raise this. Suggestions:
   - add a paragraph to 2.2 "Konsekwencje dla korekcji";
   - add a sentence to 8.3 "Ograniczenia";
   - present the project's safeguards (passband and SNR limits, notch skipping in inverse mode, a limited number of filters) as partial answers;
   - list "frequency-dependent correction limits" under future work.

5. **Don't boost narrow interference dips, 6.4.** Toole 13.1: a narrow dip is local cancellation, and boosting it adds a resonance that is heard everywhere else. That supports the inverse mode's notch protection (`find_notches`), which the thesis can cite. **But** the parametric solver keeps any filter that fills a dip of 1 dB or more (`MIN_DIP_DB`), which goes the other way (see 3.2 below). Describe that honestly or change it.

6. **Target curve, 2.8.**
   - Already supported by toole2018 and toole2026 (olive2013 dropped: not read in full).
   - Toole 3rd ed. 12.3 and 13.3 add the reasoning: a flat-on-axis loudspeaker *always* produces a downward-tilted room curve. A flat room-curve target therefore means too little bass and too much treble. The ITU/EBU flat targets are off by about 0.4 dB/octave.
   - Toole also explains the bass preference: listening is quieter than mixing, and the equal-loudness contours apply.
   - Adding one or two sentences would strengthen the "nachylona krzywa" option and the default choice.

7. **Measurement methods, 2.7.**
   - **Müller 2008** is the best single source and could replace or supplement some of the AES citations:
     - deconvolution, and the "wire" reference measurement;
     - dual-channel H1/H2 estimation and the coherence-based SNR, γ²/(1−γ²);
     - why periodic noise needs one warm-up period;
     - sweeps separate harmonic distortion into negative time and can be played 15-20 dB louder than pseudo-random noise;
     - pink or low-shelf pre-emphasis to get past low-frequency noise.
   - **Tomczyk 2010** is a Polish peer-reviewed source citing PN-EN ISO 18233:2006. Its measurements show MLS and swept sine give nearly identical results, with swept sine more robust to time variance and distortion. Polish reviewers like national sources.
   - The thesis's MLS paragraph should say that the first period is discarded and that the period must be longer than the reverberation. The project does both: `excitation.mls_ir`, order 16 = 1.49 s.
   - It should also justify the MLS default technically, not only as "the supervisor's preference": the test level is low (−30 dBFS) so distortion is small, and in the anechoic run (run 14) the three methods agreed to within 0.2 dB.

8. **Resolution and smoothing, 2.3.**
   - Toole 14.1.3: the traditional 1/3-octave RTA versus 1/20 octave, which Olive found to give the best quality predictions.
   - Toole 4th ed. 14.5.9: excessive smoothing hides resonances, and "a graphic-type equalizer with fixed filters is not effective".
   - This directly backs the thesis's story of moving from the 10-band graphic EQ to the parametric solver.

9. **Spatial averaging, 4.3 / 8.3.** Toole 14.1.3 covers what spatial averaging helps with and what it hides. Cite it in the existing "single position" limitation.

10. **Psychoacoustics, optional.** Hartmann (ch. 11-12) and Cook (ch. 6-7) could support "1/3 octave ≈ critical band" and the equal-loudness argument. They are not needed if Toole is cited.

**Bibliography:**
- Keep `toole2018` (3rd ed.) as the main Toole reference. Add the 4th edition only for claims that appear only there, such as 14.5.9 on smoothing and graphic EQ.
- Add: Müller 2008 (book details to confirm), Tomczyk 2010, Garrett 2020, Toole 2013 (Acoustics Today), Everest & Pohlmann 2009 (only if a claim needs it).
- Don't cite: the MLS note, Sanner & Hoffmann's slides, Toole 1st ed., Everest 4th ed.

## 3. For the project

### 3.1 What the literature confirms

- **MLS capture:** discarding period 0 and averaging the rest (`excitation.mls_ir`) is exactly the procedure in the MLS note and in Müller (2.2). A period of 1.49 s exceeds typical domestic reverberation times (0.3-0.5 s), so there is no time aliasing.
- **Noise method:** H1 with coherence (`excitation.py`) is the textbook dual-channel method (Müller 2.1).
- **Minimum-phase correction below the transition frequency:** physically justified (Toole 8.2.4 / 14.5.9).
- **Parametric instead of fixed graphic bands, with Q up to 10:** justified (Garrett 13.33, Toole 4th ed. 14.5.9).
- **The SNR/passband guard:** matches Müller's point that noise in an IR is not removed by deconvolution, only kept out by SNR.

### 3.2 Gaps and risks, roughly by impact

1. **No frequency-dependent limit above the transition frequency.** The auto-EQ fits the whole passband with the same freedom (any Q up to 10, any gain within `max_gain`). Toole's main warning is about exactly this. Possible changes:
   - above about 300-500 Hz, allow only low-Q (broad) filters or cap boosts;
   - or fade the correction from full below the transition to a broad tilt above it.

   This is what tools like Dirac and REW's "limit above X Hz" do.
2. **The parametric solver fills dips.** `MIN_DIP_DB` (1 dB) keeps a filter *because* it fills a dip. Only inverse mode skips narrow notches (`layers.find_notches`). Toole 13.1 says this adds a resonance heard everywhere except at the microphone. Consider applying notch skipping in parametric mode too, at least above the transition frequency, or capping boosts more tightly than cuts.
3. **The parametric fit is smoothed to 1/3 octave by default** (`layers.MODE_SMOOTHING["parametric"] = "3"`). Toole (4th ed. 14.5.9) says excessive smoothing prevents matching a mode's Q. Variable smoothing already exists (`--fit-smoothing var`: 1/48 octave below 100 Hz) and would match the literature better below the transition frequency. Worth measuring in L3 before changing the default.
4. **The "Harman 2018" target has no source.** `flatten._HARMAN_DB` (+4 dB at 40 Hz, −9 dB at 20 kHz) is not cited anywhere in the code. It should be checked against Olive 2013 / Toole 3rd ed. fig. 12.4d and 12.7 and given a source. Its top end (−9 dB at 20 kHz, about −2.3 dB/octave above 1.25 kHz) looks steeper than Toole's idealised room curve. The default target is still flat, which Toole says sounds too bright.
5. **Single microphone position.** Toole and Everest both recommend spatial averaging, at least for the low-frequency correction. A "measure N positions, power-average" mode in `livetest.py capture` would be a modest addition, already listed as future work.
6. **No loopback reference.** Müller's single-channel method measures the converter chain once with a wire, so its response is removed. Sweep and MLS here deconvolve against the digital signal, so the DAC/ADC response stays in the result. That's negligible for the MAYA44, but it can matter on cheap interfaces. The noise/H1 method already uses the played signal as its reference.
7. **Sweep level.** If the MLS default is kept, Müller's argument (sweeps can play 15-20 dB louder at the same distortion) is worth one line in the docs as the reason to switch to sweep in noisy rooms.
