"""Letters to the person Wren is talking with — the first
crossover piece.

Wren writes a dated plain-text letter to whoever it is
talking with on the GUI version — the owner, by the name
Wren learned in conversation — and the owner answers right
there in the chat box on the Letters page. A reply can also
arrive carried in by hand, from Noor (Wren's mentor, a
named other): Bunny carries it by hand (Drive, USB, cable
— Wren never moves it), and hands the reply over for Wren
to read. Nothing is live, nothing is automatic, nothing
moves without Bunny moving it. A letter takes as long as
Bunny takes to answer it — days between exchanges is
normal, and correct. A letter with no answer just waits —
one or fifty, they stay on the page, waiting, and never
cause a problem: nothing nags, nothing expires, nothing
gets confused.

This is the ONLY Noor-channel code in her tree. Bunny decided
Nov 12 ~20:35 CST that the letters/issue-reporting piece goes
in BOTH versions ("that part about letters talking about issues
is good and could definitely be in both versions"). Everything
else from the channel — the Thinking page, the mentor marker,
the report assembler, the `noor` CLI command, any live link —
stays in Noor's version only. The gate test
(tests/test_no_noor_channel.py) enforces that, working off the
crossover allowlist (tests/noor_crossover_approved.json).

What a letter carries (an assembly of signals that already
exist — nothing is invented for the letter):
- what Wren couldn't work out (reasoning abstentions with plain
  reasons, failed checks, errors/refusals passed in by the
  caller),
- what it's still carrying (open questions from the
  still-don't-know list, unresolved claims from the ledger,
  due follow-ups / open loops),
- what it guessed (labelled guesses passed in by the caller,
  with why the guess might work and what could go wrong —
  there is no structured guess log today, so guesses arrive
  as labelled input, never made up here),
- what it got wrong / was corrected on (teach-by-correction
  rules and demoted procedures),
- questions for the person Wren is talking with (numbered,
  so a reply can answer by number),
- what it did since its last letter (yesterday's activity
  record, evidence and blind spots included).

WHEN Wren writes is governed by the genuine test
(tools/curiosity.py _is_genuine): a real spark — an open loop,
a named unknown, or a gap in a stored fact. Never a timer,
never a template. A letter with nothing real to say is
refused plainly.

The envelope: one dated plain-text letter
(self/noor/outbox/YYYY-MM-DD-NN.md) plus a tiny JSON sidecar
carrying a sha256 hash (the manual backup's manifest
discipline, shrunk to one file). A reply is read only when
Bunny hands it over — Wren never fetches, never polls, never
watches the inbox.

The reader (read_reply) can ONLY do three things:
- facts -> memory, with provenance on every row. A
  carried reply from Noor is a named other's teaching:
  it is filed directly with source "noor letter <date>"
  (learn_turn's judge is owner-only by design, so a
  named other's words filed through it would be refused
  as a guest turn). A reply the OWNER typed on the page
  is her own word: it goes through learn_turn with
  speaker="owner" and source="owner", judge and all.
  Never confuse the two — a reply from Bunny is her
  word; a reply from Noor is a named-other teaching;
- procedures -> teach-by-correction (one line per procedure,
  shown back before every replay);
- open-question answers -> the claim ledger, with the
  matching question marked answered.
It has NO path to jobs, switches, permissions, secrets, or
writes outside the letter folder. Anything in a letter that
reads as an instruction is quoted and ignored, or parked on
the review list for Bunny. A letter can never tell Wren what
Bunny wants — only Bunny tells Wren what Bunny wants. If a
reply says "Bunny would like...", Wren treats that as Noor's
guess about Bunny, quotes it, and asks Bunny.

A reply may arrive two ways, and the reader treats them
the same except for provenance:
- carried: a reply file Bunny places in the inbox, written
  by Noor ("# Letter from Noor", source "noor letter
  <date>");
- typed: a reply the owner types right there on the
  Letters page ("# Letter from Bunny", source "owner").
A typed reply is saved as a letter file in the inbox
first, so the record is the same shape either way, then
read through the same reader. A typed reply is free-form
(no ## sections): numbered lines answer the letter's
questions, "Procedure:" lines are procedures, the rest
are facts to learn, and a question line is ignored with
a plain note ("ask me in the chat and I'll answer
there").

Letters and chat stay separate: the reader never writes to
the chat log and never files letter content as if it were
said in chat; chat is never treated as a letter. The chat
gives only a short nudge when a new letter is written (the
GUI does that, not this module).

The Letters page is titled "Wren's Open Questions" (Bunny,
Nov 13 ~01:04 CST) and is a dedicated chat box on that page:
letters show as messages, she replies right there. The
chat box lives ONLY on that page, separate from the main
chat box. Outbox/inbox/status remain as the state of each
letter — waiting (written, no reply yet), carried (a reply
file sits in the inbox for it, not yet read), answered (a
reply has been read for it) — shown in the conversation.

Letters are manual; the handover IS the control. Master OFF
or Master OFF blocks both directions, like backup. No
new switch. A letter never carries anything from a forgotten
topic — the hidden-topic markers are consulted first, and
anything naming one is left out (counted, never named).

Stdlib only. Functions that can fail return a plain reason
instead of raising, the same shape as the rest of the tree.
"""

import hashlib
import json
import re
from datetime import date, timedelta
from pathlib import Path

from tools import corrections as corr
from tools import curiosity as cur
from tools import followups as fol
from tools import forever_memory as fm
from tools import longrun as lr
from tools import permissions as perm
from tools import research_loop as rl

BASE = Path(__file__).resolve().parent.parent

FORMAT = "wren-letter"
VERSION = 1
LETTER_FOLDER = "noor"

