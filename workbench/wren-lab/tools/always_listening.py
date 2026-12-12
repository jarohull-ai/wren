"""Always-listening voice mode (V21) — the live loop.

The mode listens all the time while it is on and decides for
itself when to respond and to who. Button-controlled: the Chat
tab button turns it on and off; there is no switch for it. While
it is on it hears through the robot-like hearing session
(tools/robot_hearing.py): the microphones plus the PC's own
sound as the loopback reference, so a game, film, or music
playing through the PC is cancelled out of what the microphone
hears instead of drowning out the voices in the room. Any game
works — the mode only listens to the PC sound, so there are no
per-game hooks and no game-specific text integration.

When to speak: silent vs non-silent context plus graded
interruption (the design transfer from the real-time voice
research). In a quiet room the bar is high — only a turn clearly
meant for Wren gets an answer. In a live conversation the bar is
lower — an uncertain turn from the owner keeps the conversation
going. While Wren is speaking, a new turn is graded: low waits,
medium finishes the current sentence first, high stops now and
answers, critical stops now and answers in one short sentence.
Wren speaks when it feels like responding, to whoever it wants,
or on its own from a real open loop whose time has come — what it
says always comes from something real (a memory, something
noticed, an open loop), never a timer or a template.

Memory, two ways, like chat (Nov 13): (1) the whole of what
people say in the room is kept as history — one row per turn in
the chat log, under the speaker's name when it is known, or
\"guest\" when it is not; (2) the important bits are pulled out
and saved as memories through the same importance pipeline as
chat turns (learn / importance / store), filed under the
speaker's name. A speaker with no known name is stored without
a name — never a guessed name, never a session label (\"Guest
Voice 1\" dies with the session and means nothing later). TV and
game sound is not room talk: a turn from the TV's direction is
never answered, never logged as history, and never filed as a
memory. What Wren hears itself say through the speakers (an
echo) is skipped the same way.

Names come only from being told: \"it's me\" binds a voice as
the owner for the session, by name from the people book; a guest
saying \"I'm Violet\" files the name and binds that voice to it
for the session; the owner introducing someone files them the
way an introduction in chat does. One honest limit: when the
owner announces a guest (\"talking as Violet\"), the name is
filed but no voice is bound — the binding waits until that
person speaks themself, so the owner's own voice is never filed
under a guest's name. Session-only bindings, no voiceprint
ever — the labels die when the session ends.

Master off stops the loop at the next turn,
the same kill as everywhere else. Best with headphones: with
headphones the microphone hears only the room, and the game or
film comes through the PC loopback; through speakers the reply
can feed back into the microphone, and the echo net catches it.

Listen-to-both (V28): the loopback tap is also a second
listening stream of its own (tools/loopback_listen.py) — the
PC's sound is transcribed with Vosk, scored for music with
CLAP, and (while music plays) sung through the lyrics worker
— so Wren can hear what someone says in a YouTube video and
talk about it. Every line is tagged by source and kind, and
kept in the recent-lines buffer the chat path answers "what
did he just say in the video?" from. The mode is the "watch
and listen to the screen with me" switch: ON means the echo
canceller is OFF for the mic (the loopback hears the PC
directly, so the canceller can never take the video's voice
away) and the loopback listener runs; OFF means the canceller
is ON and the loopback is only a reference. The Master switch
stops the whole mode; voice_session gates listening overall.

Nothing here records audio. The microphones are open only while
the mode is on, the audio is transcribed and discarded at once,
and the loopback reference is never saved. The loopback
listener transcribes the PC's sound the same way — the audio
is discarded at once, and only the words heard are kept, as
text lines from "the screen".
"""

import array
import json
import queue
import re
import sys
import threading
import time
from pathlib import Path

# The button's exact label, and its short description, both in
# one place so the GUI, the guide, and the tests agree.
BUTTON_TEXT = "actual voice listening real time"
HEADPHONES_NOTE = "best with headphones"

SAMPLE_RATE = 16000
# One heard turn is this long of audio per microphone.
TURN_SECONDS = 4.0
# Quiet turns in a row before Wren may speak on its own from a
# due open loop (about 12 seconds of quiet at the turn length).
QUIET_TURNS_BEFORE_NATTER = 3
# A conversation with Wren stays live this long after the last
# exchange (a turn meant for Wren, or a reply Wren spoke). Past
# it, the room is silent context again and the bar to speak
# goes back up.
EXCHANGE_WINDOW_SECONDS = 60.0
# Dead captures in a row before the loop stops itself, naming it.
MAX_CAPTURE_FAILURES = 5
# A turn this short (words) streams its reply in "auto" mode —
# sentences as they arrive, while the brain is still thinking.
# A longer turn is the deep/complex case: the reply is thought
# through whole first. "on" always streams, "off" never does.
STREAM_AUTO_MAX_WORDS = 40
# The echo window: only what Wren said this recently can be
# its own voice feeding back into the microphone. Older speech
# is not echo — it is the owner quoting Wren back, and it must
# be answered, not skipped.
ECHO_WINDOW_SECONDS = 30.0
ECHO_WINDOW_SENTENCES = 8

# "Give me a sec" (V40.10, human-like idea 7): when the brain
# is slow and no sentence has arrived within this long, Wren
# says so once, in plain words, instead of going silent. A
# person says "hold on, let me think." One acknowledgment per
# reply, only when slow — never a filler, never when the first
# sentence is already on its way. The line is a plain system
# acknowledgment (like "no brain is loaded"), not a brain
# reply: it never enters the reply text or the record.
ACK_SECONDS = 15.0
ACK_LINE = "Give me a sec, I'm thinking."

# A turn that is only this — said by the owner — turns the mode
# off by voice. The button on the Chat tab is the other off-ramp.
_STOP_PHRASES = (
    "stop listening", "stop talking", "be quiet",
    "quiet", "stop",
)

# "That's enough" is GENTLE (Bunny, Nov 13 ~23:11): it quiets
# Wren for a while — a snooze, not an off switch. The mode stays
# on; listening and remembering continue; it still answers when
# spoken to. The same words are the chat "that's enough" command
# (tools/proactive_state.py) — the two paths agree.
_GENTLE_PHRASES = (
    "that's enough", "that is enough", "enough",
)

# Words that can never be a told name in a self-introduction:
# "I'm going to the shop" is not an introduction.
_NOT_A_NAME = frozenset((
    "going", "coming", "doing", "getting", "trying", "looking",
    "working", "thinking", "feeling", "wondering", "asking",
    "leaving", "staying", "having", "being", "just", "not", "so",
    "really", "here", "there", "the", "a", "an", "to", "my",
    "your", "his", "her", "their", "our", "very", "too", "all",
    "out", "up", "off", "on", "in", "at", "for", "with", "and",
    "or", "but", "if", "when", "where", "why", "how", "what",
))

_SELF_INTRO_RE = re.compile(
    r"^(?:i'?m|i am|my name is|call me)\s+"
    r"([A-Za-z][A-Za-z'\-\u2019]*(?:\s+[A-Za-z][A-Za-z'\-\u2019]*){0,2})"
    r"\s*[.!?]?$",
    re.I)

# A correction while Wren is speaking — the owner cutting in.
_CORRECTION_STARTERS = (
    "no ", "no,", "no.", "wrong", "that's not", "that is not",
    "that is wrong", "that's wrong", "wait", "hold on", "don't",
    "not that", "not like that",
)


def is_stop_command(text):
    """True when the turn is a stop phrase: "stop listening",
    "be quiet", or a bare "stop". The phrase may sit anywhere
    in the turn now ("please stop listening", "stop listening
    please") — but "stop the music" is not one: it names
    something else to stop, and a bare "stop" must be the
    whole turn (after politeness), never mid-sentence.
    "Be quiet" with a length after it ("be quiet for a
    while", "be quiet for 10 minutes") is NOT a stop: it is
    a snooze, and the proactive handler owns it. A phrase
    with more content after it ("stop listening to me") is
    NOT a stop either: it is about the person, not the mode.
    "That's enough" is NOT one: it is gentle (see
    is_gentle_command), a snooze, not an off switch."""
    from tools import phrase_match as _pm
    t = _pm.normalize(text)
    if not t:
        return False
    # "stop listening" / "stop talking" / "be quiet" anywhere —
    # but only when nothing but politeness follows in the
    # clause ("stop listening please" stops; "stop listening
    # to me" does not; "be quiet for a while" is a snooze).
    for phrase in ("stop listening", "stop talking", "be quiet"):
        hit = _pm.find_phrase(t, (phrase,))
        if hit is not None:
            _p, _s, e = hit
            tail = _pm.tail_after(t, e)
            if tail in ("", "please", "thanks", "thank you",
                        "for me", "now", "right now"):
                return True
    # Bare "stop" / "quiet": the whole turn (after politeness),
    # never "stop the music" or "I told them to stop".
    stripped = _pm.strip_politeness(t)
    return stripped in ("stop", "quiet")


