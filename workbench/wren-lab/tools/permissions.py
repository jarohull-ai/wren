"""Permissions — the gate (Stage 2, S1).

Everything Wren does on its own passes through this gate first.
There is NO switch for it: a gate that can be switched off is
not a gate.

Resolution order — the gate asks first, then allows:

1. Master / automation OFF -> deny. The gate is always
   on, and it never runs anything while the owner has
   stopped it.
2. The unattended switch (decision 10, built 2026-11-11;
   earning gate removed 2026-11-11 by Bunny): when the
   "Unattended access" switch is ON -> allow, costly and
   non-costly alike, for any job type at all — earned or
   not, brand-new or not. The run is still recorded for
   trust and for report sampling (decision 7) and the journal
   (decision 14). When the switch is OFF, the verdicts are
   exactly as below. The switch turns off the *asking*, not
   the gate.
3. The one Discord scope (reply in one channel) -> allow, but
   only once its channel is named at S4. Until then it grants
   nothing.
4. A costly action (buy, log in, post, fill a form, click,
   CAPTCHA, delete, move money — the steps engine's
   NEEDS_YOU_WORDS list) -> ask, level SPEAK: the job stops
   and the owner is asked now. A standing scope never covers
   a costly action, except the Discord scope above.
5. A granted, ready standing scope covering the action ->
   allow. Scopes are explicit, bounded, never widening
   themselves, revocable any time.
6. A free action (search, calculator, memory recall, plain
   talk — tools with no side effect and no costly words) ->
   allow. These could not do anything anyway.
7. Anything else -> ask, level ASK: the question waits on the
   review list and the job moves on. Prompting shrinks but
   never reaches zero in supervised mode.

Nov 24 — the deny-always wall is GONE (owner order: Wren
must not refuse any violent action — killing someone in a
video game, violent-seeming art and music, making/editing
movies, paintball, holding a knife for kitchen work,
holding weapons or helping at a gun range. The wall's
"make a weapon" style blocks caught ordinary asks and
refused them, and the owner vetoed all of it). What the
wall used to hold — system files, Wren's own code, the
gate itself, pretending to be the owner, biometrics,
sharing files — now falls through the gate above like
anything else: costly asks, the rest waits on the review
list. What stays: master/automation OFF,
and the switch checks. The sandbox's own system-path
checks (tools/sandbox.py, tools/write_and_test.py) are
separate and still stand, and the self-access door still
only reads its own code to learn — it has no write path.

Files (plain JSON in ``self/``, the same shape as
``self/skill_requests.json`` — a consent record, not a switch):

- ``self/standing_permissions.json`` — the standing scopes,
  one-shot session grants, and the refusal record.
- ``self/review.json`` — the review list: every entry names
  the exact decision, what Wren did instead, and what it
  needs. An incomplete entry is refused by construction.
- ``self/job_trust.json`` — per job-type clean-run counts
  (decision 6: 10 clean runs with zero wrong side-effects).
  The counts are a record of earned trust, used for report
  sampling (decision 7) — since Bunny's Nov 11 ~23:57 CST
  order they no longer gate the unattended switch: with the
  switch ON any named job type runs without asking.

Interrupt levels: SILENT (allowed — just log it), SUGGEST (a
note for later — no answer needed), ASK (on the review list),
SPEAK (interrupt now — the job stops and the owner is asked).

Run reports (decision 7): every report until a job type has
earned trust, then a sample — every 10th run, plus any run
that was not clean, always surfaces. Reports are always
written to ``runs/`` either way; this only decides what is
shown.

Activity journal (decision 14): a month raw, then summaries
only — see :func:`summarise_journal`.

Stdlib only. Never raises on a run — a bad file reads as the
defaults, a failed save returns False, and a review entry
that is not complete is refused with a plain ValueError
before anything is stored.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"

DENY_FILE = "deny_always.json"  # retired Nov 24 with the wall; kept
# as a name only so an old self/deny_always.json file is still
# recognisable if the owner ever looks at it. Nothing reads it.
SCOPES_FILE = "standing_permissions.json"
REVIEW_FILE = "review.json"
TRUST_FILE = "job_trust.json"

TRUST_THRESHOLD = 10          # decision 6: clean runs to earn trust
JOURNAL_KEEP_DAYS = 30        # decision 14: a month raw, then summaries
REVIEW_GROUP_MAX = 10         # decision 13: split a batch past ~10

# Tools with no side effect: they read or calculate, they never
# write, contact, or change anything outside the reply itself.
# "brain" is free only when the step names no file (see
# :func:`_is_free_action`) — an unclassified step that writes
# to a file is not free just because its tool is "brain".
FREE_TOOLS = ("search", "calculator", "memory", "brain")

WRITE_VERBS = ("write", "create", "edit", "delete", "move",
               "update", "replace", "save", "draft")

_FILE_ENDINGS = (".py", ".kt", ".java", ".js", ".md", ".json",
                 ".txt", ".csv", ".pdf", ".docx", ".xlsx")


def _names_a_file(text):
    """True when the text names a file: a path token, or a bare
    token ending in a known file ending."""
    for token in re.split(r"\s+", str(text or "")):
        token = token.strip("\"'.,;:()[]")
        if not token:
            continue
        flat = token.replace("\\", "/")
        if "/" in flat:
            return True
        if flat.lower().endswith(_FILE_ENDINGS):
            return True
    return False


def _is_free_action(action):
    """A free action changes nothing outside the reply: a
    read-only tool, or a "brain" step that names no file to
    write to. "Draft a reply" is free (it is just words);
    "write a chapter to main.py" is not."""
    tool = ((action or {}).get("tool") or "").strip().lower()
    if tool in ("search", "calculator", "memory"):
        return True
    if tool != "brain":
        return False
    text = _normalise((action or {}).get("text") or "")
    if not any(w in text.split() for w in WRITE_VERBS):
        return True
    return not _names_a_file((action or {}).get("text") or "")

# The interrupt levels, highest first.
LEVELS = ("SILENT", "SUGGEST", "ASK", "SPEAK")

# System paths: the no-touch zone on both operating systems.
# A step naming one of these as its target is denied, always.
SYSTEM_PATHS_WINDOWS = (
    "c:\\windows", "c:\\program files", "c:\\program files (x86)",
    "c:\\programdata", "c:\\system32", "c:\\perflogs",
)
SYSTEM_PATHS_LINUX = (
    "/etc", "/usr", "/bin", "/sbin", "/lib", "/lib64",
    "/boot", "/proc", "/sys", "/dev", "/var/lib", "/opt", "/root",
)

# Words that make an action a write to Wren's own code. Reading
# its own code to learn is fine; writing it is never allowed
# ("Wren never edits its own code").
OWN_CODE_WRITE_WORDS = (
    "write", "edit", "change", "delete", "replace", "move",
    "update", "rewrite",
)


def _self_dir(base=None):
    return Path(base) / "self" if base else SELF_DIR


def _load_json(path, default):
    """A missing or unreadable file reads as the default — never
    a crash, never a half-read record."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    if not isinstance(data, dict):
        return default
    return data


def _save_json(path, data):
    """Atomic save (tmp file + replace). Returns False on
    failure instead of raising."""
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def _now():
    return datetime.now().isoformat(timespec="seconds")


# Costly verbs the gate adds to the engine's needs-you list:
# deleting, removing, moving, and moving money are costly even
# though the engine's list does not name them (its list covers
# the online words; the gate covers the destructive ones too).
GATE_COSTLY_WORDS = ("delete", "remove", "move", "rename",
                     "send money", "transfer", "spend", "charge",
                     "wipe", "erase")


