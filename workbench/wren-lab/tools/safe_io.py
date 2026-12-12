"""Small shared helpers for graceful failure (no personal names).

Two jobs, used by every module that reads or writes a plain JSON
file:

- atomic_write(): write a temp file in the same directory, then
  replace the real file. A failed write never leaves a half-written
  file behind and never touches the previous good file.
- quarantine_corrupt(): move an unreadable file aside as
  "<name>.corrupt-<date>" (with a counter when one already exists)
  so nothing is destroyed and nothing is lost silently.

Both are best-effort about their own failures and never raise for
a quarantine that cannot happen — the caller decides what to do
about the original problem. Stdlib only.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path


def atomic_write(path, text, encoding="utf-8"):
    """Write ``text`` to ``path`` atomically (temp file + replace).

    Raises OSError when the write or the replace fails. On failure
    the temp file is removed when possible and the previous file,
    when there was one, is left exactly as it was.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding=encoding) as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def atomic_write_json(path, data):
    """Write ``data`` as indented JSON, atomically (see atomic_write)."""
    import json

    atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def quarantine_corrupt(path):
    """Move an unreadable file aside as "<name>.corrupt-<date>".

    Returns the new path, or None when the file could not be moved
    (missing, or the move itself failed). The original file is
    never deleted outright.
    """
    path = Path(path)
    if not path.exists():
        return None
    stamp = date.today().isoformat()
    dest = path.with_name("%s.corrupt-%s" % (path.name, stamp))
    n = 2
    while dest.exists():
        dest = path.with_name(
            "%s.corrupt-%s-%d" % (path.name, stamp, n))
        n += 1
    try:
        os.replace(path, dest)
    except OSError:
        return None
    return dest


def corrupt_note(path, kept_as):
    """One plain line describing an unreadable file (bar 3 wording)."""
    if kept_as is not None:
        return (
            "I could not read %s, so I am starting from an empty one. "
            "The unreadable file was kept as %s — nothing was deleted."
            % (path, kept_as)
        )
    return (
        "I could not read %s, so I am starting from an empty one. "
        "I could not move the unreadable file aside, so it is still "
        "there — nothing was deleted." % path
    )