def is_gentle_command(text):
    """True when the turn is a gentle quiet phrase: "that's
    enough", "that is enough", or a bare "enough". The phrase
    may sit anywhere now ("that's enough, stop now"); bare
    "enough" keeps its old end-of-turn behaviour ("I've had
    enough" fires, "we have enough food" does not). Gentle
    means: quiet for a while, mode stays on."""
    from tools import phrase_match as _pm
    return _pm.match_command(
        text, _GENTLE_PHRASES, topic_guard=True,
        single_word="final")


def detect_self_introduction(text):
    """A told name from the speaker themself — \"I'm Violet\",
    \"I am Violet\", \"my name is Violet\", \"call me Violet\" —
    or None. The name comes back title-cased (voice text has no
    capitals). A sentence that only looks like one (\"I'm going
    to the shop\") is not an introduction: any word in the
    not-a-name list refuses it."""
    m = _SELF_INTRO_RE.match((text or "").strip())
    if not m:
        return None
    words = m.group(1).split()
    if not words or len(words) > 3:
        return None
    if any(w.lower() in _NOT_A_NAME for w in words):
        return None
    return " ".join(w[:1].upper() + w[1:] for w in words)


def classify_turn_importance(text, addressee, is_owner=False,
                             speaking=False):
    """How much a heard turn matters for REPLYING — low, medium,
    high, or critical. This is the interruption grade, not the
    memory judge: the memory importance is judged separately by
    the forever store. A turn not meant for Wren is always low.
    A turn meant for Wren is high as a question, medium as a
    statement. An uncertain turn from the owner is medium — the
    conversation may be live. A correction from the owner while
    Wren is speaking is critical. Returns (level, reason)."""
    lowered = " " + (text or "").strip().lower() + " "
    if addressee == "not for Wren":
        return "low", "not meant for Wren"
    if speaking and is_owner and any(
            w in lowered for w in _CORRECTION_STARTERS):
        return "critical", "the owner is correcting Wren mid-sentence"
    if addressee == "for Wren":
        if (text or "").strip().endswith("?"):
            return "high", "a question meant for Wren"
        return "medium", "meant for Wren"
    if is_owner:
        return "medium", "the owner, in a live conversation"
    return "low", "not clearly meant for Wren"


def _stream_for_turn(text, stream_mode):
    """Should this turn's reply stream (sentences as they arrive)
    or arrive whole? Pure: the switch mode + the turn's length.
    "on" always streams, "off" never does, "auto" (the default)
    streams a short turn and full-thinks a long one — a long turn
    is the deep/complex case, whatever it is about."""
    mode = (stream_mode or "auto").strip().lower()
    if mode == "off":
        return False
    if mode == "on":
        return True
    words = len((text or "").split())
    return words <= STREAM_AUTO_MAX_WORDS


def decide(report, text, context):
    """Should Wren speak now? ``report`` is the hearing report,
    ``text`` the transcribed turn, ``context`` is {\"speaking\",
    \"silent\", \"importance\", \"is_owner\", \"addressee\"}.
    Returns {\"speak\", \"interrupt\", \"reply_style\", \"reason\",
    \"stream\"}: interrupt is \"none\", \"wait\" (low — answer after
    Wren finishes), \"after_sentence\" (medium), or \"now\" (high
    and critical); reply_style is \"normal\" or \"short\" (critical
    — one short sentence, Wren is being cut off); stream is True
    when the reply should stream (sentences as they arrive) —
    the stream_replies switch mode, from context
    \"stream_mode\" (\"auto\" / \"on\" / \"off\", default \"auto\"),
    plus the turn's length in auto mode. Silent context
    (a quiet room, no live conversation) raises the bar:
    only a turn clearly meant for Wren, or an urgent one, gets
    an answer. Non-silent context (talking with Wren already)
    lowers it: an uncertain turn from the owner keeps the
    conversation going."""
    addressee = (context or {}).get("addressee") \
        or (report or {}).get("addressee") or "uncertain"
    importance = (context or {}).get("importance") or "low"
    speaking = bool((context or {}).get("speaking"))
    silent = bool((context or {}).get("silent"))
    is_owner = bool((context or {}).get("is_owner"))
    stream_mode = (context or {}).get("stream_mode", "auto")
    if addressee == "not for Wren":
        return {"speak": False, "interrupt": "none",
                "reply_style": "normal", "stream": False,
                "reason": "not meant for Wren"}
    if speaking:
        if importance == "critical":
            return {"speak": True, "interrupt": "now",
                    "reply_style": "short",
                    "stream": _stream_for_turn(text, stream_mode),
                    "reason": "the owner cut in — stop and answer short"}
        if importance == "high":
            return {"speak": True, "interrupt": "now",
                    "reply_style": "normal",
                    "stream": _stream_for_turn(text, stream_mode),
                    "reason": "meant for Wren, while speaking — stop and answer"}
        if importance == "medium":
            return {"speak": True, "interrupt": "after_sentence",
                    "reply_style": "normal",
                    "stream": _stream_for_turn(text, stream_mode),
                    "reason": "meant for Wren — finish this sentence, then answer"}
        return {"speak": False, "interrupt": "wait",
                "reply_style": "normal", "stream": False,
                "reason": "not urgent — wait for Wren to finish speaking"}
    if addressee == "for Wren":
        return {"speak": True, "interrupt": "none",
                "reply_style": "normal",
                "stream": _stream_for_turn(text, stream_mode),
                "reason": "meant for Wren"}
    if silent:
        if importance in ("high", "critical"):
            return {"speak": True, "interrupt": "none",
                    "reply_style": "normal",
                    "stream": _stream_for_turn(text, stream_mode),
                    "reason": "urgent, even though it was not clearly meant for Wren"}
        return {"speak": False, "interrupt": "none",
                "reply_style": "normal", "stream": False,
                "reason": "not clearly meant for Wren, and the room is quiet — staying silent"}
    if is_owner:
        return {"speak": True, "interrupt": "none",
                "reply_style": "normal",
                "stream": _stream_for_turn(text, stream_mode),
                "reason": "the owner, in a live conversation"}
    return {"speak": False, "interrupt": "none",
            "reply_style": "normal", "stream": False,
            "reason": "not clearly meant for Wren"}


def build_reply_prompt(speaker_display, text, addressee, context=None):
    """The prompt the brain answers from for a room turn. Short
    on purpose — the small brain's prompt budget is tight. The
    speaker is named when known, \"the owner\" for the owner, and
    never a session label: an unnamed speaker is \"someone in the
    room whose name isn't known yet\", and the brain is told never
    to guess a name for them. ``context`` may carry loopback_live
    (the PC is playing sound too), headphones, ask_back (a held-back
    re-learn to pass on), and reply_style \"short\"."""
    context = dict(context or {})
    lines = ["Live room talk: %s said \"%s\"." % (speaker_display, text)]
    lines.append("Meant for Wren: %s." % addressee.lower())
    if context.get("loopback_live"):
        lines.append("The PC is playing sound as well (a game, film, "
                     "or music) — the microphone heard both.")
    if context.get("pc_lines"):
        # The recent lines heard from the PC itself, so the
        # owner can ask "what did he just say in the video?"
        # and get an answer from what was actually heard.
        for pc_text in list(context["pc_lines"])[-3:]:
            lines.append("(From the PC: \"%s\".)" % pc_text)
    if context.get("headphones"):
        lines.append("Headphones are on, so the reply will not feed "
                     "back into the microphone.")
    if context.get("ask_back"):
        lines.append("One thing to pass on: %s" % context["ask_back"])
    if speaker_display.startswith("someone in the room"):
        lines.append("You do not know this person's name yet — never "
                     "guess one, and never call them by a made-up label.")
    if context.get("reply_style") == "short":
        lines.append("Answer in one short sentence — you are being "
                     "interrupted.")
    return " ".join(lines)


def detect_headphones(sd_module=None):
    """True when the default output device looks like headphones,
    False when it looks like speakers, None when it cannot be
    told from the name. Best-effort only — a name that says
    neither is unknown, never guessed. ``sd_module`` is test
    injection (an object with query_devices() and
    default.device); production passes None and sounddevice is
    imported here."""
    try:
        if sd_module is None:
            import sounddevice as sd_module
        devices = sd_module.query_devices()
        out_index = sd_module.default.device[1]
        name = ""
        try:
            entry = devices[out_index]
            name = entry.get("name", "") if isinstance(entry, dict) \
                else getattr(entry, "name", "")
        except Exception:
            return None
        low = (name or "").lower()
        if any(w in low for w in ("headphone", "headset", "earphone",
                                  "earbud", "buds", "airpod")):
            return True
        if "speaker" in low:
            return False
        return None
    except Exception:
        return None


def floats_to_pcm16(samples):
    """16 kHz mono float samples (-1.0..1.0) to 16-bit PCM bytes
    for the offline recogniser. Clamped, never raises."""
    pcm = array.array("h")
    try:
        for value in samples or []:
            try:
                f = float(value)
            except Exception:
                continue
            if f > 1.0:
                f = 1.0
            elif f < -1.0:
                f = -1.0
            pcm.append(int(f * 32767))
        if sys.byteorder == "big":
            pcm.byteswap()
        return pcm.tobytes()
    except Exception:
        return b""


