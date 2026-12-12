"""Robot-like hearing for Wren PC — the ears of the always-listening
voice mode.

Bunny (Nov 13 ~08:52 + ~09:03): robot-like hearing for Wren, as good
as it can be gotten, through the PC microphone AND through multiple
microphones, with a description of how it works and what would make
it work better (a microphone on each person first). The V19 pack
was skipped at her order — the next pack is the version WITH
hearing.

WHAT IT IS — the layers, cheapest and most reliable first (from the
robot-hearing research, ~/workspace/research_notes/
robot-hearing-speaker-noise-20261113-1441/report.md — HARK/ASIMO,
Pepper, Furhat, and the 2026 pet-robot paper):

1. Cancel what the PC itself is playing. The WASAPI loopback tap
   (tools/system_audio.py) gives the exact sound the PC is playing
   — game, video, music. That is the reference. The NLMS echo
   canceller (tools/tv_voice.py) subtracts it from each microphone
   stream. A separate television the PC is not playing has NO
   reference, and the module says so plainly instead of
   pretending — it falls back to embedding-only separation.
2. More than one microphone. sounddevice lists the microphones;
   this module picks them — the default mic, named mics, or all
   of them. A mic on each person means separate streams, so each
   person's voice gets its own cleaned stream instead of one
   mixed stream. A mic array (4 mics, Pepper's configuration)
   is the single highest-leverage extra piece of hardware: it
   turns "TV in the corner vs person on the sofa" from a spectral
   problem into a spatial one.
3. Noise cleanup + voice activity detection, stdlib-only. An
   adaptive noise floor tracks the quiet level; frames above it
   are speech, frames below it are gated down. This is a GATE,
   not RNNoise/DeepFilterNet — it silences quiet frames but does
   not clean noise inside speech, and the module says so. Those
   libraries are the production-grade upgrade and are not
   installed here.
4. Separation. The cleaned streams go to the existing embedding
   backend (tools/voice_embedding.py — sherpa-onnx + TitaNet-small,
   Guest Voice 1/2/3, session-only). This module only calls that
   separator; it never re-does it.
5. Speaker labels, session-only. The separator's anchors live in
   RAM and end with the session. The "it's me" binding (Stage 5
   S7) marks which voice is the owner's, for this session only.
6. Addressee gate — was that meant for Wren? It needs MORE THAN
   ONE clue: a wake word (caller-supplied; no wake-word detector
   is installed yet, so this clue never fires on its own today),
   the sound coming from a person and not from the TV's
   direction, a face turned toward the screen, a known voice
   (the session's owner-marked voice). One clue alone is
   "uncertain", never acted on. A wake word from the TV's
   direction is "not for Wren" — a TV false trigger, logged as
   one, never answered.
7. Privacy by construction. The voice-separation switch
   (voice_session, default OFF) gates all of this — no new
   switch. Master OFF refuses outright. The
   module writes NO files at all. A visible listening sign
   ("Listening — microphone open") tells the room the mic is
   open.

BIOMETRIC BOUNDARY (standing, non-negotiable): this module
separates voices anonymously inside one session only. It does
NOT identify anyone and it stores NO voiceprint — no enrolment,
no gallery, no centroid kept past the session, nothing written
to disk. The research is the reason why: a voice cannot be
reissued if it is stolen, a TV playing a known voice can spoof
a stored voiceprint, and a voiceprint is special-category
biometric data. If any existing code looks like it stores a
voiceprint, that is a defect to flag, never to extend.

HONEST LIMITS — read before trusting any of this:

- No live proof exists. Nothing here has been run against a real
  TV, a real game, real microphones, or real people on a real PC.
  The canceller is proven only on synthetic tones; the embeddings
  only on sherpa's public test recordings; the multi-mic and
  addressee logic only on fake streams in tests. The T430 gate
  (her voices, her TV, her games, her mics, at real volume) is
  still open, and the docs say so.
- A single microphone in a noisy room with a TV talking is the
  hardest case there is: TV speech sounds like a person, so it
  is the easiest thing to mistake for one. What makes it work
  better, in order: a microphone on each person, then a
  microphone array, then closer and quieter microphones, then a
  quieter room.
- The canceller is pure Python with a short filter (256 taps =
  16 ms at 16 kHz). A long room echo that arrives later than the
  filter spans cannot be cancelled, and real-time speed on a weak
  PC is unproven — per-stream cancellation is the slowest part
  of this module, and the live loop must watch it.
- The microphone and the reference are captured by DIFFERENT
  devices, so their clocks drift apart over minutes; the filter
  re-adapts as it goes, but a long session may need the reference
  re-aligned. The module reports its residual so the caller can
  see the cancellation weakening instead of guessing.
- Direction here is "which microphone heard it loudest", not a
  measured azimuth: with a mic on each person, the loudest mic
  is the person closest to that mic. A single microphone has no
  direction at all. The TV's direction is learned once by the
  owner (which mic hears the TV loudest) and told to the session;
  until then the direction clue is "unknown", never guessed.
- Short turns are unreliable: under 1 s is never labelled, under
  2 s is never a new voice (the separator's own rules), and heavy
  noise yields "uncertain" — safe — or, at the boundary, a
  split, never a confident wrong label.
- Windows only for the reference: WASAPI loopback is a Windows
  sound feature. Off Windows there is no reference, so the mode
  is embedding-only and the module says so.
"""

