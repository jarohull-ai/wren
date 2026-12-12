"""Plain-file project notes and tasks for the GUI.

A project is a folder under projects/. Next to the files the
tools already write there, the GUI keeps two plain files the
owner can read and edit by hand in any text editor:

- ``notes.md`` — free-form notes about the project.
- ``tasks.md`` — one task per line, ``- [ ]`` for open and
  ``- [x]`` for done. No other format is written; lines that are
  not tasks are kept as-is when the file is read back, and only
  task lines are changed by toggling.

No sync, no cloud, no invented data: these files live in the
project folder on this machine and nowhere else. Writes are
atomic (through tools/safe_io), so a failed save leaves the old
file intact and says so plainly.
"""

from pathlib import Path

NOTES_FILE = "notes.md"
TASKS_FILE = "tasks.md"

IMAGE_SUFFIXES = {".svg", ".png", ".jpg", ".jpeg", ".gif", ".bmp"}

# Files the viewer can show as plain text. Anything else (a
# capture file, a KiCad flowgraph, a sound file) is offered for
# opening in the system viewer instead of being guessed at.
TEXT_SUFFIXES = {".md", ".txt", ".csv", ".json", ".kicad_sch",
                 ".netlist", ".scad", ".grc", ".log"}


def list_projects(projects_dir):
    """Projects (folders) first, then loose files, each sorted by
    name. Returns [{"name", "path", "kind"}] with kind "project"
    for a folder and "file" for a loose file."""
    d = Path(projects_dir)
    if not d.is_dir():
        return []
    folders, files = [], []
    try:
        entries = sorted(d.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []
    for p in entries:
        if p.is_dir():
            folders.append({"name": p.name, "path": str(p),
                            "kind": "project"})
        elif p.is_file():
            files.append({"name": p.name, "path": str(p),
                          "kind": "file"})
    return folders + files


def list_project_files(project_dir):
    """Every file inside one project folder, sorted by name."""
    d = Path(project_dir)
    if not d.is_dir():
        return []
    try:
        return sorted((str(p) for p in d.iterdir() if p.is_file()),
                      key=lambda s: s.lower())
    except OSError:
        return []


def list_images(projects_dir):
    """Every image file under projects/, recursive, sorted."""
    d = Path(projects_dir)
    if not d.is_dir():
        return []
    found = []
    try:
        for p in sorted(d.rglob("*"), key=lambda p: str(p).lower()):
            if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES:
                found.append(str(p))
    except OSError:
        return found
    return found


def read_notes(project_dir):
    """The project's notes text, or "" when there are none yet.
    An unreadable file returns "" — the editor starts empty and
    saving overwrites it only when the owner saves."""
    try:
        return Path(project_dir, NOTES_FILE).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def save_notes(project_dir, text):
    """Save notes.md atomically. Returns (ok, message)."""
    from tools import safe_io
    path = Path(project_dir, NOTES_FILE)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        safe_io.atomic_write(path, text or "")
    except OSError as e:
        return False, ("I could not save those notes (%s) — the old "
                       "notes file is unchanged." % e)
    return True, "Notes saved."


def _parse_tasks_text(text):
    """Parse tasks.md text into (tasks, other_lines): tasks are
    {"text", "done"} dicts in file order; other_lines are the
    non-task lines, kept so a hand-edited file is not mangled."""
    tasks, other = [], []
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("- [ ] "):
            tasks.append({"text": stripped[6:], "done": False})
        elif stripped.startswith("- [x] ") or stripped.startswith("- [X] "):
            tasks.append({"text": stripped[6:], "done": True})
        elif stripped in ("- [ ]", "- [x]", "- [X]"):
            tasks.append({"text": "", "done": stripped != "- [ ]"})
        else:
            other.append(line)
    return tasks, other


def read_tasks(project_dir):
    """The project's task list, in file order. An unreadable or
    missing file is an empty list, not an error."""
    try:
        text = Path(project_dir, TASKS_FILE).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    tasks, _other = _parse_tasks_text(text)
    return tasks


def _is_task_line(line):
    """True when a line is a task line, by the same rule
    _parse_tasks_text uses — so a save replaces exactly the
    lines a read counts as tasks, and every other line is
    kept verbatim, in place."""
    stripped = line.strip()
    return (stripped.startswith("- [ ] ")
            or stripped.startswith("- [x] ")
            or stripped.startswith("- [X] ")
            or stripped in ("- [ ]", "- [x]", "- [X]"))


def save_tasks(project_dir, tasks):
    """Write the task list atomically. Returns (ok, message).

    Non-task lines (headings, notes, indented steps) are kept
    verbatim, in place: the existing file is walked and each
    task line is replaced in order by the new list (keeping
    that line's own indent, so an indented step stays a
    step); new tasks append at the end. A toggle or an add
    never drops a hand-written line from the file."""
    from tools import safe_io
    path = Path(project_dir, TASKS_FILE)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            existing = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            existing = ""
        remaining = list(tasks or [])
        lines = []
        for line in existing.splitlines():
            if _is_task_line(line):
                if not remaining:
                    continue
                task = remaining.pop(0)
                indent = line[:len(line) - len(line.lstrip())]
                lines.append("%s- [x] %s" % (indent, task["text"])
                             if task.get("done")
                             else "%s- [ ] %s" % (indent, task["text"]))
            else:
                lines.append(line)
        for task in remaining:
            lines.append("- [x] %s" % task["text"] if task.get("done")
                         else "- [ ] %s" % task["text"])
        safe_io.atomic_write(path, "\n".join(lines)
                             + ("\n" if lines else ""))
    except OSError as e:
        return False, ("I could not save that task list (%s) — the "
                       "old file is unchanged." % e)
    return True, "Tasks saved."


def add_task(project_dir, text):
    """Append one open task. Returns (ok, message, tasks)."""
    text = (text or "").strip()
    if not text:
        return False, "Write the task first — an empty task was not added.", read_tasks(project_dir)
    tasks = read_tasks(project_dir)
    tasks.append({"text": text, "done": False})
    ok, msg = save_tasks(project_dir, tasks)
    return ok, msg, tasks


def toggle_task(project_dir, index):
    """Flip one task between open and done. Returns
    (ok, message, tasks). An out-of-range index changes nothing."""
    tasks = read_tasks(project_dir)
    if index < 0 or index >= len(tasks):
        return False, "That task is not on the list any more.", tasks
    tasks[index]["done"] = not tasks[index]["done"]
    ok, msg = save_tasks(project_dir, tasks)
    return ok, msg, tasks


def read_text_file(path, max_chars=200000):
    """Read a file as plain text for the viewer. Returns
    (ok, text_or_reason). Binary-looking content and oversized
    files are refused plainly instead of being shown mangled."""
    try:
        raw = Path(path).read_bytes()
    except OSError as e:
        return False, "I could not read that file (%s)." % e
    if len(raw) > max_chars:
        return False, ("That file is too big to show here "
                       "(%d characters) — open it in the system "
                       "viewer instead." % len(raw))
    if b"\x00" in raw[:8192]:
        return False, ("That file does not look like text — open it "
                       "in the system viewer instead.")
    try:
        return True, raw.decode("utf-8")
    except UnicodeDecodeError:
        return False, ("That file is not plain UTF-8 text — open it "
                       "in the system viewer instead.")
