"""Music listening for Wren (order 2026-11-13) — hear what the PC
is playing and say what kind of music it is, in plain words.

This is a *listener*, not a maker. The music maker (tools/
music_gen.py, MusicGen) only makes tunes — words in, tune out,
one way only. This module takes sound in and gives words back:
what kind of music is playing, what mood it has, what
instruments are in it. It cannot name a song, and it cannot
transcribe lyrics — those are different jobs, and this module
never pretends otherwise.

The model (verified Nov 13 from the Hugging Face model card):
laion/larger_clap_music — CLAP trained specifically on music,
Apache-2.0 (free, commercial use allowed) — converted to ONNX
by akashiclibrary-dev/larger_clap_music (repo
akashiclibrary-dev/larger_clap_music). The conversion is
FP32, opset 17, weights unchanged, nothing retrained; the
config, tokenizer and processor files are LAION's, re-saved.
Files in models/larger_clap_music/:

    onnx/audio_model.onnx   ClapAudioModelWithProjection
                            (input input_features [1, 1, 1001, 64],
                             output audio_embeds [1, 512])
    onnx/text_model.onnx    ClapTextModelWithProjection
                            (inputs input_ids, attention_mask,
                             output text_embeds [N, 512])
    tokenizer.json, vocab.json, merges.txt, tokenizer_config.json,
    preprocessor_config.json, config.json

This is the BIG version, at full size, as ordered — not the
small INT8 compromise. The general-CLAP ONNX
(Xenova/clap-htsat-unfused) is NOT used here: it is the
general model, not the music-tuned one, and this module must
never pretend it is the music model.

How it runs: one 10-second window from the PC's own sound
(the WASAPI loopback tap, tools/system_audio.py — the
cleanest signal, exactly what the PC is playing, nothing
else), turned into a log-mel spectrogram and scored against
a fixed label set by zero-shot CLAP: 10 genres, 6 moods,
8 instruments. The scores are guesses with numbers — the
reply always carries the hedge, never one word as if
certain. Low scores mean "I'm not sure".

Feature pipeline (to match the published CLAP processor):
48 kHz mono, centred STFT, 1024-point FFT, hop 480, Hann
window, 64 mel bins, log(mel + 1e-6). The exact numbers are
the published processor parameters. Numerical parity with
Hugging Face's own processor has NOT been measured — the
20-clip sandbox comparison was waived by the owner, so that
check is owed whenever real clips are run through it, and
until then the scores are reported as the module's own
scores, not as calibrated probabilities. The cosine
thresholds below (SURE_COS, MAYBE_COS) are starting
guesses for the same reason — tune them when real-clip
measurements exist, not before.

Runtime: onnxruntime + numpy, both guarded imports. On the
T430 the reported path is onnxruntime==1.16.0, said to be
the last version that works without AVX2 — that is a lead,
not a proven fact. It has to be proven by trying the import
on her machine. Until then this feature is UNPROVEN on the
T430, and the features file and Guide say so plainly.

Gates: ask-only, no new switch. Master OFF
refuses plainly. It never listens continuously, never
records, never keeps a history of what was heard, and
nothing leaves the machine — the audio window is thrown
away after the listen. The model files are offered
ask-first at install time, never bundled and never fetched
silently. The MiniLM pair stays the only always-installed
models.

Honest limits, stated in-app and in every result:
- Windows only for the tap (WASAPI loopback is a Windows
  sound feature). On Linux the tap is unavailable and the
  listener says so instead of faking a listen.
- It will not name a song. Genre/mood/instrument labels are
  not identity.
- It will not transcribe lyrics reliably. Sung words over
  instruments defeat speech recognisers built for clean
  spoken words.
- Mood labels are the weakest part — "happy" vs "energetic"
  vs "party" overlap heavily. Mood is always reported with
  the widest hedge, and left out entirely when its score
  is low.
- A 10-second window takes seconds to process on a weak
  machine — maybe longer than the window itself. "What's
  playing right now" is really "what was playing a few
  seconds ago". Ask-and-wait, never a live ticker.
- The GUI listen blocks the window while it listens (10 s
  of capture plus inference time). A background listen that
  reports back without freezing the window is a follow-up,
  not in this build.

Mic and TV-reference inputs come later, not now. Song
naming (local fingerprint library, then an opt-in online
lookup) is a separate build.
"""

import json
import math
import os
import re
import struct
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
MODELS_DIR = BASE / "models"

