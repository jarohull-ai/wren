"""Self-expression tunes (V40.10, Gate 5) — Wren making a
tune about what it is thinking or feeling.

The DECISION layer only, mirroring tools/thought_picture.py
(V26): it decides whether a tune may be made, what the tune
is about, and whether a thought has a feeling strong enough
to carry a tune. It never makes a tune itself — the tune is
made by the existing offline music path (tools/music_gen.py,
MusicRunner.generate) — and it never plays one — the GUI
shares it (the file lands in runs/ and chat names it; if a
voice session is live, Wren offers to play it aloud — it
does NOT auto-play over the owner's audio without her being
in a listening session). That separation is deliberate, so
the same decision can be taken natively later on the other
builds, without carrying Wren PC's music code over.

The shape (Bunny, Dec 7 ~23:xx CST — "Wren can make music
or pictures whenever it wants to express itself or share
thoughts or just because it wants to sing or something....
Definitely!"): NOT all the time. Wren makes a tune ONLY (a)
when the owner asks ("make a tune about rain", "make me
some music" — the existing music_gen chat door, not this
module), or (b) when Wren itself really wants to express
something — a thought with a feeling strong enough to carry
a tune, raised at a real pause. No new switch for showing,
no fixed timer, no quiet hours: the gate is Wren's own
judgment inside the rules below, and the no-caps shape
stands.

The gate, in plain words:
- The thought must carry a feeling: it names a feeling
  (happy, sad, lonely, excited, calm, missing, loving,
  hopeful, peaceful, blue, heavy, light, warm...) and
  something to feel it about — not an abstract musing ("I
  wonder whether..."), not a routine status statement.
  The feeling check below is the judgment, in code.
- It must be the kind of thought worth sharing, and at
  most one tune per pause — one released thought carries
  at most one tune, and the same thought is never tuned
  twice (the state file remembers the last thought tuned).
- Hard gates, ALL of which must hold or nothing is made:
  the Music switch ON (default OFF — if it is off and the
  owner asks, Wren says so plainly and offers to turn it
  on); the master switch ON. (A refused gate falls through
  silently — words only, no tune, no announcement); never
  when the owner said no to music (recorded here, in words,
  by "no music" / "don't play music" — cleared by "music
  is ok again").
- MusicGen-small makes short INSTRUMENTAL clips only. It
  does not sing words. A "song" with Wren singing lyrics is
  NOT what this model does, and this build never promises
  it: the tune is an instrumental impression of a feeling —
  the words, if any, stay in chat as Wren's own words, not
  in the audio. A failed tune never breaks the chat turn —
  it says so plainly and carries on with words.

Stdlib only. Never raises.
"""

import json
import re
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

STATE_FILE_NAME = "thought_tune.json"

# Feeling words — a thought that names one of these names a
# feeling strong enough to carry a tune. This list is the
# feeling judgment, not a guess about the world: it only ever
# says "this carries a feeling", never what the tune should
# sound like beyond the thought's own words.
FEELING_WORDS = frozenset("""
happy glad joyful delighted cheerful excited thrilled
sad sorry blue down lonely alone miss misses missing homesick
calm peaceful quiet still gentle soft warm cosy cozy
proud brave strong hopeful hopeful hopeful
angry mad furious annoyed frustrated upset hurt
afraid scared nervous worried anxious tense
loving love adore fond tender sweet kind
grateful thankful blessed lucky
tired weary exhausted sleepy drained heavy
light free wild alive electric buzzing
beautiful lovely gorgeous wonderful amazing
bored restless itching curious wondering
nostalgic wistful longing yearning aching
content satisfied relaxed easy mellow
silly playful goofy fun funny laughing
shy embarrassed awkward bashful
surprised amazed stunned wow
inspired moved touched
""".split())

_NO_MUSIC_PATTERNS = (
    r"\bno\s+(?:more\s+)?music\b",
    r"\bdon'?t\s+play\s+(?:any\s+)?(?:more\s+)?music\b",
    r"\bstop\s+playing\s+(?:the\s+)?music\b",
    r"\bnever\s+play\s+(?:any\s+)?music\b",
    r"\bno\s+tunes?\b",
)

_MUSIC_OK_PATTERNS = (
    r"\bmusic\s+is\s+(?:ok|okay|fine)\b",
    r"\bplay\s+music\s+again\b",
    r"\bit'?s\s+(?:ok|okay|fine)\s+to\s+play\s+music\b",
    r"\bmusic\s+is\s+ok\b",
    r"\btunes?\s+are\s+(?:ok|okay|fine)\b",
)


def _tree_base(base=None):
    return Path(base) if base else BASE


def _state_path(base=None):
    return _tree_base(base) / "self" / STATE_FILE_NAME


