"""Signal analysis — spectrum, peaks, SNR, demodulation, plots.

Works from IQ or audio files the owner captured on their own
hardware. Receive-only analysis: nothing here transmits, decrypts,
or decodes private communications (see tools/sdr.py refuse_check
for what is refused, plainly).

Two engines:
- numpy, when it is importable. Verified present here as 1.26.4,
  and it ships as a manylinux wheel on PyPI (downloaded and
  checked 2026-11-08), so it can ride along in a wheelhouse for
  offline install. Fast FFT.
- pure standard library, when numpy is absent: a radix-2 FFT
  written here, capped at a 16384-sample segment, and the cap is
  reported in the result. Slower, but real — never a claimed FFT
  that was not computed.

Sample rates are never guessed: raw IQ files carry no rate, so the
owner gives --sample-rate. WAV files carry their own rate.
"""

import array
import cmath
import math
import os
import random
import struct
import wave
from pathlib import Path
from xml.sax.saxutils import escape as _xml_escape

try:
    import numpy as _np
except Exception:  # numpy absent: the pure-stdlib path is used instead
    _np = None

# The module-level name tests and callers use to force the pure path.
np = _np

MAX_IQ_BYTES = 256 * 1024 * 1024  # refuse absurd files, plainly
PURE_FFT_MAX = 16384              # pure-stdlib FFT segment cap


def numpy_available():
    """True when numpy imported cleanly (the fast engine)."""
    return np is not None


def _next_pow2(n):
    p = 1
    while p < n:
        p <<= 1
    return p


def _fft_pure(values):
    """Iterative radix-2 Cooley-Tukey FFT, standard library only.

    Input: list of complex, length a power of two. Output: list of
    complex, same length, unshifted (bin 0 = DC). Raises ValueError
    for a non-power-of-two length.
    """
    n = len(values)
    if n == 0:
        return []
    if n & (n - 1):
        raise ValueError("pure FFT needs a power-of-two length")
    a = list(values)
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j ^= bit
        if i < j:
            a[i], a[j] = a[j], a[i]
    length = 2
    while length <= n:
        wlen = cmath.exp(-2j * math.pi / length)
        half = length // 2
        for i in range(0, n, length):
            w = 1 + 0j
            for k in range(half):
                u = a[i + k]
                v = a[i + k + half] * w
                a[i + k] = u + v
                a[i + k + half] = u - v
                w *= wlen
        length <<= 1
    return a


def _hann(n):
    if n <= 1:
        return [1.0] * n
    return [0.5 * (1.0 - math.cos(2.0 * math.pi * i / (n - 1)))
            for i in range(n)]


def _shift_mags(mags):
    """fftshift for magnitudes: move the zero-frequency bin to the middle."""
    n = len(mags)
    half = n // 2
    return mags[half:] + mags[:half]


# ---------------------------------------------------------------- IQ input

def _read_wav(path):
    """Read a WAV file as real samples. Returns (samples, rate, error).

    Samples are floats in [-1, 1], first channel only when the file
    has more than one. Supports 8/16/24/32-bit PCM.
    """
    try:
        with wave.open(path, "rb") as w:
            rate = w.getframerate()
            width = w.getsampwidth()
            channels = w.getnchannels()
            frames = w.getnframes()
            raw = w.readframes(frames)
    except (wave.Error, OSError) as e:
        return None, None, "could not read WAV file %s (%s)" % (path, e)
    if width == 1:
        vals = [(raw[i * channels] - 128) / 128.0
                for i in range(frames)]
    elif width == 2:
        a = array.array("h")
        a.frombytes(raw)
        if a.itemsize != 2:
            return None, None, "unexpected 16-bit sample size"
        vals = [a[i * channels] / 32768.0 for i in range(frames)]
    elif width == 3:
        vals = []
        for i in range(frames):
            off = i * channels * 3
            vals.append(int.from_bytes(raw[off:off + 3], "little",
                                       signed=True) / 8388608.0)
    elif width == 4:
        a = array.array("i")
        a.frombytes(raw)
        vals = [a[i * channels] / 2147483648.0 for i in range(frames)]
    else:
        return None, None, ("WAV sample width %d bytes is not supported "
                            "(8/16/24/32-bit PCM only)" % width)
    return vals, rate, None


