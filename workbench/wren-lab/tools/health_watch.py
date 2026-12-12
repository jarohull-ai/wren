"""Health watch for Wren PC (Stage 3 S3-2).

Scheduled deterministic checks on the think tick, speaking up
ONLY when something is wrong. Silent when everything is fine.
Each finding is one line plus a fix or a question — never a
dump. There is no cap on how many findings Wren may speak
(Bunny, Nov 12 ~05:56 — no caps at all, Wren decides for
itself when enough is enough); repeats are deduped, so the
same finding does not speak twice on the same day. A finding
only exists when something is actually wrong, so "no cap"
never means nagging — it means Wren speaks up about every
real problem it finds, and decides itself what is worth
saying.

Checks (all deterministic, no model, no guessing):
- backup stale: no backup in 7 days (or none at all);
- disk nearly full: less than 5% free, or under 1 GB free;
- model file missing or corrupt (hash check, when the caller
  passes files + expected hashes);
- task stuck or failed 3 times;
- open loop 7 days old;
- deadline 2 days away with no progress.

Every check takes its inputs as arguments, so tests can seed a
fault and the real caller can pass the real state. check_all()
with no arguments reads the real machine (backups dir, disk,
long-run state, desk loops, tracker deadlines) and never
raises — a check that cannot run is skipped, not crashed.

State lives in self/health_watch.json: today's date and the
finding keys already spoken today. Stdlib only.
"""

import hashlib
import json
import shutil
from datetime import date, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
STATE_FILE = BASE / "self" / "health_watch.json"

BACKUP_STALE_DAYS = 7
DISK_FREE_FRACTION = 0.05
DISK_FREE_MIN_BYTES = 1024 * 1024 * 1024
TASK_FAILURES_STUCK = 3
LOOP_OLD_DAYS = 7
DEADLINE_NO_PROGRESS_DAYS = 2


def _parse_date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _days_ago(day, today):
    if day is None:
        return None
    return (today - day).days


def _load_state(path=None):
    path = Path(path) if path else STATE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"date": None, "spoken": []}
    if not isinstance(data, dict):
        return {"date": None, "spoken": []}
    spoken = data.get("spoken")
    return {"date": data.get("date"),
            "spoken": list(spoken) if isinstance(spoken, list) else []}


def _save_state(state, path=None):
    path = Path(path) if path else STATE_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def _sha256_file(path):
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def check_backup_stale(last_backup_date, today=None):
    """No backup in 7 days, or none at all. last_backup_date is
    "YYYY-MM-DD" or None."""
    day = today or date.today()
    last = _parse_date(last_backup_date)
    if last is None:
        return {"key": "backup_missing",
                "line": "No backup found at all — nothing has ever been backed up.",
                "fix": "Run a backup now, so there is something to restore from."}
    age = _days_ago(last, day)
    if age is not None and age >= BACKUP_STALE_DAYS:
        return {"key": "backup_stale",
                "line": "Last backup was %s (%d days ago) — no backup in %d days."
                        % (last.isoformat(), age, BACKUP_STALE_DAYS),
                "fix": "Run a backup now."}
    return None