import math

from tools import tv_voice as tvmod
from tools.voice_embedding import SAMPLE_RATE

FRAME_LEN = 320  # 20 ms at 16 kHz
HANGOVER_FRAMES = 5  # keep 100 ms after speech ends
VAD_FACTOR = 4.0  # frame RMS must beat the noise floor by this
VAD_ABS_FLOOR = 0.005  # never call near-silence "speech"
GATE_FACTOR = 0.1  # quiet frames are turned down to this much
MIN_CLUES_FOR_WREN = 2  # addressee gate: this many clues or more


# -------------------------------------------------------------------
# Microphones: which ones to listen through
# -------------------------------------------------------------------

def list_microphones(sd_module=None):
    """(devices, reason): every input device, via tv_voice's list.

    Thin wrap so callers of this module do not need to know the
    enumeration lives in tv_voice. ``sd_module`` is test injection
    only (an object with query_devices() and default.device).
    """
    return tvmod.list_input_devices(sd_module)


def select_microphones(devices, wanted=None):
    """Pick which microphones to listen through.

    ``devices`` is a list from list_microphones(). ``wanted`` is
    None (the default mic only), "all" (every input device), a
    device name, or a list of names and/or indices. Returns
    (selected, notes): selected is a list of device dicts (never
    the same device twice), notes names every wanted mic that was
    not found — never a crash, never a guessed mic. An empty
    device list returns ([], reason).
    """
    devices = list(devices or [])
    if not devices:
        return [], "No microphone found — I cannot listen through any microphone yet."
    if wanted is None:
        default = tvmod.default_input_device(devices)
        if default is None:
            return [devices[0]], ""
        return [default], ""
    if isinstance(wanted, str) and wanted.strip().lower() == "all":
        return list(devices), ""
    if isinstance(wanted, str):
        wanted = [wanted]
    selected = []
    notes = []
    for want in wanted or []:
        found = None
        if isinstance(want, int):
            for dev in devices:
                if dev.get("index") == want:
                    found = dev
                    break
        else:
            name = str(want).strip().lower()
            for dev in devices:
                if (dev.get("name") or "").strip().lower() == name:
                    found = dev
                    break
        if found is None:
            notes.append("microphone %r was not found — skipped" % (want,))
        elif found not in selected:
            selected.append(found)
    if not selected:
        return [], " ".join(notes) if notes else "No microphone selected."
    return selected, " ".join(notes)


