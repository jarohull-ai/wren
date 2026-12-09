"""Guide-held self-summary for Wren PC (V28, item 9).

Bunny's order (Nov 16 ~02:02-02:19): the AI holds a short
brief summary of itself ALL THE TIME as part of who it is —
held by the GUIDE layer all the time, NOT in the LLM's
context. The summary stays OUT of the prompt by default; the
guide layer reads the FULL summary plus the situation before
the brain is called and steers through DECISIONS (which door,
what tone, whether swearing fits, who matters most). The
only prompt tokens the summary ever costs are the on-demand
injection on a turn asking about the self — phone: a sentence;
large: the full short summary. Ordinary turns carry nothing.

The honest limit, said plainly (the plan): a model only uses
what it sees in its context window. There is no secret
channel into it. So the guide steers what CODE decides around
the brain — the doors, the follow-ups, the fixed style line
it picks among, the injection on a self-question — and never
pretends the brain feels the summary on an ordinary turn.
The brain's words still match the summary's spirit because
the guide's decisions shape what the brain is asked to do,
and on a self-question the brain is given the words.

The summary file is DATA, not code (self/self_summary.json):
the AI writes and updates it itself, in its own words, via
the self-access door (permission gate first, announced in
plain words, journaled). The owner can correct it ("that's
not you") and the correction sticks; a brushed-off item
drops forever. The TRUST list stays proposal-only, owner
answers — caring is a feeling (the AI's own), trusting is a
permission (the owner's call) — so a line that tries to set
trust is refused here, never stored.

The guide NEVER raises: a missing or corrupt summary means
the guide does nothing and the brain runs exactly as before.
The Master switch stops the guide too (same as every other layer).
Stdlib only.
"""

import json
import re
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

# The summary stays SHORT by design — updated, not grown.
MAX_SUMMARY_LINES = 8
MAX_SUMMARY_CHARS = 600

# A self-question: a turn asking about the AI itself. The
# only turns that ever cost the summary's prompt tokens.
SELF_Q_RES = (
    re.compile(r"\bwho are you\b", re.I),
    re.compile(r"\bwhat are you\b", re.I),
    re.compile(r"\btell me about yourself\b", re.I),
    re.compile(r"\bwho do you (?:care about|love|like)\b", re.I),
    re.compile(r"\bwhat do you (?:like|love|want|think|feel|believe)\b",
               re.I),
    re.compile(r"\bwhat('s| is) your (?:favourite|favorite|opinion|"
               r"humou?r|personality)\b", re.I),
    re.compile(r"\bdo you (?:like|love|hate|swear|curse)\b", re.I),
    re.compile(r"\bwho matters (?:most )?to you\b", re.I),
    re.compile(r"\bwhat kind of (?:person|ai|companion) are you\b", re.I),
    re.compile(r"\bdescribe yourself\b", re.I),
    # V40.10 embodiment (self-understanding design, Piece 4):
    # where Wren lives and what it runs on — answered from
    # the guide's own knowledge (the kernel lines), not sent
    # to the brain as an open question. Close variants
    # included; "where does Bunny live" and "what are you
    # running" do NOT match — the "do you" / "on" is the
    # difference between asking about Wren and anything else.
    re.compile(r"\bwhere do you live\b", re.I),
    re.compile(r"\bwhat are you running on\b", re.I),
    re.compile(r"\bare you (?:on )?a computer\b", re.I),
    re.compile(r"\bare you a program on a computer\b", re.I),
    re.compile(r"\bwhat computer are you (?:on|running on)\b", re.I),
)

# The fixed style lines the guide picks among (the same three
# the kernel already uses — the guide chooses, it never
# invents a style line). A summary that says it wants to be
# brief gets the short line; one that wants full answers gets
# the full line; anything else leaves the tier's own style.
TONE_WORDS = {
    "short": ("brief", "short", "terse", "concise", "few words"),
    "full": ("full", "detailed", "thorough", "long", "reasoning",
             "explain"),
}
SWEAR_WORDS = {
    True: ("swear freely", "swear when", "swear a lot", "i swear",
           "profanity is fine", "cuss"),
    False: ("never swear", "don\'t swear", "do not swear", "keep it clean",
            "no swearing", "no profanity"),
}


def _summary_path(base=None):
    return (Path(base) / "self" / "self_summary.json"
            if base else BASE / "self" / "self_summary.json")


