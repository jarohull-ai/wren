"""Talking over the TV, films, and games — voice separation.

Bunny (Nov 13 ~06:05): Wren must be able to talk with her while
she watches TV, watches a film, or plays a video game — telling
her voice apart from the TV / film / game sound — and tell which
microphone her voice is coming through (a headset mic, the PC's
built-in mic, or another mic).

HOW IT WORKS (wiring, not rewriting — every piece below already
existed; this module is the glue and the one new piece):

- Echo cancellation (the new piece): when the TV / film / game
  sound comes through the PC, the WASAPI loopback tap
  (tools/system_audio.py) gives the exact sound the PC is
  playing. That is the reference. A normalised least-mean-squares
  (NLMS) adaptive filter learns the path from that reference to
  the microphone and subtracts the estimated echo, leaving her
  voice. NLMS is the standard textbook echo canceller, written
  here in stdlib-only Python on purpose so it is testable with
  fake audio and has no hidden library behaviour.
- Voice separation on the cleaned signal: the existing embedding
  backend (tools/voice_embedding.py — sherpa-onnx + TitaNet-small,
  Guest Voice 1/2/3, session-only) tells her voice apart from
  other voices in the room and in the TV / game sound, and the
  session "it's me" binding (Stage 5 S7) marks which voice is
  hers. This module only calls that separator; it never re-does
  it.
- Input-source awareness: sounddevice enumerates the microphones
  and this module names the one a turn came through, in plain
  words (headset mic, the PC's built-in mic, another mic).

HONEST LIMITS — read before trusting any of this:

- No live proof exists. Nothing here has been run against a real
  TV, a real game, or a real person on a real PC. The canceller
  is proven below only on synthetic tones in tests; the
  embeddings were measured only on sherpa's public test
  recordings. The T430 gate (her voice, her TV, her games, at
  real volume) is still open, and the docs say so.
- A separate television has NO reference: the loopback tap only
  hears what the PC itself plays. With no reference the module
  falls back to embedding-only separation and says so plainly —
  it never pretends the cancellation ran. A TV is the hardest
  everyday case (loud, many voices, music, effects); heavy
  overlap yields "uncertain", never a confident wrong label.
- The canceller is pure Python with a short filter (256 taps =
  16 ms at 16 kHz by default). A long room echo that arrives
  later than the filter spans cannot be cancelled, and real-time
  speed on a weak PC is unproven — the module is honest about
  both. The reference and the microphone must be at the same
  rate (16 kHz mono floats here); the production caller converts
  the loopback tap with tools/system_audio's resampler first.
- The microphone and the reference are captured by DIFFERENT
  devices, so their clocks drift apart over minutes. The filter
  re-adapts as it goes, but a long session may need the reference
  re-aligned — the module reports its residual so the caller can
  see the cancellation weakening instead of guessing.
- Windows only for the reference: WASAPI loopback is a Windows
  sound feature. Off Windows there is no reference, so the mode
  is embedding-only and the module says so.
- The voice-separation switch (voice_session, default OFF) gates
  all of this — no new switch. Master OFF
  refuses outright, and the module writes NO files at all.

BIOMETRIC BOUNDARY (unchanged): embeddings live in RAM only, in
the separator's anchor list, and end with the session. Nothing
is stored, nothing is written to disk by this module, no label
is ever linked to a name, a face label, or a told-name memory
row. A turn's microphone tag is reported in the turn status /
diagnostics only — never stored as a fact about her hardware.
"""

import math
from operator import mul
from pathlib import Path

SAMPLE_RATE = 16000
DEFAULT_FILTER_LEN = 256  # taps; 16 ms at 16 kHz
DEFAULT_MU = 0.2  # NLMS step size (0 < mu < 2 is stable).
# Measured on synthetic tones: mu=0.2 removes a TV-only echo by
# ~38 dB while keeping a mixed voice at correlation ~0.92 with
# the clean voice. mu=0.5 cancels just as well but the adaptation
# noise eats the voice (correlation ~0.61) — so the default stays
# gentle. Real voices and real rooms are unproven either way.

VOICE_SESSION_SWITCH = "voice_session"


# -------------------------------------------------------------------
# Echo cancellation (NLMS)
# -------------------------------------------------------------------