def read_iq(path, fmt=None, sample_rate=None):
    """Read an IQ or WAV capture file.

    fmt: "complex64" (float32 I/Q pairs, the usual file-capture
    format), "u8" (raw unsigned 8-bit I/Q, as rtl-sdr writes it),
    "s16" (signed 16-bit I/Q pairs), or "wav" (real audio, not IQ).
    When fmt is None it is taken from the file extension (.wav ->
    wav, anything else -> complex64).

    sample_rate is required for raw IQ (the file carries no rate)
    and ignored for WAV (the file carries its own). Never guessed.

    Returns a dict with ok / error plus, on success: samples (a
    numpy array when numpy is present, else a list), count, format,
    sample_rate, duration_s, is_iq, engine ("numpy" or "pure-stdlib").
    """
    if not os.path.isfile(path):
        return {"ok": False,
                "error": "no such file: %s" % path}
    if fmt is None:
        fmt = "wav" if path.lower().endswith(".wav") else "complex64"
    fmt = fmt.lower()
    if fmt not in ("complex64", "u8", "s16", "wav"):
        return {"ok": False,
                "error": "unknown IQ format %r (complex64 | u8 | s16 | wav)"
                         % fmt}
    if fmt == "wav":
        samples, rate, err = _read_wav(path)
        if err:
            return {"ok": False, "error": err}
        if not samples:
            return {"ok": False, "error": "WAV file has no samples: %s"
                                          % path}
        if np is not None:
            samples = np.asarray(samples, dtype=float)
        return {"ok": True, "samples": samples, "count": len(samples),
                "format": "wav", "sample_rate": float(rate),
                "duration_s": len(samples) / float(rate),
                "is_iq": False,
                "engine": "numpy" if np is not None else "pure-stdlib",
                "file_size_bytes": os.path.getsize(path)}
    if sample_rate is None or sample_rate <= 0:
        return {"ok": False,
                "error": "raw IQ carries no sample rate — give "
                         "--sample-rate (samples per second, e.g. 2400000)"}
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return {"ok": False, "error": "could not read %s (%s)" % (path, e)}
    if size > MAX_IQ_BYTES:
        return {"ok": False,
                "error": "file is %d bytes — over the %d byte cap, "
                         "split the capture first" % (size, MAX_IQ_BYTES)}
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        return {"ok": False, "error": "could not read %s (%s)" % (path, e)}
    if fmt == "complex64":
        if len(raw) % 8:
            return {"ok": False,
                    "error": "complex64 file size %d is not a multiple "
                             "of 8 bytes (one I/Q pair is 8 bytes)"
                             % len(raw)}
        a = array.array("f")
        a.frombytes(raw)
        pairs = len(a) // 2
        if np is not None:
            samples = np.asarray(a, dtype=float).reshape(pairs, 2)
            samples = samples[:, 0] + 1j * samples[:, 1]
        else:
            samples = [complex(a[2 * i], a[2 * i + 1])
                       for i in range(pairs)]
    elif fmt == "u8":
        if len(raw) % 2:
            return {"ok": False,
                    "error": "u8 IQ file size %d is not a multiple of 2 "
                             "bytes (one I/Q pair is 2 bytes)" % len(raw)}
        pairs = len(raw) // 2
        if np is not None:
            arr = np.frombuffer(raw, dtype=np.uint8).astype(float)
            samples = ((arr[0::2] - 127.5) / 127.5
                       + 1j * (arr[1::2] - 127.5) / 127.5)
        else:
            samples = [complex((raw[2 * i] - 127.5) / 127.5,
                               (raw[2 * i + 1] - 127.5) / 127.5)
                       for i in range(pairs)]
    else:  # s16
        if len(raw) % 4:
            return {"ok": False,
                    "error": "s16 IQ file size %d is not a multiple of 4 "
                             "bytes (one I/Q pair is 4 bytes)" % len(raw)}
        a = array.array("h")
        a.frombytes(raw)
        pairs = len(a) // 2
        if np is not None:
            arr = np.asarray(a, dtype=float).reshape(pairs, 2)
            samples = (arr[:, 0] + 1j * arr[:, 1]) / 32768.0
        else:
            samples = [complex(a[2 * i] / 32768.0, a[2 * i + 1] / 32768.0)
                       for i in range(pairs)]
    if len(samples) == 0:
        return {"ok": False, "error": "file has no samples: %s" % path}
    return {"ok": True, "samples": samples, "count": len(samples),
            "format": fmt, "sample_rate": float(sample_rate),
            "duration_s": len(samples) / float(sample_rate),
            "is_iq": True,
            "engine": "numpy" if np is not None else "pure-stdlib",
            "file_size_bytes": size}


# ---------------------------------------------------------------- spectrum

