"""Hear what a sound IS — general sound identification (V36, audio).

Bunny (Nov 17): "there's a model for like a audio model that can
tell what my voice is directly like with sound and stuff like that
and there's a spot for it and all the stuff to run it? So it can
hear real sound in real time if you have a powerful enough system?
Like to be able to identify sounds in a room or outside and know
what those sounds are?"

This module is the "what sound is this" half of that ask. The
voice half lives in tools/voice_embedding.py (TitaNet) +
tools/owner_recognition.py ("it's me", session-only).

WHAT IT IS: zero-shot general audio classification with CLAP
(laion/clap-htsat-unfused, ONNX conversion by Xenova), over a
fixed label set of everyday sounds — room sounds AND outside
sounds — plus any free-form word the owner asks about ("is that
a dog barking?"). The brain gets the answer as plain words,
hedged on the cosine score, never stated as certain.

WHAT IT IS NOT: the music listener (tools/music_listen.py) is
a DIFFERENT CLAP — larger_clap_music, trained specifically on
music, with genre/mood/instrument labels only. It cannot tell a
doorbell from a siren, and this module cannot tell a genre from
a mood. Each CLAP answers what it was trained for. Asking this
module "what song is this" gets the plain fact that songs are
the music listener's job.

MODEL FILES (models/clap_general/, one-time download, never
bundled, never fetched silently — the installer offers them
ask-first, like the music and TitaNet models):
    onnx/audio_model_quantized.onnx   34 MB (INT8)
    onnx/text_model_quantized.onnx    127 MB (INT8)
    onnx/audio_model.onnx             118 MB (FP32, strong tier)
    onnx/text_model.onnx              502 MB (FP32, strong tier)
    vocab.json, merges.txt, config.json, preprocessor_config.json,
    tokenizer_config.json
The FP32 pair is the strong-tier pick; the INT8 pair is the
weak-tier pick and the fallback when FP32 is not there. Either
pair runs the same pipeline — the tier only picks which files,
never a different answer shape. Fingerprints of the files in
this tree are in the proof note at the bottom of the module
docstring of tests/test_sound_listen.py.

FEATURE PIPELINE (matches the published CLAP processor, exactly
as the music listener does, except the mel range): 48 kHz mono,
1024-point FFT, 480 hop, 64 mel bins over 50-14000 Hz (the
general CLAP's range — the music listener uses 0-24000 Hz),
log(mel + 1e-6), one 10-second window = 1000 frames
(nb_max_frames). The FFT, Hann window, mel filterbank and BPE
tokenizer are the music listener's own helpers, imported here —
one implementation, two CLAPs. One real difference from the
music listener: the Xenova text model takes input_ids ONLY
(no attention_mask input), so the text run passes ids alone.

SOURCES: the microphone hears the room and the outside
("what's that sound?", "listen to the room"); the loopback tap
hears the PC's own sound ("what sound is the PC making?").
The mic capture is raw timed capture — NOT the Vosk phrase
capture in tools/voice.py, which only returns audio when a
spoken phrase was heard (a doorbell is not a phrase, and a
10-second window is not a phrase). The tap path reuses the
music listener's capture. The tap is Windows-only; the mic
works wherever sounddevice works.

TIERING (pick_tier, same shape as the lyrics worker's
pick_model): a usable GPU or a modern CPU (AVX2) is the full
tier — FP32 when it is there, INT8 when it is not, 10-second
windows in a few seconds. A weak machine (no AVX2 — her T430)
is the slow tier — INT8 only, same window, slower (tens of
seconds), still runs. RAM is advisory only, never a refusal
(the ml_tiering rule). Nothing here ever refuses in a way
that breaks the app: a missing runtime or model, a closed
gate, or silence each return a plain reason or a plain
"nothing to hear", and the chat handler returns None for
anything that is not a sound question.

GATES (same as the music listener): master OFF refuses plainly —
The Master switch stops listening, and
this module never listens past it. No new switch: asking is
the switch, exactly like music listening.

HONEST LIMITS — read before trusting any of this:
- No live proof exists. Nothing here has been run against a
  real doorbell, a real dog, real rain, or a real room on a
  real PC. The pipeline is proven end-to-end offline in this
  sandbox on the real INT8 model with synthesized sounds
  (see tests/test_sound_listen.py) — the model loads, the
  features flow, the scores come out. Whether a real siren
  scores above the hedge on a real mic is still the device
  gate, and the Guide must say so.
- The hedge thresholds (SURE 0.35 / MAYBE 0.25) are the music
  listener's starting guesses, kept until real-clip
  measurements exist — the synthetic-sound proof run measured
  cosines in the 0.2-0.4 range for the right label, which is
  why the same guesses were kept, not because they are
  calibrated. A wrong guess is hedged, never stated.
- A 10-second window is one listen. A sound shorter than the
  window, or one that starts late in it, scores lower — the
  module says when it is not sure rather than guessing.
- The mic hears everything in the room at once: a TV talking
  over a doorbell is the hard case, same as the hearing
  session's. The addressee gate and the TV reference live in
  the hearing session (tools/robot_hearing.py), not here.
- No audio is ever written to disk by this module: the window
  lives in RAM, is scored, and is dropped.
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

# The general CLAP, as an ONNX conversion (see module docstring).
# FP32 is the strong-tier pair, INT8 the weak-tier pair.
MODEL_REPO = "Xenova/clap-htsat-unfused"
MODEL_DIR_NAME = "clap_general"
AUDIO_MODEL_FP32 = "onnx/audio_model.onnx"
TEXT_MODEL_FP32 = "onnx/text_model.onnx"
AUDIO_MODEL_INT8 = "onnx/audio_model_quantized.onnx"
TEXT_MODEL_INT8 = "onnx/text_model_quantized.onnx"
TOKENIZER_FILES = ("vocab.json", "merges.txt", "config.json",
                   "preprocessor_config.json", "tokenizer_config.json")

# One listen is one 10-second window — the native shape of the
# CLAP processor (nb_max_frames 1000).
WINDOW_SECONDS = 10
SAMPLE_RATE = 48000
MIC_RATE = 48000       # native mic capture rate; 16 kHz fallback
MIC_FALLBACK_RATE = 16000
N_FFT = 1024
HOP = 480
N_MELS = 64
FRAMES_PER_WINDOW = 1000
EMBED_DIM = 512
# The general CLAP's mel range (preprocessor_config.json):
# 50-14000 Hz — not the music listener's 0-24000 Hz.
MEL_F_MIN = 50.0
MEL_F_MAX = 14000.0

# CLAP scores are cosine similarities between the audio
# embedding and each label's text embedding. The softmax
# temperature is the CLAP convention (logit scale ~100); the
# exact learned scale lives in the weights, so the softmax
# numbers are relative, not calibrated probabilities — the
# hedges below read the cosines, not the softmax.
LOGIT_SCALE = 100.0
# Starting guesses for the hedges (see module docstring):
# the music listener's guesses, kept because the synthetic
# proof run landed in the same range — tune them when
# real-clip measurements exist.
SURE_COS = 0.35
MAYBE_COS = 0.25
CLOSE_GAP = 0.03

# Silence: below this RMS (0.0-1.0 of full scale) a captured
# window counts as nothing to hear — normal, not an error.
SILENCE_RMS = 0.005

# The fixed label set: room sounds and outside sounds. Each
# label is (plain word, phrase the model is asked). The phrases
# are natural words because CLAP scores whatever words it is
# given — "a dog barking", not "dog_bark".
ROOM_SOUNDS = [
    ("doorbell", "a doorbell ringing"),
    ("knocking", "someone knocking on a door"),
    ("dog barking", "a dog barking"),
    ("baby crying", "a baby crying"),
    ("phone ringing", "a telephone ringing"),
    ("alarm", "an alarm clock ringing"),
    ("footsteps", "footsteps"),
    ("running water", "water running from a tap"),
    ("vacuum cleaner", "a vacuum cleaner"),
    ("microwave", "a microwave beeping"),
    ("kettle", "a kettle whistling"),
    ("glass breaking", "glass breaking"),
    ("coughing", "someone coughing"),
    ("sneezing", "someone sneezing"),
    ("laughter", "people laughing"),
    ("clapping", "people clapping"),
    ("talking", "people talking"),
    ("music", "music playing"),
    ("typing", "someone typing on a keyboard"),
    ("snoring", "someone snoring"),
]
OUTSIDE_SOUNDS = [
    ("car horn", "a car horn honking"),
    ("siren", "a siren"),
    ("rain", "rain falling"),
    ("thunder", "thunder"),
    ("birds", "birds chirping"),
    ("wind", "wind blowing"),
    ("traffic", "traffic noise"),
    ("airplane", "an airplane flying overhead"),
    ("train", "a train passing"),
    ("lawn mower", "a lawn mower"),
    ("church bell", "a church bell ringing"),
    ("fireworks", "fireworks"),
    ("crowd", "a crowd of people talking"),
    ("car alarm", "a car alarm going off"),
    ("helicopter", "a helicopter flying"),
    ("construction", "construction work"),
    ("crickets", "crickets chirping"),
    ("dog barking outside", "a dog barking outside"),
]

_SESSION_CACHE = {}
_MEL_FILTERS = None


def model_dir(base=None):
    """Where the listener model lives. WREN_SOUND_LISTEN_MODEL
    overrides it (tests / a user-supplied model); otherwise
    models/clap_general next to this package."""
    override = os.environ.get("WREN_SOUND_LISTEN_MODEL")
    if override:
        return Path(override)
    root = Path(base) if base is not None else BASE
    return root / "models" / MODEL_DIR_NAME


def pick_tier(gpu=None, avx2=None, ram_bytes=None):
    """The tier for this machine: "full" or "slow".

    Full is a usable GPU or a modern CPU (AVX2) — FP32 when it
    is there, INT8 when it is not, a 10-second window in a few
    seconds. Slow is a weak machine (no AVX2 — her T430) —
    INT8 only, the same window, slower (tens of seconds), still
    runs. RAM is advisory only (the ml_tiering rule): low or
    unmeasured RAM is carried as a note, never a refusal.
    ``gpu`` is a tools.gpu.detect_gpu() dict (or None to
    detect); ``avx2`` overrides the CPU check (or None to
    detect); ``ram_bytes`` overrides the RAM probe (or None to
    detect). Never raises."""
    if gpu is None:
        try:
            from tools import gpu as gpumod
            gpu = gpumod.detect_gpu()
        except Exception:
            gpu = {}
    if avx2 is None:
        try:
            from tools import lyrics_listen as lymod
            avx2 = lymod._has_avx2()
        except Exception:
            avx2 = False
    if ram_bytes is None:
        try:
            from tools import gen_slots
            probe = gen_slots.probe_hardware()
            ram_bytes = probe.get("total_ram_bytes")
        except Exception:
            ram_bytes = None
    tier = "full" if (isinstance(gpu, dict) and gpu.get("usable")) \
        or avx2 else "slow"
    if tier == "full":
        note = ("Full tier: this PC can run sound identification "
                "in real time.")
        audio_file, text_file = AUDIO_MODEL_FP32, TEXT_MODEL_FP32
    else:
        note = ("Slow tier: this PC has no AVX2, so sound "
                "identification runs the smaller INT8 model and "
                "takes longer — it still runs, just slower.")
        audio_file, text_file = AUDIO_MODEL_INT8, TEXT_MODEL_INT8
    ram_note = ""
    if ram_bytes is None:
        ram_note = (" I could not measure this PC's memory.")
    elif ram_bytes < 4 * 1024 ** 3:
        ram_note = (" This PC has only %.1f GB of memory, so a "
                    "listen may be slower." % (ram_bytes / 1024.0 ** 3))
    return {"tier": tier, "audio_file": audio_file,
            "text_file": text_file, "note": note + ram_note,
            "has_avx2": bool(avx2)}


def tier_status(gpu=None, avx2=None, ram_bytes=None):
    """The tier in plain words, for the status screen and the
    brain: which tier this machine is on and why. Never
    raises."""
    try:
        tier = pick_tier(gpu=gpu, avx2=avx2, ram_bytes=ram_bytes)
    except Exception:
        return "Sound identification: I could not check this PC."
    if tier["tier"] == "full":
        return ("Sound identification: full tier — real-time "
                "listening on this PC.")
    return ("Sound identification: slow tier — listening works "
            "here, but it takes longer than real time.")


def missing_model_files(model_dir_path=None, tier=None):
    """Relative paths of the listener model files that are not
    on disk, for the tier's pair (FP32 on the full tier, INT8
    on the slow tier) plus the tokenizer files. Empty means
    the model is in place. ``tier`` is a pick_tier() dict, or
    None to detect."""
    mdir = Path(model_dir_path) if model_dir_path is not None \
        else model_dir()
    if tier is None:
        try:
            tier = pick_tier()
        except Exception:
            tier = {"audio_file": AUDIO_MODEL_INT8,
                    "text_file": TEXT_MODEL_INT8}
    missing = []
    for rel in (tier["audio_file"], tier["text_file"]) \
            + TOKENIZER_FILES:
        if not (mdir / rel).is_file():
            missing.append(rel)
    return missing


def model_status(base=None, tier=None):
    """Plain one-line reason the listener cannot run for want
    of its model files, or "" when the model is in place. The
    full tier falls back to the INT8 pair when FP32 is not
    there — a strong PC without the big files still listens,
    on the smaller model, and says so."""
    mdir = model_dir(base)
    if tier is None:
        try:
            tier = pick_tier()
        except Exception:
            tier = {"tier": "slow", "audio_file": AUDIO_MODEL_INT8,
                    "text_file": TEXT_MODEL_INT8}
    missing = missing_model_files(mdir, tier)
    if not missing:
        return ""
    # Full tier, FP32 missing: the INT8 pair still counts.
    if tier.get("tier") == "full":
        slow = {"tier": "slow", "audio_file": AUDIO_MODEL_INT8,
                "text_file": TEXT_MODEL_INT8}
        if not missing_model_files(mdir, slow):
            return ""
    return ("The sound listener model is missing "
            "(models/%s — %s not found) — sound identification "
            "cannot run until the model files are in place. The "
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
        return ("onnxruntime is not installed — sound "
                "identification cannot run on this PC yet. The "
                "installer offers it ask-first; on an old PC "
                "without AVX2 the reported version to try is "
                "onnxruntime 1.16.0, which still has to be "
                "proven on that machine.")
    try:
        import numpy  # noqa
    except Exception:
        return ("numpy is not installed — sound identification "
                "cannot run on this PC yet.")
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
        return ("The master switch is OFF, so I cannot listen "
                "right now. Turn the Master switch on in the "
                "Switches tab to listen.")
    return ""


def listener_status(switches=None, base=None, source="mic"):
    """The first plain reason sound identification cannot run,
    or "" when it can. Checks run in the order a listen would
    hit them: gates first, then the runtime, then the model
    files, then the source (the loopback tap is Windows-only;
    the microphone works wherever sounddevice works)."""
    reason = gate_status(switches)
    if reason:
        return reason
    reason = runtime_status()
    if reason:
        return reason
    reason = model_status(base)
    if reason:
        return reason
    if source == "tap" and os.name != "nt":
        return ("Hearing the PC's own sound is Windows only — "
                "it needs the Windows loopback tap, so this PC "
                "cannot listen to what it is playing. The "
                "microphone still works for room sounds. "
                "Nothing is faked.")
    return ""


# --- Log-mel features (the CLAP processor's shape, 50-14000 Hz) ---

def _get_mel_filters():
    """64 triangular mel filters over 50-14000 Hz — the general
    CLAP's range, from the music listener's filterbank."""
    global _MEL_FILTERS
    if _MEL_FILTERS is None:
        from tools import music_listen as mlmod
        _MEL_FILTERS = mlmod._mel_filterbank(
            n_fft=N_FFT, n_mels=N_MELS, sr=SAMPLE_RATE,
            f_min=MEL_F_MIN, f_max=MEL_F_MAX)
    return _MEL_FILTERS


def log_mel_features(samples, sr=SAMPLE_RATE):
    """Log-mel spectrogram of 48 kHz mono float samples: one
    frame per HOP samples, centred (reflect-padded by half a
    window, as the published processor does), Hann window,
    1024-point FFT, 64 mel bins over 50-14000 Hz,
    log(mel + 1e-6). Returns a list of frames, each a list of
    64 floats. Short input returns its few frames; empty
    input returns []. The FFT, window and filterbank are the
    music listener's own helpers."""
    from tools import music_listen as mlmod
    samples = [float(v) for v in (samples or [])]
    if len(samples) < 2:
        return []
    pad = N_FFT // 2
    if len(samples) > pad + 1:
        left = samples[pad:0:-1]
        right = samples[-2:-pad - 2:-1]
    else:
        left = [0.0] * pad
        right = [0.0] * pad
    padded = left + samples + right
    window = mlmod._hann_window(N_FFT)
    filters = _get_mel_filters()
    n_bins = N_FFT // 2 + 1
    frames = []
    for start in range(0, len(padded) - N_FFT + 1, HOP):
        frame = padded[start:start + N_FFT]
        spectrum = mlmod._fft([complex(frame[i] * window[i], 0.0)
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


def _resample_samples(samples, from_rate, to_rate=SAMPLE_RATE):
    """Mono float samples from one rate to another, linear
    interpolation. Used for the 16 kHz mic fallback: the
    window is still scored, but nothing above 8 kHz is in it,
    and the caller says so in its note. Empty input
    returns []."""
    samples = [float(v) for v in (samples or [])]
    if not samples or from_rate <= 0 or to_rate <= 0:
        return []
    if from_rate == to_rate:
        return list(samples)
    out_len = int(round(len(samples) * to_rate / float(from_rate)))
    if out_len < 1:
        return []
    out = []
    for i in range(out_len):
        pos = i * (len(samples) - 1) / float(max(1, out_len - 1))
        lo = int(pos)
        hi = min(lo + 1, len(samples) - 1)
        frac = pos - lo
        out.append(samples[lo] * (1.0 - frac) + samples[hi] * frac)
    return out


def rms_level(samples):
    """RMS amplitude of float samples, 0.0-1.0 of full scale.
    Empty input is silence (0.0)."""
    from tools import music_listen as mlmod
    return mlmod.rms_level(samples)


# --- ONNX sessions + scoring ---

def _load_sessions(model_dir_path=None, tier=None, _ort=None):
    """(audio_session, text_session) for the listener model,
    cached per model dir + pair. Raises RuntimeError with a
    plain message when the runtime or the files cannot load.
    The full tier falls back to the INT8 pair when FP32 is
    not on disk. ``_ort`` is test injection only (a fake
    onnxruntime module); production passes none."""
    mdir = Path(model_dir_path) if model_dir_path is not None \
        else model_dir()
    if tier is None:
        try:
            tier = pick_tier()
        except Exception:
            tier = {"tier": "slow", "audio_file": AUDIO_MODEL_INT8,
                    "text_file": TEXT_MODEL_INT8}
    audio_file = tier["audio_file"]
    text_file = tier["text_file"]
    if not (mdir / audio_file).is_file() \
            or not (mdir / text_file).is_file():
        audio_file, text_file = AUDIO_MODEL_INT8, TEXT_MODEL_INT8
    key = (str(mdir), audio_file)
    if key in _SESSION_CACHE:
        return _SESSION_CACHE[key]
    ort = _ort
    if ort is None:
        try:
            import onnxruntime as ort
        except Exception:
            raise RuntimeError(
                "onnxruntime is not installed — sound "
                "identification cannot run on this PC yet.")
    try:
        audio = ort.InferenceSession(
            str(mdir / audio_file),
            providers=["CPUExecutionProvider"])
        text = ort.InferenceSession(
            str(mdir / text_file),
            providers=["CPUExecutionProvider"])
    except Exception as exc:
        raise RuntimeError(
            "could not load the sound listener model (%s: %s)"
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
                sessions=None, tokenizer=None, base=None, tier=None):
    """Score one 48 kHz mono window against the label sets.
    Returns a result dict:

        {"room": [(key, cosine, prob), ...] best first,
         "outside": [...],
         "asked": (key, cosine, prob, rank) or None,
         "frames": <number of log-mel frames>,
         "silent": False}

    ``labels_by_kind`` is a dict of kind -> [(key, phrase)];
    the fixed sets are the default. ``extra_labels`` are
    (kind, key, phrase) triples scored as well — a free-form
    word for an "is that a dog barking?" question is scored
    against its kind and reported in "asked" with its rank.
    ``sessions`` is (audio_session, text_session) and
    ``tokenizer`` a music-listener _BPETokenizer — both test
    injection only; production loads the real ones. Never
    raises for a bad score: a failure to run the model raises
    RuntimeError with a plain message."""
    import numpy as np
    from tools import music_listen as mlmod

    kinds = labels_by_kind or {
        "room": ROOM_SOUNDS, "outside": OUTSIDE_SOUNDS}
    frames = log_mel_features(samples)
    if not frames:
        raise RuntimeError(
            "there was no audio to listen to in that window.")
    # One 10-second window is 1000 frames for this CLAP; a
    # shorter window is zero-padded, a longer one is cut to
    # its first 10 s.
    feats = frames[:FRAMES_PER_WINDOW]
    while len(feats) < FRAMES_PER_WINDOW:
        feats.append([0.0] * N_MELS)
    audio_session, text_session = sessions or _load_sessions(
        model_dir(base), tier)
    if tokenizer is None:
        tokenizer = mlmod._BPETokenizer.from_dir(model_dir(base))
    audio_in = np.array(feats, dtype=np.float32).reshape(
        1, 1, FRAMES_PER_WINDOW, N_MELS)
    audio_out = audio_session.run(["audio_embeds"],
                                  {"input_features": audio_in})
    audio_emb = _normalise([float(v) for v in audio_out[0][0]])
    # Every label phrase is embedded in one batch, then each
    # kind is scored on its own — kinds are not mutually
    # exclusive, so one softmax across all 38 labels would be
    # the wrong maths.
    all_labels = []
    for kind, labels in kinds.items():
        for key, phrase in labels:
            all_labels.append((kind, key, phrase))
    for kind, key, phrase in (extra_labels or ()):
        all_labels.append((kind, key, phrase))
    encoded = [tokenizer.encode(phrase) for _, _, phrase in all_labels]
    width = max(len(ids) for ids, _ in encoded)
    # The Xenova text model takes input_ids ONLY — no
    # attention_mask input, unlike the music CLAP conversion.
    # Pad with the RoBERTa pad id (1), as the music listener
    # does for its ids.
    ids = np.array([ids + [1] * (width - len(ids))
                    for ids, _ in encoded], dtype=np.int64)
    text_out = text_session.run(
        ["text_embeds"], {"input_ids": ids})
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
        # Ranked against BOTH kinds: the asked sound could be
        # in the room or outside, and the two sets are scored
        # separately — a rank inside one kind alone would lie
        # about how it stands against the other.
        all_rows = []
        for rows in result.values():
            if isinstance(rows, list):
                all_rows.extend(rows)
        rank = 1 + sum(1 for _k, c, _p in all_rows if c > cos)
        prob = _softmax([c for _k, c, _p in all_rows] + [cos])[-1] \
            if all_rows else 1.0
        result["asked"] = (key, cos, prob, rank)
    return result


# --- Capture: microphone (room / outside) or loopback tap (PC) ---

def _capture_mic(seconds=WINDOW_SECONDS, _mic=None, _clock=None):
    """48 kHz mono float samples from the microphone, for
    `seconds`. Returns (samples, rate_note, reason): reason ""
    on success; a real failure names itself. This is raw timed
    capture — NOT the Vosk phrase capture in tools/voice.py,
    which only returns audio when a spoken phrase was heard
    (a doorbell is not a phrase). ``_mic`` is test injection
    only: an iterable of (float32 bytes, rate, channels)
    chunks standing in for the microphone, in the music
    listener's tap shape. Production opens sounddevice at
    48 kHz and falls back to 16 kHz with an upsample when the
    device refuses 48 kHz — the window is still scored, and
    the note says the top octave is missing."""
    from tools import music_listen as mlmod
    clock = _clock or time.monotonic
    want = int(seconds * SAMPLE_RATE)
    if _mic is not None:
        samples = []
        for raw, rate, channels in _mic:
            samples.extend(mlmod._resample_float_mono(
                raw, rate, channels))
            if len(samples) >= want:
                break
        return samples[:want], "", ""
    try:
        import sounddevice as sd
    except Exception:
        return [], "", ("sounddevice is not installed — listening "
                        "cannot open the microphone.")
    rate = MIC_RATE
    try:
        stream = sd.InputStream(samplerate=rate, channels=1,
                                dtype="float32",
                                blocksize=4000)
        stream.start()
    except Exception:
        try:
            rate = MIC_FALLBACK_RATE
            stream = sd.InputStream(samplerate=rate, channels=1,
                                    dtype="float32",
                                    blocksize=4000)
            stream.start()
        except Exception as exc:
            return [], "", ("Could not open the microphone "
                            "(%s) — sound identification cannot "
                            "listen to the room." % exc.__class__.__name__)
    samples = []
    deadline = clock() + seconds + 10.0
    try:
        while len(samples) < int(seconds * rate) \
                and clock() < deadline:
            try:
                data, _overflow = stream.read(4000)
            except Exception:
                break
            try:
                import numpy as np
                flat = np.asarray(data).flatten().tolist()
            except Exception:
                flat = list(data) if isinstance(data, (list, tuple)) \
                    else []
            samples.extend(float(v) for v in flat)
    finally:
        try:
            stream.stop()
        except Exception:
            pass
        try:
            stream.close()
        except Exception:
            pass
    samples = samples[:int(seconds * rate)]
    if rate == MIC_FALLBACK_RATE:
        samples = _resample_samples(samples, rate, SAMPLE_RATE)
        note = ("the microphone would not run at 48 kHz, so this "
                "listen ran at 16 kHz — high sounds may score "
                "lower")
    else:
        note = ""
    return samples[:want], note, ""


def _capture_tap(seconds=WINDOW_SECONDS, _tap=None, _clock=None):
    """48 kHz mono float samples from the PC's own sound, via
    the music listener's loopback capture. Returns
    (samples, reason)."""
    from tools import music_listen as mlmod
    return mlmod._capture_window(seconds=seconds, _tap=_tap,
                                 _clock=_clock)


def listen_once(switches=None, base=None, source="mic", _tap=None,
                _mic=None, _sessions=None, _tokenizer=None,
                _audio=None, _clock=None, extra_labels=(),
                tier=None):
    """One listen: gates, one 10-second window, one score.
    Returns (ok, result, reason):

    - (True, result, "") — a scored window. result carries
      "mic_note" when the mic fell back to 16 kHz.
    - (False, None, "") — silence: nothing was heard, so
      there was nothing to understand. Normal, not a failure.
    - (False, None, reason) — a real failure, named plainly.

    ``source`` is "mic" (room / outside) or "tap" (the PC's
    own sound). ``extra_labels`` are (kind, key, phrase)
    triples scored as well. ``_tap`` / ``_mic`` /
    ``_sessions`` / ``_tokenizer`` / ``_audio`` are test
    injection only. ``_audio`` is 48 kHz mono float samples
    standing in for a captured window (it skips capture
    entirely). Never raises."""
    try:
        reason = gate_status(switches)
        if reason:
            return False, None, reason
        reason = runtime_status()
        if reason:
            return False, None, reason
        reason = model_status(base, tier)
        if reason:
            return False, None, reason
        if source == "tap" and os.name != "nt" \
                and _tap is None and _audio is None:
            return False, None, (
                "Hearing the PC's own sound is Windows only — "
                "it needs the Windows loopback tap, so this PC "
                "cannot listen to what it is playing. The "
                "microphone still works for room sounds. "
                "Nothing is faked.")
        mic_note = ""
        if _audio is not None:
            samples = [float(v) for v in _audio]
        elif source == "tap":
            samples, cap_reason = _capture_tap(_tap=_tap, _clock=_clock)
            if cap_reason:
                return False, None, cap_reason
        else:
            samples, mic_note, cap_reason = _capture_mic(
                _mic=_mic, _clock=_clock)
            if cap_reason:
                return False, None, cap_reason
        if rms_level(samples) < SILENCE_RMS:
            return False, None, ""
        result = score_audio(samples, sessions=_sessions,
                             tokenizer=_tokenizer, base=base,
                             extra_labels=extra_labels, tier=tier)
        result["mic_note"] = mic_note
        return True, result, ""
    except RuntimeError as exc:
        return False, None, str(exc)
    except Exception as exc:
        return False, None, (
            "sound identification failed (%s: %s) — nothing was "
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
    guesses — the reply always hedges, never states one sound
    as if certain. ``kind`` is "describe" (what sound is
    this), or "asked" (is that a <word>?)."""
    room = result.get("room", [])
    outside = result.get("outside", [])
    mic_note = (result or {}).get("mic_note") or ""
    tail = (" " + mic_note + ".") if mic_note else ""
    if kind == "asked" and result.get("asked") is not None:
        key, cos, _prob, rank = result["asked"]
        best = (room + outside)
        best = sorted(best, key=lambda row: row[1], reverse=True)
        heard = ", ".join(k for k, c, _p in best[:2]
                          if c >= MAYBE_COS)
        if rank == 1 and cos >= SURE_COS:
            return ("Yes — that sounds like %s. It came out "
                    "strongest of the sounds I listened for.%s"
                    % (key, tail))
        if rank <= 3 and cos >= MAYBE_COS:
            heard_tail = (" The sounds I hear most clearly are "
                          "%s." % heard) if heard else ""
            return ("Maybe — %s is one of the sounds I hear, but "
                    "I'm not sure.%s%s" % (key, heard_tail, tail))
        heard_tail = (" The sounds I hear are %s."
                      % heard) if heard else ""
        return ("I don't hear %s in this.%s%s"
                % (key, heard_tail, tail))
    # Describe: the best sound in each kind, hedged on its own
    # cosine — room and outside are scored separately, and the
    # top of each is the honest answer for where it came from.
    parts = []
    for label, rows in (("in the room", room), ("outside", outside)):
        if not rows:
            continue
        key, cos, _p = rows[0]
        second = rows[1] if len(rows) > 1 else None
        close = (second is not None and second[1] >= MAYBE_COS
                 and cos - second[1] <= CLOSE_GAP)
        if close and cos >= SURE_COS:
            parts.append("Sounds like %s %s, or maybe %s"
                         % (key, label, second[0]))
        elif close:
            parts.append("Sounds a bit like %s %s, or maybe %s"
                         % (key, label, second[0]))
        elif cos >= SURE_COS:
            parts.append("Sounds like %s %s" % (key, label))
        elif cos >= MAYBE_COS:
            parts.append("Sounds a bit like %s %s" % (key, label))
    if not parts:
        return ("I'm not sure what that sound is — nothing I "
                "listened for stood out clearly. Try asking "
                "again while the sound is louder.%s" % tail)
    return " — ".join(parts) + "." + tail


# --- Chat wiring ---

_SOUND_RES = [
    # "what sound is the PC making?" / "what sound is that?"
    (re.compile(r"\bwhat (?:sound|noise|noises|sounds)\b"),
     "describe"),
    # "what's that sound?" / "what is that noise?"
    (re.compile(r"\bwhat(?:'s| is) (?:that|this|the) (?:sound|noise)\b"),
     "describe"),
    # "what do you hear?" / "what can you hear?"
    (re.compile(r"\bwhat (?:do|can) you hear\b"), "describe"),
    # "what's that sound outside?" — outside is still a
    # describe; the room/outside split is in the scores.
    (re.compile(r"\bwhat(?:'s| is) (?:that|this) (?:sound|noise) outside\b"),
     "describe"),
    # "listen to the room" / "listen outside" — only with a
    # what/hear in it, so "listen to the radio" (a request to
    # play) does not fire.
    (re.compile(r"\blisten (?:to )?(?:the )?(?:room|outside|house)\b.{0,60}\b(?:what|hear|sound|noise)\b"),
     "describe"),
    (re.compile(r"\b(?:what|any) (?:sound|noise|noises|sounds) (?:is|are) (?:that|this|outside|in the room)\b"),
     "describe"),
]


# Roots that mark a word as a sound, for the free-form ask
# ("is that a dog barking?"). A turn with none of these and
# no "sound"/"noise"/"hear" in it is not a sound question —
# "is that a good idea?" must fall through to the brain, not
# be scored as a sound.
_ASK_CUES = (
    "bark", "ring", "siren", "cry", "knock", "beep", "whistl",
    "crash", "bang", "thunder", "rain", "horn", "alarm", "laugh",
    "cough", "sneez", "clap", "footstep", "water", "vacuum",
    "microwave", "kettle", "glass", "snor", "typ", "talk",
    "music", "bird", "wind", "traffic", "plane", "train",
    "mower", "bell", "firework", "crowd", "helicopter",
    "construct", "cricket", "sound", "noise", "hum", "buzz",
    "drill", "hammer", "engine", "brake", "scream", "shout",
    "sing", "play", "drip", "flush", "shower", "dog", "baby",
    "phone", "door", "car", "truck",
)


def _is_sound_word(word, lowered):
    """True when the free-form ask is about a sound: the word
    itself carries a sound root, or the turn says sound /
    noise. ("hear" alone does not count — "do you hear me?"
    is not a sound question, and the "do you hear X" turn
    always contains "hear".)"""
    if any(cue in lowered for cue in ("sound", "noise")):
        return True
    return any(cue in word for cue in _ASK_CUES)


def parse_sound_request(text):
    """(kind, asked_word, source) for a sound-identification
    question, or None when the turn is not one. ``kind`` is
    "describe" or "asked" (is that a <word>?); ``source`` is
    "mic" (room / outside) or "tap" (the PC's own sound).
    Music questions ("what's this song like?", "what's
    playing?") never match — those are the music listener's,
    and the coordinator asks it first."""
    lowered = (text or "").strip().lower()
    if not lowered:
        return None
    source = "tap" if re.search(
        r"\b(?:on|from) the (?:pc|computer)\b"
        r"|\b(?:pc|computer) making\b", lowered) else "mic"
    # The describe patterns first: "what is that noise?" is a
    # describe, not a free-form "is that a <noise>?".
    for pattern, kind in _SOUND_RES:
        if pattern.search(lowered):
            return (kind, None, source)
    # A free-form ask first: "is that a dog barking?" / "do you
    # hear a siren?" — the word is scored against the sound
    # sets (CLAP is zero-shot — any sound word works, not just
    # the fixed thirty-eight), so an unlisted sound is asked
    # about, never refused for not being on the list.
    # A weather question is not a sound question (mis-routing
    # fix, Nov 20, round 4): "is it raining outside" and "is
    # it going to rain this weekend" ask about the weather —
    # the forecast answers them, and a room microphone cannot
    # hear future rain, nor rain outside through a wall. The
    # research door owns them. "Is that rain?" (hearing a
    # sound right now) and "do you hear rain?" still reach the
    # listener — they frame it as hearing, not weather.
    if re.search(r"\bis it (raining|snowing)\b", lowered) or \
            re.search(r"\bis it going to (rain|snow)\b", lowered):
        return None
    m = re.search(r"\bis (?:that|this|it) (?:a |an |the )?(.+?)\??$",
                  lowered)
    if m:
        word = re.sub(r"[^a-z ]", "", m.group(1)).strip()
        word = re.sub(r"\s+", " ", word)
        if word and "song" not in word and "music" not in word \
                and _is_sound_word(word, lowered):
            return ("asked", word, source)
    m = re.search(r"\bdo you hear (?:a |an |the )?(.+?)\??$",
                  lowered)
    if m:
        word = re.sub(r"[^a-z ]", "", m.group(1)).strip()
        word = re.sub(r"\s+", " ", word)
        if word and "song" not in word and "music" not in word \
                and _is_sound_word(word, lowered):
            return ("asked", word, source)
    return None


def handle_chat_turn(text, switches=None, base=None, _tap=None,
                     _mic=None, _sessions=None, _tokenizer=None,
                     _audio=None, tier=None):
    """A sound-identification ask in chat: "what's that
    sound?", "what do you hear?", "is that a dog barking?".
    Returns the reply string, or None when the turn is not a
    sound ask. One 10-second listen to the microphone (room /
    outside) or the PC's own sound, answered in plain words
    with the scores as a hedge. Ask-only, no new switch; a
    refused listen says so plainly here, never handed to the
    brain to guess at. Never raises."""
    try:
        parsed = parse_sound_request(text)
        if parsed is None:
            return None
        kind, asked, source = parsed
        extra = []
        if kind == "asked" and asked:
            # One embedding, ranked against both kinds in
            # score_audio — the sound could be in the room or
            # outside.
            extra = [("room", asked, asked)]
        ok, result, reason = listen_once(
            switches=switches, base=base, source=source,
            _tap=_tap, _mic=_mic, _sessions=_sessions,
            _tokenizer=_tokenizer, _audio=_audio,
            extra_labels=extra, tier=tier)
        if ok:
            return render_result(result, kind, asked)
        if reason:
            return reason
        return ("I listened for ten seconds and heard nothing "
                "— silence, so there was no sound to understand.")
    except Exception:
        return None
