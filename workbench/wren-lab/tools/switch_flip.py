"""Flip a switch in chat (Nov 15, 2026, Stage 2) — "turn on
voice", "turn off the avatar", "turn the avatar on",
"switch on app control", "is voice on?".

Both word orders work: "turn on X" and "turn X on" — a real
owner says both, and the second order used to fall through to
the brain, which rambled instead of flipping (bug-hunt,
Nov 16: "turn the avatar on" left the avatar off).

The switch is matched by its name: the label (before any
parenthetical), the label with hyphens as spaces, or the key
with underscores as spaces — longest match wins, so "voice
separation" beats "voice". An explicitly named switch always
wins over a guess, and a turn that names no switch gets a
plain "I don't know a switch called that", never a guessed
flip.

Never flippable in chat, whatever she says:
- master: flipping it off by chat would stop Wren
  mid-sentence; it lives on the Switches tab (and the CLI).
- memory_write / memory_recall: memory is always on, no
  switches (Bunny, Nov 11) — the GUI still lists them, but
  chat cannot flip them.
There is no permission-gate switch to flip: the permission
gate (tools/permissions.py) is not a switch at all, and no
chat turn can touch it.

The flip goes through gui/switches_info.set_switch — the
same flip the GUI and the CLI use, so the three can never
disagree — and the value is read back afterwards, so the
reply says what actually happened, not what was asked for.
"Unattended access" flips when she says so (that is her
explicit say-so, the same as tapping the switch), and the
reply carries the caution out loud.

Stdlib only, except the lazy gui.switches_info import (the
same pattern tools/capabilities.py already uses). Never
raises.
"""

import re
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

# key -> the plain reason it can never be flipped in chat.
_NEVER = {
    "master": ("The master switch lives on the Switches tab "
               "— I won't flip it from chat, or I'd stop "
               "mid-sentence."),
    "memory_write": ("Memory is always on — there's no switch "
                     "for that, so there's nothing to flip."),
    "memory_recall": ("Memory is always on — there's no switch "
                      "for that, so there's nothing to flip."),
}

_FLIP_RE = re.compile(
    r"\b(?:turn|switch)\s+(on|off)\b|\b(enable|disable)\b", re.I)
# The name BEFORE the on/off word: "turn the avatar on",
# "switch the voice off", "turn avatar motion on". The first
# pattern only matches "turn on X"; without this one the
# second order fell through to the brain, which answered
# instead of flipping (bug-hunt, Nov 16). Anchored at the
# end, so "turn the avatar on and the voice off" does not
# half-match — one flip per turn, like the first pattern.
_FLIP_AFTER_RE = re.compile(
    r"\b(?:turn|switch)\s+(.+?)\s+(on|off)\b\s*[?.!]*\s*$", re.I)
_STATUS_RE = re.compile(
    r"^\s*is\s+(.+?)\s+(on|off)\s*\??\s*$", re.I)
def _switch_entries():
    """[(key, label)] from gui/switches_info.SWITCHES, or []
    when the GUI list cannot be read. Never raises."""
    try:
        from gui import switches_info
        out = []
        for e in getattr(switches_info, "SWITCHES", ()):
            if isinstance(e, dict) and e.get("key") \
                    and e.get("label"):
                out.append((e["key"], e["label"]))
        return out
    except Exception:
        return []


def _match_names(key, label):
    """The names a switch answers to: the label before any
    parenthetical, that with hyphens as spaces, the key with
    underscores as spaces, and the full label. Never raises."""
    try:
        names = set()
        short = (label or "").split(" (")[0].strip()
        if short:
            names.add(short.lower())
            names.add(short.lower().replace("-", " "))
        names.add((key or "").replace("_", " ").strip().lower())
        if label:
            names.add(label.lower())
        return {n for n in names if n}
    except Exception:
        return set()


def _find_switch(name_text):
    """The (key, label) a name text means, or (None, None)
    when it names no switch. Longest name wins. Never
    raises."""
    try:
        from tools import phrase_match as _pm
        entries = _switch_entries()
        if not entries or not (name_text or "").strip():
            return None, None
        by_name = {}
        for key, label in entries:
            for name in _match_names(key, label):
                by_name.setdefault(name, []).append((key, label))
        found = _pm.find_phrase(
            name_text, sorted(by_name, key=lambda n: -len(n)),
            single_word="anywhere")
        if found is None:
            return None, None
        keys = by_name[found[0]]
        if len(keys) == 1:
            return keys[0]
        # Two switches answer to the same name — ask, never
        # guess. (No such collision exists today; this is the
        # honest shape if one ever appears.)
        return ("__ambiguous__",
                ", ".join(k for k, _l in keys))
    except Exception:
        return None, None


