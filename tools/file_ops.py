"""Move, copy, delete, rename, re-title and edit the owner's
files in chat (Nov 15, 2026, Stage 2) — "move the report to
the archive folder", "copy the photo to the desktop",
"delete the old list", "rename the draft to final",
"change the title of the notes to Shopping", "in the notes,
change tea to coffee", "undo that".

The doing loop, for every change: resolve the file by name
across her papers (the document-library folders, workbench/,
projects/, runs/), snapshot it BEFORE the change, do the
change, read the result back, and log it — so "undo that"
restores the snapshot and says what came back. A delete
asks first ("Delete X? Say yes to delete it, or no to keep
it.") and only then deletes, still with its snapshot kept.

What it never touches: Wren's own code (the tree itself,
except workbench/ projects/ runs/), system folders, and
folders themselves (files only — a folder is never moved,
copied or deleted by this door). Title and text edits only
run on plain-text documents (.txt, .md); anything else gets
a plain "I can only edit text and markdown so far". The
files switch gates it; master OFF refuse
plainly, never silently.

Name resolution: an exact path wins; a bare name is searched
across the roots. One match runs; several matches ask which
("the first one", "the second one", or the name) and remember
the choice; none says plainly it could not be found.

Stdlib only. Never raises.
"""

import json
import re
import shutil
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

_EDITABLE = (".txt", ".md")
_MOVE_RE = re.compile(r"^move\s+(.+?)\s+(?:to|into)\s+(.+)$", re.I)
_COPY_RE = re.compile(r"^copy\s+(.+?)\s+(?:to|into)\s+(.+)$", re.I)
_DELETE_RE = re.compile(r"^(?:delete|remove)\s+(.+)$", re.I)
_RENAME_RE = re.compile(r"^rename\s+(.+?)\s+to\s+(.+)$", re.I)
_TITLE_RE = re.compile(
    r"^change\s+the\s+title\s+of\s+(.+?)\s+to\s+(.+)$", re.I)
_EDIT_IN_RE = re.compile(
    r"^in\s+(.+?),\s*change\s+(.+?)\s+to\s+(.+)$", re.I)
_EDIT_AFTER_RE = re.compile(
    r"^change\s+(.+?)\s+to\s+(.+?)\s+in\s+(.+)$", re.I)
_UNDO_PHRASES = (
    "undo that", "undo the last file change",
    "undo the last change", "undo it", "undo",
)
_YES = ("yes", "yeah", "yep", "yes please", "delete it",
        "go ahead", "do it")
_NO = ("no", "nope", "no thanks", "don't delete it",
       "dont delete it", "keep it")
_PICK_RE = re.compile(
    r"^(?:the\s+)?(first|second|third|fourth|fifth)\s+one\s*$",
    re.I)
_PICK_NUM_RE = re.compile(r"^(\d+)\s*$")
_PICK_WORDS = ("first", "second", "third", "fourth", "fifth")

# System folders, never touched. Windows entries are matched
# by drive-letter prefix; POSIX entries by absolute prefix.
_WIN_SYSTEM = ("C:\\Windows", "C:\\Program Files",
               "C:\\Program Files (x86)", "C:\\ProgramData")
_POSIX_SYSTEM = ("/usr", "/etc", "/bin", "/sbin", "/lib",
                 "/lib64", "/boot", "/proc", "/sys", "/var",
                 "/opt", "/srv")


def _paths(base=None):
    """(backups dir, log file, pending file) for a base.
    Never raises."""
    root = Path(base) if base else BASE
    self_dir = root / "self"
    return (self_dir / "file_ops_backups",
            self_dir / "file_ops_log.json",
            self_dir / "file_ops_pending.json")


def _roots(base=None):
    """The folders a bare file name is searched in: the
    document-library folders, then workbench/, projects/,
    runs/ under the tree. Never raises."""
    roots = []
    try:
        root = Path(base) if base else BASE
        try:
            from tools import document_library as _lib
            cfg = _lib.load_config(
                path=root / "self" / "library.json")
            for f in cfg.get("folders") or []:
                roots.append(Path(f))
        except Exception:
            pass
        for sub in ("workbench", "projects", "runs"):
            roots.append(root / sub)
    except Exception:
        pass
    out = []
    for r in roots:
        try:
            rp = Path(r)
            if rp not in out:
                out.append(rp)
        except Exception:
            pass
    return out


