"""Tasks in chat (Phase 2 live test, Nov 21, 2026) — the Tasks
screen's own list, from a typed turn.

"Add a task: buy milk" and "What is on my task list?" had no
deterministic handler at all: no do-channel action adds a task,
and no chat rule lists them. The add turn fell to the brain
(which cannot write tasks.md — the task was never added), and
the list question was claimed by the feature-help door, which
answered it with how-to steps instead of the list. Both are
answered here, deterministically, before the do-channel ever
sees the turn — the same shape as the agenda door
(tools/agenda.py): forgiving matching (politeness stripped, a
negation before the verb refuses it), plain replies, never
raises.

Project: a project named in the turn wins ("add buy plywood
to the chicken-coop task list"); otherwise the task goes on
the PERSONAL list — chat is the owner's personal channel, and
the reply always names the project it used, so a task never
silently lands somewhere unexpected. A day ask ("what's on my
list today", "run my tasks for today") is NOT claimed here —
those belong to the day door, and any turn carrying "today"
or "for the day" falls through untouched.
"""

import re

_TASKS_ADD_RES = (
    # "add a task: buy milk" / "add task buy milk" — the item
    # may be empty ("Add a task:"), which asks what to put on
    # the list instead of matching nothing.
    re.compile(r"\badd\s+(?:a\s+)?task\s*:?\s*(.*)$", re.I),
    # "add buy milk to my task list" / "... to the chicken-coop
    # task list" / "... to my personal tasks"
    re.compile(
        r"\badd\s+(.+?)\s+to\s+(?:my|the)\s+"
        r"(?:([A-Za-z0-9 _\-]+?)\s+)?task\s*list\b", re.I),
    re.compile(
        r"\badd\s+(.+?)\s+to\s+my\s+"
        r"([A-Za-z0-9 _\-]+?)\s+tasks\b", re.I),
    # "add buy milk to my tasks"
    re.compile(r"\badd\s+(.+?)\s+to\s+my\s+tasks\b", re.I),
)

_TASKS_LIST_RES = (
    re.compile(
        r"\bwhat(?:'s| is| are)\s+on\s+(?:my|the)\s+"
        r"(?:([A-Za-z0-9 _\-]+?)\s+)?task\s*list\b", re.I),
    re.compile(
        r"\bwhat(?:'s| is)\s+in\s+(?:my|the)\s+"
        r"(?:([A-Za-z0-9 _\-]+?)\s+)?task\s*list\b", re.I),
    re.compile(r"\b(?:list|show)\s+my\s+tasks\b", re.I),
    re.compile(
        r"\b(?:list|show)\s+the\s+"
        r"([A-Za-z0-9 _\-]+?)\s+task\s*list\b", re.I),
)

_TASKS_DONE_RES = (
    re.compile(r"\btask\s+(\d+)\s+(?:is\s+)?done\b", re.I),
    re.compile(r"\bmark\s+task\s+(\d+)\s+done\b", re.I),
)

_DAY_WORDS_RE = re.compile(r"\btoday\b|\bfor the day\b", re.I)

_DEFAULT_PROJECT = "personal"


def _projects_dir(base):
    from pathlib import Path
    return Path(base) / "projects" if base else None


def _known_projects(base):
    """Slugs of the project folders on disk, plus the personal
    default. Never raises; an unreadable folder is no projects."""
    try:
        pdir = _projects_dir(base)
        if pdir is None or not pdir.is_dir():
            return [_DEFAULT_PROJECT]
        names = [p.name for p in pdir.iterdir() if p.is_dir()]
        if _DEFAULT_PROJECT not in names:
            names.append(_DEFAULT_PROJECT)
        return sorted(names)
    except Exception:
        return [_DEFAULT_PROJECT]


def _match_project(raw, base):
    """The project named in ``raw``, or None. A slug matches
    with spaces, hyphens and underscores interchangeable
    ("chicken coop" is chicken-coop). Never raises."""
    try:
        low = " ".join((raw or "").lower().split())
        low = low.replace("-", " ").replace("_", " ")
        for slug in _known_projects(base):
            norm = slug.lower().replace("_", " ").replace("-", " ")
            if norm and norm in low:
                return slug
        return None
    except Exception:
        return None