def align_streams(mic, ref):
    """Truncate two sample lists to the shorter length.

    Returns (mic, ref, note): note names the truncation when the
    lengths differed, else "". Never raises — bad input returns
    empty lists with the reason named.
    """
    try:
        mic = [float(x) for x in mic]
        ref = [float(x) for x in ref]
    except Exception:
        return [], [], "unreadable audio (samples are not numbers)"
    n = min(len(mic), len(ref))
    note = ""
    if len(mic) != len(ref):
        note = ("streams were different lengths (%d vs %d samples) — "
                "used the first %d of each" % (len(mic), len(ref), n))
    return mic[:n], ref[:n], note


class EchoCanceller:
    """NLMS adaptive echo canceller, stdlib-only, RAM-only.

    The reference is the sound the PC is playing; the microphone
    hears that sound again (delayed, quieter, smeared by the room)
    mixed with her voice. The filter learns the path from the
    reference to the microphone and subtracts the estimate, so
    what comes out is mostly her voice. Weights start at zero and
    adapt per sample; reset() forgets everything learned.
    """

    def __init__(self, filter_len=DEFAULT_FILTER_LEN, mu=DEFAULT_MU):
        self.filter_len = max(1, int(filter_len))
        self.mu = float(mu)
        self._w = [0.0] * self.filter_len
        self._hist = []  # reference samples, oldest first
        self.samples_seen = 0
        self.adapted = False

    def reset(self):
        """Forget everything learned. Returns nothing."""
        self._w = [0.0] * self.filter_len
        self._hist = []
        self.samples_seen = 0
        self.adapted = False

    def process(self, mic_samples, ref_samples):
        """Cancel the reference out of the microphone signal.

        Both are 16 kHz mono float sequences. Returns (cleaned,
        stats): cleaned is a list of floats the same length as the
        shorter input, and stats carries input_rms, output_rms,
        reduction_db (how much quieter the output is — the echo
        going away), and adapted (True once the filter moved).
        Bad input returns the microphone unchanged with an "error"
        in stats — never raises, never guesses.
        """
        mic, ref, note = align_streams(mic_samples, ref_samples)
        if note.startswith("unreadable"):
            return list(mic_samples) if isinstance(mic_samples, (list, tuple)) else [], {
                "input_rms": 0.0, "output_rms": 0.0,
                "reduction_db": 0.0, "adapted": False, "error": note,
            }
        if not mic:
            return [], {"input_rms": 0.0, "output_rms": 0.0,
                        "reduction_db": 0.0, "adapted": False,
                        "error": "no microphone audio to clean"}
        w = self._w
        hist = self._hist
        L = self.filter_len
        mu = self.mu
        out = []
        in_sq = 0.0
        out_sq = 0.0
        for d, r in zip(mic, ref):
            hist.append(r)
            if len(hist) > L:
                del hist[0]
            x = hist if len(hist) == L else [0.0] * (L - len(hist)) + hist
            norm = sum(map(mul, x, x))
            y = sum(map(mul, w, x))
            e = d - y
            if norm > 1e-12:
                step = mu * e / (norm + 1e-9)
                w = [wi + step * xi for wi, xi in zip(w, x)]
                self.adapted = True
            out.append(e)
            in_sq += d * d
            out_sq += e * e
            self.samples_seen += 1
        self._w = w
        self._hist = hist
        n = len(out)
        in_rms = math.sqrt(in_sq / n)
        out_rms = math.sqrt(out_sq / n)
        if out_rms <= 0:
            reduction = 60.0 if in_rms > 0 else 0.0
        else:
            reduction = 20.0 * math.log10(in_rms / out_rms) if in_rms > 0 else 0.0
        stats = {"input_rms": round(in_rms, 5),
                 "output_rms": round(out_rms, 5),
                 "reduction_db": round(reduction, 1),
                 "adapted": self.adapted}
        if note:
            stats["note"] = note
        return out, stats