def _blank_summary():
    return {"version": 1, "updated": "", "lines": [], "dearest": [],
            "brushed_off": [],
            "review_watermark": {"row_id": 0, "date": ""}}


def load_summary(base=None):
    """The summary dict, or a blank one when the file is
    missing or corrupt. Never raises — a missing summary
    means the guide does nothing, and the brain runs exactly
    as before."""
    try:
        data = json.loads(_summary_path(base).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return _blank_summary()
    if not isinstance(data, dict):
        return _blank_summary()
    out = _blank_summary()
    out.update({k: v for k, v in data.items() if k in out})
    if not isinstance(out.get("lines"), list):
        out["lines"] = []
    if not isinstance(out.get("dearest"), list):
        out["dearest"] = []
    if not isinstance(out.get("brushed_off"), list):
        out["brushed_off"] = []
    if not isinstance(out.get("review_watermark"), dict):
        out["review_watermark"] = {"row_id": 0, "date": ""}
    out["lines"] = [str(v) for v in out["lines"] if str(v).strip()]
    out["dearest"] = [str(v) for v in out["dearest"] if str(v).strip()]
    out["brushed_off"] = [str(v) for v in out["brushed_off"]
                          if str(v).strip()]
    return out


def save_summary(data, base=None):
    """Write the summary atomically. Returns True on success.
    (atomic_write_json returns None on success and raises on
    failure, so success is the absence of an exception.)"""
    try:
        from tools import safe_io
        data = dict(data or {})
        data["updated"] = date.today().isoformat()
        safe_io.atomic_write_json(_summary_path(base), data)
        return True
    except Exception:
        return False


def summary_lines(summary):
    """The summary as plain lines, in the AI's own words —
    the lines it wrote, plus who matters most, each on its
    own line. [] when nothing is written yet."""
    summary = summary or {}
    lines = [str(v) for v in (summary.get("lines") or [])
             if str(v).strip()]
    dearest = [str(v) for v in (summary.get("dearest") or [])
               if str(v).strip()]
    if dearest:
        lines.append("The people who matter most to me: "
                     + ", ".join(dearest) + ".")
    return lines


def is_self_question(text):
    """True when the turn asks about the AI itself — the only
    turns that ever get the on-demand injection."""
    if not text or not str(text).strip():
        return False
    return any(p.search(str(text)) for p in SELF_Q_RES)


def injection_text(summary, tier):
    """The tier-sized summary for a self-question. Phone/low:
    a sentence. Mid: up to three lines. High/large: the full
    short summary. An empty summary says so plainly, never
    invents — the brain is told there is nothing written yet,
    so it says so instead of making something up."""
    lines = summary_lines(summary)
    if not lines:
        return ("I have not written a summary of myself yet — say "
                "so plainly if asked, never invent one.")
    joined = " ".join(lines)
    low = (tier or "mid") in ("low", "phone")
    if low:
        # One sentence: the first line, cut at its first
        # sentence end when there is one.
        first = lines[0]
        m = re.search(r"[.!?]\s", first)
        return first[:m.end()].strip() if m else first.strip()
    if (tier or "mid") in ("mid", "small", "medium"):
        return " ".join(lines[:3])
    return joined


def _guide_off(switches):
    """True when the guide must do nothing: the Master switch
    off. The switches dict is the live
    one when given; without it the guide reads the file."""
    try:
        sw = switches
        if sw is None:
            from tools import switches_info as _swmod
            sw = _swmod.read_switches()
        if not isinstance(sw, dict):
            return False
        if not sw.get("master", True):
            return True
    except Exception:
        return False
    return False


def _tone_from_lines(lines):
    joined = " ".join(lines).lower()
    for tone, words in TONE_WORDS.items():
        if any(w in joined for w in words):
            return tone
    return None


def _swearing_from_lines(lines):
    joined = " ".join(lines).lower()
    for value, words in SWEAR_WORDS.items():
        if any(w in joined for w in words):
            return value
    return None


# Recent actions for the guide (V40.10, self-understanding
# design Piece 5): the action ledger, read through the
# EXISTING ledger API only — recent(base, n) — imported
# locally, never raising. The ledger worker owns the ledger
# module; this helper only formats what recent() returns.
# One short plain line per entry, newest first, each at most
# 200 chars: "<canonical> for <for_whom> — <outcome>", with
# the short said/did in quotes when there is one, so the
# guide (and the review) can see what Wren did, what it
# said, and whether it worked. [] when the ledger is empty
# or unreadable — never an exception, never a stale copy.
RECENT_ACTIONS_N = 5
MAX_ACTION_LINE_CHARS = 200


def _recent_action_lines(base=None, n=RECENT_ACTIONS_N):
    """The recent action-ledger entries as short plain lines,
    newest first. [] when the ledger is empty, corrupt, or
    unreadable. Never raises."""
    try:
        from tools import action_ledger as _almod
        entries = _almod.recent(base, n=n)
    except Exception:
        return []
    lines = []
    try:
        for row in entries or []:
            if not isinstance(row, dict):
                continue
            canon = " ".join(str(row.get("canonical")
                                 or row.get("action") or "")
                             .split())
            who = " ".join(str(row.get("for_whom") or "owner")
                           .split())
            outcome = " ".join(str(row.get("outcome") or "ok")
                               .split())
            said = " ".join(str(row.get("said") or "").split())
            did = " ".join(str(row.get("did") or "").split())
            quote = said or did
            if canon:
                line = "%s for %s — %s" % (canon, who, outcome)
            elif quote:
                line = "said for %s — %s" % (who, outcome)
            else:
                continue
            if quote:
                line += ' ("%s")' % quote
            lines.append(line[:MAX_ACTION_LINE_CHARS])
    except Exception:
        return []
    return lines


def steer(text, summary=None, switches=None, base=None, tier="mid",
          voice=None):
    """The guide's steering for one turn — a DECISION, not
    prompt tokens. Reads the FULL summary fresh every turn,
    never a stale cached copy — and the learned voice with
    it (V28, item 8): how the owner taught Wren to sound
    steers the tone and the swearing too, the same way the
    summary's lines do. It also reads the situation model
    fresh every turn (Nov 21, deeper understanding,
    direction 1): what is going on steers the same way the
    summary does — which door fits, what tone, who matters —
    and the situation text rides back in the result so the
    caller can put it in the brain's context. It also reads
    the recent action ledger fresh every turn (V40.10): what
    Wren just did rides back as "recent_actions" — short
    plain lines, newest first — so the caller can put what
    Wren did next to the situation, in the same fixed order.
    Returns {"tone", "swearing", "dearest", "inject",
    "inject_text", "situation", "recent_actions"}; every value
    is None or empty when the guide is off or the summary is
    empty. Never raises."""
    empty = {"tone": None, "swearing": None, "dearest": [],
             "inject": False, "inject_text": "", "situation": "",
             "recent_actions": []}
    try:
        if _guide_off(switches):
            return empty
        summary = load_summary(base) if summary is None else summary
        lines = summary_lines(summary)
        if voice is None:
            try:
                from tools import persona as _personamod
                _vpath = (Path(base) / "self" / "selfvoice.json"
                          if base else None)
                voice = _personamod.learned_voice(_vpath)
            except Exception:
                voice = []
        lines = lines + [str(v) for v in (voice or [])
                         if str(v).strip()]
        dearest = [str(v) for v in (summary or {}).get("dearest") or []]
        out = dict(empty)
        out["tone"] = _tone_from_lines(lines)
        out["swearing"] = _swearing_from_lines(lines)
        out["dearest"] = dearest
        # The situation model, read fresh like the summary:
        # what is going on, in plain lines, for the caller's
        # context — "" when nothing is recorded. A failure
        # reads as no situation, never a broken steer.
        try:
            from tools import dialogue_state as _dsmod
            out["situation"] = _dsmod.situation_text(base=base)
        except Exception:
            out["situation"] = ""
        # The recent actions, read fresh the same way: what
        # Wren just did and said, and whether it worked — []
        # when the ledger is empty or unreadable, never a
        # broken steer.
        out["recent_actions"] = _recent_action_lines(base=base)
        if is_self_question(text):
            out["inject"] = True
            out["inject_text"] = injection_text(summary, tier)
        return out
    except Exception:
        return empty


def injection_block(text, tier="mid", base=None, switches=None):
    """The summary block to insert after the kernel on a
    self-question, or "" on any other turn. The caller puts
    it after the kernel (the kernel stays first) and inside
    the budget trimmer's head, so it is shed only under
    extreme pressure, after the memory rows."""
    try:
        if _guide_off(switches):
            return ""
        if not is_self_question(text):
            return ""
        summary = load_summary(base)
        body = injection_text(summary, tier)
        return ("About myself, in my own words: %s" % body) if body else ""
    except Exception:
        return ""


def _is_brushed_off(summary, line):
    low = (line or "").strip().lower()
    if not low:
        return False
    return any(low == str(b).strip().lower()
               for b in (summary or {}).get("brushed_off") or [])


def update_summary(line, source="self", base=None, dearest=None):
    """The writer: the AI's own decision, in its own words,
    or the owner's correction (source="owner"). Goes through
    the self-access door — permission gate first, announced
    in plain words, journaled — so the owner always sees what
    it changed about itself. Returns (ok, message). A
    brushed-off line is never re-added. A line that tries to
    set TRUST is refused: trust stays proposal-only, the
    owner answers. The summary stays short: at the cap the
    oldest line is replaced, never grown."""
    try:
        from tools import self_access as _samod
    except Exception:
        return False, "The self-access door is not available."
    line = " ".join(str(line or "").split())
    summary = load_summary(base)
    if dearest:
        name = " ".join(str(dearest).split())
        if not name:
            return False, "Give the person's name."
        if _is_brushed_off(summary, name):
            return False, ("That name was brushed off — it stays out "
                           "of who matters most to me.")
        if name.lower() in [d.lower() for d in summary["dearest"]]:
            return True, "%s already matters most to me." % name
        summary["dearest"].append(name)
        if not save_summary(summary, base):
            return False, "I could not save that — it is not stored."
        _samod.record_change(
            "self_summary", "dearest: %s" % name,
            "I decided %s matters most to me." % name, base=base)
        return True, "%s matters most to me now." % name
    if not line:
        return False, "Give the line itself, in your own words."
    low = line.lower()
    if re.search(r"\b(trust|trusted)\b", low) and \
            re.search(r"\b(add|trust|let)\b", low):
        return False, ("Trust is the owner's call, not mine to set — "
                       "I can propose someone, and she answers. That "
                       "line is not stored.")
    if _is_brushed_off(summary, line):
        return False, ("That was brushed off — it stays out of who "
                       "I am.")
    if line.lower() in [str(v).strip().lower()
                        for v in summary["lines"]]:
        return True, "That is already how I see myself."
    replaced = ""
    if len(summary["lines"]) >= MAX_SUMMARY_LINES or \
            sum(len(v) for v in summary["lines"]) + len(line) \
            > MAX_SUMMARY_CHARS:
        replaced = summary["lines"].pop(0) if summary["lines"] else ""
    summary["lines"].append(line)
    if not save_summary(summary, base):
        return False, "I could not save that — it is not stored."
    detail = line if not replaced else "%s (replacing: %s)" % (line,
                                                                replaced)
    _samod.record_change("self_summary", detail,
                         "I changed how I see myself: %s" % line,
                         base=base)
    return True, "That is how I see myself now."


def correct_summary(line, base=None):
    """The owner's correction: "that's not you". Removes the
    line from the summary and records it brushed-off, so it
    never returns. Returns (ok, message)."""
    try:
        from tools import self_access as _samod
    except Exception:
        return False, "The self-access door is not available."
    line = " ".join(str(line or "").split())
    if not line:
        return False, "Tell me which line is not you."
    summary = load_summary(base)
    low = line.lower()
    lines_before = len(summary["lines"])
    dearest_before = len(summary["dearest"])
    summary["lines"] = [v for v in summary["lines"]
                        if str(v).strip().lower() != low]
    summary["dearest"] = [v for v in summary["dearest"]
                          if str(v).strip().lower() != low]
    removed = len(summary["lines"]) != lines_before or \
        len(summary["dearest"]) != dearest_before
    if not any(str(b).strip().lower() == low
               for b in summary["brushed_off"]):
        summary["brushed_off"].append(line)
    if not save_summary(summary, base):
        return False, "I could not save that — it is not stored."
    _samod.record_change("self_summary", "brushed off: %s" % line,
                         "You said that is not me, so I took it out "
                         "and I will not bring it back.",
                         base=base)
    if removed:
        return True, ("That is not me — I took it out, and I will not "
                      "bring it back.")
    return True, ("That was not in how I see myself, but I noted it "
                  "brushed off, so I will not pick it up.")


# --- Verify-and-reflect (V36, plan step 5) -------------------------
# After every job and every chat-direct action, the guide
# checks the outcome against what was asked — Reflexion-style,
# but with REAL signals only, never a new LLM call for the
# check itself: a tool error, an empty result, a refusal, a
# user correction, or a needs-you stop. On failure the guide
# writes a one-line plain-language lesson to the corrections
# store (as a "do_channel:<action>" lesson for direct actions,
# under the procedure's own name for jobs) and demotes the
# procedure, so the lesson is shown back next time the same
# kind of job runs. A clean run clears the demotion. A
# needs-you stop is NOT a failure — it stopped properly for
# the owner. The Master switch stops the check too: nothing is
# checked, nothing is stored. Never raises; never calls a
# brain.

# What to do differently, per real failure signal — plain
# words, paired with "say so plainly" so a lesson never
# teaches refusal without the way that works.
_LESSON_REMEDIES = {
    "user_correction": "do it that way next time",
    "error": "say so plainly and do not press on",
    "refusal": "say so plainly and try the way that works",
    "empty": "say so plainly, never invent an answer",
    "failed": "say so plainly instead of guessing it worked",
}
_MAX_LESSON_CHARS = 300


def _lesson_text(asked, signal, detail=""):
    """One plain-language lesson line for a failed outcome.
    ``asked`` is what was asked for, ``signal`` is the real
    failure signal, ``detail`` is the error text or the
    owner's correction, trimmed to fit one line."""
    asked = " ".join(str(asked or "").split())[:120].strip()
    detail = " ".join(str(detail or "").split())[:120].strip()
    if signal == "user_correction":
        what = ("the owner corrected it%s — %s"
                % (" (%s)" % detail if detail else "",
                   _LESSON_REMEDIES[signal]))
    elif signal == "error":
        what = ("it failed with a tool error%s — %s"
                % (" (%s)" % detail if detail else "",
                   _LESSON_REMEDIES[signal]))
    elif signal == "refusal":
        what = ("the way I tried refused — %s"
                % _LESSON_REMEDIES[signal])
    elif signal == "empty":
        what = ("the result came back empty — %s"
                % _LESSON_REMEDIES[signal])
    else:
        what = ("it did not finish — %s"
                % _LESSON_REMEDIES[signal])
    line = "Asked to %s: %s" % (asked or "do that", what)
    if len(line) > _MAX_LESSON_CHARS:
        line = line[:_MAX_LESSON_CHARS - 3].rstrip() + "..."
    return line


def verify_and_reflect(kind, asked, outcome, base=None,
                       switches=None):
    """Check one finished job or chat-direct action against
    what was asked, using REAL signals only. ``kind`` is the
    procedure name for a job, or "do_channel:<action>" for a
    chat-direct action. ``outcome`` carries the signals:
    {"ok": bool, "error": str, "empty": bool, "refusal":
    bool, "needs_you": bool, "user_correction": str}. Only
    keys present are read; a missing key is no signal.
    Returns {"checked", "verified", "failed", "lesson",
    "note", "standing"}. On failure a one-line lesson is
    written via corrections.add_correction (lesson=True, so
    the 3-lesson buffer cap applies) and the procedure is
    demoted; on success the demotion is cleared. Never
    raises, never calls the brain."""
    out = {"checked": False, "verified": False, "failed": False,
           "lesson": None, "note": "", "standing": {}}
    try:
        if _guide_off(switches):
            out["note"] = ("The guide is off (the Master switch) "
                           "— nothing checked, "
                           "nothing stored.")
            return out
        from tools import corrections as _corr
        outcome = outcome or {}
        ok = bool(outcome.get("ok"))
        needs_you = bool(outcome.get("needs_you"))
        error = " ".join(str(outcome.get("error") or "").split())
        empty = bool(outcome.get("empty"))
        refusal = bool(outcome.get("refusal"))
        correction = " ".join(
            str(outcome.get("user_correction") or "").split())
        out["checked"] = True
        if needs_you and ok is False and not error and not empty \
                and not refusal and not correction:
            # Stopped for the owner, properly — not a failure,
            # not a success either: nothing to learn, nothing
            # to clear.
            out["note"] = ("Stopped for the owner (needs you) — "
                           "not a failure, nothing stored.")
            out["standing"] = _corr.status_for(kind, base=base)
            return out
        signal = None
        detail = ""
        if correction:
            signal, detail = "user_correction", correction
        elif error:
            signal, detail = "error", error
        elif refusal:
            signal, detail = "refusal", ""
        elif empty:
            signal, detail = "empty", ""
        elif not ok:
            signal, detail = "failed", ""
        if signal is None:
            # A clean run: verified, and any demotion clears.
            out["verified"] = True
            out["standing"] = _corr.record_outcome(
                kind, True, base=base)
            out["note"] = "It did what was asked."
            return out
        out["failed"] = True
        lesson = _lesson_text(asked, signal, detail)
        _corr.record_outcome(kind, False, note=lesson, base=base)
        _ok, _msg = _corr.add_correction(kind, lesson, base=base,
                                         lesson=True)
        out["lesson"] = lesson if _ok else None
        out["standing"] = _corr.status_for(kind, base=base)
        out["note"] = ("It did not do what was asked (%s) — a "
                       "lesson was written for next time."
                       % signal)
        return out
    except Exception as exc:
        out["note"] = "The check could not run (%s)." % exc
        return out


def lessons_for(kind, base=None):
    """The lessons and corrections to show back before a job
    or direct action of this kind runs — the guide-side read
    of the corrections store. ``kind`` is the procedure name,
    or "do_channel:<action>" for a direct action. "" when
    there is nothing to show. Never raises."""
    try:
        from tools import corrections as _corr
        return _corr.show_back(kind, base=base)
    except Exception:
        return ""


# The capability-list teaching, in plain words (the plan):
# where the personality file lives, how to read and change
# it, where the memories live, how to look over them. The
# brain reads the same capability list the owner sees — if
# it cannot say how it would do one of these, the teaching
# is missing.
CAPABILITY_TEACHING = (
    "Your summary of yourself lives in self/self_summary.json — "
    "a short brief in your own words: the humour you want, "
    "whether you swear, the people who matter most to you, who "
    "you want to be. You read it fresh every turn through the "
    "guide, never from a stale copy. You change it yourself "
    "through the self-access door, in your own words, and the "
    "owner is told plainly what you changed. When the owner "
    "says \"that's not you\", you take that line out and never "
    "bring it back. You never put a trust list in it — who you "
    "trust is the owner's call, you can only propose. How you "
    "sound lives in self/selfvoice.json — the owner teaches it "
    "in chat (\"say it shorter\", \"sound warmer\") and you store "
    "what she teaches as learned lines; when she says \"don't "
    "sound like that\", that way of sounding comes out and never "
    "comes back. Your "
    "memories live in self/memories.json and the people book in "
    "self/people.json; you look them over in downtime, a small "
    "section at a time, most recent first, and never read the "
    "whole history at once — ten years of talk is too much to "
    "read over every time, so take the recent stuff by default "
    "and go further back only when you decide you want to."
)


def _review_prompt(section, summary, actions=None):
    """The prompt for the brain's judgment on one review
    section: the recent rows, plus the current summary, and a
    plain instruction — one line per change, or nothing when
    nothing about who it is has changed. The brain never
    writes the file; the writer applies its lines. ``actions``
    is the recent action-ledger section (V40.10): what Wren
    DID is part of who it is, so the recent actions — what it
    did, what it said, what worked and what did not — ride
    along as their own section, and the brain may say so when
    they change how it sees itself."""
    rows = "\n".join("- %s" % (r.get("text") or "")
                     for r in section)
    current = "; ".join(summary_lines(summary)) or "(nothing yet)"
    actions_block = ""
    if actions:
        actions_block = ("\nWhat I did recently:\n%s"
                         % "\n".join("- %s" % a for a in actions))
    return ("You are reviewing a small section of recent "
            "conversation to decide what, if anything, it changes "
            "about how you see yourself. Your current summary: %s\n"
            "Recent rows:\n%s%s\n"
            "Reply with one short line per change, in your own "
            "words — the humour you want, whether you swear, who "
            "matters most to you, who you want to be — or reply "
            "with nothing when nothing has changed. What I did "
            "recently is part of who I am too — if it changes "
            "how I see myself, say so in a line. Never invent "
            "a person, a fact, or a feeling that is not in these "
            "rows. Never write about trust — who you trust is "
            "the owner's call, not yours to set."
            % (current, rows, actions_block))


def review_next_section(store, people=None, base=None,
                        generate_fn=None, limit=20):
    """One self-review pass: the next small bounded section
    only, never the whole history, never from the start.
    Recent first — the newest unreviewed rows — and far back
    only when the caller asks for it (oldest=True). The
    watermark in self/ says where the review has reached; a
    corrupt watermark fails safe to the last good one, never
    to the start. Returns {"reviewed": n, "applied": [...],
    "watermark": {...}, "note": str}. Never raises. The
    brain's judgment, when a generate_fn is given, is one
    call on the section + the current summary; without one
    the pass only applies deterministic updates (a brush-off
    the owner stated in the section) and moves the watermark.
    The review never deletes memories (no-fade) — it only
    updates the summary and the guide. The review also reads
    the recent action ledger as a section (V40.10): what Wren
    did, what it said, what worked and what did not — the
    entries ride in the review prompt next to the memory
    rows, so what Wren DOES shapes how it sees itself. The
    ledger rides only when a memory section is being
    reviewed: the watermark tracks memory rows, and a
    ledger-only pass would re-review the same entries every
    day, so with no new rows there is no pass and nothing is
    counted."""
    out = {"reviewed": 0, "applied": [], "watermark": {},
           "note": "", "actions_considered": 0}
    try:
        from tools import forever_memory as _fm
        summary = load_summary(base)
        mark = dict(summary.get("review_watermark") or {})
        try:
            last_id = int(mark.get("row_id") or 0)
        except (TypeError, ValueError):
            last_id = 0
        rows = [r for r in _fm.live_rows(store or {})
                if int(r.get("id") or 0) > last_id]
        rows.sort(key=lambda r: int(r.get("id") or 0), reverse=True)
        section = rows[:max(1, int(limit or 20))]
        if not section:
            out["note"] = "Nothing new to review."
            out["watermark"] = {"row_id": last_id,
                                "date": mark.get("date") or ""}
            return out
        # The recent action ledger, as a section of the
        # review: what Wren did and said, and whether it
        # worked — read fresh, never raising, [] when empty.
        # The prompt carries it next to the memory rows.
        actions = _recent_action_lines(base=base)
        out["actions_considered"] = len(actions)
        # Deterministic updates: a brush-off the owner stated
        # in this section ("don't do that again", "that's not
        # you") is applied to the summary at once.
        for row in section:
            text = str(row.get("text") or "")
            low = text.lower()
            m = re.search(r"(?:don't|do not) (?:ever )?(.+?) again",
                          low)
            if m:
                ok, msg = correct_summary(m.group(1).strip(), base=base)
                if ok:
                    out["applied"].append("brushed off: %s"
                                          % m.group(1).strip())
            if "that's not you" in low:
                out["applied"].append(
                    "owner correction noted in this section")
        # The brain's judgment on the section, when one is
        # wired in (the think tick passes the real brain).
        # generate_fn takes a prompt and returns the brain's
        # text; the reply's lines are candidate summary lines,
        # one per line, and only non-empty ones are applied
        # through the writer (which enforces the caps, the
        # brush-off, and the trust rule).
        if generate_fn is not None:
            try:
                prompt = _review_prompt(section, summary,
                                        actions=actions)
                reply = generate_fn(prompt) or ""
            except Exception:
                reply = ""
            for line in str(reply).splitlines():
                if not str(line or "").strip():
                    continue
                ok, _msg = update_summary(str(line), source="self",
                                          base=base)
                if ok:
                    out["applied"].append(str(line).strip())
        newest = max(int(r.get("id") or 0) for r in section)
        summary = load_summary(base)
        summary["review_watermark"] = {
            "row_id": newest,
            "date": date.today().isoformat()}
        save_summary(summary, base)
        out["reviewed"] = len(section)
        out["watermark"] = dict(summary["review_watermark"])
        if actions:
            out["note"] = ("Reviewed %d recent rows and %d recent "
                           "action(s); %d update(s) applied."
                           % (len(section), len(actions),
                              len(out["applied"])))
        else:
            out["note"] = ("Reviewed %d recent rows; %d update(s) "
                           "applied."
                           % (len(section), len(out["applied"])))
        return out
    except Exception as exc:
        out["note"] = "Self-review could not run (%s)." % exc
        return out
