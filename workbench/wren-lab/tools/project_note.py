"""Current-project note for the Helper (project working memory).

One short note, kept as a plain markdown file in self/, says what
Wren is working on RIGHT NOW: the project, what it is, the decisions
already made (with their numbers), the open questions, and the other
projects (one line each, so the model knows they are separate things
and does not mix their numbers together).

The talk path reads this note at the start of every turn and puts it
in the prompt OUTSIDE the memory top-k count, so the model always
sees the current project even when retrieval pulls rows from another
one. The note is maintained by explicit commands (`project set` /
`project note` / `project question`) and by the separate extraction
pass (tools/note_extract.py): after the reply is shown, a short
constrained call on the smallest brain reads the owner's words +
the reply and emits NOTE: / QUESTION: / DONE: lines for what the
owner plainly stated — never guessed. As a secondary path, a
trailing NOTE: / QUESTION: / DONE: block in the reply itself is
also honoured (see extract_note_updates). Either way, when the
current project changes, the old one moves into "Other
projects" with its title and about-line intact, and when the owner
says the work is finished the project is put down the same way.

Pure Python, stdlib only. No network, no model calls. Genderless
language throughout.
"""

import re
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
PROJECTS_DIR = BASE / "projects"
NOTE_PATH = SELF_DIR / "current_project.md"

_DIGEST_IMPORTANCE = 85


def _parse_note(text):
    """Parse a note file into a dict. Missing sections come back empty."""
    note = {"slug": "", "title": "", "about": "",
            "decisions": [], "questions": [], "others": []}
    if not text:
        return note
    lines = text.splitlines()
    section = None
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("# Current project:"):
            note["slug"] = stripped[len("# Current project:"):].strip()
        elif stripped.startswith("Title:"):
            note["title"] = stripped[len("Title:"):].strip()
        elif stripped.startswith("About:"):
            note["about"] = stripped[len("About:"):].strip()
        elif stripped == "Decisions:":
            section = "decisions"
        elif stripped == "Open questions:":
            section = "questions"
        elif stripped == "Other projects:":
            section = "others"
        elif stripped.startswith("- ") and section in note:
            note[section].append(stripped[2:].strip())
        elif stripped.startswith("#") or not stripped:
            section = None
    return note


def _render_note(note):
    """Render a note dict back to the file format."""
    out = ["# Current project: %s" % (note.get("slug") or "",),
           "Title: %s" % note.get("title", ""),
           "About: %s" % note.get("about", ""),
           "", "Decisions:"]
    out += ["- %s" % d for d in note.get("decisions", [])]
    out += ["", "Open questions:"]
    out += ["- %s" % q for q in note.get("questions", [])]
    out += ["", "Other projects:"]
    out += ["- %s" % o for o in note.get("others", [])]
    return "\n".join(out) + "\n"


def load_note(path=None):
    """Read the current-project note. Returns a dict; empty when none."""
    path = Path(path) if path else NOTE_PATH
    try:
        return _parse_note(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError):
        return {"slug": "", "title": "", "about": "",
                "decisions": [], "questions": [], "others": []}


def project_names(path=None):
    """Titles of the current project and the other projects.

    For the history-search trigger (tools/history_search): a turn
    naming one of these is worth a look back through the saved
    conversation, even when it is not phrased as a question.
    Never raises — a missing note reads as no names.
    """
    try:
        note = load_note(path)
    except Exception:
        return []
    names = [note.get("title", "")]
    names += list(note.get("others", []) or [])
    return [n for n in names if (n or "").strip()]


def save_note(note, path=None):
    """Write the note dict to its file (creating self/ if needed)."""
    path = Path(path) if path else NOTE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_render_note(note), encoding="utf-8")
    return note


def current_slug(path=None):
    """The current project's slug, or "" when no project is set."""
    return load_note(path).get("slug", "") or ""


