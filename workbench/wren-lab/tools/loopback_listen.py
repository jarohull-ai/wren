"""Listen to the PC's own sound as a second stream (V28, listen-to-both).

The always-listening loop hears the room through the microphone.
This module hears the PC itself, through the same WASAPI loopback
tap the echo canceller uses as its reference — a second listening
stream running alongside the mic stream, so Wren can hear what
someone is saying in a YouTube video and talk about it with her.

Every line is tagged by source and kind:

- kind "speech": words spoken in the PC's sound (a video, a
  stream, a call), transcribed offline with Vosk on the loopback
  audio. Vosk cannot do sung words well, so song lyrics go to
  the lyrics worker instead (tools/lyrics_listen.py).
- kind "music": what kind of music is playing (CLAP: genre,
  mood, instruments), scored on 10-second windows of the
  loopback audio, hedged as always.
- kind "lyrics": words sung in a song, from the lyrics worker.

The mode is the "watch and listen to the screen with me" switch:
ON means this listener runs; OFF means it never runs and nothing
is kept. The listener also needs the voice_session switch (the
overall listening gate) and the ordinary voice gates (master on,
the voice switch on). The Master switch stops the
whole mode. When the mode is off, feed() drops the audio and
keeps nothing — the PC's sound is never recorded, only heard
live while the mode is on.

Where the lines go:

- The recent-lines buffer (last 100 lines, last 10 minutes) —
  the chat path answers "what did he just say in the video?"
  from here, through recent_pc_lines().
- The room history — the loop logs each line as a turn by
  "the screen", so the whole of what was heard is kept.
- The soak buffer — a heard note, never an owner turn, at most
  one every 30 seconds, so a long video does not flood forever
  memory with a note every few seconds.
- Never the senses stream as a person turn: the TV is not a
  person in the room, and the thinker must never learn room talk
  from it. The brain sees PC lines only when the owner asks
  about the screen (the reply prompt carries the recent lines
  then), or from memory through the heard notes.

The echo canceller only ever touches the MIC stream. The
loopback tap hears the PC directly, so the canceller can never
take the video's voice away — that is the safety net, and it is
why the canceller can be turned off for the mic while this
listener runs.

CPU: two Vosk streams cost about twice the speech recognition
of one. The T430 number is unmeasured (device-gated) — the
features file says so plainly, with the sandbox-measured
relative cost.
"""

import struct
import threading
import time
from collections import deque

SAMPLE_RATE = 16000
MUSIC_WINDOW_SECONDS = 10.0
MUSIC_MIN_GAP_SECONDS = 60.0
HEARD_NOTE_MIN_GAP_SECONDS = 30.0
RECENT_MAX_LINES = 100
RECENT_MAX_AGE_SECONDS = 600.0
MUSIC_MIN_COS = 0.28


class HeardLine:
    """One thing heard from the PC: source, kind, words, when."""

    def __init__(self, kind, text, confidence=None, at=None):
        self.source = "pc"
        self.kind = kind
        self.text = (text or "").strip()
        self.confidence = confidence
        self.at = at if at is not None else time.monotonic()

    def to_dict(self):
        return {"source": self.source, "kind": self.kind,
                "text": self.text, "confidence": self.confidence}


def mode_active(switches):
    """True when the watch-and-listen mode may run: the switch
    itself on, the voice_session gate on, and the ordinary voice
    gates (master on, voice on). ``switches``
    is a dict, or None (nothing on)."""
    s = switches if isinstance(switches, dict) else {}
    if not s.get("master", True):
        return False
    if not s.get("voice"):
        return False
    if not s.get("voice_session"):
        return False
    return bool(s.get("watch_and_listen"))


def mode_reason(switches):
    """The plain reason the mode is not running, or \"\" when it
    is. The first closed gate in the order the owner would fix
    it."""
    s = switches if isinstance(switches, dict) else {}
    if not s.get("master", True):
        return ("The master switch is OFF, so I cannot listen to " "the screen right now. Turn the Master switch on in the Switches tab to listen to the screen.")
    if not s.get("voice"):
        return ("The voice switch is OFF, so I cannot listen to " "the screen right now. Turn the Voice switch on in the Switches tab to listen to the screen.")
    if not s.get("voice_session"):
        return ("Voice sessions are OFF, so I cannot listen to " "the screen right now. Turn voice sessions on in the Switches tab to listen to the screen.")
    if not s.get("watch_and_listen"):
        return ("\"Watch and listen to the screen with me\" is OFF "
                "— turn it on and I will listen to the PC's sound "
                "with you.")
    return ""


# --- The live listener, for the chat path ------------------------
#
# The always-listening loop registers its listener here while it
# runs, so the chat path can answer "what did he just say in the
# video?" from the lines actually heard. One live listener at a
# time; registering a new one replaces the old.

_LIVE = None


def register_live(listener):
    global _LIVE
    _LIVE = listener