def room_history_row(speaker, text, chat_log_path=None):
    """One room turn in the chat history — the same record shape
    as the chat log ({date, speaker, text}), so the whole of what
    was heard in the room is kept like the whole chat history.
    Returns True when the row was written. Never raises; a failed
    write is False and the caller still shows the turn."""
    try:
        from datetime import date as _date
        path = Path(chat_log_path) if chat_log_path else \
            Path(__file__).resolve().parent.parent / "runs" / "chat.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        rec = {"date": _date.today().isoformat(),
               "speaker": speaker, "text": text}
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True
    except OSError:
        return False


def _default_mark_processed(speaker, text):
    """Mark one room turn handled for the end-of-day review, so
    the review never re-reads it: the same mark the CLI talk
    path (main.py) and the GUI chat path (gui/chat.py) make for
    their own turns. Without it a room turn lands in the chat
    log unmarked and the review re-learns it (a duplicate row)
    or re-answers a forget ask-back from it (a forgotten topic
    resurrected). Never raises — a failed mark is said plainly
    and the turn is still heard; the review would then see the
    turn, exactly as it does for a live-path turn whose mark
    failed."""
    try:
        from tools import dayreview as _drmod
        _drmod.mark_processed({"date": _drmod.today(),
                               "speaker": speaker, "text": text})
    except Exception as exc:
        print("I could not mark that room turn handled "
              "(%s) — the end-of-day review may read it again."
              % exc.__class__.__name__)


def room_memory_hook(store, people, profile=None, log=None,
                     save_fn=None):
    """The room-talk memory path, both ways at once.

    Returns (remember_fn, learn_person_fn):
    - remember_fn(text, name_or_None, is_owner) files one heard
      turn through the same importance pipeline as a chat turn
      and returns the learn result. The owner's voice goes
      through learn_turn (speaker=\"owner\", source \"room turn\"),
      introductions included. A named guest goes through
      learn_room_turn, filed under their name. A speaker with no
      known name — or only a session label for one — goes through
      learn_room_turn as a guest turn: the speaker is \"a guest\",
      the row carries the day and the time they said it, and no
      people-book entry is made. Only important turns are stored,
      guest or named; the rest stay in the room history only.
    - learn_person_fn(name, role, note) records a told name in
      the people book (an introduction, a self-introduction) and
      returns the record, or None.
    ``save_fn``, when given, saves the store and the people book
    after a change; without it the default paths are used. Never
    raises out of either function — a failed save or learn is
    reported in the result, and the turn is still heard."""
    from tools import forever_memory as fm

    def _save():
        try:
            if save_fn is not None:
                save_fn()
                return
            fm.save_memories(store)
            fm.save_people(people)
        except Exception:
            pass

    def learn_person(name, role="named other", note=""):
        if fm.is_session_label(name):
            return None
        try:
            record = fm.remember_person(people, name, note=note,
                                        speaker_role=role)
        except Exception:
            return None
        _save()
        return record

    def remember(text, name, is_owner, date=None, heard_at=None):
        day = date or fm.today()
        try:
            if is_owner:
                for _name, _role, _note in fm.detect_introductions(text):
                    learn_person(_name, _role, _note)
                result = fm.learn_turn(
                    store, text, speaker="owner", date=day,
                    source="room turn", log=log, profile=profile,
                    people=people)
            elif name and not fm.is_session_label(name):
                if fm.lookup_person(people, name) is None:
                    learn_person(name, "named other")
                result = fm.learn_room_turn(
                    store, text, person=name, date=day,
                    source="room turn", log=log, people=people)
            else:
                # No known name — or only a session label for one:
                # the turn is still remembered, as a guest turn.
                # The speaker is "a guest" with the day and the
                # time they said it; never the label, never a
                # guessed name, never a people-book entry. The
                # time is stamped here, the moment the turn is
                # heard — the loop calls this at once, so it is
                # the time they said it.
                if not heard_at:
                    heard_at = fm.heard_at_now(day)
                result = fm.learn_room_turn(
                    store, text, person="a guest", date=day,
                    source="room turn", log=log, people=people,
                    heard_at=heard_at)
        except Exception as exc:
            return {"stored": None, "importance": None,
                    "reason": "memory failed (%s)"
                              % exc.__class__.__name__}
        _save()
        return result

    return remember, learn_person


def _default_transcribe(samples):
    """Cleaned float samples to text, offline Vosk. Returns
    (text, reason): \"\" with a reason when recognition cannot
    run, \"\" with reason \"\" for silence."""
    try:
        from tools import voice as voicemod
        return voicemod.transcribe_pcm(floats_to_pcm16(samples))
    except Exception as exc:
        return "", ("recognition failed (%s)" % exc.__class__.__name__)


def _default_reply(prompt):
    """The local brain, or a plain sentence when it cannot
    answer. Brain-only: no learning, no logging — the loop does
    the history and the memory itself, so calling the chat turn
    here would file everything twice."""
    try:
        from tools import voice as voicemod
        return voicemod._brain_reply(prompt)
    except Exception as exc:
        return ("The brain could not answer that "
                "(%s)." % exc.__class__.__name__)


def _default_open_loops():
    """Due follow-ups from live open loops, in order — the real
    things Wren may speak up about on its own. Each carries a
    \"question\" (\"How did ... go?\"). A failure is silence,
    never a made-up loop."""
    try:
        from tools import followups as fumod
        rows = fumod.due_followups()
        out = []
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            question = (row.get("question") or row.get("text") or "").strip()
            if question:
                out.append({"question": question,
                            "id": row.get("id"),
                            "text": row.get("text", "")})
        return out
    except Exception:
        return []