def set_current(slug, title, about="", path=None, projects_dir=None):
    """Make a project the current one. The old current project, if
    any and different, moves into "Other projects" with its title
    and about-line, so it is remembered as a separate project. The
    project's folder (projects/<slug>/, where the tracker keeps
    tasks, blueprints and needs files) is created if it is not
    there yet, so `project list` and the tracker agree the project
    exists from the moment it is set."""
    slug = (slug or "").strip()
    if not slug:
        raise ValueError("a project needs a slug")
    note = load_note(path)
    old_slug = note.get("slug", "")
    old_title = note.get("title", "")
    old_about = note.get("about", "")
    others = list(note.get("others", []))
    if old_slug and old_slug != slug:
        line = "%s: %s" % (old_slug, old_title or old_about or "")
        if line.strip(": ").strip() and line not in others:
            others.append(line)
    if old_slug == slug:
        # Same project again: keep its decisions and questions.
        note["title"] = title or note.get("title", "")
        note["about"] = about or note.get("about", "")
    else:
        note = {"slug": slug, "title": title or "", "about": about or "",
                "decisions": [], "questions": [], "others": others}
    save_note(note, path)
    base = Path(projects_dir) if projects_dir else PROJECTS_DIR
    try:
        (base / slug).mkdir(parents=True, exist_ok=True)
    except OSError:
        pass  # the note is saved; a missing folder is not fatal
    return note


def add_decision(text, path=None):
    """Add one settled decision (with its numbers) to the current
    project. Raises ValueError when no project is set."""
    note = load_note(path)
    if not note.get("slug"):
        raise ValueError("no current project — set one first "
                         "(project set <slug> <title>)")
    text = (text or "").strip()
    if text and text not in note["decisions"]:
        note["decisions"].append(text)
        save_note(note, path)
    return note


def add_question(text, path=None):
    """Add one open question to the current project."""
    note = load_note(path)
    if not note.get("slug"):
        raise ValueError("no current project — set one first "
                         "(project set <slug> <title>)")
    text = (text or "").strip()
    if text and text not in note["questions"]:
        note["questions"].append(text)
        save_note(note, path)
    return note


def clear_current(path=None):
    """Clear the current project (it moves into "Other projects")."""
    note = load_note(path)
    if not note.get("slug"):
        return note
    others = list(note.get("others", []))
    line = "%s: %s" % (note["slug"],
                       note.get("title") or note.get("about") or "")
    if line not in others:
        others.append(line)
    empty = {"slug": "", "title": "", "about": "",
             "decisions": [], "questions": [], "others": others}
    save_note(empty, path)
    return empty


def list_projects(projects_dir=None):
    """Slugs of the project folders on disk (the tracker uses
    projects/<slug>/ for tasks, blueprints and needs files)."""
    base = Path(projects_dir) if projects_dir else PROJECTS_DIR
    try:
        return sorted(p.name for p in base.iterdir() if p.is_dir())
    except (FileNotFoundError, OSError):
        return []


# The project-note cap for the phone tier (defect D,
# 2026-11-11): the note is ~1,190 chars on its own — ~297
# tokens — and on the 1B tier (1024-token prompt budget) a
# full note plus the kernel leaves no room for even one
# memory row. The cap keeps the header, the project, the
# about line and the first decisions — the note stays in
# context, just shorter. Larger tiers pass no cap and see
# the whole note, as before.
PROJECT_NOTE_PHONE_CHARS = 600


