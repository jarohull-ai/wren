"""Backup log for Wren PC (V15, #29).

A small JSON log next to the backups dir: last export, last
import, and any rejected import with its reason. Backups
themselves are solid; this is the record of what happened to
them — a bad restore file used to fail without leaving a trace
of the attempt. Shown on the diagnostics page.

Stdlib only. Never raises — a failed log write is silent, the
backup itself is never blocked by logging.
"""

import json
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
BACKUPS_DIR = BASE / "backups"
LOG_FILE = BACKUPS_DIR / "backup_log.json"


def _blank():
    return {"last_export": None, "last_import": None,
            "rejected": []}


def _load(path=None):
    path = Path(path) if path else LOG_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _blank()
    if not isinstance(data, dict):
        return _blank()
    out = _blank()
    out.update({k: v for k, v in data.items() if k in out})
    if not isinstance(out["rejected"], list):
        out["rejected"] = []
    return out


def _save(data, path=None):
    path = Path(path) if path else LOG_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def record_export(name, when=None, path=None):
    """Record a backup export. Returns True when logged."""
    import datetime
    data = _load(path)
    data["last_export"] = {"name": name,
                           "when": when or datetime.datetime.now().isoformat()}
    return _save(data, path)


def record_import(name, when=None, path=None):
    """Record a successful backup import."""
    import datetime
    data = _load(path)
    data["last_import"] = {"name": name,
                           "when": when or datetime.datetime.now().isoformat()}
    return _save(data, path)


def record_import_rejected(name, reason, when=None, path=None):
    """Record a rejected import, with the reason — the point of
    the log. Returns True when logged."""
    import datetime
    data = _load(path)
    data["rejected"].append({
        "name": name, "reason": reason,
        "when": when or datetime.datetime.now().isoformat()})
    data["rejected"] = data["rejected"][-20:]
    return _save(data, path)


def summary(path=None):
    """The log as plain lines for the diagnostics page."""
    data = _load(path)
    lines = []
    exp = data.get("last_export")
    lines.append("Last export: %s%s" % (
        exp.get("name") if exp else "none yet",
        (" (%s)" % exp.get("when")) if exp else ""))
    imp = data.get("last_import")
    lines.append("Last import: %s%s" % (
        imp.get("name") if imp else "none yet",
        (" (%s)" % imp.get("when")) if imp else ""))
    rejected = data.get("rejected") or []
    if rejected:
        lines.append("Rejected imports: %d" % len(rejected))
        for r in rejected[-3:]:
            lines.append("  %s — %s" % (r.get("name"), r.get("reason")))
    else:
        lines.append("Rejected imports: none.")
    return lines