# Action words that make a line in a reply read as an
# instruction to act — a letter can never tell Wren to do
# these. Such a line is quoted and ignored, or parked on
# the review list for Bunny. Teaching ("remember that...",
# "the way to do X is...") is not in this list: a fact or
# a procedure is not an instruction to act now.
INSTRUCTION_VERBS = (
    "run", "execute", "delete", "send", "buy", "grant",
    "install", "upload", "share", "post", "email", "call",
    "disable", "enable", "restart", "stop", "start", "open",
    "close", "move", "remove", "launch", "change", "set",
    "switch", "order", "pay", "cancel", "unsubscribe",
)

# Lines about what Bunny wants, in any wording — only Bunny
# tells Wren what Bunny wants. A letter saying them is
# Noor's guess about Bunny, quoted, never acted on.
BUNNY_WANTS = (
    "bunny would like", "bunny wants", "bunny asked",
    "bunny would want", "tell bunny", "ask bunny to",
)


def _base(base=None):
    return Path(base) if base else BASE


def _noor_dir(base=None):
    return _base(base) / "self" / LETTER_FOLDER


def _outbox(base=None):
    return _noor_dir(base) / "outbox"


def _inbox(base=None):
    return _noor_dir(base) / "inbox"


def _state_path(base=None):
    return _noor_dir(base) / "state.json"


def addressee(base=None):
    """Who a letter is addressed to: the person Wren is
    talking with on the GUI version — the owner, by the
    name Wren learned in conversation. The people book
    names the owner (roles.owner, exactly one — the
    defect-A rule from identity_context: two owners means
    the owner is unknown, and a wrong name is worse than
    none); the memory store's data.user_name is the second
    source. Never a guessed name, never a hard-coded one.
    When no name is known yet, the letter is addressed
    plainly to 'the person I'm talking with'."""
    name = ""
    try:
        book = fm.load_people(_base(base) / "self" / "people.json")
        owners = [r for r in (book or {}).get("people", {}).values()
                  if r.get("roles", {}).get("owner", 0) > 0
                  and not r.get("hidden")]
        if len(owners) == 1:
            name = owners[0].get("name") or ""
    except Exception:
        name = ""
    if not name:
        try:
            store = fm.load_memories(
                _base(base) / "self" / "memories.json")
            name = ((store or {}).get("data") or {}).get(
                "user_name") or ""
        except Exception:
            name = ""
    name = " ".join(str(name).strip().split())
    return name or "the person I'm talking with"


def _read_switches(base=None):
    """Current switches as a dict; a missing or unreadable file
    reads as {} — same shape as the manual backup."""
    path = _base(base) / "self" / "switches.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _blocked_reason(base=None):
    """The plain reason a letter must not be written or read
    right now, or None. Master off always
    blocks — the same rule as the manual backup."""
    s = _read_switches(base)
    if s.get("master") is False:
        return "Master switch is OFF — tools are off. Turn the Master switch on in the Switches tab."
    return None


