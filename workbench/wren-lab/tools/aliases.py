"""The owner's own words for things (Nov 15, 2026) — a
learned-phrasings store, checked BEFORE the generic doors.

When the owner teaches a phrasing ("no, when I say 'give
me some peace' I mean stay quiet"), it is stored as DATA,
never as a weight change: {phrase -> canonical command}.
Next time she says the phrase, the turn is rewritten to
the canonical command and run through the ordinary doors
— so a taught phrase acts exactly like the command it
means, with the same guards. This is the Home Assistant
alias / Snips slot-injection pattern: the alias table is
consulted first, the generic models never see the phrase.

Rules:
- Only what she actually said, taught in an explicit
  teaching turn ("when I say X I mean Y", "X means Y").
  Nothing is guessed, nothing is inferred from chat.
- The meaning must itself look like something Wren can
  do (it must start like a command); otherwise the turn
  is ordinary chat and the door stays silent — "it means
  a lot to me" never becomes an alias.
- Plain-words editable: "what phrases have I taught you"
  lists them; "forget the phrase '...'" removes one.
- A fuzzy confirm the owner affirms ("Did you mean
  'talk more'?" — "yes") is also learned here, as an
  alias from the heard words to the canonical command,
  so the garble matches exactly next time.
- Negation and topic guards apply at USE time, through
  the same find_phrase the doors use: "don't give me
  some peace" never rewrites, and "give me some peace
  about the fence" stays chat.

Store: self/aliases.json — a plain JSON list the owner
can read and edit by hand. Stdlib only. Never raises.
"""

import json
import re
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
ALIASES_FILE = SELF_DIR / "aliases.json"

_TEACH_RE = re.compile(
    r"^(?:no\s*,\s*)?when i say\s+(.+?)\s+i mean\s+(.+)$", re.I)
_MEANS_RE = re.compile(r"^(.+?)\s+means\s+(.+)$", re.I)
_LIST_PHRASES = (
    "what phrases have i taught you",
    "what are my phrases",
    "list my phrases",
    "show my phrases",
    "what are my own words",
)
_FORGET_RE = re.compile(
    r"^(?:forget|remove|delete)\s+the phrase\s+[\"']?(.+?)[\"']?$",
    re.I)
_STOP_USING_RE = re.compile(
    r"^stop using\s+[\"'](.+?)[\"']$", re.I)


def _path(base=None):
    if base:
        return Path(base) / "self" / "aliases.json"
    return ALIASES_FILE


def _norm(phrase):
    from tools import phrase_match as _pm
    return _pm.normalize(phrase or "")


def load_aliases(base=None):
    """The alias list [{phrase, canonical, source, uses,
    taught_at}]; [] when the file is missing or corrupt.
    Never raises."""
    try:
        data = json.loads(_path(base).read_text(encoding="utf-8"))
        rows = data.get("aliases") if isinstance(data, dict) \
            else None
        if not isinstance(rows, list):
            return []
        out = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            phrase = _norm(row.get("phrase"))
            canonical = (row.get("canonical") or "").strip()
            if phrase and canonical:
                out.append({"phrase": phrase,
                            "canonical": canonical,
                            "source": row.get("source") or "owner",
                            "uses": int(row.get("uses") or 0),
                            "taught_at": row.get("taught_at") or 0})
        return out
    except Exception:
        return []


def _save(rows, base=None):
    try:
        p = _path(base)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"aliases": rows}, indent=2),
                       encoding="utf-8")
        tmp.replace(p)
        return True
    except Exception:
        return False


def learn_alias(phrase, canonical, source="owner", base=None):
    """Store phrase -> canonical. Returns (ok, reply):
    the confirmation echo ("Got it — ... I'll remember
    that.") on success, so the owner can correct the scope.
    Never raises."""
    try:
        phrase_n = _norm(phrase)
        canonical = (canonical or "").strip()
        if not phrase_n or not canonical:
            return False, ""
        rows = load_aliases(base=base)
        for row in rows:
            if row["phrase"] == phrase_n:
                row["canonical"] = canonical
                row["source"] = source or row["source"]
                _save(rows, base=base)
                return True, ("Got it — %r means %r now. "
                              "I'll remember that."
                              % (phrase_n, canonical))
        rows.append({"phrase": phrase_n, "canonical": canonical,
                     "source": source or "owner", "uses": 0,
                     "taught_at": time.time()})
        _save(rows, base=base)
        return True, ("Got it — when you say %r, I'll take it "
                      "to mean %r. I'll remember that."
                      % (phrase_n, canonical))
    except Exception:
        return False, ""


def forget_alias(phrase, base=None):
    """Remove one alias. Returns (removed, reply).
    Never raises."""
    try:
        phrase_n = _norm(phrase)
        rows = load_aliases(base=base)
        kept = [r for r in rows if r["phrase"] != phrase_n]
        if len(kept) == len(rows):
            return False, ("I don't have a phrase %r taught — "
                           "nothing to forget." % phrase_n)
        _save(kept, base=base)
        return True, ("Okay — %r is forgotten. It won't mean "
                      "anything special any more." % phrase_n)
    except Exception:
        return False, ""


def lookup_alias(text, base=None):
    """The alias a turn contains, if any: (canonical,
    phrase) — with the negation and topic guards of the
    ordinary matcher. None when the turn holds no taught
    phrase, or holds it negated / as a topic. Never raises."""
    try:
        from tools import phrase_match as _pm
        rows = load_aliases(base=base)
        if not rows or not (text or "").strip():
            return None
        phrases = [r["phrase"] for r in rows]
        found = _pm.find_phrase(text, phrases, topic_guard=True)
        if found is None:
            return None
        phrase = found[0]
        for row in rows:
            if row["phrase"] == phrase:
                return row["canonical"], phrase
        return None
    except Exception:
        return None


def _strip_quotes(s):
    s = (s or "").strip()
    if len(s) >= 2 and s[0] in "\"'" and s[-1] == s[0]:
        return s[1:-1].strip()
    return s


def handle_chat_turn(text, base=None):
    """The teaching door: "when I say X I mean Y",
    "X means Y", list, forget. Returns the reply string,
    or None when the turn is not a teaching turn. The
    meaning must look like a command, or the turn is left
    alone as ordinary chat. Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        low = stripped.lower()
        if _pm.match_exact(text, _LIST_PHRASES):
            rows = load_aliases(base=base)
            if not rows:
                return ("You haven't taught me any of your own "
                        "words yet — say \"when I say ... I mean "
                        "...\" and I'll remember it.")
            lines = ["Your own words that I've learned:"]
            for row in rows:
                lines.append("- %r means %r"
                             % (row["phrase"], row["canonical"]))
            return "\n".join(lines)
        m = _FORGET_RE.match(stripped) or \
            _STOP_USING_RE.match(stripped)
        if m:
            _removed, reply = forget_alias(
                _strip_quotes(m.group(1)), base=base)
            return reply
        m = _TEACH_RE.match(stripped)
        if m:
            phrase = _strip_quotes(m.group(1))
            meaning = m.group(2).strip().strip("\"'")
        else:
            m = _MEANS_RE.match(stripped)
            if not m:
                return None
            phrase = _strip_quotes(m.group(1))
            meaning = m.group(2).strip().strip("\"'")
        if not phrase or not meaning:
            return None
        # The meaning must be something Wren can do — a
        # leading command word. Otherwise this is chat
        # ("it means a lot to me"), not teaching.
        if not _pm.looks_like_command(meaning):
            return None
        _ok, reply = learn_alias(phrase, meaning, base=base)
        return reply or None
    except Exception:
        return None