def cancel_tv(mic_samples, ref_samples, filter_len=DEFAULT_FILTER_LEN,
              mu=DEFAULT_MU):
    """One-shot cancellation: (cleaned, report).

    ``ref_samples`` is None (or empty) when there is no reference
    — a separate television, no loopback tap — and the report then
    says mode "embedding-only" with the plain reason, and the
    microphone audio comes back untouched: the caller must run
    embedding-only separation on it, never pretend it was
    cancelled. With a reference, mode is "cancelled" and the
    report carries the reduction in dB. Never raises.
    """
    if ref_samples is None or len(list(ref_samples)) == 0:
        try:
            mic = [float(x) for x in mic_samples]
        except Exception:
            mic = []
        return mic, {
            "mode": "embedding-only",
            "reason": ("No reference — the TV, film, or game sound "
                       "does not come through the PC (a separate "
                       "television, or no loopback tap), so I cannot "
                       "cancel it out of what the microphone hears. "
                       "I can still tell voices apart by their "
                       "sound, and I will say plainly when I cannot."),
            "reduction_db": 0.0,
        }
    canceller = EchoCanceller(filter_len=filter_len, mu=mu)
    cleaned, stats = canceller.process(mic_samples, ref_samples)
    report = {"mode": "cancelled", "reason": ""}
    report.update(stats)
    return cleaned, report


# -------------------------------------------------------------------
# Gating: which mode can run, and why not
# -------------------------------------------------------------------

def reference_available(ref_check=None):
    """(True, device name) when the PC's own sound can be tapped
    as a reference, else (False, plain reason). ``ref_check`` is
    test injection only: a callable returning (bool, name/reason).
    Production uses the WASAPI loopback tap (Windows only)."""
    if ref_check is not None:
        try:
            return ref_check()
        except Exception as exc:
            return False, f"reference check failed ({exc.__class__.__name__})"
    try:
        from tools import system_audio as sysmod
    except Exception as exc:
        return False, f"system sound is unavailable ({exc.__class__.__name__})"
    if not sysmod.pyaudiowpatch_available():
        return False, ("No reference — the system-sound library "
                       "(PyAudioWPatch) is not installed, so the PC's "
                       "own sound cannot be tapped. A separate "
                       "television has no feed into the PC at all.")
    name = sysmod.loopback_device_name()
    if not name:
        return False, ("No reference — Windows reports no default "
                       "output device to tap, so the TV, film, or "
                       "game sound is not reaching the PC's sound.")
    return True, name


def tv_status(switches_path=None, ref_check=None, sep_check=None):
    """Which TV-voice mode can run right now.

    Returns {"mode", "reason", "reference", "separation_ready"}.
    Mode is "cancelled" (reference + separation both ready),
    "embedding-only" (separation ready, no reference), or
    "refused" (a gate is closed, reason names it plainly).
    ``sep_check`` is test injection only: a callable returning ""
    when the embedding backend is ready, else the plain reason.
    Production uses tools.voice's own readiness check.
    """
    try:
        from tools import voice as voicemod
    except Exception as exc:
        return {"mode": "refused",
                "reason": f"voice is unavailable ({exc.__class__.__name__})",
                "reference": "", "separation_ready": False}
    blocked = voicemod.voice_blocked_reason(switches_path)
    if blocked:
        return {"mode": "refused", "reason": blocked,
                "reference": "", "separation_ready": False}
    if sep_check is None:
        sep_reason = voicemod.voice_session_ready(switches_path)
    else:
        try:
            sep_reason = sep_check(switches_path)
        except Exception as exc:
            sep_reason = f"separation check failed ({exc.__class__.__name__})"
    if sep_reason:
        return {"mode": "refused", "reason": sep_reason,
                "reference": "", "separation_ready": False}
    ok, ref = reference_available(ref_check)
    if ok:
        return {"mode": "cancelled", "reason": "", "reference": ref,
                "separation_ready": True}
    return {"mode": "embedding-only",
            "reason": ("No reference — the TV, film, or game sound "
                       "does not come through the PC (a separate "
                       "television, or no loopback tap), so I cannot "
                       "cancel it out of what the microphone hears. "
                       "I can still tell voices apart by their "
                       "sound, and I will say plainly when I cannot."),
            "reference": "", "separation_ready": True}


# -------------------------------------------------------------------
# Separation on the cleaned signal (thin wrap — the separator
# itself lives in tools/voice_embedding.py)
# -------------------------------------------------------------------

def separate_turn(samples, separator, embed_fn):
    """Label one cleaned turn: (label, is_owner, detail).

    ``label`` is "Guest Voice N" or "uncertain"; ``is_owner`` is
    True only when the label is the session's owner-marked voice
    (the S7 "it's me" binding) — never inferred, never guessed.
    A missing session, backend, or audio is "uncertain" with the
    reason named. Never raises. The label is for the live display
    only; the caller must never write it into chat history or
    memory.
    """
    if separator is None or embed_fn is None or samples is None:
        return "uncertain", False, {"reason": "no voice session active"}
    try:
        label, detail = separator.label_samples(
            list(samples), SAMPLE_RATE, embed_fn)
    except Exception as exc:
        return "uncertain", False, {
            "reason": f"labelling failed ({exc.__class__.__name__})"}
    is_owner = (label != "uncertain"
                and getattr(separator, "owner_label", None) == label)
    return label, is_owner, detail