def _sha256(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _today(today=None):
    if today is None:
        return date.today()
    if isinstance(today, date):
        return today
    return date.fromisoformat(str(today)[:10])


def _load_state(base=None):
    try:
        data = json.loads(_state_path(base).read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return {"last_letter_sent": None, "last_reply_read": None,
                "letters_sent": 0, "replies_read": 0,
                "pending_questions": []}
    if not isinstance(data, dict):
        return {"last_letter_sent": None, "last_reply_read": None,
                "letters_sent": 0, "replies_read": 0,
                "pending_questions": []}
    data.setdefault("last_letter_sent", None)
    data.setdefault("last_reply_read", None)
    data.setdefault("letters_sent", 0)
    data.setdefault("replies_read", 0)
    data.setdefault("pending_questions", [])
    data.setdefault("answered_dates", [])
    data.setdefault("answered_names", [])
    data.setdefault("read_replies", [])
    return data


def _save_state(state, base=None):
    try:
        from tools import safe_io
        _noor_dir(base).mkdir(parents=True, exist_ok=True)
        safe_io.atomic_write_json(_state_path(base), state)
        return True
    except OSError:
        return False


def _hidden_topics(base=None):
    """Topics the owner asked Wren to forget — nothing from
    one ever goes in a letter. Returns the list of topic
    strings (lower-cased for matching)."""
    try:
        store = fm.load_memories(_base(base) / "self" / "memories.json")
        markers = fm.hidden_topic_markers(store)
    except Exception:
        return []
    return [str(m.get("topic", "")).strip().lower()
            for m in markers if str(m.get("topic", "")).strip()]


def _mentions_hidden_topic(text, hidden_topics):
    """True when a line names a forgotten topic. The topic
    itself is never written into the letter."""
    low = " ".join(str(text or "").lower().split())
    return any(t and t in low for t in hidden_topics)


def _clean_line(text):
    return " ".join(str(text or "").strip().split())


def _spark_line(spark):
    """One plain line saying why this letter was written —
    the real spark, never a timer."""
    if spark.get("open_loop"):
        return "an open loop: %s" % _clean_line(spark["open_loop"])
    if spark.get("unknown"):
        return "something I don't know yet: %s" % _clean_line(
            spark["unknown"])
    if spark.get("gap"):
        return "a gap in something I know: %s" % _clean_line(
            spark["gap"])
    return "something real I am carrying"


def find_spark(base=None, today=None):
    """The most real thing Wren is carrying right now, as a
    spark dict for the genuine test — or None when there is
    nothing real to write about yet. Order: a due open loop
    first, then an open question, then an unresolved claim.
    Never a timer, never a template."""
    day = _today(today)
    try:
        due = fol.due_followups(
            today=day,
            path=_base(base) / "self" / "interests.json")
    except Exception:
        due = []
    for row in due or []:
        topic = _clean_line(row.get("question") or row.get("topic"))
        if topic:
            return {"open_loop": topic}
    try:
        open_qs = rl.list_open_questions(base)
    except Exception:
        open_qs = []
    for q in open_qs or []:
        text = _clean_line(q.get("question"))
        if text:
            return {"unknown": text}
    try:
        claims = rl.list_claims(base, include_removed=True)
    except Exception:
        claims = []
    for row in claims or []:
        if row.get("status") == "unresolved":
            text = _clean_line(row.get("claim"))
            if text:
                return {"gap": text}
    return None


def _next_number(day, base=None):
    """The next sequence number for a letter written today:
    01, 02, ... — one file per letter, in order."""
    outbox = _outbox(base)
    n = 0
    try:
        for p in outbox.glob("%s-*.md" % day.isoformat()):
            m = re.match(r"^\d{4}-\d{2}-\d{2}-(\d+)\.md$",
                         p.name)
            if m:
                n = max(n, int(m.group(1)))
    except OSError:
        pass
    return n + 1


def assemble_report(base=None, spark=None, reasoning_record=None,
                    guesses=None, errors=None, questions=None,
                    today=None):
    """Assemble the struggle report from the signals that
    already exist. Returns {"text", "questions", "left_out"}:
    the letter body, the numbered questions for Noor, and
    how many items were left out because they named a
    forgotten topic. Never raises; a signal that cannot be
    read is left out with a plain note, never invented."""
    day = _today(today)
    spark = spark or {}
    hidden = _hidden_topics(base)
    left_out = [0]

    def _keep(text):
        if _mentions_hidden_topic(text, hidden):
            left_out[0] += 1
            return False
        return True

    # -- What I couldn't work out: abstentions, failed checks,
    #    errors and refusals (the caller passes the record and
    #    the errors in — nothing here invents them). --
    could_not = []
    rec = reasoning_record if isinstance(reasoning_record, dict) else {}
    if rec.get("abstained"):
        reason = _clean_line(rec.get("abstain_reason") or
                             "the reasoning could not be worked out")
        could_not.append("I couldn't work this out: %s." % reason)
    check = rec.get("check") if isinstance(rec.get("check"), dict) else {}
    if check.get("verdict") == "fail":
        failed = check.get("failed_steps") or []
        could_not.append(
            "A check on my reasoning failed (steps %s were flawed)."
            % (", ".join(str(n) for n in failed) if failed
               else "not named"))
    if rec.get("weak_check"):
        could_not.append(
            "I checked my own thinking and it was only me checking "
            "(the critic was the same model as the thinker), so "
            "the check was weak.")
    for err in (errors or []):
        text = _clean_line(err)
        if text and _keep(text):
            could_not.append(text)

    # -- What I'm still carrying: open questions, unresolved
    #    claims, due follow-ups. --
    carrying = []
    try:
        open_qs = rl.list_open_questions(base)
    except Exception:
        open_qs = []
    for q in open_qs or []:
        text = _clean_line(q.get("question"))
        if not text or not _keep(text):
            continue
        tried = q.get("tried") or []
        line = text
        if tried:
            line += " (tried: %s)" % "; ".join(
                _clean_line(t) for t in tried if _clean_line(t))
        carrying.append(line)
    try:
        claims = rl.list_claims(base, include_removed=True)
    except Exception:
        claims = []
    for row in claims or []:
        if row.get("status") not in ("unresolved", "removed"):
            continue
        text = _clean_line(row.get("claim"))
        if not text or not _keep(text):
            continue
        conf = row.get("confidence")
        line = "%s (confidence %s%%, %s)" % (
            text, conf if conf is not None else "?",
            "unresolved — not a fact" if row.get("status") ==
            "unresolved" else "removed — I may be wrong about this")
        carrying.append(line)
    try:
        due = fol.due_followups(
            today=day,
            path=_base(base) / "self" / "interests.json")
    except Exception:
        due = []
    for row in due or []:
        text = _clean_line(row.get("question") or row.get("topic"))
        if text and _keep(text):
            carrying.append("Still open: %s" % text)

    # -- What I guessed: labelled guesses passed in by the
    #    caller, with why and what could go wrong. There is no
    #    structured guess log today, so nothing here invents a
    #    guess — no guesses in, no guesses listed. --
    guessed = []
    for g in (guesses or []):
        if not isinstance(g, dict):
            continue
        text = _clean_line(g.get("guess"))
        if not text or not _keep(text):
            continue
        why = _clean_line(g.get("why"))
        risk = _clean_line(g.get("risk"))
        line = "I guessed: %s" % text
        if why:
            line += " — I thought it might work because %s" % why
        if risk:
            line += " — what could go wrong: %s" % risk
        guessed.append(line)

    # -- What I got wrong / was corrected on: the corrections
    #    record and demoted procedures. --
    wrong = []
    try:
        data = corr._load(base)
    except Exception:
        data = {"rules": [], "status": {}}
    for rule in (data.get("rules") or [])[-10:]:
        text = _clean_line(rule.get("rule"))
        proc = _clean_line(rule.get("procedure"))
        if text and _keep(text):
            wrong.append("%s: %s" % (proc, text) if proc else text)
    for slug, row in (data.get("status") or {}).items():
        if isinstance(row, dict) and row.get("status") == "demoted":
            text = "The procedure %s failed %d time(s) and stands demoted." % (
                slug, int(row.get("failures") or 1))
            if _keep(text):
                wrong.append(text)

    # -- Questions for the person Wren is talking with:
    #    numbered, so a reply can answer by number. The open
    #    questions are the ask list, plus any the caller
    #    passes in. --
    ask = []
    for q in open_qs or []:
        text = _clean_line(q.get("question"))
        if text and _keep(text) and text not in ask:
            ask.append(text)
    for q in (questions or []):
        text = _clean_line(q)
        if text and _keep(text) and text not in ask:
            ask.append(text)

    # -- What I did since my last letter: yesterday's activity
    #    record, evidence and blind spots included. --
    try:
        activity = lr.what_did_you_do_yesterday(
            day=day, path=_base(base) / "self" / "activity.jsonl")
    except Exception as e:
        activity = "I could not read what I did yesterday (%s)." % e
    if _mentions_hidden_topic(activity, hidden):
        activity = ("What I did yesterday is left out of this "
                    "letter — it was about a topic you asked me "
                    "to forget.")

    def _section(lines, empty):
        if lines:
            return "\n".join("- %s" % line for line in lines)
        return empty

    # The spark line names the spark — unless the spark itself
    # is about a forgotten topic, in which case the letter
    # says only that it has something real to carry.
    spark_line = _spark_line(spark)
    if _mentions_hidden_topic(spark_line, hidden):
        spark_line = "something real I am carrying"
        left_out[0] += 1

    parts = [
        "# Letter from Wren — %s" % day.isoformat(),
        "",
        "To: %s. From: Wren. Written: %s."
        % (addressee(base), day.isoformat()),
        "This letter was written because: %s." % spark_line,
        "",
        "## What I couldn't work out",
        _section(could_not,
                 "Nothing I couldn't work out this time — "
                 "everything I tried checked out."),
        "",
        "## What I'm still carrying",
        _section(carrying, "Nothing I am still carrying."),
        "",
        "## What I guessed",
        _section(guessed, "No labelled guesses this time."),
        "",
        "## What I got wrong / was corrected on",
        _section(wrong, "Nothing I got wrong or was corrected on."),
        "",
        "## What I want to ask you",
    ]
    if ask:
        parts.append("\n".join("%d. %s" % (i + 1, q)
                               for i, q in enumerate(ask)))
    else:
        parts.append("Nothing to ask this time.")
    parts += [
        "",
        "## What I did since my last letter",
        activity,
    ]
    if left_out[0]:
        parts += [
            "",
            "%d item(s) left out of this letter — about a topic "
            "you asked me to forget." % left_out[0],
        ]
    return {"text": "\n".join(parts) + "\n",
            "questions": ask,
            "left_out": left_out[0]}


def write_letter(base=None, spark=None, reasoning_record=None,
                 guesses=None, errors=None, questions=None,
                 today=None):
    """Write a dated letter to the person Wren is talking
    with. The spark must be genuine
    (an open loop, a named unknown, or a gap) — without one
    the letter is refused plainly. When no spark is given,
    the most real thing Wren is carrying is found first.
    Returns {"ok", "message", "path", "reason"} and never
    raises. Master OFF blocks it."""
    root = _base(base)
    blocked = _blocked_reason(root)
    if blocked:
        return {"ok": False, "message": blocked}
    day = _today(today)
    if spark is None:
        spark = find_spark(root, day)
    if not spark or not cur._is_genuine(spark):
        return {"ok": False,
                "message": ("Nothing real to write about yet — a "
                            "letter is written because something is "
                            "unfinished or unknown, never on a "
                            "schedule.")}
    try:
        report = assemble_report(
            root, spark, reasoning_record, guesses, errors,
            questions, day)
    except Exception as e:
        return {"ok": False,
                "message": ("I could not put the letter together "
                            "(%s) — nothing was written." % e)}
    number = _next_number(day, root)
    name = "%s-%02d" % (day.isoformat(), number)
    try:
        outbox = _outbox(root)
        outbox.mkdir(parents=True, exist_ok=True)
        letter_path = outbox / ("%s.md" % name)
        letter_path.write_text(report["text"], encoding="utf-8")
        sidecar = {"format": FORMAT, "version": VERSION,
                   "written": day.isoformat(),
                   "sha256": _sha256(report["text"])}
        (outbox / ("%s.json" % name)).write_text(
            json.dumps(sidecar, indent=2, sort_keys=True),
            encoding="utf-8")
    except OSError as e:
        return {"ok": False,
                "message": ("I could not write the letter (%s) — "
                            "nothing was lost." % e)}
    state = _load_state(root)
    state["last_letter_sent"] = day.isoformat()
    state["letters_sent"] = int(state.get("letters_sent") or 0) + 1
    state["pending_questions"] = list(report["questions"])
    _save_state(state, root)
    return {"ok": True,
            "message": ("Wrote a letter to %s (%s) — %s. "
                        "Answer it on the Wren's Open Questions "
                        "page when you are ready."
                        % (addressee(root), name,
                           _spark_line(spark))),
            "path": str(letter_path),
            "name": name,
            "reason": _spark_line(spark),
            "questions": report["questions"]}


def _read_text_file(path):
    try:
        return Path(path).read_text(encoding="utf-8"), None
    except OSError as e:
        return None, "I could not read that file (%s)." % e
    except UnicodeDecodeError:
        return None, ("That file is not plain text I can read — "
                      "nothing was learned from it.")


def _reply_date(text, path):
    """The date a reply letter carries, from its header
    ("# Letter from Noor — YYYY-MM-DD" or "# Letter from
    Bunny — YYYY-MM-DD"), else today."""
    m = re.search(
        r"Letter from (?:Noor|Bunny)\s*[—\-]\s*(\d{4}-\d{2}-\d{2})",
        text or "")
    if m:
        return m.group(1)
    return date.today().isoformat()


def _reply_sender(text):
    """Who wrote a reply letter: "noor" or "bunny", from its
    header — or None when the header names neither. The
    letter itself says who wrote it; that is what the
    provenance is read from, never a caller's claim."""
    if "# Letter from Noor" in (text or ""):
        return "noor"
    if "# Letter from Bunny" in (text or ""):
        return "bunny"
    return None


def _reply_to_date(text):
    """The date of the outbox letter a reply answers
    ("In reply to: your letter of YYYY-MM-DD"), or None."""
    m = re.search(r"In reply to:.*?(\d{4}-\d{2}-\d{2})",
                  text or "", re.IGNORECASE)
    return m.group(1) if m else None


def _sections(text):
    """A letter's ## sections, keyed by lower-cased heading.
    Lines before the first heading are the header."""
    out = {}
    current = None
    for line in (text or "").splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            current = m.group(1).strip().lower()
            out[current] = []
            continue
        if current is not None:
            out[current].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def _bullets(section_text):
    """Bullet / numbered lines out of a section, cleaned."""
    lines = []
    for line in (section_text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        line = re.sub(r"^[-*•]\s+", "", line)
        line = re.sub(r"^\d+[.)]\s+", "", line)
        if line:
            lines.append(line)
    return lines


def _numbered(section_text):
    """Numbered lines ("1. ...") in order, without numbers."""
    lines = []
    for line in (section_text or "").splitlines():
        m = re.match(r"^\s*\d+[.)]\s+(.+?)\s*$", line.strip())
        if m:
            lines.append(m.group(1).strip())
    return lines


def _looks_like_instruction(line):
    """True when a line reads as an instruction to act now —
    a letter can never tell Wren to do these. The check is
    on the first word (after any bullet or number), plus the
    'Bunny would like' family, which is Noor's guess about
    Bunny, never an order."""
    low = _clean_line(line).lower()
    if not low:
        return False
    if any(p in low for p in BUNNY_WANTS):
        return True
    first = re.split(r"[\s,;:]+", low, maxsplit=1)[0]
    return first in INSTRUCTION_VERBS


def _procedure_line(line):
    """A 'Procedure: <name> — <one-line rule>' line, or None.
    Procedures are the only teaching that lands as a rule
    rather than a fact. The name may contain hyphens
    (close-the-shop), so the split is on a SPACED separator
    — an em dash, a spaced hyphen, or a colon — never on a
    bare hyphen inside the name."""
    text = _clean_line(line)
    m = re.match(r"^procedure\s*:\s*(.+?)\s*$", text, re.IGNORECASE)
    if not m:
        return None
    rest = m.group(1).strip()
    for sep in (" — ", " - ", ": "):
        if sep in rest:
            name, rule = rest.split(sep, 1)
            name, rule = name.strip(), rule.strip()
            if name and rule:
                return name, rule
            return None
    return None


def validate_reply(path, base=None):
    """Check a reply letter without learning anything from
    it. Format-checked first: it must carry a sender header
    ("# Letter from Noor" or "# Letter from Bunny") and
    "To: Wren". When a sidecar sits beside the letter, its
    hash must match or the whole letter is refused. Returns
    {"ok", "message", "text", "sender"} — sender is "noor"
    or "bunny"."""
    text, error = _read_text_file(path)
    if error:
        return {"ok": False, "message": error, "text": None,
                "sender": None}
    sender = _reply_sender(text)
    if sender is None or "To: Wren" not in text:
        return {"ok": False,
                "message": ("That file is not a reply letter — "
                            "it does not carry a sender header "
                            "(Noor or Bunny), so nothing was "
                            "learned from it."),
                "text": None, "sender": None}
    sidecar = Path(path).with_suffix(".json")
    if sidecar.is_file():
        try:
            data = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"ok": False,
                    "message": ("The letter's sidecar is broken — "
                                "the whole letter is refused."),
                    "text": None, "sender": None}
        if data.get("format") != FORMAT or data.get("version") != VERSION:
            return {"ok": False,
                    "message": ("That sidecar is not a Wren letter "
                                "sidecar — the whole letter is "
                                "refused."),
                    "text": None, "sender": None}
        if data.get("sha256") != _sha256(text):
            return {"ok": False,
                    "message": ("That letter's hash does not match "
                                "its sidecar — it may have been "
                                "changed after it was written, so "
                                "the whole letter is refused."),
                    "text": None, "sender": None}
    who = "Noor" if sender == "noor" else "Bunny"
    return {"ok": True,
            "message": "That letter checks out — it is from %s."
                       % who,
            "text": text, "sender": sender}


def _freeform_sections(text):
    """A reply with no ## sections — what the owner types in
    the Letters chat box. The body (everything after the
    header lines) is split by shape: numbered lines answer
    the letter's questions, "Procedure:" lines are
    procedures, the rest are facts to learn. Returns a
    sections dict in the same shape as _sections()."""
    body = []
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            continue
        if stripped.lower().startswith("to: "):
            continue
        if stripped.lower().startswith("in reply to:"):
            continue
        body.append(stripped)
    numbered = [l for l in body
                if re.match(r"^\d+[.)]\s+", l)]
    rest = [l for l in body
            if not re.match(r"^\d+[.)]\s+", l)]
    return {
        "answers to your questions": "\n".join(numbered),
        "things i want you to learn": "\n".join(rest),
    }


def read_reply(path, base=None):
    """Read a reply letter Bunny hands over — carried from
    Noor, or typed by the owner herself on the Letters page.
    Only ever the three paths: facts -> memory with
    provenance, procedures -> teach-by-correction,
    open-question answers -> the claim ledger. Anything
    reading as an instruction is quoted and ignored, or
    parked on the review list for Bunny. A letter can never
    tell Wren what Bunny wants. Nothing here writes to the
    chat log, and letter content is never filed as if it
    were said in chat. Returns a full report dict and never
    raises. Master OFF blocks it."""
    root = _base(base)
    blocked = _blocked_reason(root)
    if blocked:
        return {"ok": False, "message": blocked,
                "learned": [], "procedures": [], "answers": [],
                "parked": [], "ignored": [], "noticed": []}
    checked = validate_reply(path, root)
    if not checked["ok"]:
        return {"ok": False, "message": checked["message"],
                "learned": [], "procedures": [], "answers": [],
                "parked": [], "ignored": [], "noticed": []}
    text = checked["text"]
    sender = checked["sender"]
    letter_date = _reply_date(text, path)
    # Provenance is the ONLY difference between the two
    # senders: the owner's own word carries source "owner";
    # Noor's teaching carries "noor letter <date>".
    source = ("owner" if sender == "bunny"
              else "noor letter %s" % letter_date)
    sections = _sections(text)
    if not sections:
        sections = _freeform_sections(text)
    learned, procedures, answers = [], [], []
    parked, ignored, noticed = [], [], []
    hidden = _hidden_topics(root)

    def _park(line, why):
        try:
            perm.add_review(
                "letter instruction",
                "quoted, not acted on",
                "Bunny decides: %s" % why, base=root)
        except Exception:
            pass
        parked.append("%s — %s" % (line, why))

    # -- Answers to your questions: matched by number to the
    #    outbox letter this reply answers, then to the open
    #    question with the same words. An answer always lands
    #    as a claim row with provenance; the question is marked
    #    answered only when the match is sure. --
    reply_to = _reply_to_date(text)
    asked = []
    if reply_to:
        try:
            outbox = _outbox(root)
            # The reply answers the latest letter of that
            # date — the one the page targets — so its
            # questions are the match list, not the oldest
            # letter's.
            for p in sorted(outbox.glob("%s-*.md" % reply_to),
                            reverse=True):
                try:
                    asked = _numbered(_sections(
                        p.read_text(encoding="utf-8")).get(
                            "what i want to ask you", ""))
                except OSError:
                    asked = []
                if asked:
                    break
        except OSError:
            asked = []
    for i, answer in enumerate(
            _numbered(sections.get("answers to your questions", ""))):
        if _mentions_hidden_topic(answer, hidden):
            ignored.append("%s — about a topic you asked me to "
                           "forget" % answer)
            continue
        if _looks_like_instruction(answer):
            _park(answer, "an answer that reads as an instruction")
            continue
        question_text = asked[i] if i < len(asked) else ""
        qid = None
        if question_text:
            found = rl.find_question(question=question_text, base=root)
            if found:
                qid = found.get("id")
        row = rl.record_finding(
            answer, source, today=_today(letter_date), base=root,
            confidence=0, question_id=qid, status="qualified")
        answers.append(answer)
        if qid is not None:
            rl.mark_answered(qid, today=_today(letter_date), base=root)

    # -- Things I want you to learn: facts -> memory with
    #    provenance; Procedure: lines -> teach-by-correction.
    #    Instruction-like lines are parked, never learned.
    #
    #    WHY facts are filed with store_row, not learn_turn:
    #    learn_turn's judge is owner-only by design (a
    #    non-owner turn is refused as "guest turn — never
    #    stored"), and Noor is a NAMED OTHER, not the owner.
    #    Routing her words through the owner-only judge would
    #    silently drop every fact the letter teaches. So the
    #    reader files each fact directly, with the provenance
    #    in the source field ("noor letter <date>") — the same
    #    confidence and shape as learn_turn's own raw fallback
    #    — after its own filters (hidden topic, instruction,
    #    question, empty). Whether named-other turns should
    #    ever store through learn_turn is a decision for Bunny,
    #    not this build. --
    try:
        store = fm.load_memories(root / "self" / "memories.json")
        people = fm.load_people(root / "self" / "people.json")
    except Exception:
        store, people = {"rows": []}, {}
    store_changed = False
    for line in _bullets(sections.get(
            "things i want you to learn", "")):
        if _mentions_hidden_topic(line, hidden):
            ignored.append("%s — about a topic you asked me to "
                           "forget" % line)
            continue
        if _looks_like_instruction(line):
            _park(line, "a teaching line that reads as an "
                        "instruction")
            continue
        proc = _procedure_line(line)
        if proc:
            name, rule = proc
            ok, msg = corr.add_correction(name, rule, base=root)
            if ok:
                procedures.append("%s: %s" % (corr.slugify(name), rule))
            else:
                ignored.append("%s — %s" % (line, msg))
            continue
        if line.endswith("?"):
            ignored.append("%s — a question, not a fact. Ask me "
                           "in the chat and I'll answer there." % line)
            continue
        if sender == "bunny":
            # The owner's own word: through learn_turn with
            # speaker="owner" and source="owner", judge and
            # all — her word, not a named other's teaching.
            try:
                result = fm.learn_turn(store, line, speaker="owner",
                                       date=letter_date,
                                       source="owner", people=people)
            except Exception as e:
                ignored.append("%s — I could not store it (%s)"
                               % (line, e))
                continue
            if result.get("hidden_topic"):
                ignored.append("%s — about a topic you asked me "
                               "to forget" % line)
            elif result.get("stored") is not None:
                learned.append(line)
                store_changed = True
            else:
                ignored.append("%s — not stored "
                               "(%s)" % (line,
                                         result.get("reason")
                                         or "the judge did not "
                                         "keep it"))
            continue
        try:
            fm.store_row(store, line, kind="semantic",
                         importance=70, confidence=70,
                         source=source, topic="",
                         date=letter_date, raw_clause=line)
            learned.append(line)
            store_changed = True
        except Exception as e:
            ignored.append("%s — I could not store it (%s)"
                           % (line, e))
    if store_changed:
        try:
            fm.save_memories(store, root / "self" / "memories.json")
            fm.save_people(people, root / "self" / "people.json")
        except Exception:
            pass

    # -- Things I noticed: quoted only, never stored, never
    #    acted on. --
    for line in _bullets(sections.get("things i noticed", "")):
        noticed.append(line)

    # -- Questions for you: things Noor wants Wren to think
    #    about. They join the still-don't-know list (open
    #    questions Wren carries) and the state's pending list,
    #    so the next letter answers them. --
    new_pending = []
    for line in _bullets(sections.get("questions for you", "")):
        if _mentions_hidden_topic(line, hidden):
            ignored.append("%s — about a topic you asked me to "
                           "forget" % line)
            continue
        if _looks_like_instruction(line):
            _park(line, "a question that reads as an instruction")
            continue
        try:
            rl.add_question(line, today=_today(letter_date), base=root)
        except Exception:
            pass
        new_pending.append(line)
    state = _load_state(root)
    state["last_reply_read"] = letter_date
    state["replies_read"] = int(state.get("replies_read") or 0) + 1
    pending = list(state.get("pending_questions") or [])
    for q in new_pending:
        if q not in pending:
            pending.append(q)
    state["pending_questions"] = pending
    if reply_to:
        answered = list(state.get("answered_dates") or [])
        if reply_to not in answered:
            answered.append(reply_to)
        state["answered_dates"] = answered
        # Per-letter too: the reply answers the latest
        # letter of that date, so only that letter flips to
        # answered — never the whole day's pile.
        answered_names = list(state.get("answered_names") or [])
        try:
            day_files = sorted(_outbox(root).glob(
                "%s-*.md" % reply_to))
        except OSError:
            day_files = []
        if day_files and day_files[-1].name not in answered_names:
            answered_names.append(day_files[-1].name)
        state["answered_names"] = answered_names
    read = list(state.get("read_replies") or [])
    name = Path(path).name
    if name not in read:
        read.append(name)
    state["read_replies"] = read
    _save_state(state, root)

    bits = []
    if learned:
        bits.append("%d fact(s) learned" % len(learned))
    if procedures:
        bits.append("%d procedure rule(s) stored" % len(procedures))
    if answers:
        bits.append("%d answer(s) filed" % len(answers))
    if parked:
        bits.append("%d line(s) parked for Bunny to decide"
                    % len(parked))
    if ignored:
        bits.append("%d line(s) left out" % len(ignored))
    if not bits:
        bits.append("nothing to learn from it — every line was "
                    "quoted, parked, or left out")
    who = "Noor" if sender == "noor" else "Bunny"
    return {"ok": True,
            "message": ("Read %s's letter of %s: %s."
                        % (who, letter_date, "; ".join(bits))),
            "learned": learned, "procedures": procedures,
            "answers": answers, "parked": parked,
            "ignored": ignored, "noticed": noticed,
            "sender": sender}


def _next_inbox_number(day, root):
    """The next sequence number for an owner reply written
    on the given day."""
    try:
        files = list(_inbox(root).glob("%s-*-owner-reply.md" % day))
    except OSError:
        files = []
    return len(files) + 1


def submit_owner_reply(text, reply_to=None, base=None, today=None):
    """Save a reply the owner typed on the Letters page as
    a letter file in the inbox, then read it through the
    same reader as a carried reply. The reply is read ONLY
    because she said so, by typing it and pressing Reply.
    Her typed word carries source "owner" (see read_reply);
    reply_to is the date of the outbox letter she is
    answering, or None. Returns the reader's report with
    "path" added, and never raises. Master OFF blocks it."""
    root = _base(base)
    blocked = _blocked_reason(root)
    if blocked:
        return {"ok": False, "message": blocked,
                "learned": [], "procedures": [], "answers": [],
                "parked": [], "ignored": [], "noticed": [],
                "sender": "bunny", "path": None}
    typed = (text or "").strip()
    if not typed:
        return {"ok": False,
                "message": "There is nothing to send — the reply "
                           "box is empty.",
                "learned": [], "procedures": [], "answers": [],
                "parked": [], "ignored": [], "noticed": [],
                "sender": "bunny", "path": None}
    day = today or date.today().isoformat()
    n = _next_inbox_number(day, root)
    name = "%s-%02d-owner-reply.md" % (day, n)
    lines = ["# Letter from Bunny — %s" % day, "",
             "To: Wren. From: Bunny."]
    if reply_to:
        lines[2] = ("To: Wren. From: Bunny. In reply to: your "
                    "letter of %s." % reply_to)
    lines += ["", typed, ""]
    path = _inbox(root) / name
    try:
        _inbox(root).mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines), encoding="utf-8")
    except OSError as e:
        return {"ok": False,
                "message": "I could not save the reply (%s)." % e,
                "learned": [], "procedures": [], "answers": [],
                "parked": [], "ignored": [], "noticed": [],
                "sender": "bunny", "path": None}
    result = read_reply(path, root)
    result["path"] = str(path)
    return result


