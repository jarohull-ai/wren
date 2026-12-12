"""Automatic daily backups of the owner's work — plain copies,
nothing else.

What is backed up (the owner's WORK, all plain files on this
machine, nothing that leaves it):

- every plain work file under ``projects/`` — notes, tasks,
  deadlines, and the other plain files Wren writes there
  (.md .txt .json .csv .svg .kicad_sch .netlist .scad .grc .log).
  Binary captures under projects/ (sound / IQ / picture files)
  are NOT copied — they are large, they can be re-made, and a
  daily copy of them would fill the disk; the manifest says how
  many were skipped.
- the plain memory files under ``self/`` that hold the owner's
  work and words: memories.json, memory.json, people.json,
  corrections.json, curiosities.json, skills.json, selfvoice.json,
  importance.json, SELF.md, ALLOWED_TARGETS.txt, current_project.md
  (the project note — what is being built right now).
- the whole conversation under ``runs/``: chat.jsonl (the exact
  words of every turn — the history search reads it) and the
  day-review digests (review-*.json, one per day). last_cited.json,
  processed-turns.json and workbench.log do NOT travel: working
  state, not the owner's words, and regenerable.

What is NEVER backed up: model files, the Vosk voice model,
wheels, the app itself, and ``self/switches.json`` (settings,
not work — restoring an old switches file could switch back
on something the owner has since turned off).

Where: one timestamped folder per backup under ``backups/``,
named ``YYYY-MM-DD-HHMMSS``, holding the files in their same
``projects/...`` / ``self/...`` shape, plus a ``manifest.json``
that lists what was copied, how big it is, and what was
skipped. A backup is plain files the owner can open directly —
no archive format to unpack, no tool needed to read it.

When: Wren is invoked-only — there is no daemon, no background
service, and nothing wakes a sleeping machine. "Once a day"
therefore means exactly this, honestly: every time Wren is
invoked, the daily check looks at the newest backup's date;
when a day has passed since the last backup, it backs up then
and says so. A manual ``backup now`` always exists too. The
coordinator wires the check into the CLI entry point and the
GUI launch (see PATCH_TRACKER_BACKUP.md); until then the check
is one call: ``daily_check()``.

Rotation: the last 7 backups are kept. When an 8th is made,
the oldest is deleted — plainly, with its name in the returned
message. Nothing else is ever deleted by this module.

Restore: ``restore(name)`` first says what it would do — which
files it would put back, which would overwrite a newer file,
which are new — and writes nothing until the owner confirms
(``restore(name, confirm=True)``). Restoring never touches
switches.json, and it never deletes a file that was not in the
backup. Two exceptions, both for the same reason (a restore
must never lose what was said or learned since the backup):
the conversation log is MERGED, not replaced — the backup's
turns join the current log — and a day's digest is left alone
when a newer review of that day already exists here.

Gating: master off blocks every write here
(backup, prune, restore), plainly — master off means nothing
is written. The proposed ``auto_backup`` switch (see
PATCH_TRACKER_BACKUP.md) gates the automatic daily check only,
once the coordinator adds it; a manual backup still runs when
that switch is off, because the owner asked for it out loud.
A missing key reads as on, so backups work before the switch
is added.

Stdlib only, offline, genderless language, no personal names.
"""

from __future__ import annotations

import json
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PROJECTS_DIR = BASE / "projects"
SELF_DIR = BASE / "self"
BACKUPS_DIR = BASE / "backups"

BACKUPS_DIRNAME = "backups"
KEEP_DAILY = 7

# Plain work files under projects/ — the same text shapes the
# Projects tab viewer already shows as text.
PROJECT_TEXT_SUFFIXES = {".md", ".txt", ".json", ".csv", ".svg",
                         ".kicad_sch", ".netlist", ".scad", ".grc",
                         ".log"}

# Plain memory/work files under self/ that hold the owner's
# words. switches.json is deliberately NOT here (settings, not
# work — see the module docstring). current_project.md IS here
# (2026-11-09): the project note is the owner's current work —
# a restore without it would lose what was being built.
# memories.db IS here (Stage 1): once migrated it IS the live
# store; memories.json stays as the rollback and travels too.
# vector_cache.json is NOT here: derived data, rebuildable from
# the stored rows, and (for SQLite stores) superseded by the
# vector column on the row itself.
SELF_WORK_FILES = (
    "memories.json", "memories.db", "memory.json", "people.json",
    "corrections.json", "curiosities.json", "skills.json",
    "selfvoice.json", "importance.json", "SELF.md",
    "ALLOWED_TARGETS.txt", "current_project.md",
)