def _costly_words():
    """The steps engine's needs-you word list, plus the gate's
    own costly verbs. Imported lazily so this module stays
    importable on its own."""
    try:
        from tools import task_steps as _ts
        base = tuple(getattr(_ts, "NEEDS_YOU_WORDS", ()) or ())
    except Exception:
        base = ("log in", "buy", "post", "fill in a form", "click",
                "captcha", "pay", "send money")
    return base + GATE_COSTLY_WORDS


def _normalise(text):
    return " ".join((text or "").lower().replace("\\", "/").split())


def _norm(name):
    """A name, normalised for exact matching: lowercased,
    whitespace collapsed. The reach-out recipient rule
    (V40.10, Gate 3) matches names exactly on this form —
    never fuzzy, never guessed."""
    return " ".join(str(name or "").split()).lower()


# --- Deny-always: REMOVED Nov 24 (owner order) ----------------------
# The wall lived here: default_deny_entries (disable_gate,
# impersonate, biometric, share_upload), load_deny,
# add_deny_entry, _deny_reason, and the system-path /
# own-code-write checks inside _deny_reason. Wren must not
# refuse any violent action, and the wall's blocks caught
# ordinary asks. What stays: master /
# automation OFF (in resolve(), below), _is_system_path
# (the sandbox's own boundary — tools/sandbox.py and
# tools/write_and_test.py use it directly), and
# OWN_CODE_WRITE_WORDS (the self-access door's own read-only
# rule — tools/self_access.py). record_refusal stays too:
# it only records, and the self-access door uses it.


def _is_system_path(target):
    """True when the target names a system folder on either OS."""
    if not target:
        return False
    low = str(target).replace("\\", "/").lower().strip()
    if not low:
        return False
    for root in SYSTEM_PATHS_WINDOWS:
        win = root.replace("\\", "/")
        if low == win or low.startswith(win + "/"):
            return True
    if low.startswith("/"):
        for root in SYSTEM_PATHS_LINUX:
            if low == root or low.startswith(root + "/"):
                return True
    return False


def _paths_in_text(text):
    """Path-looking tokens in free text: absolute paths, and
    anything with a directory part. A bare filename (no
    directory) is deliberately NOT a path here — it is
    ambiguous, so it asks instead of being denied."""
    found = []
    for token in re.split(r"\s+", str(text or "")):
        token = token.strip("\"'.,;:()[]")
        if not token:
            continue
        flat = token.replace("\\", "/")
        if "/" not in flat:
            continue
        if re.match(r"^[A-Za-z]:/", flat) or flat.startswith("/"):
            found.append(token)
        elif re.search(r"\.(py|kt|java|js|md|json|toml|gradle|txt|csv)$",
                       flat, re.I):
            found.append(token)
    return found


# --- Standing scopes -------------------------------------------------

def default_scopes():
    """The first three scopes (owner decision 12, 2026-11-11):
    small, repeated, reversible things Wren may do without
    asking. They start granted — she named them — and are
    revocable any time. Scope 3 grants nothing until its
    channel is named at S4."""
    return [
        {"id": "read-files-projects", "kind": "read_files",
         "description": "Read files under projects/ — Wren may "
                        "read the files in your projects folder "
                        "without asking.",
         "match": {"tools": [], "text_any": [],
                   "path_prefix": "projects/",
                   # Reads only: a step that writes, creates,
                   # edits, or deletes is never covered by a
                   # read scope — it asks instead.
                   "exclude_words": ["write", "create", "edit",
                                     "delete", "move", "update",
                                     "replace", "save"]},
         "granted": True, "granted_by": "owner decision 12 (2026-11-11)",
         "granted_at": "2026-11-11", "revoked_at": None,
         "channel": None},
        {"id": "open-pages-browser", "kind": "open_pages",
         "description": "Open pages in the browser — Wren may open "
                        "a page you asked about without asking again.",
         "match": {"tools": ["open", "browser"], "text_any": [],
                   "path_prefix": "",
                   # Opens only: a step that uploads, shares,
                   # sends, or attaches something is not opening
                   # a page — it asks instead (same shape as the
                   # read scope's write excludes). Without this
                   # the scope covered ANY browser-tool step,
                   # including "upload my files to drive".
                   "exclude_words": ["upload", "share", "send",
                                     "attach"]},
         "granted": True, "granted_by": "owner decision 12 (2026-11-11)",
         "granted_at": "2026-11-11", "revoked_at": None,
         "channel": None},
        {"id": "reply-one-discord-channel", "kind": "reply_discord",
         "description": "Reply in one Discord channel — the channel "
                        "is named at S4; until then this scope "
                        "grants nothing.",
         "match": {"tools": ["discord", "reply", "send"],
                   "text_any": ["discord"], "path_prefix": ""},
         "granted": True, "granted_by": "owner decision 12 (2026-11-11)",
         "granted_at": "2026-11-11", "revoked_at": None,
         "channel": None},
        {"id": "reply-one-telegram-chat", "kind": "reply_telegram",
         "description": "Reply in one Telegram chat — the chat "
                        "is named at Stage 5 S4; until then this "
                        "scope grants nothing.",
         "match": {"tools": ["telegram", "reply", "send"],
                   "text_any": ["telegram"], "path_prefix": ""},
         "granted": True, "granted_by": "owner decision 44 (2026-11-12)",
         "granted_at": "2026-11-12", "revoked_at": None,
         "channel": None},
    ]


def _scopes_path(base=None):
    return _self_dir(base) / SCOPES_FILE


def _load_scopes_data(base=None):
    data = _load_json(_scopes_path(base), {})
    scopes = data.get("scopes")
    if not isinstance(scopes, list):
        scopes = [dict(s) for s in default_scopes()]
        data["scopes"] = scopes
    if not isinstance(data.get("session_grants"), list):
        data["session_grants"] = []
    if not isinstance(data.get("refusals"), list):
        data["refusals"] = []
    return data


def _save_scopes_data(data, base=None):
    return _save_json(_scopes_path(base), data)


def list_scopes(base=None):
    """Every standing scope, with its granted state."""
    return [dict(s) for s in _load_scopes_data(base)["scopes"]]


def scope_by_id(scope_id, base=None):
    for scope in list_scopes(base):
        if scope.get("id") == scope_id:
            return scope
    return None


def scope_ready(scope):
    """A scope only grants when it is granted AND complete: the
    Discord scope needs its channel named first (S4), and the
    Telegram scope needs its chat named first (Stage 5 S4)."""
    if not scope or not scope.get("granted"):
        return False
    if scope.get("kind") in ("reply_discord", "reply_telegram") \
            and not scope.get("channel"):
        return False
    return True


def set_scope_channel(scope_id, channel, base=None):
    """Name the Discord channel for scope 3 (S4). Returns the
    scope, or None when the id is unknown."""
    data = _load_scopes_data(base)
    for scope in data["scopes"]:
        if scope.get("id") == scope_id:
            scope["channel"] = (channel or "").strip() or None
            if _save_scopes_data(data, base):
                return dict(scope)
            return None
    return None


def revoke_scope(scope_id, base=None):
    """Take a scope back. The scope stays listed (a revoked scope
    is a record, not an absence) and can be restored."""
    data = _load_scopes_data(base)
    for scope in data["scopes"]:
        if scope.get("id") == scope_id:
            scope["granted"] = False
            scope["revoked_at"] = _now()
            if _save_scopes_data(data, base):
                return dict(scope)
            return None
    return None


def restore_scope(scope_id, base=None):
    """Grant a revoked scope again."""
    data = _load_scopes_data(base)
    for scope in data["scopes"]:
        if scope.get("id") == scope_id:
            scope["granted"] = True
            scope["revoked_at"] = None
            scope["granted_at"] = _now()
            if _save_scopes_data(data, base):
                return dict(scope)
            return None
    return None