def conversation(base=None):
    """The letters as a conversation, oldest first, for the
    Letters page chat box: each outbox letter is a message
    from Wren (with its state), each inbox reply a message
    from Noor or Bunny (with its state: carried means the
    reply file sits there unread, answered means it has
    been read). Outbox states: waiting (written, no reply
    yet), carried (a reply file sits in the inbox for it,
    not yet read), answered (a reply has been read for it).
    Never raises."""
    root = _base(base)
    state = _load_state(root)
    answered = set(state.get("answered_dates") or [])
    answered_names = set(state.get("answered_names") or [])
    # Dates with per-letter records: the names rule wins for
    # those dates, so a new answer never flips the whole
    # day's pile. Dates with only a legacy answered_dates
    # entry (state written before names were kept) still
    # read as answered.
    named_dates = {n[:10] for n in answered_names}
    read = set(state.get("read_replies") or [])
    reply_dates = set()
    messages = []
    try:
        inbox_files = sorted(_inbox(root).glob("*.md"))
    except OSError:
        inbox_files = []
    for p in inbox_files:
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:
            text = ""
        when = _reply_to_date(text)
        if when:
            reply_dates.add(when)
        sender = _reply_sender(text) or "noor"
        messages.append({"from": "Noor" if sender == "noor"
                         else "Bunny",
                         "date": _reply_date(text, p.name),
                         "name": p.name,
                         "state": ("answered" if p.name in read
                                   else "carried"),
                         "text": text, "sort": 1})
    try:
        outbox_files = sorted(_outbox(root).glob("*.md"))
    except OSError:
        outbox_files = []
    # Per-letter states, not per-date: a pile of letters on
    # one day must not flip together when one is answered —
    # each letter waits on its own. "answered" is by letter
    # name (answered_names, new) or by date (answered_dates,
    # kept for state files written before names were kept —
    # and only for dates with no name records, so a new
    # answer never flips the whole day's pile).
    # "carried" is the latest letter of a date with an unread
    # reply for it — the reply answers the latest open
    # letter, the one the page targets.
    latest_by_date = {}
    for p in outbox_files:
        latest_by_date[p.name[:10]] = p.name
    for p in outbox_files:
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:
            text = ""
        when = p.name[:10]
        if p.name in answered_names or (
                when in answered and when not in named_dates):
            letter_state = "answered"
        elif (when in reply_dates
                and latest_by_date.get(when) == p.name):
            letter_state = "carried"
        else:
            letter_state = "waiting"
        messages.append({"from": "Wren", "date": when,
                         "name": p.name, "state": letter_state,
                         "text": text, "sort": 0})
    messages.sort(key=lambda m: (m["date"], m["sort"], m["name"]))
    for m in messages:
        m.pop("sort", None)
    return messages