def check_disk_free(free_bytes=None, total_bytes=None, path=None):
    """Disk nearly full: under 5% free, or under 1 GB free."""
    try:
        if free_bytes is None or total_bytes is None:
            usage = shutil.disk_usage(str(path or BASE))
            free_bytes, total_bytes = usage.free, usage.total
    except OSError:
        return None
    if total_bytes and free_bytes < DISK_FREE_MIN_BYTES:
        return {"key": "disk_full",
                "line": "Disk nearly full — only %d MB free."
                        % (free_bytes // (1024 * 1024)),
                "fix": "Free some space — old backups in backups/ are a safe first place to look."}
    if total_bytes and free_bytes / total_bytes < DISK_FREE_FRACTION:
        return {"key": "disk_full",
                "line": "Disk nearly full — only %.1f%% free."
                        % (100.0 * free_bytes / total_bytes),
                "fix": "Free some space — old backups in backups/ are a safe first place to look."}
    return None


def check_model_files(model_files):
    """Model file missing or corrupt (hash check). model_files is
    a list of {"path": ..., "sha256": expected-or-None}. A file
    with no expected hash is checked for existence only."""
    for entry in model_files or []:
        if not isinstance(entry, dict):
            continue
        path = entry.get("path")
        if not path:
            continue
        p = Path(path)
        if not p.is_file():
            return {"key": "model_missing",
                    "line": "Model file missing: %s." % p.name,
                    "fix": "Re-download or restore that model file before using it."}
        expected = entry.get("sha256")
        if expected:
            actual = _sha256_file(p)
            if actual is None or actual != str(expected).lower():
                return {"key": "model_corrupt",
                        "line": "Model file looks corrupt (hash mismatch): %s." % p.name,
                        "fix": "Re-download or restore that model file — do not use it as it is."}
    return None


def check_task_stuck(failures_in_a_row=0, stuck_tasks=None):
    """A task stuck or failed 3 times."""
    stuck = [str(t) for t in (stuck_tasks or []) if str(t).strip()]
    if stuck:
        return {"key": "task_stuck",
                "line": "Task stuck: %s." % stuck[0],
                "fix": "Shall I look at why it keeps failing, or leave it paused?"}
    try:
        n = int(failures_in_a_row or 0)
    except (TypeError, ValueError):
        n = 0
    if n >= TASK_FAILURES_STUCK:
        return {"key": "task_stuck",
                "line": "%d failures in a row — the long-run queue paused itself." % n,
                "fix": "Shall I look at why it keeps failing, or leave it paused?"}
    return None


def check_open_loops_old(loops, today=None):
    """An open loop 7 days old."""
    day = today or date.today()
    for loop in loops or []:
        if not isinstance(loop, dict):
            continue
        if loop.get("status", "open") != "open":
            continue
        age = _days_ago(_parse_date(loop.get("date")), day)
        if age is not None and age >= LOOP_OLD_DAYS:
            return {"key": "loop_old",
                    "line": "Open loop %d days old: %s promised %s."
                            % (age, loop.get("person", ""),
                               loop.get("promise", "")),
                    "fix": "Shall I draft a follow-up, or is this one closed?"}
    return None


def check_deadline_no_progress(deadlines, today=None):
    """A deadline 2 days away with no progress. Progress is a
    note on the deadline, or a done flag — a deadline with
    neither, due within 2 days, is the finding."""
    day = today or date.today()
    for d in deadlines or []:
        if not isinstance(d, dict) or d.get("done"):
            continue
        when = _parse_date(d.get("date"))
        if when is None:
            continue
        left = (when - day).days
        if 0 <= left <= DEADLINE_NO_PROGRESS_DAYS and not (d.get("note") or "").strip():
            return {"key": "deadline_no_progress",
                    "line": "Deadline in %d day(s) with no progress noted: %s (%s)."
                            % (left, d.get("text", ""), when.isoformat()),
                    "fix": "Want to work on it now, or move the date?"}
    return None


def _real_inputs(base=None, today=None):
    """The real machine's state for check_all() defaults."""
    base = Path(base) if base else BASE
    inputs = {"last_backup_date": None, "failures_in_a_row": 0,
              "loops": [], "deadlines": [], "model_files": []}
    try:
        from tools import work_backup as _wb
        last = _wb.last_backup(base)
        if last:
            inputs["last_backup_date"] = last.get("date")
    except Exception:
        pass
    try:
        from tools import longrun as _lr
        state = _lr._load_state(base / "self" / "longrun.json")
        inputs["failures_in_a_row"] = state.get("failures_in_a_row", 0)
    except Exception:
        pass
    try:
        from tools import desk as _desk
        inputs["loops"] = _desk.list_loops("open", base / "self" / "desk")
    except Exception:
        pass
    try:
        from tools import tracker as _tracker
        inputs["deadlines"] = _tracker.list_all_deadlines(
            base / "projects")
    except Exception:
        pass
    return inputs


def check_all(today=None, state_path=None, last_backup_date=None,
              free_bytes=None, total_bytes=None, model_files=None,
              failures_in_a_row=None, stuck_tasks=None, loops=None,
              deadlines=None, base=None):
    """Run every check and return the findings to speak — every
    fresh finding, deduped against what already spoke today.
    There is no daily cap (Bunny, Nov 12 ~05:56): Wren decides
    for itself when enough is enough. [] on a healthy machine.
    Never raises."""
    day = today or date.today()
    day_s = day.isoformat() if hasattr(day, "isoformat") else str(day)
    try:
        if (last_backup_date is None and failures_in_a_row is None
                and loops is None and deadlines is None
                and free_bytes is None and model_files is None):
            real = _real_inputs(base=base)
            last_backup_date = real["last_backup_date"]
            failures_in_a_row = real["failures_in_a_row"]
            loops = real["loops"]
            deadlines = real["deadlines"]
            model_files = real["model_files"]
    except Exception:
        pass
    checks = []
    try:
        checks.append(check_backup_stale(last_backup_date, day))
    except Exception:
        checks.append(None)
    try:
        checks.append(check_disk_free(free_bytes, total_bytes))
    except Exception:
        checks.append(None)
    try:
        checks.append(check_model_files(model_files))
    except Exception:
        checks.append(None)
    try:
        checks.append(check_task_stuck(failures_in_a_row, stuck_tasks))
    except Exception:
        checks.append(None)
    try:
        checks.append(check_open_loops_old(loops, day))
    except Exception:
        checks.append(None)
    try:
        checks.append(check_deadline_no_progress(deadlines, day))
    except Exception:
        checks.append(None)
    found = [c for c in checks if c]
    state = _load_state(state_path)
    if state.get("date") != day_s:
        state = {"date": day_s, "spoken": []}
    spoken = set(state.get("spoken", []))
    fresh = [c for c in found if c["key"] not in spoken]
    # No cap: every fresh finding speaks. The dedup above is the
    # only limit — the same finding never speaks twice a day.
    if fresh:
        state["spoken"] = sorted(spoken | {c["key"] for c in fresh})
        _save_state(state, state_path)
    return fresh


def format_findings(findings):
    """Findings as plain lines: one line + fix each, never a dump."""
    if not findings:
        return ""
    return "\n".join("%s %s" % (f["line"], f["fix"]) for f in findings)