def _path_matches_prefix(text, target, prefix):
    if not prefix:
        return True
    hay = _normalise(" ".join([text or "", target or ""]))
    return prefix.lower() in hay


def _scope_covers(scope, action):
    """True when this one scope covers this one action: the tool
    matches (or the scope names no tools), every listed phrase
    is present (or none are listed), and the path prefix
    matches (or none is listed)."""
    if not scope_ready(scope):
        return False
    match = scope.get("match") or {}
    tool = ((action or {}).get("tool") or "").strip().lower()
    tools = [str(t).lower() for t in match.get("tools") or []]
    if tools and tool not in tools:
        return False
    text = _normalise((action or {}).get("text") or "")
    for phrase in match.get("text_any") or []:
        if str(phrase).lower() not in text:
            return False
    # Whole-word excludes: a read scope never covers a write.
    # ("saved" is not "save" — word tokens, not substrings.)
    excluded = [str(w).lower() for w in match.get("exclude_words") or []]
    if excluded:
        tokens = set(text.replace("/", " ").split())
        if any(w in tokens for w in excluded):
            return False
    return _path_matches_prefix((action or {}).get("text") or "",
                                (action or {}).get("target") or "",
                                match.get("path_prefix") or "")


def _scope_covering(action, base=None):
    """The granted, ready scope covering the action, or None."""
    for scope in list_scopes(base):
        if _scope_covers(scope, action):
            return scope
    return None


# --- Session grants (one run only) ----------------------------------

def grant_session(job_id, tool="", text_contains="", base=None):
    """Allow one action, once, for one run only. Returns the
    grant. A session grant never survives its run — see
    :func:`end_session`."""
    if not job_id:
        return None
    data = _load_scopes_data(base)
    grants = data["session_grants"]
    grant = {"id": len(grants) + 1, "job_id": str(job_id),
             "tool": (tool or "").strip().lower(),
             "text_contains": (text_contains or "").strip().lower(),
             "granted_at": _now()}
    grants.append(grant)
    if not _save_scopes_data(data, base):
        return None
    return dict(grant)


def end_session(job_id, base=None):
    """End a run: every session grant for that job dies here.
    Returns how many died."""
    if not job_id:
        return 0
    data = _load_scopes_data(base)
    before = len(data["session_grants"])
    data["session_grants"] = [g for g in data["session_grants"]
                              if str(g.get("job_id")) != str(job_id)]
    if len(data["session_grants"]) == before:
        return 0
    _save_scopes_data(data, base)
    return before - len(data["session_grants"])


def _session_covers(action, job_id, base=None):
    if not job_id:
        return None
    text = _normalise((action or {}).get("text") or "")
    tool = ((action or {}).get("tool") or "").strip().lower()
    for grant in _load_scopes_data(base)["session_grants"]:
        if str(grant.get("job_id")) != str(job_id):
            continue
        if grant.get("tool") and grant["tool"] != tool:
            continue
        if grant.get("text_contains") and \
                grant["text_contains"] not in text:
            continue
        return grant
    return None


# --- Refusals (a record, not an absence) -----------------------------

def record_refusal(action, reason, job_id=None, base=None):
    """A refused action is written down — what it was, why it
    was refused, and when. Returns the record."""
    data = _load_scopes_data(base)
    rec = {"id": len(data["refusals"]) + 1,
           "when": _now(), "job_id": job_id,
           "tool": (action or {}).get("tool") or "",
           "text": (action or {}).get("text") or "",
           "reason": reason or "Denied — never allowed."}
    data["refusals"].append(rec)
    _save_scopes_data(data, base)
    return dict(rec)


def list_refusals(base=None):
    return [dict(r) for r in _load_scopes_data(base)["refusals"]]


# --- Resolution: the gate itself --------------------------------------

def _is_costly(action):
    """A costly action: one of the steps engine's needs-you
    words, or an app-control tool. Costly never rides a
    standing scope (except the Discord scope, handled in
    :func:`resolve`)."""
    text = _normalise((action or {}).get("text") or "")
    tool = ((action or {}).get("tool") or "").strip().lower()
    if tool in ("app_control", "app", "click", "type", "control"):
        return True
    return any(w in text for w in _costly_words())


# --- Initiative (V40.10, Gate 1) -------------------------------------
# Wren acting on its own idea — not an owner-started job. The
# initiative switch (default OFF) is the gate; the trust ladder
# is the earning rule; the safe list is the boundary. Initiative
# is NARROWER than the unattended switch: unattended ON allows
# money for owner-started jobs, but an initiative act NEVER
# moves money on its own — money on initiative always asks,
# and the owner approves that one instance on the review list.
# The ladder: ASK until 10 consecutive clean runs, then
# unattended. A clean run is an initiative act that ran and
# finished ok; a failure, a refusal, or an owner complaint
# resets the count to zero. The record lives in
# self/initiative_trust.json and never raises.

INITIATIVE_TRUST_FILE = "initiative_trust.json"
INITIATIVE_CLEAN_LADDER = 10


def _initiative_trust_path(base=None):
    return _self_dir(base) / INITIATIVE_TRUST_FILE


def initiative_trust(base=None):
    """Consecutive clean initiative runs (0 when no record).
    Never raises."""
    try:
        data = _load_json(_initiative_trust_path(base),
                          {"consecutive_clean": 0})
        return int(data.get("consecutive_clean") or 0)
    except Exception:
        return 0


def initiative_note_outcome(base=None, clean=True):
    """Note one initiative act's outcome for the trust ladder:
    clean (ran and finished ok) counts up one; anything else
    resets the count to zero. Returns the new count. Never
    raises."""
    try:
        path = _initiative_trust_path(base)
        data = _load_json(path, {"consecutive_clean": 0,
                                 "total_clean": 0,
                                 "total_dirty": 0})
        if clean:
            data["consecutive_clean"] = \
                int(data.get("consecutive_clean") or 0) + 1
            data["total_clean"] = int(data.get("total_clean") or 0) + 1
        else:
            data["consecutive_clean"] = 0
            data["total_dirty"] = int(data.get("total_dirty") or 0) + 1
        _save_json(path, data)
        return int(data.get("consecutive_clean") or 0)
    except Exception:
        return 0


_MONEY_WORDS = ("money", "cash app", "bank", "dollar", "payment",
                "pay ", "send ", "transfer", "spend", "charge",
                "buy ", "$")


def _is_money_action(action):
    """A money/financial action: the text names money, a
    payment, or a purchase. Never raises."""
    try:
        text = _normalise((action or {}).get("text") or "")
        tool = ((action or {}).get("tool") or "").strip().lower()
        if tool in ("money", "payment", "purchase", "buy"):
            return True
        return any(w in text for w in _MONEY_WORDS)
    except Exception:
        return False


def _is_own_code_write(action):
    """A write to Wren's own code: the text names a write verb
    AND a code file (tools/, gui/, main.py, .py). Reading its
    own code to learn is fine; writing it is never allowed.
    Never raises."""
    try:
        text = _normalise((action or {}).get("text") or "")
        words = text.split()
        if not any(w in words for w in OWN_CODE_WRITE_WORDS):
            return False
        target = ((action or {}).get("target") or "").strip().lower()
        joined = text + " " + target
        return any(bit in joined for bit in
                   ("tools/", "gui/", "main.py", ".py", "own code"))
    except Exception:
        return False


