"""Discord voice (Stage 4 S5) — voice only. Telegram text is
Stage 5 S4 and is NOT built here.

The order is the safety: receive test, then listen-only in
a real channel, then speak. Speaking first would put an
unproven voice into a room full of people.

What is built here:

- The receive test, as a separate small script
  (`tools/discord_voice_receive_test.py`): one voice
  channel, one person speaking — does decrypted per-user
  PCM arrive, labelled with the right account? That test
  decides the stack. With no token and no channel it
  reports NOT RUN and names the exact conditions it needs;
  it never attempts a real connection without them.
- The bridge (`VoiceBridge`): listen-only first, then
  speak. Per-user streams mean attribution comes free with
  the channel — each person's voice arrives as its own
  stream, tagged with their account. No diarization, no
  voiceprints, nothing stored: frames are processed and
  dropped, and no audio file is ever written.
- The fake transport (`FakeVoiceTransport`): the test
  harness, mirroring the text half's fake — recorded
  per-user frames in, recorded Opus packets out, never to
  a real server. A channel going down is handled without
  taking the app down.

What is NOT built here, and why:

- The live receive test itself: it needs a real Discord
  voice channel, a real person speaking, and the DAVE
  ecosystem as it stands that day. No Python stack has a
  proven receive + DAVE combination as of Nov 2026, and
  the sandbox has no token, no server, and no channel
  (decision 44: the server and channel are still
  unnamed). If the test fails on every stack, voice
  listening waits until the ecosystem settles, and text
  still ships. That is a real possibility and the plan
  carries it.
- The `discord_voice` switch is NOT added here. The plan
  says it is not added until its channel's first proof
  exists — and there is no proof yet. The bridge refuses
  plainly without a stack or a channel; when the first
  proof exists, the switch is added in main.py, the GUI's
  switches_info, and the features file, default OFF.
- The voice-separation backend (sherpa-onnx + TitaNet) is
  NOT needed for this: Discord gives app identity first,
  separation is the fallback — and that backend is Stage 2
  work, still unbuilt. S5 does not wait on it and does not
  build it.

Rate and length limits: the voice-adjacent text limits
from the text transport hold here too (1 message/second/
channel, 2000 characters max, one message per answer) —
imported from the text module, never redefined.

Stdlib only (the voice stack is checked with find_spec,
never imported at module level). Never raises.
"""

import importlib.util
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"

try:
    from tools.discord import (
        MAX_MESSAGE_CHARS, MIN_SEND_INTERVAL_SECONDS)
except Exception:
    MAX_MESSAGE_CHARS = 2000
    MIN_SEND_INTERVAL_SECONDS = 1.0


def voice_stack_status():
    """What of the voice stack is here, what is missing.
    Uses find_spec — nothing is imported, so checking never
    loads a library. Returns {"discord", "davey",
    "voice_recv", "sherpa", "vosk", "ready", "reason"}."""
    try:
        def _present(name):
            try:
                return importlib.util.find_spec(name) is not None
            except (ImportError, ValueError, AttributeError):
                # A dotted name whose parent is missing raises
                # instead of returning None — that means absent.
                return False

        found = {
            "discord": _present("discord"),
            "davey": _present("davey"),
            "voice_recv": _present("discord.ext.voice_recv"),
            "sherpa": _present("sherpa_onnx"),
            "vosk": _present("vosk"),
        }
        missing = [k for k, v in found.items() if not v]
        ready = found["discord"] and found["davey"]
        if ready:
            reason = ("The voice stack is here (discord.py + "
                      "DAVE). The receive test still decides "
                      "whether per-user PCM arrives — a library "
                      "existing is not a receive path proven.")
        elif not found["discord"]:
            reason = ("discord.py is not installed — the voice "
                      "bridge cannot run at all until it is. "
                      "The installer offers it; saying no is "
                      "fine, voice just says so plainly.")
        else:
            reason = ("discord.py is here but DAVE (davey) is "
                      "not — voice cannot decrypt a channel "
                      "without it. The installer offers "
                      "discord.py[voice].")
        out = dict(found)
        out["ready"] = ready
        out["reason"] = reason
        out["missing"] = missing
        return out
    except Exception:
        return {"discord": False, "davey": False,
                "voice_recv": False, "sherpa": False,
                "vosk": False, "ready": False,
                "missing": ["discord", "davey", "voice_recv",
                            "sherpa", "vosk"],
                "reason": ("The voice stack could not be "
                           "checked — nothing is assumed present.")}


