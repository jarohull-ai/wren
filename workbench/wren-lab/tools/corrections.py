"""Teach-by-correction for Wren PC (Stage 4 S2).

When the owner corrects HOW something was done ("no — always
check the price before you email the supplier"), that becomes
a one-line rule attached to the procedure it came from. The
rule is shown back next time the procedure runs, and a failed
use of a procedure demotes it.

This is deliberately NOT memory: a fact goes in memory, a
way-of-doing goes on the procedure, and the two must never be
confused. "Always check the price first" is not a fact about
the world, it is a rule about a job — so it lives here, in
self/procedure_corrections.json, never in memory, and no
correction's content is ever proposed to memory (decision 53
stays closed unless Bunny opens it).

One file, two sections: "rules" (one line each, in date
order, per procedure) and "status" (per procedure: ok or
demoted, with a failure count). A clean run clears a
demotion; a failed run demotes. There is no cap on how many
rules a procedure may carry (Bunny, Nov 12 ~05:56 — no caps
at all) — that holds for rules the OWNER teaches. Lessons
the guide writes itself after a failure (verify-and-reflect,
V36, Reflexion-style) are different: they are an episodic
buffer, not the owner's teaching, and the buffer stays
small — the 3 most recent lessons per procedure kind, older
ones pruned, so stale lessons rot away instead of piling
up. The show-back is plain text, shown first when a
procedure runs — the owner sees the rule before the steps
run, not after.

Stdlib only. Never raises — a missing or corrupt store is
an empty store, reported plainly by the caller.
"""

import json
import re
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
CORRECTIONS_FILE = BASE / "self" / "procedure_corrections.json"


def slugify(name):
    """A procedure name as a safe slug (same rule as
    tools/watch_learn.py — kept local so this module never
    imports the procedure store and the store can import
    this module without a cycle)."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(name or "").strip().lower())
    return slug.strip("-")


def _path(base=None):
    return (Path(base) / "self" / "procedure_corrections.json"
            if base else CORRECTIONS_FILE)


def _load(base=None):
    try:
        data = json.loads(_path(base).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError,
            UnicodeDecodeError):
        return {"rules": [], "status": {}}
    if not isinstance(data, dict):
        return {"rules": [], "status": {}}
    data.setdefault("rules", [])
    data.setdefault("status", {})
    if not isinstance(data["rules"], list):
        data["rules"] = []
    if not isinstance(data["status"], dict):
        data["status"] = {}
    return data


def _save(data, base=None):
    try:
        from tools import safe_io
        safe_io.atomic_write_json(_path(base), data)
        return True
    except OSError:
        return False


# The verify-and-reflect lesson buffer (V36): the 3 most
# recent self-written lessons per procedure kind. Owner-taught
# rules are never pruned — the cap is for lessons only.
MAX_LESSONS_PER_PROCEDURE = 3


def add_correction(procedure, rule, base=None, today=None,
                   lesson=False):
    """Add one one-line rule to a procedure. Returns
    (ok, message). An empty rule, or a rule that is not one
    line, is refused plainly — a rule has to be short enough
    to show back before a run. ``lesson=True`` marks a rule
    the guide wrote itself after a failure (verify-and-
    reflect): lessons are capped at the 3 most recent per
    procedure, older ones pruned; owner-taught rules are
    never capped and never pruned."""
    slug = slugify(procedure)
    if not slug:
        return False, "Name the procedure the rule belongs to first."
    text = " ".join(str(rule or "").split())
    if not text:
        return False, "Give the rule itself — one line, in your words."
    if len(text) > 300:
        return False, ("That rule is %d characters — keep it to one "
                       "line (300 characters or fewer) so it can be "
                       "shown back before a run." % len(text))
    data = _load(base)
    row = {"procedure": slug, "rule": text,
           "date": (today or date.today()).isoformat()}
    if lesson:
        row["lesson"] = True
    data["rules"].append(row)
    if lesson:
        # Prune the lesson buffer for this procedure to the
        # 3 most recent lessons. Owner rules for the same
        # procedure are untouched, and their order is kept.
        kept = []
        lessons_seen = 0
        for r in reversed(data["rules"]):
            if r.get("procedure") == slug and r.get("lesson"):
                lessons_seen += 1
                if lessons_seen > MAX_LESSONS_PER_PROCEDURE:
                    continue
            kept.append(r)
        data["rules"] = list(reversed(kept))
    if not _save(data, base):
        return False, "I could not save that rule — it is not stored."
    return True, "Rule added to %r: %s" % (slug, text)


def rules_for(procedure, base=None):
    """Every rule for a procedure, oldest first."""
    slug = slugify(procedure)
    if not slug:
        return []
    return [r for r in _load(base).get("rules", [])
            if r.get("procedure") == slug]


def lessons_for(procedure, base=None):
    """Only the self-written lessons for a procedure (the
    verify-and-reflect buffer), oldest first — never the
    owner's taught rules."""
    return [r for r in rules_for(procedure, base=base)
            if r.get("lesson")]