def _read_switches(base_dir=None):
    """Current switches as a dict. A missing or unreadable file
    reads as {} — a missing key is treated as on by the callers,
    so backups work standalone and before the proposed switches
    are added."""
    path = (Path(base_dir) if base_dir else BASE) / "self" / "switches.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _blocked_reason(base_dir=None):
    """The plain reason a backup write must not happen right now,
    or None. Master off always blocks."""
    s = _read_switches(base_dir)
    if s.get("master") is False:
        return "Master switch is OFF — tools are off. Turn the Master switch on in the Switches tab."
    return None


def _backups_dir(base_dir=None):
    return (Path(base_dir) if base_dir else BASE) / BACKUPS_DIRNAME


def _stamp(now=None):
    """Backup folder name for a moment: "YYYY-MM-DD-HHMMSS"."""
    moment = now or datetime.now()
    return moment.strftime("%Y-%m-%d-%H%M%S")


def _human_size(nbytes):
    """A byte count in plain words, e.g. "12 KB" / "3.4 MB"."""
    n = float(nbytes or 0)
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            if unit == "bytes":
                return "%d bytes" % int(n)
            return "%.1f %s" % (n, unit)
        n /= 1024.0
    return "%d bytes" % int(nbytes or 0)


def collect_work_files(base_dir=None):
    """The work files to back up, and the ones left out.

    Returns (included, skipped): included are (source_path,
    relative_path) with relative paths like
    "projects/shelf/notes.md" / "self/memories.json"; skipped are
    (relative_path, plain reason). Binary files under projects/
    are skipped with their reason; everything else under
    projects/ that is not a plain work file is skipped too.
    Missing folders contribute nothing — no error, no empty
    backup of nothing (backup_now still writes a manifest so
    the run is on the record)."""
    base = Path(base_dir) if base_dir else BASE
    included, skipped = [], []
    projects = base / "projects"
    if projects.is_dir():
        try:
            entries = sorted(projects.rglob("*"),
                             key=lambda p: str(p).lower())
        except OSError:
            entries = []
        for p in entries:
            if not p.is_file():
                continue
            rel = p.relative_to(base)
            if p.suffix.lower() in PROJECT_TEXT_SUFFIXES:
                included.append((p, str(rel)))
            else:
                skipped.append((str(rel),
                                "not a plain work file — left out"))
    self_dir = base / "self"
    for name in SELF_WORK_FILES:
        p = self_dir / name
        if p.is_file():
            included.append((p, "self/%s" % name))
    # The whole conversation (2026-11-09): runs/chat.jsonl is the
    # exact words of every turn — the history search reads it, and
    # a restore without it would lose the words the memory rows
    # were distilled from. The day-review digests travel too
    # (review-*.json — one per day, the review's own record).
    # last_cited.json / processed-turns.json / workbench.log do NOT
    # travel: working state, not the owner's words, and regenerable.
    runs = base / "runs"
    if runs.is_dir():
        log = runs / "chat.jsonl"
        if log.is_file():
            included.append((log, "runs/chat.jsonl"))
        for p in sorted(runs.glob("review-*.json")):
            if p.is_file():
                included.append((p, "runs/%s" % p.name))
    return included, skipped