def format_for_prompt(path=None, max_chars=None):
    """The note as a prompt block, or "" when no project is set.
    The "do not mix" line is the point: other projects are named
    as separate, so their numbers stay out of this one. This is
    context only — keeping the note current is the extraction
    pass's job (tools/note_extract.py), not the main prompt's:
    the main reply is never told to emit NOTE: lines and never
    constrained, so large and small brains alike answer exactly
    as they always have. The first line labels the whole block
    as background: without it the model treated the note's open
    questions as the question it was just asked (Turn A, 2026-
    11-09 — a statement message left the note's question as the
    only question in context, and it answered that instead).
    max_chars caps the block to whole lines only — never split
    mid-sentence — like the pinned-profile cap; None means the
    whole note."""
    note = load_note(path)
    if not note.get("slug"):
        return ""
    lines = ["Background about the current project — answer the "
             "owner's message below, not the open questions listed "
             "here, unless the owner asks about them.",
             "Current project: %s (%s)"
             % (note.get("title") or note["slug"], note["slug"])]
    if note.get("about"):
        lines.append("About: %s" % note["about"])
    if note.get("decisions"):
        lines.append("Decisions so far:")
        lines += ["- %s" % d for d in note["decisions"]]
    if note.get("questions"):
        lines.append("Open questions:")
        lines += ["- %s" % q for q in note["questions"]]
    if note.get("others"):
        lines.append("Other projects (separate — do not mix their "
                     "numbers or facts into this one):")
        lines += ["- %s" % o for o in note["others"]]
    if max_chars is not None:
        kept = []
        used = 0
        for line in lines:
            if kept and used + len(line) + 1 > max_chars:
                break
            kept.append(line)
            used += len(line) + 1
        lines = kept
    return "\n".join(lines)


def with_project_context(prompt, path=None, max_chars=None):
    """Prepend the current-project note to a prompt, or return the
    prompt unchanged when no project is set. The note sits OUTSIDE
    the memory top-k count: it is always in context. max_chars
    caps the note to whole lines (see format_for_prompt) — the
    talk paths pass the phone-tier cap on the 1B tier only."""
    note_text = format_for_prompt(path, max_chars=max_chars)
    if not note_text:
        return prompt
    return note_text + "\n\n" + prompt


# --- Automatic note updates (V10): the brain keeps its own note --
# The talk path runs a separate extraction pass after the reply
# (tools/note_extract.py): a short constrained call on the
# smallest brain reads the owner's words + the reply and emits
# NOTE: / QUESTION: / DONE: lines for anything new the owner
# plainly stated. As a secondary path, a trailing NOTE: /
# QUESTION: / DONE: block in the reply itself is also honoured
# (extract_note_updates). The code below is the only thing that
# ever writes those lines into the note, and it is deliberately
# suspicious: a line is written ONLY when its words come from
# the owner's own message (the grounding check). A line the
# brain invented — numbers, parts, lessons the owner never gave
# — is dropped silently, never written. That is the owner's
# rule: only what was plainly said.

_STOPWORDS = frozenset(
    "a an the and or of to in on for it is are was were be been "
    "with that this these those i you he she we they me him her "
    "us them my your his its our their at by from as so but not "
    "no do does did have has had should would could will can "
    "about how what when where why which who all more very just "
    "up down out off over under into than then there here if "
    "am an".split())

_NOTE_RE = re.compile(r"^(NOTE|QUESTION|DONE):\s*(.+?)\s*$",
                      re.IGNORECASE | re.DOTALL)

# An embedded marker inside the text means two lines got glued
# into one (both brains do this when the output runs long — the
# 8B glued worse than the 3B on Turn A, so a bigger model does
# not fix it): the grammar allows only one marker per line, so
# the text ends at the first embedded marker and the rest is
# dropped, never written — a glued "DONE: The project is
# finished." must never ride in on a NOTE: line. The marker
# must be followed by a capital letter: a mid-sentence
# "note: use plywood" (lowercase) is ordinary prose, not a
# glued line, and must not cut the text.
_EMBEDDED_MARKER_RE = re.compile(
    r"\s+(?i:NOTE|QUESTION|DONE):\s+(?=[A-Z])")