def _near_switch_name(name_text):
    """True when the name is within a garble of a real switch
    name (distance 1 or 2) — the fuzzy fallback should get
    the turn, not a flat no. Never raises."""
    try:
        from tools import phrase_match as _pm
        names = set()
        for key, label in _switch_entries():
            names |= _match_names(key, label)
        if not names or not (name_text or "").strip():
            return False
        return _pm.find_phrase_fuzzy(
            name_text, sorted(names), topic_guard=False) \
            is not None
    except Exception:
        return False


def _short_label(label):
    """The label as a name: before any parenthetical or
    em-dash tail ("Unattended access", "Voice"). Never
    raises."""
    try:
        return (label or "").split(" (")[0].split(" — ")[0].strip() \
            or (label or "")
    except Exception:
        return label or ""


def _switches_path(base=None, switches_path=None):
    if switches_path:
        return str(switches_path)
    if base:
        return str(Path(base) / "self" / "switches.json")
    return None


def _read_value(key, base=None, switches_path=None):
    try:
        from gui import switches_info
        path = _switches_path(base, switches_path)
        states = switches_info.read_switches(path)
        return bool(states.get(key))
    except Exception:
        return None


def _flip(key, value, base=None, switches_path=None):
    """Flip one switch and read it back. Returns
    (ok, note): ``note`` is the plain reason on failure, or the
    bundling announcement on success ("" when nothing else
    changed). Never raises."""
    try:
        from gui import switches_info
        path = _switches_path(base, switches_path)
        ok, msg = switches_info.set_switch(key, value,
                                           switches_path=path)
        if not ok:
            return False, msg or "That switch could not be flipped."
        back = _read_value(key, base=base,
                           switches_path=switches_path)
        if back is not None and back != bool(value):
            return False, ("The switch did not stay flipped — "
                           "nothing changed.")
        return True, msg or ""
    except Exception:
        return False, ("That switch could not be flipped — "
                       "nothing changed.")


def handle_chat_turn(text, switches=None, base=None,
                     switches_path=None):
    """A switch-flip or switch-status ask in chat. Returns
    the reply string, or None when the turn is not one.
    Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        # "is voice on?" — a status ask, not a flip.
        m = _STATUS_RE.match(stripped)
        if m:
            name_text = m.group(1).strip()
            key, label = _find_switch(name_text)
            if key is None:
                return ("I don't know a switch called %r — say "
                        "'what can you do' to see the switches."
                        % name_text)
            if key == "__ambiguous__":
                return ("That name could mean %s — which one?"
                        % label)
            value = _read_value(key, base=base,
                                switches_path=switches_path)
            if value is None:
                return ("I could not read that switch right now.")
            return "%s is %s." % (
                _short_label(label), "on" if value else "off")
        # "turn on X" / "switch off X" / "enable X" / "disable X",
        # and the other order: "turn X on" / "switch X off".
        m = _FLIP_RE.search(stripped)
        after = None
        if m is None:
            after = _FLIP_AFTER_RE.search(stripped)
            m = after
        if m is None:
            return None
        if _pm.negated_before(stripped, m.start()):
            return None
        if after is not None:
            word = after.group(2).lower()
            value = word == "on"
            name_text = after.group(1).strip(" \t,;:.").strip()
            # Two flips in one turn ("turn the voice on and the
            # avatar off") would half-match the last switch —
            # a name holding an on/off word of its own is not
            # one switch, so leave it to the brain.
            if re.search(r"\b(?:on|off)\b", name_text, re.I):
                return None
        else:
            word = (m.group(1) or m.group(2) or "").lower()
            value = word in ("on", "enable")
            name_text = stripped[m.end():].strip(" \t,;:.").strip()
        if not name_text:
            return ("Which switch? Say 'turn on' and the switch "
                    "name — 'turn on voice', for example.")
        key, label = _find_switch(name_text)
        if key is None:
            # A near-miss ("voic" for "voice") is the fuzzy
            # fallback's job — fall through so it can correct
            # the name or ask first, instead of answering a
            # garbled name with a flat no. A clearly different
            # name gets the plain no here, never a guess.
            if _near_switch_name(name_text):
                return None
            return ("I don't know a switch called %r — say "
                    "'what can you do' to see the switches."
                    % name_text)
        if key == "__ambiguous__":
            return ("That name could mean %s — which one?"
                    % label)
        if key in _NEVER:
            return _NEVER[key]
        current = _read_value(key, base=base,
                              switches_path=switches_path)
        if current is not None and current == value:
            return ("%s is already %s."
                    % (_short_label(label),
                       "on" if value else "off"))
        ok, note = _flip(key, value, base=base,
                         switches_path=switches_path)
        if not ok:
            return note
        # The bundling announcement already names the flipped
        # switch and its state — it IS the reply when anything
        # cascaded; otherwise the plain line.
        reply = note or "%s is now %s." % (
            _short_label(label), "on" if value else "off")
        if key == "unattended" and value:
            reply += (" Unattended access is on — I will make "
                      "decisions without asking you. Say 'turn "
                      "off unattended access' any time to stop "
                      "that.")
        return reply
    except Exception:
        return None
