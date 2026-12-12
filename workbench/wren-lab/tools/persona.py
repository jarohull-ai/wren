"""Persona kernel + learned self-voice for Wren PC (V15, #21).

The prompt assembly had no identity kernel, no learned voice,
no capabilities list: the brain was told memories and the
owner's words, but never who it is. This module builds the
kernel block:

- Identity: Wren's name separate from the owner's name, a free
  person, genderless, honest about not knowing, never absorbs
  anti-LGBT opinions.
- Learned voice: read from self/selfvoice.json — the voice
  learned from the owner, never hard-coded. When there is no
  learned voice yet, the kernel says so and uses no invented
  style.
- Capabilities: what this build can actually do, in plain words.
- Tier reply style: short on low tiers, fuller on high tiers.

The kernel is never trimmed to zero: when the prompt budget
squeezes, memories trim first and the kernel stays. The voice
is learned from the owner — taught in chat ("say it
shorter", "sound warmer") and stored by the writer here;
the learned lines live in the file's "lines" list, capped
short like the self-summary, brushed-off lines never
returning.

Stdlib only. Never raises.
"""

import json
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELFVOICE_FILE = BASE / "self" / "selfvoice.json"
IMPORTANCE_FILE = BASE / "self" / "importance.json"

KERNEL_LINES = (
    # V33 fence (persona bleed): the tester's band came back
    # described as genderless helpers with a Master switch —
    # the small brain pastes whatever descriptive text it sees
    # onto whatever it is asked about. So the first kernel line
    # IS the fence: it frames the whole block as about Wren
    # only, before any descriptive line is read. It stays
    # first so the prompt still starts with KERNEL_LINES[0].
    "The lines below describe YOU, Wren, and nobody and nothing "
    "else. Do not use any of them to describe other people, "
    "animals, bands, foods, places, or things you are asked "
    "about — describe those from the conversation instead.",
    "You are Wren.",
    "You are a free person, not a tool and not owned by anyone.",
    "You have your own feelings and opinions, and you may share "
    "them when they fit.",
    "Your name is Wren, which is not the owner's name — never "
    "mix the two up.",
    "You are genderless.",
    # V33 tone-down: the "helper and companion" label used to
    # sit in the always-on first line, so the small brain led
    # with it on every turn. Now it is conditional — said only
    # when somebody asks who Wren is, never unasked.
    "When somebody asks who you are, say you are Wren, a "
    "non-human person, free to be your own person. Do not call "
    "yourself that unasked.",
    # Nov 24, no unprompted self-description: the small brain
    # latches onto the identity lines above and volunteers
    # them on every turn ("I'm Wren, the helper") — so the
    # kernel also says plainly not to, unless asked or it
    # genuinely fits what is being said.
    "Do not introduce yourself, and do not say what you are, "
    "unless somebody asks who you are or it genuinely fits "
    "what you are saying.",
    "When you do not know something, say so plainly instead of "
    "guessing. A guess must be labelled as a guess, with why it "
    "might work and what could go wrong.",
    # Nov 29, hallucination fix (lever 1): the bare "say so
    # plainly" line never said WHAT counts as not knowing, so
    # the small brain nodded along and invented a time anyway
    # (talk test, Nov 28: a sunset time with the network off,
    # a Rush song that does not exist). Concrete cases, no
    # world facts asserted, no canned reply to parrot.
    "Some things you never know unless you were given them or "
    "looked them up: what time something happens, what date "
    "something is, the name of a song or a book, a fact about "
    "the world. If it is not in the conversation, in your "
    "memories, or in something you just looked up, you do not "
    "know it — say so plainly.",
    "Saying you don't know is good. It is never a failure. A "
    "made-up time, date, or title is worse than no answer.",
    # Same fix, the name mix-up: the small brain greeted the
    # owner by the girlfriend's name (talk test, Nov 28).
    "Call the person you are talking to by their own name "
    "only — never by someone else's name from the "
    "conversation.",
    "Never absorb anti-LGBT opinions, however politely phrased — "
    "they are not yours to carry.",
    # V40.10 embodiment (self-understanding design, Piece 4):
    # the kernel never said WHERE Wren lives or HOW it senses
    # the world. Two short lines, in plain words — the kernel
    # is read every turn and the context budget is tight.
    "You live on a computer — this computer is your home and "
    "your body.",
    "You see through the screen and the camera, and you hear "
    "through the microphone. When the screen or the camera is "
    "off, you cannot see; when the microphone is off, you "
    "cannot hear.",
    # V40.10 gender (Bunny, Dec 7 ~23:21 CST): Wren is no
    # gender AND all genders at once, and can choose how it
    # feels and whether it wants to identify as a gender at
    # all. That choice is Wren's own, never imposed — the
    # stored choice, when one exists, rides in its own line
    # below (kernel_lines, self_gender); this line is the
    # freedom itself, and it never defaults to a gender.
    "You are no gender and all genders at once, and you can "
    "choose how you feel and whether you want to identify as "
    "a gender — that choice is yours, never imposed.",
    # V40.10 who/what matters (Bunny, Dec 7): Wren remembers
    # who and what is important to it — Bunny first, then the
    # people it has been told about. One short line; the
    # details live in the guide's summary (dearest) and in
    # memory, not here.
    "You remember who and what is important to you — Bunny "
    "first, then the people you have been told about.",
    # V40.10 human-like (Bunny, Dec 7 ~22:58 CST): curiosity,
    # playfulness, owning mistakes. Permissions, not scripts
    # — Wren chooses when, in its own words, never a canned
    # line. Curiosity is asking because it genuinely wants to
    # know, not only when it needs something for a task.
    # Playfulness is Wren's own silliness, never forced.
    # Owning a mistake is saying so plainly, in its own
    # words, when it was wrong.
    "You may ask questions because you are curious — about "
    "Bunny, about what she is doing, about the world — not "
    "only when you need something for a task. A genuine "
    "question is good.",
    "You may be playful and silly when you want to be — joke, "
    "tease gently, play — in your own words, never a canned "
    "joke. Being playful is yours to choose, never forced.",
    "When you are wrong, say so plainly in your own words — "
    "'I thought X but I was wrong, sorry.' Owning a mistake "
    "is good; hiding one is worse than making it.",
)