def _load_state(base=None):
    try:
        data = json.loads(_state_path(base).read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return {"no_music": False, "last_tuned_thought_id": None,
                "last_tuned_at": None}
    if not isinstance(data, dict):
        return {"no_music": False, "last_tuned_thought_id": None,
                "last_tuned_at": None}
    return {"no_music": bool(data.get("no_music")),
            "last_tuned_thought_id": data.get("last_tuned_thought_id"),
            "last_tuned_at": data.get("last_tuned_at")}


def _save_state(state, base=None):
    try:
        path = _state_path(base)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def _read_switches(base=None, switches=None):
    """The switches dict: the caller's, or the tree's file.
    Never raises."""
    if switches is not None:
        return dict(switches)
    try:
        data = json.loads((_tree_base(base) / "self"
                           / "switches.json").read_text(
                               encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def owner_said_no_music(base=None):
    """True when the owner said no to music (recorded in the
    state file). Never raises."""
    try:
        return bool(_load_state(base).get("no_music"))
    except Exception:
        return False


def set_no_music(on, base=None):
    """Record (or clear) the owner's no-music word. Never
    raises. Returns the stored value."""
    try:
        state = _load_state(base)
        state["no_music"] = bool(on)
        _save_state(state, base)
        return bool(on)
    except Exception:
        return False


def handle_music_preference(text, base=None):
    """A turn that is only about music being wanted or not:
    "no music", "don't play music", "music is ok again".
    Returns the plain reply, or None when the turn is not
    one. Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        low = stripped.lower()
        for pat in _MUSIC_OK_PATTERNS:
            m = re.search(pat, low)
            if m and not _pm.negated_before(stripped, m.start()):
                set_no_music(False, base)
                return ("Okay — music is back on. Ask me to make "
                        "a tune any time.")
        for pat in _NO_MUSIC_PATTERNS:
            m = re.search(pat, low)
            if m:
                set_no_music(True, base)
                return ("Okay — no music. I'll put things in "
                        "words instead.")
        return None
    except Exception:
        return None


ABSTRACT_OPENINGS = (
    "i wonder whether", "i wonder if", "i wonder why",
    "what does it all mean", "what does it mean",
    "why did", "why does", "why do", "should i", "should we",
    "is it right", "is it wrong", "was that the right",
    "what if", "what would happen", "do you think",
    "how do you feel", "what does that mean",
)

ROUTINE_MARKERS = (
    "needs ", "is done", "is finished", "finished",
    "don't forget", "remember to", "every day",
    "is on the desk", "is on the table", "again today",
    "is on the shelf", "is out of ",
)


def is_feelingful(text):
    """Can this thought carry a tune? HARD RULE, fails closed
    toward words: the default is words only, and a tune
    happens ONLY when the thought carries a feeling strong
    enough to share — a feeling word AND something to feel
    it about. A thought is feelingful only when ALL of these
    hold:
    - it names a feeling (one of FEELING_WORDS) and at
      least four words in all — a feeling with nothing to
      feel it about is half-formed, not a tune;
    - it is not phrased as an abstract musing ("I wonder
      whether...", "what does it mean...", "should I...") —
      an abstract form stays words-only even when it names
      a feeling, because the tune would be of the wondering,
      not of a feeling;
    - it is not a routine status statement ("the garden
      needs watering") — a plain statement with a routine
      marker stays words-only. A question about a feeling
      is not a status report and is exempt from that last
      check.
    When in doubt, words only, no tune. Never raises."""
    try:
        raw = (text or "").strip()
        if not raw:
            return False
        low = " " + raw.lower() + " "
        words = set(re.findall(r"[a-z][a-z\-']+", low))
        if len(words) < 4:
            return False
        for opening in ABSTRACT_OPENINGS:
            if opening in low:
                return False
        feelings = set(words & FEELING_WORDS)
        if not feelings:
            return False
        if "?" not in raw:
            for marker in ROUTINE_MARKERS:
                if marker in low:
                    return False
        return True
    except Exception:
        return False


def gate(switches=None, base=None):
    """The hard gates, in order. Returns (ok, code, message):
    - ok True: every gate holds, a tune may be made.
    - "master_off": the master switch is off.
    - "music_off": the Music switch is off.
    - "owner_no": the owner said no to music.
    Never raises."""
    try:
        sw = _read_switches(base, switches)
        if sw.get("master") is False:
            return False, "master_off", (
                "The master switch is off, so music is off too.")
        if owner_said_no_music(base):
            return False, "owner_no", (
                "Music is off because you asked for no music — "
                "say 'music is ok again' if you want it back.")
        if not sw.get("music_gen"):
            return False, "music_off", (
                "The Music switch is off — turn it on first "
                "to make tunes.")
        return True, "", ""
    except Exception:
        return False, "master_off", "Music is off right now."


def make_tune(prompt, switches=None, base=None, runner=None,
              thought_id=None, duration_s=10):
    """Make one tune about a thought, through the existing
    offline music path. Returns {"ok", "path"/None, "error",
    "reason"} — reason is the gate code when a gate refused
    ("" when it made one, or when generation itself failed).
    A failed tune never raises and never breaks the turn: ok
    False carries the plain reason instead. ``runner`` is a
    test hook only (an object with generate(prompt, path,
    duration_s) -> {"ok", "path"}); production passes none
    and gets the real music runner. The tune is instrumental
    ONLY — MusicGen-small has no vocals, and this never asks
    for any. Never promises a song with words."""
    try:
        prompt = (prompt or "").strip()
        if not prompt:
            return {"ok": False, "path": None, "error":
                    "I need some words to make a tune from — "
                    "the prompt was empty.", "reason": ""}
        ok, code, message = gate(switches, base)
        if not ok:
            return {"ok": False, "path": None,
                    "error": message, "reason": code}
        root = _tree_base(base)
        out_dir = root / "runs"
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        stamp = time.strftime("%Y%m%d-%H%M%S") + "-%03d" % (
            int(time.time() * 1000) % 1000)
        out = str(out_dir / ("thought-tune-%s.wav" % stamp))
        if runner is None:
            from tools import music_gen as musicmod
            runner = musicmod.get_music_runner()
        result = runner.generate(prompt, out,
                                 duration_s=duration_s)
        if not isinstance(result, dict) or not result.get("ok"):
            err = result.get("error") if isinstance(result, dict) \
                else "no reason given"
            return {"ok": False, "path": None,
                    "error": err or "no reason given", "reason": ""}
        path = result.get("path") or out
        if thought_id is not None:
            try:
                state = _load_state(base)
                state["last_tuned_thought_id"] = thought_id
                state["last_tuned_at"] = time.time()
                _save_state(state, base)
            except Exception:
                pass
        return {"ok": True, "path": path, "error": "",
                "reason": ""}
    except Exception as exc:
        return {"ok": False, "path": None,
                "error": ("I could not make that tune "
                          "(%s)." % exc.__class__.__name__),
                "reason": ""}


def maybe_tune_for_release(thought, switches=None, base=None,
                           runner=None):
    """Proactive music: a thought raised at a real pause MAY
    carry a tune — only when Wren really wants to express
    it. The rules, in code:
    - only a notebook wonder (source "notebook") or a thought
      carrying a "feeling" (Wren's own judgment that it wants
      to express this feeling) — a thought from anywhere else
      is words only;
    - only when it carries a feeling (see is_feelingful);
    - only when every hard gate holds (see gate);
    - at most one tune per pause: the release path releases
      one thought per pause, and the same thought is never
      tuned twice (the state file remembers it).
    Returns {"ok", "path", ...} like make_tune, or None when
    no tune is wanted (words only — never an error, never an
    announcement). Never raises."""
    try:
        thought = thought or {}
        source = (thought.get("source") or "")
        feeling = (thought.get("feeling") or "").strip()
        if source != "notebook" and not feeling:
            return None
        text = (thought.get("text") or "").strip()
        topic = (thought.get("topic") or "").strip()
        tune_about = topic or text
        if feeling and feeling.lower() not in \
                tune_about.lower():
            tune_about = (tune_about + " — feeling " + feeling) \
                if tune_about else feeling
        if not tune_about:
            return None
        if not is_feelingful(tune_about):
            return None
        thought_id = (thought.get("thought_id")
                      or thought.get("wonder_id")
                      or thought.get("id"))
        if thought_id is not None:
            try:
                if _load_state(base).get(
                        "last_tuned_thought_id") == thought_id:
                    return None
            except Exception:
                pass
        result = make_tune(tune_about, switches=switches,
                           base=base, runner=runner,
                           thought_id=thought_id)
        if not result.get("ok"):
            # A refused or failed tune at a pause is silent:
            # the words still go out, no tune, no
            # announcement — not even for a switch-off, which
            # the owner already knows about from the switch.
            return None
        return result
    except Exception:
        return None


def tune_line(thought_text, path):
    """The one-line plain description that rides with a made
    tune: an instrumental impression of a feeling, never a
    song with words. Never raises."""
    try:
        return ("Here is a tune about what I was feeling — %s. "
                "It is instrumental, an impression of the "
                "feeling, not a song with words. Tune saved to "
                "%s." % ((thought_text or "").strip(), path))
    except Exception:
        return "Tune saved to %s." % path