def _read_manifest(folder):
    """A backup folder's manifest dict, or None when there is
    none / it cannot be read (an old or hand-made folder still
    lists by its files)."""
    try:
        data = json.loads((Path(folder) / "manifest.json").read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _folder_size(folder):
    total = 0
    try:
        for p in Path(folder).rglob("*"):
            if p.is_file() and p.name != "manifest.json":
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def list_backups(base_dir=None):
    """Every backup, newest first: {"name", "path", "date",
    "files", "bytes", "skipped"}. ``date`` is the backup day
    ("YYYY-MM-DD"); ``files`` counts copied files (from the
    manifest when there is one, else counted from disk)."""
    bdir = _backups_dir(base_dir)
    out = []
    if not bdir.is_dir():
        return out
    try:
        folders = sorted((p for p in bdir.iterdir() if p.is_dir()),
                         key=lambda p: p.name, reverse=True)
    except OSError:
        return out
    for folder in folders:
        manifest = _read_manifest(folder)
        if manifest:
            out.append({"name": folder.name, "path": str(folder),
                        "date": manifest.get("date") or folder.name[:10],
                        "files": len(manifest.get("files") or []),
                        "bytes": manifest.get("bytes") or 0,
                        "skipped": len(manifest.get("skipped") or [])})
        else:
            count = 0
            try:
                count = sum(1 for p in folder.rglob("*") if p.is_file())
            except OSError:
                count = 0
            out.append({"name": folder.name, "path": str(folder),
                        "date": folder.name[:10], "files": count,
                        "bytes": _folder_size(folder), "skipped": 0})
    return out


def last_backup(base_dir=None):
    """The newest backup dict, or None when there is none yet."""
    backups = list_backups(base_dir)
    return backups[0] if backups else None


def prune_backups(base_dir=None, keep=KEEP_DAILY):
    """Delete backups older than the newest ``keep``. Returns
    (kept_names, removed_names). Deleting a backup removes its
    whole folder; nothing outside backups/ is ever touched.
    A failure to delete one folder is reported, never hidden:
    the folder stays and its name is returned in ``removed``
    as "could not delete <name>"."""
    backups = list_backups(base_dir)
    keep = max(0, int(keep))
    kept = [b["name"] for b in backups[:keep]]
    removed = []
    for b in backups[keep:]:
        try:
            shutil.rmtree(b["path"])
            removed.append(b["name"])
        except OSError:
            removed.append("could not delete %s" % b["name"])
    return kept, removed


def backup_now(base_dir=None, now=None, keep=KEEP_DAILY):
    """Make one backup right now. Returns a dict with "ok",
    "blocked" (plain reason or None), "name", "path", "date",
    "files", "bytes", "skipped", "removed" (rotation), and
    "message" (plain words for the owner).

    Blocked (master off) writes nothing and
    returns ok=False. A backup with the same timestamp name
    (two runs in one second) gets "-2", "-3" and so on — an
    old backup is never overwritten."""
    base = Path(base_dir) if base_dir else BASE
    blocked = _blocked_reason(base)
    if blocked:
        return {"ok": False, "blocked": blocked, "name": None,
                "path": None, "date": None, "files": 0, "bytes": 0,
                "skipped": [], "removed": [],
                "message": blocked + " No backup was made."}
    moment = now or datetime.now()
    name = _stamp(moment)
    bdir = base / BACKUPS_DIRNAME
    dest = bdir / name
    n = 2
    while dest.exists():
        dest = bdir / ("%s-%d" % (name, n))
        n += 1
    name = dest.name
    included, skipped = collect_work_files(base)
    total = 0
    copied = []
    failed = []
    try:
        dest.mkdir(parents=True, exist_ok=True)
        for src, rel in included:
            target = dest / rel
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)
                total += src.stat().st_size
                copied.append(rel)
            except OSError as e:
                failed.append("%s (%s)" % (rel, e))
        manifest = {"name": name,
                    "date": moment.date().isoformat(),
                    "made_at": moment.isoformat(timespec="seconds"),
                    "files": copied, "bytes": total,
                    "skipped": [{"file": rel, "reason": why}
                                for rel, why in skipped],
                    "failed": failed}
        (dest / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8")
    except OSError as e:
        return {"ok": False, "blocked": None, "name": name,
                "path": str(dest), "date": moment.date().isoformat(),
                "files": len(copied), "bytes": total,
                "skipped": skipped, "removed": [],
                "message": ("I could not finish that backup (%s) — "
                            "what was copied is in %s, nothing in "
                            "the original files was changed." % (e, dest))}
    _kept, removed = prune_backups(base, keep=keep)
    msg = ("Backed up %d file(s) (%s) as %s."
           % (len(copied), _human_size(total), name))
    if skipped:
        msg += " %d file(s) were left out (not plain work files)." % len(skipped)
    if failed:
        msg += " %d file(s) could not be copied — the originals are unchanged." % len(failed)
    if removed:
        real = [r for r in removed if not r.startswith("could not delete")]
        msg += (" Old backups removed to keep the last %d: %s."
                % (keep, ", ".join(real))) if real else ""
        stuck = [r for r in removed if r.startswith("could not delete")]
        if stuck:
            msg += " " + "; ".join(stuck) + " — the old backup is still there."
    return {"ok": True, "blocked": None, "name": name,
            "path": str(dest), "date": moment.date().isoformat(),
            "files": len(copied), "bytes": total,
            "skipped": skipped, "removed": removed, "message": msg}


def daily_check(base_dir=None, today=None, now=None, keep=KEEP_DAILY):
    """The once-a-day trigger, honest about how it works: Wren
    is invoked-only, so this runs when Wren is invoked and backs
    up when a day has passed since the last backup.

    Returns {"ok", "blocked", "ran", "reason", ...}: ran=True
    with the backup_now() result when a backup was made;
    ran=False with a plain reason when one was not needed
    ("already backed up today"), when the automatic switch is
    off, or when blocked. A manual backup is never gated by
    the automatic switch — use backup_now() for that."""
    base = Path(base_dir) if base_dir else BASE
    blocked = _blocked_reason(base)
    if blocked:
        return {"ok": False, "blocked": blocked, "ran": False,
                "reason": blocked + " No backup was made.",
                "name": None, "path": None, "date": None,
                "files": 0, "bytes": 0, "message": blocked}
    switches = _read_switches(base)
    if switches.get("auto_backup") is False:
        return {"ok": False, "blocked": None, "ran": False,
                "reason": "Automatic backups are off — run 'backup now' "
                          "when a backup is wanted.",
                "name": None, "path": None, "date": None,
                "files": 0, "bytes": 0,
                "message": "Automatic backups are off."}
    day = today or date.today().isoformat()
    last = last_backup(base)
    if last and last.get("date") == day:
        return {"ok": True, "blocked": None, "ran": False,
                "reason": "Already backed up today (%s)."
                          % last["name"],
                "name": last["name"], "path": last["path"],
                "date": last["date"], "files": last["files"],
                "bytes": last["bytes"],
                "message": "Already backed up today (%s)."
                           % last["name"]}
    result = backup_now(base, now=now, keep=keep)
    result["ran"] = bool(result.get("ok"))
    if result.get("ok"):
        result["reason"] = "A day had passed since the last backup, so one was made now."
    else:
        result["reason"] = result.get("message") or "The backup could not be made."
    return result


def backup_status(base_dir=None, today=None):
    """Plain-language status: last backup, next due, size, how
    many are kept. Returns a dict with "message" (the plain
    words) plus the numbers behind it."""
    base = Path(base_dir) if base_dir else BASE
    day = today or date.today().isoformat()
    backups = list_backups(base)
    total = 0
    for b in backups:
        total += b.get("bytes") or 0
    if not backups:
        next_due = "today — no backup has been made yet"
        msg = ("No backup has been made yet. The next one is due "
               "today — run 'backup now', or just use Wren and the "
               "daily check will make one.")
        return {"ok": True, "last_name": None, "last_date": None,
                "last_files": 0, "last_bytes": 0, "kept": 0,
                "total_bytes": 0, "next_due": next_due,
                "message": msg}
    last = backups[0]
    if last.get("date") == day:
        next_due = "tomorrow"
        when = "today"
    else:
        last_day = _parse_day(last.get("date"))
        today_day = _parse_day(day)
        if last_day and today_day and today_day > last_day:
            gap = (today_day - last_day).days
            when = "%d day(s) ago (%s)" % (gap, last.get("date"))
        else:
            when = last.get("date") or "unknown"
        next_due = "today — the last backup was %s" % when
    msg = ("Last backup: %s, %s, %d file(s) (%s). "
           "%d backup(s) kept (the last %d at most), %s in total. "
           "Next backup due: %s."
           % (last["name"], when, last["files"],
              _human_size(last["bytes"]), len(backups), KEEP_DAILY,
              _human_size(total), next_due))
    return {"ok": True, "last_name": last["name"],
            "last_date": last.get("date"),
            "last_files": last["files"], "last_bytes": last["bytes"],
            "kept": len(backups), "total_bytes": total,
            "next_due": next_due, "message": msg}


def status_text(base_dir=None, today=None):
    """The plain status words, one call for the CLI and GUI."""
    return backup_status(base_dir, today)["message"]


def _parse_day(text):
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        return None


# --- Restore ----------------------------------------------------------

def _merge_chat_log(backup_path, target_path):
    """Merge a backed-up chat log into the current one, in place.

    The backup's turns come first (they are older), then any
    current turns not already in the backup — exact-line dedupe.
    In the normal case the backup's log is a prefix of the current
    one (the log only ever grows), so the merge changes nothing
    and returns 0. When the logs have diverged (a deleted and
    re-created log, a restore onto another tree), the union is
    the honest best effort — with one known limit: two turns that
    are identical in every recorded field (same date, speaker and
    text) collapse into one line, because the log carries no turn
    id to tell them apart. Written via a temp file + replace, so
    a failure never leaves a half-written conversation log.
    Returns the number of turns added.
    """
    try:
        backup_lines = backup_path.read_text(encoding="utf-8").splitlines(keepends=True)
    except OSError:
        backup_lines = []
    try:
        current_lines = target_path.read_text(encoding="utf-8").splitlines(keepends=True)
    except OSError:
        current_lines = []
    if current_lines[:len(backup_lines)] == backup_lines:
        return 0
    seen = set(backup_lines)
    merged = list(backup_lines)
    added = 0
    for line in current_lines:
        if line not in seen:
            seen.add(line)
            merged.append(line)
            added += 1
    tmp = target_path.with_name(target_path.name + ".tmp-merge")
    tmp.write_text("".join(merged), encoding="utf-8")
    tmp.replace(target_path)
    return added


def restore_plan(name, base_dir=None):
    """What restoring backup ``name`` would do — and nothing else.
    No file is written, nothing is overwritten.

    Returns {"ok", "found", "name", "would_restore", "would_overwrite",
    "would_create", "missing", "message"}: would_restore are the
    backed-up files in their project/self shape; would_overwrite
    are the ones that already exist here (their current copy would
    be replaced); would_create are the ones that do not exist here
    yet; missing are manifest files no longer in the backup folder
    (a damaged backup says so plainly)."""
    base = Path(base_dir) if base_dir else BASE
    folder = _backups_dir(base) / name
    if not folder.is_dir():
        names = [b["name"] for b in list_backups(base)]
        hint = (" Backups on this machine: %s." % ", ".join(names)) \
            if names else " There are no backups on this machine yet."
        return {"ok": False, "found": False, "name": name,
                "would_restore": [], "would_overwrite": [],
                "would_create": [], "missing": [],
                "message": "There is no backup called %s.%s"
                           % (name, hint)}
    manifest = _read_manifest(folder)
    if manifest and manifest.get("files"):
        rels = list(manifest["files"])
    else:
        rels = []
        try:
            for p in sorted(folder.rglob("*"), key=lambda q: str(q)):
                if p.is_file() and p.name != "manifest.json":
                    rels.append(str(p.relative_to(folder)))
        except OSError:
            rels = []
    overwrite, create, missing, merge, skip = [], [], [], [], []
    for rel in rels:
        if not (folder / rel).is_file():
            missing.append(rel)
        elif rel == "runs/chat.jsonl" and (base / rel).exists():
            # The conversation log is never replaced wholesale: the
            # backup's turns are merged into the current log, so
            # nothing said since the backup is lost.
            merge.append(rel)
        elif rel.startswith("runs/review-") and (base / rel).exists():
            # A day's digest is the review's own record; a newer
            # review of the same day already supersedes the
            # backup's copy. Restoring it would lose the newer
            # digest, so an existing one is left alone.
            skip.append(rel)
        elif (base / rel).exists():
            overwrite.append(rel)
        else:
            create.append(rel)
    would_restore = merge + overwrite + create
    msg = ("Backup %s holds %d file(s). Restoring it would put back "
           "%d file(s): %d would replace the file that is there now, "
           "%d would come back as new files, %d would be merged into "
           "the file that is there now."
           % (name, len(rels), len(would_restore), len(overwrite),
              len(create), len(merge)))
    if skip:
        msg += (" %d file(s) already have a newer copy here and would "
                "be left alone (%s)." % (len(skip), ", ".join(skip)))
    if missing:
        msg += (" %d file(s) listed in the backup are missing from "
                "the backup folder — those would be skipped, and the "
                "originals left alone." % len(missing))
    if overwrite:
        msg += (" Saying so first, as promised: the files that would "
                "be replaced are the current copies — run it again "
                "with confirm=True to go ahead.")
    if merge:
        msg += (" The conversation log (runs/chat.jsonl) is merged, "
                "not replaced — the backup's turns join the current "
                "log, and nothing said since the backup is lost.")
    return {"ok": True, "found": True, "name": name,
            "would_restore": would_restore, "would_overwrite": overwrite,
            "would_create": create, "missing": missing,
            "would_merge": merge, "would_skip": skip,
            "message": msg}


def restore(name, base_dir=None, confirm=False):
    """Restore backup ``name``. With confirm=False (the default)
    nothing is written — the returned dict is the plan from
    restore_plan(), plus a note that confirmation is needed.
    With confirm=True the files are copied back; returns {"ok",
    "restored", "overwritten", "created", "skipped", "message"}.

    Blocked (master off) writes nothing.
    Restoring never deletes a file that was not in the backup,
    and never touches switches.json (it was never backed up)."""
    base = Path(base_dir) if base_dir else BASE
    plan = restore_plan(name, base)
    if not plan.get("ok"):
        plan["restored"] = []
        plan["overwritten"] = []
        plan["created"] = []
        plan["skipped"] = []
        return plan
    if not confirm:
        plan["restored"] = []
        plan["overwritten"] = []
        plan["created"] = []
        plan["skipped"] = list(plan.get("missing") or [])
        plan["message"] += (" Nothing was changed — run restore "
                            "again with confirm=True to go ahead.")
        return plan
    blocked = _blocked_reason(base)
    if blocked:
        return {"ok": False, "found": True, "name": name,
                "would_restore": plan["would_restore"],
                "would_overwrite": plan["would_overwrite"],
                "would_create": plan["would_create"],
                "missing": plan["missing"], "restored": [],
                "overwritten": [], "created": [], "merged": [],
                "would_merge": plan.get("would_merge") or [],
                "would_skip": plan.get("would_skip") or [],
                "skipped": list(plan.get("missing") or []),
                "message": blocked + " Nothing was restored."}
    folder = _backups_dir(base) / name
    restored, overwritten, created, merged = [], [], [], []
    skipped = list(plan.get("missing") or []) + list(plan.get("would_skip") or [])
    failed = []
    for rel in plan["would_restore"]:
        src = folder / rel
        if not src.is_file():
            continue
        target = base / rel
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if rel in (plan.get("would_merge") or []):
                # The conversation log merges: the backup's turns
                # join the current log, nothing is replaced.
                _merge_chat_log(src, target)
                restored.append(rel)
                merged.append(rel)
                continue
            was_there = target.exists()
            shutil.copy2(src, target)
            restored.append(rel)
            if was_there:
                overwritten.append(rel)
            else:
                created.append(rel)
        except OSError as e:
            failed.append("%s (%s)" % (rel, e))
    msg = ("Restored %d file(s) from backup %s: %d replaced the "
           "file that was there, %d came back as new files, %d were "
           "merged into the file that is there."
           % (len(restored), name, len(overwritten), len(created),
              len(merged)))
    if skipped:
        msg += " %d file(s) were missing from the backup or already had a newer copy here, and were skipped." % len(skipped)
    if failed:
        msg += (" %d file(s) could not be put back (%s) — the "
                "current files were left alone."
                % (len(failed), "; ".join(failed)))
    return {"ok": not failed, "found": True, "name": name,
            "would_restore": plan["would_restore"],
            "would_overwrite": plan["would_overwrite"],
            "would_create": plan["would_create"],
            "missing": plan["missing"], "restored": restored,
            "overwritten": overwritten, "created": created,
            "merged": merged,
            "would_merge": plan.get("would_merge") or [],
            "would_skip": plan.get("would_skip") or [],
            "skipped": skipped, "message": msg}