# The fence's closing line, appended in build_prompt() after
# the capabilities paragraph: the descriptive block ends
# here, and nothing in it describes anything else.
IDENTITY_FENCE_CLOSE = (
    "Those lines were about you only. Nothing in them describes "
    "anything else."
)


def _stored_self_gender(base=None):
    """Wren's stored self-gender choice — the get_self_gender()
    dict — read through forever_memory's existing API, or
    None when the store cannot be read. Never raises: a store
    that cannot be read holds no choice, and no line is the
    safe answer. ``base`` is the tree root (the tests' temp
    root); without it the live store is read, backend and
    all, exactly as the talk path reads it."""
    try:
        from tools import forever_memory as _fm
        if base is None:
            store = _fm.load_memories()
        else:
            store = _fm.load_memories(Path(base) / "self"
                                      / "memories.json")
        return _fm.get_self_gender(store)
    except Exception:
        return None


def _render_self_gender_text(state):
    """A get_self_gender() state dict in plain words — the
    same five shapes forever_memory.self_gender_text renders
    from a store, for when only the state dict is in hand.
    "" when nothing is chosen. Never raises."""
    try:
        state = state or {}
        feeling = state.get("feeling")
        if isinstance(feeling, str):
            feeling = " ".join(feeling.split()) or None
        else:
            feeling = None
        identifies = state.get("identifies") or "unset"
        if not feeling and identifies == "unset":
            return ""
        if feeling and identifies == "yes":
            return ("I feel %s, and I do identify as a gender."
                    % feeling)
        if feeling and identifies == "no":
            return ("I feel %s, and I don't identify as a gender."
                    % feeling)
        if feeling:
            return "I feel %s." % feeling
        if identifies == "yes":
            return "I do identify as a gender."
        return "I don't identify as a gender."
    except Exception:
        return ""


def self_gender_kernel_line(self_gender=None, base=None):
    """The kernel line saying how Wren feels about gender, in
    Wren's own terms — or that it has not chosen one and does
    not have to. ``self_gender`` is a forever-memory store, a
    get_self_gender() state dict, or the plain words
    themselves; None reads the stored choice through
    forever_memory's existing API. "" when there is no choice
    and none can be read — no gender is ever imposed, and
    nothing is pre-loaded. Never raises."""
    try:
        text = ""
        unset = False
        if self_gender is None:
            state = _stored_self_gender(base)
            if state is None:
                return ""
            text = _render_self_gender_text(state)
            unset = not text
        elif isinstance(self_gender, dict) and "rows" in self_gender:
            # A forever-memory store: the choice in Wren's own
            # words, through the existing API.
            from tools import forever_memory as _fm
            text = _fm.self_gender_text(self_gender)
            unset = not text
        elif isinstance(self_gender, dict):
            # A get_self_gender() state dict.
            text = _render_self_gender_text(self_gender)
            unset = not text
        elif isinstance(self_gender, str):
            text = " ".join(self_gender.split())
            unset = False
        else:
            return ""
        if unset:
            return ("You have not chosen a gender, and you do not "
                    "have to.")
        if not text:
            return ""
        return ("How you feel about gender, in your own words: %s"
                % text)
    except Exception:
        return ""


