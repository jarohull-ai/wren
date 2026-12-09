"""Self-expression images (V26) — Wren drawing a picture of
what it is thinking.

The DECISION layer only: it decides whether a picture may be
drawn, what the picture is of, and whether a thought is vivid
enough to picture. It never makes a picture itself — the
picture is made by the existing offline picture path
(tools/image_gen.py, ImageRunner.generate) — and it never
shows one — the GUI shows it (gui/app.py _append_chat_image)
and the CLI prints the saved file path. That separation is
deliberate, so the same decision can be taken natively later
on the other builds (each with its own picture path and its
own display), without carrying Wren PC's picture code over.

The shape (Bunny, Nov 15 ~15:35 CST): NOT all the time. Wren
draws a picture of what it is thinking ONLY (a) when the
owner asks ("show me what you're thinking", "draw what
you're thinking about"), or (b) when Wren itself really
wants to show something — a vivid wonder raised at a real
pause. No new switch for showing, no fixed timer, no quiet
hours: the gate is Wren's own judgment inside the rules
below, and the no-caps shape stands.

The gate, in plain words (also in SWITCHES_AND_FEATURES.md,
Image generation section):
- The thought must be vivid/concrete enough to picture: a
  place, a thing, a scene — not an abstract musing ("I
  wonder whether...", "what does it mean..."). The vivid
  check below is the judgment, in code: concrete words
  name something that can be seen; abstract phrasing names
  something that cannot.
- It must be the kind of thought worth showing, and at most
  one picture per pause — one released thought carries at
  most one picture, and the same thought is never drawn
  twice (the state file remembers the last thought drawn).
- Hard gates, ALL of which must hold or nothing is drawn:
  the Pictures switch ON (default OFF — if it is off and
  the owner asks, Wren says so plainly and offers to turn
  it on); the master switch ON. (A refused gate falls through
  silently — words only, no picture, no
  announcement); never when the owner said no to pictures
  (recorded here, in words, by "no pictures" / "don't show
  me pictures" — cleared by "pictures are ok again").
- No medical claims, no reading thoughts: the picture is an
  IMPRESSION of the thought, said plainly as such wherever
  it is shown. A failed picture never breaks the chat turn
  — it says so plainly and carries on with words.

Stdlib only. Never raises.
"""

import json
import re
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

STATE_FILE_NAME = "thought_picture.json"

# Concrete words — a place, a thing, a scene. A thought that
# names one of these names something that can be seen. This
# list is the vivid judgment, not a guess about the world:
# it only ever says "this can be pictured", never what the
# picture should contain beyond the thought's own words.
VIVID_WORDS = frozenset("""
garden cat dog bird fish horse house room kitchen bedroom
living room beach forest tree flower rose tulip mountain
river lake pond sea ocean boat ship beach sand sunset
sunrise sky sun moon stars cloud rain snow storm fire
flame candle lamp window door table chair bed desk guitar
piano violin drum car bike bicycle train bus road bridge
street park market shop store cafe bakery library school
castle tower island village town city field meadow hill
valley path trail fence gate porch balcony stairs roof
mirror painting photograph book letter map key clock
cup tea coffee cake bread apple orange banana beach
butterfly bee ant spider snake turtle rabbit fox deer
owl eagle duck swan penguin lion tiger bear wolf elephant
monkey snowman pumpkin scarecrow kite balloon umbrella
bicycle motorcycle airplane rocket lighthouse windmill
waterfall fountain statue fountain garden shed greenhouse
vegetable tomato carrot potato onion garlic herb basil
mint lavender daisy sunflower cherry blossom autumn leaf
winter summer spring forest jungle desert island volcano
cave tunnel bridge dam lighthouse harbour pier dock
market stall baker butcher farmer gardener teacher
child baby grandmother grandfather friend family picnic
birthday wedding holiday christmas halloween fireworks
lantern candlelight campfire tent caravan caravan
""".split())

# The ask, in the owner's words (forgiving matching, Nov 14):
# "show me what you're thinking", "draw what you're thinking
# about the garden", "paint what's on your mind", "make a
# picture of what you're thinking about". The topic, when
# named, follows "about". Each pattern carries a group for
# the topic (or None).
_SHOW_PATTERNS = (
    r"\b(?:show|draw|paint|sketch|make)\b.{0,40}?\bwhat\s+(?:you'?re|you are|i'?m|i am)\s+thinking\b(?:\s+about\s+(.+))?$",
    r"\b(?:show|draw|paint|sketch)\b.{0,20}?\bwhat'?s on your mind\b(?:\s+about\s+(.+))?$",
    r"\b(?:show|draw|paint)\b\s+(?:me\s+)?(?:a\s+picture\s+of\s+)?what\s+(?:you'?re|you are)\s+thinking\b(?:\s+about\s+(.+))?$",
    r"\b(?:show|draw|paint)\b\s+(?:me\s+)?your\s+thoughts?\b(?:\s+about\s+(.+))?$",
    r"\bwhat are you thinking about\b.{0,30}?\b(?:show|draw|paint)\b",
    r"\b(?:show|draw|paint)\b.{0,40}?\bwhat you'?re thinking\b(?:\s+about\s+(.+))?$",
)