def direction_from_levels(levels):
    """Which microphone heard a turn loudest — the crude direction.

    ``levels`` is a list of per-mic RMS levels, one per selected
    microphone, in the same order as select_microphones returned
    them. Returns (index, confidence): index is the loudest mic,
    or None when the levels are too close to call or there is only
    one mic; confidence is "clear" when the loudest beats the
    second by at least 2x, else "close". Never raises; bad input
    is (None, "unknown").
    """
    try:
        vals = [float(v) for v in (levels or [])]
    except Exception:
        return None, "unknown"
    if len(vals) < 2:
        return None, "unknown"
    order = sorted(range(len(vals)), key=lambda i: vals[i], reverse=True)
    loudest, second = order[0], order[1]
    if vals[loudest] <= 0:
        return None, "unknown"
    if vals[loudest] >= 2.0 * vals[second]:
        return loudest, "clear"
    return None, "close"


# -------------------------------------------------------------------
# Noise floor + voice activity detection (stdlib-only)
# -------------------------------------------------------------------

def _rms(frame):
    if not frame:
        return 0.0
    return math.sqrt(sum(v * v for v in frame) / len(frame))


class NoiseFloor:
    """Adaptive quiet level, one per microphone stream.

    The floor is the quietest level heard in the last half-second
    (the minimum frame RMS over a sliding 25-frame window, never
    below 1e-4). Speech is bursty by nature — the gaps between
    words set the floor, and the voiced parts sit far above it.
    A steady unchanging sound (a fan, a held note, a TV drone)
    IS the floor, so it is not called speech: that is the design,
    not a bug — a steady sound carries no words. RAM only;
    reset() forgets everything.
    """

    WINDOW = 25  # 25 x 20 ms = 0.5 s

    def __init__(self):
        self._window = []
        self.floor = 0.0
        self._seen = 0

    def reset(self):
        self._window = []
        self.floor = 0.0
        self._seen = 0

    def update(self, frame_rms):
        """Feed one frame's RMS. Returns the current floor."""
        if frame_rms is None or frame_rms < 0:
            return self.floor
        self._window.append(float(frame_rms))
        if len(self._window) > self.WINDOW:
            self._window.pop(0)
        self.floor = max(min(self._window), 1e-4)
        self._seen += 1
        return self.floor

    def snr_db(self, frame_rms):
        """How far a frame sits above the floor, in dB. Negative
        means below the floor. Never raises."""
        if frame_rms <= 0 or self.floor <= 0:
            return 0.0
        return round(20.0 * math.log10(frame_rms / self.floor), 1)

    def is_speech(self, frame_rms):
        """True when a frame's RMS beats the floor by VAD_FACTOR
        and clears the absolute floor — a gate, not a judgement
        about whose voice it is."""
        return (frame_rms > VAD_ABS_FLOOR
                and frame_rms > self.floor * VAD_FACTOR)


def vad_frames(samples, floor=None):
    """(speech_flags, segments): one boolean per 20 ms frame, plus
    merged speech segments as (start_sample, end_sample) with
    100 ms hangover and gaps under 100 ms merged. ``floor`` is a
    NoiseFloor (a fresh one is made when None). Frames past the
    last full frame are dropped. Never raises — bad input returns
    ([], []).
    """
    try:
        samples = [float(x) for x in (samples or [])]
    except Exception:
        return [], []
    if not samples:
        return [], []
    if floor is None:
        floor = NoiseFloor()
    flags = []
    for i in range(0, len(samples) - FRAME_LEN + 1, FRAME_LEN):
        frame = samples[i:i + FRAME_LEN]
        rms = _rms(frame)
        floor.update(rms)
        flags.append(floor.is_speech(rms))
    # Hangover: keep HANGOVER_FRAMES after speech ends.
    held = list(flags)
    run = 0
    for i in range(len(flags) - 1, -1, -1):
        if flags[i]:
            run = HANGOVER_FRAMES
        elif run > 0:
            held[i] = True
            run -= 1
    segments = []
    start = None
    for i, on in enumerate(held):
        if on and start is None:
            start = i * FRAME_LEN
        elif not on and start is not None:
            segments.append((start, i * FRAME_LEN))
            start = None
    if start is not None:
        segments.append((start, len(held) * FRAME_LEN))
    return held, segments


