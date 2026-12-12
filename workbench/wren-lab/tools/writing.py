"""Long-form writing — stage 1: the writing job (Wren PC).

Bunny asked Wren to write things: an article making certain
points she asks for, and eventually a whole paper or book.
Research note #33 proved the shape: one-shot writing drifts
past ~1,000-1,500 words even for the biggest models, so the
fix is outline first -> one section at a time from a short
brief -> stitch -> check. A section of 150-300 words fits
inside one generation leg at every size we have (1B: 512
tokens reserve, 3B: 512, 8B: 1,024), so the section is the
unit that fits the small models — the piece is assembled
from units, and the assembly is code, not model magic.

A writing job IS a steps-engine job in shape: the outline
is the plan (shown first, nothing runs until she says go),
one step per section, a stitch step, a check step, state
saved to disk after EVERY step, and a half-finished job
waits for "carry on". But it is NOT run by
``steps_engine.run_job`` itself, and its jobs do NOT live in
``self/steps_jobs/`` — three deliberate reasons, written
here so nobody "fixes" them away:

1. ``run_job`` gates on the automation switch. Writing is an
   owner-asked capability, like reply drafting — it runs when
   asked, it needs no switch. (Master OFF
   still blocks it: nothing is written then. The files switch
   OFF blocks it too, because the draft is a file.)
2. ``run_job`` caps a task at 10 steps. A book is more than
   10 steps. The writing runner has no step budget — the
   outline is the budget, and the owner approved it.
3. The automation poll loop picks jobs up out of
   ``self/steps_jobs/`` and runs them through the generic
   task executor, which would run "Write section 3" as a
   generic task step. Writing jobs live in
   ``self/writing_jobs/`` so the loop never sees them.

The shape is hierarchical from the start so a book is the
same job with more levels: parts -> chapters -> sections,
the outline kept throughout. Stage 1 builds the article
path; the book levels are in the structure (the outline is
a tree, the runner flattens its leaves in order, the draft
renders headings by depth), not bolted on later.

Honesty lines (stage 1):
- A section brief with no sourced facts is written as
  opinion/argument only, and labelled that way. In this
  build NO section has sourced facts yet — Ask-my-files fact
  lookup lands in a section brief in stage 2, and the
  ``sourced`` flag per section already exists for it.
- The draft file carries a header saying which parts are
  sourced and which are not, and the check report lists
  every owner point that did not make it into the draft.
- An invented fact is never presented as fact: section
  briefs forbid adding facts, dates, numbers, or quotes
  that were not given, and the draft says plainly what is
  unsourced. The check step in this build is the
  deterministic points checklist + the opinion-only list;
  contradiction scanning and claim extraction are stage 2.
- The stitch is deterministic in stage 1 (join in order,
  cut duplicated paragraphs): a model stitch pass cannot
  fit a whole article inside a small tier's prompt budget,
  so the model transition pass waits for stage 2, when the
  checker exists to read the result.

Stdlib + the pieces already in the tree. Never raises out
of the chat branch: a failure is a plain sentence.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PROJECTS_DIR = BASE / "projects"
JOBS_DIR = BASE / "self" / "writing_jobs"
SWITCHES_FILE = BASE / "self" / "switches.json"

# --- Shapes ---------------------------------------------------------

# Lengths: total words the outline aims at, and how many
# sections the outline asks for. A section is 150-300 words
# at every size — the unit that fits one generation leg.
LENGTHS = {
    "short": {"words": 600, "sections": 3, "budget": 150},
    "medium": {"words": 1000, "sections": 5, "budget": 250},
    "long": {"words": 1500, "sections": 6, "budget": 250},
}

TONES = ("plain", "angry", "gentle", "warm", "firm", "funny",
         "serious")

# The kinds of long piece Wren writes. "paper", "essay",
# "report" and "piece" are articles with a different name;
# only "book" changes the shape (parts -> chapters ->
# sections instead of one run of sections).
_KIND_WORDS = {"article": "article", "paper": "article",
               "essay": "article", "report": "article",
               "piece": "article", "book": "book"}

# Turns that say "write" but are NOT long-form writing:
# reply drafting owns "write a reply", voice notes own
# "write a note", and a list is not a piece.
_NOT_WRITING = ("write a reply", "write a note", "write down",
                "write it down", "write me a message",
                "write a message", "write a shopping list",
                "write a list", "write a reminder",
                "write an email", "write a text")

_STOPWORDS = frozenset(
    "that with about from this these those they them their there "
    "when which while would should could being have been into over "
    "under more most some such than then also only just like will "
    "shall after before between through during your yours ours "
    "what".split())

_JOB_STATUSES = ("awaiting_approval", "approved", "running",
                 "paused", "stopped", "done", "failed", "dropped")
_PENDING_STATUSES = ("awaiting_approval", "approved", "running",
                     "paused", "stopped")


# --- Small helpers ---------------------------------------------------

def _today():
    return date.today().isoformat()


def _slugify(text, max_len=48):
    slug = re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")
    return (slug or "piece")[:max_len].strip("_") or "piece"


def _one_line(text, limit=160):
    flat = " ".join(str(text or "").split())
    return flat[:limit] if len(flat) > limit else flat


def _content_words(text):
    """The words that carry a point's meaning: 4+ letters,
    minus function words. Used by the points checklist."""
    words = re.findall(r"[a-z]{4,}", str(text or "").lower())
    return [w for w in words if w not in _STOPWORDS]


def _load_switches():
    from tools import steps_engine as eng
    return eng.load_switches()


def _writing_gate(switches=None):
    """The plain reason writing cannot run right now, or None
    when it can. Master OFF blocks it —
    nothing is written then — and the files switch OFF blocks
    it because the draft is a file. The automation switch is
    NOT needed: writing is owner-asked, like reply drafting."""
    s = switches if switches is not None else _load_switches()
    if not s.get("master", True):
        return "Master switch is OFF — writing is off. Turn the Master switch on in the Switches tab."
    if not s.get("files", True):
        return ("The files switch is OFF — a draft is a file, so " "I cannot save one right now. Turn the Files switch on in the Switches tab to save drafts.")
    return None


# --- Request parsing -------------------------------------------------

_WRITE_RE = re.compile(
    r"\bwrite\b[^.;\n]{0,40}?\b(article|paper|book|essay|report|piece)\b",
    re.IGNORECASE)
_POINTS_MARKERS = ("making these points", "making the points",
                   "making the point that",
                   "these points", "points:")
_POINT_SPLIT_RE = re.compile(r"(?:^|[;\n])\s*\d+[.)]\s*")
_POINT_NUM_RE = re.compile(r"\bpoint\s*\d+\s*[:.)]\s*", re.IGNORECASE)
_WORDS_RE = re.compile(r"(\d+)\s*words?", re.IGNORECASE)


def _split_points(rest):
    """Split a points segment into a list. Numbered items
    first, then semicolons, then lines; a plain remainder is
    one point. Never more than 8 points — the rest is still
    in the request, and the owner can add it."""
    rest = (rest or "").strip().strip(",").strip()
    if not rest:
        return []
    rest = rest.lstrip(": ").strip()
    parts = [p for p in _POINT_SPLIT_RE.split(rest) if p.strip()]
    if len(parts) <= 1:
        parts = [p for p in _POINT_NUM_RE.split(rest) if p.strip()]
    if len(parts) <= 1:
        parts = [p for p in rest.split(";") if p.strip()]
    if len(parts) <= 1:
        parts = [p for p in rest.splitlines() if p.strip()]
    out = []
    for p in parts:
        p = " ".join(p.split()).strip(" ,;.")
        if p and p not in out:
            out.append(p)
    return out[:8]


def parse_writing_request(text):
    """Parse "write an article/book about X, making these
    points: ..." into a request dict, or None when the turn
    is not a long-form writing request. Narrow on purpose:
    "write a reply" and "write a note" belong to other
    branches and never route here."""
    try:
        if not text or not text.strip():
            return None
        low = " ".join(text.lower().split())
        if any(phrase in low for phrase in _NOT_WRITING):
            return None
        m = _WRITE_RE.search(text)
        if not m:
            return None
        kind = _KIND_WORDS[m.group(1).lower()]
        rest = text[m.end():]
        # Length: an explicit word count wins; else the words
        # short / long; else medium.
        length = "medium"
        wm = _WORDS_RE.search(text)
        if wm:
            n = int(wm.group(1))
            length = "short" if n < 800 else ("medium" if n < 1300
                                              else "long")
        elif re.search(r"\bshort\b", low):
            length = "short"
        elif re.search(r"\blong\b|\bwhole book\b", low):
            length = "long"
        # Tone: the first tone word in the request, if any.
        tone = None
        for t in TONES:
            if re.search(r"\b%s\b" % t, low):
                tone = t
                break
        # Points: after a points marker, if there is one.
        points = []
        low_rest = rest.lower()
        cut = len(rest)
        for marker in _POINTS_MARKERS:
            at = low_rest.find(marker)
            if at != -1:
                cut = min(cut, at)
                points = _split_points(rest[at + len(marker):])
                break
        # Topic: "about X" up to the points marker (or the end),
        # or, with no "about", the words before the marker.
        head = rest[:cut]
        topic = ""
        am = re.search(r"\babout\b\s*(.+)", head, re.IGNORECASE
                       | re.DOTALL)
        if am:
            topic = am.group(1)
        else:
            topic = head
        topic = " ".join(topic.split()).strip(" ,;:.")
        topic = re.sub(r"^(a|an|the)\s+", "", topic,
                       flags=re.IGNORECASE)
        # A trailing length/tone tail ("about a thousand words",
        # "in a gentle voice") is not part of the topic.
        topic = re.sub(r"\s+about\s+\d+\s*words?\s*$", "", topic,
                       flags=re.IGNORECASE)
        topic = re.sub(r"\s+in\s+a\s+\w+\s+(tone|voice)\s*$", "",
                       topic, flags=re.IGNORECASE)
        if not topic and not points:
            return None
        if not topic and points:
            topic = points[0]
        return {"kind": kind, "topic": topic, "points": points,
                "length": length, "tone": tone}
    except Exception:
        return None


def is_writing_request(text):
    """True only when the turn asks Wren to write a long piece."""
    try:
        return parse_writing_request(text) is not None
    except Exception:
        return False


_REWRITE_RE = re.compile(r"\brewrite\s+section\s+(\d+)\b",
                         re.IGNORECASE)


def parse_rewrite_request(text):
    """("rewrite section 2, make it angrier") -> (2, "make it
    angrier"), or None. The instruction may be empty — the
    rewrite then just writes the section more clearly."""
    try:
        m = _REWRITE_RE.search(text or "")
        if not m:
            return None
        rest = (text[m.end():] or "").strip().strip(",.").strip()
        rest = re.sub(r"^(to be|so it is|to make it)\s+", "", rest,
                      flags=re.IGNORECASE)
        return int(m.group(1)), rest
    except Exception:
        return None


def is_writing_status_request(text):
    """"how is my article going?" / "writing status" — a
    question about a piece already in progress."""
    try:
        low = " ".join((text or "").lower().split())
        if "writing status" in low:
            return True
        if re.search(r"\bhow is my (article|book|piece|paper|"
                     r"essay|report) going\b", low):
            return True
        if re.search(r"\bis my (article|book|piece|paper|essay|"
                     r"report) (done|finished|ready)\b", low):
            return True
        return False
    except Exception:
        return False


_APPROVALS = frozenset(
    ("go", "yes", "yeah", "go ahead", "write it", "do it",
     "looks good", "good", "go for it", "sounds good", "ok",
     "okay", "carry on", "resume", "keep going", "carry on with it",
     "yes please", "please go ahead"))


def is_writing_approval(text):
    """A short yes to a shown outline — "go", "yes", "write
    it". Only ever read when a writing job is awaiting
    approval, so a bare "yes" to anything else is never
    mistaken for one."""
    try:
        low = " ".join((text or "").lower().split()).strip(" .!")
        return low in _APPROVALS
    except Exception:
        return False


def parse_outline_edit(text):
    """Outline edits while a job awaits approval: "drop
    section 3", "move section 2 up/down", "make it shorter /
    longer", "add a section about X". Returns a tuple
    ("drop"|"move"|"length"|"add", ...) or None."""
    try:
        low = " ".join((text or "").lower().split())
        m = re.search(r"\b(drop|remove|delete|cut)\s+section\s+(\d+)\b",
                      low)
        if m:
            return ("drop", int(m.group(2)))
        m = re.search(r"\bmove\s+section\s+(\d+)\s+(up|down)\b", low)
        if m:
            return ("move", int(m.group(1)), m.group(2))
        if re.search(r"\bmake it shorter\b", low):
            return ("length", "short")
        if re.search(r"\bmake it longer\b", low):
            return ("length", "long")
        m = re.search(r"\badd\s+a\s+section\s+about\s+(.+)", low)
        if m:
            return ("add", " ".join(m.group(1).split()).strip(" ."))
        return None
    except Exception:
        return None


def _is_drop_request(text):
    try:
        low = " ".join((text or "").lower().split()).strip(" .!")
        return low in ("drop it", "forget it", "forget that article",
                       "forget that book", "forget that piece",
                       "cancel it", "start over", "never mind",
                       "forget about it")
    except Exception:
        return False


# --- Outline -----------------------------------------------------------

_OUTLINE_LINE_RE = re.compile(
    r"^\s*(?:\d+[.)]\s*)?(.+?)\s*$")
_BUDGET_RE = re.compile(r"\(about\s*(\d+)\s*words?\)\s*$",
                        re.IGNORECASE)
_PART_RE = re.compile(r"^\s*part\s*\d+\s*[:.)]\s*(.+?)\s*$",
                      re.IGNORECASE)
_CHAPTER_RE = re.compile(r"^\s*chapter\s*\d+\s*[:.)]\s*(.+?)\s*$",
                         re.IGNORECASE)


def _split_heading_claim(body):
    """"Heading — one-sentence claim" -> (heading, claim).
    Tolerates an em dash, a hyphen, or a colon; a line with
    no separator is a heading whose claim is itself."""
    body = (body or "").strip()
    for sep in (" — ", " - ", ": "):
        if sep in body:
            head, claim = body.split(sep, 1)
            return head.strip(), claim.strip()
    return body, body


def _section_node(num, heading, claim, budget, points=None):
    return {"id": "s%d" % num, "kind": "section",
            "heading": heading, "claim": claim,
            "budget": int(budget), "points": list(points or []),
            "children": []}


def _assign_points(sections, points):
    """Every owner point must be carried by at least one
    section: each point goes to the section whose heading +
    claim shares the most content words with it (ties go to
    the earliest section). Deterministic, no model call."""
    for idx, point in enumerate(points or []):
        words = set(_content_words(point))
        best, best_score = None, -1
        for sec in sections:
            hay = set(_content_words(sec.get("heading", "") + " "
                                     + sec.get("claim", "")))
            score = len(words & hay)
            if score > best_score:
                best, best_score = sec, score
        if best is not None:
            best.setdefault("points", []).append(idx)


def _deterministic_outline(request):
    """The outline when the model cannot draft one: an
    opening, one section per owner point, a closing. Built
    only from the owner's own words — headings from the
    points, claims that ARE the points — so nothing here is
    invented. A book wraps the same sections in one part
    and one chapter; the owner edits the shape from there."""
    points = request.get("points") or []
    budget = LENGTHS[request.get("length") or "medium"]["budget"]
    topic = request.get("topic") or "this piece"
    sections = []
    n = 0
    n += 1
    sections.append(_section_node(
        n, "Opening", "What this piece is about: %s." % topic,
        budget))
    for point in points:
        n += 1
        head = " ".join(point.split()[:7]).strip(" ,;:")
        head = head[:1].upper() + head[1:] if head else point
        sections.append(_section_node(n, head, point, budget))
    if not points:
        n += 1
        sections.append(_section_node(
            n, "What %s means" % topic,
            "What %s means, in plain words." % topic, budget))
        n += 1
        sections.append(_section_node(
            n, "Why it matters",
            "Why %s matters." % topic, budget))
    n += 1
    sections.append(_section_node(
        n, "Closing", "What it all adds up to.", budget))
    _assign_points(sections, points)
    if request.get("kind") == "book":
        return [{"id": "p1", "kind": "part", "heading": "Part 1",
                 "claim": "", "budget": 0, "points": [],
                 "children": [{"id": "c1", "kind": "chapter",
                               "heading": "Chapter 1",
                               "claim": "", "budget": 0,
                               "points": [],
                               "children": sections}]}]
    return [{"id": "c1", "kind": "chapter",
             "heading": request.get("topic") or "The piece",
             "claim": "", "budget": 0, "points": [],
             "children": sections}]


def _outline_prompt(request):
    points = request.get("points") or []
    n = LENGTHS[request.get("length") or "medium"]["sections"]
    budget = LENGTHS[request.get("length") or "medium"]["budget"]
    lines = ["Plan %s about %s."
             % ("a book" if request.get("kind") == "book"
                else "an article", request.get("topic") or "")]
    if points:
        lines.append("It must make these points:")
        for i, p in enumerate(points, 1):
            lines.append("%d. %s" % (i, p))
    if request.get("kind") == "book":
        lines.append(
            "Reply with the parts, chapters, and sections, in "
            "exactly this format:\n"
            "Part 1: <part title>\n"
            "  Chapter 1: <chapter title>\n"
            "  1. <section heading> — <one-sentence claim> "
            "(about %d words)\n"
            "Use 2 to 3 parts and 1 to 2 chapters per part."
            % budget)
    else:
        lines.append(
            "Reply with one section per line, in exactly this "
            "format:\n"
            "1. <section heading> — <one-sentence claim> "
            "(about %d words)\n"
            "Use about %d sections: an opening, sections that "
            "cover the points, and a closing. Keep headings "
            "short."
            % (budget, n))
    lines.append("Do not write the piece, only the outline.")
    return "\n".join(lines)


def _parse_outline_lines(text, request):
    """Parse a model-drafted outline into the tree. Returns
    None when fewer than 2 sections parsed — the caller then
    falls back to the deterministic outline."""
    try:
        budget = LENGTHS[request.get("length") or "medium"]["budget"]
        is_book = request.get("kind") == "book"
        root = []
        part = None
        chapter = None
        sections = []
        part_n = [0]
        chap_n = [0]
        sec_n = [0]

        def new_chapter(heading):
            chap_n[0] += 1
            node = {"id": "c%d" % chap_n[0], "kind": "chapter",
                    "heading": heading, "claim": "", "budget": 0,
                    "points": [], "children": []}
            if part is not None:
                part["children"].append(node)
            else:
                root.append(node)
            return node

        for raw in (text or "").splitlines():
            line = raw.strip()
            if not line:
                continue
            pm = _PART_RE.match(line)
            if pm and is_book:
                part_n[0] += 1
                part = {"id": "p%d" % part_n[0], "kind": "part",
                        "heading": pm.group(1).strip(), "claim": "",
                        "budget": 0, "points": [], "children": []}
                root.append(part)
                chapter = None
                continue
            cm = _CHAPTER_RE.match(line)
            if cm and is_book:
                chapter = new_chapter(cm.group(1).strip())
                continue
            if not re.match(r"^\d+[.)]\s", line):
                # Unnumbered lines are not outline lines — the
                # model rambled. Skip them, do not guess.
                continue
            lm = _OUTLINE_LINE_RE.match(line)
            if not lm:
                continue
            body = lm.group(1).strip()
            if not body or len(body) < 3:
                continue
            bm = _BUDGET_RE.search(body)
            sec_budget = int(bm.group(1)) if bm else budget
            if bm:
                body = body[:bm.start()].strip()
            heading, claim = _split_heading_claim(body)
            if not heading:
                continue
            sec_n[0] += 1
            node = _section_node(sec_n[0], heading, claim,
                                 sec_budget)
            if chapter is None:
                chapter = new_chapter(
                    "Chapter %d" % (chap_n[0] + 1))
            chapter["children"].append(node)
            sections.append(node)
        if len(sections) < 2:
            return None
        _assign_points(sections, request.get("points") or [])
        if not is_book:
            # An article is one chapter holding the sections.
            return [{"id": "c1", "kind": "chapter",
                     "heading": request.get("topic") or "The piece",
                     "claim": "", "budget": 0, "points": [],
                     "children": sections}]
        return root
    except Exception:
        return None


def flatten_sections(outline):
    """The sections of an outline tree, in document order —
    the order they are written. The runner, the stitcher,
    and the checker all work on this flat list and never
    care how deep the tree is."""
    out = []

    def walk(nodes):
        for node in nodes or []:
            if node.get("kind") == "section":
                out.append(node)
            else:
                walk(node.get("children") or [])

    walk(outline or [])
    return out


def total_words(outline):
    return sum(s.get("budget") or 0
               for s in flatten_sections(outline))


def _display_heading(kind, heading, number):
    """"Part 1: The idea" / "Chapter 2: Roots" — the number
    and the kind prefix, unless the heading already carries
    them (the deterministic fallback's "Part 1")."""
    head = (heading or "").strip()
    word = "Part" if kind == "part" else "Chapter"
    if head.lower().startswith(word.lower()):
        return head
    return "%s %d: %s" % (word, number, head) if head \
        else "%s %d" % (word, number)


def format_outline(job):
    """The outline as shown to the owner: the shape of the
    piece, one claim per section, which of her points each
    section carries."""
    w = job.get("writing") or {}
    outline = w.get("outline") or []
    lines = ["Outline for %s %r:"
             % (w.get("kind") or "article",
                w.get("topic") or "")]
    num = [0]
    part_n = [0]
    chap_n = [0]

    def walk(nodes, depth):
        for node in nodes or []:
            kind = node.get("kind")
            if kind == "part":
                part_n[0] += 1
                lines.append("  " * depth + _display_heading(
                    "part", node.get("heading") or "",
                    part_n[0]))
                walk(node.get("children") or [], depth + 1)
            elif kind == "chapter":
                if len(outline) == 1 and depth == 0 and \
                        w.get("kind") != "book":
                    # An article's single chapter is not shown —
                    # its sections are the outline.
                    walk(node.get("children") or [], depth)
                else:
                    chap_n[0] += 1
                    lines.append("  " * depth + _display_heading(
                        "chapter", node.get("heading") or "",
                        chap_n[0]))
                    walk(node.get("children") or [], depth + 1)
            else:
                num[0] += 1
                pts = node.get("points") or []
                line = ("  " * depth + "%d. %s — %s (about %d words)"
                        % (num[0], node.get("heading") or "",
                           node.get("claim") or "",
                           node.get("budget") or 0))
                if pts:
                    line += " [points %s]" % ", ".join(
                        str(p + 1) for p in pts)
                lines.append(line)

    walk(outline, 0)
    secs = flatten_sections(outline)
    lines.append("Total: about %d words, %d sections."
                 % (total_words(outline), len(secs)))
    return "\n".join(lines)


# --- Jobs --------------------------------------------------------------

def _new_job_id(slug):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return "writing-%s-%s" % (stamp, slug)


def new_writing_job(request, outline):
    """A writing job awaiting approval. The outline step is
    already done (the outline IS the plan, and it was shown);
    the section steps are open; stitch and check close the
    job. Extra state lives under job["writing"]."""
    slug = _slugify(request.get("topic") or "piece")
    topic = request.get("topic") or "this piece"
    kind = request.get("kind") or "article"
    day = _today()
    sections = flatten_sections(outline)
    steps = [{"text": "Outline: %s about %s" % (kind, topic),
              "tool": "brain", "status": "done",
              "note": "outline shown", "date": day,
              "verified": True, "writing_kind": "outline",
              "section_id": None}]
    for sec in sections:
        steps.append({"text": "Write section: %s"
                              % sec.get("heading"),
                      "tool": "brain", "status": "open",
                      "note": None, "date": None,
                      "verified": False,
                      "writing_kind": "section",
                      "section_id": sec.get("id")})
    steps.append({"text": "Stitch the sections together",
                  "tool": "brain", "status": "open", "note": None,
                  "date": None, "verified": False,
                  "writing_kind": "stitch", "section_id": None})
    steps.append({"text": "Check the piece: points, unsourced parts",
                  "tool": "brain", "status": "open", "note": None,
                  "date": None, "verified": False,
                  "writing_kind": "check", "section_id": None})
    return {"id": _new_job_id(slug), "kind": "writing",
            "project": slug,
            "task_text": "Write a %s about %s" % (kind, topic),
            "status": "awaiting_approval", "steps": steps,
            "created": day, "updated": day, "stop_reason": None,
            "writing": {
                "kind": kind, "topic": topic,
                "points": list(request.get("points") or []),
                "tone": request.get("tone"),
                "length": request.get("length") or "medium",
                "slug": slug, "outline": outline,
                "sections": {},
                "facts": [],
                "draft_path": "projects/%s/draft.md" % slug,
                "check": None}}


def save_writing_job(job, jobs_dir=None):
    """Write job state to disk, atomically — after EVERY step.
    Returns (ok, message). A crash mid-run loses at most the
    step in progress, never the job."""
    from tools import safe_io
    jdir = Path(jobs_dir) if jobs_dir else JOBS_DIR
    try:
        jdir.mkdir(parents=True, exist_ok=True)
        job["updated"] = _today()
        safe_io.atomic_write_json(jdir / (job["id"] + ".json"), job)
    except OSError as e:
        return False, ("I could not save that piece's state (%s) — "
                       "the work in memory still stands." % e)
    return True, "State saved."


def load_writing_job(job_id, jobs_dir=None):
    """Load a writing job by id. A job found still "running"
    was cut off by the app closing: it comes back "paused",
    never running — what survives app close is job state, not
    a running job. Returns (job, error)."""
    jdir = Path(jobs_dir) if jobs_dir else JOBS_DIR
    path = jdir / (str(job_id) + ".json")
    try:
        job = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, ("I could not read that piece (%s)." % e)
    if not isinstance(job, dict) or job.get("kind") != "writing" \
            or "writing" not in job:
        return None, "That file does not hold a piece any more."
    if job.get("status") == "running":
        job["status"] = "paused"
        job["stop_reason"] = ("the app closed while this piece was "
                              "being written — paused, waiting for you.")
        save_writing_job(job, jobs_dir=jdir)
    return job, None


def list_writing_jobs(jobs_dir=None):
    """Every saved writing job, newest first. Unreadable
    files are skipped with nothing raised."""
    jdir = Path(jobs_dir) if jobs_dir else JOBS_DIR
    jobs = []
    try:
        files = sorted(jdir.glob("writing-*.json"), reverse=True)
    except OSError:
        return jobs
    for path in files:
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(job, dict) and job.get("kind") == "writing":
            jobs.append(job)
    return jobs


def find_pending_writing_job(jobs_dir=None):
    """The newest writing job still waiting on the owner: an
    outline awaiting approval, or a job stopped halfway with
    sections still open. None when nothing is pending."""
    for job in list_writing_jobs(jobs_dir):
        if job.get("status") not in _PENDING_STATUSES:
            continue
        if job.get("status") == "awaiting_approval":
            return job
        if any(s.get("status") == "open"
               for s in job.get("steps") or []):
            return job
    return None


# --- Draft ---------------------------------------------------------------

def _section_first_sentence(text):
    """The first sentence of a section — what the next
    section's brief carries so it does not repeat what was
    already said. Deterministic, no model call."""
    flat = " ".join(str(text or "").split())
    if not flat:
        return ""
    m = re.search(r"[.!?]\s", flat)
    if m:
        return flat[:m.start() + 1]
    return flat[:200]


def render_draft(job):
    """The draft as a file: a title, the honesty header, then
    the sections in order under headings by depth (parts #,
    chapters ##, sections ### — an article's sections are ##
    under its title). Sections not yet written are left out:
    the file always holds exactly what is written so far."""
    w = job.get("writing") or {}
    written = w.get("sections") or {}
    topic = w.get("topic") or "Untitled piece"
    title = topic[:1].upper() + topic[1:] if topic else "Untitled piece"
    lines = ["# %s" % title, ""]
    lines.append("_Written by Wren for the owner. Draft — %s._"
                 % _today())
    if any(s.get("sourced") for s in written.values()):
        lines.append("_Sourced parts: the sections marked with a "
                     "source below are backed by your files; the "
                     "rest argue from the points you gave._")
    else:
        lines.append("_Sourced parts: none yet — no section of this "
                     "draft is backed by your files. It argues "
                     "from the points you gave, so check any fact "
                     "in it before you use it._")
    if w.get("points"):
        lines.append("_Points this piece must make:_")
        for i, p in enumerate(w["points"], 1):
            lines.append("_%d. %s_" % (i, p))
    check = w.get("check") or {}
    if check.get("summary"):
        lines.append("_Check: %s_" % check["summary"])
    lines.append("")
    num = [0]
    part_n = [0]
    chap_n = [0]

    def walk(nodes, level):
        # level is the heading level for nodes at this depth:
        # the title is level 1, an article's sections are
        # level 2, a book's parts are level 2, chapters level
        # 3, sections level 4.
        for node in nodes or []:
            kind = node.get("kind")
            if kind == "part":
                part_n[0] += 1
                lines.append("%s %s"
                             % ("#" * level, _display_heading(
                                 "part", node.get("heading") or "",
                                 part_n[0])))
                lines.append("")
                walk(node.get("children") or [], level + 1)
            elif kind == "chapter":
                if len(w.get("outline") or []) == 1 and level == 2 \
                        and w.get("kind") != "book":
                    # An article's single chapter is not shown —
                    # its sections sit under the title.
                    walk(node.get("children") or [], level)
                else:
                    chap_n[0] += 1
                    lines.append("%s %s"
                                 % ("#" * level, _display_heading(
                                     "chapter",
                                     node.get("heading") or "",
                                     chap_n[0])))
                    lines.append("")
                    walk(node.get("children") or [], level + 1)
            else:
                sec = written.get(node.get("id") or "")
                if not sec or not (sec.get("text") or "").strip():
                    continue
                num[0] += 1
                lines.append("%s %s"
                             % ("#" * level,
                                node.get("heading") or ""))
                lines.append("")
                lines.append((sec.get("text") or "").strip())
                lines.append("")

    walk(w.get("outline") or [], 2)
    return "\n".join(lines).rstrip() + "\n"


def save_draft(job, projects_dir=None):
    """Write draft.md under the piece's project folder, after
    every section — so a stop or a crash never loses the
    work. Returns (ok, message)."""
    from tools import safe_io
    w = job.get("writing") or {}
    pdir = (Path(projects_dir) if projects_dir else PROJECTS_DIR) \
        / (w.get("slug") or "piece")
    try:
        pdir.mkdir(parents=True, exist_ok=True)
        path = pdir / "draft.md"
        safe_io.atomic_write(path, render_draft(job))
    except OSError as e:
        return False, ("I could not save the draft file (%s) — "
                       "the sections in memory are still there."
                       % e)
    return True, str(path)


def _draft_path(job, projects_dir=None):
    w = job.get("writing") or {}
    pdir = (Path(projects_dir) if projects_dir else PROJECTS_DIR) \
        / (w.get("slug") or "piece")
    return pdir / "draft.md"


# --- Checking (stage 1: deterministic) ----------------------------------

def _points_check(job):
    """Every owner point: present in the draft or missing.
    A point is present when at least 60% of its content
    words appear in the draft. Deterministic — no model
    call, no guessing."""
    w = job.get("writing") or {}
    draft_words = set()
    for sec in (w.get("sections") or {}).values():
        draft_words.update(
            re.findall(r"[a-z]{4,}", (sec.get("text") or "").lower()))
    present, missing = [], []
    for point in w.get("points") or []:
        words = _content_words(point)
        if not words:
            if point.lower() in " ".join(
                    (s.get("text") or "").lower()
                    for s in (w.get("sections") or {}).values()):
                present.append(point)
            else:
                missing.append(point)
            continue
        hits = sum(1 for word in words if word in draft_words)
        if words and hits * 100 >= len(words) * 60:
            present.append(point)
        else:
            missing.append(point)
    return present, missing


def check_draft(job):
    """The stage-1 check report: the points checklist, the
    opinion-only sections, and how many duplicated paragraphs
    the stitch cut. Contradiction scanning and claim
    extraction are stage 2 — this report says so by what it
    does not claim."""
    w = job.get("writing") or {}
    present, missing = _points_check(job)
    opinion_only = [s.get("heading") or s.get("id")
                    for s in flatten_sections(w.get("outline") or [])
                    if not (w.get("sections") or {}).get(
                        s.get("id"), {}).get("sourced")]
    if w.get("points"):
        if missing:
            summary = ("%d of %d of your points are in it; missing: "
                       "%s." % (len(present), len(present) + len(missing),
                                "; ".join(missing)))
        else:
            summary = "all %d of your points are in it." % len(present)
    else:
        summary = "no points were given to check against."
    if opinion_only:
        summary += (" Opinion only: %s — no section is backed by "
                    "your files yet." % ", ".join(opinion_only))
    report = {"points_present": present, "points_missing": missing,
              "opinion_only": opinion_only, "summary": summary,
              "duplicates_removed": w.get("duplicates_removed", 0)}
    w["check"] = report
    return report


# --- Generation ----------------------------------------------------------

def _generate(prompt, max_tokens, generate_fn=None,
              models_dir=None, temperature=None):
    """One model call. ``generate_fn`` is the test hook with
    the same shape as brain.generate; production calls the
    real brain. Returns {"ok", "text"} or {"ok": False,
    "error"} — a failure is never a made-up reply."""
    try:
        if generate_fn is not None:
            g = generate_fn("chat", prompt, max_tokens=max_tokens,
                            models_dir=models_dir,
                            temperature=temperature)
        else:
            from tools import brain
            g = brain.generate("chat", prompt,
                               max_tokens=max_tokens,
                               models_dir=models_dir,
                               temperature=temperature)
    except Exception as e:
        return {"ok": False,
                "error": "the brain call failed (%s)"
                         % e.__class__.__name__}
    if not isinstance(g, dict):
        return {"ok": False, "error": "the brain returned nothing usable"}
    if not g.get("ok"):
        return {"ok": False,
                "error": g.get("error") or "the brain could not answer"}
    text = (g.get("text") or "").strip()
    if not text:
        return {"ok": False, "error": "the brain came back empty"}
    return {"ok": True, "text": text}


def _clean_section_text(text, heading):
    """Strip what the model adds around the section: code
    fences, a first line that just repeats the heading, and
    a first line that starts with the heading as a label
    ("Section 1 — ..." when the heading already is
    "Section 1"). The words themselves are never edited —
    only a redundant label echo is cut."""
    out = (text or "").strip()
    if out.startswith("```"):
        out = re.sub(r"^```[a-z]*\n?", "", out)
        out = re.sub(r"\n?```\s*$", "", out).strip()
    lines = out.splitlines()
    if lines:
        first = lines[0].strip().lstrip("#").strip()
        head = (heading or "").strip()
        if first == head:
            lines = lines[1:]
        elif head and first.startswith(head + " — "):
            lines[0] = first[len(head) + 3:].strip()
        elif head and first.startswith(head + " - "):
            lines[0] = first[len(head) + 3:].strip()
        elif head and first.startswith(head + ": "):
            lines[0] = first[len(head) + 2:].strip()
    return "\n".join(lines).strip()


def _section_brief(job, node, earlier):
    """The brief for one section: thesis in one line, this
    section's claim, the owner's points it carries, the word
    budget, what earlier sections already said, and the
    honesty rule — no facts, dates, numbers, or quotes that
    were not given. A short prompt is what keeps a small
    model on track."""
    w = job.get("writing") or {}
    pts = [w["points"][i] for i in (node.get("points") or [])
           if 0 <= i < len(w.get("points") or [])]
    lines = ["Write one section of %s, not the whole %s."
             % ("a book" if w.get("kind") == "book"
                else "an article",
                "a book" if w.get("kind") == "book"
                else "an article"),
             "Thesis: %s." % (w.get("topic") or ""),
             "This section: %s — %s."
             % (node.get("heading") or "",
                node.get("claim") or ""),
             "Length: about %d words."
             % (node.get("budget") or 250)]
    if pts:
        lines.append("Points this section must carry:")
        for p in pts:
            lines.append("- %s" % p)
    else:
        lines.append("Points this section must carry: none — argue "
                     "the claim in plain words.")
    if earlier:
        lines.append("What earlier sections already said:")
        for s in earlier:
            lines.append("- %s" % s)
    else:
        lines.append("What earlier sections already said: nothing "
                     "yet — this is the first section.")
    tone = w.get("tone") or "plain, direct words"
    lines.append("Tone: %s." % tone)
    lines.append("Facts you may use: none — no sourced facts were "
                 "given for this section. Do not add facts, dates, "
                 "numbers, or quotes. If you do not know something, "
                 "say so in the text or leave it out — never "
                 "invent it.")
    lines.append("Write only this section. Do not repeat what "
                 "earlier sections already said.")
    return "\n".join(lines)


def _dedup_sections(job):
    """Cut duplicated paragraphs across the written sections:
    a paragraph sharing 80% of its words with an earlier one
    goes. Deterministic, no model call. A section that would
    be left empty keeps its first paragraph — a section is
    never deleted by the stitch. Returns the number removed."""
    w = job.get("writing") or {}
    written = w.get("sections") or {}
    seen = []
    removed = 0
    for sec in flatten_sections(w.get("outline") or []):
        entry = written.get(sec.get("id") or "")
        if not entry or not (entry.get("text") or "").strip():
            continue
        paras = [p for p in re.split(r"\n\s*\n", entry["text"])
                 if p.strip()]
        kept = []
        for p in paras:
            words = set(re.findall(r"[a-z]{3,}", p.lower()))
            dup = False
            for old in seen:
                if words and old and \
                        len(words & old) / max(len(words), 1) >= 0.8:
                    dup = True
                    break
            if dup:
                removed += 1
            else:
                kept.append(p)
                seen.append(words)
        if not kept and paras:
            kept = [paras[0]]
            seen.append(set(re.findall(r"[a-z]{3,}",
                                        paras[0].lower())))
            removed -= 1
        entry["text"] = "\n\n".join(kept)
    return removed


# --- Starting, running, rewriting ---------------------------------------

def _generate_outline(request, generate_fn=None, models_dir=None):
    """The outline from the model, or the deterministic one
    when the model cannot draft it. A failed outline is a
    starter shape from the owner's own points, never a
    made-up plan — and the owner edits it before anything
    is written."""
    prompt = _outline_prompt(request)
    g = _generate(prompt, max_tokens=400, generate_fn=generate_fn,
                  models_dir=models_dir, temperature=0.0)
    if g.get("ok"):
        outline = _parse_outline_lines(g["text"], request)
        if outline is not None:
            return outline, None
    return _deterministic_outline(request), (
        "the brain could not draft an outline, so this is a "
        "starter shape from your points — change it however "
        "you like before I write anything.")


def start_writing_job(request, generate_fn=None, models_dir=None,
                      jobs_dir=None, projects_dir=None,
                      switches=None):
    """Start a piece: draft the outline, save the job
    awaiting approval, and show the outline. Nothing is
    written until she says go. Returns (job, reply)."""
    gate = _writing_gate(switches)
    if gate:
        return None, gate
    outline, note = _generate_outline(request, generate_fn, models_dir)
    job = new_writing_job(request, outline)
    ok, msg = save_writing_job(job, jobs_dir=jobs_dir)
    if not ok:
        return None, msg
    reply = format_outline(job)
    if note:
        reply += "\n(%s)" % note
    reply += ("\nSay go to write it, or tell me what to change — "
              "'drop section 3', 'move section 2 up', 'make it "
              "shorter'. Nothing is written until you say go.")
    return job, reply


def apply_outline_edit(job, edit):
    """Apply an outline edit while the job awaits approval:
    drop / move / length / add a section. The job stays
    awaiting approval — editing is not approving. Returns
    (job, error)."""
    if job.get("status") != "awaiting_approval":
        return job, ("That piece is already %s — its outline "
                     "cannot be edited any more."
                     % job.get("status"))
    w = job.get("writing") or {}
    sections = flatten_sections(w.get("outline") or [])
    kind, *rest = edit
    if kind == "drop":
        n = rest[0]
        if n < 1 or n > len(sections):
            return job, "There is no section %d — there are %d." \
                % (n, len(sections))
        if len(sections) <= 1:
            return job, ("That would leave no sections — a piece "
                         "with no sections is not a piece.")
        target = sections[n - 1]
        _remove_node(w.get("outline") or [], target.get("id"))
    elif kind == "move":
        n, direction = rest
        if n < 1 or n > len(sections):
            return job, "There is no section %d — there are %d." \
                % (n, len(sections))
        if direction == "up" and n == 1:
            return job, "Section 1 is already at the top."
        if direction == "down" and n == len(sections):
            return job, ("Section %d is already at the bottom."
                         % n)
        _swap_sections(w.get("outline") or [], n, direction)
    elif kind == "length":
        budget = LENGTHS[rest[0]]["budget"]
        for sec in sections:
            sec["budget"] = budget
        w["length"] = rest[0]
    elif kind == "add":
        topic = rest[0]
        head = " ".join(topic.split()[:7]).strip(" ,;:")
        head = head[:1].upper() + head[1:] if head else topic
        node = _section_node(len(sections) + 1, head, topic,
                             LENGTHS[w.get("length")
                                     or "medium"]["budget"])
        _append_section(w.get("outline") or [], node)
        _assign_points(flatten_sections(w.get("outline") or []),
                       w.get("points") or [])
    else:
        return job, "I did not understand that change."
    # The steps list mirrors the outline — rebuild it.
    _rebuild_steps(job)
    return job, None


def _remove_node(nodes, section_id):
    for i, node in enumerate(list(nodes or [])):
        if node.get("id") == section_id:
            del nodes[i]
            return True
        if _remove_node(node.get("children") or [], section_id):
            if not node.get("children") and \
                    node.get("kind") != "section":
                del nodes[i]
            return True
    return False


def _find_leaf_parent(nodes, section_id):
    """(parent_list, index) holding the section with this id,
    or None. The tree is walked in document order."""
    for i, node in enumerate(nodes or []):
        if node.get("id") == section_id:
            return nodes, i
        found = _find_leaf_parent(node.get("children") or [],
                                  section_id)
        if found is not None:
            return found
    return None


def _swap_sections(outline, n, direction):
    """Swap section n with its neighbour in document order,
    in place in the tree. Both leaves are located first and
    then swapped — a one-pass replace would find the leaf it
    just placed and swap it back."""
    flat = flatten_sections(outline)
    other = n - 1 if direction == "up" else n + 1
    a, b = flat[n - 1], flat[other - 1]
    pa = _find_leaf_parent(outline, a["id"])
    pb = _find_leaf_parent(outline, b["id"])
    if pa is None or pb is None:
        return
    list_a, i_a = pa
    list_b, i_b = pb
    list_a[i_a], list_b[i_b] = list_b[i_b], list_a[i_a]


def _append_section(outline, node):
    """Append a section at the end of the deepest last branch
    (the last chapter of the last part, or the root chapter)."""
    if not outline:
        outline.append({"id": "c1", "kind": "chapter",
                        "heading": "The piece", "claim": "",
                        "budget": 0, "points": [],
                        "children": [node]})
        return
    last = outline[-1]
    while (last.get("children") or []) and \
            last["children"][-1].get("kind") != "section":
        last = last["children"][-1]
    last.setdefault("children", []).append(node)


def _rebuild_steps(job):
    """Rebuild the job's step list from its outline, keeping
    the done state of sections already written. Called after
    an outline edit, before anything is written."""
    w = job.get("writing") or {}
    written = w.get("sections") or {}
    day = _today()
    steps = [{"text": "Outline: %s about %s"
                      % (w.get("kind") or "article",
                         w.get("topic") or ""),
              "tool": "brain", "status": "done",
              "note": "outline shown", "date": day,
              "verified": True, "writing_kind": "outline",
              "section_id": None}]
    for sec in flatten_sections(w.get("outline") or []):
        done = sec.get("id") in written and \
            (written[sec["id"]].get("text") or "").strip()
        steps.append({"text": "Write section: %s"
                              % sec.get("heading"),
                      "tool": "brain",
                      "status": "done" if done else "open",
                      "note": None, "date": day if done else None,
                      "verified": bool(done),
                      "writing_kind": "section",
                      "section_id": sec.get("id")})
    steps.append({"text": "Stitch the sections together",
                  "tool": "brain", "status": "open", "note": None,
                  "date": None, "verified": False,
                  "writing_kind": "stitch", "section_id": None})
    steps.append({"text": "Check the piece: points, unsourced parts",
                  "tool": "brain", "status": "open", "note": None,
                  "date": None, "verified": False,
                  "writing_kind": "check", "section_id": None})
    job["steps"] = steps


def _step_by_kind(job, kind):
    for step in job.get("steps") or []:
        if step.get("writing_kind") == kind:
            return step
    return None


def run_writing_job(job, generate_fn=None, models_dir=None,
                    jobs_dir=None, projects_dir=None,
                    switches=None, stop_event=None):
    """Run an approved writing job, one section at a time.
    The draft file is saved after EVERY section, and the job
    state with it — a stop or a crash loses at most the
    section in progress. A section that fails gets one retry,
    then the job stops and reports plainly. Returns a report
    dict; the job dict itself carries the final state.

    This is the writing runner, not steps_engine.run_job: the
    automation switch does not gate it, and there is no
    10-step budget (a book is more than 10 steps). See the
    module docstring for why."""
    from tools import brain
    report = {"ok": False, "job_id": job.get("id"),
              "sections_done": 0, "sections_total": 0,
              "draft_path": (job.get("writing") or {}).get("draft_path"),
              "check": None, "error": None, "stopped": False}
    gate = _writing_gate(switches)
    if gate:
        report["error"] = gate
        return report
    if job.get("status") not in ("approved", "running", "stopped",
                                 "paused"):
        report["error"] = ("that piece was never approved — I "
                           "show the outline first, and write only "
                           "after you say go.")
        return report
    w = job.get("writing") or {}
    sections = flatten_sections(w.get("outline") or [])
    report["sections_total"] = len(sections)
    report["sections_done"] = sum(
        1 for s in sections
        if (w.get("sections") or {}).get(s.get("id"), {})
        .get("text"))
    job["status"] = "running"
    save_writing_job(job, jobs_dir=jobs_dir)
    day = _today()

    def _save():
        save_writing_job(job, jobs_dir=jobs_dir)

    for step in list(job.get("steps") or []):
        if step.get("status") != "open":
            continue
        if stop_event is not None and stop_event.is_set():
            job["status"] = "stopped"
            job["stop_reason"] = ("stopped by the owner — the "
                                  "section in progress finished "
                                  "first, state saved.")
            _save()
            report["stopped"] = True
            report["error"] = job["stop_reason"]
            return report
        kind = step.get("writing_kind")
        if kind == "section":
            node = next((s for s in sections
                         if s.get("id") == step.get("section_id")),
                        None)
            if node is None:
                step.update({"status": "failed",
                             "note": "section is gone from the outline",
                             "date": day})
                job["status"] = "failed"
                job["stop_reason"] = ("a section went missing from "
                                      "the outline — the job stops.")
                _save()
                report["error"] = job["stop_reason"]
                return report
            earlier = [_section_first_sentence(
                (w.get("sections") or {}).get(
                    s.get("id"), {}).get("text") or "")
                for s in sections[:sections.index(node)]]
            earlier = [s for s in earlier if s]
            prompt = _section_brief(job, node, earlier)
            max_tokens = min(
                480, int((node.get("budget") or 250) * 1.4) + 40)
            result = None
            for _attempt in (1, 2):
                result = _generate(prompt, max_tokens,
                                   generate_fn=generate_fn,
                                   models_dir=models_dir)
                if result.get("ok"):
                    break
            if not result.get("ok"):
                step.update({"status": "failed",
                             "note": _one_line(result.get("error") or
                                              "the brain could not answer"),
                             "date": day})
                job["status"] = "stopped"
                job["stop_reason"] = (
                    "stopped after section %s — %s. What is written "
                    "so far is saved; say 'carry on' to try again."
                    % (node.get("heading") or "",
                       result.get("error") or
                       "the brain could not answer"))
                _save()
                report["error"] = job["stop_reason"]
                return report
            text = _clean_section_text(result["text"],
                                       node.get("heading"))
            if not text:
                step.update({"status": "failed",
                             "note": "the section came back empty",
                             "date": day})
                job["status"] = "stopped"
                job["stop_reason"] = (
                    "stopped — section %s came back empty. What is "
                    "written so far is saved; say 'carry on' to try "
                    "again." % (node.get("heading") or ""))
                _save()
                report["error"] = job["stop_reason"]
                return report
            (w.setdefault("sections", {}))[node["id"]] = {
                "heading": node.get("heading"), "text": text,
                "sourced": False, "status": "done"}
            ok, msg = save_draft(job, projects_dir=projects_dir)
            if not ok:
                step.update({"status": "failed", "note": msg,
                             "date": day})
                job["status"] = "stopped"
                job["stop_reason"] = msg
                _save()
                report["error"] = msg
                return report
            # Verify by reading back: the draft file must hold
            # this section's heading — a step that ran but
            # cannot be verified counts as failed, never done.
            try:
                saved = _draft_path(job, projects_dir).read_text(
                    encoding="utf-8")
                verified = (node.get("heading") or "") in saved
            except OSError:
                verified = False
            step.update({"status": "done" if verified else "failed",
                         "note": None, "date": day,
                         "verified": verified})
            if not verified:
                job["status"] = "stopped"
                job["stop_reason"] = ("the section was written but "
                                      "the draft file does not hold "
                                      "it — not verified, stopping.")
                _save()
                report["error"] = job["stop_reason"]
                return report
            report["sections_done"] += 1
            _save()
        elif kind == "stitch":
            # Deterministic in stage 1: join in order, cut
            # duplicated paragraphs across sections. A model
            # transition pass cannot fit a whole article in a
            # small tier's prompt budget — stage 2, with the
            # checker.
            removed = _dedup_sections(job)
            w["duplicates_removed"] = removed
            ok, msg = save_draft(job, projects_dir=projects_dir)
            if not ok:
                step.update({"status": "failed", "note": msg,
                             "date": day})
                job["status"] = "stopped"
                job["stop_reason"] = msg
                _save()
                report["error"] = msg
                return report
            step.update({"status": "done", "note": None, "date": day,
                         "verified": True})
            _save()
        elif kind == "check":
            check = check_draft(job)
            report["check"] = check
            ok, msg = save_draft(job, projects_dir=projects_dir)
            if not ok:
                step.update({"status": "failed", "note": msg,
                             "date": day})
                job["status"] = "stopped"
                job["stop_reason"] = msg
                _save()
                report["error"] = msg
                return report
            step.update({"status": "done", "note": None, "date": day,
                         "verified": True})
            _save()
        else:
            step.update({"status": "done", "note": None, "date": day,
                         "verified": True})
            _save()
    job["status"] = "done"
    job["stop_reason"] = None
    if report["check"] is None:
        report["check"] = check_draft(job)
        save_draft(job, projects_dir=projects_dir)
    _save()
    report["ok"] = True
    return report


def render_report_reply(job, report):
    """The plain-words report after a run: what was written,
    where the draft is, and what the check found."""
    w = job.get("writing") or {}
    if not report.get("ok"):
        lines = []
        if report.get("error"):
            lines.append(report["error"])
        if report.get("sections_done"):
            lines.append("%d of %d sections are written and saved "
                         "at %s."
                         % (report["sections_done"],
                            report["sections_total"],
                            report.get("draft_path") or ""))
        return "\n".join(lines) if lines else (
            "That piece did not get written.")
    check = report.get("check") or {}
    lines = ["Done — %d sections written. The draft is at %s."
             % (report["sections_done"],
                report.get("draft_path") or "")]
    if check.get("summary"):
        lines.append("Check: %s" % check["summary"])
    if check.get("points_missing"):
        lines.append("Missing point: %s"
                     % "; ".join(check["points_missing"]))
    return "\n".join(lines)


def rewrite_section(job, section_number, instruction,
                    generate_fn=None, models_dir=None,
                    jobs_dir=None, projects_dir=None,
                    switches=None):
    """Rewrite one section only — the rest of the draft is
    never touched. Returns (ok, reply)."""
    from tools import brain
    w = job.get("writing") or {}
    sections = flatten_sections(w.get("outline") or [])
    if section_number < 1 or section_number > len(sections):
        return False, ("There is no section %d — there are %d."
                       % (section_number, len(sections)))
    node = sections[section_number - 1]
    if not (w.get("sections") or {}).get(node.get("id"), {}) \
            .get("text"):
        return False, ("Section %d (%s) is not written yet — "
                       "there is nothing to rewrite."
                       % (section_number, node.get("heading") or ""))
    gate = _writing_gate(switches)
    if gate:
        return False, gate
    earlier = [_section_first_sentence(
        (w.get("sections") or {}).get(s.get("id"), {})
        .get("text") or "")
        for s in sections[:section_number - 1]]
    earlier = [s for s in earlier if s]
    prompt = _section_brief(job, node, earlier)
    prompt += "\nRewrite this section: %s" % (
        instruction or "write it more clearly, same claim, "
                       "same length.")
    max_tokens = min(480, int((node.get("budget") or 250) * 1.4) + 40)
    result = None
    for _attempt in (1, 2):
        result = _generate(prompt, max_tokens,
                           generate_fn=generate_fn,
                           models_dir=models_dir)
        if result.get("ok"):
            break
    if not result.get("ok"):
        return False, ("I could not rewrite that section — %s. "
                       "The draft is unchanged."
                       % (result.get("error") or
                          "the brain could not answer"))
    text = _clean_section_text(result["text"], node.get("heading"))
    if not text:
        return False, ("The rewrite came back empty — the draft "
                       "is unchanged.")
    (w.setdefault("sections", {}))[node["id"]] = {
        "heading": node.get("heading"), "text": text,
        "sourced": False, "status": "done"}
    check_draft(job)
    ok, msg = save_draft(job, projects_dir=projects_dir)
    if not ok:
        return False, msg
    save_writing_job(job, jobs_dir=jobs_dir)
    return True, ("Section %d rewritten. The rest of the draft "
                  "is untouched — %s."
                  % (section_number,
                     (job.get("writing") or {}).get("draft_path") or ""))


def job_status(job):
    """The plain status of a piece in progress."""
    w = job.get("writing") or {}
    sections = flatten_sections(w.get("outline") or [])
    done = sum(1 for s in sections
               if (w.get("sections") or {}).get(s.get("id"), {})
               .get("text"))
    lines = ["The %s about %r: %d of %d sections written."
             % (w.get("kind") or "piece", w.get("topic") or "",
                done, len(sections))]
    if done:
        lines.append("Draft so far: %s."
                     % (w.get("draft_path") or ""))
    if job.get("status") == "awaiting_approval":
        lines.append("The outline is waiting for you to say go.")
    elif job.get("stop_reason"):
        lines.append(job["stop_reason"])
    return "\n".join(lines)


# --- Chat branch ---------------------------------------------------------

def handle_chat_turn(text, switches=None, generate_fn=None,
                     models_dir=None, jobs_dir=None,
                     projects_dir=None):
    """The chat branch for writing. Returns the reply string,
    or None when the turn is not about writing — either way
    the turn falls through as today. Never raises: a failure
    is a plain sentence, never a crash — and never handed to
    the brain to guess at.

    Flow: a new request drafts the outline and shows it;
    "go" runs it; outline edits, rewrites, and status are
    answered while a job is pending; "drop it" abandons it."""
    try:
        pending = find_pending_writing_job(jobs_dir)
        if pending is not None:
            if _is_drop_request(text):
                pending["status"] = "dropped"
                pending["stop_reason"] = ("dropped by the owner — "
                                          "nothing more was written.")
                save_writing_job(pending, jobs_dir=jobs_dir)
                return ("Dropped it — nothing more was written. "
                        "Ask me to write something else any time.")
            if pending.get("status") == "awaiting_approval":
                if is_writing_approval(text):
                    from tools import steps_engine as eng
                    _job, err = eng.approve_plan(pending)
                    if err:
                        return err
                    save_writing_job(pending, jobs_dir=jobs_dir)
                    report = run_writing_job(
                        pending, generate_fn=generate_fn,
                        models_dir=models_dir, jobs_dir=jobs_dir,
                        projects_dir=projects_dir,
                        switches=switches)
                    return render_report_reply(pending, report)
                edit = parse_outline_edit(text)
                if edit is not None:
                    _job, err = apply_outline_edit(pending, edit)
                    if err:
                        return err
                    save_writing_job(pending, jobs_dir=jobs_dir)
                    return ("Changed. Here is the outline now:\n%s"
                            "\nSay go to write it, or tell me what "
                            "else to change."
                            % format_outline(pending))
            else:
                if is_writing_approval(text):
                    report = run_writing_job(
                        pending, generate_fn=generate_fn,
                        models_dir=models_dir, jobs_dir=jobs_dir,
                        projects_dir=projects_dir,
                        switches=switches)
                    return render_report_reply(pending, report)
            rw = parse_rewrite_request(text)
            if rw is not None:
                number, instruction = rw
                _ok, reply = rewrite_section(
                    pending, number, instruction,
                    generate_fn=generate_fn, models_dir=models_dir,
                    jobs_dir=jobs_dir, projects_dir=projects_dir,
                    switches=switches)
                return reply
            if is_writing_status_request(text):
                return job_status(pending)
            if parse_writing_request(text) is not None:
                w = pending.get("writing") or {}
                return ("There is already a %s waiting — %r. Say go "
                        "to write it, or 'drop it' to start a new "
                        "one."
                        % (w.get("kind") or "piece",
                           w.get("topic") or ""))
            return None
        request = parse_writing_request(text)
        if request is None:
            return None
        gate = _writing_gate(switches)
        if gate:
            return gate
        _job, reply = start_writing_job(
            request, generate_fn=generate_fn, models_dir=models_dir,
            jobs_dir=jobs_dir, projects_dir=projects_dir,
            switches=switches)
        return reply
    except Exception as e:
        return ("I could not work on that piece just now (%s) — "
                "nothing was changed." % e.__class__.__name__)


__all__ = [
    "parse_writing_request", "is_writing_request",
    "parse_rewrite_request", "is_writing_status_request",
    "is_writing_approval", "parse_outline_edit",
    "flatten_sections", "total_words", "format_outline",
    "new_writing_job", "save_writing_job", "load_writing_job",
    "list_writing_jobs", "find_pending_writing_job",
    "render_draft", "save_draft", "check_draft",
    "start_writing_job", "apply_outline_edit", "run_writing_job",
    "render_report_reply", "rewrite_section", "job_status",
    "handle_chat_turn",
    "LENGTHS", "TONES", "JOBS_DIR", "PROJECTS_DIR",
]