def unregister_live(listener):
    global _LIVE
    if _LIVE is listener:
        _LIVE = None


def live_listener():
    return _LIVE


def recent_pc_lines(seconds=120):
    """The PC lines heard in the last ``seconds`` (default two
    minutes), oldest first. [] when nothing is listening right
    now — the chat path says so plainly instead of guessing."""
    listener = _LIVE
    if listener is None:
        return []
    return listener.recent_lines(seconds=seconds)


def _floats_to_pcm16(samples):
    """Float samples (-1..1) to int16 PCM bytes, clamped."""
    out = bytearray()
    for v in samples:
        x = v * 32767.0
        if x > 32767.0:
            x = 32767.0
        elif x < -32767.0:
            x = -32767.0
        out += struct.pack("<h", int(round(x)))
    return bytes(out)


def _default_transcribe(samples):
    """One chunk of 16 kHz loopback audio through Vosk. Returns
    (text, reason): reason \"\" on success (text may still be
    empty — silence is normal, not a failure)."""
    try:
        from tools import voice as voicemod
    except Exception as exc:
        return "", ("voice support is unavailable (%s)"
                    % exc.__class__.__name__)
    try:
        return voicemod.transcribe_pcm(_floats_to_pcm16(samples))
    except Exception as exc:
        return "", ("loopback transcription failed (%s)"
                    % exc.__class__.__name__)


def _upsample_16k_to_48k(samples):
    """16 kHz mono floats to 48 kHz, linear interpolation. The
    top octave is not new information — it is interpolated, and
    the music scores are hedged anyway — but the pitches land
    where the CLAP mel bank expects them, which feeding 16 kHz
    audio in as if it were 48 kHz would not do."""
    if not samples:
        return []
    out = []
    n = len(samples)
    for j in range(n * 3):
        pos = j / 3.0
        i = int(pos)
        frac = pos - i
        a = samples[i]
        b = samples[i + 1] if i + 1 < n else samples[-1]
        out.append(a + (b - a) * frac)
    return out


def _default_music(samples_48k):
    """One 48 kHz window through CLAP. Returns (text, top_cos):
    text is the hedged plain-words description, or \"\" when
    nothing in the window scored confidently enough to say
    anything about. Never raises."""
    try:
        from tools import music_listen as mlmod
    except Exception:
        return "", 0.0
    try:
        result = mlmod.score_audio(samples_48k)
    except Exception:
        return "", 0.0
    if not result:
        return "", 0.0
    genre = result.get("genre") or []
    instruments = result.get("instruments") or []
    top = 0.0
    if genre:
        top = max(top, genre[0][1])
    if instruments:
        top = max(top, instruments[0][1])
    if top < MUSIC_MIN_COS:
        return "", top
    try:
        return mlmod.render_result(result), top
    except Exception:
        return "", top


def _default_record_heard(text):
    """File one heard note in the soak buffer (never an owner
    turn). Returns (ok, message)."""
    try:
        from tools import system_audio as sysmod
    except Exception as exc:
        return False, ("system sound is unavailable (%s)"
                       % exc.__class__.__name__)
    return sysmod.record_heard(text)