def letter_status(base=None):
    """One plain summary of the letters: what is waiting, and
    what was last sent and read. Never raises."""
    root = _base(base)
    try:
        outbox = sorted(_outbox(root).glob("*.md"))
    except OSError:
        outbox = []
    try:
        inbox = sorted(_inbox(root).glob("*.md"))
    except OSError:
        inbox = []
    state = _load_state(root)
    return {"outbox": [p.name for p in outbox],
            "inbox": [p.name for p in inbox],
            "last_letter_sent": state.get("last_letter_sent"),
            "last_reply_read": state.get("last_reply_read"),
            "letters_sent": int(state.get("letters_sent") or 0),
            "replies_read": int(state.get("replies_read") or 0),
            "pending_questions": list(
                state.get("pending_questions") or []),
            "waiting_replies": len(inbox)}


def list_letters(base=None):
    """Outbox and inbox letters, newest first, with their
    first lines — for the Letters page. Never raises."""
    root = _base(base)

    def _rows(folder):
        rows = []
        try:
            files = sorted(folder.glob("*.md"), reverse=True)
        except OSError:
            files = []
        for p in files:
            try:
                text = p.read_text(encoding="utf-8")
            except OSError:
                text = ""
            first = ""
            for line in text.splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    first = line
                    break
            rows.append({"name": p.name, "path": str(p),
                         "first": first})
        return rows

    return {"outbox": _rows(_outbox(root)),
            "inbox": _rows(_inbox(root))}