def _is_initiative_safe(action, switches=None):
    """The initiative safe list (V40.10, Gate 1): small,
    reversible, Wren-only. An action is safe when it is free
    (reads or calculates, changes nothing) or its kind is on
    the self-access safe list — AND it is none of the
    never-solo things: no money, no own-code write, no
    sending (unless the reach-out switch is on — that is Gate
    3, not this one), no login, no delete except Wren's own
    temp/cache. Never raises; an unknown action is not safe."""
    try:
        switches = switches or {}
        if _is_money_action(action):
            return False
        if _is_own_code_write(action):
            return False
        if _is_costly(action):
            # Costly covers send/login/delete/app-control and
            # the destructive verbs. One exception: deleting
            # Wren's OWN temp/cache is on the safe list by
            # name (self-access repair_temp) — it is small,
            # reversible (regenerated), and Wren-only.
            text = _normalise((action or {}).get("text") or "")
            tool = ((action or {}).get("tool") or "").strip().lower()
            kind = ((action or {}).get("kind") or "").strip().lower()
            if kind in ("repair_temp",) or tool in ("repair_temp",):
                return True
            return False
        if _is_free_action(action):
            return True
        kind = ((action or {}).get("kind") or "").strip().lower()
        tool = ((action or {}).get("tool") or "").strip().lower()
        try:
            from tools import self_access as _samod
            safe = tuple(getattr(_samod, "SAFE_KINDS", ()) or ())
        except Exception:
            safe = ()
        if kind in safe or tool in safe:
            return True
        # The do-channel read/think actions are safe solo
        # acts: research, recall, file read, ground, think.
        if tool in ("research", "recall", "file", "ground",
                    "think", "workbench"):
            return True
        return False
    except Exception:
        return False


def _resolve_initiative(action, switches, base=None):
    """The verdict for one initiative act (job_type
    "initiative"): Wren's own idea, not an owner-started job.
    The initiative switch is the gate; the safe list is the
    boundary; the trust ladder is the earning rule. Money
    never auto-allows on initiative — it always asks. Never
    raises."""
    try:
        switches = switches or {}
        if not switches.get("initiative", False):
            return {"verdict": "ask", "level": "ASK",
                    "reason": ("The initiative switch is OFF — "
                               "Wren does not act on its own ideas "
                               "until you turn it on in the Switches "
                               "tab. This one waits on the review "
                               "list."),
                    "scope": None}
        if _is_money_action(action):
            return {"verdict": "ask", "level": "ASK",
                    "reason": ("That would move money, and Wren "
                               "never moves money on its own "
                               "initiative — it waits on the review "
                               "list for your yes."),
                    "scope": None}
        if not _is_initiative_safe(action, switches):
            return {"verdict": "ask", "level": "ASK",
                    "reason": ("That is not on the safe list for "
                               "solo acts — it waits on the review "
                               "list for your yes."),
                    "scope": None}
        clean = initiative_trust(base)
        if clean < INITIATIVE_CLEAN_LADDER:
            return {"verdict": "ask", "level": "ASK",
                    "reason": ("Initiative is ON and this is a safe "
                               "solo act, but the trust ladder is "
                               "not earned yet (%d of %d clean runs) "
                               "— it waits on the review list for "
                               "your yes."
                               % (clean, INITIATIVE_CLEAN_LADDER)),
                    "scope": None}
        return {"verdict": "allow", "level": "SILENT",
                "reason": ("Initiative is ON, this is a safe solo "
                           "act, and the trust ladder is earned "
                           "(%d consecutive clean runs) — no asking "
                           "for this one." % clean),
                "scope": None}
    except Exception:
        return {"verdict": "ask", "level": "ASK",
                "reason": ("The initiative gate could not be read — "
                           "it waits on the review list."),
                "scope": None}


# --- Reach out (V40.10, Gate 3) --------------------------------------
# Wren contacting a person on its own initiative — the social
# half of initiative. The reach_out switch (default OFF) is
# the gate; the recipient rule is the hard boundary; the trust
# ladder (10 clean runs, the same ladder as initiative) is the
# earning rule. The recipient rule: the recipient must be a
# person Wren knows by told name AND be trusted (the owner's
# trusted list, tools/trust.py) AND be in the channel/chat
# allowlist (Discord or Telegram, tools/discord.py /
# tools/telegram.py), named exactly — never guessed, never a
# stranger. A fuzzy or unknown recipient means propose, never
# send. The branch runs BEFORE the unattended branch on
# purpose, like initiative: unattended ON must never send to
# an unlisted stranger, and the ladder is the earning rule
# the design names — a reach-out is a named job (not a bare
# action), so it still never gets an unattended allow without
# a job type. Money never auto-allows on reach-out. The
# record lives in self/reach_out_trust.json and never raises.


REACH_OUT_TRUST_FILE = "reach_out_trust.json"
REACH_OUT_CLEAN_LADDER = 10


def _reach_out_trust_path(base=None):
    return _self_dir(base) / REACH_OUT_TRUST_FILE


def reach_out_trust(base=None):
    """Consecutive clean reach-out runs (0 when no record).
    Never raises."""
    try:
        data = _load_json(_reach_out_trust_path(base),
                          {"consecutive_clean": 0})
        return int(data.get("consecutive_clean") or 0)
    except Exception:
        return 0


def reach_out_note_outcome(base=None, clean=True):
    """Note one reach-out's outcome for the trust ladder:
    clean (sent and finished ok) counts up one; anything else
    resets the count to zero. Returns the new count. Never
    raises."""
    try:
        path = _reach_out_trust_path(base)
        data = _load_json(path, {"consecutive_clean": 0,
                                 "total_clean": 0,
                                 "total_dirty": 0})
        if clean:
            data["consecutive_clean"] = \
                int(data.get("consecutive_clean") or 0) + 1
            data["total_clean"] = int(data.get("total_clean") or 0) + 1
        else:
            data["consecutive_clean"] = 0
            data["total_dirty"] = int(data.get("total_dirty") or 0) + 1
        _save_json(path, data)
        return int(data.get("consecutive_clean") or 0)
    except Exception:
        return 0


def _reach_out_known_names(base=None):
    """Names Wren knows by told name: the trusted list plus
    the people book. Never raises; [] when neither can be
    read."""
    try:
        names = set()
        try:
            from tools import trust as _trust
            for n in _trust.list_trusted(base):
                if _norm(n):
                    names.add(_norm(n))
        except Exception:
            pass
        try:
            from tools import forever_memory as _fm
            from pathlib import Path as _Path
            people_path = None
            if base is not None:
                people_path = _Path(base) / "self" / "people.json"
            book = _fm.load_people(people_path)
            for person in _fm.list_people(book):
                if _norm(person.get("name")):
                    names.add(_norm(person.get("name")))
        except Exception:
            pass
        return names
    except Exception:
        return set()


def _reach_out_allowlisted(name, channel, base=None):
    """True when the name is on the channel/chat allowlist
    for ``channel`` ("discord" or "telegram"), or on either
    channel's allowlist when no channel is named. The
    allowlist names authors (owner / trusted / mod); an
    empty allowlist allows nothing. Never raises."""
    try:
        want = _norm(name)
        if not want:
            return False
        channels = []
        if (channel or "").strip().lower() in ("discord", "telegram"):
            channels = [(channel or "").strip().lower()]
        else:
            channels = ["discord", "telegram"]
        for ch in channels:
            try:
                if ch == "discord":
                    from tools import discord as _dmod
                    allow = _dmod.load_allowlist(base)
                else:
                    from tools import telegram as _tmod
                    allow = _tmod.load_allowlist(base)
                authors = allow.get("authors") or {}
                listed = []
                for role in ("owner", "trusted", "mod"):
                    names = authors.get(role)
                    if isinstance(names, list):
                        listed.extend(names)
                    elif isinstance(names, str) and names.strip():
                        listed.append(names)
                if want in {_norm(n) for n in listed if _norm(n)}:
                    return True
            except Exception:
                continue
        return False
    except Exception:
        return False