# The music-tuned CLAP, as an ONNX conversion (see module
# docstring). FP32, the big version — never the INT8
# compromise, never the general-CLAP ONNX.
MODEL_REPO = "akashiclibrary-dev/larger_clap_music"
MODEL_DIR_NAME = "larger_clap_music"
AUDIO_MODEL_FILE = "onnx/audio_model.onnx"
TEXT_MODEL_FILE = "onnx/text_model.onnx"
TOKENIZER_FILES = ("tokenizer.json", "vocab.json", "merges.txt",
                   "tokenizer_config.json", "preprocessor_config.json",
                   "config.json")

# One listen is one 10-second window — the native shape of the
# CLAP processor.
WINDOW_SECONDS = 10
SAMPLE_RATE = 48000
N_FFT = 1024
HOP = 480
N_MELS = 64
FRAMES_PER_WINDOW = 1001
EMBED_DIM = 512

# CLAP scores are cosine similarities between the audio
# embedding and each label's text embedding. The softmax
# temperature is the CLAP convention (logit scale ~100); the
# exact learned scale lives in the weights, so the softmax
# numbers are relative, not calibrated probabilities — the
# hedges below read the cosines, not the softmax.
LOGIT_SCALE = 100.0
# Starting guesses for the hedges (see module docstring):
# tune them when real-clip measurements exist.
SURE_COS = 0.35
MAYBE_COS = 0.25
CLOSE_GAP = 0.03

# Silence: below this RMS (0.0-1.0 of full scale) a captured
# window counts as nothing playing — normal, not an error.
SILENCE_RMS = 0.005

# The fixed label set for v1: 10 genres, 6 moods, 8
# instruments. Each label is (plain word, phrase the model
# is asked). The phrases are natural words because CLAP
# scores whatever words it is given.
GENRES = [("rock", "rock music"), ("pop", "pop music"),
          ("jazz", "jazz music"), ("classical", "classical music"),
          ("hip hop", "hip hop music"),
          ("electronic", "electronic music"),
          ("country", "country music"), ("folk", "folk music"),
          ("blues", "blues music"), ("metal", "metal music")]
MOODS = [("happy", "a happy song"), ("sad", "a sad song"),
         ("calm", "a calm song"), ("energetic", "an energetic song"),
         ("angry", "an angry song"), ("romantic", "a romantic song")]
INSTRUMENTS = [("piano", "piano"), ("guitar", "guitar"),
               ("drums", "drums"), ("bass", "bass guitar"),
               ("violin", "violin"), ("trumpet", "trumpet"),
               ("flute", "flute"), ("singing", "singing")]

_SESSION_CACHE = {}


def model_dir(base=None):
    """Where the listener model lives. WREN_MUSIC_LISTEN_MODEL
    overrides it (tests / a user-supplied model); otherwise
    models/larger_clap_music next to this package."""
    override = os.environ.get("WREN_MUSIC_LISTEN_MODEL")
    if override:
        return Path(override)
    root = Path(base) if base is not None else BASE
    return root / "models" / MODEL_DIR_NAME


def missing_model_files(model_dir_path=None):
    """Relative paths of the listener model files that are not
    on disk, in load order. Empty means the model is in place."""
    mdir = Path(model_dir_path) if model_dir_path is not None \
        else model_dir()
    missing = []
    for rel in (AUDIO_MODEL_FILE, TEXT_MODEL_FILE) + TOKENIZER_FILES:
        if not (mdir / rel).is_file():
            missing.append(rel)
    return missing


def model_status(base=None):
    """Plain one-line reason the listener cannot run for want
    of its model files, or "" when the model is in place."""
    missing = missing_model_files(model_dir(base))
    if not missing:
        return ""
    return ("The music listener model is missing "
            "(models/%s — %s not found) — music listening cannot "
            "run until the model files are in place. The "
            "installer offers the model first, ask-first, and "
            "never fetches it silently."
            % (MODEL_DIR_NAME, ", ".join(missing)))


def runtime_status():
    """Plain one-line reason the listener cannot run for want
    of its runtime (onnxruntime + numpy), or "" when both
    import. Never raises."""
    try:
        import onnxruntime  # noqa
    except Exception:
        return ("onnxruntime is not installed — music listening "
                "cannot run on this PC yet. The installer offers "
                "it ask-first; on an old PC without AVX2 the "
                "reported version to try is onnxruntime 1.16.0, "
                "which still has to be proven on that machine.")
    try:
        import numpy  # noqa
    except Exception:
        return ("numpy is not installed — music listening cannot "
                "run on this PC yet.")
    return ""


