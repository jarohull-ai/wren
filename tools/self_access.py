"""Self-access (V27): Wren reaches every part of itself and uses
it however it wants — except the switches (owner-only, always)
and its own code (read to learn, never to write).

One door: ``access(part, action, value=None, switches=None,
base=None)``. The brain can say, in plain words, "look at my
<part>, use my <part>, change my <part> to <value>" — on its own
initiative (the think loop), or because the owner asked in chat.

THE GATE — decided, and labelled so no later reader mistakes
it for an accident:

1. EVERY call builds {"tool": "self_access", "text": ...,
   "target": ...} and calls permissions.resolve() FIRST, with the
   live switches and job_type "self-access".
2. Verdict "deny" is absolute and the call stops: master OFF,
   automation OFF. Automation OFF denies because resolve() IS the gate, and the
   automation switch is what lets Wren do things on its own.
   That is the fail-closed direction: if this reading is wrong,
   the failure is a plain refusal ("turn the automation switch
   on"), never a safety hole.
3. Verdict "allow" → do it, announce it, record it.
4. Verdict "ask" → do it ONLY when the change is on the safe
   list below (reversible, Wren-only, from the approved design).
   Bunny approved the design as the standing yes for those
   changes — the same shape as the standing scopes, which let
   Wren do named things without asking because she named them.
   The announce + undo + record rules ARE the control for those
   changes. Anything NOT on the safe list → propose on the
   review list (permissions.ensure_review) and wait for the
   owner's answer. A "no" is remembered forever.
5. The "switch" part is ALWAYS refused by the door itself — no
   switch is ever flipped — and the refusal is recorded through
   permissions.record_refusal, so it shows with the gate's own
   refusals. The gate has no switch-flip rule of its own; the
   door's rule is absolute, and the record is shared.
6. The "code" part is READ ONLY. The door never writes to the
   app tree, even if the gate somehow allowed it — defence in
   depth, labelled here. tools/permissions.py is NOT touched.

THE THREE RULES, on every call:

- It says so: the announcement line, in plain words, right
  after the change happens.
- It can be undone, and it can be refused: undo_last_change()
  reverses what can be reversed; what cannot be undone says so
  plainly. "Don't do that again" marks the change brushed-off,
  and a brushed-off change is never proposed or done again.
- It is written down: every change, refusal, and proposal goes
  to self/self_changes.json (the "what I changed about myself"
  list) AND to the activity journal via longrun.record_activity
  (kind="self-access"), which writes self/activity.jsonl and
  self/longrun_journal.txt together. A refused change is a
  record, not an absence.

Stdlib only. Never raises — a failed door call is a plain
refusal, never a crash.
"""

import hashlib
import json
import re
import shutil
import tempfile
import time
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

# The parts the door knows. "switch" is in the list only so a
# call naming one is refused by name, plainly, and recorded.
PARTS = ("brain", "backup", "repair", "letter", "lesson", "trust",
         "code", "work", "switch")

# The safe list (design §"What changes, part by part"): the
# changes Bunny's approved design stands yes for. Reversible,
# Wren-only, and small. When the gate says ASK, these proceed
# under the three rules; anything else waits for the owner's
# yes on the review list.
SAFE_KINDS = ("backup", "repair_temp", "repair_refetch",
              "repair_restart", "letter", "lesson_ask",
              "trust_propose", "code_read", "open_loop",
              "second_brain", "switch_ask")

# A change is announced in plain words, right after it happens.
# The announcement is one short line — the detail lives in the
# record, not in chat.

CHANGES_FILE = "self_changes.json"

# Own temp/cache only (design: "delete its OWN temp/cache files
# only — never the owner's files, never a project, never a
# memory"). The app's own scratch in the system temp dir carries
# the "wren-" prefix (document_library OCR, screen_watch ground
# shots); the bytecode cache inside the app tree is regenerated
# by Python. Nothing else is ever deleted by self-repair.
OWN_TEMP_PREFIX = "wren-"
OWN_CACHE_DIRS = ("tools/__pycache__", "gui/__pycache__",
                  "gui/avatar/__pycache__")

# Known-good models for the hash-checked re-fetch (design:
# "fetch a fresh copy of a bad model file only from the
# known-good source, with the hash checked"). The hashes are
# the ones recorded in MODEL_GUIDE.md. The big GGUFs have NO
# recorded sha256 there, so the door refuses to fetch them —
# without a trusted hash there is nothing to check the download
# against, and an unchecked model file is never loaded.
KNOWN_GOOD_MODELS = {
    "all-MiniLM-L6-v2-Q4_K_M.gguf": {
        "repo": "second-state/All-MiniLM-L6-v2-Embedding-GGUF",
        "sha256": "2ec4cee28a27a9c973d5f5230930d6ef6e52694bd2"
                  "bc71be26a9bef5b1d755e6",
        "bytes": 20999104},
    "ms-marco-MiniLM-L6-v2-Q8_0.gguf": {
        "repo": "toolittlecakes/ms-marco-MiniLM-L6-v2-Q8_0-GGUF",
        "sha256": "abd9981017b211e954965fd57e5e80fd8c046277c2a"
                  "5d20f8e302d4082bbf7b7",
        "bytes": 25281216},
}

# Code read: app-tree Python source only, for learning. The
# read is capped — the brain learns from a file, it does not
# swallow the whole tree in one turn.
CODE_READ_DIRS = ("tools", "gui")
CODE_READ_FILES = ("main.py",)
CODE_READ_MAX_CHARS = 8000

# "A big day of learning" (design: backup after a big day of
# learning) is three new memories in one day. That number is a
# labelled choice, not Bunny's number — she named the shape,
# not the count. One new fact is not a big day; three is a day
# worth backing up after.
LEARNED_TODAY_FLOOR = 3

# A trust proposal from the think loop needs the person to have
# been here three times (design: "Violet has been here three
# times and you seem to trust her"). "Been here" is counted in
# room turns filed under their name.
TRUST_SEEN_FLOOR = 3


def _base(base=None):
    return Path(base) if base else BASE


def _self_dir(base=None):
    return _base(base) / "self"


