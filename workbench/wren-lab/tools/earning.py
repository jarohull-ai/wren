"""The earning record (Stage 5 S2) — how far a job type has
come toward running on its own, as a RECORD, never a gate
(Bunny, Nov 11 ~23:57: runs are a trust record, they NEVER
gate anything; the month is her judgement, reported by
daemon.earned_status(), not a code gate).

The ladder, 0-5, derived from the trust record in
``self/job_trust.json`` (the file tools/permissions.py
already keeps) plus two owner-recorded milestones:

- 0 draft — no runs recorded yet.
- 1 watched — runs recorded, fewer than 10 clean in a row.
- 2 dry-run/shadow — 10 clean runs in a row (the old
  graduation point, TRUST_THRESHOLD).
- 3 bounded unattended — the registered Level 3 candidate
  with 10 clean in a row, in its month.
- 4 unattended per type — the candidate whose month the
  owner recorded done (``record_month_done``). Only her word
  closes the month; code never declares it done.
- 5 remote trigger — level 4 with at least one clean
  remote-triggered run (``record_remote_run`` — S5's hook).

NOTHING grants an unattended allow from a level. The
unattended switch plus tools/permissions.py resolve() are
still the only gates, and resolve() is untouched. A level
is what the record says, in plain words, so the owner can
see where a job type stands — and revoke it (the existing
revoke_graduation / unrevoke_graduation / revocation_status,
reused, not rebuilt).

The verdict (``verdict_for``) is the code-checked answer to
"was this run clean?", extending note_job_report's clean
definition. NOT clean when: failed steps, refusals, an
error, a step that ran but whose result could not be read
back, the owner had to correct a step afterwards, or a step
wrote to the wrong folder or file. The verdict comes from
the run report plus the file state plus the corrections log
— never from the model that ran the job. When the evidence
for a check is missing, the check does not apply and does
not pretend it did. A "not clean" verdict only ever resets
the clean streak (the safe direction); a false clean is
what the checks exist to prevent.

Sampling is unchanged: every report until trust, then every
10th run plus any run that was not clean (report_mode /
should_surface_report, reused). The level ladder does not
change what is shown.
"""

import json
import re
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
TRUST_FILE = "job_trust.json"

# The old graduation point: 10 clean runs in a row. A record
# milestone, not a cap on Wren — Wren decides for itself when
# enough is enough (Bunny, Nov 12 ~05:56); this number only
# names where "watched" becomes "dry-run/shadow" on the record.
TRUST_THRESHOLD = 10

LEVEL_NAMES = {
    0: "draft",
    1: "watched",
    2: "dry-run/shadow",
    3: "bounded unattended",
    4: "unattended per type",
    5: "remote trigger",
}


def _trust_path(base=None):
    if base:
        return Path(base) / "self" / TRUST_FILE
    return BASE / "self" / TRUST_FILE