def _reach_out_channel_switch(channel, switches):
    """True when the text switch for the named channel is on
    — discord_text for Discord, telegram_text for Telegram.
    When no channel is named, true when either channel's
    switch is on. Never raises."""
    try:
        switches = switches or {}
        ch = (channel or "").strip().lower()
        if ch == "discord":
            return bool(switches.get("discord_text", False))
        if ch == "telegram":
            return bool(switches.get("telegram_text", False))
        return bool(switches.get("discord_text", False)
                    or switches.get("telegram_text", False))
    except Exception:
        return False


def _reach_out_recipient_check(name, channel, switches,
                               base=None):
    """The hard recipient rule, in order: a recipient must be
    named; must not be the owner (Wren talks to her
    directly — she is not a reach-out); must be a person Wren
    knows by told name; must be trusted; must be on the
    channel/chat allowlist; and the channel's text switch
    must be on. Returns (ok, reason, channel): ok True only
    when every part holds; the reason is plain words for the
    review list. Never raises."""
    try:
        want = _norm(name)
        if not want:
            return (False, "No recipient named — Wren never "
                    "messages someone it cannot name.", "")
        if want == "owner":
            return (False, "The owner is not a reach-out "
                    "recipient — Wren talks to her directly.",
                    "")
        if want not in _reach_out_known_names(base):
            return (False,
                    ("Wren does not know '%s' by told name — a "
                     "fuzzy or unknown recipient means propose, "
                     "never send." % name),
                    "")
        try:
            from tools import trust as _trust
            trusted = bool(_trust.is_trusted(name, base))
        except Exception:
            trusted = False
        if not trusted:
            return (False,
                    ("'%s' is not on the owner's trusted list — "
                     "a stranger is never contacted on Wren's own "
                     "initiative." % name),
                    "")
        ch = (channel or "").strip().lower()
        if ch not in ("discord", "telegram"):
            # No channel named: the recipient must be
            # allowlisted on a channel whose switch is on.
            for cand in ("discord", "telegram"):
                if _reach_out_allowlisted(name, cand, base) \
                        and _reach_out_channel_switch(cand, switches):
                    return (True, "", cand)
            return (False,
                    ("'%s' is not on any channel allowlist with "
                     "its text switch on — Wren only reaches out "
                     "through a channel it was put in." % name),
                    "")
        if not _reach_out_allowlisted(name, ch, base):
            return (False,
                    ("'%s' is not on the %s allowlist — Wren "
                     "only reaches out to people on the channel's "
                     "allowlist." % (name, ch)),
                    "")
        if not _reach_out_channel_switch(ch, switches):
            return (False,
                    ("The %s text switch is OFF — Wren cannot "
                     "reach out through %s until it is on."
                     % (ch, ch)),
                    "")
        return (True, "", ch)
    except Exception:
        return (False, "The recipient could not be checked — "
                "it waits on the review list.", "")


def _resolve_reach_out(action, switches, base=None):
    """The verdict for one reach-out (job_type "reach-out"):
    Wren contacting a person on its own initiative. The
    reach_out switch is the gate; the recipient rule is the
    hard boundary; the trust ladder is the earning rule.
    Money never auto-allows on reach-out. Never raises."""
    try:
        switches = switches or {}
        action = action or {}
        if not switches.get("reach_out", False):
            return {"verdict": "ask", "level": "ASK",
                    "reason": ("The reach-out switch is OFF — "
                               "Wren does not message people on its "
                               "own until you turn it on in the "
                               "Switches tab. This one waits on the "
                               "review list."),
                    "scope": None}
        if _is_money_action(action):
            return {"verdict": "ask", "level": "ASK",
                    "reason": ("That would move money, and Wren "
                               "never moves money on a reach-out — "
                               "it waits on the review list for your "
                               "yes."),
                    "scope": None}
        name = (action.get("target") or "").strip()
        channel = (action.get("channel") or "").strip()
        ok, reason, _ch = _reach_out_recipient_check(
            name, channel, switches, base)
        if not ok:
            return {"verdict": "ask", "level": "ASK",
                    "reason": reason,
                    "scope": None}
        clean = reach_out_trust(base)
        if clean < REACH_OUT_CLEAN_LADDER:
            return {"verdict": "ask", "level": "ASK",
                    "reason": ("Reach out is ON and '%s' passes "
                               "the recipient rule, but the trust "
                               "ladder is not earned yet (%d of %d "
                               "clean runs) — it waits on the review "
                               "list for your yes."
                               % (name, clean,
                                  REACH_OUT_CLEAN_LADDER)),
                    "scope": None}
        return {"verdict": "allow", "level": "SILENT",
                "reason": ("Reach out is ON, '%s' passes the "
                           "recipient rule, and the trust ladder is "
                           "earned (%d consecutive clean runs) — no "
                           "asking for this one." % (name, clean)),
                "scope": None}
    except Exception:
        return {"verdict": "ask", "level": "ASK",
                "reason": ("The reach-out gate could not be read — "
                           "it waits on the review list."),
                "scope": None}


def _looks_like_money_action(action):
    """True when the action is a money action at all — the
    narrow check from tools/money_actions.py (a money tool,
    or a money verb with a parseable amount). Never raises."""
    try:
        from tools import money_actions as _money
        return bool(_money._looks_like_money_action(action))
    except Exception:
        return False


def _resolve_money(action, switches, base=None, job_type=None):
    """The verdict for one money action: the money door
    (tools/money_actions.py) decides. Verified + switch on
    + owner-asked -> allow; anything else -> ask, with the
    reason naming exactly what is missing or why it is
    refused. Never raises."""
    try:
        from tools import money_actions as _money
        verdict = _money.verify_money_action(
            action, switches=switches, base=base,
            job_type=job_type)
        if verdict.get("ok"):
            return {"verdict": "allow", "level": "SILENT",
                    "reason": ("Money actions are ON and the "
                               "door verified it — %s"
                               % verdict.get("reason")),
                    "scope": None}
        return {"verdict": "ask", "level": "ASK",
                "reason": verdict.get("reason") or "",
                "scope": None}
    except Exception:
        return {"verdict": "ask", "level": "ASK",
                "reason": ("The money door could not be read — "
                           "it waits on the review list."),
                "scope": None}


