"""Manual backup and restore — the file she moves herself.

Automatic sync (tools/sync.py) keeps the PC and the phone the
same over the network. This module is the manual path beside
it: an export button makes ONE portable file, the owner moves
that file between devices herself (Drive, USB, cable — Wren
never moves it), and a restore button reads back a file she
hands it. The phone half comes at port time; nothing here
assumes a phone, a cable, or Drive.

What goes in (the same set sync moves — the three folders, so
the two paths never disagree about what "hers" means):
- ``self/`` — every file: memories, people, settings
  (switches.json), the jobs record (job_trust.json), the
  long-run state, the board, and the rest — EXCEPT secret
  files and sync's own bookkeeping (see below).
- ``projects/`` — plain text files only (the same suffix set
  as the daily backup); anything else is skipped, and the
  file says so.
- root ``tasks.md`` when it exists.

What NEVER goes in: secret files. The exclusion rule is
sync's own — ``tools.sync.is_secret_file`` is imported and
used, not copied — so there is exactly one list in the tree.
A secret file is left out silently except for a count in the
result ("3 secret files left out" — names are never listed,
because naming them in a file she carries around would be
another way to leak them). Sync's bookkeeping under self/
(sync-state.json, sync/, sync-conflicts/) is left out too:
it belongs to the machine that made it. Models, code, and
the conversation log (runs/) do not travel in this file.

The file is plain JSON: a ``files`` map of relative path to
contents (UTF-8 text inline, anything else base64 with an
"``encoding": "base64"`` marker), a ``skipped`` list, and a
``manifest`` of sha256 hashes — one per file, over the raw
bytes. A file whose hash fails on restore is refused, never
loaded: failed hash = do not load.

Restore validates the manifest FIRST, before writing
anything: a bad file, a missing manifest entry, a secret
file smuggled into the file, or a path that escapes the
tree all refuse the WHOLE restore, and the message names
the file. Before anything is overwritten, the current
self/ (plus projects/ and tasks.md) is copied to a dated
folder under ``backups/manual-restore-<stamp>/``, so a bad
restore can be undone. Files already here that are not in
the backup are never deleted.

No switch: buttons do not need switches, and this feature
is always available. Master OFF blocks
both directions — the same rule as the daily backup — and
says so plainly instead of writing anything.

Deterministic, stdlib only. Functions that can fail return
a plain reason instead of raising, the same shape as the
rest of the tree.
"""

import base64
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from tools import sync as syncmod
from tools import work_backup as workmod

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"

FORMAT = "wren-manual-backup"
VERSION = 1
MAX_FILE_BYTES = 10 * 1024 * 1024  # a self/ file bigger than this is skipped, not swallowed
PRE_RESTORE_DIRNAME = "manual-restore-%s"


def _base(base=None):
    return Path(base) if base else BASE


def _self_dir(base=None):
    return _base(base) / "self"


def _stamp(now=None):
    moment = now or datetime.now(timezone.utc)
    return moment.strftime("%Y-%m-%d-%H%M%S")


