"""Boring computer chores for Wren PC (V15, #7).

Tidying a folder, finding a lost file, drafting a document —
the boring work, done by Wren. Built on the existing file tools
and the workbench runner, with the verify-after-every-action
rule: each action is checked after it runs and reported
UNVERIFIED when it cannot be checked; stuck is a stop, not a
guess; nothing is ever deleted — tidying MOVES files into
subfolders, it never throws them away.

Chores live in self/chores.json (created, listed, run from the
CLI `chore` command and the Tools tab). A chore is safe by
construction: it only touches files inside the projects folder
or a folder the owner names, never hidden/system folders, and
every move is verified by checking the file landed where it
was meant to.

Stdlib only. Never raises on a chore run — a failed chore is a
report, not a crash.
"""

import json
import re
import shutil
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
CHORES_FILE = BASE / "self" / "chores.json"
PROJECTS_DIR = BASE / "projects"

TIDY_RE = re.compile(
    r"\btidy(?: up)?\s+(?:the\s+)?(.+?)\s*$", re.I)
FIND_RE = re.compile(
    r"\bfind\s+(?:the\s+)?(?:file\s+)?(.+?)\s*$", re.I)
DRAFT_RE = re.compile(
    r"\bdraft\s+(?:a\s+|an\s+)?(.+?)\s*$", re.I)

# Where tidied files go, by extension. A file whose kind is not
# listed goes in "other" — never left behind, never deleted.
TIDY_FOLDERS = {
    ".pdf": "documents", ".txt": "documents", ".md": "documents",
    ".doc": "documents", ".docx": "documents",
    ".png": "images", ".jpg": "images", ".jpeg": "images",
    ".gif": "images", ".svg": "images",
    ".mp3": "audio", ".wav": "audio",
    ".zip": "archives", ".tar": "archives", ".gz": "archives",
    ".py": "scripts", ".json": "data", ".csv": "data",
}


def _blank():
    return {"chores": []}


def _load(path=None):
    path = Path(path) if path else CHORES_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _blank()
    if not isinstance(data, dict) or not isinstance(
            data.get("chores"), list):
        return _blank()
    return data


def _save(data, path=None):
    path = Path(path) if path else CHORES_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def _article_before(text, start):
    """True when the word just before `start` is a/an/the —
    the verb is a noun in a phrase ("a tidy room", "the find
    command", "a draft of the report"), not a command."""
    before = text[:start].strip().lower().split()
    return bool(before) and before[-1] in ("a", "an", "the")


def parse_chore(text):
    """What a turn asks for: ("tidy", target), ("find", target),
    ("draft", topic), or (None, None). Forgiving (Nov 14):
    politeness around the request ("can you tidy up the
    downloads please") lands, and a negation before the verb
    refuses it ("don't tidy the downloads" is not a tidy)."""
    from tools import phrase_match as _pm
    text = _pm.strip_politeness(text or "")
    if not text:
        return None, None
    m = TIDY_RE.search(text)
    if m:
        if _pm.negated_before(text, m.start()):
            return None, None
        if not _article_before(text, m.start()):
            return "tidy", m.group(1).strip()
    m = FIND_RE.search(text)
    if m:
        if _pm.negated_before(text, m.start()):
            return None, None
        if not _article_before(text, m.start()):
            return "find", m.group(1).strip()
    m = DRAFT_RE.search(text)
    if m:
        if _pm.negated_before(text, m.start()):
            return None, None
        if not _article_before(text, m.start()):
            return "draft", m.group(1).strip()
    return None, None


def create_chore(kind, target, detail="", path=None):
    """Record a chore. Returns the chore dict."""
    data = _load(path)
    chore_id = len(data["chores"]) + 1
    chore = {"id": chore_id, "kind": kind, "target": target,
             "detail": detail, "status": "open", "result": ""}
    data["chores"].append(chore)
    _save(data, path)
    return chore


def list_chores(path=None):
    return list(_load(path)["chores"])


def _safe_folder(folder, root=None):
    """A folder is safe to tidy only inside the projects folder.
    Hidden/system roots and the app itself are refused. `root`
    is a test hook only."""
    try:
        p = Path(folder).expanduser().resolve()
    except Exception:
        return False
    root = Path(root).resolve() if root else PROJECTS_DIR.resolve()
    if p == root or root in p.parents:
        return True
    # Anything else is refused: tidying only ever touches the
    # projects folder, so a typo can never tidy the wrong place.
    return False


