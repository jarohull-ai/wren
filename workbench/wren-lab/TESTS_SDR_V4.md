# TESTS — SDR + signals (Wren V4 work, 2026-11-08)

## Baseline (before this work)

Full suite in `~/workspace/noor-helper-ai-v4-sdr/`, run first:

- **262 passed, 1 skipped in 111.99 s** (the 1 skip is the
  no-names packaging gate, which skips without `WREN_PACKAGE_ROOT`).

## New tests (31)

- `tests/test_signals.py` — 18 tests
- `tests/test_sdr.py` — 13 tests

New-test run alone:

```
31 passed in 8.34 s
```

Full suite after this work:

```
293 passed, 1 skipped in 389.38 s
```

262 + 31 = 293. Nothing regressed; the suite stays green.

## What the new tests cover

### IQ parsing (`test_signals.py`)

- Exact-bin tone (1171.875 Hz = bin 100 of a 4096 FFT at 48 kHz):
  peak lands on the bin within 1 Hz.
- Off-bin tone (5000 Hz): peak within one bin width (11.7 Hz).
- Pure-stdlib FFT (numpy forced off) finds the same peak, and
  pure vs numpy agree within one bin on the same tone.
- u8 (rtl-sdr raw) and s16 formats round-trip with the peak intact.
- Two tones in one file (2000 Hz + 8000 Hz) are both found.
- WAV files read as real audio; a 1000 Hz WAV tone peaks at 1000 Hz.
- Short file (100 samples) uses a smaller FFT (128) instead of
  crashing.
- Plain errors: missing file, raw IQ without a sample rate,
  truncated complex64 (size not a multiple of 8), unknown format,
  bad synth inputs (zero rate, amplitude > 1, unknown format).

### Spectrum math

- SNR: tone + noise (0.05) measures above 20 dB, and more than
  10 dB above a noise-only file.
- Occupied bandwidth (99% of power) of a pure tone is under 500 Hz
  and brackets the tone.

### Demodulation

- AM: synthetic AM tone (carrier 5000 Hz, modulation 100 Hz,
  depth 0.5) demodulates to audio correlating > 0.8 with the known
  100 Hz sine; mean level 0.8 matches the tone amplitude.
- FM: synthetic FM tone (deviation 1000 Hz, modulation 100 Hz)
  demodulates to audio correlating > 0.8 with the known 100 Hz
  cosine, peak near 1000 Hz.
- Demodulated audio writes as WAV and reads back with the same
  sample rate and sample count.

### SVG plot

- `spectrum_svg` writes a real file starting `<?xml`, containing
  `<svg`, `<polyline`, the peak label ("5.0 kHz"), and `</svg>`;
  300–450 points plotted.

### Hardware + boundaries (`test_sdr.py`)

- Fake sysfs tree with an RTL-SDR dongle (0bda:2838) is detected
  by name; unknown USB devices are counted, not claimed.
- Empty / missing sysfs tree reports exactly
  "no SDR hardware found" (plus the IQ-file fallback line).
- Real-machine report on this sandbox names the driver pieces it
  checked (rtl-sdr tools, GNU Radio, pyrtlsdr) and says hardware
  is absent.
- `refuse_check` refuses decrypt / GSM / LTE / intercept /
  eavesdrop / spy / transmit / track-a-person / listen-in-on /
  private-conversation purposes, and allows analysing the owner's
  own capture or a public broadcast. The refusal names what IS
  allowed.
- `.grc` generation: file written, contains the IQ path and sample
  rate, parses as YAML (PyYAML present here) with file_format 1,
  the three expected blocks and both connections, and `ran` is
  False with a "NOT run" note. Missing file / bad rate refused.

### CLI smoke tests (subprocess, real `main.py`)

- `sdr hardware` exits 0 and reports hardware status.
- `sdr spectrum` on the synthetic 5000 Hz tone exits 0 and prints
  peak / SNR / occupied bandwidth lines.
- `signal peaks` exits 0 and lists peaks.
- `sdr spectrum --purpose "decrypt a GSM call"` exits non-zero
  with the plain refusal.
- `sdr spectrum` without `--sample-rate` exits non-zero with a
  plain sample-rate error.

## Live proof (not a unit test — real CLI run, 2026-11-08)

Files under `projects/` (see `projects/sdr-tone-proof.md`):

```
sdr synth --freq 5000 --sample-rate 48000 --duration 1 \
    --out projects/tone-5000hz.iq
→ wrote projects/tone-5000hz.iq — 48000 samples at 48000 Hz

sdr spectrum --file projects/tone-5000hz.iq --sample-rate 48000 \
    --plot projects/spectrum-tone-5000hz.svg
→ peak: 5003.9 Hz (-2.6 dB)   [true tone 5000 Hz, one bin = 11.7 Hz]
→ SNR: 194.2 dB               [numerical floor of a noiseless file]
→ occupied bandwidth (99%): 35.2 Hz (4980.5 – 5015.6 Hz)
→ plot: projects/spectrum-tone-5000hz.svg (410 points, 5 peaks marked)

sdr demod --file projects/tone-5000hz-am.iq --sample-rate 48000 \
    --mode am --out projects/demod-tone-5000hz-am.wav
→ mean level: 0.8000, peak: 0.3996  [matches amplitude 0.8, depth 0.5]
```

The 194.2 dB SNR is the honest number for a noiseless synthetic
file (the median bin holds only floating-point noise). It is NOT
presented as a real-world measurement — the unit test with added
noise is the realistic SNR check.

## Device-gated (NOT proven here)

- No real SDR hardware was present (nothing known on USB), so no
  live over-the-air capture was tested. `sdr hardware` says so.
- GNU Radio was not installed, so the `.grc` file was generated
  and YAML-validated only — never run in Companion.
- pyrtlsdr / librtlsdr / rtl-sdr tools were not installed, so no
  live dongle path was exercised.

## No-names check

Ran the same whole-word grep the no-names packaging gate uses
(`tests/test_no_names.py`) over every new or changed file in this
work — the two modules, both test files, the research note, this
report, and the proof note under `projects/` — and found no hits.
(That gate's own file lists the guarded names, so this report
does not repeat them.)

The two hits in `main.py` (lines 2 and 16) and the hits in
`README.md` are pre-existing lines this work did not write; the
lines added by this work are clean.