def _gate_with_flags(samples, flags):
    """Apply GATE_FACTOR to the 20 ms frames whose flag is False.
    Returns (gated, gated_frames)."""
    out = []
    gated = 0
    for i in range(0, len(samples) - FRAME_LEN + 1, FRAME_LEN):
        frame = samples[i:i + FRAME_LEN]
        if flags[i // FRAME_LEN]:
            out.extend(frame)
        else:
            out.extend(v * GATE_FACTOR for v in frame)
            gated += 1
    out.extend(samples[len(out):])
    return out, gated


def gate_quiet_frames(samples, floor=None):
    """Turn down the frames that are not speech.

    Returns (gated, gated_frames): gated is the samples with every
    non-speech 20 ms frame multiplied by GATE_FACTOR, speech
    frames untouched. This is a GATE, not RNNoise/DeepFilterNet:
    it silences quiet frames but does not clean noise inside
    speech, and the caller must not claim otherwise. Never raises.
    """
    try:
        samples = [float(x) for x in (samples or [])]
    except Exception:
        return [], 0
    if not samples:
        return [], 0
    if floor is None:
        floor = NoiseFloor()
    flags, _ = vad_frames(samples, floor)
    return _gate_with_flags(samples, flags)


# -------------------------------------------------------------------
# Addressee gate — was that meant for Wren?
# -------------------------------------------------------------------

def addressee_decision(clues):
    """(decision, detail): was a turn meant for Wren?

    ``clues`` is a dict; every clue may be True, False, or None
    (unknown — counts for neither side):
      wake_word   — a wake-word detector fired (caller-supplied;
                    no wake-word detector is installed yet, so
                    this clue never fires on its own today).
      direction   — "person" (from a person, not the TV), "tv"
                    (from the TV's direction), or "unknown".
      gaze        — a face was turned toward the screen/camera
                    while speaking (caller-supplied, from the room).
      known_voice — the label is the session's owner-marked voice.
    Decision: "for Wren" needs MIN_CLUES_FOR_WREN (2) or more
    clues pointing at Wren; one clue is "uncertain" (say so, never
    act on it); none is "not for Wren". A wake word from the TV's
    direction is "not for Wren" no matter what — a TV false
    trigger, logged as one, never answered. Never raises; bad
    input is ("uncertain", reason).
    """
    try:
        clues = dict(clues or {})
    except Exception:
        return "uncertain", {"reason": "clues were unreadable", "clues": 0}
    direction = clues.get("direction")
    if clues.get("wake_word") is True and direction == "tv":
        return "not for Wren", {
            "reason": ("wake word from the TV's direction — a TV false "
                       "trigger, not a person speaking to Wren"),
            "clues": 0, "tv_false_trigger": True}
    count = 0
    used = []
    if clues.get("wake_word") is True:
        count += 1
        used.append("wake word")
    if direction == "person":
        count += 1
        used.append("direction (a person, not the TV)")
    if clues.get("gaze") is True:
        count += 1
        used.append("face turned toward the screen")
    if clues.get("known_voice") is True:
        count += 1
        used.append("a known voice")
    if count >= MIN_CLUES_FOR_WREN:
        return "for Wren", {"reason": "", "clues": count, "used": used}
    if count == 1:
        return "uncertain", {
            "reason": ("only one clue pointed at Wren (%s) — not enough "
                       "to act on, so I will say so instead of guessing"
                       % used[0]),
            "clues": 1, "used": used}
    return "not for Wren", {
        "reason": "no clue pointed at Wren",
        "clues": 0, "used": used}


# -------------------------------------------------------------------
# The hearing session — RAM only, no files
# -------------------------------------------------------------------

class RobotHearingSession:
    """One hearing session: microphones + reference + separation.

    Holds one NLMS canceller and one NoiseFloor per microphone,
    and the embedding separator the caller supplies (from
    voice.start_voice_session — this module never starts one
    itself, so the gates stay in one place). Everything lives in
    RAM; end_session() clears it all and returns how many speaker
    labels were forgotten. Never raises; never writes a file.
    """

    def __init__(self, separator=None, embed_fn=None):
        self.separator = separator
        self.embed_fn = embed_fn
        self.active = False
        self.microphones = []
        self._cancellers = []
        self._floors = []
        self.tv_mic_index = None
        self.reference_name = ""

    def start(self, microphones, reference_name=""):
        """Begin a session over the selected microphones.

        ``microphones`` is a list from select_microphones();
        ``reference_name`` is the loopback reference device name
        ("" when there is no reference — embedding-only). Returns
        (True, "") or (False, plain reason). A session with no
        microphones cannot start.
        """
        self.microphones = list(microphones or [])
        if not self.microphones:
            return False, "No microphone to listen through."
        if self.separator is not None:
            # The separator is session-scoped too: end_session()
            # stops it, so a (re)start must start it again, or
            # every turn after the first session comes back
            # "uncertain" for no visible reason.
            start = getattr(self.separator, "start", None)
            if callable(start):
                try:
                    start()
                except Exception:
                    return False, ("voice separation could not start "
                                   "— nothing is labelled")
        self._cancellers = [tvmod.EchoCanceller()
                            for _ in self.microphones]
        self._floors = [NoiseFloor() for _ in self.microphones]
        self.reference_name = reference_name or ""
        self.tv_mic_index = None
        self.active = True
        return True, ""

    def set_tv_microphone(self, index):
        """Tell the session which selected microphone hears the TV
        loudest — the TV's direction, learned once by the owner
        (the TV never moves). Returns True when the index names
        one of the selected microphones, else False (unchanged).
        Until this is set, the direction clue is "unknown"."""
        if not self.active:
            return False
        try:
            index = int(index)
        except Exception:
            return False
        if 0 <= index < len(self.microphones):
            self.tv_mic_index = index
            return True
        return False

    def mark_owner(self, label):
        """Mark one session label as the owner (the S7 "it's me"
        binding), via the separator. Never inferred, never
        automatic. Returns True when the label was marked."""
        if self.separator is None:
            return False
        try:
            return bool(self.separator.mark_owner(label))
        except Exception:
            return False

    def end_session(self):
        """Forget everything: speaker labels, cancellers, noise
        floors. Returns how many speaker labels were forgotten
        (0 when there was no separator). RAM only, always."""
        forgotten = 0
        if self.separator is not None:
            try:
                forgotten = self.separator.end_session()
            except Exception:
                forgotten = 0
        self._cancellers = []
        self._floors = []
        self.microphones = []
        self.tv_mic_index = None
        self.reference_name = ""
        self.active = False
        return forgotten

    def hear_turn(self, streams, ref_stream=None, clues=None):
        """Hear one turn across the selected microphones.

        ``streams`` is a list of per-mic 16 kHz mono float lists,
        in the same order as the selected microphones (a mic on
        each person = one stream each). ``ref_stream`` is the
        loopback reference (None = no reference, embedding-only).
        ``clues`` is the addressee dict (wake_word / gaze; the
        direction and known-voice clues are worked out here).
        Returns a report dict: {"label", "is_owner", "addressee",
        "mode", "per_mic": [...], "status_line", "reason"}. The
        main label is the stream with the most speech; every
        stream that has speech gets its own label in per_mic.
        Never raises; a dead session or no audio is "uncertain"
        with the reason named.
        """
        report = {"label": "uncertain", "is_owner": False,
                  "addressee": "uncertain", "mode": "refused",
                  "per_mic": [], "status_line": "", "reason": ""}
        if not self.active:
            report["reason"] = "no hearing session active"
            report["status_line"] = "Hearing is off — no session."
            return report
        streams = list(streams or [])
        if not streams or all(len(s) == 0 for s in streams):
            report["reason"] = "no microphone audio in this turn"
            report["status_line"] = "I heard nothing in this turn."
            return report
        mode = "cancelled" if ref_stream else "embedding-only"
        report["mode"] = mode
        per_mic = []
        speech_levels = []
        best = None  # (speech_seconds, index)
        for i, stream in enumerate(streams):
            if i >= len(self.microphones):
                break
            mic = self.microphones[i]
            if ref_stream:
                cleaned, _ = tvmod.cancel_tv(stream, ref_stream)
            else:
                cleaned = [float(x) for x in stream]
            _flags, segments = vad_frames(cleaned, self._floors[i])
            gated, _ = _gate_with_flags(cleaned, _flags)
            speech_secs = sum(e - s for s, e in segments) / float(SAMPLE_RATE)
            level = _rms([v for s, e in segments for v in gated[s:e]]) if segments else 0.0
            speech_levels.append(level)
            entry = {"mic_index": i,
                     "mic": tvmod.describe_input_device(mic),
                     "speech_seconds": round(speech_secs, 2),
                     "label": "uncertain", "is_owner": False,
                     "reason": ""}
            if speech_secs < 1.0:
                entry["reason"] = ("too short to place (under 1 s of "
                                   "speech on this microphone)")
            elif self.separator is None or self.embed_fn is None:
                entry["reason"] = ("no voice separation backend — "
                                   "sherpa-onnx or the TitaNet-small "
                                   "model file is missing")
            else:
                label, is_owner, detail = tvmod.separate_turn(
                    gated, self.separator, self.embed_fn)
                entry["label"] = label
                entry["is_owner"] = bool(is_owner)
                entry["reason"] = detail.get("reason", "")
            per_mic.append(entry)
            if best is None or speech_secs > best[0]:
                best = (speech_secs, i)
        report["per_mic"] = per_mic
        if best is not None and per_mic:
            main = per_mic[best[1]]
            report["label"] = main["label"]
            report["is_owner"] = main["is_owner"]
            report["reason"] = main["reason"]
        # Direction: which microphone heard it loudest. "Person"
        # only when the TV cannot be the loudest thing: either the
        # TV echo was cancelled out of every stream (a reference
        # was present), or the TV's microphone is known and this
        # is not it. Without a reference and without a known TV
        # microphone, the loudest stream could be the TV — so the
        # direction stays "unknown", never guessed.
        loudest, confidence = direction_from_levels(speech_levels)
        direction = "unknown"
        if loudest is not None and confidence == "clear":
            if (self.tv_mic_index is not None
                    and loudest == self.tv_mic_index):
                direction = "tv"
            elif mode == "cancelled" or self.tv_mic_index is not None:
                direction = "person"
        clues = dict(clues or {})
        clues["direction"] = direction
        clues["known_voice"] = bool(report["is_owner"])
        decision, detail = addressee_decision(clues)
        report["addressee"] = decision
        report["addressee_detail"] = detail
        # The direction itself, for the caller: a turn from the
        # TV's direction is TV sound, not a person — the
        # always-listening loop skips it for history and memory.
        report["direction"] = direction
        mic_desc = ", ".join(m["mic"] for m in per_mic) if per_mic else "no microphone"
        who = (report["label"] if report["label"] != "uncertain"
               else "a voice I could not place")
        if report["is_owner"]:
            who += " — Owner (this session)"
        how = ("TV sound cancelled" if mode == "cancelled"
               else "no TV reference — telling voices apart by sound only")
        report["status_line"] = (
            f"{who}, on {mic_desc}. {how}. "
            f"Meant for Wren: {decision.lower()}."
            + (f" ({detail.get('reason')})" if detail.get("reason") else ""))
        return report


# -------------------------------------------------------------------
# Starting a session (gates in one place) + status
# -------------------------------------------------------------------

def start_hearing_session(switches_path=None, microphones=None,
                          sd_module=None, ref_check=None,
                          sep_check=None):
    """Start a hearing session, or say plainly why it cannot start.

    Returns (session, reason): reason is "" when the session
    started. Gates, in order: voice_blocked_reason (master OFF /
    voice OFF), voice_session_ready (switch +
    sherpa-onnx + TitaNet model), microphones found. The loopback
    reference is optional — without it the session runs
    embedding-only and says so. Never raises.
    """
    try:
        from tools import voice as voicemod
    except Exception as exc:
        return None, f"voice is unavailable ({exc.__class__.__name__})"
    blocked = voicemod.voice_blocked_reason(switches_path)
    if blocked:
        return None, blocked
    if sep_check is None:
        sep_reason = voicemod.voice_session_ready(switches_path)
    else:
        try:
            sep_reason = sep_check(switches_path)
        except Exception as exc:
            sep_reason = f"separation check failed ({exc.__class__.__name__})"
    if sep_reason:
        return None, sep_reason
    devices, dev_reason = list_microphones(sd_module)
    if not devices:
        return None, dev_reason
    if microphones is None:
        selected, _notes = select_microphones(devices)
    else:
        selected, _notes = select_microphones(devices, microphones)
    if not selected:
        return None, "No microphone to listen through."
    separator, embed_fn, reason = voicemod.start_voice_session(switches_path)
    if reason:
        return None, reason
    session = RobotHearingSession(separator, embed_fn)
    ok, ref = tvmod.reference_available(ref_check)
    started, start_reason = session.start(selected, ref if ok else "")
    if not started:
        return None, start_reason
    return session, ""


def hearing_status(switches_path=None, sd_module=None, ref_check=None,
                   sep_check=None):
    """Which hearing mode can run right now.

    Returns {"mode", "reason", "microphones", "reference",
    "separation_ready", "listening_sign"}. Mode is "cancelled"
    (reference + separation both ready), "embedding-only"
    (separation ready, no reference), or "refused" (a gate is
    closed, reason names it plainly). ``microphones`` is the
    list from list_microphones() (empty when refused). The
    listening sign is the visible text for the room: it says
    whether the microphone is open.
    """
    try:
        from tools import voice as voicemod
    except Exception as exc:
        return {"mode": "refused",
                "reason": f"voice is unavailable ({exc.__class__.__name__})",
                "microphones": [], "reference": "",
                "separation_ready": False,
                "listening_sign": "Microphone closed."}
    blocked = voicemod.voice_blocked_reason(switches_path)
    if blocked:
        return {"mode": "refused", "reason": blocked,
                "microphones": [], "reference": "",
                "separation_ready": False,
                "listening_sign": "Microphone closed."}
    if sep_check is None:
        sep_reason = voicemod.voice_session_ready(switches_path)
    else:
        try:
            sep_reason = sep_check(switches_path)
        except Exception as exc:
            sep_reason = f"separation check failed ({exc.__class__.__name__})"
    if sep_reason:
        return {"mode": "refused", "reason": sep_reason,
                "microphones": [], "reference": "",
                "separation_ready": False,
                "listening_sign": "Microphone closed."}
    devices, _ = list_microphones(sd_module)
    ok, ref = tvmod.reference_available(ref_check)
    if ok:
        return {"mode": "cancelled", "reason": "",
                "microphones": devices, "reference": ref,
                "separation_ready": True,
                "listening_sign": "Listening — microphone open."}
    return {"mode": "embedding-only",
            "reason": ("No reference — the TV, film, or game sound "
                       "does not come through the PC (a separate "
                       "television, or no loopback tap), so I cannot "
                       "cancel it out of what the microphone hears. "
                       "I can still tell voices apart by their "
                       "sound, and I will say plainly when I cannot."),
            "microphones": devices, "reference": "",
            "separation_ready": True,
            "listening_sign": "Listening — microphone open."}


def listening_sign(active):
    """The visible text for the room: whether the microphone is
    open. ``active`` is True while a hearing session is running."""
    return ("Listening — microphone open." if active
            else "Microphone closed.")


def describe_setup(microphones, reference, mode):
    """One plain line for the setup: which microphones, whether
    the TV sound is cancelled. e.g. "Hearing through 3
    microphones (headset microphone, the PC's built-in
    microphone, another microphone). TV sound cancelled."
    Never raises; an empty list is said plainly."""
    if not microphones:
        return "Hearing is off — no microphone to listen through."
    names = ", ".join(tvmod.describe_input_device(m) for m in microphones)
    count = len(microphones)
    head = ("Hearing through %d microphone%s (%s)"
            % (count, "s" if count != 1 else "", names))
    if mode == "cancelled":
        tail = "TV sound cancelled."
    elif mode == "embedding-only":
        tail = ("no TV reference — telling voices apart by sound "
                "only.")
    else:
        tail = "hearing is off."
    return f"{head}. {tail}"