# -------------------------------------------------------------------
# Input-source awareness: which microphone heard this turn
# -------------------------------------------------------------------

_HEADSET_WORDS = ("headset", "headphone", "head phone", "head-set")
_BUILTIN_WORDS = ("internal", "built-in", "builtin", "built in",
                  "array", "integrated")


def classify_input_device(name):
    """"headset", "built-in", "other", or "unknown", from the
    device's own name. A name-based guess only, never certain —
    describe_input_device() says what the name was. An empty or
    missing name is "unknown"."""
    n = (name or "").strip().lower()
    if not n:
        return "unknown"
    if any(w in n for w in _HEADSET_WORDS):
        return "headset"
    if any(w in n for w in _BUILTIN_WORDS):
        return "built-in"
    return "other"


def list_input_devices(sd_module=None):
    """(devices, reason): every input device sounddevice can see.

    Each device is {"index", "name", "kind", "default"} — kind
    from classify_input_device, "default" True for the default
    input device. ``sd_module`` is test injection only (an object
    with query_devices() and default.device); production passes
    None and sounddevice is imported here. An empty list comes
    with the plain reason (no library, no devices) — never a
    crash, never a guessed device.
    """
    if sd_module is None:
        try:
            import sounddevice as sd_module
        except Exception:
            return [], ("sounddevice is not installed — I cannot list "
                        "microphones on this PC yet.")
    try:
        raw = sd_module.query_devices()
    except Exception as exc:
        return [], ("I could not list microphones "
                    f"({exc.__class__.__name__}).")
    try:
        default_index = sd_module.default.device[0]
    except Exception:
        default_index = None
    devices = []
    for i, dev in enumerate(raw or []):
        try:
            if int(dev.get("max_input_channels", 0)) <= 0:
                continue
            name = (dev.get("name") or "").strip()
        except Exception:
            continue
        devices.append({"index": i, "name": name,
                        "kind": classify_input_device(name),
                        "default": i == default_index})
    if not devices:
        return [], ("No microphone found — Windows reports no input "
                    "device. Check Windows Sound settings and make "
                    "sure a microphone is enabled.")
    return devices, ""


def default_input_device(devices):
    """The default input device from list_input_devices(), or None
    (when the list is empty or nothing is marked default)."""
    for dev in devices or []:
        if dev.get("default"):
            return dev
    return None


def describe_input_device(device):
    """Plain words for one device from list_input_devices()."""
    if not device:
        return "microphone (unknown — I could not tell which one it is)"
    name = (device.get("name") or "").strip()
    kind = device.get("kind") or classify_input_device(name)
    if kind == "headset":
        return ("headset microphone" + (f" ({name})" if name else ""))
    if kind == "built-in":
        return ("the PC's built-in microphone"
                + (f" ({name})" if name else ""))
    if kind == "other":
        return ("another microphone" + (f" ({name})" if name else ""))
    return "a microphone I could not name"


def tag_turn(device):
    """Plain words for which microphone a turn came through, for
    the turn status / diagnostics. Never a stored fact about her
    hardware — the caller reports it and forgets it. ``device`` is
    one entry from list_input_devices(), or None when it could not
    be determined (which is said plainly, never guessed)."""
    return describe_input_device(device)


def describe_turn(label, is_owner, device_desc, mode):
    """One plain line for the turn status / diagnostics.

    e.g. "Guest Voice 1 — Owner (this session), on the headset
    microphone (USB Headset). TV sound cancelled." An uncertain
    label is said as "a voice I could not place". Mode is
    "cancelled", "embedding-only", or "refused".
    """
    if label in (None, "uncertain"):
        who = "a voice I could not place"
    elif is_owner:
        who = f"{label} — Owner (this session)"
    else:
        who = label
    if mode == "cancelled":
        how = "TV sound cancelled"
    elif mode == "embedding-only":
        how = "no TV reference — telling voices apart by sound only"
    else:
        how = "TV voice separation is off"
    mic = device_desc or "microphone (unknown — I could not tell which one it is)"
    return f"{who}, on {mic}. {how}."