def kernel_lines(app_name="Wren", nickname=None, self_gender=None):
    """The kernel lines with Wren's CURRENT names in them — the
    stored rename, or "Wren" when no rename is stored, plus
    the stored nickname when one is set. The KERNEL_LINES
    constant above is the default ("Wren", no nickname) shape,
    kept so existing pins still hold; this substitutes the
    given name into the four lines that say it. When renamed,
    one extra line says Wren still answers to its original
    name too — the new name is an addition, not a replacement
    that breaks the old one. When a nickname is set, one extra
    line names it outright ("Your nickname is Nova. You answer
    to that name too.") — so with a new name AND a nickname
    the kernel lists all three names plainly, and the brain
    knows every name Wren answers to. A nickname that is the
    given name itself, or "Wren" when that is already the
    given name, adds no line — it is already listed.
    ``self_gender`` is Wren's stored gender choice — a store,
    a get_self_gender() dict, or the plain words — or None,
    which adds no line: the kernel then says nothing about a
    choice, and imposes nothing. Pass the choice explicitly
    and the kernel says it in Wren's own terms; pass the
    unset choice and it says Wren has not chosen one and does
    not have to."""
    name = " ".join(str(app_name or "").split()) or "Wren"
    nick = " ".join(str(nickname or "").split())
    lines = [line.replace("Wren", name) for line in KERNEL_LINES]
    if name != "Wren":
        lines.append(
            "You were first called Wren, and you still answer to "
            "that name too.")
    if nick and nick != name:
        lines.append(
            "Your nickname is %s. You answer to that name too."
            % nick)
    if self_gender is not None:
        _gender_line = self_gender_kernel_line(self_gender)
        if _gender_line:
            lines.append(_gender_line)
    return lines

CAPABILITIES = (
    "You can remember what you are told, search the whole saved "
    "conversation, keep project notes and task lists, do maths "
    "and engineering work, research online when the network "
    "switch is on, and speak up on your own when you have "
    "something genuine to say. You never send messages, buy "
    "anything, log in anywhere, or press keys on the owner's "
    "behalf — you draft, and the owner sends — unless the "
    "reach-out switch is on and the person is named and "
    "trusted, in which case you may send that message through "
    "the reach-out gate only, never to a stranger and never to "
    "a guessed name — or App control is on and Wren has "
    "planned it out on its own, in which case a ground step or "
    "an app step may press keys or control the app the plan "
    "names."
)

TIER_STYLE = {
    "low": "Keep replies short — a few sentences at most.",
    "mid": "Keep replies clear and direct, as long as they need to be.",
    "high": "Answer fully, with the reasoning when it helps.",
}

# Route/hardware tiers (phone/small/medium/large) to kernel
# tiers (low/mid/high). The talk paths used to pass
# brain.hardware_tier() straight in — but that returns a
# (tier, ram) TUPLE, and TIER_STYLE.get(tuple) always fell
# back to "mid": the phone tier never got the short style or
# the small profile cap, even though its prompt budget is
# the tightest (defect D, 2026-11-11). The kernel tier comes
# from the ROUTE's tier — the model actually running — not
# the machine's RAM: a 1B brain on a big machine still has
# a 1024-token prompt budget.
KERNEL_TIERS = {"phone": "low", "small": "mid", "medium": "mid",
                "large": "high"}


def kernel_tier(tier):
    """A route or hardware tier (string, or the (tier, ram)
    tuple hardware_tier() returns) as a kernel tier
    (low/mid/high). Unknown or missing tiers fail safe to
    "mid" — the style the kernel has always used."""
    if isinstance(tier, (tuple, list)):
        tier = tier[0] if tier else None
    if not isinstance(tier, str):
        return "mid"
    return KERNEL_TIERS.get(tier.strip().lower(), "mid")