class AlwaysListeningLoop:
    """One always-listening session: hear a turn, decide, reply.

    Everything hardware-shaped is injected, so the loop is fully
    testable with fakes: ``hear_fn`` returns (streams,
    ref_stream, clues); ``transcribe_fn`` turns cleaned samples
    into text; ``reply_fn`` answers a prompt; ``speak_fn``
    speaks text out loud; ``stop_speak_fn`` ends speaking;
    ``remember_fn`` / ``history_fn`` / ``learn_person_fn`` are
    the memory path (see room_memory_hook); ``mark_processed_fn``
    marks each handled turn for the end-of-day review (see
    _default_mark_processed) — tests pass a fake, production
    marks the real processed-turns file. ``owner_rec`` is the
    OwnerRecognition coordinator for \"it's me\" / \"talking as\"
    parsing; ``open_loops_fn`` lists due follow-ups for the
    on-its-own speaking. ``on_status`` carries the listening
    sign and plain status lines; ``on_display`` shows a turn on
    screen. ``voice_doors_fn`` runs a voice turn through the
    same doors as typed chat (tools/voice_doors) — tests pass a
    fake so a voice turn never touches the live doors.
    Production passes the hearing session, the live
    capture, and the real speaker; tests pass fakes.

    The loop re-checks the gates every turn: Master off
    stops it, naming the reason. ``run`` returns a
    summary dict with stopped_reason and counts."""

    def __init__(self, session, hear_fn, transcribe_fn=None,
                 reply_fn=None, speak_fn=None, stop_speak_fn=None,
                 remember_fn=None, history_fn=None,
                 mark_processed_fn=None,
                 learn_person_fn=None, owner_rec=None, owner_names=(),
                 owner_names_fn=None, open_loops_fn=None, on_status=None,
                 on_display=None,
                 headphones=None, switches_path=None,
                 trust_base=None, loopback_listener=None,
                 voice_doors_fn=None, name_flow=None,
                 mouth_fn=None, reply_stream_fn=None,
                 on_reply_complete=None,
                 turn_seconds=TURN_SECONDS, max_turns=None):
        self.session = session
        self._hear_fn = hear_fn
        self._transcribe_fn = transcribe_fn or _default_transcribe
        self._reply_fn = reply_fn or _default_reply
        self._speak_fn = speak_fn
        self._stop_speak_fn = stop_speak_fn
        self._remember_fn = remember_fn
        self._history_fn = history_fn or room_history_row
        self._mark_processed_fn = (mark_processed_fn
                                   or _default_mark_processed)
        self._learn_person_fn = learn_person_fn
        self._owner_rec = owner_rec
        self._owner_names = [n for n in (owner_names or []) if n]
        # owner_names_fn, when given, supplies the owner's told
        # names fresh each turn (from the people book) — a name
        # learned mid-session then counts at once, so "talking
        # as <owner name>" is never misread as a guest.
        self._owner_names_fn = owner_names_fn
        self._open_loops_fn = open_loops_fn or _default_open_loops
        self._on_status = on_status
        self._on_display = on_display
        self._headphones = headphones
        self._switches_path = switches_path
        # Trust (Nov 15): the tree the trusted-people list
        # lives in. None means the live tree — the room runs
        # there in production. Tests pass a tmp tree so a
        # proposal never touches the live list.
        self._trust_base = trust_base
        # The second listening stream (V28, listen-to-both): the
        # loopback listener hears the PC's own sound alongside
        # the mic. None means the default is built lazily, on
        # the first turn the watch-and-listen mode is on — tests
        # pass a fake, or None to skip it.
        self._loopback = loopback_listener
        # The voice doors (V28, item 6): the handler that runs
        # a voice turn through the same doors as typed chat.
        # None means the real handler (tools/voice_doors) — tests
        # pass a fake so a voice turn never touches the live
        # doors.
        self._voice_doors_fn = voice_doors_fn
        # The name-binding flow (Nov 28, V40.2 — voice binding,
        # §11): the room's BindingChatFlow, when the room is
        # watching. None means no room is watching — a voice
        # turn never binds a face it cannot see. Tests pass a
        # flow built on a scripted tracker.
        self._name_flow = name_flow
        # Mouth-motion attribution (Nov 28, V40.2 — voice
        # binding, §11.12): an optional callable returning the
        # Face labels whose mouth is moving right now, from
        # the room pipeline. None means no camera feed is
        # running — attribution falls back to the voice
        # binding ("I'm Violet") or a guest turn.
        self._mouth_fn = mouth_fn
        self._turn_seconds = turn_seconds
        self._max_turns = max_turns
        self._stop = threading.Event()
        self._speaking = False
        self._speak_thread = None
        self._last_spoken = ""
        # The echo window (V40.10): the sentences Wren spoke
        # recently, each with the time it was spoken. The echo
        # check compares what was heard against THESE — one
        # sentence at a time — not the whole reply: a long
        # reply's early sentences are not echo once Wren has
        # moved on, and the owner quoting Wren back minutes
        # later is a turn to answer, never an echo to skip.
        self._spoken_window = []
        # reply_stream_fn, when given, streams a reply:
        # reply_stream_fn(prompt, on_sentence, job_id) calls
        # on_sentence(sentence, job_id) per complete sentence
        # and returns the merged-text result dict. None means
        # the loop streams nothing — the think worker calls
        # _reply_fn and speaks the whole reply. on_reply_complete,
        # when given, is called once per finished reply with the
        # result dict (the record hook: one ledger entry per
        # reply, exactly once).
        self._reply_stream_fn = reply_stream_fn
        self._on_reply_complete = on_reply_complete
        # Three threads (V40.10 — the deaf-while-thinking fix):
        # the hear thread (run()) keeps hearing while the brain
        # thinks; the think worker runs the brain call; the speak
        # worker speaks from a queue. The think queue holds
        # reply jobs, the speak queue holds brain replies, and
        # the control queue holds barge-in control replies
        # (binding confirmations, door replies) that must land
        # now. A job id names one reply: a newer job cancels the
        # old one's remaining sentences, so a cancelled job's
        # words never reach the speaker.
        self._think_queue = queue.Queue()
        self._speak_queue = queue.Queue()
        self._speak_control = queue.Queue()
        self._think_thread = None
        self._speak_worker_thread = None
        self._workers_stop = threading.Event()
        self._job_counter = 0
        # Job currency (V40.10): a job is cancelled ONLY by an
        # explicit interruption — never by a newer job arriving.
        # Two turns heard in quick succession are both answered,
        # in order; only a "now"/"after_sentence" turn cancels
        # the reply in progress. _cancelled_jobs holds the ids
        # of cancelled jobs; _think_job_id / _speak_job_id are
        # the jobs the workers are on right now.
        self._cancelled_jobs = set()
        self._think_job_id = None
        self._speak_job_id = None
        self._think_busy = False
        self._last_exchange = None  # monotonic time of the last
        # exchange with Wren (a turn meant for Wren, or a reply
        # Wren spoke) — past the exchange window the room is
        # silent context again.
        self._label_names = {}  # session label -> told name
        self._nattered = set()  # follow-up ids already spoken
        self._quiet_turns = 0

    def _is_silent(self):
        """Silent context: no exchange with Wren yet this
        session, or none within the exchange window."""
        if self._last_exchange is None:
            return True
        try:
            return (time.monotonic() - self._last_exchange
                    > EXCHANGE_WINDOW_SECONDS)
        except Exception:
            return True

    def stop(self):
        """Ask the loop to stop after this turn. The button calls
        this, then the loop closes the session itself."""
        self._stop.set()
        self._stop_speaking()

    def _stop_speaking(self):
        self._speaking = False
        if self._stop_speak_fn is not None:
            try:
                self._stop_speak_fn()
            except Exception:
                pass

    def _status(self, text):
        if self._on_status is not None:
            try:
                self._on_status(text)
            except Exception:
                pass

    def _display(self, who, text):
        if self._on_display is not None:
            try:
                self._on_display(who, text)
            except Exception:
                pass

    def _feed_stream(self, text):
        """One heard person turn to the senses stream, so the
        thinker hears the room the same way it sees the camera
        and the screen. TV and echo-skipped turns never reach
        here, and Wren's own replies never feed it — only what
        a person said. A failed write never breaks the turn."""
        try:
            from tools import senses_stream as streammod
            streammod.record("audio", text, kind="person_turn")
        except Exception:
            pass

    def _log_turn(self, speaker, text):
        """One turn in the room history, marked handled at the
        same time: the history (way 1) keeps the whole of what
        was heard, and the mark keeps the end-of-day review from
        re-learning the turn or re-answering a forget ask-back
        from it. Every turn the loop handles goes through here —
        person turns, binding confirmations, stop confirmations,
        Wren's own replies, and on-its-own questions. Either
        half failing never breaks the turn: the turn is still
        heard, and a failed mark only means the review may read
        that turn again (said plainly by the mark function)."""
        try:
            self._history_fn(speaker, text)
        except Exception:
            pass
        try:
            self._mark_processed_fn(speaker, text)
        except Exception:
            pass

    def _speak(self, text):
        """Speak a brain reply: enqueue it on the speak queue.
        All speech is serialised through the one speak worker —
        a second _speak can never talk over the first. The loop
        keeps hearing while Wren talks, so an interruption can
        cut in. The echo window records the reply's sentences
        as they are spoken, one at a time (see _note_spoken)."""
        if self._speak_fn is None or not (text or "").strip():
            return
        self._ensure_workers()
        self._last_spoken = text
        self._last_exchange = time.monotonic()
        self._speak_queue.put((text, None, None))

    def _speak_and_wait(self, text, timeout=30.0):
        """Speak a control reply (binding confirmation, door
        reply, proactive command), then wait for it to finish,
        so the words land before the loop moves on. Control
        replies ride the barge-in queue: they jump ahead of a
        brain reply still speaking, and the current speech is
        stopped first, so the confirmation is heard now, not
        after a long answer."""
        if self._speak_fn is None or not (text or "").strip():
            return
        self._ensure_workers()
        self._last_spoken = text
        self._last_exchange = time.monotonic()
        done = threading.Event()
        self._speak_control.put((text, None, done))
        self._stop_speaking()
        done.wait(timeout=timeout)

    # -- three threads (V40.10) ------------------------------------

    def _ensure_workers(self):
        """Start the think worker and the speak worker, once.
        They are daemon threads: they die with the process, and
        run() stops them cleanly in its finally block. Safe to
        call from any thread, any number of times — a direct
        _handle_turn call starts them too, so the reply still
        lands without run()."""
        if self._workers_stop.is_set():
            self._workers_stop.clear()
        if self._think_thread is None or not self._think_thread.is_alive():
            self._think_thread = threading.Thread(
                target=self._think_worker, daemon=True)
            self._think_thread.start()
        if self._speak_worker_thread is None \
                or not self._speak_worker_thread.is_alive():
            self._speak_worker_thread = threading.Thread(
                target=self._speak_worker, daemon=True)
            self._speak_worker_thread.start()
            # _speak_thread is the speak worker, for the tests'
            # _wait_spoken (it joins it): the worker is
            # long-lived, so the join times out and the wait
            # below is the real one.
            self._speak_thread = self._speak_worker_thread

    def _stop_workers(self):
        """Ask the workers to finish what they are doing and
        stop. The speak worker finishes the item it is on; the
        think worker finishes the job it is on. Never blocks
        long — the threads are daemons."""
        self._workers_stop.set()

    def _new_job_id(self):
        """A fresh job id for one reply. A newer job never
        cancels an older one — only an explicit interruption
        does (see _cancel_current_job)."""
        self._job_counter += 1
        return "job-%d" % self._job_counter

    def _job_is_current(self, job_id):
        """True when this job is still live. A job with no id
        (a control reply) is always current; a job is stale
        only when it was explicitly cancelled."""
        if job_id is None:
            return True
        return job_id not in self._cancelled_jobs

    def _cancel_current_job(self, stop_speech=True):
        """Cancel the reply in progress: the job the think
        worker is on and the job the speak worker is on both
        go on the cancelled list — their remaining sentences
        are dropped, never spoken. stop_speech True also stops
        the current speech at once. Queued jobs behind them
        are NOT cancelled: they are turns the owner asked, and
        they are answered in order."""
        if self._think_job_id is not None:
            self._cancelled_jobs.add(self._think_job_id)
        if self._speak_job_id is not None:
            self._cancelled_jobs.add(self._speak_job_id)
        if stop_speech:
            self._stop_speaking()

    def _note_spoken(self, sentence):
        """One sentence Wren said (or is about to say): into
        the echo window, with the time. The window holds the
        last few sentences for the last few seconds — only
        those can be Wren's own voice feeding back into the
        microphone. Called when a sentence is queued for
        speech AND when it is spoken, so the window is right
        whether the next turn is heard at once or minutes
        later; a repeat of the last sentence only refreshes
        its time, never pushes older sentences out."""
        try:
            now = time.monotonic()
            if not (sentence or "").strip():
                return
            if self._spoken_window \
                    and self._spoken_window[-1][0] == sentence:
                self._spoken_window[-1] = (sentence, now)
                return
            self._spoken_window.append((sentence, now))
            self._spoken_window = [
                (s, t) for (s, t) in self._spoken_window
                if now - t <= ECHO_WINDOW_SECONDS
            ][-ECHO_WINDOW_SENTENCES:]
            self._last_spoken = sentence
            self._last_exchange = now
        except Exception:
            pass

    def _echo_in_window(self, heard_text):
        """True when what was heard is Wren's own voice feeding
        back: it matches a sentence in the echo window (the
        per-sentence echo check — the whole reply is never the
        unit). Never raises."""
        try:
            from tools import voice as voicemod
            for sentence, _when in list(self._spoken_window):
                if voicemod.echo_detected(sentence, heard_text):
                    return True
            # Fall back to the whole last reply only when the
            # window is empty (nothing spoken yet this session
            # is impossible — the window is filled on speak —
            # but a direct _last_spoken set by an older caller
            # still counts).
            if not self._spoken_window and self._last_spoken:
                return voicemod.echo_detected(
                    self._last_spoken, heard_text)
            return False
        except Exception:
            return False

    def _speak_worker(self):
        """The speak thread: one item at a time, in order.
        Control (barge-in) items are always taken first. An
        item whose job is stale is dropped, never spoken. The
        item's done event, when given, is set when the speech
        finishes (or is dropped) — that is what _speak_and_wait
        waits on. Never raises."""
        while not self._workers_stop.is_set():
            item = None
            try:
                item = self._speak_control.get_nowait()
            except queue.Empty:
                pass
            if item is None:
                try:
                    item = self._speak_queue.get(timeout=0.25)
                except queue.Empty:
                    continue
                except Exception:
                    continue
            try:
                text, job_id, done = item
            except Exception:
                continue
            if not self._job_is_current(job_id):
                if done is not None:
                    try:
                        done.set()
                    except Exception:
                        pass
                continue
            if not (text or "").strip():
                if done is not None:
                    try:
                        done.set()
                    except Exception:
                        pass
                continue
            self._speaking = True
            self._speak_job_id = job_id
            try:
                if self._speak_fn is not None:
                    try:
                        self._speak_fn(text)
                    except Exception:
                        pass
                # The echo window is per sentence: a whole
                # reply is split here, so a long reply's early
                # sentences leave the window while Wren is
                # still speaking the later ones.
                try:
                    from tools import voice as voicemod
                    for sentence in voicemod.split_sentences(text):
                        self._note_spoken(sentence)
                except Exception:
                    self._note_spoken(text)
            finally:
                self._speaking = False
                self._speak_job_id = None
                if done is not None:
                    try:
                        done.set()
                    except Exception:
                        pass

    def _think_worker(self):
        """The think thread: one reply job at a time. The brain
        call runs here — never on the hear thread — so the loop
        keeps hearing while Wren thinks (the deaf-while-thinking
        fix). A job whose id is stale when it is taken is
        skipped. A streamed job (decision stream + a
        reply_stream_fn) hands sentences to the speak queue as
        they arrive; a plain job calls _reply_fn and speaks the
        whole reply. When the reply is done, the record hook
        fires exactly once (on_reply_complete) and the turn is
        counted. Never raises."""
        while not self._workers_stop.is_set():
            try:
                job = self._think_queue.get(timeout=0.25)
            except queue.Empty:
                continue
            except Exception:
                continue
            try:
                self._run_think_job(job)
            except Exception:
                pass

    def _run_think_job(self, job):
        """One reply job, on the think worker. ``job`` carries
        the prompt, the decision, the display name, the speaker,
        the summary, and the job id. Returns nothing — the
        reply is logged, displayed, spoken, counted, and
        recorded here."""
        job_id = job.get("job_id")
        if not self._job_is_current(job_id):
            return
        prompt = job.get("prompt") or ""
        decision = job.get("decision") or {}
        summary = job.get("summary") or {}
        self._think_busy = True
        self._think_job_id = job_id
        try:
            reply = ""
            result = None
            if decision.get("stream") and self._reply_stream_fn is not None:
                # Streaming: sentences reach the speak queue as
                # they arrive, while the brain is still thinking.
                # "Give me a sec" (V40.10, human-like idea 7):
                # when the brain is slow and no sentence has
                # arrived within ACK_SECONDS, Wren says so
                # once, in plain words — a person says "hold
                # on, let me think" instead of going silent.
                # One acknowledgment per reply, only when slow;
                # never a filler, never when the first sentence
                # is already on its way. The acknowledgment is
                # a plain system line (like "no brain is
                # loaded"), not a brain reply — it never enters
                # the reply text or the record, and it goes in
                # the echo window so Wren does not hear itself
                # and treat it as the owner speaking.
                sentences = []
                _first = {"at": None, "acked": False}
                _started = time.time()

                def _on_sentence(sentence, sent_job):
                    if not self._job_is_current(sent_job):
                        return
                    if not (sentence or "").strip():
                        return
                    if _first["at"] is None:
                        _first["at"] = time.time()
                    sentences.append(sentence)
                    # Into the echo window now (queued for
                    # speech), not only when spoken — a turn
                    # heard at once still matches.
                    self._note_spoken(sentence)
                    self._speak_queue.put(
                        (sentence, sent_job, None))

                def _run_stream():
                    try:
                        _first["result"] = self._reply_stream_fn(
                            prompt, _on_sentence, job_id)
                    except Exception as exc:
                        _first["result"] = {
                            "ok": False,
                            "error": ("The brain could not answer "
                                      "that (%s)."
                                      % exc.__class__.__name__)}
                _thread = threading.Thread(
                    target=_run_stream, daemon=True)
                _thread.start()
                while _thread.is_alive():
                    _thread.join(timeout=0.5)
                    if _first["at"] is None \
                            and not _first["acked"] \
                            and time.time() - _started >= \
                            ACK_SECONDS \
                            and self._job_is_current(job_id):
                        _first["acked"] = True
                        self._note_spoken(ACK_LINE)
                        self._speak_queue.put(
                            (ACK_LINE, job_id, None))
                _thread.join(timeout=1.0)
                result = _first.get("result")
                if isinstance(result, dict) and result.get("ok"):
                    reply = result.get("text") or " ".join(sentences)
                elif isinstance(result, dict):
                    reply = ""
                else:
                    reply = ""
                if not reply and sentences:
                    reply = " ".join(sentences)
            else:
                # Whole reply: the brain thinks it through,
                # then the reply is spoken in one piece. The
                # same "give me a sec" acknowledgment applies
                # when the whole reply is slow.
                _started = time.time()
                _done = {"reply": None, "acked": False}

                def _run_whole():
                    try:
                        _done["reply"] = self._reply_fn(prompt)
                    except Exception as exc:
                        _done["reply"] = (
                            "The brain could not answer that "
                            "(%s)." % exc.__class__.__name__)

                _thread = threading.Thread(
                    target=_run_whole, daemon=True)
                _thread.start()
                while _thread.is_alive():
                    _thread.join(timeout=0.5)
                    if not _done["acked"] \
                            and time.time() - _started >= \
                            ACK_SECONDS \
                            and self._job_is_current(job_id):
                        _done["acked"] = True
                        self._note_spoken(ACK_LINE)
                        self._speak_queue.put(
                            (ACK_LINE, job_id, None))
                _thread.join(timeout=1.0)
                reply = (_done.get("reply") or "").strip()
                result = {"ok": bool(reply), "text": reply,
                          "streamed": False}
            if not self._job_is_current(job_id):
                return
            reply = (reply or "").strip()
            if not reply:
                return
            summary["turns_answered"] = \
                summary.get("turns_answered", 0) + 1
            self._log_turn("helper", reply)
            self._display("Wren", reply)
            if decision.get("stream") and self._reply_stream_fn is not None:
                # Streamed sentences are already on the speak
                # queue (and in the echo window); the merged
                # text is the record, not a second speaking.
                pass
            else:
                # Into the echo window now (queued for speech),
                # sentence by sentence, so a turn heard at once
                # still matches — the old _speak set _last_spoken
                # at enqueue time too.
                try:
                    from tools import voice as voicemod
                    for sentence in voicemod.split_sentences(reply):
                        self._note_spoken(sentence)
                except Exception:
                    self._note_spoken(reply)
                self._speak_queue.put((reply, job_id, None))
            # The record hook, exactly once per reply: what was
            # said, how, and whether it was interrupted.
            if self._on_reply_complete is not None:
                try:
                    self._on_reply_complete({
                        "text": reply,
                        "job_id": job_id,
                        "streamed": bool(
                            decision.get("stream")
                            and self._reply_stream_fn is not None),
                        "interrupted": not self._job_is_current(job_id),
                        "result": result,
                    })
                except Exception:
                    pass
        finally:
            self._think_busy = False
            self._think_job_id = None

    def _wait_idle(self, timeout=2.0):
        """Wait until the think queue is empty, no think job is
        running, the speak queues are empty, and nothing is
        being spoken — the loop is idle. Returns True when idle
        within the timeout, False otherwise. For the tests'
        _wait_spoken: the reply lands only after the think
        worker and the speak worker have both run."""
        deadline = time.monotonic() + max(0.0, timeout)
        while time.monotonic() < deadline:
            if (self._think_queue.empty()
                    and not self._think_busy
                    and self._speak_queue.empty()
                    and self._speak_control.empty()
                    and not self._speaking):
                return True
            time.sleep(0.05)
        return (self._think_queue.empty()
                and not self._think_busy
                and self._speak_queue.empty()
                and self._speak_control.empty()
                and not self._speaking)

    def name_for_label(self, label):
        """The told name bound to a session voice label this
        session, or None. The label itself is never a name."""
        return self._label_names.get(label)

    def _main_stream_index(self, report):
        """Which microphone heard the most speech this turn."""
        best = None
        for entry in (report or {}).get("per_mic", []) or []:
            seconds = entry.get("speech_seconds") or 0
            if best is None or seconds > best[0]:
                best = (seconds, entry.get("mic_index", 0))
        return best[1] if best is not None else 0

    def _cleaned(self, stream, ref_stream, cancel=True):
        """The microphone with the PC sound cancelled out of it,
        gated to the speech parts — the same cleaning the hearing
        session does, so the transcription hears what the
        session heard. ``cancel`` False (watch-and-listen mode)
        skips the canceller: the mic passes through with only
        the quiet-frame gate, because the loopback listener is
        hearing the PC directly and the canceller must never
        take the video's voice away."""
        try:
            from tools import tv_voice as tvmod
            from tools import robot_hearing as rhmod
            cleaned = stream
            if ref_stream and cancel:
                cleaned, _ = tvmod.cancel_tv(stream, ref_stream)
            elif ref_stream:
                cleaned = [float(x) for x in stream]
            gated, _ = rhmod.gate_quiet_frames(cleaned)
            return gated
        except Exception:
            return list(stream or [])

    def _maybe_natter(self, summary):
        """Speak on Wren's own from a real due open loop, when
        the room has been quiet. Only ever from a loop the store
        actually holds — never a timer, never a template. One
        follow-up is spoken once per session. A snooze ("that's
        enough", "stay quiet for a while") holds it: quiet
        means quiet."""
        if self._speaking or self._quiet_turns < QUIET_TURNS_BEFORE_NATTER:
            return
        try:
            from tools import proactive_state as pstate
            if pstate.is_quiet():
                return
        except Exception:
            pass
        try:
            loops = self._open_loops_fn() or []
        except Exception:
            return
        for loop in loops:
            key = loop.get("id") or loop.get("question")
            if key in self._nattered:
                continue
            question = (loop.get("question") or "").strip()
            if not question:
                continue
            self._nattered.add(key)
            self._quiet_turns = 0
            summary["natters"] += 1
            self._log_turn("helper", question)
            self._display("Wren", question)
            self._speak(question)
            return

    def _handle_turn(self, report, streams, ref_stream, summary,
                     watch_mode=False):
        """One heard turn: transcribe, resolve who spoke, keep
        the history, file the memory, decide, reply. ``watch_mode``
        is the "watch and listen to the screen with me" switch:
        on, the echo canceller is off for the mic (the loopback
        listener hears the PC directly) and the recent PC lines
        ride in the reply prompt. Returns
        \"stop\" when the owner told the mode to stop by voice."""
        main = self._main_stream_index(report)
        stream = streams[main] if main < len(streams) else []
        cleaned = self._cleaned(stream, ref_stream,
                                cancel=not watch_mode)
        text, _reason = self._transcribe_fn(cleaned)
        text = (text or "").strip()
        if not text:
            self._quiet_turns += 1
            self._maybe_natter(summary)
            return None
        self._quiet_turns = 0
        # The echo net: Wren hearing its own reply back through
        # the speakers is not a person speaking. Skipped — never
        # answered, never logged as a person turn, never filed.
        # The check is per sentence against the echo window
        # (what Wren said recently), never the whole reply.
        if self._echo_in_window(text):
            summary["echoes_skipped"] += 1
            return None
        # TV sound is not room talk: never answered, never
        # logged, never filed.
        if (report or {}).get("direction") == "tv":
            summary["tv_skipped"] += 1
            return None
        summary["turns_heard"] += 1
        label = (report or {}).get("label") or "uncertain"
        is_owner = bool((report or {}).get("is_owner"))
        addressee = (report or {}).get("addressee") or "uncertain"
        if addressee == "for Wren":
            # Someone is talking to Wren: the conversation is
            # live, even if Wren stays silent this turn.
            self._last_exchange = time.monotonic()
        # Who is talking: the talker check first ("it's me" binds
        # the voice as the owner; "talking as <name>" names the
        # talker), then the session label binding from earlier
        # in this session. The talker state is global — who is
        # talking right now — so a name only binds to a VOICE
        # label on the turn that names them, never from the
        # standing talker state: a new voice that speaks later
        # is unknown until it says who it is.
        talker_reply = ""
        if self._owner_rec is not None:
            try:
                owner_names = self._owner_names
                if callable(self._owner_names_fn):
                    try:
                        fresh = self._owner_names_fn() or []
                        owner_names = [n for n in fresh if n]
                    except Exception:
                        pass
                heard = self._owner_rec.hear(
                    text, label, source="always_listening",
                    owner_names=owner_names)
                if heard.get("speaker") == "owner":
                    is_owner = True
                talker_reply = heard.get("reply") or ""
                if talker_reply:
                    try:
                        role, tname = self._owner_rec.talker_name()
                    except Exception:
                        role, tname = "guest", None
                    if role == "named other" and tname:
                        # The named person is filed, whoever
                        # announced them.
                        if self._learn_person_fn is not None:
                            try:
                                self._learn_person_fn(tname, "named other")
                            except Exception:
                                pass
                        # Trust (Nov 15): a named person Wren
                        # doesn't know yet gets the ask — never
                        # auto-trusted. The question rides on
                        # the spoken talker-change reply, so the
                        # owner hears it while the new person
                        # is right there.
                        try:
                            from tools import trust as _trustmod
                            _q = _trustmod.maybe_propose(
                                tname, base=self._trust_base)
                            if _q:
                                talker_reply = (talker_reply + " "
                                               + _q)
                        except Exception:
                            pass
                        # The voice binding only when this voice
                        # is not already the owner's: an owner
                        # announcing a guest must not bind their
                        # own voice to the guest's name.
                        if (not is_owner and label != "uncertain"
                                and label not in self._label_names):
                            self._label_names[label] = tname
            except Exception:
                pass
        if is_owner:
            # A stale name binding on this voice dies: the voice
            # is the owner's, whatever an earlier turn named it.
            self._label_names.pop(label, None)
            if self.session is not None:
                try:
                    self.session.mark_owner(label)
                except Exception:
                    pass
        # A guest saying their own name files the person and
        # binds this voice to the name for the session. The name
        # itself is the fact — no memory row for "I'm Violet".
        # The owner saying their own name is the owner identity
        # path, handled by learn_turn below, not here.
        name = self._label_names.get(label)
        if not is_owner:
            introduced = detect_self_introduction(text)
            if introduced and introduced not in self._owner_names:
                name = introduced
                self._label_names[label] = introduced
                if self._learn_person_fn is not None:
                    try:
                        self._learn_person_fn(introduced, "named other")
                    except Exception:
                        pass
                # Trust (Nov 15): a guest introducing
                # themselves is recorded as a pending proposal
                # — silently, because this turn gets no spoken
                # reply. The owner sees it on "who do you
                # trust" and on the Review tab, and answers it
                # there. Never auto-trusted, never asked aloud
                # here: a self-introduction is the guest's own
                # claim about who they are.
                try:
                    from tools import trust as _trustmod
                    _trustmod.propose_trusted(
                        introduced, base=self._trust_base)
                except Exception:
                    pass
                speaker = introduced
                self._log_turn(speaker, text)
                self._display(speaker, text)
                summary["turns_logged"] += 1
                self._feed_stream(text)
                return None
        # Mouth-motion attribution (Nov 28, V40.2 — voice
        # binding, §11.12): when the voice is still unknown
        # (not the owner, no voice-label name), the camera
        # feed can say which face is speaking right now. If
        # exactly one visible face's mouth is moving, and
        # that face has a bound name, the turn is filed under
        # that name — so Violet speaking while Person 2's
        # mouth moves needs no "I'm Violet". Zero or two or
        # more moving mouths never guess: the turn stays a
        # guest turn. This attributes THIS turn only — it
        # never binds the voice label, so one wrong
        # attribution cannot misname the rest of the session.
        if not is_owner and not name \
                and self._mouth_fn is not None \
                and self._name_flow is not None:
            try:
                moving = self._mouth_fn() or []
            except Exception:
                moving = []
            if len(moving) == 1:
                try:
                    name = self._name_flow.name_for(moving[0])
                except Exception:
                    name = None
        # The room history (way 1): every person turn is kept,
        # under the name when known, "guest" when not — never a
        # session label.
        if is_owner:
            speaker = "owner"
        elif name:
            speaker = name
        else:
            speaker = "guest"
        self._log_turn(speaker, text)
        self._display(speaker, text)
        summary["turns_logged"] += 1
        self._feed_stream(text)
        if is_owner:
            # The owner speaking is activity — the response
            # window and the real-pause rule read it.
            try:
                from tools import proactive_state as pstate
                pstate.note_owner_activity()
            except Exception:
                pass
        if talker_reply:
            # A binding turn ("it's me", "talking as Violet") is
            # a control phrase, not content: the confirmation is
            # the whole answer, and the turn itself is never
            # filed as a fact and never answered twice — the chat
            # path returns before learning on a binding turn too.
            self._log_turn("helper", talker_reply)
            self._display("Wren", talker_reply)
            self._speak_and_wait(talker_reply)
            return None
        if self._name_flow is not None:
            # The voice name-binding flow (Nov 28, V40.2 —
            # voice binding, §11): the owner answering the
            # room's "Who is that?" out loud. The relation
            # ("she's my girlfriend") is pulled off the turn
            # first, so "That's Violet, she's my girlfriend"
            # reaches the flow as "That's Violet" with the
            # relation riding as the note. A handled turn is
            # answered here and returns, the same shape as a
            # talker reply — never filed as a fact, never
            # answered twice. A "yes" also files the name in
            # the people record, the way the typed path does.
            # Only a fresh confirmation files: the question
            # turn itself ("That is Person 2, Violet") leaves
            # last_bound alone, so a stale binding is never
            # re-filed.
            try:
                _before = self._name_flow.last_bound
            except Exception:
                _before = None
            try:
                from tools import forever_memory as fm
                _flow_text, _rel_note = fm.strip_pronoun_relation(text)
                _handled, _name_reply = self._name_flow.handle(
                    _flow_text, note=_rel_note)
            except Exception:
                _handled, _name_reply = False, ""
            if _handled:
                try:
                    _bound = self._name_flow.last_bound
                except Exception:
                    _bound = None
                if _bound is not None and _bound is not _before:
                    _blabel, _bname, _bnote = _bound
                    if self._learn_person_fn is not None:
                        try:
                            self._learn_person_fn(
                                _bname, "named other", "met in the room")
                            if _bnote:
                                self._learn_person_fn(
                                    _bname, "named other", _bnote)
                        except Exception:
                            pass
                    try:
                        self._name_flow.last_bound = None
                    except Exception:
                        pass
                self._log_turn("helper", _name_reply)
                self._display("Wren", _name_reply)
                self._speak_and_wait(_name_reply)
                return None
        # The memory (way 2): the same importance pipeline as a
        # chat turn, filed under the speaker's name when known.
        ask_back = ""
        if self._remember_fn is not None:
            try:
                result = self._remember_fn(text, name, is_owner)
                if result.get("stored") is not None:
                    summary["facts_stored"] += 1
                ask_back = result.get("ask_back") or ""
            except Exception:
                pass
        # The owner turning it off by voice.
        if is_owner and is_stop_command(text):
            self._log_turn(
                "helper",
                "Listening off — the microphones are closed.")
            self._display(
                "Wren", "Listening off — the microphones are closed.")
            return "stop"
        # Proactive commands by voice, before the decide:
        # "talk more", "stay quiet for a while", "that's
        # enough". These change how chatty Wren is, not
        # whether it listens — the mode stays on, and a gentle
        # "that's enough" is a snooze, never an off switch.
        # The reply is the command handler's own plain words.
        if is_owner:
            try:
                from tools import proactive_state as pstate
                handled, reply = pstate.handle_proactive_command(text)
            except Exception:
                handled, reply = False, None
            if handled and reply:
                self._log_turn("helper", reply)
                self._display("Wren", reply)
                self._speak_and_wait(reply)
                return None
        # Voice doors (V28, item 6): a voice turn runs the same
        # do-the-thing doors as typed chat — reminders, switch
        # flips, teach-me, workbench, grounding, and the rest —
        # with the same owner/guest gating (the speaker is the
        # one resolved above: "owner", a told name, or "guest").
        # A door's reply is spoken instead of the brain's,
        # exactly as a proactive command is. Ordinary chat falls
        # through to the brain. The stop command above still
        # owns "stop listening": the doors never swallow it.
        try:
            from tools import voice_doors as vdoors
            fn = self._voice_doors_fn or vdoors.handle_voice_turn
            door_reply = fn(text, speaker=speaker,
                            base=self._trust_base,
                            switches_path=self._switches_path)
        except Exception:
            door_reply = None
        if door_reply:
            self._log_turn("helper", door_reply)
            self._display("Wren", door_reply)
            self._speak_and_wait(door_reply)
            return None
        # Decide, then reply. The reply itself runs on the think
        # worker, never here — the hear thread keeps hearing
        # while the brain thinks (the deaf-while-thinking fix).
        # This turn only decides and enqueues the job.
        importance, _why = classify_turn_importance(
            text, addressee, is_owner=is_owner,
            speaking=self._speaking)
        try:
            stream_mode = self._read_switches().get(
                "stream_replies", "auto")
        except Exception:
            stream_mode = "auto"
        decision = decide(report, text, {
            "speaking": self._speaking,
            "silent": self._is_silent(),
            "importance": importance,
            "is_owner": is_owner,
            "addressee": addressee,
            "stream_mode": stream_mode,
        })
        if not decision.get("speak"):
            return None
        if decision.get("interrupt") in ("now", "after_sentence"):
            # Stop the current speech and cancel the reply in
            # progress; the new job takes over. The speaker
            # stops between sentences (the engine decides the
            # granularity — Piper between PCM blocks, SAPI at
            # once, pyttsx3 between sentences); the grade's
            # real difference is the reply style (short for
            # "now", normal for "after_sentence").
            self._cancel_current_job(stop_speech=True)
        display_name = ("the owner" if is_owner else
                        name if name else
                        "someone in the room whose name isn't known yet")
        prompt = build_reply_prompt(display_name, text, addressee, {
            "loopback_live": ref_stream is not None,
            "headphones": bool(self._headphones),
            "ask_back": ask_back,
            "reply_style": decision.get("reply_style") or "normal",
            "pc_lines": self._pc_lines_for_prompt(watch_mode),
        })
        self._ensure_workers()
        self._think_queue.put({
            "prompt": prompt,
            "decision": decision,
            "display_name": display_name,
            "speaker": speaker,
            "summary": summary,
            "job_id": self._new_job_id(),
        })
        return None

    def run(self, max_turns=None):
        """Hear turns until stopped, the gates kill it, or
        max_turns is reached. Returns the summary dict. Three
        threads: this hear thread keeps hearing while the brain
        thinks (the think worker) and Wren speaks (the speak
        worker). Before returning, the think queue is drained —
        the reply in progress finishes, so the summary's
        turns_answered counts it — bounded, so a slow brain
        never wedges the return."""
        summary = {"stopped_reason": "", "turns_heard": 0,
                   "turns_logged": 0, "turns_answered": 0,
                   "facts_stored": 0, "echoes_skipped": 0,
                   "tv_skipped": 0, "natters": 0,
                   "pc_lines_heard": 0}
        if self.session is None:
            summary["stopped_reason"] = "no hearing session"
            return summary
        self._ensure_workers()
        turns = 0
        failures = 0
        limit = max_turns if max_turns is not None else self._max_turns
        try:
            while not self._stop.is_set():
                if limit is not None and turns >= limit:
                    break
                try:
                    from tools import voice as voicemod
                    blocked = voicemod.voice_blocked_reason(
                        self._switches_path)
                except Exception:
                    blocked = ""
                if blocked:
                    summary["stopped_reason"] = blocked
                    break
                try:
                    streams, ref_stream, cap_reason = self._hear_fn()
                except Exception as exc:
                    failures += 1
                    self._status("I could not hear that turn "
                                 "(%s)." % exc.__class__.__name__)
                    if failures >= MAX_CAPTURE_FAILURES:
                        summary["stopped_reason"] = (
                            "listening kept failing (%s)"
                            % exc.__class__.__name__)
                        break
                    continue
                if cap_reason:
                    failures += 1
                    self._status(cap_reason)
                    if failures >= MAX_CAPTURE_FAILURES:
                        summary["stopped_reason"] = cap_reason
                        break
                    continue
                failures = 0
                turns += 1
                # The watch-and-listen mode, read fresh each
                # turn: it decides both whether the loopback
                # listener runs and whether the canceller runs
                # for the mic.
                switches = self._read_switches()
                try:
                    from tools import loopback_listen as lblmod
                    watch = lblmod.mode_active(switches)
                except Exception:
                    watch = False
                # The listener is built only when the mode is
                # actually on — an ordinary session never pays
                # for it, and flipping the switch mid-session
                # starts it on the next turn.
                if watch:
                    self._ensure_loopback_listener()
                    try:
                        from tools import loopback_listen as lblmod
                        lblmod.register_live(self._loopback)
                    except Exception:
                        pass
                # The second stream: hear the PC's own sound
                # alongside the mic, even on a turn when the
                # room itself is quiet — the video still talks.
                # Only while the mode is on; the listener gates
                # again on its own side.
                if ref_stream is not None and watch:
                    summary["pc_lines_heard"] += (
                        self._feed_loopback(ref_stream, switches))
                if not streams or all(len(s) == 0 for s in streams):
                    self._quiet_turns += 1
                    self._maybe_natter(summary)
                    continue
                try:
                    report = self.session.hear_turn(
                        streams, ref_stream, {})
                except Exception as exc:
                    self._status("Hearing failed on that turn "
                                 "(%s)." % exc.__class__.__name__)
                    continue
                self._status(report.get("status_line") or "")
                try:
                    outcome = self._handle_turn(
                        report, streams, ref_stream, summary,
                        watch_mode=watch)
                except Exception as exc:
                    self._status("That turn failed "
                                 "(%s)." % exc.__class__.__name__)
                    continue
                if outcome == "stop":
                    summary["stopped_reason"] = "stopped by voice"
                    break
        finally:
            # The reply in progress finishes before the summary
            # is returned, so turns_answered counts it — bounded
            # (a slow brain never wedges the return), and a stop
            # still ends the speech at once.
            try:
                self._wait_idle(timeout=120.0)
            except Exception:
                pass
            try:
                from tools import loopback_listen as lblmod
                lblmod.unregister_live(self._loopback)
            except Exception:
                pass
            self._stop_workers()
            self._stop_speaking()
        return summary

    # -- listen-to-both (V28) --------------------------------------

    def _read_switches(self):
        """The live switches dict, or {} when it cannot be
        read (nothing on — the mode stays off)."""
        try:
            from tools import system_audio as sysmod
            return sysmod.read_switches(self._switches_path)
        except Exception:
            return {}

    def _ensure_loopback_listener(self):
        """The default second-stream listener, built once: a
        LoopbackListener with a lyrics worker attached, so
        watch-and-listen hears speech, music, and lyrics out of
        the box. A listener passed to __init__ is used as-is.
        Never raises — a failed build leaves the listener off
        and the loop hears the room exactly as before."""
        if self._loopback is not None:
            return
        try:
            from tools import loopback_listen as lblmod
            from tools import lyrics_listen as lymod
            listener = lblmod.LoopbackListener(
                switches_path=self._switches_path,
                on_line=self._handle_pc_line)
            try:
                worker = lymod.LyricsWorker(
                    on_line=listener.note_line)
                listener.attach_lyrics(worker)
            except Exception:
                pass
            self._loopback = listener
        except Exception:
            self._loopback = None

    def _feed_loopback(self, ref_stream, switches):
        """One turn of loopback audio into the second stream:
        each completed line is logged and shown, and the count
        is returned. Never raises."""
        if self._loopback is None:
            return 0
        try:
            lines = self._loopback.feed(ref_stream, switches)
        except Exception:
            return 0
        for line in lines or []:
            self._handle_pc_line(line)
        return len(lines or [])

    def _handle_pc_line(self, line):
        """One line heard from the PC: into the room history as
        "the screen" — never as a person turn, never filed as
        room talk — and shown on screen when it is words
        (speech or lyrics). Music lines stay in the history
        only; the brain mentions them when asked."""
        try:
            self._log_turn("the screen", line.text)
        except Exception:
            pass
        if line.kind in ("speech", "lyrics"):
            self._display("the screen", line.text)

    def _pc_lines_for_prompt(self, watch_mode):
        """The recent PC lines for the reply prompt: the last
        three lines from the last two minutes, as plain text —
        only while watch-and-listen is on, so an ordinary turn
        carries nothing from the screen."""
        if not watch_mode or self._loopback is None:
            return []
        try:
            lines = self._loopback.recent_lines(seconds=120)
        except Exception:
            return []
        return [line.text for line in lines][-3:]


