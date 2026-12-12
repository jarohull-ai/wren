"""Missing-file door (p4-02 fix, Nov 22, 2026) — "Read the file
called notes.txt" was answered "The file called notes.txt is
empty" though notes.txt does not exist. The 1B decide brain had
picked "reply" instead of the file action, and the brain invented
an answer for a file it never saw.

A turn that asks to read a named file that is not there is
answered here, deterministically, before the brain ever sees the
turn: "There is no file called notes.txt." Same shape as the
D19/D23 last-turn doors (tools/last_turn.py): forgiving matching
(politeness stripped, the name in the owner's own case), plain
replies, never raises.

The verdict is exactly the read path's verdict: the door reuses
tools/file_ops._find_file (library folders + workbench/projects/
runs under the tree, plus named paths), so it fires exactly when
the file action would answer "couldn't find", and never when the
file action would read the file or ask which of several matches.
When several files share the name the door itself asks which one
(the file action for a read cannot pick from a list on its own),
and never says "no file" for a file that is there.
A denied path (Wren's own code, a system file) does not fire —
the turn falls through to the file action, which refuses it in
its own words.

Boundaries, by design:
- Only READ turns fire ("read", "open", "show me", "what's in",
  "what does it say", "contents of"). A write, move, copy or
  delete of a file that is not there is legitimate (create it) or
  the file action's own answer — never this door.
- The name must be a file name: either the turn says "the file
  called/named X" (any bare name, even without an extension), or
  the name carries an extension from a short whitelist of real
  file extensions ("notes.txt"). A bare word with no extension
  and no "file called" never fires — "read my notes" is not a
  file read, and "what's in the box" is not about a file. The
  whitelist is deliberate: a version number ("v2.0") is not a
  file, and a door that fired on one would lie.
- "There is no file called X" means no file in Wren's file area:
  a bare name of an own-code file in a subdirectory (say
  "runner.py" for tools/runner.py) is outside that area, so the
  door answers as the file action would. A named path is checked
  as a path.
"""

import re

# The extensions a name must carry to count as a file name when
# the turn does not say "file called" — a whitelist, on purpose:
# a version number ("v2.0"), a decimal, or a stray word with a
# dot is not a file, and a door that fires on one would lie. A
# name with an extension outside this list simply falls through
# to the brain, as before — a missed door is the status quo, a
# false door is a lie.
_FILE_EXTS = frozenset((
    "txt", "md", "markdown", "pdf", "doc", "docx", "odt", "rtf",
    "csv", "tsv", "json", "jsonl", "xml", "yaml", "yml", "html",
    "htm", "log", "py", "js", "ts", "sh", "bat", "ps1", "java",
    "c", "cpp", "h", "cs", "go", "rs", "rb", "php", "sql", "db",
    "sqlite", "xls", "xlsx", "ppt", "pptx", "jpg", "jpeg", "png",
    "gif", "webp", "svg", "mp3", "wav", "ogg", "flac", "mp4",
    "mov", "avi", "mkv", "zip", "gz", "tar", "epub", "mobi",
    "tex", "ini", "cfg", "conf", "toml",
))

# A token ending in a dot-extension (the extension is captured
# so the whitelist can judge it).
_FILE_TOKEN_RE = re.compile(
    r"[\w\-./\\]+\.([A-Za-z0-9]{1,6})\b")

_READ_FILE_CALLED_RES = (
    # "read/open/show me the file called/named X"
    re.compile(r"^(?:read|open|show me) (?:the )?file "
               r"(?:called|named) (.+)$", re.I),
    # "what's/what is in the file called/named X"
    re.compile(r"^what(?:'s| is) in (?:the )?file "
               r"(?:called|named) (.+)$", re.I),
    # "contents of the file called/named X"
    re.compile(r"^contents of (?:the )?file "
               r"(?:called|named) (.+)$", re.I),
)

_READ_NAMED_RES = (
    # "read/open/show me X" — X must carry an extension.
    re.compile(r"^(?:read|open|show me) (.+)$", re.I),
    # "what's/what is in X" — X must carry an extension.
    re.compile(r"^what(?:'s| is) in (?:the )?(.+)$", re.I),
    # "what does X say" — X must carry an extension.
    re.compile(r"^what does (.+) say$", re.I),
    # "contents of X" — X must carry an extension.
    re.compile(r"^contents of (?:the )?(.+)$", re.I),
)


def _clean_name(name):
    """A captured name, tidied: quotes off, trailing punctuation
    off, a leading article off, whitespace collapsed. The
    owner's case is kept. Never raises."""
    try:
        name = (name or "").strip()
        name = name.strip("\"'").strip()
        name = re.sub(r"[.!?;:]+$", "", name).strip()
        low = name.lower()
        for art in ("the ", "a ", "an "):
            if low.startswith(art):
                name = name[len(art):].strip()
                break
        return " ".join(name.split())
    except Exception:
        return (name or "").strip()


def _name_up_to_token(tail):
    """The tail up to the end of its first filename-like token
    (an extension from the whitelist), with a leading article
    stripped — or None. The tail keeps its words before the
    token, so "my notes.txt" stays whole and "notes.txt and
    tell me what's in it" stops at the token. Never raises."""
    try:
        for m in _FILE_TOKEN_RE.finditer(tail or ""):
            if m.group(1).lower() in _FILE_EXTS:
                name = _clean_name(tail[:m.end()])
                return name or None
        return None
    except Exception:
        return None


def extract_file_read_name(text):
    """The file name a turn asks to read, or None when the turn
    is not a file read. Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        for pat in _READ_FILE_CALLED_RES:
            m = pat.search(stripped)
            if m:
                tail = _clean_name(m.group(1))
                if not tail:
                    return None
                # A filename in the tail wins over trailing
                # words ("notes.txt and tell me what's in it");
                # a bare name stands as-is ("report").
                token = _name_up_to_token(tail)
                return token if token else tail
        for pat in _READ_NAMED_RES:
            m = pat.search(stripped)
            if m:
                return _name_up_to_token(m.group(1))
        return None
    except Exception:
        return None


def is_file_read_request(text):
    """True when the turn asks to read a named file. Never
    raises."""
    try:
        return extract_file_read_name(text) is not None
    except Exception:
        return False


def handle_chat_turn(text, base=None):
    """A read of a named file that is not there: answered
    plainly ("There is no file called notes.txt."), no brain
    call. Returns the plain reply, or None when the turn is not
    a file read, when the file exists (the file action reads it),
    or when the path is denied (the file action refuses it).
    When several files share the name, the door asks which one
    ("I found 2 files called 'notes.txt' — which one?") instead
    of guessing and instead of saying "no file" for a file that
    is there — the owner answers with the full path, and the
    next turn reads it. Never raises."""
    try:
        name = extract_file_read_name(text)
        if not name:
            return None
        from tools import file_ops as _fo
        matches = _fo._find_file(name, base=base)
        if len(matches) == 1:
            return None
        if len(matches) > 1:
            return _fo._list_matches(name, matches)
        if _fo._denied_reply(name, base=base) is not None:
            return None
        return "There is no file called %s." % name
    except Exception:
        return None