def tidy_folder(folder, move_fn=None, root=None):
    """Move every loose file in a folder into a kind subfolder.
    Returns {"moved": [(src, dest)], "unverified": [...],
    "skipped": [...], "error": ""}. Every move is verified by
    checking the file landed; a move that cannot be checked is
    reported UNVERIFIED, never claimed as done."""
    result = {"moved": [], "unverified": [], "skipped": [],
              "error": ""}
    try:
        folder = Path(folder).expanduser()
    except Exception as e:
        result["error"] = "I could not read that folder (%s)." % e
        return result
    if not folder.is_dir():
        result["error"] = "%s is not a folder I can tidy." % folder
        return result
    if not _safe_folder(folder, root=root):
        result["error"] = ("I only tidy folders inside projects/ — "
                           "%s is outside it, so I left it alone."
                           % folder)
        return result
    move = move_fn or shutil.move
    for item in sorted(folder.iterdir()):
        try:
            if not item.is_file():
                result["skipped"].append(str(item.name))
                continue
            dest_dir = folder / TIDY_FOLDERS.get(
                item.suffix.lower(), "other")
            dest_dir.mkdir(exist_ok=True)
            dest = dest_dir / item.name
            if dest.exists():
                result["skipped"].append(
                    "%s (already a %s there)" % (item.name, dest))
                continue
            move(str(item), str(dest))
            if dest.exists() and not item.exists():
                result["moved"].append((str(item), str(dest)))
            else:
                result["unverified"].append(str(item.name))
        except Exception as e:
            result["unverified"].append(
                "%s (%s)" % (item.name, e))
    return result


def find_file(folder, name, max_results=20):
    """Find files whose name contains the target, under folder.
    Returns a list of paths (at most max_results)."""
    folder = Path(folder).expanduser()
    if not folder.is_dir():
        return []
    needle = (name or "").lower()
    out = []
    try:
        for item in folder.rglob("*"):
            if len(out) >= max_results:
                break
            if item.is_file() and needle in item.name.lower():
                out.append(str(item))
    except Exception:
        pass
    return out


def find_content(folder, text, max_results=20):
    """Find text files containing the text, under folder."""
    folder = Path(folder).expanduser()
    if not folder.is_dir():
        return []
    needle = (text or "").lower()
    out = []
    try:
        for item in folder.rglob("*.txt"):
            if len(out) >= max_results:
                break
            try:
                if needle in item.read_text(
                        encoding="utf-8", errors="ignore").lower():
                    out.append(str(item))
            except OSError:
                continue
        for item in folder.rglob("*.md"):
            if len(out) >= max_results:
                break
            try:
                if needle in item.read_text(
                        encoding="utf-8", errors="ignore").lower():
                    out.append(str(item))
            except OSError:
                continue
    except Exception:
        pass
    return out


def draft_document(topic, body, filename=None, projects_dir=None):
    """Write a draft document into projects/. Returns (path, error).
    A draft is a file the owner edits and sends — Wren never sends
    anything itself."""
    topic = (topic or "").strip() or "draft"
    safe = re.sub(r"[^A-Za-z0-9 _-]+", "", topic).strip().replace(" ", "_")
    name = filename or ("%s-draft.md" % (safe or "draft"))
    dest = (Path(projects_dir) if projects_dir else PROJECTS_DIR) / name
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("# %s\n\n%s\n" % (topic, body or ""),
                        encoding="utf-8")
    except OSError as e:
        return None, "I could not write the draft (%s)." % e
    if dest.exists():
        return str(dest), ""
    return None, "I wrote the draft but could not verify it landed — UNVERIFIED."


def run_chore(chore, projects_dir=None):
    """Run one chore and report it. Returns a plain-words report.
    Stuck is a stop, not a guess: a chore that cannot be checked
    says UNVERIFIED and stops there."""
    kind = chore.get("kind")
    target = chore.get("target") or ""
    if kind == "tidy":
        folder = Path(target)
        if not folder.is_absolute():
            folder = (projects_dir or PROJECTS_DIR) / target
        result = tidy_folder(folder)
        if result["error"]:
            return result["error"]
        lines = ["Tidied %s." % folder]
        for _src, dest in result["moved"]:
            lines.append("  moved to %s" % dest)
        for name in result["unverified"]:
            lines.append("  UNVERIFIED: %s — I could not check it moved, so I am not claiming it did." % name)
        for name in result["skipped"]:
            lines.append("  skipped: %s" % name)
        if not result["moved"] and not result["unverified"]:
            lines.append("  Nothing loose to move — it was already tidy.")
        return "\n".join(lines)
    if kind == "find":
        folder = projects_dir or PROJECTS_DIR
        found = find_file(folder, target)
        if not found:
            found = find_content(folder, target)
        if not found:
            return "I looked for %r in %s and did not find it." % (target, folder)
        return "Found %s:\n%s" % (target, "\n".join("  " + f for f in found))
    if kind == "draft":
        path, err = draft_document(target, chore.get("detail") or "",
                                   projects_dir=projects_dir)
        if err:
            return err
        return "Draft written to %s — it is a draft for you to read and send, I never send anything myself." % path
    return "I do not know how to do a %r chore yet." % kind