class LiveCapture:
    """The production capture: microphones plus the PC's own
    sound, live at the same time. One sounddevice stream per
    selected microphone (16 kHz mono), and the WASAPI loopback
    tap for the PC sound (Windows only) as the canceller
    reference. The loopback is optional — without it the session
    runs embedding-only and says so. Nothing is recorded: each
    turn's audio is handed to the loop and dropped.

    ``sd_module`` and ``_loopback_cls`` are test injection only
    (a fake sounddevice module, a fake loopback class);
    production passes neither. ``open`` returns (True, \"\") or
    (False, plain reason). Never raises out of open/read/close
    — a dead mic or tap is a plain reason, and a failed turn is
    ([], None, reason) so the loop can count it and carry on."""

    def __init__(self, microphones=None, sd_module=None,
                 ref_check=None, turn_seconds=TURN_SECONDS,
                 _loopback_cls=None):
        self._wanted = microphones
        self._sd_module = sd_module
        self._ref_check = ref_check
        self._turn_seconds = turn_seconds
        self._loopback_cls = _loopback_cls
        self.microphones = []
        self._streams = []
        self._loopback = None
        self._loopback_rate = 0
        self._loopback_channels = 0
        self.reference_name = ""

    def open(self):
        try:
            from tools import tv_voice as tvmod
            from tools import robot_hearing as rhmod
        except Exception as exc:
            return False, ("hearing is unavailable "
                           "(%s)" % exc.__class__.__name__)
        devices, dev_reason = tvmod.list_input_devices(self._sd_module)
        if not devices:
            return False, dev_reason
        selected, _notes = rhmod.select_microphones(
            devices, self._wanted)
        if not selected:
            return False, "no microphone was selected"
        sd_module = self._sd_module
        if sd_module is None:
            try:
                import sounddevice as sd_module
            except Exception:
                return False, ("sounddevice is not installed — listening "
                               "cannot open the microphone.")
        try:
            from tools import voice as voicemod
            block = voicemod.BLOCK_FRAMES
        except Exception:
            block = 4000
        for mic in selected:
            try:
                stream = sd_module.InputStream(
                    samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                    blocksize=block, device=mic.get("index"))
                stream.start()
                self._streams.append(stream)
                self.microphones.append(mic)
            except Exception as exc:
                self.close()
                return False, ("Could not open the microphone %s "
                               "(%s)."
                               % (tvmod.describe_input_device(mic),
                                  exc.__class__.__name__))
        ref_ok, ref_name = tvmod.reference_available(self._ref_check)
        if ref_ok:
            cls = self._loopback_cls
            try:
                if cls is None:
                    from tools import system_audio as sysmod
                    cls = sysmod._LoopbackStream
                self._loopback = cls()
                self._loopback_rate = getattr(self._loopback, "rate", 48000)
                self._loopback_channels = getattr(
                    self._loopback, "channels", 2)
                self.reference_name = ref_name
            except Exception:
                self._loopback = None
                self.reference_name = ""
        return True, ""

    def read_turn(self):
        """(streams, ref_stream, reason): one turn of audio per
        microphone, plus the loopback reference (None when the
        tap is not running)."""
        if not self._streams:
            return [], None, "no microphone is open"
        want = int(self._turn_seconds * SAMPLE_RATE)
        streams = []
        try:
            for stream in self._streams:
                samples = []
                while len(samples) < want:
                    try:
                        data, _overflow = stream.read(
                            min(4000, want - len(samples)))
                    except Exception as exc:
                        return [], None, ("the microphone stopped "
                                          "(%s)."
                                          % exc.__class__.__name__)
                    try:
                        import numpy as np
                        flat = np.asarray(data).flatten().tolist()
                    except Exception:
                        flat = list(data) if isinstance(data, (list, tuple)) \
                            else []
                    samples.extend(float(v) / 32768.0 for v in flat)
                streams.append(samples[:want])
            ref_stream = None
            if self._loopback is not None:
                try:
                    from tools import music_listen as mlmod
                    ref = []
                    while len(ref) < want:
                        raw = self._loopback.read_block()
                        # Resampled to 16 kHz mono — the rate the
                        # canceller and both recognizers expect.
                        # (The tap itself runs at its own mix
                        # rate, usually 48 kHz; the old code
                        # resampled to the music listener's
                        # 48 kHz, so the reference covered only
                        # the first third of the turn at the
                        # wrong rate and the canceller could not
                        # use it. Fixed in V28.)
                        ref.extend(mlmod._resample_float_mono(
                            raw, self._loopback_rate,
                            self._loopback_channels,
                            out_rate=SAMPLE_RATE))
                    ref_stream = ref[:want]
                except Exception:
                    ref_stream = None
            return streams, ref_stream, ""
        except Exception as exc:
            return [], None, ("listening failed "
                              "(%s)." % exc.__class__.__name__)

    def close(self):
        for stream in self._streams:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        self._streams = []
        if self._loopback is not None:
            try:
                self._loopback.close()
            except Exception:
                pass
            self._loopback = None