def status_for(procedure, base=None):
    """A procedure's standing: {"status": "ok"|"demoted",
    "failures": n, ...}. A procedure with no record is ok."""
    slug = slugify(procedure)
    if not slug:
        return {"status": "ok", "failures": 0}
    row = _load(base).get("status", {}).get(slug) or {}
    return {"status": row.get("status") or "ok",
            "failures": int(row.get("failures") or 0),
            "last_failure": row.get("last_failure") or "",
            "reason": row.get("reason") or ""}


def record_outcome(procedure, ok, note="", base=None, today=None):
    """Record how a run went. A failed run demotes the
    procedure (the failure count grows, and the reason is
    kept); a clean run clears the demotion and resets the
    count. Stops and needs-you outcomes are NOT failures —
    the caller only records a real run's end. Returns the
    procedure's standing afterwards. Never raises."""
    slug = slugify(procedure)
    if not slug:
        return {"status": "ok", "failures": 0}
    data = _load(base)
    status = data["status"]
    if ok:
        if slug in status:
            status[slug] = {"status": "ok", "failures": 0,
                            "last_failure": "",
                            "reason": ""}
    else:
        row = status.get(slug) or {"status": "ok", "failures": 0}
        row = {"status": "demoted",
               "failures": int(row.get("failures") or 0) + 1,
               "last_failure": (today or date.today()).isoformat(),
               "reason": str(note or "")[:200]}
        status[slug] = row
    try:
        _save(data, base)
    except Exception:
        pass
    return status_for(procedure, base=base)


def show_back(procedure, base=None):
    """The rules for a procedure, in plain words, to show
    before it runs — with the demotion warning first when
    the procedure stands demoted. "" when there is nothing
    to show."""
    slug = slugify(procedure)
    if not slug:
        return ""
    lines = []
    standing = status_for(procedure, base=base)
    if standing.get("status") == "demoted":
        lines.append(
            "This procedure failed %d time%s the last time it ran%s — "
            "check it before it runs."
            % (standing.get("failures", 1),
               "" if standing.get("failures", 1) == 1 else "s",
               (": %s" % standing["reason"]) if standing.get("reason")
               else "."))
    rules = rules_for(procedure, base=base)
    if rules:
        lines.append("Your corrections for this procedure:")
        for i, rule in enumerate(rules):
            lines.append("  %d. %s (from %s)"
                         % (i + 1, rule.get("rule") or "?",
                            rule.get("date") or "?"))
    return "\n".join(lines)


def show_back_action(action, base=None):
    """The show-back for a chat-direct action (V36): the
    lessons and rules for ``do_channel:<action>`` — the
    direct-action kind verify-and-reflect writes under.
    ``action`` is the plain action name ("research", "recall",
    "file_read", "ground", "workbench"); the caller shows
    this before the action runs, the same way a procedure's
    show_back is shown before it runs. "" when there is
    nothing to show."""
    name = " ".join(str(action or "").split()).strip()
    if not name:
        return ""
    return show_back("do_channel:%s" % name, base=base)