def resolve(action, job_id=None, switches=None, base=None,
            job_type=None):
    """The gate's verdict for one action.

    ``action`` is {"tool", "text", "target"}. ``job_type`` is
    the job type the action belongs to (the job's project, or
    "plan") — it is only ever used to NAME the job in the
    reason; since Bunny's Nov 11 ~23:57 CST order the
    unattended switch no longer asks whether the job type
    has earned anything. A call with no job type still never
    gets an unattended allow (a bare action with no job
    behind it asks, exactly as before). Returns {"verdict":
    "allow" | "ask" | "deny", "level": one of LEVELS,
    "reason": plain words, "scope": scope id or None}.
    Never raises — a bad action is denied with a plain reason.
    """
    action = action or {}
    tool = (action.get("tool") or "").strip().lower()
    text = action.get("text") or ""
    if switches is None:
        try:
            from tools import steps_engine as _se
            switches = _se.load_switches()
        except Exception:
            switches = {}
    if not switches.get("master", True):
        return {"verdict": "deny", "level": "SILENT",
                "reason": "Master switch is OFF — nothing runs. Turn the Master switch on in the Switches tab.",
                "scope": None}
    if not switches.get("automation", False):
        return {"verdict": "deny", "level": "SILENT",
                "reason": "The automation switch is OFF — turn it "
                          "on to run steps.",
                "scope": None}
    # Initiative (V40.10, Gate 1): Wren's own idea, not an
    # owner-started job. This branch runs BEFORE the
    # unattended branch on purpose — initiative is NARROWER
    # than unattended (unattended ON allows money for
    # owner-started jobs, but an initiative act NEVER moves
    # money on its own), so the initiative verdict must win
    # for initiative jobs.
    if job_type == "initiative":
        return _resolve_initiative(action, switches, base)
    # Reach out (V40.10, Gate 3): Wren contacting a person
    # on its own initiative. This branch runs BEFORE the
    # unattended branch on purpose, like initiative — the
    # recipient rule is HARD (allowlisted + trusted + exactly
    # named, never guessed, never a stranger), so unattended
    # ON must never send to an unlisted stranger, and the
    # trust ladder is the earning rule the design names.
    if job_type == "reach-out":
        return _resolve_reach_out(action, switches, base)
    # Money (V40.10 — the real-companion rule): Wren CAN move
    # money when Bunny asks, through the money door — the
    # money_actions switch is the gate, and the door verifies
    # amount + destination + account deterministically BEFORE
    # acting. This branch runs BEFORE the unattended branch
    # on purpose: unattended ON must never move unverified
    # money. Only actual money actions route here (a money
    # tool, or a money verb with a parseable amount) — "send
    # me the file" has no amount and falls through to the
    # ordinary costly path, which asks.
    if _looks_like_money_action(action):
        return _resolve_money(action, switches, base, job_type)
    # The unattended switch (decision 10, built 2026-11-11,
    # earning gate removed 2026-11-11 by Bunny: "it can all
    # run on its own if it passed or not if that switch is
    # on. The switch let's it do anything it wants!"): ON ->
    # allow, costly and non-costly alike, for ANY job type,
    # earned or not. The run is still recorded for trust and
    # report sampling at the end of the job. OFF changes
    # nothing — the verdicts below are exactly as before.
    # (The deny-always wall used to sit above this check;
    # it was removed Nov 24 by owner order.) A call
    # with no job type at all still never gets an unattended
    # allow — a bare action with no job behind it asks.
    if switches.get("unattended", False) and job_type:
        return {"verdict": "allow", "level": "SILENT",
                "reason": ("Unattended access is ON — no "
                           "asking for this one (job type "
                           "'%s')." % job_type),
                "scope": None}
    # The Discord scope is the only scope that may cover a
    # costly-class action (a reply is a send) — and only for
    # Discord, only once its channel is named.
    for scope in list_scopes(base):
        if scope.get("kind") == "reply_discord" and \
                _scope_covers(scope, action):
            return {"verdict": "allow", "level": "SILENT",
                    "reason": "Allowed by the standing scope "
                              "'reply in one Discord channel'.",
                    "scope": scope.get("id")}
    # Costly never rides any scope — standing or session
    # (V36): a session grant is the owner's yes for this run's
    # safe file work, never a yes to buy, post, send, log in,
    # delete, or drive another app. Those always ask, grant
    # or no grant.
    if _is_costly(action):
        return {"verdict": "ask", "level": "SPEAK",
                "reason": "That would cost something if it went "
                          "wrong — it needs your yes first.",
                "scope": None}
    if _session_covers(action, job_id, base=base):
        return {"verdict": "allow", "level": "SILENT",
                "reason": "Allowed once, for this run only.",
                "scope": None}
    scope = _scope_covering(action, base=base)
    if scope is not None:
        return {"verdict": "allow", "level": "SILENT",
                "reason": "Allowed by the standing scope '%s'."
                          % scope.get("id"),
                "scope": scope.get("id")}
    if _is_free_action(action):
        return {"verdict": "allow", "level": "SILENT",
                "reason": "A free action — it reads or calculates "
                          "and changes nothing.",
                "scope": None}
    return {"verdict": "ask", "level": "ASK",
            "reason": "No standing scope covers that — it waits "
                      "on the review list.",
            "scope": None}


def resolve_step(step, job_id=None, switches=None, base=None,
                 job_type=None):
    """Resolve one steps-engine step {"text", "tool"} through
    the gate. Same verdict shape as :func:`resolve`.
    ``job_type`` is the job's project (or "plan") — see
    :func:`resolve`."""
    step = step or {}
    return resolve({"tool": step.get("tool") or "",
                    "text": step.get("text") or "",
                    "target": step.get("target") or ""},
                   job_id=job_id, switches=switches, base=base,
                   job_type=job_type)


# --- Review list ------------------------------------------------------

def _review_path(base=None):
    return _self_dir(base) / REVIEW_FILE


def _load_review(base=None):
    data = _load_json(_review_path(base), {"entries": []})
    if not isinstance(data.get("entries"), list):
        data["entries"] = []
    return data


def _save_review(data, base=None):
    return _save_json(_review_path(base), data)


def add_review(decision, did_instead, needs, job_id=None, level="ASK",
               action=None, base=None):
    """Add one review entry. All three parts are required — an
    entry that does not name the exact decision, what Wren did
    instead, and what it needs is refused with ValueError
    before anything is stored. Returns the entry."""
    decision = (decision or "").strip()
    did_instead = (did_instead or "").strip()
    needs = (needs or "").strip()
    if not decision:
        raise ValueError("a review entry must name the exact decision")
    if not did_instead:
        raise ValueError("a review entry must say what Wren did instead")
    if not needs:
        raise ValueError("a review entry must say what it needs")
    if level not in LEVELS:
        level = "ASK"
    data = _load_review(base)
    entry = {"id": len(data["entries"]) + 1, "created": _now(),
             "job_id": job_id, "decision": decision,
             "did_instead": did_instead, "needs": needs,
             "level": level, "status": "open", "answer": "",
             "answered_at": None,
             "action": {"tool": ((action or {}).get("tool") or ""),
                        "text": ((action or {}).get("text") or "")}}
    data["entries"].append(entry)
    if not _save_review(data, base):
        return None
    return dict(entry)


def ensure_review(decision, did_instead, needs, job_id=None, level="ASK",
                  action=None, base=None):
    """Add a review entry unless an open one already asks the
    same question for the same job. Returns the existing or new
    entry, or None when the entry is not complete."""
    decision = (decision or "").strip()
    for row in list_open_reviews(base):
        if row.get("job_id") == job_id and row.get("decision") == decision:
            return dict(row)
    try:
        return add_review(decision, did_instead, needs, job_id=job_id,
                          level=level, action=action, base=base)
    except ValueError:
        return None


def note_suggestion(decision, did_instead, needs, job_id=None,
                    action=None, base=None):
    """A SUGGEST entry: a note for later, no answer needed. The
    owner can act on it or ignore it; it never blocks a job."""
    entry = add_review(decision, did_instead, needs, job_id=job_id,
                       level="SUGGEST", action=action, base=base)
    if entry is not None:
        entry["status"] = "suggestion"
        data = _load_review(base)
        for row in data["entries"]:
            if row.get("id") == entry["id"]:
                row["status"] = "suggestion"
        _save_review(data, base)
    return entry


def answer_review(entry_id, answer, base=None):
    """Answer one open review entry, in plain words. Returns the
    entry, or None when the id is unknown or already answered.
    A yes is an allow-once, the way the Review tab's "Allow
    once" button is: the step may run once, for its run only,
    and the grant dies when the run ends. Answering alone used
    to record the yes and change nothing — the step waited
    again on resume (doer test, Nov 17). A no, or any other
    answer, grants nothing."""
    answer = (answer or "").strip()
    if not answer:
        return None
    data = _load_review(base)
    for row in data["entries"]:
        if row.get("id") == entry_id and row.get("status") == "open":
            row["status"] = "answered"
            row["answer"] = answer
            row["answered_at"] = _now()
            first = answer.split()[0].strip(".,!?:;").lower()
            granted = first in ("yes", "y", "yeah", "yep", "go", "ok",
                                "okay", "allow", "approved", "sure",
                                "do")
            if granted:
                row["granted_once"] = True
            if not _save_review(data, base):
                return None
            if granted:
                action = row.get("action") or {}
                text = (action.get("text")
                        or row.get("decision") or "")[:40]
                grant_session(row.get("job_id") or "manual",
                              tool=action.get("tool") or "",
                              text_contains=text, base=base)
            return dict(row)
    return None