class LoopbackListener:
    """The second listening stream: one turn of loopback audio
    in, HeardLines out.

    ``transcribe_fn`` turns 16 kHz floats into (text, reason);
    ``music_fn`` turns 48 kHz floats into (text, top_cos);
    ``lyrics`` is a LyricsWorker (or None — lyrics unavailable);
    ``on_line`` is called with lines from the lyrics worker
    thread (feed() returns its own lines, and the caller
    handles those); ``record_heard_fn`` files heard notes.
    The ``_fn`` arguments are test injection; production uses
    the defaults. ``clock`` is time.monotonic, or a test clock.
    Never raises out of feed()."""

    def __init__(self, transcribe_fn=None, music_fn=None, lyrics=None,
                 switches_path=None, on_line=None,
                 record_heard_fn=None, clock=None):
        self._transcribe_fn = transcribe_fn or _default_transcribe
        self._music_fn = music_fn or _default_music
        self._lyrics = lyrics
        self._switches_path = switches_path
        self._on_line = on_line
        self._record_heard_fn = (record_heard_fn
                                 or _default_record_heard)
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._recent = deque(maxlen=RECENT_MAX_LINES)
        self._music_buf = []
        self._last_music_at = 0.0
        self._last_music_text = ""
        self._music_playing = None
        self._last_heard_note_at = 0.0
        self._last_heard_note_text = ""
        self._speech_unavailable = False
        self._music_unavailable = False
        self.turns_fed = 0
        self.lines_heard = 0

    # -- the feed -------------------------------------------------

    def feed(self, ref_stream, switches=None):
        """One turn of 16 kHz loopback floats (or None). Returns
        the HeardLines completed this turn (usually none, one
        speech line, or one music line). When the mode is off,
        the audio is dropped and nothing is kept. Never raises."""
        lines = []
        if switches is None:
            switches = self._read_switches()
        if not mode_active(switches):
            self._music_buf = []
            return lines
        if not ref_stream:
            return lines
        self.turns_fed += 1
        samples = [float(v) for v in ref_stream]
        now = self._clock()
        # Speech: this turn's chunk, straight through Vosk.
        try:
            text, reason = self._transcribe_fn(samples)
        except Exception as exc:
            text, reason = "", ("loopback transcription failed (%s)"
                                % exc.__class__.__name__)
        if reason and not self._speech_unavailable:
            self._speech_unavailable = True
        if (text or "").strip():
            lines.append(HeardLine(
                "speech", text, confidence=None, at=now))
        # Music: accumulate 10-second windows, at most one
        # scored line a minute, and only when something scored
        # confidently enough to say.
        music_line = self._feed_music(samples, now)
        if music_line is not None:
            lines.append(music_line)
        # Lyrics: offer the window to the worker, but only while
        # music is playing — speech windows are not lyrics.
        if self._lyrics is not None and self._music_playing:
            try:
                self._lyrics.offer(samples, music_playing=True)
            except Exception:
                pass
        for line in lines:
            self.note_line(line, notify=False)
        return lines

    def attach_lyrics(self, worker):
        """Attach a LyricsWorker: its lines come back through
        note_line, the same as lines from feed()."""
        self._lyrics = worker

    def note_line(self, line, notify=True):
        """One completed line, from feed() or from the lyrics
        worker thread: keep it, and file a heard note when one
        is due (at most one every 30 seconds, and never the same
        words twice running). ``notify`` True (the lyrics
        worker's lines) also tells the loop through on_line, so
        it can log and show the line; feed() passes False,
        because feed() returns its lines and the caller handles
        them. Thread-safe — the lyrics worker calls this from
        its own thread."""
        with self._lock:
            self._recent.append(line)
            self.lines_heard += 1
            if notify and self._on_line is not None:
                try:
                    self._on_line(line)
                except Exception:
                    pass
            now = self._clock()
            if (line.text == self._last_heard_note_text
                    or now - self._last_heard_note_at
                    < HEARD_NOTE_MIN_GAP_SECONDS):
                return
            self._last_heard_note_at = now
            self._last_heard_note_text = line.text
            try:
                self._record_heard_fn(line.text)
            except Exception:
                pass

    def _feed_music(self, samples, now):
        """Accumulate loopback audio; score a 10-second window
        when one is ready and a minute has passed since the last
        score. Returns a HeardLine, or None. Never raises."""
        self._music_buf.extend(samples)
        need = int(MUSIC_WINDOW_SECONDS * SAMPLE_RATE)
        if len(self._music_buf) < need:
            return None
        if now - self._last_music_at < MUSIC_MIN_GAP_SECONDS:
            # Keep only the latest window so the next score is
            # fresh audio, not a backlog.
            self._music_buf = self._music_buf[-need:]
            return None
        window = self._music_buf[-need:]
        self._music_buf = self._music_buf[-need:]
        self._last_music_at = now
        try:
            text, top_cos = self._music_fn(
                _upsample_16k_to_48k(window))
        except Exception:
            text, top_cos = "", 0.0
        if top_cos >= MUSIC_MIN_COS:
            self._music_playing = True
        else:
            self._music_playing = False
        if not (text or "").strip():
            if not self._music_unavailable:
                self._music_unavailable = True
            return None
        if text == self._last_music_text:
            return None
        self._last_music_text = text
        return HeardLine("music", text, confidence=top_cos, at=now)

    # -- reading back ---------------------------------------------

    def recent_lines(self, seconds=120):
        """The lines heard in the last ``seconds``, oldest
        first."""
        now = self._clock()
        cutoff = now - max(0.0, float(seconds))
        return [line for line in self._recent if line.at >= cutoff]

    def status(self):
        """Plain-words state for the features file and the
        status line: whether the mode can run, what has been
        heard, and what is unavailable (and why, once)."""
        try:
            from tools import system_audio as sysmod
            switches = sysmod.read_switches(self._switches_path)
        except Exception:
            switches = {}
        state = {"mode_active": mode_active(switches),
                 "reason": mode_reason(switches),
                 "turns_fed": self.turns_fed,
                 "lines_heard": self.lines_heard,
                 "speech_unavailable": self._speech_unavailable,
                 "music_unavailable": self._music_unavailable}
        if self._lyrics is not None:
            try:
                state["lyrics"] = self._lyrics.status()
            except Exception:
                state["lyrics"] = {"available": False,
                                   "reason": "lyrics status failed"}
        else:
            state["lyrics"] = {"available": False,
                               "reason": ("no lyrics worker — "
                                          "lyrics are off")}
        return state

    def _read_switches(self):
        try:
            from tools import system_audio as sysmod
            return sysmod.read_switches(self._switches_path)
        except Exception:
            return {}
