"""What Wren is doing right now, as facts for the brain
(Wren V40.7, Slice 3, item G).

The user can ask "what are you doing?" or "how much do you
have left to do?" and Wren answers in its OWN words. This
module never writes a sentence for chat: it reads the real
state — running jobs in tools/steps_engine.py, open tasks in
the day's tasks file, what the decider/board last decided,
whether the thinker has a thought due — and supplies it as
FACTS. The brain phrases the answer (see tools/say_it.py,
kind "what_doing"); when idle the facts say "idle" and the
brain chooses the words — never a hard-coded sentence like
"I am just hanging out".

Stdlib only. Never raises: a state that cannot be read reads
as empty, never as an invented activity.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

# "What are you doing?" and its near neighbours — a question
# about RIGHT NOW, not a plan for later ("what are you doing
# tonight" is a plan, not a status ask).
_WHAT_DOING_RES = (
    re.compile(r"\bwhat are you doing\b", re.I),
    re.compile(r"\bwhat'?re you doing\b", re.I),
    re.compile(r"\bwhat are u doing\b", re.I),
    re.compile(r"\bwhat are you up to\b", re.I),
    re.compile(r"\bwhat are you working on\b", re.I),
    re.compile(r"\bhow much (do you have )?left( to do)?\b", re.I),
    re.compile(r"\bhow much (is )?left to do\b", re.I),
    re.compile(r"\bare you (still )?(busy|working on something)\b",
               re.I),
    re.compile(r"\bwhat have you got left\b", re.I),
    re.compile(r"\bhow far along are you\b", re.I),
    re.compile(r"\bwhat'?s left( to do)?\b", re.I),
)

# A "what are you doing" with a later time in it is a plan
# question, not a right-now question — the brain answers it
# from what it knows, not from the activity facts.
_LATER_RE = re.compile(
    r"\btonight\b|\btomorrow\b|\bthis weekend\b|\bnext week\b|"
    r"\blater today\b|\bthis evening\b|\bthis afternoon\b", re.I)

# Open day tasks are capped — the facts stay short, the brain
# does not need the whole list.
MAX_TASKS = 5


def is_what_doing_question(text):
    """True when ``text`` asks what Wren is doing right now,
    or how much it has left to do. A plan for later ("what
    are you doing tonight") is not. Never raises."""
    try:
        text = (text or "").strip()
        if not text:
            return False
        if _LATER_RE.search(text):
            return False
        return any(rx.search(text) for rx in _WHAT_DOING_RES)
    except Exception:
        return False


def _jobs(base, jobs_dir=None):
    """Unfinished jobs, as activity facts. ``jobs_dir`` is a
    test hook; without it the tree's own steps_jobs dir."""
    out = []
    try:
        from tools import steps_engine as _eng
        if jobs_dir is None and base:
            jobs_dir = Path(base) / "self" / "steps_jobs"
        for job in _eng.find_unfinished_jobs(jobs_dir):
            steps = job.get("steps") or []
            done = sum(1 for s in steps
                       if s.get("status") == "done")
            current = next(
                (s for s in steps if s.get("status") == "open"),
                None)
            out.append({
                "task": (job.get("task_text")
                         or job.get("project") or ""),
                "status": job.get("status") or "",
                "done": done,
                "total": len(steps),
                "left": len(steps) - done,
                "current_step": (current or {}).get("text") or "",
            })
    except Exception:
        pass
    return out


def _day_tasks(base):
    """Open tasks in the day's tasks file (the tree's desktop
    folder, like the day door). Capped — the facts stay short."""
    out = []
    try:
        if not base:
            return out
        path = Path(base) / "desktop" / "tasks.md"
        if not path.is_file():
            return out
        from tools import tasks as _tasks
        parsed = _tasks.parse_tasks(path)
        for task in parsed.get("tasks") or []:
            if (task.get("status") or "") == "open":
                out.append({"text": task.get("text") or ""})
            if len(out) >= MAX_TASKS:
                break
    except Exception:
        pass
    return out


def _board_last(base):
    """The board's last decision, in plain words — what the
    decider last did. None when there is no board or no
    decision yet."""
    try:
        from tools import board as _board
        board = _board.load_board(base)
        activity = board.state.get("activity") or []
        if not activity:
            return None
        last = activity[-1]
        return {"action": last.get("action") or "",
                "reason": last.get("reason") or "",
                "at": last.get("at")}
    except Exception:
        return None


def _thinker_state(base, now=None):
    """Whether the thinker has a thought due: "due" when the
    next tick time has passed, "idle" when it is still
    waiting. "unknown" when the state cannot be read."""
    now = now if now is not None else time.time()
    try:
        if not base:
            return "unknown"
        state = json.loads(
            (Path(base) / "self" / "think_state.json"
             ).read_text(encoding="utf-8"))
        nxt = state.get("next_at")
        if nxt is None:
            return "unknown"
        return "due" if now >= float(nxt) else "idle"
    except Exception:
        return "unknown"


def current_activity(base=None, jobs_dir=None, now=None):
    """The real state, as plain data. ``base`` is the tree root
    (the live tree in production, a temp tree in tests).
    ``busy`` is a job running right now; ``idle`` is nothing
    unfinished at all — no running job, no paused job, no open
    day task. Never raises."""
    now = now if now is not None else time.time()
    try:
        jobs = _jobs(base, jobs_dir=jobs_dir)
    except Exception:
        jobs = []
    try:
        tasks = _day_tasks(base)
    except Exception:
        tasks = []
    busy = any((j.get("status") or "") == "running" for j in jobs)
    idle = not jobs and not tasks
    return {
        "busy": bool(busy),
        "idle": bool(idle),
        "jobs": jobs,
        "tasks": tasks,
        "board_last": _board_last(base),
        "thinker": _thinker_state(base, now=now),
        "at": now,
    }


def activity_facts(activity):
    """The activity as plain fact lines for the brain — what it
    is, how far along it is, how much is left. When idle the
    facts say so plainly ("nothing running") and the brain
    phrases that naturally; no sentence here is ever shown to
    the owner. Never raises."""
    try:
        activity = activity or {}
        lines = []
        jobs = activity.get("jobs") or []
        for job in jobs:
            task = (job.get("task") or "").strip()
            status = (job.get("status") or "").strip()
            done = int(job.get("done") or 0)
            total = int(job.get("total") or 0)
            left = int(job.get("left") or 0)
            current = (job.get("current_step") or "").strip()
            if status == "running":
                line = ("Working on %s — %d of %d steps done, "
                        "%d left."
                        % (task or "a job", done, total, left))
            elif status in ("paused", "stopped", "approved"):
                line = ("Paused halfway through %s — %d of %d "
                        "steps done, %d left."
                        % (task or "a job", done, total, left))
            else:
                line = ("%s — %d of %d steps done, %d left."
                        % (task or "a job", done, total, left))
            if current:
                line += " Currently on: %s." % current
            lines.append(line)
        tasks = activity.get("tasks") or []
        if tasks:
            lines.append("Open tasks waiting: %s."
                         % "; ".join(t.get("text") or ""
                                     for t in tasks))
        if not jobs and not tasks:
            lines.append("Nothing running right now — no job, "
                         "no task in progress.")
        thinker = activity.get("thinker") or "unknown"
        if thinker == "due":
            lines.append("A thought of mine is due — I have "
                         "something I was about to think about.")
        elif thinker == "idle":
            lines.append("My thinker has nothing due right now.")
        last = activity.get("board_last") or {}
        if last.get("action"):
            lines.append("Last thing I decided: %s."
                         % (last.get("reason") or last["action"]))
        return "\n".join(lines)
    except Exception:
        return "Nothing running right now."


def activity_prompt(activity):
    """The brain prompt for a what-doing question: the facts,
    plus the instruction to answer in its own words, like a
    person — never a status report. The words themselves are
    always the brain's (tools/say_it.py, kind "what_doing").
    Never raises."""
    try:
        from tools import say_it as _say
        return _say.phrase_prompt(
            "what_doing", activity_facts(activity))
    except Exception:
        return activity_facts(activity)


# --- Turn stash ---------------------------------------------------------
# The facts are computed when the question is detected (in the
# command-turn doors) and carried to the brain prompt built
# later in the same turn — keyed by the turn text, like the
# do-channel observation stash, so a stash from a turn that
# never reaches the brain is dropped, never leaked into a
# later turn. A separate stash from the do-channel's: these
# facts are "what I am doing", not "what I just did".

_STASH = {"text": None, "prompt": None}


def stash_for_turn(text, base=None, jobs_dir=None, now=None):
    """Detect a what-doing question, compute the activity
    facts, and stash the brain prompt for this turn. Returns
    True when stashed (the turn is a what-doing question and
    falls through to the brain), False otherwise. Never
    raises."""
    try:
        text = (text or "").strip()
        if not is_what_doing_question(text):
            return False
        activity = current_activity(base=base, jobs_dir=jobs_dir,
                                    now=now)
        _STASH["text"] = text
        _STASH["prompt"] = activity_prompt(activity)
        return True
    except Exception:
        return False


def take_for_turn(text):
    """Take the stashed activity prompt for this turn, if any.
    The stash is cleared either way. Never raises."""
    try:
        prompt = None
        if _STASH.get("text") == text and _STASH.get("prompt"):
            prompt = _STASH["prompt"]
        _STASH["text"] = None
        _STASH["prompt"] = None
        return prompt
    except Exception:
        return None


def has_stash(text):
    """Is there a stashed activity prompt for this exact turn?
    A peek — it does not consume the stash. Never raises."""
    try:
        return bool(_STASH.get("text") == text
                    and _STASH.get("prompt"))
    except Exception:
        return False
