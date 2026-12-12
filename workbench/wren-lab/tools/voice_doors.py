"""Voice turns through the same doors as typed chat (V28, item 6).

A voice turn — always-listening, or hands-free (the same loop)
— runs the same do-the-thing doors as a typed turn: reminders,
switch flips, teach-me, workbench, grounding, desktop, write-
and-test, backup, letters, and the rest, in the same order,
with the same owner/guest gating. The doors are NOT copied
here: this module calls the very function typed chat calls
(gui.chat._handle_command_turn), lazily, so the chain can never
drift between voice and chat. (The CLI has its own copy of the
chain in main.py — a third copy here would be the drift the
build is trying to avoid.) If that function cannot be reached,
the handler returns None and the caller asks the brain exactly
as today — a voice turn never breaks for a missing door.

Before the doors, one question is answered from what was
actually heard: "what did he just say in the video?" — the
loopback lines the second stream heard, quoted plainly. Only
when the turn names the screen (video, screen, PC, YouTube,
TV, ...): "what did he say" about a person in the room falls
through to the brain, which has the PC lines in its prompt
when watch-and-listen is on. Music questions ("what song is
this?") already have a door (the music listener), so they
fall through to the chain.

Owner/guest gating: the caller passes the speaker — "owner",
a told name, or "guest" — and the doors gate on it, exactly
as they do for typed chat: trust changes are owner-only, and
a stranger's sensitive ask goes to the owner first, never to
a door. A guest can ask ordinary things and hear the answers;
they cannot teach, flip, move, send, or scan by talking.

Returns the reply string when a door (or the screen question)
claims the turn, else None — the caller then asks the brain
as today. Never raises.
"""

import datetime
from pathlib import Path

# Words that name the screen, for the "what did he say in the
# video?" question. A turn must name the screen AND ask what
# was said — "what did Violet say" is about the room, not the
# video, and falls through to the brain.
_SCREEN_WORDS = ("video", "screen", "pc", "computer", "youtube",
                 "tv", "television", "show", "stream", "film",
                 "movie", "clip")


def _is_screen_question(text):
    """True when the turn asks what was said on the screen:
    it asks what was said AND names the screen."""
    try:
        from tools import phrase_match as _pm
        t = _pm.normalize(text or "")
    except Exception:
        t = (text or "").strip().lower()
    if not t:
        return False
    asks = ("what did" in t or "what was" in t or "what is" in t
            or "repeat" in t or "what has" in t)
    said = ("say" in t or "said" in t or "saying" in t)
    screen = any(word in t for word in _SCREEN_WORDS)
    return bool(asks and said and screen)


def _answer_screen_question():
    """The recent PC speech/lyrics lines, quoted plainly — or
    the plain reason nothing can be quoted. Never raises."""
    try:
        from tools import loopback_listen as lblmod
        lines = lblmod.recent_pc_lines(seconds=180)
    except Exception:
        lines = []
    spoken = [line for line in lines
              if line.kind in ("speech", "lyrics")]
    if spoken:
        quoted = "; ".join('"%s"' % line.text
                           for line in spoken[-3:])
        return "In the video, I just heard: %s" % quoted
    try:
        from tools import loopback_listen as lblmod
        listening = lblmod.live_listener() is not None
    except Exception:
        listening = False
    if not listening:
        return ("I'm not listening to the screen right now — "
                "\"Watch and listen to the screen with me\" is off, "
                "so I didn't hear what was said in the video.")
    return ("I haven't heard any words from the screen in the "
            "last few minutes — the video may be quiet right now, "
            "or nothing was said clearly enough to catch.")


def _default_command_turn_fn():
    """The door chain typed chat calls, or None when it cannot
    be reached (the caller then asks the brain as today)."""
    try:
        from gui import chat as chatmod
        return chatmod._handle_command_turn
    except Exception:
        return None


def _load_turn_state(base, switches_path, paths):
    """The store, people, day, and paths the door chain takes
    — the live tree by default, or the given tree base (the
    loop's trust base: a tmp tree in tests, so a voice turn
    never touches the live record). Never raises."""
    use_paths = dict(paths or {})
    if base:
        use_paths.setdefault(
            "store", str(Path(base) / "self" / "memories.json"))
        use_paths.setdefault(
            "people", str(Path(base) / "self" / "people.json"))
    if switches_path:
        use_paths.setdefault("switches", switches_path)
    try:
        from tools import forever_memory as fm
        store = fm.load_memories(use_paths.get("store"))
        people = fm.load_people(use_paths.get("people"))
    except Exception:
        store, people = {}, {"people": {}}
    day = datetime.date.today().isoformat()
    return store, people, day, use_paths


def handle_voice_turn(text, speaker="owner", base=None,
                      switches_path=None, command_turn_fn=None,
                      paths=None):
    """One transcribed voice turn through the doors. Returns
    the reply string when a door (or the screen question)
    claims it, else None. ``speaker`` is "owner", a told name,
    or "guest". ``command_turn_fn`` is test injection (the door
    chain); production uses the same function typed chat calls.
    Never raises."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        if _is_screen_question(text):
            return _answer_screen_question()
    except Exception:
        pass
    try:
        fn = command_turn_fn or _default_command_turn_fn()
        if fn is None:
            return None
        store, people, day, use_paths = _load_turn_state(
            base, switches_path, paths)
        return fn(text, store, people, day, use_paths,
                  speaker=speaker)
    except Exception:
        return None
