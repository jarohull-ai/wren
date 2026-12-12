"""Tests for tools/signals.py — IQ parsing, spectrum, SNR, demod,
SVG plots. Every frequency claim is checked against a synthetic
tone made here at a known frequency: the peak must land on it.
"""

import array
import math
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import signals

FS = 48000
BIN = FS / 4096  # 11.71875 Hz


def _corr(a, b):
    n = min(len(a), len(b))
    a, b = a[:n], b[:n]
    ma = sum(a) / n
    mb = sum(b) / n
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    den = math.sqrt(sum((x - ma) ** 2 for x in a)
                    * sum((y - mb) ** 2 for y in b))
    return num / den if den else 0.0


def _write_complex64(path, samples):
    buf = array.array("f")
    for v in samples:
        buf.extend([v.real, v.imag])
    with open(path, "wb") as f:
        buf.tofile(f)


class SignalsTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _tone(self, name, freq, **kw):
        path = str(self.dir / name)
        r = signals.synth_tone(path, freq, sample_rate=FS,
                               duration_s=1.0, **kw)
        self.assertTrue(r["ok"], r)
        return path

    def test_tone_peak_on_exact_bin(self):
        # 1171.875 Hz is exactly bin 100 of a 4096 FFT at 48 kHz.
        path = self._tone("exact.iq", 1171.875)
        rep = signals.analyze_file(path, sample_rate=FS, fft_size=4096)
        self.assertTrue(rep["ok"], rep)
        self.assertAlmostEqual(rep["spectrum"]["peak_freq_hz"],
                               1171.875, delta=1.0)

    def test_tone_peak_off_bin_within_one_bin(self):
        path = self._tone("offbin.iq", 5000.0)
        rep = signals.analyze_file(path, sample_rate=FS, fft_size=4096)
        self.assertTrue(rep["ok"], rep)
        self.assertAlmostEqual(rep["spectrum"]["peak_freq_hz"],
                               5000.0, delta=BIN)
        self.assertEqual(rep["spectrum"]["method"], "numpy")

    def test_pure_stdlib_fft_finds_same_peak(self):
        path = self._tone("pure.iq", 5000.0)
        saved = signals.np
        try:
            signals.np = None
            rep = signals.analyze_file(path, sample_rate=FS,
                                       fft_size=4096)
        finally:
            signals.np = saved
        self.assertTrue(rep["ok"], rep)
        self.assertTrue(rep["spectrum"]["method"].startswith("pure-stdlib"),
                        rep["spectrum"]["method"])
        self.assertAlmostEqual(rep["spectrum"]["peak_freq_hz"],
                               5000.0, delta=BIN)

    def test_pure_and_numpy_agree(self):
        path = self._tone("agree.iq", 3000.0)
        rep_np = signals.analyze_file(path, sample_rate=FS, fft_size=1024)
        saved = signals.np
        try:
            signals.np = None
            rep_pure = signals.analyze_file(path, sample_rate=FS,
                                            fft_size=1024)
        finally:
            signals.np = saved
        self.assertAlmostEqual(rep_np["spectrum"]["peak_freq_hz"],
                               rep_pure["spectrum"]["peak_freq_hz"],
                               delta=FS / 1024)

    def test_snr_tone_above_noise(self):
        tone = self._tone("snr-tone.iq", 5000.0, noise=0.05)
        rep = signals.analyze_file(tone, sample_rate=FS, fft_size=4096)
        self.assertTrue(rep["snr"]["ok"], rep["snr"])
        self.assertGreater(rep["snr"]["snr_db"], 20.0)
        noise_path = str(self.dir / "noise.iq")
        rng = random.Random(7)
        _write_complex64(noise_path,
                         [complex(rng.gauss(0, 0.2), rng.gauss(0, 0.2))
                          for _ in range(FS)])
        rep_n = signals.analyze_file(noise_path, sample_rate=FS,
                                     fft_size=4096)
        self.assertTrue(rep_n["snr"]["ok"], rep_n["snr"])
        self.assertGreater(rep["snr"]["snr_db"],
                           rep_n["snr"]["snr_db"] + 10.0)

    def test_occupied_bandwidth_narrow_for_pure_tone(self):
        path = self._tone("obw.iq", 5000.0)
        rep = signals.analyze_file(path, sample_rate=FS, fft_size=4096)
        obw = rep["occupied_bandwidth"]
        self.assertTrue(obw["ok"], obw)
        self.assertLess(obw["bandwidth_hz"], 500.0)
        self.assertLessEqual(obw["low_hz"], 5000.0)
        self.assertGreaterEqual(obw["high_hz"], 5000.0)

    def test_two_tones_both_found(self):
        path = str(self.dir / "two.iq")
        samples = []
        for i in range(FS):
            t = i / FS
            samples.append(0.6 * complex(math.cos(2 * math.pi * 2000 * t),
                                         math.sin(2 * math.pi * 2000 * t))
                           + 0.6 * complex(math.cos(2 * math.pi * 8000 * t),
                                           math.sin(2 * math.pi * 8000 * t)))
        _write_complex64(path, samples)
        rep = signals.analyze_file(path, sample_rate=FS, fft_size=4096,
                                   top_n=5)
        found = [p["freq_hz"] for p in rep["peaks"]]
        self.assertTrue(any(abs(f - 2000.0) <= BIN for f in found), found)
        self.assertTrue(any(abs(f - 8000.0) <= BIN for f in found), found)

    def test_am_demod_recovers_modulation(self):
        path = self._tone("am.iq", 5000.0, mod="am", mod_freq_hz=100.0,
                          mod_depth=0.5)
        rep = signals.read_iq(path, sample_rate=FS)
        self.assertTrue(rep["ok"], rep)
        r = signals.demod_am(list(rep["samples"]), FS)
        self.assertTrue(r["ok"], r)
        self.assertAlmostEqual(r["mean"], 0.8, delta=0.05)
        ref = [math.sin(2 * math.pi * 100.0 * i / FS)
               for i in range(len(r["audio"]))]
        self.assertGreater(_corr(r["audio"], ref), 0.8)

    def test_fm_demod_recovers_modulation(self):
        path = self._tone("fm.iq", 5000.0, mod="fm", mod_freq_hz=100.0,
                          mod_depth=1000.0)
        rep = signals.read_iq(path, sample_rate=FS)
        self.assertTrue(rep["ok"], rep)
        r = signals.demod_fm(list(rep["samples"]), FS)
        self.assertTrue(r["ok"], r)
        self.assertAlmostEqual(r["peak"], 1000.0, delta=150.0)
        # Instantaneous frequency follows cos, not sin (derivative
        # of the sine phase term).
        ref = [math.cos(2 * math.pi * 100.0 * i / FS)
               for i in range(len(r["audio"]))]
        self.assertGreater(_corr(r["audio"], ref), 0.8)

    def test_demod_wav_roundtrip(self):
        path = self._tone("am2.iq", 5000.0, mod="am", mod_freq_hz=100.0,
                          mod_depth=0.5)
        rep = signals.read_iq(path, sample_rate=FS)
        r = signals.demod_am(list(rep["samples"]), FS)
        wav_path = str(self.dir / "demod.wav")
        w = signals.write_wav(wav_path, r["audio"], FS)
        self.assertTrue(w["ok"], w)
        back = signals.read_iq(wav_path)
        self.assertTrue(back["ok"], back)
        self.assertEqual(back["format"], "wav")
        self.assertFalse(back["is_iq"])
        self.assertEqual(back["sample_rate"], float(FS))
        self.assertEqual(back["count"], len(r["audio"]))

    def test_wav_real_spectrum(self):
        wav_path = str(self.dir / "tone.wav")
        signals.write_wav(wav_path,
                          [0.8 * math.sin(2 * math.pi * 1000.0 * i / FS)
                           for i in range(FS)], FS)
        rep = signals.analyze_file(wav_path, fft_size=4096)
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["spectrum"]["kind"], "real")
        self.assertAlmostEqual(rep["spectrum"]["peak_freq_hz"],
                               1000.0, delta=BIN)

    def test_svg_plot_is_real_svg(self):
        path = self._tone("plot.iq", 5000.0)
        rep = signals.analyze_file(path, sample_rate=FS, fft_size=4096)
        out = str(self.dir / "spectrum.svg")
        r = signals.spectrum_svg(rep["spectrum"], rep["peaks"],
                                 "Spectrum — plot.iq", out)
        self.assertTrue(r["ok"], r)
        text = Path(out).read_text(encoding="utf-8")
        self.assertTrue(text.startswith("<?xml"))
        self.assertIn("<svg", text)
        self.assertIn("<polyline", text)
        self.assertIn("5.0 kHz", text)
        self.assertIn("</svg>", text)
        self.assertGreaterEqual(r["points_plotted"], 300)
        self.assertLessEqual(r["points_plotted"], 450)

    def test_u8_and_s16_formats(self):
        for fmt in ("u8", "s16"):
            path = self._tone("fmt-%s.iq" % fmt, 5000.0, fmt=fmt)
            rep = signals.analyze_file(path, fmt=fmt, sample_rate=FS,
                                       fft_size=4096)
            self.assertTrue(rep["ok"], rep)
            self.assertEqual(rep["format"], fmt)
            self.assertAlmostEqual(rep["spectrum"]["peak_freq_hz"],
                                   5000.0, delta=BIN)

    def test_read_errors_are_plain(self):
        missing = signals.read_iq(str(self.dir / "nope.iq"),
                                  sample_rate=FS)
        self.assertFalse(missing["ok"])
        self.assertIn("no such file", missing["error"])
        path = self._tone("norate.iq", 5000.0)
        norate = signals.read_iq(path)
        self.assertFalse(norate["ok"])
        self.assertIn("sample rate", norate["error"])
        bad = str(self.dir / "bad.iq")
        Path(bad).write_bytes(b"\x00" * 5)
        trunc = signals.read_iq(bad, sample_rate=FS)
        self.assertFalse(trunc["ok"])
        self.assertIn("multiple of 8", trunc["error"])
        unknown = signals.read_iq(path, fmt="zzz", sample_rate=FS)
        self.assertFalse(unknown["ok"])

    def test_short_file_uses_smaller_fft(self):
        path = str(self.dir / "short.iq")
        signals.synth_tone(path, 5000.0, sample_rate=FS,
                           duration_s=100 / FS)
        rep = signals.analyze_file(path, sample_rate=FS, fft_size=4096)
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["spectrum"]["fft_size"], 128)

    def test_synth_rejects_bad_inputs(self):
        r = signals.synth_tone(str(self.dir / "x.iq"), 5000.0,
                               sample_rate=0)
        self.assertFalse(r["ok"])
        r = signals.synth_tone(str(self.dir / "x.iq"), 5000.0,
                               amplitude=2.0)
        self.assertFalse(r["ok"])
        r = signals.synth_tone(str(self.dir / "x.iq"), 5000.0,
                               fmt="zzz")
        self.assertFalse(r["ok"])

    def test_writes_create_missing_parent_dirs(self):
        # Found by the NS PC V13 live Workbench check (2026-11-10):
        # on a fresh data dir the Workbench projects folder does
        # not exist yet, so "Make a test tone" failed with "could
        # not write ... (No such file or directory)". The writers
        # make their parent dirs now — a missing folder must never
        # fail a write the user asked for.
        nested = self.dir / "new" / "deep"
        wav_path = str(nested / "tone.wav")
        w = signals.write_wav(
            wav_path,
            [0.5 * math.sin(2 * math.pi * 440 * i / FS) for i in range(800)],
            FS)
        self.assertTrue(w["ok"], w)
        self.assertTrue((nested / "tone.wav").exists())
        iq_path = str(nested / "tone.iq")
        r = signals.synth_tone(iq_path, 440.0, sample_rate=FS,
                               duration_s=0.1)
        self.assertTrue(r["ok"], r)
        self.assertTrue((nested / "tone.iq").exists())


if __name__ == "__main__":
    unittest.main()