def _project_label(project):
    return project.replace("_", " ").replace("-", " ")


def _list_reply(project, base):
    from tools import tasks as _tasks
    pdir = _projects_dir(base)
    path = _tasks.tasks_path(project, projects_dir=pdir)
    parsed = _tasks.parse_tasks(path)
    tasks = parsed.get("tasks") or []
    open_tasks = [t for t in tasks if t.get("status") == "open"]
    label = _project_label(project)
    if not open_tasks:
        done = len([t for t in tasks if t.get("status") == "done"])
        if done:
            return ("Nothing open on your %s list — %d done."
                    % (label, done))
        return "No tasks on your %s list yet." % label
    lines = ["On your %s list:" % label]
    for i, t in enumerate(open_tasks):
        lines.append("%d. [ ] %s" % (i, t.get("text") or ""))
    return "\n".join(lines)


def handle_chat_turn(text, switches=None, base=None):
    """A tasks ask in chat: "add a task: X" adds it, "what is
    on my task list?" lists it, "task 2 is done" marks it done.
    Returns the plain reply, or None when the turn is not a
    tasks ask. Never raises."""
    try:
        from tools import phrase_match as _pm
        from tools import tasks as _tasks
        if base is None:
            # No base passed means the live tree: the GUI calls
            # chat_turn with no paths, and _tree_base returns
            # None for exactly that (D16 — the door refused
            # base=None, so it never ran in the GUI at all, and
            # every GUI tasks turn fell through to the brain).
            # The agenda door defaults the same way. An explicit
            # base (a test tree) is always honoured, so a test
            # never touches the live list.
            base = _tasks.BASE
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        if _DAY_WORDS_RE.search(stripped):
            return None
        # A help question belongs to the feature-help door
        # ("How do I add a task?" is help, not an add) — it
        # runs first in both chains, but this door must also
        # be safe called on its own.
        from tools import feature_help as _helpmod
        if _helpmod.match_feature_help(stripped) is not None:
            return None
        pdir = _projects_dir(base)
        for pat in _TASKS_DONE_RES:
            m = pat.search(stripped)
            if m and not _pm.negated_before(stripped, m.start()):
                project = _match_project(stripped, base) \
                    or _DEFAULT_PROJECT
                path = _tasks.tasks_path(project, projects_dir=pdir)
                ok, msg, _parsed = _tasks.mark_done(
                    path, int(m.group(1)), note=None)
                if ok:
                    return ("Done — task %s is marked done on your "
                            "%s list." % (m.group(1),
                                          _project_label(project)))
                return msg or ("I could not find task %s."
                               % m.group(1))
        for pat in _TASKS_ADD_RES:
            m = pat.search(stripped)
            if m and not _pm.negated_before(stripped, m.start()):
                item = (m.group(1) or "").strip().strip("\"'")
                named = None
                try:
                    named = m.group(2)
                except IndexError:
                    named = None
                project = None
                if named:
                    project = _match_project(named, base)
                if project is None:
                    project = _match_project(stripped, base)
                if project is None:
                    project = _DEFAULT_PROJECT
                # "add a task to my project" names a destination,
                # not a task — ask what to put on the list
                # instead of filing "to my project" as a task.
                if not item or re.match(
                        r"^to\s+(?:my|the)\b.*\b(?:project|task|list)\b",
                        item, re.I):
                    return "What should I put on the list?"
                ok, msg, _parsed = _tasks.add_task(
                    project, item, projects_dir=pdir)
                if not ok:
                    return msg or "I could not add that task."
                return ("Added to your %s list: %s."
                        % (_project_label(project), item))
        for pat in _TASKS_LIST_RES:
            m = pat.search(stripped)
            if m and not _pm.negated_before(stripped, m.start()):
                named = None
                try:
                    named = m.group(1)
                except IndexError:
                    named = None
                project = None
                if named:
                    project = _match_project(named, base)
                if project is None:
                    project = _match_project(stripped, base)
                if project is None:
                    project = _DEFAULT_PROJECT
                return _list_reply(project, base)
        return None
    except Exception:
        return None