# A line that only reports the conversation itself is not a
# project fact, however grounded it looks — the extraction
# brains write these ("The owner stated to remember the test
# story details.", "The owner asked about the person collecting
# odd-colored things by the sea.") and the prompt alone does
# not stop them (proven twice in talk turns, 2026-11-09: the
# words ARE in the owner's message, so grounding passes them).
# The frame is always "the owner / wren + a conversation verb"
# at the start of the line. Real decisions never start that
# way — they state the fact plainly ("Use exterior plywood…").
# "Decided" is deliberately NOT in the list: "The owner decided
# to use plywood" is a real decision, not a report of the talk.
# "Wants" is deliberately NOT in the list either: "The owner
# wants the walls blue" is a real preference. A dropped framed
# line loses nothing the memory rows do not already hold — the
# owner's own words stay stored there.
_META_LINE_RE = re.compile(
    r"(?i)^\s*(?:the\s+owner|wren)\s+"
    r"(?:asked|stated|said|told|mentioned|remembered|noted|"
    r"answered|suggested|is\s+asking|is\s+saying)\b")

# A note line longer than this is not a note, it is a paragraph —
# never written, however grounded it looks.
_MAX_NOTE_CHARS = 200


def _content_words(text):
    """Lowercase words that carry meaning: numbers kept (a
    decision's numbers matter), stopwords dropped."""
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return [w for w in words if w not in _STOPWORDS]


def _project_words(note):
    """Content words of the project itself (title + about): the
    vocabulary a note line must touch to count as about THIS
    project (see _about_project below)."""
    words = _content_words(note.get("title", ""))
    words += _content_words(note.get("about", ""))
    return set(words)


def _about_project(line_text, owner_text, note):
    """Is this note line about the current project? Either the
    line itself names the project (shares a content word with the
    title/about) or the owner's message did (the turn was about
    the project, so its grounded lines count). Without this, the
    extraction files anything the owner said — a fact about a
    friend ("Sam likes blueberry bread") lands in the coop note
    as a coop decision (found live on the PC build, 2026-11-09:
    the extraction prompt says "only about THIS project" and the
    brain filed it anyway — the prompt alone does not hold). A
    bare decision that names neither the project nor the turn
    ("Use plywood." with no "coop" anywhere) is dropped by this
    guard — a real decision lost from the NOTE, not from memory
    or chat, and the owner can always file it explicitly
    ("project note ..."). The note stays clean; nothing is lost
    from the record."""
    project = _project_words(note)
    if not project:
        return True
    if set(_content_words(line_text)) & project:
        return True
    return bool(set(_content_words(owner_text)) & project)


def _grounded(note_text, owner_text, min_overlap=0.5):
    """Is this note line grounded in what the owner actually said?
    At least half its content words must appear in the owner's
    message, and at least two of them (a one-word overlap proves
    nothing). A fully grounded short line passes on overlap 1.0."""
    note_words = _content_words(note_text)
    if len(note_words) < 2 or len(note_text) > _MAX_NOTE_CHARS:
        return False
    owner_words = set(_content_words(owner_text))
    shared = [w for w in note_words if w in owner_words]
    if len(shared) < 2:
        return False
    return len(shared) / len(note_words) >= min_overlap


def parse_note_line(line):
    """One NOTE: / QUESTION: / DONE: line -> (kind, text), or None
    when the line is not one. Shared by the trailing-block parser
    and the extraction pass, so both read the same shape."""
    m = _NOTE_RE.match((line or "").strip())
    if not m:
        return None
    tag = m.group(1).upper()
    kind = ("decision" if tag == "NOTE"
            else "question" if tag == "QUESTION" else "done")
    text = m.group(2).strip()
    # A line that STARTS with a second marker is malformed
    # output, not an update — drop it rather than store
    # "QUESTION: ..." as a decision.
    if re.match(r"(?i:NOTE|QUESTION|DONE):", text):
        return None
    # Cut at the first glued-in marker (see above).
    cut = _EMBEDDED_MARKER_RE.search(text)
    if cut:
        text = text[:cut.start()].strip()
    if not text:
        return None
    # A line that only reports the conversation is not a project
    # fact — drop it, however grounded it looks (see above).
    if _META_LINE_RE.match(text):
        return None
    return kind, text