def gate_status(switches=None):
    """Plain one-line reason the listener cannot run for a
    gate (master OFF), or "" when the gates
    allow a listen. ``switches`` is a dict, or None to read
    the live switches file."""
    try:
        from tools import system_audio as sysaudio
        s = switches if isinstance(switches, dict) \
            else sysaudio.read_switches()
    except Exception:
        s = switches if isinstance(switches, dict) else {}
    if not s.get("master", True):
        return ("The master switch is OFF, so I cannot listen to " "music right now. Turn the Master switch on in the Switches tab to listen to music.")
    return ""


def listener_status(switches=None, base=None):
    """The first plain reason music listening cannot run, or
    "" when it can. Checks run in the order a listen would
    hit them: gates first, then the runtime, then the model
    files, then the platform (the tap is Windows-only)."""
    reason = gate_status(switches)
    if reason:
        return reason
    reason = runtime_status()
    if reason:
        return reason
    reason = model_status(base)
    if reason:
        return reason
    if os.name != "nt":
        return ("Music listening is Windows only — hearing the "
                "PC's own sound needs the Windows loopback tap, "
                "so this PC cannot listen to what it is playing. "
                "Nothing is faked.")
    return ""


# --- Byte-level BPE tokenizer (RoBERTa, from the repo's own files) ---

def _bytes_to_unicode():
    """The GPT-2/RoBERTa byte-to-unicode table, built the
    standard way: printable bytes map to themselves, the rest
    map to unicode codepoints above 256. No magic table."""
    bs = (list(range(ord("!"), ord("~") + 1))
          + list(range(ord("¡"), ord("¬") + 1))
          + list(range(ord("®"), ord("ÿ") + 1)))
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return dict(zip(bs, (chr(c) for c in cs)))


def _get_pairs(word):
    """Adjacent pairs in a tuple of symbols, in order."""
    pairs = set()
    prev = word[0]
    for ch in word[1:]:
        pairs.add((prev, ch))
        prev = ch
    return pairs


class _BPETokenizer:
    """A small byte-level BPE tokenizer that reads the model
    repo's own vocab.json + merges.txt. Only what short label
    phrases need: split on spaces, BPE each word, wrap with
    <s> ... </s>. Never raises out of encode() — a missing
    piece is a plain RuntimeError naming it."""

    def __init__(self, vocab, merges):
        self.vocab = vocab
        self.bpe_ranks = {pair: i for i, pair in enumerate(merges)}
        self.byte_encoder = _bytes_to_unicode()
        self.cache = {}

    @classmethod
    def from_dir(cls, model_dir_path):
        mdir = Path(model_dir_path)
        try:
            vocab = json.loads((mdir / "vocab.json").read_text(
                encoding="utf-8"))
        except Exception as exc:
            raise RuntimeError(
                "could not read the listener tokenizer (%s: %s)"
                % (mdir / "vocab.json", exc))
        merges = []
        try:
            lines = (mdir / "merges.txt").read_text(
                encoding="utf-8").splitlines()
        except Exception as exc:
            raise RuntimeError(
                "could not read the listener merges (%s: %s)"
                % (mdir / "merges.txt", exc))
        for line in lines:
            if not line or line.startswith("#version"):
                continue
            parts = line.split(" ")
            if len(parts) == 2:
                merges.append((parts[0], parts[1]))
        return cls(vocab, merges)

    def _bpe(self, token):
        if token in self.cache:
            return self.cache[token]
        word = tuple(token)
        if len(word) == 1:
            self.cache[token] = token
            return token
        pairs = _get_pairs(word)
        while True:
            bigram = min(pairs,
                         key=lambda p: self.bpe_ranks.get(
                             p, float("inf")))
            if bigram not in self.bpe_ranks:
                break
            first, second = bigram
            new_word = []
            i = 0
            while i < len(word):
                try:
                    j = word.index(first, i)
                except ValueError:
                    new_word.extend(word[i:])
                    break
                new_word.extend(word[i:j])
                i = j
                if (word[i] == first and i < len(word) - 1
                        and word[i + 1] == second):
                    new_word.append(first + second)
                    i += 2
                else:
                    new_word.append(word[i])
                    i += 1
            word = tuple(new_word)
            if len(word) == 1:
                break
            pairs = _get_pairs(word)
        out = " ".join(word)
        self.cache[token] = out
        return out

    def encode(self, text):
        """(input_ids, attention_mask) for one short phrase,
        wrapped with <s> ... </s> as the RoBERTa text encoder
        expects."""
        words = (text or "").strip().split()
        if not words:
            raise RuntimeError("cannot tokenize an empty label")
        bos = self.vocab.get("<s>", 0)
        eos = self.vocab.get("</s>", 2)
        ids = [bos]
        for wi, word in enumerate(words):
            # Bytes first, then the space marker: the space is
            # byte 0x20, which the byte encoder maps to "Ġ"
            # (U+0120). Prefixing the literal "Ġ" character and
            # then UTF-8-encoding it would split it into two
            # bytes and break the merge table.
            raw = word.encode("utf-8")
            if wi:
                raw = b" " + raw
            chars = "".join(self.byte_encoder[b] for b in raw)
            for piece in self._bpe(chars).split(" "):
                if piece not in self.vocab:
                    raise RuntimeError(
                        "the listener tokenizer has no piece for "
                        "%r in %r" % (piece, text))
                ids.append(self.vocab[piece])
        ids.append(eos)
        return ids, [1] * len(ids)