def _is_denied(path, base=None):
    """True when a path must never be touched: inside the
    Wren tree outside workbench/projects/runs, or inside a
    system folder. Never raises."""
    try:
        root = Path(base) if base else BASE
        p = Path(path)
        try:
            rp = p.resolve()
        except Exception:
            rp = p.absolute()
        # Inside the tree: only workbench/, projects/, runs/.
        try:
            rel = rp.relative_to(root.resolve())
        except Exception:
            rel = None
        if rel is not None:
            first = rel.parts[0] if rel.parts else ""
            if first not in ("workbench", "projects", "runs"):
                return True
        text = str(rp)
        low = text.lower().replace("/", "\\")
        for sys_dir in _WIN_SYSTEM:
            if low.startswith(sys_dir.lower() + "\\") \
                    or low == sys_dir.lower():
                return True
        for sys_dir in _POSIX_SYSTEM:
            if text == sys_dir or text.startswith(sys_dir + "/"):
                return True
        return False
    except Exception:
        return True


def _strip_article(name):
    """"the report.txt" -> "report.txt". Only for bare names
    (a path with a separator is left alone). Never raises."""
    try:
        name = (name or "").strip()
        if "/" in name or "\\" in name:
            return name
        low = name.lower()
        for art in ("the ", "a ", "an "):
            if low.startswith(art):
                return name[len(art):].strip()
        return name
    except Exception:
        return name


def _clean_folder_name(name):
    """\"the archive folder\" -> "archive". Never raises."""
    try:
        name = _strip_article(name)
        low = name.lower()
        if low.endswith(" folder"):
            name = name[:-len(" folder")].strip()
        return name
    except Exception:
        return name


def _find_file(name, base=None):
    """[Path] matches for a file name across the roots, or
    the resolved path itself when the name is a path. Never
    raises."""
    try:
        name = (name or "").strip().strip("\"'")
        if not name:
            return []
        p = Path(name)
        if p.is_absolute() or len(p.parts) > 1:
            if _is_denied(p, base=base):
                return []
            return [p] if p.is_file() else []
        roots = _roots(base=base)
        found = []
        for root in roots:
            direct = root / name
            if direct.is_file() and direct not in found:
                found.append(direct)
        if found:
            return found
        # A bare name in a subfolder ("notes.txt" under
        # projects/<folder>/) — the direct check only looks at
        # the top of each root, so it was invisible. A bare stem
        # ("report") matches any extension. An exact filename
        # match anywhere under a root counts too; several matches
        # are returned and the caller asks which one (never a
        # guess). Exact matches come first.
        exact = []
        stem = []
        for root in roots:
            try:
                if not root.is_dir():
                    continue
                for cand in sorted(root.rglob("*")):
                    if not cand.is_file():
                        continue
                    if cand.name == name:
                        if cand not in exact:
                            exact.append(cand)
                    elif cand.stem == name:
                        if cand not in stem and cand not in exact:
                            stem.append(cand)
                    if len(exact) + len(stem) >= 20:
                        break
            except Exception:
                continue
            if len(exact) + len(stem) >= 20:
                break
        return exact + stem
    except Exception:
        return []


def _find_folder(name, base=None):
    """[Path] matches for a folder name across the roots.
    Never raises."""
    try:
        name = (name or "").strip().strip("\"'")
        if not name:
            return []
        p = Path(name)
        if p.is_absolute() or len(p.parts) > 1:
            if _is_denied(p, base=base):
                return []
            return [p] if p.is_dir() else []
        roots = _roots(base=base)
        found = []
        for root in roots:
            # The root itself can be the folder ("the archive
            # folder" when archive/ is a library folder).
            if root.name == name and root.is_dir() \
                    and root not in found:
                found.append(root)
            direct = root / name
            if direct.is_dir() and direct not in found:
                found.append(direct)
        if found:
            return found
        for root in roots:
            try:
                if not root.is_dir():
                    continue
                for cand in sorted(root.rglob("*")):
                    if cand.is_dir() and cand.name == name \
                            and cand not in found:
                        found.append(cand)
                    if len(found) >= 20:
                        break
            except Exception:
                continue
            if len(found) >= 20:
                break
        return found
    except Exception:
        return []


def _snapshot(path, base=None):
    """Copy a file into the backups dir before a change.
    Returns the backup Path, or None. Never raises."""
    try:
        backups, _log, _pend = _paths(base)
        backups.mkdir(parents=True, exist_ok=True)
        stamp = "%d-%s" % (int(time.time() * 1000),
                           Path(path).name)
        dest = backups / stamp
        shutil.copyfile(str(path), str(dest))
        return dest
    except Exception:
        return None