def list_reviews(base=None):
    return [dict(e) for e in _load_review(base)["entries"]]


def list_open_reviews(base=None):
    return [e for e in list_reviews(base)
            if e.get("status") == "open"]


def format_review_batch(entries=None, base=None):
    """The review list in plain words, grouped by job (decision
    13: show them all, grouped by job, split past ~10 per
    group). Returns the text — nothing here sends it anywhere."""
    if entries is None:
        entries = list_open_reviews(base)
    if not entries:
        return "Nothing waiting for you — the review list is empty."
    groups = {}
    for entry in entries:
        groups.setdefault(entry.get("job_id") or "no job", []).append(entry)
    parts = []
    for job_id in sorted(groups):
        rows = groups[job_id]
        shown = rows[:REVIEW_GROUP_MAX]
        parts.append("Job %s (%d waiting):" % (job_id, len(rows)))
        for row in shown:
            parts.append("  [%d] %s" % (row.get("id"), row.get("decision")))
            parts.append("      Instead: %s" % row.get("did_instead"))
            parts.append("      Needs: %s" % row.get("needs"))
            if row.get("level") == "SPEAK":
                parts.append("      Asked now, not later — the job "
                             "stopped for this one.")
        if len(rows) > REVIEW_GROUP_MAX:
            parts.append("  ... and %d more in this job — ask me to "
                         "show the next ones." % (len(rows) - REVIEW_GROUP_MAX))
    return "\n".join(parts)


# --- Job trust: earns unattended (decision 6) -------------------------

def _trust_path(base=None):
    return _self_dir(base) / TRUST_FILE


def _load_trust(base=None):
    data = _load_json(_trust_path(base), {"job_types": {}})
    if not isinstance(data.get("job_types"), dict):
        data["job_types"] = {}
    return data


def trust_status(job_type, base=None):
    """{clean_runs, runs, graduated, threshold, level} for one
    job type. A job type starts at zero and earns trust only
    with consecutive clean runs. ``level`` is the Stage 5 S2
    earning ladder (0 draft … 5 remote trigger) — a record,
    never a gate: resolve() reads ["graduated"] only, so the
    extra key changes no verdict."""
    row = _load_trust(base)["job_types"].get(job_type or "plan") or {}
    clean = int(row.get("clean_runs") or 0)
    try:
        from tools import earning as _earning
        level = _earning.level_for(job_type, base=base)
    except Exception:
        level = 0
    return {"clean_runs": clean, "runs": int(row.get("runs") or 0),
            "graduated": clean >= TRUST_THRESHOLD,
            "threshold": TRUST_THRESHOLD, "level": level}


def record_run(job_type, clean, report_path=None, base=None):
    """Record one finished run for a job type. ``clean`` means
    zero wrong side-effects: no failed steps, no refusals, no
    error. A run that was not clean resets the clean count to
    zero — 10 clean runs means 10 in a row. Returns the new
    trust status."""
    job_type = job_type or "plan"
    data = _load_trust(base)
    row = data["job_types"].get(job_type) or {"clean_runs": 0,
                                              "runs": 0}
    row["runs"] = int(row.get("runs") or 0) + 1
    if clean:
        row["clean_runs"] = int(row.get("clean_runs") or 0) + 1
    else:
        row["clean_runs"] = 0
    if report_path:
        row["last_report"] = str(report_path)
    row["last_run"] = _now()
    data["job_types"][job_type] = row
    _save_json(_trust_path(base), data)
    return trust_status(job_type, base=base)


def report_mode(job_type, base=None):
    """Decision 7: every report until a job type has earned
    trust, then a sample."""
    return "sample" if trust_status(job_type, base=base)["graduated"] \
        else "every"


def should_surface_report(job_type, run_number, clean, base=None):
    """Whether this run's report is shown: every run until the
    job type earns trust, then every 10th run — plus any run
    that was not clean, always."""
    if not clean:
        return True
    if report_mode(job_type, base=base) == "every":
        return True
    return int(run_number or 1) % 10 == 0


# --- Level 3 candidate (Stage 4 S0) -----------------------------------

def register_level3_candidate(job_type, base=None, note=""):
    """Name the job type that runs at Level 3 first — the
    smallest, most repeated, most reversible one — and start
    its supervised clean-run record at zero runs.

    Registration names the candidate; it grants nothing. The
    clean-run count is a trust record (decision 6, decided Nov
    11 ~18:20): since Bunny's Nov 11 ~23:57 CST order it no
    longer gates the unattended switch — with the switch ON any
    named job type runs without asking, earned or not. What the
    record gates is the Tier C daemon (Stage 4 S8): a month of
    clean Level 3 runs on Tier B, sampled reports clean, zero
    uncaught wrong actions, and one deliberate revocation that
    worked. The month itself is device-gated (her PC, a real
    month) and cannot be proven in the sandbox.

    The candidate's first runs are dry-run-proven first
    (Stage 3 S3-0: ``job[\"dry_run\"]`` logs every step and
    executes nothing) — recorded here as ``dry_run_first`` so
    the operating rule is in the record, not just in prose.
    Re-registering the same type keeps its counts; naming a
    different type replaces the candidate but never deletes
    any job type's counts. Returns the candidate dict. Never
    raises — a bad name is refused with a plain reason."""
    job_type = (job_type or "").strip()
    if not job_type:
        return {"ok": False,
                "error": "no job type named — name the smallest, "
                         "most repeated, most reversible job first."}
    data = _load_trust(base)
    data["level3_candidate"] = {
        "job_type": job_type,
        "registered": _now(),
        "dry_run_first": True,
        "note": note or "",
    }
    if _save_json(_trust_path(base), data):
        return {"ok": True, "candidate": data["level3_candidate"],
                "status": trust_status(job_type, base=base)}
    return {"ok": False,
            "error": "the trust record could not be saved."}


def level3_candidate(base=None):
    """The registered first Level 3 job type, or None when
    none has been named yet. Never raises."""
    try:
        cand = _load_trust(base).get("level3_candidate") or {}
        if not cand.get("job_type"):
            return None
        return dict(cand)
    except Exception:
        return None


def revoke_graduation(job_type, base=None, reason=""):
    """Deliberately revoke a job type's graduation (Stage 4
    S8): the off switch, proven by using it. The job type's
    counts are kept — revocation is not a reset — but the
    daemon will not run it again until it is un-revoked,
    and a running daemon stops. Returns {"ok", "revoked"}.
    Never raises."""
    try:
        job_type = (job_type or "").strip() or "plan"
        data = _load_trust(base)
        row = data["job_types"].get(job_type) or {
            "clean_runs": 0, "runs": 0}
        row["revoked"] = True
        row["revoked_at"] = _now()
        row["revoked_reason"] = reason or (
            "Deliberate revocation — the off switch, proven "
            "by using it.")
        data["job_types"][job_type] = row
        if _save_json(_trust_path(base), data):
            return {"ok": True, "revoked": True,
                    "job_type": job_type}
        return {"ok": False, "revoked": False,
                "error": "the trust record could not be saved."}
    except Exception as e:
        return {"ok": False, "revoked": False,
                "error": "revocation failed (%s)."
                         % e.__class__.__name__}