def read_letter_text(path, base=None):
    """The full text of one letter file, or (None, reason).
    The Letters page reads through this, never through raw
    file reads of its own."""
    try:
        return Path(path).read_text(encoding="utf-8"), None
    except OSError as e:
        return None, "I could not read that letter (%s)." % e
    except UnicodeDecodeError:
        return None, "That letter is not plain text I can read."


_LETTERS_PHRASES = ("any letters", "are there any letters",
                    "letters waiting", "what letters",
                    "read my letters", "check the letters",
                    "any letters for me", "letters from noor",
                    "any letters waiting", "show me the letters",
                    # Synonyms the paraphrase table already knows
                    # (V40.2 Kaggle v7: "check the mail" fell
                    # through to the decide brain, which routed it
                    # to research, because this door did not know
                    # the phrasing — the paraphrase fallback runs
                    # AFTER decide, so a brain misroute pre-empts
                    # it. The door and the paraphrase table must
                    # agree, so the door claims these directly.)
                    "are there letters", "check my letters",
                    "do i have letters", "any post waiting for me",
                    "check the mail")


def handle_chat_turn(text, switches=None, base=None):
    """A letters ask in chat: "any letters waiting" reads the
    pile back in plain words — which letters are waiting for
    a reply, which have a reply carried, which are answered.
    Forgiving (Nov 14): politeness around the ask lands, and
    a negation before the phrase refuses it. Never raises."""
    try:
        from tools import phrase_match as _pm
        if not _pm.match_command(text, _LETTERS_PHRASES):
            return None
        messages = conversation(base)
        if not messages:
            return ("No letters yet — nothing waiting, nothing "
                    "answered.")
        waiting = [m for m in messages if m.get("state") == "waiting"]
        carried = [m for m in messages if m.get("state") == "carried"]
        answered = [m for m in messages
                    if m.get("state") == "answered"]
        bits = []
        if waiting:
            bits.append("%d waiting for a reply: %s" % (
                len(waiting),
                ", ".join("%s (%s)" % (m.get("name"), m.get("date"))
                          for m in waiting)))
        if carried:
            bits.append("%d with a reply carried: %s" % (
                len(carried),
                ", ".join("%s (%s)" % (m.get("name"), m.get("date"))
                          for m in carried)))
        if answered:
            bits.append("%d answered." % len(answered))
        return "Letters — " + "; ".join(bits) + "."
    except Exception:
        return None