class FakeVoiceTransport:
    """The test harness: a voice channel with no network.

    Feed it recorded per-user frames; :meth:`poll_frame`
    hands them out one at a time, :meth:`send_opus` records
    what Wren would have spoken — never to a real server.
    A frame is {"user", "ssrc", "pcm", "speaking"}: the user
    is the Discord account the stream belongs to, so
    attribution comes free with the channel. :meth:`drop`
    simulates the channel going down: the transport stops
    delivering, and the bridge must stay up. It enforces
    the same limits as the text transport for anything
    voice-adjacent that becomes text: at most one message
    per second per channel, at most 2000 characters.

    ``clock`` is injectable so tests can move time without
    sleeping."""

    def __init__(self, frames=None, clock=None):
        self._frames = [dict(f) for f in (frames or [])]
        self._clock = clock or time.time
        self.sent = []
        self._last_sent = {}
        self.connected = False
        self.dropped = False

    def connect(self):
        self.connected = True
        self.dropped = False
        return {"ok": True, "transport": "fake",
                "note": "Fake voice channel — no network, no "
                        "real server."}

    def disconnect(self):
        self.connected = False
        return {"ok": True, "transport": "fake"}

    def drop(self):
        """The channel goes down. The transport stops
        delivering; the bridge must stay up."""
        self.connected = False
        self.dropped = True
        return {"ok": True, "transport": "fake",
                "note": "Channel dropped (simulated)."}

    def poll_frame(self):
        """The next recorded frame, or None when the channel
        is quiet — or down, in which case the bridge is told
        by the return, not by a crash."""
        if not self.connected:
            return None
        if not self._frames:
            return None
        return dict(self._frames.pop(0))

    def send_opus(self, channel, text):
        """Record one spoken turn. Returns {"sent", "reason"}.
        Refused, never retried: too long, too soon, or the
        channel name is empty."""
        text = (text or "").strip()
        channel = (channel or "").strip()
        if not channel:
            return {"sent": False,
                    "reason": "No channel named — nothing was spoken."}
        if not text:
            return {"sent": False,
                    "reason": "Nothing to say — the turn was empty."}
        if len(text) > MAX_MESSAGE_CHARS:
            return {"sent": False,
                    "reason": "Too long for Discord (%d characters — "
                              "the limit is %d). Shorten it; it was "
                              "never split into a burst."
                              % (len(text), MAX_MESSAGE_CHARS)}
        now = self._clock()
        last = self._last_sent.get(channel)
        if last is not None and \
                now - last < MIN_SEND_INTERVAL_SECONDS:
            return {"sent": False,
                    "reason": "Too soon — Wren speaks at most once "
                              "per second per channel. Wait a second; "
                              "it was not retried."}
        self._last_sent[channel] = now
        self.sent.append({"channel": channel, "text": text,
                          "author": "Wren", "at": now})
        return {"sent": True, "reason": ""}