def spectrum(samples, sample_rate, fft_size=4096, is_iq=True):
    """FFT spectrum of a capture.

    Uses the first fft_size samples (zero-padded to a power of two
    when the capture is shorter). The pure-stdlib engine caps the
    segment at 16384 samples and says so in the result.

    Returns frequencies (Hz, ascending), magnitude_db (dB, a
    full-scale tone reads near 0 dB), peak frequency / level,
    fft_size actually used, and which engine computed it.
    """
    if sample_rate is None or sample_rate <= 0:
        return {"ok": False, "error": "sample rate must be positive"}
    n_avail = len(samples)
    if n_avail == 0:
        return {"ok": False, "error": "no samples to analyse"}
    if np is not None:
        m = min(int(fft_size), n_avail)
        n = _next_pow2(m) if m & (m - 1) else m
        seg = np.zeros(n, dtype=complex)
        seg[:m] = np.asarray(samples[:m], dtype=complex)
        win = np.hanning(n) if n > 1 else np.ones(1)
        spec = np.fft.fft(seg * win)
        mags = np.abs(spec) / float(win.sum())
        mags = 20.0 * np.log10(mags + 1e-12)
        freqs = np.fft.fftfreq(n, d=1.0 / sample_rate)
        if is_iq:
            order = np.argsort(freqs)
            freqs = freqs[order]
            mags = mags[order]
            mags = list(map(float, mags))
            freqs = list(map(float, freqs))
        else:
            half = n // 2 + 1
            freqs = list(map(float, freqs[:half]))
            mags = list(map(float, mags[:half]))
        peak_i = max(range(len(mags)), key=lambda i: mags[i])
        return {"ok": True, "frequencies": freqs, "magnitude_db": mags,
                "peak_freq_hz": freqs[peak_i], "peak_db": mags[peak_i],
                "peak_bin": peak_i, "fft_size": n,
                "method": "numpy", "kind": "iq" if is_iq else "real",
                "sample_rate": float(sample_rate)}
    n = min(int(fft_size), n_avail, PURE_FFT_MAX)
    n_pow = _next_pow2(n)
    capped = n_avail > PURE_FFT_MAX or int(fft_size) > PURE_FFT_MAX
    seg = [complex(s) for s in list(samples[:n])]
    seg += [0j] * (n_pow - n)
    win = _hann(n_pow)
    wsum = sum(win)
    windowed = [seg[i] * win[i] for i in range(n_pow)]
    spec = _fft_pure(windowed)
    mags = [20.0 * math.log10(abs(v) / wsum + 1e-12) for v in spec]
    freqs = [i * sample_rate / n_pow for i in range(n_pow)]
    if is_iq:
        mags = _shift_mags(mags)
        freqs = [(i - n_pow // 2) * sample_rate / n_pow
                 for i in range(n_pow)]
    else:
        half = n_pow // 2 + 1
        freqs = freqs[:half]
        mags = mags[:half]
    peak_i = max(range(len(mags)), key=lambda i: mags[i])
    return {"ok": True, "frequencies": freqs, "magnitude_db": mags,
            "peak_freq_hz": freqs[peak_i], "peak_db": mags[peak_i],
            "peak_bin": peak_i, "fft_size": n_pow,
            "method": "pure-stdlib (segment capped at %d samples)"
                      % PURE_FFT_MAX if capped else "pure-stdlib",
            "kind": "iq" if is_iq else "real",
            "sample_rate": float(sample_rate)}


def find_peaks(spec, top_n=5, min_distance_bins=3):
    """Local maxima of a spectrum, strongest first.

    Returns [{freq_hz, db, bin}]. A bin counts as a peak when it is
    above both neighbours. Peaks closer than min_distance_bins to a
    stronger peak are dropped.
    """
    if not spec.get("ok"):
        return []
    mags = spec["magnitude_db"]
    freqs = spec["frequencies"]
    cand = [i for i in range(1, len(mags) - 1)
            if mags[i] > mags[i - 1] and mags[i] >= mags[i + 1]]
    cand.sort(key=lambda i: mags[i], reverse=True)
    chosen = []
    for i in cand:
        if all(abs(i - j) >= min_distance_bins for j in chosen):
            chosen.append(i)
        if len(chosen) >= top_n:
            break
    return [{"freq_hz": freqs[i], "db": mags[i], "bin": i}
            for i in chosen]


def snr_estimate(spec, peak_bin=None):
    """Peak-vs-noise-floor SNR in dB.

    Signal power is the peak bin; noise power is the median power
    of all other bins (two bins either side of the peak excluded).
    Returns {"snr_db", "peak_db", "noise_floor_db", "note"}.
    """
    if not spec.get("ok"):
        return {"ok": False, "error": "no spectrum to measure"}
    mags = spec["magnitude_db"]
    peak_i = spec["peak_bin"] if peak_bin is None else peak_bin
    peak_db = mags[peak_i]
    others = sorted(10.0 ** (mags[i] / 10.0) for i in range(len(mags))
                    if abs(i - peak_i) > 2)
    if not others:
        return {"ok": False, "error": "too few bins for a noise floor"}
    med = others[len(others) // 2]
    if med <= 0:
        return {"ok": False, "error": "no measurable noise floor"}
    noise_db = 10.0 * math.log10(med)
    return {"ok": True, "snr_db": peak_db - noise_db,
            "peak_db": peak_db, "noise_floor_db": noise_db,
            "note": "peak bin power vs median bin power "
                    "(peak neighbourhood excluded)"}


def occupied_bandwidth(spec, fraction=0.99):
    """Bandwidth holding `fraction` of the total power (default 99%).

    Returns {bandwidth_hz, low_hz, high_hz, fraction}. Frequencies
    are ascending in the spectrum, so the band is found from the
    cumulative power curve.
    """
    if not spec.get("ok"):
        return {"ok": False, "error": "no spectrum to measure"}
    mags = spec["magnitude_db"]
    freqs = spec["frequencies"]
    powers = [10.0 ** (m / 10.0) for m in mags]
    total = sum(powers)
    if total <= 0:
        return {"ok": False, "error": "spectrum holds no power"}
    lo_target = total * (1.0 - fraction) / 2.0
    hi_target = total * (1.0 + fraction) / 2.0
    cum = 0.0
    low = freqs[0]
    high = freqs[-1]
    for i, p in enumerate(powers):
        cum += p
        if cum >= lo_target and low == freqs[0] and i > 0:
            low = freqs[i]
        if cum >= hi_target:
            high = freqs[i]
            break
    return {"ok": True, "bandwidth_hz": high - low, "low_hz": low,
            "high_hz": high, "fraction": fraction}


def analyze_file(path, fmt=None, sample_rate=None, fft_size=4096,
                 top_n=5):
    """Full analysis of one capture: info + spectrum + peaks + SNR
    + occupied bandwidth. One call, one dict, plainly sourced."""
    info = read_iq(path, fmt=fmt, sample_rate=sample_rate)
    if not info["ok"]:
        return info
    spec = spectrum(info["samples"], info["sample_rate"],
                    fft_size=fft_size, is_iq=info["is_iq"])
    if not spec.get("ok"):
        return dict(info, ok=False, error=spec["error"])
    peaks = find_peaks(spec, top_n=top_n)
    snr = snr_estimate(spec)
    obw = occupied_bandwidth(spec)
    out = dict(info)
    out.pop("samples", None)
    out.update({"ok": True, "spectrum": spec, "peaks": peaks,
                "snr": snr, "occupied_bandwidth": obw})
    return out


# ---------------------------------------------------------------- demodulation

def _moving_average(values, window):
    if window <= 1 or len(values) < 2:
        return list(values)
    out = []
    total = 0.0
    for i, v in enumerate(values):
        total += v
        if i >= window:
            total -= values[i - window]
        count = min(i + 1, window)
        out.append(total / count)
    return out


def demod_am(samples, sample_rate):
    """AM demodulation from IQ: envelope, DC removed, lightly smoothed.

    Returns {audio (list of floats), sample_rate, mean, peak}.
    The audio rate is the IQ rate — resampling to an audio rate is
    a separate step, not claimed here.
    """
    if len(samples) == 0:
        return {"ok": False, "error": "no samples to demodulate"}
    env = [abs(s) for s in samples]
    mean = sum(env) / len(env)
    audio = [v - mean for v in env]
    window = max(1, int(sample_rate / 4000)) if sample_rate else 1
    audio = _moving_average(audio, window)
    peak = max((abs(v) for v in audio), default=0.0)
    return {"ok": True, "audio": audio, "sample_rate": float(sample_rate),
            "mean": mean, "peak": peak, "mode": "am"}


def demod_fm(samples, sample_rate):
    """FM demodulation from IQ: instantaneous frequency from the
    phase difference between consecutive samples, DC removed,
    lightly smoothed. Returns {audio, sample_rate, mean, peak}."""
    if len(samples) < 2:
        return {"ok": False, "error": "need at least 2 samples"}
    phases = [math.atan2(s.imag, s.real) for s in samples]
    unwrapped = [phases[0]]
    for p in phases[1:]:
        prev = unwrapped[-1]
        delta = p - phases[len(unwrapped) - 1]
        while delta > math.pi:
            delta -= 2.0 * math.pi
        while delta < -math.pi:
            delta += 2.0 * math.pi
        unwrapped.append(prev + delta)
    freqs = [(unwrapped[i + 1] - unwrapped[i]) * sample_rate
             / (2.0 * math.pi) for i in range(len(unwrapped) - 1)]
    mean = sum(freqs) / len(freqs)
    audio = [v - mean for v in freqs]
    window = max(1, int(sample_rate / 4000)) if sample_rate else 1
    audio = _moving_average(audio, window)
    peak = max((abs(v) for v in audio), default=0.0)
    return {"ok": True, "audio": audio, "sample_rate": float(sample_rate),
            "mean": mean, "peak": peak, "mode": "fm"}


def write_wav(path, audio, sample_rate):
    """Write real audio samples as 16-bit PCM mono WAV (stdlib wave).

    Returns {ok, file, samples, sample_rate} or {ok: False, error}.
    """
    if not audio:
        return {"ok": False, "error": "no audio to write"}
    try:
        # Fresh data dir: the parent may not exist yet
        # (the Workbench projects folder is only created by
        # the drawing tools). Make it, like the other writers
        # in this tree do — a missing folder must never fail
        # a write the user asked for.
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(int(sample_rate))
            frames = b"".join(
                struct.pack("<h", max(-32768, min(32767,
                             int(round(v * 32767.0))))) for v in audio)
            w.writeframes(frames)
    except OSError as e:
        return {"ok": False, "error": "could not write %s (%s)" % (path, e)}
    return {"ok": True, "file": path, "samples": len(audio),
            "sample_rate": int(sample_rate)}


# ---------------------------------------------------------------- SVG plot

def spectrum_svg(spec, peaks, title, out_path):
    """Spectrum plot as a real SVG file (standard library only).

    Downsamples the spectrum to roughly 400 plotted points (peak
    buckets kept), marks the given peaks. Returns {ok, file, bytes,
    points_plotted, peaks_marked} or {ok: False, error}.
    """
    if not spec.get("ok"):
        return {"ok": False, "error": "no spectrum to plot"}
    freqs = spec["frequencies"]
    mags = spec["magnitude_db"]
    width, height = 800, 400
    left, right, top, bottom = 70, 20, 30, 50
    plot_w = width - left - right
    plot_h = height - top - bottom
    lo_f, hi_f = freqs[0], freqs[-1]
    lo_db = min(mags) - 3.0
    hi_db = max(mags) + 3.0
    if hi_db <= lo_db:
        hi_db = lo_db + 1.0

    def x_of(f):
        return left + (f - lo_f) / (hi_f - lo_f) * plot_w

    def y_of(db):
        return top + (hi_db - db) / (hi_db - lo_db) * plot_h

    step = max(1, len(freqs) // 400)
    points = []
    for i in range(0, len(freqs), step):
        chunk = mags[i:i + step]
        j = i + max(range(len(chunk)), key=lambda k: chunk[k])
        points.append((freqs[j], mags[j]))
    poly = " ".join("%.1f,%.1f" % (x_of(f), y_of(db)) for f, db in points)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
        'viewBox="0 0 %d %d">' % (width, height, width, height),
        '<rect width="100%" height="100%" fill="white"/>',
        '<text x="%d" y="20" font-family="sans-serif" font-size="15" '
        'fill="black">%s</text>' % (left, _xml_escape(title)),
    ]
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        db = lo_db + frac * (hi_db - lo_db)
        y = y_of(db)
        lines.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" '
                     'stroke="#dddddd"/>' % (left, y, width - right, y))
        lines.append('<text x="%d" y="%.1f" font-family="sans-serif" '
                     'font-size="11" fill="#555555">%.0f dB</text>'
                     % (left - 62, y + 4, db))
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        f = lo_f + frac * (hi_f - lo_f)
        x = x_of(f)
        label = ("%.1f kHz" % (f / 1000.0)) if abs(f) >= 1000 \
            else ("%.0f Hz" % f)
        lines.append('<text x="%.1f" y="%d" font-family="sans-serif" '
                     'font-size="11" fill="#555555" text-anchor="middle">'
                     '%s</text>' % (x, height - 30, label))
    lines.append('<text x="%d" y="%d" font-family="sans-serif" '
                 'font-size="12" fill="black" text-anchor="middle">'
                 'frequency</text>' % (left + plot_w // 2, height - 8))
    lines.append('<polyline points="%s" fill="none" stroke="#1a5fb4" '
                 'stroke-width="1.5"/>' % poly)
    for p in peaks or []:
        x = x_of(p["freq_hz"])
        y = y_of(p["db"])
        lines.append('<circle cx="%.1f" cy="%.1f" r="4" fill="#c01c28"/>'
                     % (x, y))
        label = ("%.1f kHz" % (p["freq_hz"] / 1000.0)) \
            if abs(p["freq_hz"]) >= 1000 else ("%.0f Hz" % p["freq_hz"])
        lines.append('<text x="%.1f" y="%.1f" font-family="sans-serif" '
                     'font-size="11" fill="#c01c28">%s</text>'
                     % (min(max(x + 6, left), width - 90), max(y - 6, 12),
                        _xml_escape(label)))
    lines.append('</svg>')
    text = "\n".join(lines) + "\n"
    try:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError as e:
        return {"ok": False, "error": "could not write %s (%s)"
                                      % (out_path, e)}
    return {"ok": True, "file": out_path, "bytes": len(text.encode("utf-8")),
            "points_plotted": len(points),
            "peaks_marked": len(peaks or [])}


# ---------------------------------------------------------------- synthesis

def synth_tone(path, freq_hz, sample_rate=48000, duration_s=1.0,
              amplitude=0.8, noise=0.0, seed=1, fmt="complex64",
              mod="none", mod_freq_hz=100.0, mod_depth=0.5):
    """Write a synthetic IQ test file (standard library only).

    A tone at freq_hz, optionally AM or FM modulated at
    mod_freq_hz (AM depth 0..1, FM deviation = mod_depth Hz), plus
    optional white noise (amplitude). fmt: complex64 | u8 | s16.
    The file is a test signal made here, not a real capture — its
    frequency is known exactly, which is what makes it a proof.
    Returns {ok, file, samples, freq_hz, sample_rate, duration_s,
    mod} or {ok: False, error}.
    """
    if sample_rate <= 0 or duration_s <= 0:
        return {"ok": False, "error": "sample rate and duration must be "
                                      "positive"}
    if not 0.0 < amplitude <= 1.0:
        return {"ok": False, "error": "amplitude must be in (0, 1]"}
    if fmt not in ("complex64", "u8", "s16"):
        return {"ok": False, "error": "unknown IQ format %r" % fmt}
    count = int(round(sample_rate * duration_s))
    rng = random.Random(seed)
    vals = []
    for i in range(count):
        t = i / sample_rate
        if mod == "am":
            env = 1.0 + mod_depth * math.sin(2.0 * math.pi
                                            * mod_freq_hz * t)
            sig = amplitude * env * cmath.exp(2j * math.pi
                                              * freq_hz * t)
        elif mod == "fm":
            phase = 2.0 * math.pi * freq_hz * t \
                + (mod_depth / mod_freq_hz) \
                * math.sin(2.0 * math.pi * mod_freq_hz * t)
            sig = amplitude * cmath.exp(1j * phase)
        else:
            sig = amplitude * cmath.exp(2j * math.pi * freq_hz * t)
        if noise:
            sig += complex(rng.gauss(0, noise), rng.gauss(0, noise))
        vals.append(sig)
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            if fmt == "complex64":
                buf = array.array("f")
                for v in vals:
                    buf.extend([v.real, v.imag])
                buf.tofile(f)
            elif fmt == "u8":
                buf = array.array("B")
                for v in vals:
                    buf.extend([
                        max(0, min(255, int(round(v.real * 127.5 + 127.5)))),
                        max(0, min(255, int(round(v.imag * 127.5 + 127.5))))])
                buf.tofile(f)
            else:  # s16
                buf = array.array("h")
                for v in vals:
                    buf.extend([
                        max(-32768, min(32767, int(round(v.real * 32767)))),
                        max(-32768, min(32767, int(round(v.imag * 32767))))])
                buf.tofile(f)
    except OSError as e:
        return {"ok": False, "error": "could not write %s (%s)" % (path, e)}
    return {"ok": True, "file": path, "samples": count,
            "freq_hz": float(freq_hz), "sample_rate": float(sample_rate),
            "duration_s": count / float(sample_rate), "mod": mod,
            "format": fmt}
