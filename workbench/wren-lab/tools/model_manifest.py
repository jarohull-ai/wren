"""Model-hash manifest — which model files are on disk, and
whether they are the ones Wren expects (Stage 4 Step 0).

A manifest file (``models/MANIFEST.json``) lists every model
file in ``models/`` with its size and md5 hash, plus when the
manifest was written. ``check_manifest`` compares disk against
the manifest and says plainly what is missing, changed, or
extra — so a model that was swapped, truncated, or half
downloaded is caught before the brain tries to load it,
instead of failing halfway through a reply.

The manifest is a check, not a gate: nothing refuses to run
because the manifest is stale, and a missing manifest just
says so. Building it hashes ~22 GB on this tree, so it runs
in the background; a partial run writes nothing (the file is
written atomically at the end). Stdlib only. Never raises.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
MODELS_DIR = BASE / "models"
MANIFEST_NAME = "MANIFEST.json"

# Files that are not models: the manifest itself, caches, and
# anything the downloaders leave behind.
_SKIP_NAMES = {MANIFEST_NAME}
_SKIP_SUFFIXES = (".tmp", ".part", ".download")


def manifest_path(models_dir=None):
    """Where the manifest lives."""
    return Path(models_dir) / MANIFEST_NAME if models_dir \
        else MODELS_DIR / MANIFEST_NAME


def hash_file(path, chunk=1024 * 1024):
    """md5 hex of one file, read in chunks. None when the file
    cannot be read."""
    try:
        h = hashlib.md5()
        with open(path, "rb") as f:
            while True:
                data = f.read(chunk)
                if not data:
                    break
                h.update(data)
        return h.hexdigest()
    except (OSError, ValueError):
        return None


def _model_files(models_dir):
    root = Path(models_dir) if models_dir else MODELS_DIR
    try:
        names = sorted(p.name for p in root.iterdir() if p.is_file())
    except OSError:
        return []
    out = []
    for name in names:
        if name in _SKIP_NAMES:
            continue
        if name.lower().endswith(_SKIP_SUFFIXES):
            continue
        out.append(name)
    return out


def build_manifest(models_dir=None):
    """Hash every model file on disk and write the manifest.
    Returns {"ok": True, "manifest": {...}} or {"ok": False,
    "error": plain words}. The file is written atomically at
    the end, so a run cut off halfway leaves the old manifest
    (or none) instead of a half-written one."""
    root = Path(models_dir) if models_dir else MODELS_DIR
    if not root.is_dir():
        return {"ok": False,
                "error": "no models folder at %s" % root}
    entries = []
    for name in _model_files(root):
        path = root / name
        try:
            size = path.stat().st_size
            modified = datetime.fromtimestamp(
                path.stat().st_mtime).isoformat(timespec="seconds")
        except OSError as e:
            return {"ok": False,
                    "error": "I could not read %s (%s)" % (name, e)}
        md5 = hash_file(path)
        if md5 is None:
            return {"ok": False,
                    "error": "I could not hash %s" % name}
        entries.append({"name": name, "bytes": size, "md5": md5,
                        "modified": modified})
    manifest = {"generated": datetime.now().isoformat(timespec="seconds"),
                "models": entries}
    path = manifest_path(root)
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(manifest, indent=2),
                       encoding="utf-8")
        tmp.replace(path)
    except OSError as e:
        return {"ok": False,
                "error": "I could not write the manifest (%s)" % e}
    return {"ok": True, "manifest": manifest}


def load_manifest(models_dir=None):
    """The manifest dict, or None when there is none or it
    does not read as one."""
    try:
        data = json.loads(manifest_path(models_dir).read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(
            data.get("models"), list):
        return None
    return data


def check_manifest(models_dir=None):
    """Compare disk against the manifest. Returns {"ok": bool,
    "missing": [names in the manifest but not on disk],
    "changed": [names whose size or hash differs],
    "extra": [names on disk but not in the manifest],
    "checked": n, "detail": plain words}. A missing manifest
    is not a failure of the models — it just says so."""
    manifest = load_manifest(models_dir)
    if manifest is None:
        return {"ok": False, "missing": [], "changed": [],
                "extra": [], "checked": 0,
                "detail": "no model manifest yet — build one "
                          "with build_manifest, then check again."}
    root = Path(models_dir) if models_dir else MODELS_DIR
    wanted = {m.get("name"): m for m in manifest.get("models") or []
              if m.get("name")}
    on_disk = _model_files(root)
    missing = sorted(n for n in wanted if n not in on_disk)
    extra = sorted(n for n in on_disk if n not in wanted)
    changed = []
    for name in sorted(set(wanted) & set(on_disk)):
        path = root / name
        try:
            size = path.stat().st_size
        except OSError:
            changed.append(name)
            continue
        md5 = hash_file(path)
        if size != wanted[name].get("bytes") or md5 != wanted[name].get("md5"):
            changed.append(name)
    ok = not (missing or changed)
    bits = []
    if missing:
        bits.append("missing: %s" % ", ".join(missing))
    if changed:
        bits.append("changed: %s" % ", ".join(changed))
    if extra:
        bits.append("extra (on disk, not in the manifest): %s"
                    % ", ".join(extra))
    detail = ("all %d model files match the manifest"
              % len(wanted)) if ok else "; ".join(bits)
    return {"ok": ok, "missing": missing, "changed": changed,
            "extra": extra, "checked": len(wanted), "detail": detail}


def verify_models(models_dir=None):
    """The manifest check in one plain sentence."""
    result = check_manifest(models_dir)
    return result["detail"]