# --- Log-mel features (stdlib only; matches the published CLAP processor) ---

def _fft(values):
    """Iterative radix-2 FFT on a list of complex numbers, in
    place. Length must be a power of two."""
    n = len(values)
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j |= bit
        if i < j:
            values[i], values[j] = values[j], values[i]
    length = 2
    while length <= n:
        ang = -2.0 * math.pi / length
        wlen = complex(math.cos(ang), math.sin(ang))
        for i in range(0, n, length):
            w = 1 + 0j
            half = length // 2
            for k in range(half):
                u = values[i + k]
                v = values[i + k + half] * w
                values[i + k] = u + v
                values[i + k + half] = u - v
                w *= wlen
        length <<= 1
    return values


def _hann_window(n):
    if n <= 1:
        return [1.0] * n
    return [0.5 - 0.5 * math.cos(2.0 * math.pi * i / (n - 1))
            for i in range(n)]


def _mel_filterbank(n_fft=N_FFT, n_mels=N_MELS, sr=SAMPLE_RATE,
                    f_min=0.0, f_max=24000.0):
    """64 triangular mel filters over the FFT bins (HTK mel
    scale). Returns a list of 64 filters, each a list of
    (n_fft // 2 + 1) weights."""
    def hz_to_mel(f):
        return 2595.0 * math.log10(1.0 + f / 700.0)

    def mel_to_hz(m):
        return 700.0 * (10.0 ** (m / 2595.0) - 1.0)

    mel_min, mel_max = hz_to_mel(f_min), hz_to_mel(f_max)
    mel_points = [mel_min + (mel_max - mel_min) * i / (n_mels + 1)
                  for i in range(n_mels + 2)]
    hz_points = [mel_to_hz(m) for m in mel_points]
    bins = [int((n_fft + 1) * f / sr) for f in hz_points]
    n_bins = n_fft // 2 + 1
    filters = []
    for m in range(1, n_mels + 1):
        filt = [0.0] * n_bins
        for k in range(bins[m - 1], bins[m]):
            filt[k] = ((k - bins[m - 1])
                       / max(1, bins[m] - bins[m - 1]))
        for k in range(bins[m], bins[m + 1]):
            filt[k] = ((bins[m + 1] - k)
                       / max(1, bins[m + 1] - bins[m]))
        filters.append(filt)
    return filters


_MEL_FILTERS = None


def _get_mel_filters():
    global _MEL_FILTERS
    if _MEL_FILTERS is None:
        _MEL_FILTERS = _mel_filterbank()
    return _MEL_FILTERS


def log_mel_features(samples, sr=SAMPLE_RATE):
    """Log-mel spectrogram of 48 kHz mono float samples: one
    frame per HOP samples, centred (reflect-padded by half a
    window, as the published processor does), Hann window,
    1024-point FFT, 64 mel bins, log(mel + 1e-6). Returns a
    list of frames, each a list of 64 floats. Short input
    returns its few frames; empty input returns []."""
    samples = [float(v) for v in (samples or [])]
    if len(samples) < 2:
        return []
    # Reflect-pad by half a window so the first frame is
    # centred on the first sample (the published shape is
    # 1001 frames for a 10-second window).
    pad = N_FFT // 2
    if len(samples) > pad + 1:
        left = samples[pad:0:-1]
        right = samples[-2:-pad - 2:-1]
    else:
        left = [0.0] * pad
        right = [0.0] * pad
    padded = left + samples + right
    window = _hann_window(N_FFT)
    filters = _get_mel_filters()
    n_bins = N_FFT // 2 + 1
    frames = []
    for start in range(0, len(padded) - N_FFT + 1, HOP):
        frame = padded[start:start + N_FFT]
        spectrum = _fft([complex(frame[i] * window[i], 0.0)
                         for i in range(N_FFT)])
        power = [spectrum[k].real ** 2 + spectrum[k].imag ** 2
                 for k in range(n_bins)]
        mel = []
        for filt in filters:
            energy = 0.0
            for k in range(n_bins):
                if filt[k]:
                    energy += filt[k] * power[k]
            mel.append(math.log(energy + 1e-6))
        frames.append(mel)
    return frames