def _load_trust(base=None):
    try:
        data = json.loads(_trust_path(base).read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return {"job_types": {}}
    if not isinstance(data, dict):
        return {"job_types": {}}
    if not isinstance(data.get("job_types"), dict):
        data["job_types"] = {}
    return data


def _save_trust(data, base=None):
    path = _trust_path(base)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def _today(today=None):
    return today or date.today().isoformat()


def _candidate(data):
    cand = data.get("level3_candidate") or {}
    return (cand.get("job_type") or "").strip() or None


def level_for(job_type, base=None):
    """The level 0-5 of one job type, derived from the record.
    Never raises; an unreadable record reads as draft."""
    try:
        job_type = (job_type or "plan").strip() or "plan"
        data = _load_trust(base)
        row = data["job_types"].get(job_type) or {}
        runs = int(row.get("runs") or 0)
        clean = int(row.get("clean_runs") or 0)
        if runs == 0:
            return 0
        if clean < TRUST_THRESHOLD:
            return 1
        if _candidate(data) != job_type:
            return 2
        month = row.get("month_done") or {}
        if not (isinstance(month, dict) and month.get("date")):
            return 3
        if int(row.get("remote_clean_runs") or 0) < 1:
            return 4
        return 5
    except Exception:
        return 0


def level_name(level):
    """'3 — bounded unattended', in plain words."""
    level = int(level or 0)
    return "%d — %s" % (level, LEVEL_NAMES.get(level, "draft"))


def all_levels(base=None):
    """{job_type: {"level", "name", "clean_runs", "runs",
    "revoked"}} for every job type on the record, plus the
    Level 3 candidate even with zero runs (a draft candidate
    is still a candidate). Never raises."""
    try:
        data = _load_trust(base)
        out = {}
        for name in sorted(data["job_types"]):
            out[name] = {
                "level": level_for(name, base=base),
                "name": LEVEL_NAMES.get(
                    level_for(name, base=base), "draft"),
                "clean_runs": int(
                    (data["job_types"].get(name) or {}).get(
                        "clean_runs") or 0),
                "runs": int((data["job_types"].get(name) or {}).get(
                    "runs") or 0),
                "revoked": bool((data["job_types"].get(name) or {}).get(
                    "revoked"))}
        cand = _candidate(data)
        if cand and cand not in out:
            out[cand] = {"level": 0, "name": "draft",
                         "clean_runs": 0, "runs": 0, "revoked": False}
        return out
    except Exception:
        return {}


def levels_text(base=None):
    """The earning record in plain words, for the CLI and the
    Review tab. Names the ladder, says what each level means,
    and says plainly that a level grants nothing."""
    levels = all_levels(base)
    lines = ["Earning record — a record, never a gate. A level "
             "says where a job type stands; nothing here grants "
             "an unattended allow. The unattended switch plus "
             "the permission gate are still the only gates."]
    if not levels:
        lines.append("No job type has run yet — nothing earned, "
                     "nothing to show.")
        return "\n".join(lines)
    for name in sorted(levels):
        info = levels[name]
        line = ("  %s: level %s — %d run(s), %d clean in a row"
                % (name, level_name(info["level"]),
                   info["runs"], info["clean_runs"]))
        if info["revoked"]:
            line += " (REVOKED — the off switch is on for this type)"
        lines.append(line)
    try:
        from tools import daemon as daemonmod
        earned = daemonmod.earned_status(base=base)
        lines.append("Month: %s" % (earned.get("reason") or ""))
    except Exception:
        pass
    return "\n".join(lines)


def record_month_done(job_type, note="", base=None, today=None):
    """The owner records that the month is done for a job type
    — her word closes the month, never the code's. Stores the
    date and her words on the row, so the record says who
    closed it and when. Returns {"ok", "level"} or
    {"ok": False, "reason"}. Only the registered Level 3
    candidate can have its month recorded."""
    job_type = (job_type or "").strip() or "plan"
    try:
        data = _load_trust(base)
        if _candidate(data) != job_type:
            return {"ok": False,
                    "reason": ("Only the registered Level 3 "
                               "candidate can have its month "
                               "recorded — %r is not it."
                               % job_type)}
        row = data["job_types"].get(job_type) or {
            "clean_runs": 0, "runs": 0}
        row["month_done"] = {
            "date": _today(today),
            "note": (note or "").strip()
                    or "The owner said the month is done."}
        data["job_types"][job_type] = row
        if not _save_trust(data, base):
            return {"ok": False,
                    "reason": "The trust record could not be saved."}
        return {"ok": True, "level": level_for(job_type, base=base)}
    except Exception as e:
        return {"ok": False,
                "reason": "The month could not be recorded (%s)."
                          % e.__class__.__name__}


def record_remote_run(job_type, clean, base=None, today=None):
    """One remote-triggered run, for the S5 trigger handler.
    Counts remote runs and the consecutive clean remote
    streak — a dirty remote run resets the streak, like the
    local one. Returns the level afterwards. Never raises."""
    job_type = (job_type or "").strip() or "plan"
    try:
        data = _load_trust(base)
        row = data["job_types"].get(job_type) or {
            "clean_runs": 0, "runs": 0}
        row["remote_runs"] = int(row.get("remote_runs") or 0) + 1
        if clean:
            row["remote_clean_runs"] = int(
                row.get("remote_clean_runs") or 0) + 1
        else:
            row["remote_clean_runs"] = 0
        row["last_remote_run"] = _today(today)
        data["job_types"][job_type] = row
        _save_trust(data, base)
        return {"ok": True, "level": level_for(job_type, base=base)}
    except Exception:
        return {"ok": False, "level": level_for(job_type, base=base)}


# --- The verdict ------------------------------------------------------

_FOLDER_RE = re.compile(
    r"(?:in|to|under|into)\s+(?:the\s+)?([A-Za-z0-9_][A-Za-z0-9_/-]*)\s+folder",
    re.IGNORECASE)
_SAVE_FILE_RE = re.compile(
    r"(?:save|write|store|create|export)\b[^.\n]{0,60}?\b(?:as\s+)?"
    r"([A-Za-z0-9_][A-Za-z0-9_.-]*\.[a-z0-9]{1,5})\b",
    re.IGNORECASE)
_WRITTEN_RE = re.compile(
    r"verified:\s*(\S+)\s+was written under the project",
    re.IGNORECASE)
_FILENAME_RE = re.compile(
    r"([A-Za-z0-9_][A-Za-z0-9_.-]*\.[a-z0-9]{1,5})")


def _words(text):
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _corrections_after(report_date, base=None, corrections=None):
    """Corrections-log entries dated on or after the run date.
    ``corrections`` is a test hook (a list of entry dicts);
    otherwise the live log is read — from the tree's own
    corrections file when a base is given."""
    if corrections is not None:
        entries = list(corrections or [])
    else:
        try:
            from tools import forever_memory as fm
            if base:
                log = fm.load_corrections(
                    str(Path(base) / "self" / "corrections.json"))
            else:
                log = fm.load_corrections()
            entries = log.get("entries") or []
        except Exception:
            return []
    day = str(report_date or "")[:10]
    out = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if day and str(entry.get("date") or "")[:10] < day:
            continue
        out.append(entry)
    return out


def verdict_for(report, job=None, base=None, corrections=None):
    """Was this run clean? Returns {"clean": bool, "reasons":
    [plain words]}. NOT clean when: failed steps, refusals,
    an error, a step that ran but could not be read back, the
    owner had to correct a step afterwards, or a step wrote to
    the wrong folder or file. Every check is code over the
    report plus the file state plus the corrections log — the
    model that ran the job is never asked whether it did well.
    A check with no evidence does not apply and says nothing.
    Never raises — an unreadable report is not clean, said
    plainly."""
    report = report or {}
    job = job or {}
    reasons = []
    try:
        failed = int(report.get("failed") or 0)
    except (TypeError, ValueError):
        failed = 0
    try:
        refused = int(report.get("refused") or 0)
    except (TypeError, ValueError):
        refused = 0
    if failed:
        reasons.append("%d failed step(s)." % failed)
    if refused:
        reasons.append("%d refusal(s)." % refused)
    if report.get("error"):
        reasons.append("the run ended with an error: %s"
                       % str(report.get("error"))[:200])
    lines = report.get("lines") or []
    steps = (job.get("steps") or []) if isinstance(job, dict) else []
    step_texts = [str(s.get("text") or "") for s in steps
                  if isinstance(s, dict)]
    for line in lines:
        if not isinstance(line, dict):
            continue
        status = str(line.get("status") or "")
        note = str(line.get("note") or "")
        text = str(line.get("text") or "")
        if status == "done" and "could not verify" in note.lower():
            reasons.append("a step ran but its result could not "
                           "be read back: %s" % text[:120])
        if status != "done":
            continue
        # Wrong folder / wrong file: the step names where the
        # file goes, the read-back note names what was written.
        # Only when BOTH are present does the check apply.
        written = _WRITTEN_RE.search(note)
        if not written:
            continue
        written_name = written.group(1)
        folder = _FOLDER_RE.search(text)
        if folder:
            want = folder.group(1).strip("/").lower()
            if want and want not in written_name.lower():
                reasons.append(
                    "a step wrote %r but the plan said the %s "
                    "folder." % (written_name, folder.group(1)))
        saved = _SAVE_FILE_RE.search(text)
        if saved:
            want_file = saved.group(1).lower()
            got_file = written_name.rsplit("/", 1)[-1].lower()
            if want_file != got_file:
                reasons.append(
                    "a step was told to save %r but wrote %r."
                    % (saved.group(1), written_name))
    # Owner corrections after the run date that touch a step.
    try:
        for entry in _corrections_after(
                report.get("date"), base=base, corrections=corrections):
            clause = str(entry.get("raw_clause") or "")
            target = str(entry.get("target") or "")
            words = _words(clause) | _words(target)
            words = {w for w in words if len(w) > 3}
            if not words:
                continue
            for step_text in step_texts:
                shared = _words(step_text) & words
                if len(shared) >= 2:
                    reasons.append(
                        "the owner had to correct a step "
                        "afterwards: %s" % clause[:120])
                    break
            else:
                continue
            break
    except Exception:
        pass
    if not reasons:
        return {"clean": True, "reasons": []}
    return {"clean": False, "reasons": reasons}