def extract_note_updates(owner_text, reply_text):
    """Split trailing NOTE: / QUESTION: / DONE: lines off a reply
    and keep only the grounded ones. Returns (clean_reply,
    updates) where updates is a list of ("decision" | "question"
    | "done", text) in the order they appeared. DONE means the
    owner said this project is finished — the note is put down,
    not added to. Only the trailing block counts — a NOTE: line
    in the middle of the reply is prose, not an update. When
    stripping the block would leave the reply empty, the original
    reply comes back untouched and nothing is updated."""
    lines = (reply_text or "").splitlines()
    updates = []
    end = len(lines)
    while end > 0:
        parsed = parse_note_line(lines[end - 1])
        if not parsed:
            break
        updates.append(parsed)
        end -= 1
    if not updates:
        return reply_text, []
    clean = "\n".join(lines[:end]).rstrip()
    if not clean.strip():
        return reply_text, []
    updates.reverse()
    kept = [(kind, text) for kind, text in updates
            if _grounded(text, owner_text)]
    return clean, kept


_FINISH_WORDS = frozenset(
    ("finished", "done", "complete", "completed", "wrapped"))


def _says_finished(owner_text):
    """Did the owner's own words say the work is finished?
    Word-boundary match, so "done" matches "we're done" but
    not "undone". "All done" is two words; "done" alone covers
    it. This guards the destructive half of the note update:
    a DONE: line only puts the project down when the owner
    said so themself."""
    words = set(re.findall(r"[a-z]+", (owner_text or "").lower()))
    return bool(words & _FINISH_WORDS)


def write_note_updates(owner_text, updates, path=None):
    """Ground a parsed list of ("decision" | "question" | "done",
    text) updates against the owner's own words and write the
    grounded ones into the current project's note. A "done"
    update puts the project down: the current project moves
    into "Other projects" (nothing is deleted, it can be picked
    back up) — and because that is destructive, it applies ONLY
    when the owner's own words say the work is finished
    ("finished", "done", "complete", "all done" and the like);
    a DONE: line without that in the owner's message is dropped,
    however grounded it looks. Updates are applied in the order
    they appeared, so a decision written just before a DONE: is
    recorded first, and a line repeated in the same batch is
    confirmed once. Returns the list of ("decision" |
    "question" | "done", text) actually applied. Never raises
    and never writes when no project is set — a talk turn must
    never break because the note could not be updated."""
    try:
        if not current_slug(path):
            return []
        note = load_note(path)
        written = []
        for kind, text in updates or []:
            try:
                if (kind, text) in written:
                    continue
                if not _grounded(text, owner_text):
                    continue
                if not _about_project(text, owner_text, note):
                    continue
                if kind == "done" and not _says_finished(owner_text):
                    continue
                if kind == "decision":
                    add_decision(text, path)
                elif kind == "question":
                    add_question(text, path)
                else:
                    clear_current(path)
                written.append((kind, text))
            except (ValueError, OSError):
                continue
        return written
    except Exception:
        return []


def apply_note_updates(owner_text, reply_text, path=None):
    """Extract the grounded updates from a reply and write them
    into the current project's note. A "done" update puts the
    project down: the current project moves into "Other
    projects" (nothing is deleted, it can be picked back up).
    Updates are applied in the order they appeared, so a
    decision written just before a DONE: is recorded first.
    Returns (clean_reply, written) where written is the list of
    ("decision" | "question" | "done", text) actually applied.
    Never raises and never writes when no project is set — a
    talk turn must never break because the note could not be
    updated."""
    try:
        if not current_slug(path):
            return reply_text, []
        clean, updates = extract_note_updates(owner_text, reply_text)
        written = write_note_updates(owner_text, updates, path)
        return clean, written
    except Exception:
        return reply_text, []