def _resample_float_mono(raw, rate, channels, out_rate=SAMPLE_RATE):
    """Float32 interleaved PCM bytes -> mono float samples at
    out_rate, linear interpolation. Empty input returns []."""
    if not raw or rate <= 0 or channels <= 0:
        return []
    n_frames = len(raw) // (4 * channels)
    if n_frames == 0:
        return []
    floats = struct.unpack("<%df" % (n_frames * channels),
                           raw[:4 * n_frames * channels])
    if channels == 1:
        mono = list(floats)
    else:
        mono = [sum(floats[i * channels:(i + 1) * channels]) / channels
                for i in range(n_frames)]
    if rate == out_rate:
        return mono
    if rate % out_rate == 0:
        step = rate // out_rate
        return [sum(mono[i * step:(i + 1) * step]) / step
                for i in range(n_frames // step)]
    ratio = rate / float(out_rate)
    n_out = int(n_frames / ratio)
    out = []
    for j in range(n_out):
        pos = j * ratio
        i = int(pos)
        frac = pos - i
        a = mono[i]
        b = mono[i + 1] if i + 1 < n_frames else mono[-1]
        out.append(a + (b - a) * frac)
    return out


def rms_level(samples):
    """RMS amplitude of float samples, 0.0-1.0 of full scale.
    Empty input is silence (0.0)."""
    if not samples:
        return 0.0
    total = 0.0
    for v in samples:
        total += v * v
    return (total / len(samples)) ** 0.5


# --- ONNX sessions + scoring ---

def _load_sessions(model_dir_path=None, _ort=None):
    """(audio_session, text_session) for the listener model,
    cached per model dir. Raises RuntimeError with a plain
    message when the runtime or the files cannot load.
    ``_ort`` is test injection only (a fake onnxruntime
    module); production passes none."""
    mdir = Path(model_dir_path) if model_dir_path is not None \
        else model_dir()
    key = str(mdir)
    if key in _SESSION_CACHE:
        return _SESSION_CACHE[key]
    ort = _ort
    if ort is None:
        try:
            import onnxruntime as ort
        except Exception:
            raise RuntimeError(
                "onnxruntime is not installed — music listening "
                "cannot run on this PC yet.")
    try:
        audio = ort.InferenceSession(
            str(mdir / AUDIO_MODEL_FILE),
            providers=["CPUExecutionProvider"])
        text = ort.InferenceSession(
            str(mdir / TEXT_MODEL_FILE),
            providers=["CPUExecutionProvider"])
    except Exception as exc:
        raise RuntimeError(
            "could not load the music listener model (%s: %s)"
            % (mdir, exc))
    _SESSION_CACHE[key] = (audio, text)
    return audio, text


def _normalise(vec):
    """A 512-dim embedding as a unit vector (a list of
    floats). The projection models already normalise; this
    is defensive, so a cosine is a dot product either way."""
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _softmax(values, scale=LOGIT_SCALE):
    """Softmax over cosine similarities times the CLAP logit
    scale. Returns probabilities in the same order."""
    top = max(values) if values else 0.0
    exps = [math.exp((v - top) * scale) for v in values]
    total = sum(exps) or 1.0
    return [e / total for e in exps]


def score_audio(samples, labels_by_kind=None, extra_labels=(),
                sessions=None, tokenizer=None, base=None):
    """Score one 48 kHz mono window against the label sets.
    Returns a result dict:

        {"genre": [(key, cosine, prob), ...] best first,
         "mood": [...], "instruments": [...],
         "asked": (key, cosine, prob, rank) or None,
         "frames": <number of log-mel frames>,
         "silent": False}

    ``labels_by_kind`` is a dict of kind -> [(key, phrase)];
    the fixed sets are the default. ``extra_labels`` are
    (kind, key, phrase) triples scored as well — a free-form
    word for an "is there X in this?" question is scored
    against its kind and reported in "asked" with its rank.
    ``sessions`` is (audio_session, text_session) and
    ``tokenizer`` a _BPETokenizer — both test injection only;
    production loads the real ones. Never raises for a bad
    score: a failure to run the model raises RuntimeError
    with a plain message."""
    import numpy as np

    kinds = labels_by_kind or {
        "genre": GENRES, "mood": MOODS, "instruments": INSTRUMENTS}
    frames = log_mel_features(samples)
    if not frames:
        raise RuntimeError(
            "there was no audio to listen to in that window.")
    # One 10-second window is 1001 frames; a shorter window
    # is zero-padded, a longer one is cut to its first 10 s.
    feats = frames[:FRAMES_PER_WINDOW]
    while len(feats) < FRAMES_PER_WINDOW:
        feats.append([0.0] * N_MELS)
    audio_session, text_session = sessions or _load_sessions(
        model_dir(base))
    if tokenizer is None:
        tokenizer = _BPETokenizer.from_dir(model_dir(base))
    audio_in = np.array(feats, dtype=np.float32).reshape(
        1, 1, FRAMES_PER_WINDOW, N_MELS)
    audio_out = audio_session.run(["audio_embeds"],
                                  {"input_features": audio_in})
    audio_emb = _normalise([float(v) for v in audio_out[0][0]])
    # Every label phrase is embedded in one batch, then each
    # kind is scored on its own — kinds are not mutually
    # exclusive, so one softmax across all 24 labels would be
    # the wrong maths.
    all_labels = []
    for kind, labels in kinds.items():
        for key, phrase in labels:
            all_labels.append((kind, key, phrase))
    for kind, key, phrase in (extra_labels or ()):
        all_labels.append((kind, key, phrase))
    encoded = [tokenizer.encode(phrase) for _, _, phrase in all_labels]
    width = max(len(ids) for ids, _ in encoded)
    ids = np.array([ids + [1] * (width - len(ids))
                    for ids, _ in encoded], dtype=np.int64)
    mask = np.array([m + [0] * (width - len(m))
                     for _, m in encoded], dtype=np.int64)
    text_out = text_session.run(
        ["text_embeds"], {"input_ids": ids, "attention_mask": mask})
    text_embs = [_normalise([float(v) for v in row])
                 for row in text_out[0]]
    result = {"frames": len(frames), "silent": False, "asked": None}
    pos = 0
    for kind, labels in kinds.items():
        cosines = []
        for _key, _phrase in labels:
            emb = text_embs[pos]
            pos += 1
            cosines.append(sum(a * b for a, b in zip(audio_emb, emb)))
        probs = _softmax(cosines)
        scored = sorted(
            [(key, cos, prob)
             for (key, _phrase), cos, prob in zip(labels, cosines, probs)],
            key=lambda row: row[1], reverse=True)
        result[kind] = scored
    for kind, key, _phrase in (extra_labels or ()):
        emb = text_embs[pos]
        pos += 1
        cos = sum(a * b for a, b in zip(audio_emb, emb))
        kind_rows = result.get(kind, [])
        rank = 1 + sum(1 for _k, c, _p in kind_rows if c > cos)
        prob = _softmax([c for _k, c, _p in kind_rows] + [cos])[-1] \
            if kind_rows else 1.0
        result["asked"] = (key, cos, prob, rank)
    return result


# --- Capture: one 10-second window from the loopback tap ---

def _capture_window(seconds=WINDOW_SECONDS, _tap=None, _clock=None):
    """48 kHz mono float samples from the PC's own sound.
    Returns (samples, reason): reason "" on success; a real
    failure names itself. ``_tap`` is test injection only: an
    iterable of (float32 bytes, rate, channels) chunks
    standing in for the loopback tap."""
    clock = _clock or time.monotonic
    want = int(seconds * SAMPLE_RATE)
    if _tap is not None:
        samples = []
        for raw, rate, channels in _tap:
            samples.extend(_resample_float_mono(raw, rate, channels))
            if len(samples) >= want:
                break
        return samples[:want], ""
    try:
        from tools import system_audio as sysaudio
        stream = sysaudio._LoopbackStream()
    except Exception as exc:
        return [], ("Could not open the system-sound tap (%s) — "
                    "music listening cannot hear the PC's sound."
                    % exc)
    samples = []
    deadline = clock() + seconds + 10.0
    try:
        while len(samples) < want and clock() < deadline:
            try:
                raw = stream.read_block()
            except Exception:
                break
            samples.extend(_resample_float_mono(
                raw, stream.rate, stream.channels))
    finally:
        stream.close()
    return samples[:want], ""


def listen_once(switches=None, base=None, _tap=None, _sessions=None,
                _tokenizer=None, _audio=None, _clock=None,
                extra_labels=()):
    """One listen: gates, one 10-second window, one score.
    Returns (ok, result, reason):

    - (True, result, "") — a scored window.
    - (False, None, "") — silence: nothing was playing, so
      there was nothing to understand. Normal, not a failure.
    - (False, None, reason) — a real failure, named plainly.

    ``extra_labels`` are (kind, key, phrase) triples scored
    as well — a free-form word for an "is there X in this?"
    question, scored against its kind in the same listen.
    ``_tap`` / ``_sessions`` / ``_tokenizer`` / ``_audio``
    are test injection only. ``_audio`` is 48 kHz mono float
    samples standing in for a captured window (it skips the
    tap entirely). Never raises."""
    try:
        reason = gate_status(switches)
        if reason:
            return False, None, reason
        reason = runtime_status()
        if reason:
            return False, None, reason
        reason = model_status(base)
        if reason:
            return False, None, reason
        if os.name != "nt" and _tap is None and _audio is None:
            return False, None, (
                "Music listening is Windows only — hearing the "
                "PC's own sound needs the Windows loopback tap, "
                "so this PC cannot listen to what it is playing. "
                "Nothing is faked.")
        if _audio is not None:
            samples = [float(v) for v in _audio]
        else:
            samples, cap_reason = _capture_window(
                _tap=_tap, _clock=_clock)
            if cap_reason:
                return False, None, cap_reason
        if rms_level(samples) < SILENCE_RMS:
            return False, None, ""
        result = score_audio(samples, sessions=_sessions,
                             tokenizer=_tokenizer, base=base,
                             extra_labels=extra_labels)
        return True, result, ""
    except RuntimeError as exc:
        return False, None, str(exc)
    except Exception as exc:
        return False, None, (
            "music listening failed (%s: %s) — nothing was "
            "understood from that window."
            % (exc.__class__.__name__, exc))


# --- Plain-words rendering ---

def _hedge(cos, sure_word, maybe_word):
    """How sure to sound about one cosine score."""
    if cos >= SURE_COS:
        return sure_word
    if cos >= MAYBE_COS:
        return maybe_word
    return None


def render_result(result, kind="describe", asked=None):
    """A scored window as one plain-words answer. Scores are
    guesses — the reply always hedges, never states one word
    as if certain. ``kind`` is "describe" (what kind of music
    is this), "instrument" (is there X in this), or "name"
    (what song is this — answered as a description plus the
    plain fact that songs cannot be named)."""
    genre = result.get("genre", [])
    mood = result.get("mood", [])
    instruments = result.get("instruments", [])
    if kind == "instrument" and result.get("asked") is not None:
        key, cos, _prob, rank = result["asked"]
        heard = ", ".join(k for k, c, _p in instruments[:2]
                          if c >= MAYBE_COS)
        if rank == 1 and cos >= SURE_COS:
            return ("Yes — I can hear %s in this. "
                    "It came out strongest of the instruments I "
                    "listened for." % key)
        if rank <= 3 and cos >= MAYBE_COS:
            tail = (" The instruments I hear most clearly are %s."
                    % heard) if heard else ""
            return ("Maybe — %s is one of the sounds I hear, but "
                    "I'm not sure.%s" % (key, tail))
        tail = (" The instruments I hear are %s."
                % heard) if heard else ""
        return ("I don't hear %s in this.%s" % (key, tail))
    if kind == "name":
        base = render_result(result, "describe")
        return (base + " I can't name songs, though — I can only "
                "tell you what kind of music it sounds like, the "
                "mood, and the instruments I hear. I can't tell "
                "you who made it or what it is called, either.")
    # Describe: top genre, top instruments, top mood — each
    # hedged on its own cosine, because the kinds are scored
    # separately and mood is the weakest guess of the three.
    parts = []
    if genre:
        g_key, g_cos, _p = genre[0]
        second = genre[1] if len(genre) > 1 else None
        close = (second is not None and second[1] >= MAYBE_COS
                 and g_cos - second[1] <= CLOSE_GAP)
        if close and g_cos >= SURE_COS:
            parts.append("Sounds like %s, or maybe %s"
                         % (g_key, second[0]))
        elif close:
            parts.append("Sounds a bit like %s, or maybe %s"
                         % (g_key, second[0]))
        elif g_cos >= SURE_COS:
            parts.append("Sounds like %s" % g_key)
        elif g_cos >= MAYBE_COS:
            parts.append("Sounds a bit like %s" % g_key)
        else:
            parts.append("I'm not sure what kind of music this is")
    heard = [(k, c) for k, c, _p in instruments if c >= MAYBE_COS]
    if heard:
        names = ", ".join(k for k, _c in heard[:2])
        if heard[0][1] >= SURE_COS:
            parts.append("with %s" % names)
        else:
            parts.append("maybe with %s" % names)
    else:
        parts.append("I can't pick out the instruments clearly")
    if mood:
        m_key, m_cos, _p = mood[0]
        if m_cos >= SURE_COS:
            parts.append("and it sounds %s" % m_key)
        elif m_cos >= MAYBE_COS:
            parts.append("and it sounds a bit %s" % m_key)
    if len(parts) == 1 and parts[0].startswith("I'm not sure"):
        return (parts[0] + " — nothing I listened to stood out "
                "clearly. Try asking again while the music is "
                "playing louder.")
    text = " — ".join(parts[:2])
    if len(parts) > 2:
        text += ", " + parts[2]
    return text + "."


# --- Chat wiring ---

_LISTEN_RES = [
    # "what's this song like?" — a description question.
    (re.compile(r"\bwhat(?:'s| is) (?:this|that|the) (?:song|music|tune) like\b"),
     "describe"),
    # "what kind of music is this?"
    (re.compile(r"\bwhat kind of (?:music|song|tune)\b"), "describe"),
    # "what's playing?" / "what am I listening to?"
    (re.compile(r"\bwhat(?:'s| is) playing\b"), "describe"),
    (re.compile(r"\bwhat am i listening to\b"), "describe"),
    # "listen to this and tell me what it's like" — only with
    # a what/like in it, so "listen to this song" on its own
    # (a request to play) does not fire.
    (re.compile(r"\blisten to (?:this|the|that)(?: song| music| tune)?\b.{0,60}\b(?:what|like)\b"),
     "describe"),
    # "what is this song?" / "what song is this?" — answered
    # as a description plus the plain fact that songs cannot
    # be named. Checked after the "like" pattern above.
    (re.compile(r"\bwhat(?:'s| is) (?:this|that|the) (?:song|music|tune)\b"),
     "name"),
    (re.compile(r"\bwhat (?:song|tune|music) is this\b"), "name"),
    (re.compile(r"\bwho (?:sings|is singing|made|wrote) (?:this|that|it)\b"),
     "name"),
]


def parse_listen_request(text):
    """(kind, asked_word) for a music-listening question, or
    None when the turn is not one. ``kind`` is "describe",
    "instrument", or "name" (a naming question, answered as
    a description plus the plain can't-name line).
    Generation asks ("make a tune", "play some music", "make
    a music video") never match — this is listening only."""
    lowered = (text or "").strip().lower()
    if not lowered:
        return None
    # An instrument question first: "is there piano in this?"
    # The word is scored free-form against the instrument set
    # (CLAP is zero-shot — any instrument word works, not just
    # the fixed eight), so an unlisted instrument is asked
    # about, never refused for not being on the list.
    m = re.search(r"\bis there (?:a |an |the )?(.+?) in (?:this|it|the music|the song)\b",
                  lowered)
    if m:
        word = re.sub(r"[^a-z ]", "", m.group(1)).strip()
        word = re.sub(r"\s+", " ", word)
        if word:
            return ("instrument", word)
    for pattern, kind in _LISTEN_RES:
        if pattern.search(lowered):
            return (kind, None)
    return None


def handle_chat_turn(text, switches=None, base=None, _tap=None,
                     _sessions=None, _tokenizer=None, _audio=None):
    """A music-listening ask in chat: "what's this song like?",
    "is there piano in this?", "what kind of music is this?".
    Returns the reply string, or None when the turn is not a
    listening ask. One 10-second listen to the PC's own sound,
    answered in plain words with the scores as a hedge. Ask-
    only, no new switch; a refused listen says so plainly
    here, never handed to the brain to guess at. Never
    raises."""
    try:
        parsed = parse_listen_request(text)
        if parsed is None:
            return None
        kind, asked = parsed
        extra = []
        if kind == "instrument" and asked:
            extra = [("instruments", asked, asked)]
        ok, result, reason = listen_once(
            switches=switches, base=base, _tap=_tap,
            _sessions=_sessions, _tokenizer=_tokenizer,
            _audio=_audio, extra_labels=extra)
        if ok:
            return render_result(result, kind, asked)
        if reason:
            return reason
        return ("Nothing is playing right now — I listened for "
                "ten seconds and heard silence, so there was no "
                "music to understand.")
    except Exception:
        return None