def _load_json(path, default):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, type(default)) else default
    except Exception:
        return default


def _save_json(path, data):
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2),
                       encoding="utf-8")
        tmp.replace(p)
        return True
    except Exception:
        return False


def _log(op, src, dst, backup, base=None):
    """Record one change for undo. Never raises."""
    try:
        _backups, log_path, _pend = _paths(base)
        rows = _load_json(log_path, [])
        rows.append({"op": op, "src": str(src),
                     "dst": str(dst) if dst else "",
                     "backup": str(backup) if backup else "",
                     "at": time.time()})
        _save_json(log_path, rows)
    except Exception:
        pass


def _undo_last(base=None):
    """Undo the last logged change. Returns the reply.
    Never raises."""
    try:
        _backups, log_path, _pend = _paths(base)
        rows = _load_json(log_path, [])
        if not rows:
            return ("Nothing to undo — no file change has been "
                    "made yet.")
        entry = rows[-1]
        op = entry.get("op") or ""
        src = Path(entry.get("src") or "")
        dst = Path(entry.get("dst") or "") \
            if entry.get("dst") else None
        backup = Path(entry.get("backup") or "") \
            if entry.get("backup") else None
        name = src.name or "that file"
        if op == "copy":
            # Undo a copy removes the copy.
            if dst is not None and dst.is_file():
                dst.unlink()
                rows.pop()
                _save_json(log_path, rows)
                return ("Undid it — %s is gone again."
                        % dst.name)
            rows.pop()
            _save_json(log_path, rows)
            return ("Undid it — the copy was already gone.")
        if backup is None or not backup.is_file():
            rows.pop()
            _save_json(log_path, rows)
            return ("I can't undo that — the backup of %s is "
                    "gone." % name)
        if op in ("move", "rename"):
            # The file sits at dst now; move it back, then
            # restore the snapshot over it.
            if dst is not None and dst.is_file():
                dst.unlink()
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(str(backup), str(src))
        elif op in ("delete", "title", "edit"):
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(str(backup), str(src))
        else:
            return ("I don't know how to undo that change — "
                    "nothing was undone.")
        rows.pop()
        _save_json(log_path, rows)
        return ("Undid it — %s is back how it was." % name)
    except Exception:
        return ("I could not undo that — nothing was undone.")


def _set_pending(data, base=None):
    _backups, _log, pend = _paths(base)
    return _save_json(pend, data or {})


def _get_pending(base=None):
    _backups, _log, pend = _paths(base)
    data = _load_json(pend, {})
    return data if isinstance(data, dict) and data else None


def _clear_pending(base=None):
    _backups, _log, pend = _paths(base)
    try:
        Path(pend).unlink(missing_ok=True)
    except Exception:
        pass


def _ask_which(name, matches, op, dest, base=None):
    """Ask which of several matches she means, and remember
    the choice. Returns the reply. Never raises."""
    try:
        shown = matches[:5]
        _set_pending({"kind": "choose", "op": op,
                      "dest": dest or "",
                      "options": [str(m) for m in shown]},
                     base=base)
        lines = ["I found %d files called %r — which one?"
                 % (len(matches), name)]
        for i, m in enumerate(shown, 1):
            lines.append("%d. %s" % (i, m))
        if len(matches) > 5:
            lines.append("...and %d more — say the full path "
                         "for one of those." % (len(matches) - 5))
        lines.append("Say 'the first one', 'the second one', "
                     "or the number.")
        return "\n".join(lines)
    except Exception:
        return None


def _list_matches(name, matches):
    """The plain "which one?" text, with no pending stored —
    for rename/title/edit, where the rest of the turn cannot
    be finished from a pick alone. Never raises."""
    try:
        shown = matches[:5]
        lines = ["I found %d files called %r — which one?"
                 % (len(matches), name)]
        for i, m in enumerate(shown, 1):
            lines.append("%d. %s" % (i, m))
        if len(matches) > 5:
            lines.append("...and %d more." % (len(matches) - 5))
        lines.append("Say the full path of the one you mean.")
        return "\n".join(lines)
    except Exception:
        return None


def _denied_reply(name, base=None):
    """The plain refusal when a name is a path Wren must
    never touch (its own code, a system file), or None.
    Never raises."""
    try:
        name = (name or "").strip().strip("\"'")
        p = Path(name)
        if not (p.is_absolute() or len(p.parts) > 1):
            return None
        if not _is_denied(p, base=base):
            return None
        return ("I won't touch that — it's Wren's own code, or "
                "a system file. Nothing was changed.")
    except Exception:
        return None