_NO_PICTURES_PATTERNS = (
    r"\bno\s+(?:more\s+)?pictures\b",
    r"\bdon'?t\s+show\s+(?:me\s+)?(?:any\s+)?(?:more\s+)?pictures\b",
    r"\bstop\s+showing\s+(?:me\s+)?pictures\b",
    r"\bnever\s+show\s+(?:me\s+)?pictures\b",
    r"\bno\s+drawing\b",
)

_PICTURES_OK_PATTERNS = (
    r"\bpictures\s+are\s+(?:ok|okay|fine)\b",
    r"\bshow\s+pictures\s+again\b",
    r"\bit'?s\s+(?:ok|okay|fine)\s+to\s+show\s+pictures\b",
    r"\bpictures\s+are\s+ok\b",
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
        return {"no_pictures": False, "last_drawn_thought_id": None,
                "last_drawn_at": None}
    if not isinstance(data, dict):
        return {"no_pictures": False, "last_drawn_thought_id": None,
                "last_drawn_at": None}
    return {"no_pictures": bool(data.get("no_pictures")),
            "last_drawn_thought_id": data.get("last_drawn_thought_id"),
            "last_drawn_at": data.get("last_drawn_at")}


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


def owner_said_no_pictures(base=None):
    """True when the owner said no to pictures (recorded in
    the state file). Never raises."""
    try:
        return bool(_load_state(base).get("no_pictures"))
    except Exception:
        return False


def set_no_pictures(on, base=None):
    """Record (or clear) the owner's no-pictures word. Never
    raises. Returns the stored value."""
    try:
        state = _load_state(base)
        state["no_pictures"] = bool(on)
        _save_state(state, base)
        return bool(on)
    except Exception:
        return False


def handle_picture_preference(text, base=None):
    """A turn that is only about pictures being wanted or not:
    "no pictures", "don't show me pictures", "pictures are
    ok again". Returns the plain reply, or None when the turn
    is not one. Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        low = stripped.lower()
        for pat in _PICTURES_OK_PATTERNS:
            m = re.search(pat, low)
            if m and not _pm.negated_before(stripped, m.start()):
                set_no_pictures(False, base)
                return ("Okay — pictures are back on. Ask me to "
                        "show you what I'm thinking any time.")
        for pat in _NO_PICTURES_PATTERNS:
            m = re.search(pat, low)
            if m:
                set_no_pictures(True, base)
                return ("Okay — no pictures. I'll put things in "
                        "words instead.")
        return None
    except Exception:
        return None


def parse_show_thought(text):
    """The owner asking Wren to show what it is thinking.
    Returns {"topic": str|None} — the named thing, when one
    was named ("...about the garden" -> "the garden") — or
    None when the turn is not the ask. A negation before the
    ask ("don't show me what you're thinking") is not the
    ask. Forgiving: politeness around it lands, nearby
    phrasings land. Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        low = stripped.lower()
        for pat in _SHOW_PATTERNS:
            m = re.search(pat, low)
            if not m:
                continue
            if _pm.negated_before(stripped, m.start()):
                return None
            topic = None
            for group in m.groups():
                if group:
                    topic = group.strip().strip("\"'").strip()
                    break
            if topic:
                # A trailing "please" or sentence end is
                # already stripped; a topic that is only the
                # ask again ("what you're thinking") is none.
                if "thinking" in topic:
                    topic = None
            return {"topic": topic or None}
        return None
    except Exception:
        return None


def current_thought(base=None):
    """What Wren is thinking right now, for the ask: the
    oldest parked wonder (its question), else the last look.
    Returns {"text": str, "source": "wonder"|"last_look"} or
    None when there is nothing to draw. Never raises."""
    try:
        from tools import thinker_notebook as nbmod
        path = nbmod.notebook_path(base)
        wonders = nbmod.open_wonders(path)
        if wonders:
            q = (wonders[0].get("question") or "").strip()
            if q:
                return {"text": q, "source": "wonder",
                        "wonder_id": wonders[0].get("id")}
        last = nbmod.get_last_look(path)
        if last:
            q = (last.get("question") or "").strip()
            if q:
                return {"text": q, "source": "last_look"}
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


def is_vivid(text):
    """Can this thought be pictured? HARD RULE, fails closed
    toward words: the default is words only, and a picture
    happens ONLY when the thought is something genuinely
    worth showing as an image — a vivid, concrete scene.
    A thought is vivid only when ALL of these hold:
    - it names a scene: at least TWO distinct concrete
      words (a subject AND a place, a thing, or a setting —
      one noun alone is half-formed, not a scene), and at
      least four words in all;
    - it is not phrased as an abstract musing ("I wonder
      whether...", "what does it mean...", "should I...") —
      an abstract form stays words-only even when it names
      a thing, because the picture would be of the
      wondering, not of a scene;
    - it is not a routine status statement ("the cat is on
      the desk again", "the garden needs watering") — a
      plain statement with a routine marker stays
      words-only. A question about a scene is not a status
      report and is exempt from that last check.
    When in doubt, words only, no picture. Never raises."""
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
        vivid = set(words & VIVID_WORDS)
        # Two-word vivid phrases ("living room", "camp fire")
        # count as one concrete thing each, not a scene.
        for phrase in ("living room", "camp fire", "campfire"):
            if phrase in low:
                vivid.add(phrase)
        if len(vivid) < 2:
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
    - ok True: every gate holds, a picture may be drawn.
    - "master_off": the master switch is off.
    - "image_off": the Pictures switch is off.
    - "owner_no": the owner said no to pictures.
    Never raises."""
    try:
        sw = _read_switches(base, switches)
        if sw.get("master") is False:
            return False, "master_off", (
                "The master switch is off, so pictures are off "
                "too.")
        if owner_said_no_pictures(base):
            return False, "owner_no", (
                "Pictures are off because you asked for no "
                "pictures — say 'pictures are ok again' if you "
                "want them back.")
        if not sw.get("image_gen"):
            return False, "image_off", (
                "The Pictures switch is off — turn it on first "
                "to make pictures.")
        return True, "", ""
    except Exception:
        return False, "master_off", "Pictures are off right now."


def draw_thought(prompt, switches=None, base=None, runner=None,
                 thought_id=None):
    """Draw one picture of a thought, through the existing
    offline picture path. Returns {"ok", "path"/None,
    "error", "reason"} — reason is the gate code when a gate
    refused ("" when it drew, or when generation itself
    failed). A failed picture never raises and never breaks
    the turn: ok False carries the plain reason instead.
    ``runner`` is a test hook only (an object with
    generate(prompt, path) -> {"ok", "path"}); production
    passes none and gets the real picture runner."""
    try:
        prompt = (prompt or "").strip()
        if not prompt:
            return {"ok": False, "path": None, "error":
                    "I need some words to make a picture from — "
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
        out = str(out_dir / ("thought-picture-%s.png" % stamp))
        if runner is None:
            from tools import image_gen as imagemod
            runner = imagemod.get_image_runner()
        result = runner.generate(prompt, out)
        if not isinstance(result, dict) or not result.get("ok"):
            err = result.get("error") if isinstance(result, dict) \
                else "no reason given"
            return {"ok": False, "path": None,
                    "error": err or "no reason given", "reason": ""}
        path = result.get("path") or out
        if thought_id is not None:
            try:
                state = _load_state(base)
                state["last_drawn_thought_id"] = thought_id
                state["last_drawn_at"] = time.time()
                _save_state(state, base)
            except Exception:
                pass
        return {"ok": True, "path": path, "error": "",
                "reason": ""}
    except Exception as exc:
        return {"ok": False, "path": None,
                "error": ("I could not draw that "
                          "(%s)." % exc.__class__.__name__),
                "reason": ""}


def maybe_draw_for_release(thought, switches=None, base=None,
                           runner=None):
    """Proactive showing: a thought raised at a real pause
    MAY carry a picture — only when Wren really wants to
    show it. The rules, in code:
    - only a notebook wonder (source "notebook") or a thought
      carrying a "feeling" (V40.10, Gate 5 — a thought Wren
      wants to express a feeling about, not only a vivid
      wonder) — a thought from anywhere else is words only;
    - only when it is vivid (a place, a thing, a scene);
    - only when every hard gate holds (see gate);
    - at most one picture per pause: the release path
      releases one thought per pause, and the same thought
      is never drawn twice (the state file remembers it).
    Returns {"ok", "path", ...} like draw_thought, or None
    when no picture is wanted (words only — never an error,
    never an announcement). Never raises."""
    try:
        thought = thought or {}
        source = (thought.get("source") or "")
        feeling = (thought.get("feeling") or "").strip()
        if source != "notebook" and not feeling:
            return None
        text = (thought.get("text") or "").strip()
        topic = (thought.get("topic") or "").strip()
        picture_of = topic or text
        if not picture_of:
            return None
        if not is_vivid(picture_of):
            return None
        thought_id = (thought.get("thought_id")
                      or thought.get("wonder_id")
                      or thought.get("id"))
        if thought_id is not None:
            try:
                if _load_state(base).get(
                        "last_drawn_thought_id") == thought_id:
                    return None
            except Exception:
                pass
        result = draw_thought(picture_of, switches=switches,
                              base=base, runner=runner,
                              thought_id=thought_id)
        if not result.get("ok"):
            # A refused or failed picture at a pause is
            # silent: the words still go out, no picture, no
            # announcement — not even for a switch-off, which
            # the owner already knows about from the switch.
            return None
        return result
    except Exception:
        return None


def impression_line(thought_text, path):
    """The one-line plain description that rides with a
    drawn thought: an impression, never a reading of
    thoughts. Never raises."""
    try:
        return ("Here is an impression of what I was thinking "
                "about — %s. It is an impression, not a reading "
                "of my thoughts. Picture saved to %s."
                % ((thought_text or "").strip(), path))
    except Exception:
        return "Picture saved to %s." % path