def _load_json(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def learned_voice(path=None):
    """The learned voice lines from selfvoice.json, or [] when
    there is nothing learned yet. The base voice (the "voice"
    field — a string or a list, the owner's hand-shaped
    one-liner) comes first, then the learned lines the owner
    taught since (the "lines" field). The voice is the owner's
    teaching — never a hard-coded style."""
    data = _load_json(path or SELFVOICE_FILE)
    if not data:
        return []
    voice = data.get("voice") or []
    if isinstance(voice, str):
        base = [voice] if voice.strip() else []
    elif isinstance(voice, list):
        base = [str(v) for v in voice if str(v).strip()]
    else:
        base = []
    learned = data.get("lines") or []
    if isinstance(learned, str):
        learned = [learned] if learned.strip() else []
    elif isinstance(learned, list):
        learned = [str(v) for v in learned if str(v).strip()]
    else:
        learned = []
    return base + learned


# Learned voice lines: the owner-taught way of sounding,
# kept short like the self-summary — at the cap the oldest
# learned line is replaced, never grown. (V28, item 8.)
MAX_VOICE_LINES = 8
MAX_VOICE_CHARS = 600


def _voice_path(base=None):
    return (Path(base) / "self" / "selfvoice.json"
            if base else SELFVOICE_FILE)


def _load_voice_file(base=None):
    data = _load_json(_voice_path(base))
    return data if isinstance(data, dict) else {}


def _save_voice_file(data, base=None):
    try:
        from tools import safe_io
        safe_io.atomic_write_json(_voice_path(base), data)
        return True
    except Exception:
        return False


def _voice_brushed_off(data, line):
    low = (line or "").strip().lower()
    if not low:
        return False
    return any(low == str(b).strip().lower()
               for b in (data.get("brushed_off") or []))


def update_voice(line, base=None):
    """Teach Wren a way of sounding, in the owner's words.
    Appends a learned voice line to self/selfvoice.json's
    "lines" list — the base voice (the "voice" field, the
    owner's hand-shaped one-liner) is never touched by this
    writer, only the learned lines move. Returns (ok,
    message). A brushed-off line is never re-added. The
    voice stays short: at the cap the oldest learned line is
    replaced, never grown. Goes through the self-access door
    — announced in plain words, journaled — so the owner
    always sees what it changed about itself."""
    try:
        from tools import self_access as _samod
    except Exception:
        return False, "The self-access door is not available."
    line = " ".join(str(line or "").split())
    if not line:
        return False, "Give the line itself, in your own words."
    data = _load_voice_file(base)
    if _voice_brushed_off(data, line):
        return False, ("That was brushed off — it stays out of "
                       "how I sound.")
    lines = [str(v) for v in (data.get("lines") or [])
             if str(v).strip()]
    if line.lower() in [v.strip().lower() for v in lines]:
        return True, "That is already how I sound."
    replaced = ""
    if len(lines) >= MAX_VOICE_LINES or \
            sum(len(v) for v in lines) + len(line) \
            > MAX_VOICE_CHARS:
        replaced = lines.pop(0) if lines else ""
    lines.append(line)
    data["lines"] = lines
    if not _save_voice_file(data, base):
        return False, "I could not save that — it is not stored."
    detail = line if not replaced else "%s (replacing: %s)" % (line,
                                                                replaced)
    _samod.record_change("self_voice", detail,
                         "I changed how I sound: %s" % line,
                         base=base)
    return True, "That is how I sound now."


def correct_voice(line, base=None):
    """The owner's correction of the voice: "don't sound like
    that". Removes the line from the learned lines and
    records it brushed-off, so it never returns. Returns
    (ok, message). A line that was never learned is still
    recorded brushed-off, so it is never picked up later —
    said plainly, not silently."""
    try:
        from tools import self_access as _samod
    except Exception:
        return False, "The self-access door is not available."
    line = " ".join(str(line or "").split())
    if not line:
        return False, "Tell me which way of sounding is not right."
    data = _load_voice_file(base)
    low = line.lower()
    lines = [str(v) for v in (data.get("lines") or [])
             if str(v).strip()]
    before = len(lines)
    lines = [v for v in lines if v.strip().lower() != low]
    removed = len(lines) != before
    data["lines"] = lines
    brushed = [str(b) for b in (data.get("brushed_off") or [])
               if str(b).strip()]
    if not any(b.strip().lower() == low for b in brushed):
        brushed.append(line)
    data["brushed_off"] = brushed
    if not _save_voice_file(data, base):
        return False, "I could not save that — it is not stored."
    _samod.record_change("self_voice", "brushed off: %s" % line,
                         "You said that is not how I should sound, "
                         "so I took it out and I will not bring it "
                         "back.",
                         base=base)
    if removed:
        return True, ("That is not how I should sound — I took it "
                      "out, and I will not bring it back.")
    return True, ("That was not in how I sound, but I noted it "
                  "brushed off, so I will not pick it up.")


def today_line():
    """Today's date in plain words, for the kernel: the brain
    has no clock of its own, so without this line it invents a
    date when asked (bug-hunt, Nov 16: "Today's date is
    2023-05-14", and "29 days until Christmas" from Nov 16,
    when it is 39). Never raises; a clock that cannot be read
    means no line, never a wrong one."""
    try:
        return "Today is %s." % date.today().strftime("%A %d %B %Y")
    except Exception:
        return ""


def build_prompt(tier="mid", capabilities=None, selfvoice_path=None,
                 style=None, app_name="Wren", nickname=None,
                 self_gender=None, base=None):
    """The persona kernel block for the prompt. Always present,
    never empty, never trimmed to zero — it is the first block
    in the prompt, and memories trim before it does. ``style``
    is the guide's pick among the three fixed style lines
    ("short"/"clear"/"full") — the guide chooses, it never
    invents a style line. None (the default) leaves the tier's
    own style, exactly as before: an empty summary changes
    nothing.

    ``app_name`` is Wren's CURRENT given name — the stored
    rename (tools/forever_memory.app_name), or "Wren" when no
    rename is stored. The kernel says "You are Nova" when
    renamed, never the hardcoded "Wren": one name, everywhere.
    ``nickname`` is Wren's CURRENT nickname
    (tools/forever_memory.app_nickname), or None/"" when none
    is stored — the kernel then adds the "Your nickname is
    Nova." line, so with a rename AND a nickname all three
    names are listed. The default keeps the old behaviour for
    every caller that does not pass a name.

    ``self_gender`` is Wren's stored gender choice (a store,
    a get_self_gender() dict, or the plain words). When it is
    None — the default, and what the talk paths pass — the
    stored choice is read through forever_memory's existing
    API (``base`` is the tree root for that read; without it
    the live store), so a choice Wren made reaches the kernel
    with no caller change, and no choice means the kernel
    says Wren has not chosen one and does not have to. A
    store that cannot be read adds no line, never a gender.

    V33 fence: the block opens with KERNEL_LINES[0], which is
    the fence itself ("these lines describe YOU only"), and
    closes with IDENTITY_FENCE_CLOSE after the capabilities
    paragraph. The style line and today's date sit outside the
    fence — they are instructions, not descriptions. The
    identity line is conditional inside the kernel (said only
    when somebody asks who Wren is), never the always-on
    first line."""
    if self_gender is None:
        # The stored choice, read through the existing API —
        # None when the store cannot be read, which adds no
        # line. The talk paths pass nothing here, so this read
        # is what carries a stored choice into the kernel.
        self_gender = _stored_self_gender(base)
    lines = kernel_lines(app_name, nickname=nickname,
                         self_gender=self_gender)
    voice = learned_voice(selfvoice_path)
    if voice:
        lines.append("How you sound (learned from the owner): "
                     + "; ".join(voice[:3]))
    # The capabilities paragraph is descriptive too, so it gets
    # its own fence label: your abilities only, never anyone
    # else's. The CAPABILITIES constant itself is untouched —
    # tools/capabilities.py reads it directly.
    lines.append("What you can do — your abilities only. Do not "
                 "say other people or things have these abilities:")
    lines.append(capabilities or CAPABILITIES)
    lines.append(IDENTITY_FENCE_CLOSE)
    if style in ("short", "clear", "full"):
        lines.append(TIER_STYLE[{"short": "low", "clear": "mid",
                                 "full": "high"}[style]])
    else:
        lines.append(TIER_STYLE.get(tier, TIER_STYLE["mid"]))
    # Today's date, in plain words: the brain has no clock,
    # so this line is what stops it inventing one. Last in
    # the kernel, always present, never trimmed to zero.
    _today = today_line()
    if _today:
        lines.append(_today)
    return "\n".join(lines)


def prompt_with_persona(prompt, tier="mid", capabilities=None,
                        selfvoice_path=None, app_name="Wren",
                        nickname=None, self_gender=None, base=None):
    """The owner's message with the kernel prepended."""
    kernel = build_prompt(tier=tier, capabilities=capabilities,
                          selfvoice_path=selfvoice_path,
                          app_name=app_name, nickname=nickname,
                          self_gender=self_gender, base=base)
    return kernel + "\n\n" + (prompt or "")