def _resolve_one(name, base=None):
    """(Path|None, reply|None, matches): the one file a name
    means, or a plain not-found reply, or (None, None,
    matches) when there are several — the caller asks which.
    Never raises."""
    try:
        matches = _find_file(name, base=base)
        if not matches:
            denied = _denied_reply(name, base=base)
            if denied is not None:
                return None, denied, []
            return None, ("I couldn't find a file called %r — "
                          "nothing was changed." % name), []
        if len(matches) == 1:
            return matches[0], None, matches
        return None, None, matches
    except Exception:
        return None, None, []


def _read_text(path):
    """(text|None, error|None). Never raises."""
    try:
        return Path(path).read_text(encoding="utf-8"), None
    except Exception as e:
        return None, ("I couldn't read %s as text (%s)."
                      % (Path(path).name, e.__class__.__name__))


def _write_text(path, text):
    """True when the write landed. Never raises."""
    try:
        Path(path).write_text(text, encoding="utf-8")
        return True
    except Exception:
        return False


def _do_move(src, dest_folder, base=None):
    """Move one file; returns the reply. Never raises."""
    try:
        dest_folder = _clean_folder_name(dest_folder)
        folders = _find_folder(dest_folder, base=base)
        if not folders:
            return ("There's no folder called %r — nothing was "
                    "moved." % dest_folder)
        if len(folders) > 1:
            return _ask_which(dest_folder, folders, "move",
                              str(src), base=base)
        dest = folders[0] / src.name
        if dest.resolve() == src.resolve():
            return ("%s is already in %s."
                    % (src.name, folders[0].name))
        if dest.exists():
            return ("%s already has a file called %s — say "
                    "what to do with that one first."
                    % (folders[0].name, src.name))
        backup = _snapshot(src, base=base)
        shutil.move(str(src), str(dest))
        if not dest.is_file() or src.exists():
            return ("The move didn't land — %s is still where "
                    "it was." % src.name)
        _log("move", src, dest, backup, base=base)
        return ("Moved %s to %s." % (src.name, folders[0].name))
    except Exception:
        return ("I couldn't move %s — nothing was moved."
                % src.name)


def _do_copy(src, dest_folder, base=None):
    """Copy one file; returns the reply. Never raises."""
    try:
        dest_folder = _clean_folder_name(dest_folder)
        folders = _find_folder(dest_folder, base=base)
        if not folders:
            return ("There's no folder called %r — nothing was "
                    "copied." % dest_folder)
        if len(folders) > 1:
            return _ask_which(dest_folder, folders, "copy",
                              str(src), base=base)
        dest = folders[0] / src.name
        if dest.resolve() == src.resolve():
            return ("%s is already in %s — nothing to copy."
                    % (src.name, folders[0].name))
        backup = None
        if dest.exists():
            backup = _snapshot(dest, base=base)
        shutil.copyfile(str(src), str(dest))
        if not dest.is_file():
            return ("The copy didn't land — nothing was copied.")
        _log("copy", src, dest, backup, base=base)
        return ("Copied %s to %s." % (src.name, folders[0].name))
    except Exception:
        return ("I couldn't copy %s — nothing was copied."
                % src.name)


def _do_title(path, new_title, base=None):
    """Change a document's title line; returns the reply.
    Never raises."""
    try:
        suffix = Path(path).suffix.lower()
        if suffix not in _EDITABLE:
            return ("I can only change the title of plain-text "
                    "documents — text and markdown — so far. %s "
                    "is a %s file." % (Path(path).name,
                                       suffix or "file"))
        text, err = _read_text(path)
        if err:
            return err
        lines = text.split("\n")
        idx = None
        for i, line in enumerate(lines):
            if not line.strip():
                continue
            idx = i
            break
        if idx is None:
            return ("%s has no title line to change — it's "
                    "empty." % Path(path).name)
        old = lines[idx]
        if suffix == ".md" and old.lstrip().startswith("#"):
            prefix = old[:len(old) - len(old.lstrip())]
            hashes = old.lstrip().split(" ")[0]
            new_line = "%s%s %s" % (prefix, hashes, new_title)
        else:
            new_line = new_title
        if old.strip() == new_line.strip():
            return ("That's already the title of %s."
                    % Path(path).name)
        backup = _snapshot(path, base=base)
        lines[idx] = new_line
        if not _write_text(path, "\n".join(lines)):
            return ("I couldn't write the new title — nothing "
                    "was changed.")
        check, _e = _read_text(path)
        if check is None or new_title not in check:
            return ("The title change didn't land — nothing "
                    "was changed.")
        _log("title", path, None, backup, base=base)
        return ("Changed the title of %s to %r."
                % (Path(path).name, new_title))
    except Exception:
        return ("I couldn't change that title — nothing was "
                "changed.")