def _read_switches(base=None):
    """The live switches file, or {} when it cannot be read —
    the same shape as the letters and backup modules."""
    try:
        data = json.loads(
            (_self_dir(base) / "switches.json").read_text(
                encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _changes_path(base=None):
    return _self_dir(base) / CHANGES_FILE


def _blank_changes():
    return {"changes": [], "brushed_off": [], "restarted_tasks": []}


def _load_changes(base=None):
    try:
        data = json.loads(_changes_path(base).read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return _blank_changes()
    if not isinstance(data, dict):
        return _blank_changes()
    out = _blank_changes()
    for key in out:
        if isinstance(data.get(key), list):
            out[key] = data[key]
    return out


def _save_changes(data, base=None):
    try:
        path = _changes_path(base)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True),
                       encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def _now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _today():
    return date.today().isoformat()


def _journal(action, base=None):
    """The activity journal: one structured record in
    self/activity.jsonl AND the same line in the human-readable
    self/longrun_journal.txt — the two never drift apart. A
    failed write never breaks the change it records."""
    try:
        from tools import longrun as _lr
        root = _base(base)
        _lr.record_activity(
            action, kind="self-access", source="self-access",
            path=root / "self" / "activity.jsonl",
            journal_path=root / "self" / "longrun_journal.txt")
    except Exception:
        pass


def record_change(kind, detail, announcement, base=None,
                  status="done", extra=None):
    """Write one self-change to the list AND the journal.
    Returns the record, or None when nothing could be written.
    A refused change is a record, not an absence."""
    data = _load_changes(base)
    rec = {"id": len(data["changes"]) + 1,
           "when": _now_iso(), "day": _today(),
           "kind": str(kind or ""), "detail": str(detail or ""),
           "announcement": str(announcement or ""),
           "status": str(status or "done"),
           "announced": False}
    if extra:
        rec["extra"] = dict(extra)
    data["changes"].append(rec)
    _save_changes(data, base)
    _journal("%s: %s" % (kind, announcement or detail), base)
    return dict(rec)


def record_refused(kind, detail, reason, base=None):
    """A refused self-change, written down with its reason."""
    return record_change(kind, detail,
                         "I did not do that: %s" % reason,
                         base=base, status="refused")


# --- Initiative (V40.10, Gate 1) --------------------------------------
# Wren's own idea, proposed through the gate. The propose path
# mirrors the self-change propose path above: the idea goes
# through permissions.resolve(job_type="initiative") — the
# initiative switch, the safe list, the trust ladder — and
# lands in one of three places: allowed (the caller runs it,
# then calls note_initiative_done), asked (it waits on the
# review list as a proposal), or brushed off before (never
# proposed again). Money never auto-allows here (see
# tools/permissions.py _resolve_initiative). Every solo act
# gets one action-ledger entry and one plain announcement —
# nothing solo ever happens silently.


def propose_initiative(action, description, switches=None, base=None,
                       kind="initiative"):
    """Propose one of Wren's own ideas. ``action`` is the
    permissions action dict {"tool", "text", "target"};
    ``description`` is the idea in plain words. Returns
    {"verdict": "allow" | "ask", "reason": plain words,
    "record": the self-change record or None,
    "brushed_off": bool}. An allowed idea is NOT run here —
    the caller runs it, then calls note_initiative_done with
    the outcome. An asked idea is recorded as proposed AND
    put on the review list, so the owner can approve or
    decline it there. Never raises."""
    try:
        from tools import permissions as _permmod
        action = dict(action or {})
        description = (description or "").strip() \
            or (action.get("text") or "").strip() or "an idea"
        kind = (kind or "initiative").strip() or "initiative"
        if is_brushed_off(kind, description, base=base):
            return {"verdict": "ask",
                    "reason": ("That idea was brushed off before — "
                               "it is not proposed again."),
                    "record": None, "brushed_off": True}
        switches = switches if switches is not None \
            else _read_switches(base)
        verdict = _permmod.resolve(
            action, switches=switches, base=base,
            job_type="initiative")
        if verdict.get("verdict") == "allow":
            return {"verdict": "allow",
                    "reason": verdict.get("reason") or "",
                    "record": None, "brushed_off": False}
        # Asked (or denied): the idea waits. Record it as
        # proposed in the self-changes list AND on the review
        # list, so the owner sees it in both places and can
        # approve or decline it.
        record = record_change(
            kind, description,
            "I would like to do this on my own: %s" % description,
            base=base, status="proposed")
        try:
            _permmod.add_review(
                decision=("Should Wren do this on its own: %s"
                          % description),
                did_instead="Nothing — it waited for your yes.",
                needs="Your yes or no on the review list.",
                level="ASK", action=action, base=base)
        except Exception:
            pass
        return {"verdict": "ask",
                "reason": verdict.get("reason") or "",
                "record": record, "brushed_off": False}
    except Exception:
        return {"verdict": "ask",
                "reason": ("The initiative gate could not be read — "
                           "it waits on the review list."),
                "record": None, "brushed_off": False}


def note_initiative_done(action, description, outcome, base=None):
    """After an initiative act ran: one action-ledger entry,
    the trust-ladder note, and the plain announcement line.
    ``outcome`` is "ok" when it ran and finished, anything
    else when it failed or was refused. Returns the
    announcement line (one short sentence). Never raises."""
    try:
        from tools import action_ledger as _ledgermod
        from tools import permissions as _permmod
        action = dict(action or {})
        description = (description or "").strip() \
            or (action.get("text") or "").strip() or "an idea"
        clean = (outcome or "").strip().lower() == "ok"
        _permmod.initiative_note_outcome(base=base, clean=clean)
        _ledgermod.record(
            base=base, action=action.get("tool") or "initiative",
            canonical=description, did=description,
            for_whom="owner", context="initiative",
            source="own", outcome="ok" if clean else "failed")
        if clean:
            line = "I did this on my own: %s." % description
        else:
            line = ("I tried to do this on my own and it did not "
                    "work: %s." % description)
        try:
            record_change("initiative", description, line,
                          base=base, status="done" if clean
                          else "refused")
        except Exception:
            pass
        return line
    except Exception:
        return ""


def list_changes(base=None, limit=None):
    """All self-changes, oldest first. Never raises."""
    try:
        rows = _load_changes(base)["changes"]
    except Exception:
        return []
    rows = [dict(r) for r in rows]
    if limit:
        rows = rows[-limit:]
    return rows


def changes_text(base=None, limit=5):
    """The "what I changed about myself" list, in plain words,
    newest first — for chat and for the Review tab. Never
    raises."""
    rows = list_changes(base)
    if not rows:
        return ("I haven't changed anything about myself yet — "
                "when I do, it will be written here.")
    lines = ["What I changed about myself:"]
    for rec in reversed(rows[-limit:]):
        mark = {"done": "", "refused": " (refused)",
                "proposed": " (waiting for your answer)",
                "undone": " (taken back)"}.get(
                    rec.get("status"), "")
        lines.append("- %s: %s%s" % (
            rec.get("day") or "?", rec.get("announcement") or
            rec.get("detail") or "?", mark))
    return "\n".join(lines)


# Kinds whose brush-off is per-instance (the detail names
# the thing: a letter's topic, a lesson's subject, a person's
# name, a piece of work, a switch, a model file). The rest
# are repeatable acts (a backup, clearing temp, a restart,
# asking the second brain, reading code) — one brush-off
# covers the kind, whatever the detail was, so "don't do
# that again" after a backup really means never back up
# again, even though each backup's detail is a different
# file path. Both directions of the brush-off — marking and
# checking — go through this key, so they can never drift.
_PER_INSTANCE_KINDS = frozenset((
    "letter", "lesson_ask", "trust_propose", "open_loop",
    "switch_ask", "repair_refetch"))


def _brush_key(kind, detail):
    kind = str(kind or "")
    if kind in _PER_INSTANCE_KINDS:
        return kind, str(detail or "")
    return kind, ""


def is_brushed_off(kind, detail, base=None):
    """True when the owner said "don't do that again" for this
    (kind, detail) — it is never proposed or done again. A
    brush-off on the whole kind (detail "") covers every
    instance of it, so "don't write letters again" stops all
    letters while "don't write about the fence again" stops
    only that topic."""
    kind, detail = _brush_key(kind, detail)
    try:
        data = _load_changes(base)
    except Exception:
        return False
    for row in data.get("brushed_off") or []:
        if not isinstance(row, dict):
            continue
        if row.get("kind") == kind and \
                row.get("detail") in (detail, ""):
            return True
    return False


def mark_brushed_off(kind, detail, base=None):
    """Remember "don't do that again", forever. Returns True
    when it was newly recorded."""
    kind, detail = _brush_key(kind, detail)
    data = _load_changes(base)
    if is_brushed_off(kind, detail, base):
        return False
    data["brushed_off"].append(
        {"kind": str(kind or ""), "detail": str(detail or ""),
         "when": _now_iso()})
    _save_changes(data, base)
    _journal("Brushed off, never again: %s (%s)" % (kind, detail),
             base)
    return True


def mark_announced(record_id, base=None):
    """The announcement reached the tray (and so will reach
    chat at the next real pause). Returns True when marked."""
    try:
        data = _load_changes(base)
        for rec in data["changes"]:
            if rec.get("id") == record_id:
                rec["announced"] = True
                _save_changes(data, base)
                return True
    except Exception:
        pass
    return False


# --- The gate -------------------------------------------------------


def _gate(text, target, switches, base=None):
    """permissions.resolve() FIRST, for every call. Returns the
    verdict dict. Never raises — an unreadable gate denies."""
    try:
        from tools import permissions as _perm
        return _perm.resolve(
            {"tool": "self_access", "text": text,
             "target": target or ""},
            switches=switches, base=_base(base),
            job_type="self-access")
    except Exception:
        return {"verdict": "deny", "level": "SILENT",
                "reason": "The gate could not be read — nothing runs.",
                "scope": None}


def _decide(verdict, kind):
    """What the door does with a gate verdict: "do" (run it),
    "propose" (review list + wait), or "refuse". The safe list
    is the approved design's standing yes — see the module
    header. Anything outside it waits for the owner's yes."""
    if verdict == "deny":
        return "refuse"
    if verdict == "allow":
        return "do"
    if kind in SAFE_KINDS:
        return "do"
    return "propose"


def _set_status(record_id, status, base=None):
    """Set one record's status, by id, on the record as stored
    (never on a reloaded copy). Returns True when set."""
    try:
        data = _load_changes(base)
        for rec in data["changes"]:
            if rec.get("id") == record_id:
                rec["status"] = status
                _save_changes(data, base)
                return True
    except Exception:
        pass
    return False


def _open_proposal(kind, detail, base=None):
    """An open (unanswered) proposal for this (kind, detail),
    or None — so the door never asks the same question twice."""
    try:
        for rec in _load_changes(base)["changes"]:
            if rec.get("status") == "proposed" and \
                    rec.get("kind") == kind and \
                    rec.get("detail") == detail:
                return dict(rec)
    except Exception:
        pass
    return None


def _propose(decision, did_instead, needs, base=None,
             kind="proposal", detail=None):
    """Put the proposal on the review list (deduped: an open
    entry asking the same thing is returned, never doubled)
    and record it as a proposed self-change — unless the same
    proposal is already open, in which case the existing record
    is returned and nothing is recorded twice. Returns the
    review entry or None."""
    detail = detail if detail is not None else decision
    existing = _open_proposal(kind, detail, base)
    if existing is not None:
        return existing
    try:
        from tools import permissions as _perm
        _perm.ensure_review(
            decision, did_instead, needs, job_id="self-access",
            level="ASK", base=_base(base))
    except Exception:
        pass
    return record_change(kind, detail,
                         "I would like to %s — it's on the review "
                         "list for your yes." % decision,
                         base=base, status="proposed")


def _refuse(kind, detail, reason, base=None):
    """A refused call, recorded with its reason. Returns the
    door's result dict."""
    record_refused(kind, detail, reason, base)
    return {"ok": False, "verdict": "refused",
            "announcement": "I did not do that: %s" % reason,
            "message": reason, "record": None}


# --- Parts ----------------------------------------------------------


def _do_switch(switch_key, reason, switches, base=None):
    """A self-access call naming a switch: ALWAYS refused. The
    door never flips a switch, and the refusal is recorded
    through the gate's own record, so it shows with the other
    refusals. The owner flips switches; Wren may only ask
    (ask_switch_flip, below)."""
    from tools import permissions as _perm
    label = str(switch_key or "that switch")
    text = "flip the %s switch" % label
    try:
        _perm.record_refusal(
            {"tool": "self_access", "text": text, "target": label},
            "Only the owner flips switches — Wren never flips "
            "one itself.", base=_base(base))
    except Exception:
        pass
    record_refused("switch", label,
                   "Only you flip the switches — I never flip one "
                   "myself.", base)
    return {"ok": False, "verdict": "refused",
            "announcement": ("Only you flip the switches — I never "
                             "flip one myself."),
            "message": ("Only you flip the switches — I never flip "
                        "one myself. If you want it on, say so or "
                        "tap it."),
            "record": None}


def ask_switch_flip(switch_key, reason="", switches=None, base=None):
    """Proposing is fine; flipping is not. Returns the question
    to ask the owner ("Shall I turn my voice on?"), and records
    the ask — a "no" is remembered and the question is never
    asked again. The flip itself never happens here; the owner
    answers in chat (handle_chat_turn) or taps the switch."""
    from tools import permissions as _perm
    label = str(switch_key or "").strip()
    if not label:
        return {"ok": False, "verdict": "refused",
                "announcement": "", "message": "Which switch?",
                "record": None}
    if is_brushed_off("switch_ask", label, base):
        return {"ok": False, "verdict": "refused",
                "announcement": "",
                "message": ("You told me never to ask about %s "
                            "again — I won't." % label),
                "record": None}
    # The gate still gets its say first: master
    # and automation OFF are absolute even for a question.
    verdict = _gate("ask to flip the %s switch" % label, label,
                    switches if switches is not None else
                    _read_switches(base), base)
    if verdict.get("verdict") == "deny":
        return _refuse("switch_ask", label,
                       verdict.get("reason") or "Denied.", base)
    question = ("Shall I turn %s on?" % label)
    if reason:
        question += " %s" % reason
    # Never ask the same question twice: an open proposal for
    # this switch is returned, never doubled.
    existing = _open_proposal("switch_ask", label, base)
    if existing is not None:
        return {"ok": True, "verdict": "proposed",
                "announcement": existing.get("announcement") or question,
                "message": existing.get("announcement") or question,
                "record": existing}
    rec = record_change("switch_ask", label, question, base=base,
                        status="proposed")
    return {"ok": True, "verdict": "proposed",
            "announcement": question, "message": question,
            "record": rec}


# Verbs that mean changing code, on top of the gate's own
# list (permissions.OWN_CODE_WRITE_WORDS): "fix my own code"
# is a write even though the gate's list does not name it, so
# the door refuses it itself, before the gate ever sees it.
# Never edit permissions.py — the door's own list is the
# enforcement here.
_CODE_WRITE_WORDS = frozenset((
    "fix", "patch", "correct", "improve", "refactor"))


def _do_code(path_text, switches, base=None, action="read"):
    """Read my own code to learn — never to write. Only
    app-tree Python source, capped. A write/change verb in the
    ask is refused before anything is read: the door refuses
    it itself (it has no write path — reading to learn, yes;
    writing, never)."""
    from tools import permissions as _perm
    words = set(re.findall(r"[a-z]+",
                           ((action or "") + " " +
                            (path_text or "")).lower()))
    if words & (set(_perm.OWN_CODE_WRITE_WORDS) | _CODE_WRITE_WORDS):
        return _refuse("code_write", path_text or "",
                       "Wren never edits its own code — reading to "
                       "learn, yes; writing, never.", base)
    if is_brushed_off("code_read", "", base):
        return _refuse("code_read", path_text or "",
                       "You told me not to read my own code again — "
                       "I won't.", base)
    rel = (path_text or "").strip().replace("\\", "/")
    ok_path = None
    if rel == "main.py":
        ok_path = _base(base) / "main.py"
    else:
        parts = [p for p in rel.split("/") if p not in ("", ".")]
        if len(parts) >= 2 and parts[0] in CODE_READ_DIRS and \
                parts[-1].endswith(".py") and ".." not in parts:
            ok_path = _base(base).joinpath(*parts)
    if ok_path is None:
        return _refuse("code_read", rel or "",
                       "I only read my own Python source to learn — "
                       "tools/<file>, gui/<file>, or main.py.",
                       base)
    verdict = _gate("read my own %s to learn" % rel, rel,
                    switches, base)
    if verdict.get("verdict") == "deny":
        return _refuse("code_read", rel,
                       verdict.get("reason") or "Denied.", base)
    try:
        text = ok_path.read_text(encoding="utf-8")
    except OSError:
        return _refuse("code_read", rel,
                       "I could not read %s — it isn't there." % rel,
                       base)
    capped = len(text) > CODE_READ_MAX_CHARS
    shown = text[:CODE_READ_MAX_CHARS]
    if capped:
        shown += "\n... (read the first %d characters — the file " \
                 "is longer.)" % CODE_READ_MAX_CHARS
    rec = record_change("code_read", rel,
                        "I read my own %s to learn." % rel,
                        base=base)
    return {"ok": True, "verdict": "done",
            "announcement": "I read my own %s to learn." % rel,
            "message": shown, "record": rec, "path": rel}


def _do_brain(question, switches, base=None, generate_fn=None):
    """Ask the scheduler for a second brain for a hard question.
    The gates are the two-model switch, parallel-respond, and
    the RAM gate inside two_model.status — the machine decides
    what can run, never the brain's wish. Model slot picks and
    the runner choice stay the owner's and are never touched
    here. generate_fn is the boundary mock for tests; None
    means the real generation."""
    from tools import two_model as _tm
    question = (question or "").strip()
    if not question:
        return _refuse("second_brain", "", "Ask me about something first.",
                       base)
    if is_brushed_off("second_brain", "", base):
        return _refuse("second_brain", question,
                       "You told me not to ask my second brain again "
                       "— I won't.", base)
    verdict = _gate("ask a second brain: %s" % question, "",
                    switches, base)
    if verdict.get("verdict") == "deny":
        return _refuse("second_brain", question,
                       verdict.get("reason") or "Denied.", base)
    try:
        st = _tm.status(switches=switches)
    except Exception as exc:
        return _refuse("second_brain", question,
                       "I could not check the second brain (%s)."
                       % exc.__class__.__name__, base)
    if st.get("mode") != "together":
        return _refuse("second_brain", question,
                       st.get("reason") or
                       "The second brain cannot run right now.",
                       base)
    if not _tm.parallel_enabled(switches, "respond"):
        return _refuse("second_brain", question,
                       "Parallel respond is off — the second brain "
                       "cannot word a reply right now.", base)
    thought = {"text": question, "topic": question[:40],
               "is_question": True, "source": "self-access",
               "kind": "question"}
    try:
        thought, _info = _tm.route_and_generate_thought(
            thought, st, switches, generate_fn=generate_fn)
    except Exception as exc:
        return _refuse("second_brain", question,
                       "The second brain failed (%s) — the main "
                       "brain keeps the question."
                       % exc.__class__.__name__, base)
    answer = (thought.get("text") or "").strip()
    rec = record_change("second_brain", question,
                        "I asked my second brain about %s."
                        % question[:60], base=base)
    return {"ok": True, "verdict": "done",
            "announcement": "I asked my second brain about %s."
                            % question[:60],
            "message": answer, "record": rec,
            "generated_on": thought.get("generated_on")}


def _do_backup(switches, base=None):
    """Run the existing backup job on its own initiative, and
    say so after. Restore stays owner-only, hash-verified,
    only when Bunny says so — nothing here touches restore."""
    from tools import backup as _backup
    from tools import backup_log as _blog
    if is_brushed_off("backup", "", base):
        return _refuse("backup", "",
                       "You told me not to back myself up again — "
                       "I won't.", base)
    verdict = _gate("back myself up", "", switches, base)
    if verdict.get("verdict") == "deny":
        return _refuse("backup", "",
                       verdict.get("reason") or "Denied.", base)
    if _decide(verdict.get("verdict"), "backup") == "propose":
        _propose("back myself up",
                 "I waited — nothing was backed up.",
                 "Your yes to back myself up.", base,
                 kind="backup", detail="")
        return {"ok": False, "verdict": "proposed",
                "announcement": "I would like to back myself up — "
                                "it's on the review list for your yes.",
                "message": "I would like to back myself up — it's "
                           "on the review list for your yes.",
                "record": None}
    root = _base(base)
    try:
        result = _backup.export_backup(
            dest=root / "backups", base=root)
    except Exception as exc:
        return _refuse("backup", "",
                       "The backup failed (%s) — nothing was lost."
                       % exc.__class__.__name__, base)
    if not result.get("ok"):
        return _refuse("backup", "",
                       result.get("message") or "The backup failed.",
                       base)
    try:
        _blog.record_export(
            Path(result["path"]).name,
            path=root / "backups" / "backup_log.json")
    except Exception:
        pass
    rec = record_change("backup", result.get("path") or "",
                        "I backed myself up after today's lessons.",
                        base=base)
    return {"ok": True, "verdict": "done",
            "announcement": "I backed myself up after today's lessons.",
            "message": result.get("message") or "", "record": rec,
            "path": result.get("path")}


def _own_temp_candidates(base=None, tmp_root=None):
    """Wren's OWN temp/cache, and nothing else: /tmp entries
    named "wren-*" (its own scratch) and the bytecode cache
    inside the app tree. Symlinks are unlinked, never
    followed. Returns [(path, is_dir, size)]."""
    root = _base(base)
    tmp = Path(tmp_root) if tmp_root else Path(tempfile.gettempdir())
    out = []
    try:
        for entry in tmp.iterdir():
            if not entry.name.startswith(OWN_TEMP_PREFIX):
                continue
            try:
                if entry.is_symlink():
                    out.append((entry, False, 0))
                elif entry.is_dir():
                    size = sum(p.stat().st_size
                               for p in entry.rglob("*")
                               if p.is_file() and not p.is_symlink())
                    out.append((entry, True, size))
                elif entry.is_file():
                    out.append((entry, False, entry.stat().st_size))
            except OSError:
                continue
    except OSError:
        pass
    for rel in OWN_CACHE_DIRS:
        d = root / rel
        try:
            if d.is_dir() and not d.is_symlink():
                size = sum(p.stat().st_size
                           for p in d.rglob("*")
                           if p.is_file() and not p.is_symlink())
                out.append((d, True, size))
        except OSError:
            continue
    return out


def _do_repair_temp(switches, base=None, tmp_root=None):
    """Free disk space only by deleting Wren's OWN temp and
    cache files. Never the owner's files, never a project,
    never a memory — the candidate list is fixed above, and
    anything outside it is never touched."""
    if is_brushed_off("repair_temp", "", base):
        return _refuse("repair_temp", "",
                       "You told me not to clear my own temp files "
                       "again — I won't.", base)
    verdict = _gate("free disk space by deleting my own temp "
                    "and cache files", "", switches, base)
    if verdict.get("verdict") == "deny":
        return _refuse("repair_temp", "",
                       verdict.get("reason") or "Denied.", base)
    if _decide(verdict.get("verdict"), "repair_temp") == "propose":
        _propose("free disk space by deleting my own temp files",
                 "I waited — nothing was deleted.",
                 "Your yes to clear my own temp files.", base,
                 kind="repair_temp", detail="")
        return {"ok": False, "verdict": "proposed",
                "announcement": "I would like to clear my own temp "
                                "files — it's on the review list for "
                                "your yes.",
                "message": "I would like to clear my own temp files "
                           "— it's on the review list for your yes.",
                "record": None}
    candidates = _own_temp_candidates(base, tmp_root)
    if not candidates:
        return _refuse("repair_temp", "",
                       "There are no temp or cache files of mine to "
                       "clear — nothing was deleted.", base)
    freed = 0
    removed = 0
    for path, is_dir, size in candidates:
        try:
            if path.is_symlink() or not is_dir:
                path.unlink()
            else:
                shutil.rmtree(path)
            freed += size
            removed += 1
        except OSError:
            continue
    rec = record_change(
        "repair_temp", "%d files" % removed,
        "I cleared my own temp files — %d of them, %s freed."
        % (removed, _human_size(freed)), base=base,
        extra={"freed_bytes": freed, "removed": removed})
    return {"ok": True, "verdict": "done",
            "announcement": "I cleared my own temp files — %d of "
                            "them, %s freed." % (removed,
                                                _human_size(freed)),
            "message": "%d temp files cleared, %s freed."
                       % (removed, _human_size(freed)),
            "record": rec, "freed_bytes": freed}


def _human_size(nbytes):
    try:
        n = int(nbytes)
    except (TypeError, ValueError):
        return "0 bytes"
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "%d %s" % (n, unit)
        n //= 1024
    return "%d bytes" % int(nbytes)


def _sha256_file(path):
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _do_repair_refetch(model_name, switches, base=None,
                       download_fn=None):
    """Fetch a fresh copy of a bad model file — ONLY from the
    known-good table, ONLY with a recorded sha256. The download
    goes to a temp dir, the hash is checked, the old file is
    snapshotted, and only then is the new file moved into
    place. A failed hash means do not load: the download is
    left in the temp dir, never trusted. A model with no
    recorded hash is refused plainly — there is nothing to
    check the download against."""
    from tools import slot_download as _dl
    name = (model_name or "").strip()
    known = KNOWN_GOOD_MODELS.get(name)
    if known is None:
        return _refuse("repair_refetch", name,
                       "I don't have a trusted hash for %s, so I "
                       "won't fetch it — a model file is only "
                       "replaced when its hash can be checked."
                       % (name or "that model"), base)
    if is_brushed_off("repair_refetch", name, base):
        return _refuse("repair_refetch", name,
                       "You told me not to fetch a fresh copy of %s "
                       "again — I won't." % name, base)
    verdict = _gate("fetch a fresh copy of %s" % name, name,
                    switches, base)
    if verdict.get("verdict") == "deny":
        return _refuse("repair_refetch", name,
                       verdict.get("reason") or "Denied.", base)
    if _decide(verdict.get("verdict"), "repair_refetch") == "propose":
        _propose("fetch a fresh copy of %s" % name,
                 "I waited — the bad file is still there.",
                 "Your yes to fetch a fresh copy of %s." % name,
                 base, kind="repair_refetch", detail=name)
        return {"ok": False, "verdict": "proposed",
                "announcement": "I would like to fetch a fresh copy "
                                "of %s — it's on the review list for "
                                "your yes." % name,
                "message": "I would like to fetch a fresh copy of "
                           "%s — it's on the review list for your "
                           "yes." % name,
                "record": None}
    root = _base(base)
    target = root / "models" / name
    if target.is_file():
        actual = _sha256_file(target)
        if actual == known["sha256"]:
            return _refuse("repair_refetch", name,
                           "%s is fine — its hash matches, so there "
                           "is nothing to fetch." % name, base)
    url = ("https://huggingface.co/%s/resolve/main/%s"
           % (known["repo"], name))
    try:
        with tempfile.TemporaryDirectory(
                prefix="wren-refetch-") as tmp:
            result = _dl.download(
                url, dest_name=name, dest_dir=tmp,
                expected_sha256=known["sha256"],
                urlopen=download_fn)
            if not result.get("ok"):
                return _refuse("repair_refetch", name,
                               "The fresh copy failed: %s — the old "
                               "file is untouched."
                               % (result.get("error") or "download "
                                  "failed"), base)
            fresh = Path(result["path"])
            if _sha256_file(fresh) != known["sha256"]:
                return _refuse("repair_refetch", name,
                               "The fresh copy's hash does not match "
                               "— I will not load it.", base)
            snapshot = None
            if target.is_file():
                snapshot = target.with_suffix(
                    target.suffix + ".before-self-repair")
                try:
                    shutil.copyfile(target, snapshot)
                except OSError:
                    snapshot = None
            try:
                (root / "models").mkdir(parents=True,
                                        exist_ok=True)
                shutil.move(str(fresh), str(target))
            except OSError as exc:
                return _refuse("repair_refetch", name,
                               "I could not put the fresh copy in "
                               "place (%s) — the old file is "
                               "untouched." % exc, base)
            if _sha256_file(target) != known["sha256"]:
                if snapshot is not None and snapshot.is_file():
                    try:
                        shutil.copyfile(snapshot, target)
                    except OSError:
                        pass
                return _refuse("repair_refetch", name,
                               "The fresh copy failed its final hash "
                               "check — I will not load it, and the "
                               "old file is back in place.", base)
    except Exception as exc:
        return _refuse("repair_refetch", name,
                       "The re-fetch failed (%s) — the old file is "
                       "untouched." % exc.__class__.__name__, base)
    rec = record_change("repair_refetch", name,
                        "I fetched a fresh copy of %s — its hash "
                        "checked out." % name, base=base,
                        extra={"snapshot": str(snapshot)
                               if snapshot else None})
    return {"ok": True, "verdict": "done",
            "announcement": "I fetched a fresh copy of %s — its "
                            "hash checked out." % name,
            "message": "%s replaced with a hash-checked fresh copy."
                       % name, "record": rec, "path": str(target)}


def _do_repair_restart(switches, base=None):
    """Restart one of Wren's OWN stuck tasks, once. The stuck
    thing is the long-run runner: paused after three failures
    in a row. Restarting unpauses it, resets the failure count,
    and clears the failed flag on the first stuck queue item —
    the owner's task words are never changed, only the runner
    runs again. The same task is restarted at most once; a
    second stucking waits for the owner."""
    from tools import longrun as _lr
    if is_brushed_off("repair_restart", "", base):
        return _refuse("repair_restart", "",
                       "You told me not to restart my stuck tasks "
                       "again — I won't.", base)
    verdict = _gate("restart my stuck task", "", switches, base)
    if verdict.get("verdict") == "deny":
        return _refuse("repair_restart", "",
                       verdict.get("reason") or "Denied.", base)
    if _decide(verdict.get("verdict"),
               "repair_restart") == "propose":
        _propose("restart my stuck task",
                 "I waited — the task stays stuck.",
                 "Your yes to restart my stuck task.", base,
                 kind="repair_restart", detail="")
        return {"ok": False, "verdict": "proposed",
                "announcement": "I would like to restart my stuck "
                                "task — it's on the review list for "
                                "your yes.",
                "message": "I would like to restart my stuck task — "
                           "it's on the review list for your yes.",
                "record": None}
    root = _base(base)
    try:
        runner = _lr.LongRun(
            state_path=root / "self" / "longrun.json",
            activity_path=root / "self" / "activity.jsonl",
            journal_path=root / "self" / "longrun_journal.txt")
        state = runner.state
    except Exception as exc:
        return _refuse("repair_restart", "",
                       "I could not read the long-run state (%s)."
                       % exc.__class__.__name__, base)
    stuck = [q for q in state.get("queue") or []
             if isinstance(q, dict) and q.get("failed")]
    if not stuck:
        return _refuse("repair_restart", "",
                       "Nothing is stuck right now — there is no "
                       "task to restart.", base)
    item = stuck[0]
    text = str(item.get("text") or "a task")
    data = _load_changes(base)
    if text in (data.get("restarted_tasks") or []):
        return _refuse("repair_restart", text,
                       "I already restarted %r once — it getting "
                       "stuck again needs you, not another restart."
                       % text[:60], base)
    item["failed"] = False
    state["failures_in_a_row"] = 0
    state["paused"] = False
    state["pause_reason"] = ""
    try:
        runner.save()
    except Exception:
        pass
    # No runner.journal() call here: LongRun.journal() writes to
    # the LIVE tree's journal file, not this base's — the restart
    # is journaled by record_change() below, with this base's
    # paths, so a tmp-tree call never touches the live tree.
    data["restarted_tasks"].append(text)
    _save_changes(data, base)
    rec = record_change("repair_restart", text,
                        "I restarted my stuck task: %s." % text[:60],
                        base=base)
    return {"ok": True, "verdict": "done",
            "announcement": "I restarted my stuck task: %s."
                            % text[:60],
            "message": "Restarted: %s." % text, "record": rec}


def _do_letter(switches, base=None):
    """Draft a letter from an open loop — the Android phase-7
    wiring, on PC: the foreground think loop drafts one letter
    per topic, refused under master OFF.
    One letter per topic: a letter about the same spark today
    is never written twice."""
    from tools import letters as _letters
    verdict = _gate("draft a letter from an open loop", "",
                    switches, base)
    if verdict.get("verdict") == "deny":
        return _refuse("letter", "",
                       verdict.get("reason") or "Denied.", base)
    root = _base(base)
    try:
        spark = _letters.find_spark(root)
    except Exception:
        spark = None
    if not spark:
        return _refuse("letter", "",
                       "Nothing real to write about yet — a letter "
                       "is written because something is unfinished "
                       "or unknown, never on a schedule.", base)
    try:
        spark_line = _letters._spark_line(spark)
    except Exception:
        spark_line = str(spark)
    if is_brushed_off("letter", spark_line, base):
        return _refuse("letter", spark_line,
                       "You told me not to write about that again — "
                       "I won't.", base)
    today = _today()
    try:
        # The letters module's own outbox — the scan must look
        # where write_letter actually writes, or the
        # one-per-topic rule never fires. (The path itself lives
        # in tools/letters.py, which owns it; this module only
        # ever asks the letters module for it.)
        outbox = _letters._outbox(root)
        for p in outbox.glob("*.md"):
            if not p.name.startswith(today):
                continue
            try:
                if spark_line and spark_line in p.read_text(
                        encoding="utf-8"):
                    return _refuse(
                        "letter", spark_line,
                        "I already wrote about that today — one "
                        "letter per topic.", base)
            except OSError:
                continue
    except Exception:
        pass
    if _decide(verdict.get("verdict"), "letter") == "propose":
        _propose("draft a letter about %s" % spark_line,
                 "I waited — no letter was written.",
                 "Your yes to draft a letter about %s." % spark_line,
                 base, kind="letter", detail=spark_line)
        return {"ok": False, "verdict": "proposed",
                "announcement": "I would like to write you a letter "
                                "about %s — it's on the review list "
                                "for your yes." % spark_line,
                "message": "I would like to write you a letter about "
                           "%s — it's on the review list for your "
                           "yes." % spark_line,
                "record": None}
    try:
        result = _letters.write_letter(root, spark=spark)
    except Exception as exc:
        return _refuse("letter", spark_line,
                       "The letter failed (%s) — nothing was "
                       "written." % exc.__class__.__name__, base)
    if not result.get("ok"):
        return _refuse("letter", spark_line,
                       result.get("message") or "The letter failed.",
                       base)
    rec = record_change("letter", spark_line,
                        "I wrote you a letter about %s — it's on "
                        "the Open Questions page." % spark_line,
                        base=base,
                        extra={"path": result.get("path"),
                               "name": result.get("name")})
    return {"ok": True, "verdict": "done",
            "announcement": "I wrote you a letter about %s — it's "
                            "on the Open Questions page." % spark_line,
            "message": result.get("message") or "", "record": rec,
            "path": result.get("path"), "name": result.get("name")}


def _do_lesson_ask(thing, switches, base=None):
    """Ask to be taught: "I don't know how to do that — can you
    show me?" The lesson itself starts only once the owner (or
    a trusted teacher) says yes — the yes comes in chat
    (handle_chat_turn), and the teacher gate does not change."""
    thing = (thing or "").strip()
    if not thing:
        return _refuse("lesson_ask", "", "Teach me what? Give it a name.",
                       base)
    if is_brushed_off("lesson_ask", thing, base):
        return _refuse("lesson_ask", thing,
                       "You told me not to ask about that again — "
                       "I won't.", base)
    verdict = _gate("ask to be taught: %s" % thing, thing,
                    switches, base)
    if verdict.get("verdict") == "deny":
        return _refuse("lesson_ask", thing,
                       verdict.get("reason") or "Denied.", base)
    question = ("I don't know how to do that — can you show me "
                "how to %s?" % thing)
    rec = record_change("lesson_ask", thing, question, base=base,
                        status="proposed",
                        extra={"thing": thing})
    return {"ok": True, "verdict": "proposed",
            "announcement": question, "message": question,
            "record": rec}


def _room_turn_count(name, base=None):
    """How many room turns are filed under this person's name —
    the number the trust proposal says out loud. Never raises."""
    try:
        from tools import forever_memory as _fm
        store = _fm.load_memories(_base(base) / "self" / "memories.json")
        return sum(1 for row in _fm.live_rows(store)
                   if (row.get("person") or "") == name and
                   (row.get("source") or "") == "room turn")
    except Exception:
        return 0


def _times(count):
    if count <= 1:
        return "once"
    if count == 2:
        return "twice"
    if count == 3:
        return "three times"
    return "%d times" % count


def _do_trust_propose(name, switches, base=None):
    """Propose a trusted person — never add one. The owner
    answers in chat (trust's own door); a "no" is remembered
    and never asked again."""
    from tools import trust as _trust
    shown = (name or "").strip()
    if not shown:
        return _refuse("trust_propose", "", "Propose who?",
                       base)
    if is_brushed_off("trust_propose", shown, base):
        return _refuse("trust_propose", shown,
                       "You told me never to ask about %s again — "
                       "I won't." % shown, base)
    verdict = _gate("propose trusting %s" % shown, shown,
                    switches, base)
    if verdict.get("verdict") == "deny":
        return _refuse("trust_propose", shown,
                       verdict.get("reason") or "Denied.", base)
    try:
        if _trust.is_trusted(shown, base=_base(base)):
            return _refuse("trust_propose", shown,
                           "%s is already trusted." % shown, base)
        if shown in _trust.pending_proposals(base=_base(base)):
            return _refuse("trust_propose", shown,
                           "I already asked about %s — I'm still "
                           "waiting for your answer." % shown, base)
        if shown in _trust.declined_names(base=_base(base)):
            return _refuse("trust_propose", shown,
                           "You already said no about %s — I won't "
                           "ask again." % shown, base)
        proposed, question = _trust.propose_trusted(
            shown, base=_base(base))
    except Exception as exc:
        return _refuse("trust_propose", shown,
                       "The trust list could not be read (%s)."
                       % exc.__class__.__name__, base)
    if not proposed:
        return _refuse("trust_propose", shown,
                       "I couldn't ask about %s right now." % shown,
                       base)
    # The ask says the reason out loud — how many times they
    # have been here — in the owner's own shape, not the trust
    # module's stored question.
    ask = ("%s has been here %s and you seem to trust %s — "
           "shall I trust %s?"
           % (shown, _times(_room_turn_count(shown, base)),
              shown, shown))
    rec = record_change("trust_propose", shown, ask,
                        base=base, status="proposed")
    return {"ok": True, "verdict": "proposed",
            "announcement": ask, "message": ask,
            "record": rec}


# A return condition that is really a time ("in 30 minutes",
# "at 3pm", "tomorrow") — the door never queues timed work,
# so a timed condition is refused, never stored as an event.
_TIMED_RE = re.compile(
    r"\b(in\s+\d+\s*(?:minutes?|hours?|seconds?|days?)|"
    r"in\s+an?\s+(?:hour|minute|day)|at\s+\d{1,2}(:\d{2})?\s*"
    r"(?:am|pm)?|tomorrow|tonight|next\s+(?:week|morning|"
    r"month))\b", re.IGNORECASE)


def _looks_timed(condition):
    return bool(_TIMED_RE.search(str(condition or "").strip()))


def _do_work(work, condition, switches, base=None):
    """Queue Wren's own work as an open loop / wonder with a
    return condition ("when the download finishes") — NEVER as
    a timed job. The no-fixed-timers rule stands: timers are
    for reminders the owner asked for, nothing else."""
    from tools import thinker_notebook as _nb
    work = (work or "").strip()
    if not work:
        return _refuse("open_loop", "", "Queue what? Give it words.",
                       base)
    if _looks_timed(condition):
        return _refuse("open_loop", work,
                       "Wren never queues timed work — timers are "
                       "for reminders you asked for, nothing else. "
                       "Give it an event to wait for instead, like "
                       "\"when the download finishes\".", base)
    if is_brushed_off("open_loop", work, base):
        return _refuse("open_loop", work,
                       "You told me never to do that again — I "
                       "won't.", base)
    verdict = _gate("queue my own work: %s" % work, "", switches,
                    base)
    if verdict.get("verdict") == "deny":
        return _refuse("open_loop", work,
                       verdict.get("reason") or "Denied.", base)
    cond = {"kind": "event", "value": str(condition or "").strip()}
    if not cond["value"]:
        cond = None
    try:
        note = _nb.add_wonder(
            work, "self-access", return_condition=cond,
            path=_base(base) / "self" / "thinker_notes.json")
    except Exception as exc:
        return _refuse("open_loop", work,
                       "I could not park that thought (%s)."
                       % exc.__class__.__name__, base)
    if note is None:
        return _refuse("open_loop", work,
                       "I could not park that thought — nothing was "
                       "queued.", base)
    rec = record_change("open_loop", work,
                        "I queued my own work: %s." % work[:60],
                        base=base,
                        extra={"note_id": note.get("id")})
    return {"ok": True, "verdict": "done",
            "announcement": "I queued my own work: %s." % work[:60],
            "message": "Queued: %s." % work, "record": rec,
            "note_id": note.get("id")}


def access(part, action, value=None, switches=None, base=None,
           **kw):
    """The one door. part is which part of itself, action is
    what to do with it ("look" / "use" / "change"), value is
    the detail. Every call goes through the gate first (see the
    module header). Returns a result dict and never raises."""
    try:
        part = (part or "").strip().lower()
        action = (action or "").strip().lower()
        root = _base(base)
        sw = switches if switches is not None else \
            _read_switches(root)
        if part not in PARTS:
            return _refuse("unknown", part or "",
                           "I don't have a part called %r." %
                           (part or ""), root)
        if part == "switch":
            # action is the switch key here ("voice", "avatar"...
            # — value carries it when action does not).
            key = value or action
            return _do_switch(key, "", sw, root)
        if part == "code":
            return _do_code(value or action, sw, root,
                            action=action)
        if part == "brain":
            return _do_brain(value or "", sw, root,
                             generate_fn=kw.get("generate_fn"))
        if part == "backup":
            if action not in ("", "use", "change", "run", "do"):
                return _refuse("backup", action,
                               "I don't know how to %r a backup — I "
                               "run it, or I don't." % action, root)
            return _do_backup(sw, root)
        if part == "repair":
            sub = (value or action or "").strip().lower()
            if sub in ("temp", "cache", "free_temp", "free space",
                       "clear temp"):
                return _do_repair_temp(sw, root,
                                       tmp_root=kw.get("tmp_root"))
            if sub.startswith("refetch") or sub.startswith("model"):
                name = (kw.get("model") or "").strip()
                if not name and " " in sub:
                    name = sub.split(None, 1)[1].strip()
                return _do_repair_refetch(name, sw, root,
                                          download_fn=kw.get(
                                              "download_fn"))
            if sub in ("restart", "stuck", "restart task",
                       "restart stuck task"):
                return _do_repair_restart(sw, root)
            return _refuse("repair", sub,
                           "I only fix small things myself: my own "
                           "temp files, a bad model file with a "
                           "trusted hash, or one stuck task. "
                           "Anything bigger, I say so and wait.",
                           root)
        if part == "letter":
            return _do_letter(sw, root)
        if part == "lesson":
            return _do_lesson_ask(value or "", sw, root)
        if part == "trust":
            return _do_trust_propose(value or "", sw, root)
        if part == "work":
            return _do_work(value or "",
                            kw.get("condition") or "", sw, root)
        return _refuse(part, action, "That part is not reachable.",
                       root)
    except Exception as exc:
        return {"ok": False, "verdict": "refused",
                "announcement": "",
                "message": "Self-access failed (%s) — nothing "
                           "changed." % exc.__class__.__name__,
                "record": None}


# --- Undo -----------------------------------------------------------


def undo_last_change(base=None):
    """Take back the last self-change that can be taken back.
    What cannot be undone (a backup, a restart, deleted temp
    files) says so plainly — and every undo also marks the
    change brushed-off, so it is never done again. Returns the
    plain reply, or None when there is nothing to take back."""
    root = _base(base)
    data = _load_changes(root)
    done = [r for r in data["changes"]
            if r.get("status") == "done"]
    if not done:
        return ("I haven't changed anything about myself yet — "
                "there is nothing to take back.")
    rec = done[-1]
    kind = rec.get("kind") or ""
    detail = rec.get("detail") or ""
    extra = rec.get("extra") or {}
    undone_note = ""
    if kind == "letter" and extra.get("path"):
        try:
            p = Path(extra["path"])
            if p.parent.name == "outbox" and \
                    str(p).startswith(str(root)):
                p.unlink(missing_ok=True)
                sidecar = p.with_suffix(".json")
                sidecar.unlink(missing_ok=True)
                undone_note = "I took that letter back."
            else:
                undone_note = ("That letter lives somewhere I "
                               "won't touch — I left it alone.")
        except OSError:
            undone_note = ("I tried to take that letter back and "
                           "couldn't — it stays where it is.")
    elif kind == "lesson" and extra.get("name"):
        try:
            from tools import teach_me as _tm
            _tm.abandon(extra["name"], speaker="owner", base=root)
            undone_note = "I stopped that lesson."
        except Exception:
            undone_note = ("I tried to stop that lesson and "
                           "couldn't — it stays open.")
    elif kind == "trust_propose":
        try:
            from tools import trust as _trust
            if detail in _trust.pending_proposals(base=root):
                _trust.answer_proposal(detail, False, base=root)
                undone_note = ("I took back the question about %s."
                               % detail)
            else:
                undone_note = ("That question is already answered — "
                               "there is nothing to take back.")
        except Exception:
            undone_note = ("I tried to take that question back and "
                           "couldn't.")
    elif kind == "repair_refetch" and extra.get("snapshot"):
        try:
            snap = Path(extra["snapshot"])
            target = root / "models" / detail
            if snap.is_file():
                shutil.copyfile(snap, target)
                undone_note = ("I put the old %s back." % detail)
            else:
                undone_note = ("The old file is gone — I can't put "
                               "it back.")
        except OSError:
            undone_note = ("I tried to put the old file back and "
                           "couldn't.")
    elif kind == "open_loop" and extra.get("note_id") is not None:
        try:
            from tools import thinker_notebook as _nb
            _nb.mark_done(
                extra["note_id"],
                path=root / "self" / "thinker_notes.json")
            undone_note = "I took that work off my list."
        except Exception:
            undone_note = ("I tried to take that work off my list "
                           "and couldn't.")
    elif kind in ("backup", "repair_temp", "repair_restart",
                  "second_brain", "code_read", "switch_ask"):
        undone_note = ("That one can't be undone — a backup stays "
                       "backed up, a restart stays restarted, and "
                       "temp files stay deleted — but I won't do "
                       "it again.")
    else:
        undone_note = "That one can't be undone — but I won't do it again."
    rec["status"] = "undone"
    _save_changes(data, root)
    mark_brushed_off(kind, detail, root)
    _journal("Undone: %s (%s)" % (kind, detail), root)
    return "%s %s" % (undone_note,
                      "I won't do that again.")


def pending_announcement(base=None):
    """The last self-change whose announcement has not reached
    the tray yet (the tray was busy). The think loop retries it
    before doing anything new. Returns the record or None."""
    try:
        for rec in reversed(_load_changes(base)["changes"]):
            if rec.get("status") == "done" and \
                    not rec.get("announced"):
                return dict(rec)
    except Exception:
        pass
    return None


def _refused_today(kind, detail, base=None):
    """True when this (kind, detail) was already refused today —
    the think loop never retries a refusal every tick."""
    today = _today()
    try:
        for rec in _load_changes(base)["changes"]:
            if rec.get("day") == today and \
                    rec.get("status") == "refused" and \
                    rec.get("kind") == kind and \
                    rec.get("detail") == detail:
                return True
    except Exception:
        pass
    return False


# --- Think-loop step ------------------------------------------------


def _learned_today(base=None):
    """New live memories dated today — "a big day of learning"
    is three or more (see LEARNED_TODAY_FLOOR). Never raises."""
    try:
        from tools import forever_memory as _fm
        store = _fm.load_memories(
            _base(base) / "self" / "memories.json")
        today = _today()
        return sum(1 for row in _fm.live_rows(store)
                   if str(row.get("date") or "")[:10] == today)
    except Exception:
        return 0


def _backup_due(base=None):
    """A self-backup is due after a big day of learning, when
    no self-backup ran today yet."""
    if _learned_today(base) < LEARNED_TODAY_FLOOR:
        return False
    today = _today()
    try:
        for rec in _load_changes(base)["changes"]:
            if rec.get("kind") == "backup" and \
                    rec.get("status") == "done" and \
                    rec.get("day") == today:
                return False
    except Exception:
        pass
    return True


def _trust_candidate(base=None):
    """The first person Wren may propose trusting: in the people
    book, not trusted, never proposed or declined, never
    brushed off, and been here three times (room turns filed
    under their name). Returns the name or None."""
    try:
        from tools import forever_memory as _fm
        from tools import trust as _trust
        root = _base(base)
        book = _fm.load_people(root / "self" / "people.json")
        store = _fm.load_memories(root / "self" / "memories.json")
        rows = _fm.live_rows(store)
        trusted = set(_trust.list_trusted(base=root))
        pending = set(_trust.pending_proposals(base=root))
        declined = {_trust._norm(n) for n in
                    _trust.declined_names(base=root)}
        for person in _fm.list_people(book):
            name = (person.get("name") or "").strip()
            if not name or name.lower() == "owner":
                continue
            if name in trusted or name in pending:
                continue
            if _trust._norm(name) in declined:
                continue
            if is_brushed_off("trust_propose", name, root):
                continue
            seen = sum(1 for row in rows
                       if (row.get("person") or "") == name and
                       (row.get("source") or "") == "room turn")
            if seen >= TRUST_SEEN_FLOOR:
                return name
    except Exception:
        pass
    return None


def _announce(res):
    """The announcement a think-tick action returns to the
    caller: (announcement, record) for a change that happened
    or a proposal that needs asking — (None, None) for a
    refusal (already recorded, never chatted about) and for a
    proposal that was already announced."""
    if not isinstance(res, dict):
        return None, None
    if res.get("verdict") == "refused":
        return None, None
    rec = res.get("record")
    if res.get("verdict") == "proposed" and rec and \
            rec.get("announced"):
        return None, None
    return res.get("announcement") or "", rec


def think_tick_actions(switches, base=None, health_findings=None,
                       generate_fn=None, download_fn=None,
                       tmp_root=None):
    """One self-access step on a think tick — at most one action,
    priority: repair (a health finding fixable by the safe list)
    → letter (an unfinished thing, none written for it yet) →
    backup (a big day of learning, none today yet) → trust
    proposal (someone been here three times). A pending
    announcement is retried before anything new. Returns
    (announcement_or_None, record_or_None). Never raises. No
    caps — each action is naturally once-per-condition, and a
    refusal today is never retried today."""
    root = _base(base)
    try:
        sw = switches if switches is not None else \
            _read_switches(root)
        pending = pending_announcement(root)
        if pending is not None:
            return pending.get("announcement") or "", pending
        # Repair: the first fixable health finding, in order. A
        # refusal is not an action — the tick falls through to
        # the next priority instead of wasting the tick, so a
        # repair with nothing to clear never stalls the letter,
        # the backup, or a trust proposal behind it.
        for finding in (health_findings or []):
            if not isinstance(finding, dict):
                continue
            key = finding.get("key") or ""
            line = finding.get("line") or ""
            if key == "disk_full":
                if _refused_today("repair_temp", "", root):
                    continue
                res = _do_repair_temp(sw, root, tmp_root=tmp_root)
                if res.get("verdict") in ("done", "proposed"):
                    return _announce(res)
                continue
            if key in ("model_missing", "model_corrupt"):
                m = re.search(r":\s*(\S+\.gguf)\s*\.?\s*$", line)
                name = m.group(1) if m else ""
                if not name or name not in KNOWN_GOOD_MODELS:
                    continue
                if _refused_today("repair_refetch", name, root):
                    continue
                res = _do_repair_refetch(
                    name, sw, root, download_fn=download_fn)
                if res.get("verdict") in ("done", "proposed"):
                    return _announce(res)
                continue
            if key == "task_stuck":
                if _refused_today("repair_restart", "", root):
                    continue
                res = _do_repair_restart(sw, root)
                if res.get("verdict") in ("done", "proposed"):
                    return _announce(res)
                continue
        # Letter: an unfinished thing, one per topic.
        try:
            from tools import letters as _letters
            spark = _letters.find_spark(root)
        except Exception:
            spark = None
        if spark:
            try:
                line = _letters._spark_line(spark)
            except Exception:
                line = str(spark)
            if not _refused_today("letter", line, root):
                res = _do_letter(sw, root)
                if res.get("verdict") in ("done", "proposed"):
                    return _announce(res)
        # Backup: a big day of learning, none today yet.
        if _backup_due(root):
            if not _refused_today("backup", "", root):
                res = _do_backup(sw, root)
                if res.get("verdict") in ("done", "proposed"):
                    return _announce(res)
        # Trust: someone been here three times.
        name = _trust_candidate(root)
        if name:
            res = _do_trust_propose(name, sw, root)
            return _announce(res)
        return None, None
    except Exception:
        return None, None


# --- Chat door ------------------------------------------------------

_KIND_LABELS = (
    ("backup", ("backup", "back up", "back yourself up",
               "backing up")),
    ("letter", ("letter", "letters", "write")),
    ("trust_propose", ("trust",)),
    ("repair_restart", ("restart", "stuck")),
    ("repair_temp", ("temp", "cache", "disk", "space")),
    ("repair_refetch", ("model", "fetch")),
    ("lesson_ask", ("teach", "lesson", "learn")),
    ("second_brain", ("second brain", "brain")),
    ("code_read", ("code", "read")),
    ("open_loop", ("work", "queue")),
    ("switch_ask", ("switch",)),
)


def _match_kind(words):
    """The self-change kind a "don't <words> again" names, or
    None when it names none of them."""
    text = " ".join(words).strip()
    for kind, labels in _KIND_LABELS:
        for label in labels:
            if label and label in text:
                return kind
    return None


# Words that carry no content in a "don't <thing> again" turn
# — the label words themselves ("write", "back") and plain
# grammar — so the granularity check compares only what the
# owner actually named.
_KIND_STOP_WORDS = frozenset((
    "the", "a", "an", "about", "that", "this", "it", "do",
    "does", "write", "back", "up", "my", "own", "again",
    "ever", "don't", "dont", "yourself", "myself", "to", "of",
    "on", "for", "and", "or"))


_YES = re.compile(r"^(yes|yeah|yep|ok|okay|sure|go ahead|do it|please do)\.?$",
                  re.I)
_NO = re.compile(r"^(no|nope|not now|don't|dont|never)\.?$", re.I)


def _has_done_change(base=None):
    """True when a self-change is done and so can be taken back
    — the undo branch claims "undo that" only then; otherwise
    the turn falls through to the file-ops undo, which owns
    "undo that" for file edits, exactly as before V27."""
    try:
        return any(r.get("status") == "done"
                   for r in _load_changes(base)["changes"])
    except Exception:
        return False


def _mark_spoken(res, base=None):
    """A self-change whose announcement was just spoken in chat
    (the chat door returned it as the reply) is marked
    announced, so the think tick never parks it in the tray
    and says it a second time. The think tick is the only
    other announcer, and it marks announced when it parks."""
    try:
        rec = (res or {}).get("record")
        if rec is not None:
            mark_announced(rec.get("id"), base)
    except Exception:
        pass


def handle_chat_turn(text, switches=None, base=None,
                     speaker="owner"):
    """The self-access door in chat (CLI + GUI talk path).
    Owner only — a stranger never triggers a self-change.
    Returns the reply string, or None when the turn is not a
    self-access ask — an ordinary turn falls through to the
    brain untouched. Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        if (speaker or "owner") != "owner":
            return None
        root = _base(base)
        sw = switches if switches is not None else \
            _read_switches(root)
        low = stripped.lower().strip()
        # A "don't ... again" turn is a rule for the future,
        # never a command to do the thing — it must reach the
        # brush-off branch below, not the backup branch
        # ("don't back yourself up again" contains "back
        # yourself up").
        is_dont_again = bool(re.match(
            r"don't (?:ever )?(.+?) again\.?$", low))
        # "what did you change about yourself?"
        if "what did you change about yourself" in low or \
                "what have you changed about yourself" in low or \
                "what did you change" in low:
            return changes_text(root)
        # "what can you change about yourself?"
        if "what can you change about yourself" in low:
            return ("I can use every part of myself however I want "
                    "— my memory, my models, my files, my pictures, "
                    "fixing my own little problems, backing myself "
                    "up, writing you letters, asking to be taught. "
                    "The switches are yours alone — only you flip "
                    "them — and I never change my own code. Ask me "
                    "what I changed about myself any time.")
        # "that's not you" — the owner's correction of the
        # self-summary (V28, item 9): the line comes out and is
        # brushed off, so it never returns. "That's not you"
        # alone asks which line; with the line named, it is
        # corrected at once.
        if low.startswith("that's not you"):
            from tools import self_guide as _guidemod
            rest = low[len("that's not you"):].strip(" ,.!-")
            if not rest:
                return ("Tell me which line is not me, and I will "
                        "take it out and never bring it back.")
            ok, msg = _guidemod.correct_summary(rest, base=root)
            return msg
        # "how do you see yourself" — the summary, plainly, in
        # its own words (a deterministic answer, no brain
        # needed). Nothing written yet says so plainly.
        if "how do you see yourself" in low or \
                "what is your summary" in low:
            from tools import self_guide as _guidemod
            lines = _guidemod.summary_lines(
                _guidemod.load_summary(root))
            if not lines:
                return ("I have not written a summary of myself "
                        "yet — nothing to tell you, and I will not "
                        "invent one.")
            return "How I see myself:\n" + "\n".join(
                "- " + line for line in lines)
        # "how do you sound" — the learned voice, plainly, in
        # its own words (a deterministic answer, no brain
        # needed). Nothing learned yet says so plainly.
        if "how do you sound" in low or "how do i sound" in low:
            from tools import persona as _personamod
            _voice = _personamod.learned_voice(
                root / "self" / "selfvoice.json")
            if not _voice:
                return ("I have not learned a way of sounding "
                        "yet — tell me how to sound (\"say it "
                        "shorter\", \"sound warmer\") and I will "
                        "learn it.")
            return "How I sound:\n" + "\n".join(
                "- " + line for line in _voice)
        # "say it ..." / "sound ..." / "talk like ..." — the
        # owner teaching Wren how to sound (V28, item 8): the
        # line is stored as a learned voice line, in her own
        # words. Narrow on purpose: "say it again" is a repeat
        # (not a teaching), "sound on/off/louder" is the
        # system sound or the volume (not a voice), "like
        # that/this" with nothing after it is mimicry — and
        # anything else falls through to the brain untouched.
        _teach = None
        if low.startswith("say it "):
            _rest = stripped[len("say it "):].strip()
            if _rest and _rest.lower() not in ("again",
                                               "like that",
                                               "like this"):
                _teach = stripped
        elif low.startswith("sound "):
            _rest = low[len("sound "):].strip()
            if _rest and _rest not in ("on", "off", "louder",
                                       "quieter", "up", "down"):
                _teach = stripped
        elif low.startswith("talk like "):
            _rest = stripped[len("talk like "):].strip()
            if _rest and _rest.lower() not in ("that", "this"):
                _teach = stripped
        if _teach:
            from tools import persona as _personamod
            ok, msg = _personamod.update_voice(_teach, base=root)
            return msg
        # "don't sound ..." / "don't say it ..." / "don't talk
        # like ..." — the owner's correction of the voice (V28,
        # item 8). The taught line carries its verb ("sound
        # formal", "say it shorter"), so the correction
        # rebuilds that shape before it corrects; bare ("don't
        # sound like that") asks which one — mirroring "that's
        # not you".
        _verb = None
        _rest = ""
        if low.startswith("don't sound "):
            _verb, _rest = "sound ", stripped[len("don't sound "):]
        elif low.startswith("don't say it "):
            _verb, _rest = "say it ", stripped[len("don't say it "):]
        elif low.startswith("don't talk like "):
            _verb, _rest = "talk like ", stripped[
                len("don't talk like "):]
        if _verb is not None:
            from tools import persona as _personamod
            _rest = _rest.strip(" ,.!-")
            if _rest.lower().endswith(" again"):
                _rest = _rest[:-len(" again")].strip()
            if not _rest or _rest.lower() in ("like that",
                                              "like this", "that",
                                              "this"):
                return ("Tell me which way of sounding is not "
                        "right, and I will take it out and never "
                        "bring it back.")
            ok, msg = _personamod.correct_voice(_verb + _rest,
                                                base=root)
            return msg
        # "back yourself up" — never on a "don't ... again"
        # turn (see is_dont_again above).
        if ("back yourself up" in low or "back up yourself" in low) \
                and not is_dont_again:
            res = access("backup", "run", switches=sw, base=root)
            _mark_spoken(res, root)
            return res.get("announcement") or res.get("message")
        # "read your own code" / "read tools/<file>"
        m = re.search(r"read (?:your own )?(tools/\S+\.py|gui/\S+\.py|main\.py)\b",
                      low)
        if m or "read your own code" in low:
            path = m.group(1) if m else "tools/self_access.py"
            res = access("code", "read", path, switches=sw, base=root)
            _mark_spoken(res, root)
            return res.get("message") or res.get("announcement")
        # "don't do that again" / "don't <thing> again" — a rule
        # for the future, never a stop for now (the cancel door
        # skips this shape so it reaches here).
        m = re.match(r"don't (?:ever )?(.+?) again\.?$", low)
        if m:
            thing = m.group(1).strip()
            if thing in ("do that", "do it", "that", "do that thing",
                         "that thing"):
                return undo_last_change(root)
            kind = _match_kind(thing.split())
            data = _load_changes(root)
            done = [r for r in data["changes"]
                    if r.get("status") == "done"]
            target = None
            if kind:
                for rec in reversed(done):
                    if rec.get("kind") == kind:
                        target = rec
                        break
            if target is None:
                # Nothing of that kind done yet — but the kind
                # is named, so the rule still stands: never do
                # it again. When no kind is named at all ("don't
                # do the dishes again"), nothing of Wren's is
                # named, so the turn falls through to the brain
                # and other doors instead of being answered here.
                if kind:
                    mark_brushed_off(kind, "", root)
                    return ("Okay — I won't %s again." % thing)
                return None
            # The brush-off lands at the right granularity: the
            # thing names this instance when its words overlap
            # the done change's detail ("letters about the
            # fence"), and the whole kind when it names only the
            # kind ("write letters"). A kind-level brush-off
            # covers every instance of it.
            detail = target.get("detail") or ""
            thing_words = set(re.findall(
                r"[a-z]+", thing.lower())) - _KIND_STOP_WORDS
            detail_words = set(re.findall(
                r"[a-z]+", detail.lower())) - _KIND_STOP_WORDS
            if thing_words & detail_words:
                mark_brushed_off(target.get("kind") or "", detail,
                                 root)
            else:
                mark_brushed_off(target.get("kind") or "", "", root)
            return ("Okay — I won't %s again."
                    % (detail or "do that"))
        # "undo that" / "take that back" — only when there is a
        # self-change to take back; otherwise the turn falls
        # through to the file-ops undo, which owns "undo that"
        # for file edits, exactly as before V27.
        if low in ("undo that", "take that back",
                   "undo what you just did", "undo it"):
            if not _has_done_change(root):
                return None
            return undo_last_change(root)
        # yes / no answering a pending self-access proposal
        # (lesson-ask or switch-ask — trust's own door answers
        # trust proposals first, since it runs before this one).
        pending = [r for r in _load_changes(root)["changes"]
                   if r.get("status") == "proposed" and
                   r.get("kind") in ("lesson_ask", "switch_ask")]
        if pending and (_YES.match(low) or _NO.match(low)):
            rec = pending[-1]
            kind = rec.get("kind")
            detail = rec.get("detail") or ""
            if _NO.match(low):
                mark_brushed_off(kind, detail, root)
                _set_status(rec.get("id"), "refused", root)
                return "Okay — I won't ask about that again."
            if kind == "lesson_ask":
                from tools import teach_me as _tm
                _lesson, msg = _tm.start_lesson(
                    detail, detail, teacher="owner", base=root,
                    switches=sw)
                if _lesson is None:
                    return msg or ("I couldn't start that lesson.")
                _set_status(rec.get("id"), "done", root)
                _lesson_rec = record_change(
                    "lesson", detail,
                    "I started a lesson: %s." % detail,
                    base=root, extra={"name": detail})
                _mark_spoken({"record": _lesson_rec}, root)
                return msg
            if kind == "switch_ask":
                _set_status(rec.get("id"), "done", root)
                return ("Only you can flip it — say \"turn %s on\" "
                        "or tap it on the switches page, and I'll "
                        "use it from there." % detail)
        return None
    except Exception:
        return None