def _now_iso(now=None):
    moment = now or datetime.now(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def default_filename(now=None):
    """The dated name an export gets when no path is given."""
    return "wren-backup-%s.json" % _stamp(now)


def _read_switches(base=None):
    """Current switches as a dict; a missing or unreadable file
    reads as {} — same shape as the daily backup."""
    path = _self_dir(base) / "switches.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _blocked_reason(base=None):
    """The plain reason a backup write must not happen right now,
    or None. Master off always blocks."""
    s = _read_switches(base)
    if s.get("master") is False:
        return "Master switch is OFF — tools are off. Turn the Master switch on in the Switches tab."
    return None


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _safe_rel(rel):
    """True when a backup path is safe to write under the tree:
    relative, no drive, no parent that climbs out of it."""
    try:
        p = Path(rel)
    except (TypeError, ValueError):
        return False
    if p.is_absolute():
        return False
    if not str(rel) or str(rel) in (".",):
        return False
    parts = p.parts
    if any(part in ("..",) for part in parts):
        return False
    if any(part == "" for part in parts):
        return False
    return True


def _encode_file(path):
    """A file's bytes as a backup entry, or (None, reason) when
    it must be skipped. Text goes inline; anything else goes
    base64 with a marker, so a SQLite store travels too."""
    try:
        data = path.read_bytes()
    except OSError as e:
        return None, "could not be read (%s) — left out" % e
    if len(data) > MAX_FILE_BYTES:
        return None, "over 10 MB — left out"
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError:
        return ({"encoding": "base64",
                 "data": base64.b64encode(data).decode("ascii")},
                None)


def _decode_entry(entry):
    """A backup entry back to raw bytes, or (None, reason)."""
    if isinstance(entry, str):
        return entry.encode("utf-8"), None
    if isinstance(entry, dict) and entry.get("encoding") == "base64":
        try:
            return base64.b64decode(entry["data"], validate=True), None
        except (KeyError, TypeError, ValueError):
            return None, "is not valid base64"
    return None, "is not text or base64"


def collect_backup_files(base=None):
    """The files an export would carry, and the ones left out.

    Returns (files, skipped, secrets_left_out): files maps
    relative path ("self/memories.json") to a backup entry;
    skipped is a list of {"path": ..., "reason": ...}; secrets
    are counted, never named.
    """
    root = _base(base)
    files = {}
    skipped = []
    secrets = 0

    def _take(path, rel):
        nonlocal secrets
        name = path.name
        if syncmod.is_secret_file(name):
            secrets += 1
            return
        entry, reason = _encode_file(path)
        if entry is None:
            skipped.append({"path": rel, "reason": reason})
            return
        files[rel] = entry

    self_dir = root / "self"
    if self_dir.is_dir():
        try:
            entries = sorted(self_dir.rglob("*"),
                             key=lambda p: str(p).lower())
        except OSError:
            entries = []
        for p in entries:
            if not p.is_file():
                continue
            rel = p.relative_to(root)
            # Sync's own bookkeeping stays on the machine that
            # made it — never in a file that travels.
            top = rel.parts[1] if len(rel.parts) > 1 else rel.name
            if syncmod.is_sync_bookkeeping(top):
                continue
            _take(p, str(rel))
    projects = root / "projects"
    if projects.is_dir():
        try:
            entries = sorted(projects.rglob("*"),
                             key=lambda p: str(p).lower())
        except OSError:
            entries = []
        for p in entries:
            if not p.is_file():
                continue
            rel = str(p.relative_to(root))
            if syncmod.is_secret_file(p.name):
                secrets += 1
                continue
            if p.suffix.lower() not in workmod.PROJECT_TEXT_SUFFIXES:
                skipped.append({"path": rel,
                                "reason": "not a plain text file — left out"})
                continue
            _take(p, rel)
    tasks = root / "tasks.md"
    if tasks.is_file():
        _take(tasks, "tasks.md")
    return files, skipped, secrets


def _manifest(files):
    """sha256 of every file's raw bytes, keyed by relative path."""
    out = {}
    for rel, entry in files.items():
        data, _reason = _decode_entry(entry)
        out[rel] = _sha256(data)
    return out


def export_backup(dest=None, base=None, now=None):
    """Write the portable backup file. dest is the file to
    write, or a folder to put the dated file in; None writes
    wren-backup-<stamp>.json in the current directory.

    Returns {"ok": bool, "message": str, ...} and never raises.
    """
    root = _base(base)
    blocked = _blocked_reason(root)
    if blocked:
        return {"ok": False, "message": blocked}
    try:
        if dest is None:
            out_path = Path.cwd() / default_filename(now)
        else:
            out_path = Path(dest)
            if out_path.is_dir() or not out_path.suffix:
                out_path = out_path / default_filename(now)
        files, skipped, secrets = collect_backup_files(root)
        payload = {
            "format": FORMAT,
            "version": VERSION,
            "made": _now_iso(now),
            "files": files,
            "skipped": skipped,
            "manifest": _manifest(files),
        }
        text = json.dumps(payload, indent=2, sort_keys=True)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    except OSError as e:
        return {"ok": False,
                "message": "I could not write the backup file (%s) — "
                           "nothing was lost." % e}
    bits = ["Wrote %s" % out_path,
            "%d file(s) in it" % len(files)]
    if skipped:
        bits.append("%d skipped" % len(skipped))
    if secrets:
        bits.append("%d secret file(s) left out" % secrets)
    if not files:
        bits.append("nothing to back up yet — the file is still valid")
    return {"ok": True,
            "message": ". ".join(bits) + ".",
            "path": str(out_path),
            "files": sorted(files),
            "skipped": skipped,
            "secrets_left_out": secrets}


def _load_backup_file(path):
    """Read and parse a backup file. Returns (payload, error):
    one of them is None."""
    try:
        raw = Path(path).read_bytes()
    except OSError as e:
        return None, "I could not read that file (%s)." % e
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None, ("That file is not a Wren backup — it is not "
                      "readable JSON, so nothing was restored.")
    if not isinstance(payload, dict):
        return None, ("That file is not a Wren backup — nothing was "
                      "restored.")
    return payload, None


def validate_backup(path, base=None):
    """Check a backup file without writing anything. Returns
    {"ok": bool, "message": str, "files": [...]} — ok means the
    manifest matches every file, no secret rides along, and no
    path escapes the tree."""
    payload, error = _load_backup_file(path)
    if error:
        return {"ok": False, "message": error, "files": []}
    if payload.get("format") != FORMAT:
        return {"ok": False,
                "message": ("That file is not a Wren manual backup "
                            "(wrong format) — nothing was restored."),
                "files": []}
    if payload.get("version") != VERSION:
        return {"ok": False,
                "message": ("That backup is version %s — this build "
                            "only restores version %s. Nothing was "
                            "restored." % (payload.get("version"),
                                           VERSION)),
                "files": []}
    files = payload.get("files")
    manifest = payload.get("manifest")
    if not isinstance(files, dict) or not isinstance(manifest, dict):
        return {"ok": False,
                "message": ("That backup file is broken — its file "
                            "list or manifest is missing. Nothing was "
                            "restored."),
                "files": []}
    problems = []
    for rel in sorted(files):
        if not _safe_rel(rel):
            problems.append("%s: that path would escape the backup "
                            "folder — refused" % rel)
            continue
        if syncmod.is_secret_file(rel):
            problems.append("%s: a secret file — never imported"
                            % rel)
            continue
        data, reason = _decode_entry(files[rel])
        if data is None:
            problems.append("%s: %s" % (rel, reason))
            continue
        if rel not in manifest:
            problems.append("%s: no manifest entry — refused" % rel)
        elif manifest[rel] != _sha256(data):
            problems.append("%s: hash does not match the manifest — "
                            "refused" % rel)
    for rel in sorted(manifest):
        if rel not in files:
            problems.append("%s: manifest entry with no file — refused"
                            % rel)
    if problems:
        return {"ok": False,
                "message": ("That backup failed its check, so nothing "
                            "was restored:\n" + "\n".join(problems)),
                "files": sorted(files),
                "problems": problems}
    return {"ok": True,
            "message": ("That backup checks out: %d file(s), every "
                        "hash matches." % len(files)),
            "files": sorted(files)}


def _snapshot_pre_restore(base=None):
    """Copy the current self/ (plus projects/ and tasks.md) to a
    dated folder under backups/, before a restore touches
    anything. Returns the folder path. Secret files are not
    copied — they are not in a backup and a restore cannot
    overwrite them, so there is nothing to undo for them."""
    root = _base(base)
    folder = root / "backups" / (PRE_RESTORE_DIRNAME % _stamp())
    folder.mkdir(parents=True, exist_ok=True)
    copied = []
    self_dir = root / "self"
    if self_dir.is_dir():
        for p in sorted(self_dir.rglob("*"), key=lambda x: str(x).lower()):
            if not p.is_file():
                continue
            rel = p.relative_to(root)
            top = rel.parts[1] if len(rel.parts) > 1 else rel.name
            if syncmod.is_sync_bookkeeping(top):
                continue
            if syncmod.is_secret_file(p.name):
                continue
            try:
                target = folder / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(p.read_bytes())
                copied.append(str(rel))
            except OSError:
                continue
    projects = root / "projects"
    if projects.is_dir():
        for p in sorted(projects.rglob("*"), key=lambda x: str(x).lower()):
            if not p.is_file():
                continue
            if p.suffix.lower() not in workmod.PROJECT_TEXT_SUFFIXES:
                continue
            if syncmod.is_secret_file(p.name):
                continue
            try:
                target = folder / p.relative_to(root)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(p.read_bytes())
                copied.append(str(p.relative_to(root)))
            except OSError:
                continue
    tasks = root / "tasks.md"
    if tasks.is_file():
        try:
            target = folder / "tasks.md"
            target.write_bytes(tasks.read_bytes())
            copied.append("tasks.md")
        except OSError:
            pass
    return folder, copied


def restore_backup(path, base=None):
    """Restore a backup file into this tree. The manifest is
    validated FIRST; on any mismatch the whole restore is
    refused and nothing is written. Before writing, the
    current self/ is copied aside, so a bad restore can be
    undone. Files already here that are not in the backup are
    never deleted.

    Returns {"ok": bool, "message": str, ...} and never raises.
    """
    root = _base(base)
    blocked = _blocked_reason(root)
    if blocked:
        return {"ok": False, "message": blocked}
    checked = validate_backup(path, root)
    if not checked["ok"]:
        return {"ok": False, "message": checked["message"],
                "files": checked.get("files", []),
                "problems": checked.get("problems", [])}
    payload, _error = _load_backup_file(path)
    files = payload["files"]
    try:
        folder, _kept = _snapshot_pre_restore(root)
    except OSError as e:
        return {"ok": False,
                "message": ("I could not keep a copy of your current "
                            "files first (%s), so I restored nothing — "
                            "nothing was lost." % e)}
    restored, added = [], []
    try:
        for rel in sorted(files):
            data, _reason = _decode_entry(files[rel])
            target = root / rel
            existed = target.is_file()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            (restored if existed else added).append(rel)
    except OSError as e:
        return {"ok": False,
                "message": ("The restore stopped halfway (%s). Your "
                            "files from before are kept under %s — "
                            "nothing else was changed after the stop."
                            % (e, folder)),
                "pre_restore": str(folder)}
    total = len(restored) + len(added)
    return {"ok": True,
            "message": ("Restored %d file(s) from %s: %d put back, "
                        "%d new. Your files from before are kept "
                        "under %s." % (total, path, len(restored),
                                       len(added), folder)),
            "restored": restored,
            "added": added,
            "pre_restore": str(folder)}


def backup_status(base=None):
    """One plain line about the manual path, for status screens."""
    return ("Manual backup: export a file, move it yourself "
            "(Drive, USB, cable), restore from a file you pick. "
            "Secret files never travel; every file is hash-checked "
            "on restore.")


_BACKUP_PHRASES = ("back up now", "make a backup", "export a backup",
                   "back up my stuff", "back me up", "back up",
                   "backup now", "make a backup now")
_BACKUP_STATUS_PHRASES = ("backup status", "my backup status",
                          "how is my backup")


def handle_chat_turn(text, switches=None, base=None):
    """A backup ask in chat: "back up now" writes the dated
    backup file into self/backups/ and says where it is;
    "backup status" says how a manual backup works. A plain
    "backup" turn on its own also fires. Forgiving (Nov 14):
    politeness around the ask lands, and a negation before
    the phrase refuses it ("don't back up now" backs up
    nothing). The module's own block (master off) still refuses,
    plainly. Never raises."""
    try:
        from tools import phrase_match as _pm
        if _pm.match_command(text, _BACKUP_STATUS_PHRASES):
            return backup_status(base)
        if not _pm.match_command(text, _BACKUP_PHRASES,
                                 single_word="whole"):
            return None
        dest = Path(_base(base)) / "self" / "backups"
        result = export_backup(dest=dest, base=base)
        return result.get("message") or "I could not make the backup."
    except Exception:
        return None