def _do_edit(path, old, new, base=None):
    """Replace a phrase in a plain-text document; returns
    the reply. Never raises."""
    try:
        suffix = Path(path).suffix.lower()
        if suffix not in _EDITABLE:
            return ("I can only edit plain-text documents — "
                    "text and markdown — so far. %s is a %s "
                    "file." % (Path(path).name, suffix or "file"))
        text, err = _read_text(path)
        if err:
            return err
        count = text.count(old)
        if count == 0:
            return ("I couldn't find %r in %s — nothing was "
                    "changed." % (old, Path(path).name))
        backup = _snapshot(path, base=base)
        if not _write_text(path, text.replace(old, new)):
            return ("I couldn't write the change — nothing "
                    "was changed.")
        check, _e = _read_text(path)
        if check is None or check.count(new) < count:
            return ("The change didn't land — nothing was "
                    "changed.")
        _log("edit", path, None, backup, base=base)
        return ("Changed %d place%s in %s."
                % (count, "" if count == 1 else "s",
                   Path(path).name))
    except Exception:
        return ("I couldn't change that — nothing was changed.")


def handle_chat_turn(text, switches=None, base=None):
    """A file-ops turn in chat. Returns the reply string, or
    None when the turn is not one. Never raises."""
    try:
        from tools import phrase_match as _pm
        sw = dict(switches or {})
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        low = stripped.lower()
        # A pending delete or a pending choice answers first.
        pend = _get_pending(base=base)
        if pend is not None:
            kind = pend.get("kind") or ""
            if kind == "delete":
                if _pm.match_exact(stripped, _YES):
                    path = Path(pend.get("path") or "")
                    _clear_pending(base=base)
                    if not path.is_file():
                        return ("That file is already gone.")
                    backup = _snapshot(path, base=base)
                    path.unlink()
                    if path.exists():
                        return ("The delete didn't land — %s is "
                                "still there." % path.name)
                    _log("delete", path, None, backup, base=base)
                    return ("Deleted %s. Say 'undo that' if you "
                            "want it back." % path.name)
                if _pm.match_exact(stripped, _NO):
                    _clear_pending(base=base)
                    return ("Kept it — nothing was deleted.")
                _clear_pending(base=base)
                # Not an answer — carry on as a new turn.
            elif kind == "choose":
                options = [Path(o) for o in
                           (pend.get("options") or [])
                           if o]
                pick = None
                m = _PICK_RE.match(stripped)
                if m:
                    idx = _PICK_WORDS.index(m.group(1).lower())
                    if idx < len(options):
                        pick = options[idx]
                if pick is None:
                    m = _PICK_NUM_RE.match(stripped)
                    if m:
                        idx = int(m.group(1)) - 1
                        if 0 <= idx < len(options):
                            pick = options[idx]
                if pick is None:
                    for opt in options:
                        if opt.name.lower() == low or \
                                str(opt).lower() == low:
                            pick = opt
                            break
                if pick is not None:
                    op = pend.get("op") or ""
                    dest = pend.get("dest") or ""
                    _clear_pending(base=base)
                    if op == "move" and dest:
                        return _do_move(pick, dest, base=base)
                    if op == "copy" and dest:
                        return _do_copy(pick, dest, base=base)
                    if op == "delete":
                        _set_pending(
                            {"kind": "delete",
                             "path": str(pick)}, base=base)
                        return ("Delete %s? Say yes to delete "
                                "it, or no to keep it." % pick.name)
                    return "Picked %s." % pick.name
                _clear_pending(base=base)
                # Not a pick — carry on as a new turn.
        # Undo.
        if _pm.match_exact(stripped, _UNDO_PHRASES):
            return _undo_last(base=base)
        # The gates: master OFF / files OFF
        # refuse plainly — a mutating turn never falls
        # through to the brain to be guessed at.
        if sw.get("master") is False:
            m = _MOVE_RE.match(stripped) or \
                _COPY_RE.match(stripped) or \
                _DELETE_RE.match(stripped) or \
                _RENAME_RE.match(stripped) or \
                _TITLE_RE.match(stripped) or \
                _EDIT_IN_RE.match(stripped) or \
                _EDIT_AFTER_RE.match(stripped)
            if m:
                return ("I can't change files right now — "
                        "the master switch is off.")
            return None
        if sw.get("files") is False:
            m = _MOVE_RE.match(stripped) or \
                _COPY_RE.match(stripped) or \
                _DELETE_RE.match(stripped) or \
                _RENAME_RE.match(stripped) or \
                _TITLE_RE.match(stripped) or \
                _EDIT_IN_RE.match(stripped) or \
                _EDIT_AFTER_RE.match(stripped)
            if m:
                return ("The files switch is OFF, so I cannot " "change files right now. Turn the Files switch on in the Switches tab to change files.")
            return None
        # Move / copy.
        for regex, fn, op in ((_MOVE_RE, _do_move, "move"),
                              (_COPY_RE, _do_copy, "copy")):
            m = regex.match(stripped)
            if m and not _pm.negated_before(stripped, m.start()):
                src_name = _strip_article(m.group(1))
                dest_name = m.group(2).strip()
                if not src_name or not dest_name:
                    return None
                src, reply, matches = _resolve_one(
                    src_name, base=base)
                if reply is not None:
                    return reply
                if src is None:
                    return _ask_which(src_name, matches, op,
                                      dest_name, base=base)
                return fn(src, dest_name, base=base)
        # Delete — asks first, never deletes on the ask.
        m = _DELETE_RE.match(stripped)
        if m and not _pm.negated_before(stripped, m.start()):
            name = _strip_article(m.group(1))
            if not name:
                return None
            matches = _find_file(name, base=base)
            if not matches:
                denied = _denied_reply(name, base=base)
                if denied is not None:
                    return denied
                return ("I couldn't find a file called %r — "
                        "nothing was deleted." % name)
            if len(matches) > 1:
                return _ask_which(name, matches, "delete", "",
                                  base=base)
            path = matches[0]
            _set_pending({"kind": "delete",
                          "path": str(path)}, base=base)
            return ("Delete %s? Say yes to delete it, or no "
                    "to keep it." % path.name)
        # Rename.
        m = _RENAME_RE.match(stripped)
        if m and not _pm.negated_before(stripped, m.start()):
            src_name = _strip_article(m.group(1))
            new_name = m.group(2).strip()
            if not src_name or not new_name:
                return None
            src, reply, matches = _resolve_one(src_name, base=base)
            if reply is not None:
                return reply
            if src is None:
                return _list_matches(src_name, matches)
            if "/" in new_name or "\\" in new_name:
                return ("A new name can't hold a folder — say "
                        "the name on its own.")
            dest = src.parent / new_name
            if dest.exists():
                return ("There's already a file called %r here."
                        % new_name)
            backup = _snapshot(src, base=base)
            shutil.move(str(src), str(dest))
            if not dest.is_file() or src.exists():
                return ("The rename didn't land — nothing was "
                        "renamed.")
            _log("rename", src, dest, backup, base=base)
            return ("Renamed %s to %s."
                    % (src.name, new_name))
        # Title.
        m = _TITLE_RE.match(stripped)
        if m and not _pm.negated_before(stripped, m.start()):
            name = _strip_article(m.group(1))
            new_title = m.group(2).strip()
            if not name or not new_title:
                return None
            src, reply, matches = _resolve_one(name, base=base)
            if reply is not None:
                return reply
            if src is None:
                return _list_matches(name, matches)
            return _do_title(src, new_title, base=base)
        # Edit: "in X, change A to B" / "change A to B in X".
        m = _EDIT_IN_RE.match(stripped)
        if m and not _pm.negated_before(stripped, m.start()):
            name = _strip_article(m.group(1))
            old, new = m.group(2).strip(), m.group(3).strip()
            if not name or not old:
                return None
            src, reply, matches = _resolve_one(name, base=base)
            if reply is not None:
                return reply
            if src is None:
                return _list_matches(name, matches)
            return _do_edit(src, old, new, base=base)
        m = _EDIT_AFTER_RE.match(stripped)
        if m and not _pm.negated_before(stripped, m.start()):
            old, new = m.group(1).strip(), m.group(2).strip()
            name = _strip_article(m.group(3))
            if not name or not old:
                return None
            src, reply, matches = _resolve_one(name, base=base)
            if reply is not None:
                return reply
            if src is None:
                return _list_matches(name, matches)
            return _do_edit(src, old, new, base=base)
        return None
    except Exception:
        return None