class VoiceBridge:
    """The voice bridge: listen-only first, then speak. It
    lives on the PC; the phone does not need its own bridge.

    The pipeline per stream: decrypt (DAVE) → Opus decode →
    PCM 48 kHz → voice-activity detection and endpointing →
    streaming speech-to-text (Vosk, offline) → labelled text
    onto the board. In this sandbox the decrypt + decode
    half does not exist anywhere, so the bridge runs on the
    fake transport with recorded frames and a caller-given
    STT function (Vosk in production, a stub in tests) —
    and says plainly which half is fake. A channel going
    down never takes the bridge down. While Wren speaks,
    inbound transcription is paused: Wren never
    transcribes its own voice back as someone speaking."""

    def __init__(self, transport, allowlist=None,
                 switches=None, on_transcript=None,
                 stt_fn=None, base=None):
        self.transport = transport
        self.allowlist = allowlist or {}
        self.switches = dict(switches or {})
        self.on_transcript = on_transcript
        self.stt_fn = stt_fn
        self.base = Path(base) if base else BASE
        self.running = False
        self.speaking = False
        self.channel = (self.allowlist.get("voice_channel") or
                        self.allowlist.get("channel") or "").strip()
        self.transcripts = []
        self.drops_seen = 0

    def _stack_ok(self):
        """The real path needs the stack; the fake transport
        is the test harness and does not."""
        if isinstance(self.transport, FakeVoiceTransport):
            return True, ""
        status = voice_stack_status()
        if not status["ready"]:
            return False, status["reason"]
        return True, ""

    def start(self):
        """Start listening. Returns (ok, reason). Refuses
        plainly when the stack is absent, when no voice
        channel is named, or when master is off. Never raises."""
        try:
            if self.switches.get("master") is False:
                return False, "Master switch is OFF — turn it on in the Switches tab to use it."
            ok, reason = self._stack_ok()
            if not ok:
                return False, reason
            if not self.channel:
                return False, ("No voice channel is named — name "
                               "one in the Discord allowlist first. "
                               "No channel, no listening.")
            result = self.transport.connect()
            if not result.get("ok"):
                return False, ("The voice channel could not be "
                               "joined (%s)."
                               % result.get("note", "no reason"))
            self.running = True
            return True, ("Listening in %s (transport: %s)."
                          % (self.channel,
                             result.get("transport", "unknown")))
        except Exception as e:
            return False, ("The voice bridge could not start "
                           "(%s)." % e.__class__.__name__)

    def stop(self):
        """Stop listening. Idempotent. Never raises."""
        try:
            self.running = False
            self.speaking = False
            try:
                self.transport.disconnect()
            except Exception:
                pass
            return True
        except Exception:
            return False

    def listen_tick(self):
        """One tick: one frame, at most. Returns {"heard",
        "user", "text", "reason", "alive"}. A channel going
        down is a reason, not a crash: alive stays True and
        the bridge keeps running. While Wren speaks, inbound
        transcription is paused — the frame is dropped with
        its reason, never transcribed. Never raises."""
        out = {"heard": False, "user": None, "text": None,
               "reason": "", "alive": True}
        try:
            if not self.running:
                out["reason"] = "The bridge is not running."
                return out
            if self.speaking:
                out["reason"] = ("Inbound paused while speaking — "
                                 "Wren never transcribes its own "
                                 "voice back as someone speaking.")
                return out
            frame = self.transport.poll_frame()
            if frame is None:
                if getattr(self.transport, "dropped", False):
                    self.drops_seen += 1
                    out["reason"] = ("The voice channel went down "
                                     "— the bridge is still up, "
                                     "listening again when it comes "
                                     "back.")
                else:
                    out["reason"] = "The channel is quiet."
                return out
            if not frame.get("speaking", True):
                out["reason"] = ("No speech in this frame — "
                                 "silence is not transcribed.")
                return out
            user = (frame.get("user") or "").strip() or "unknown"
            text = ""
            if self.stt_fn is not None:
                try:
                    text = (self.stt_fn(frame) or "").strip()
                except Exception:
                    text = ""
            if not text:
                out["reason"] = ("Speech was heard from %s but "
                                 "nothing could be transcribed from "
                                 "it." % user)
                return out
            entry = {"user": user, "text": text,
                     "channel": self.channel, "at": time.time()}
            self.transcripts.append(entry)
            try:
                if self.on_transcript is not None:
                    self.on_transcript(user, text)
            except Exception:
                pass
            out["heard"] = True
            out["user"] = user
            out["text"] = text
            out["reason"] = "Heard %s: %s" % (user, text)
            return out
        except Exception as e:
            out["reason"] = ("That listen tick failed (%s) — the "
                             "bridge is still up."
                             % e.__class__.__name__)
            return out

    def speak(self, text):
        """Speak one turn as Opus. While speaking, inbound
        transcription is paused (see listen_tick). Returns
        {"sent", "reason"}. Refused, never retried: too long,
        too soon, no channel, or the bridge is not running.
        The speaking flag clears with end_speaking() — on the
        real transport, when playback ends; on the fake, when
        the caller says so."""
        try:
            if not self.running:
                return {"sent": False,
                        "reason": "The bridge is not running."}
            result = self.transport.send_opus(self.channel, text)
            if result.get("sent"):
                self.speaking = True
            return result
        except Exception as e:
            return {"sent": False,
                    "reason": ("That turn could not be spoken (%s)."
                               % e.__class__.__name__)}

    def end_speaking(self):
        """Playback ended — inbound transcription resumes.
        Never raises."""
        try:
            self.speaking = False
            return True
        except Exception:
            return False

    def status(self):
        """The bridge in one place. Never raises."""
        try:
            stack = voice_stack_status()
            return {"running": self.running,
                    "speaking": self.speaking,
                    "channel": self.channel or "(none named)",
                    "transport": ("fake" if isinstance(
                        self.transport, FakeVoiceTransport)
                        else "real"),
                    "transcripts": len(self.transcripts),
                    "drops_seen": self.drops_seen,
                    "stack_ready": stack["ready"],
                    "status": ("%s in %s, %d transcript(s), %d "
                               "channel drop(s) seen."
                               % ("Listening" if self.running
                                  else "Stopped",
                                  self.channel or "(no channel)",
                                  len(self.transcripts),
                                  self.drops_seen))}
        except Exception:
            return {"running": False, "speaking": False,
                    "channel": "(none named)", "transport": "fake",
                    "transcripts": 0, "drops_seen": 0,
                    "stack_ready": False,
                    "status": "The voice bridge could not be read."}