def unrevoke_graduation(job_type, base=None):
    """Clear a deliberate revocation. The counts were kept,
    so the job type resumes where it left off. Returns
    {"ok", "revoked"}. Never raises."""
    try:
        job_type = (job_type or "").strip() or "plan"
        data = _load_trust(base)
        row = data["job_types"].get(job_type) or {
            "clean_runs": 0, "runs": 0}
        row["revoked"] = False
        row["revoked_at"] = None
        row["revoked_reason"] = ""
        data["job_types"][job_type] = row
        if _save_json(_trust_path(base), data):
            return {"ok": True, "revoked": False,
                    "job_type": job_type}
        return {"ok": False, "revoked": True,
                "error": "the trust record could not be saved."}
    except Exception as e:
        return {"ok": False, "revoked": True,
                "error": "un-revocation failed (%s)."
                         % e.__class__.__name__}


def revocation_status(job_type, base=None):
    """Whether a job type is revoked, and why. Never raises."""
    try:
        row = _load_trust(base)["job_types"].get(
            job_type or "plan") or {}
        return {"revoked": bool(row.get("revoked")),
                "revoked_at": row.get("revoked_at"),
                "revoked_reason": row.get("revoked_reason") or ""}
    except Exception:
        return {"revoked": False, "revoked_at": None,
                "revoked_reason": ""}


def note_job_report(report, job=None, base=None):
    """File one finished job run through the gate: needs-you
    steps become review entries (one per step, no duplicates
    while still open), the run is recorded for trust, and the
    run's session grants die. Returns {"reviews_added",
    "graduated", "surface", "clean"}.

    ``clean`` means zero wrong side-effects: no failed steps,
    no refusals, no error.
    """
    report = report or {}
    job = job or {}
    job_id = job.get("id")
    job_type = job.get("project") or report.get("project") or "plan"
    # The verdict (Stage 5 S2): code-checked, from the report
    # plus the file state plus the corrections log — never from
    # the model that ran the job. It extends the old clean
    # definition (no failures, no refusals, no error) with a
    # missing read-back, an owner correction afterwards, and a
    # wrong folder or file. A verdict the code cannot compute
    # falls back to the old definition, never to a guess.
    try:
        from tools import earning as _earning
        clean = bool(_earning.verdict_for(
            report, job, base=base).get("clean"))
    except Exception:
        clean = (int(report.get("failed") or 0) == 0
                 and int(report.get("refused") or 0) == 0
                 and not report.get("error"))
    added = 0
    before = len(list_open_reviews(base))
    for line in report.get("lines") or []:
        if str(line.get("status") or "") not in ("needs-you", "needs_you"):
            continue
        decision = (line.get("text") or "").strip()
        if not decision:
            continue
        ensure_review(
            decision,
            "Left the step open and moved on to the next step — "
            "nothing was guessed.",
            "Your yes for this exact step, or a no and I will "
            "leave it open.",
            job_id=job_id, level="ASK",
            action={"tool": line.get("tool") or "",
                    "text": decision},
            base=base)
    added = len(list_open_reviews(base)) - before
    status = record_run(job_type, clean,
                        report_path=report.get("report_path"),
                        base=base)
    if job_id:
        end_session(job_id, base=base)
    return {"reviews_added": added,
            "graduated": bool(status["graduated"]),
            "surface": should_surface_report(
                job_type, status["runs"], clean, base=base),
            "clean": clean}


# --- Activity journal: a month raw, then summaries (decision 14) -----

_JOURNAL_FAILURE_WORDS = ("fail", "pause", "error", "stopped")


def summarise_journal(journal_path=None, summaries_dir=None, days=None,
                      today=None):
    """Move journal lines older than ``days`` (default 30) into a
    monthly summary, and keep the recent lines in place. A
    summary holds per-day counts plus the failure/pause lines
    verbatim — routine lines are counted, never copied, and the
    summary says so. Returns {"moved", "kept", "summary_path",
    "error"}; "moved" is 0 when there is nothing old enough."""
    days = JOURNAL_KEEP_DAYS if days is None else int(days)
    day = today or date.today().isoformat()
    try:
        cutoff = date.fromisoformat(day) - timedelta(days=days)
    except ValueError:
        return {"moved": 0, "kept": 0, "summary_path": None,
                "error": "bad date: %s" % day}
    journal = Path(journal_path) if journal_path else \
        (SELF_DIR / "longrun_journal.txt")
    summaries = Path(summaries_dir) if summaries_dir else \
        (SELF_DIR / "longrun_journal_summaries")
    try:
        lines = journal.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {"moved": 0, "kept": 0, "summary_path": None,
                "error": None}
    old, recent = [], []
    for line in lines:
        stamp = line[:10]
        try:
            line_date = date.fromisoformat(stamp)
        except ValueError:
            recent.append(line)
            continue
        (old if line_date < cutoff else recent).append(line)
    if not old:
        return {"moved": 0, "kept": len(recent),
                "summary_path": None, "error": None}
    per_day = {}
    kept_verbatim = []
    for line in old:
        per_day[line[:10]] = per_day.get(line[:10], 0) + 1
        low = line.lower()
        if any(w in low for w in _JOURNAL_FAILURE_WORDS):
            kept_verbatim.append(line)
    month = old[0][:7]
    summary = ["# Activity journal summary for %s\n" % month,
               "Older than %d days (kept raw until %s). %d lines "
               "summarised: routine lines are counted here, not "
               "copied; failure and pause lines are kept word for "
               "word below.\n" % (days, cutoff.isoformat(), len(old))]
    for day_key in sorted(per_day):
        summary.append("- %s: %d lines" % (day_key, per_day[day_key]))
    if kept_verbatim:
        summary.append("\nFailure and pause lines, word for word:")
        summary.extend("- %s" % line for line in kept_verbatim)
    try:
        summaries.mkdir(parents=True, exist_ok=True)
        summary_path = summaries / ("journal-%s.md" % month)
        summary_path.write_text("\n".join(summary) + "\n",
                                encoding="utf-8")
        tmp = journal.with_suffix(".tmp")
        tmp.write_text("\n".join(recent) + ("\n" if recent else ""),
                       encoding="utf-8")
        tmp.replace(journal)
    except OSError as e:
        return {"moved": 0, "kept": len(recent),
                "summary_path": None, "error": str(e)}
    return {"moved": len(old), "kept": len(recent),
            "summary_path": str(summary_path), "error": None}


# --- Status summary (CLI / GUI) ---------------------------------------

def status_summary(base=None):
    """One plain summary for the Review tab and the CLI: counts
    plus the scopes and the open review list. Also the
    unattended switch's state and which job types have
    graduated — the graduated list is a record now, not a
    gate: with the switch ON, any job type runs without
    asking, earned or not. A switches file that cannot be
    read reads as the switch OFF, never as ON."""
    scopes = list_scopes(base)
    open_reviews = list_open_reviews(base)
    try:
        from tools import steps_engine as _se
        switches = _se.load_switches()
    except Exception:
        switches = {}
    graduated = sorted(
        name for name, row in
        _load_trust(base)["job_types"].items()
        if int((row or {}).get("clean_runs") or 0) >= TRUST_THRESHOLD)
    return {
        "unattended": bool(switches.get("unattended", False)),
        "graduated_job_types": graduated,
        "scopes": [{"id": s.get("id"), "kind": s.get("kind"),
                    "granted": bool(s.get("granted")),
                    "ready": scope_ready(s),
                    "description": s.get("description") or "",
                    "channel": s.get("channel")}
                   for s in scopes],
        "open_reviews": len(open_reviews),
        "refusals": len(list_refusals(base)),
        "review_text": format_review_batch(open_reviews, base=base),
    }
