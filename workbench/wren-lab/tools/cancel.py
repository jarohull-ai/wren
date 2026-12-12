"""General cancel (Nov 14, 2026): a plain "stop that" turn
stops the running job.

The gap it closes: listening had a stop, and buttons could
stop a job, but no plain-word chat turn could stop a running
task. A job registers its stop event here when it starts
(steps job, task list, background-jobs loop) and unregisters
when it ends; the chat door sets every live event, pauses a
live long-run, and asks a running generation to stop — then
says plainly what stopped, or "nothing was running".

What it NEVER touches: the permission gate,
and every switch. The registry holds only job stop handles
(generation event, steps/task/background stop events,
long-run pause). Cancelling a job changes no switch state
and calls no switch-flip, no permissions resolve, and no
automation gate. A stop turn is always answered — stopping is
not doing — but it changes nothing else.

Stdlib only. Never raises.
"""

import re
import threading
from pathlib import Path

# "Don't do that again" (V27): a rule for the future, not a
# stop — it belongs to the self-access door, which records
# the brushed-off change and undoes the last one. A turn
# shaped like that falls through here untouched, so it
# reaches the self-access door instead of stopping a job.
_DONT_AGAIN_RE = re.compile(r"\bdon'?t\b.{0,40}\bagain\b",
                            re.IGNORECASE)

_LOCK = threading.Lock()
_JOBS = {}  # name -> {"event": Event, "describe": str}

_STOP_PHRASES = ("stop that", "don't do that",
                 "stop doing that", "cancel that", "stop it",
                 "stop everything", "cancel everything")
# Narrow words that are ALSO some other door's scoped cancel
# ("never mind" clears a pending video ask, drops a draft,
# declines a name link). They stop a running job when one is
# running — and fall through to those doors when nothing is,
# so a scoped cancel is never swallowed by the general one.
_NARROW_STOP_PHRASES = ("never mind", "forget it", "cancel",
                        "nevermind")


def register_job(name, event, describe=""):
    """A live job's stop handle. The GUI calls this when a job
    starts; the same event the Stop button already sets."""
    try:
        with _LOCK:
            _JOBS[str(name)] = {
                "event": event,
                "describe": str(describe or name)}
    except Exception:
        pass


def unregister_job(name):
    """A finished job's stop handle — it must never be set
    again by a later stop turn."""
    try:
        with _LOCK:
            _JOBS.pop(str(name), None)
    except Exception:
        pass


def live_jobs():
    """Names of the jobs registered right now, in order."""
    try:
        with _LOCK:
            return list(_JOBS.keys())
    except Exception:
        return []


def stop_all_jobs():
    """Set every live job's stop event. Returns the names of
    the jobs stopped (each stops between steps, state saved,
    exactly as the Stop button does). Never raises."""
    stopped = []
    try:
        with _LOCK:
            items = list(_JOBS.items())
        for name, job in items:
            try:
                job["event"].set()
                stopped.append(job["describe"] or name)
            except Exception:
                continue
    except Exception:
        pass
    return stopped


def handle_chat_turn(text, switches=None, base=None):
    """"stop that" / "never mind" / "don't do that" in chat.
    Returns the reply, or None when the turn is not a stop.
    Never raises."""
    try:
        from tools import phrase_match as _pm
        from tools import runner as runnermod
        # "Don't do that again" is a rule for the future, not a
        # stop: it falls through here untouched, so the
        # self-access door can record it and undo the last
        # change. A real stop ("don't do that", "stop that")
        # still stops, exactly as before.
        if _DONT_AGAIN_RE.search((text or "").strip()):
            return None
        general = _pm.match_command(text, _STOP_PHRASES)
        narrow = (not general
                  and _pm.match_command(text, _NARROW_STOP_PHRASES))
        if not general and not narrow:
            return None
        # Is anything stoppable? A narrow word only stops when
        # something is running — otherwise it falls through to
        # the scoped cancels (video ask, draft, name link) and
        # the brain. A general stop always answers, even idle.
        stoppable = False
        try:
            stoppable = runnermod.generation_busy() or bool(
                live_jobs())
        except Exception:
            stoppable = False
        if not stoppable:
            try:
                from tools import longrun as _lrmod
                _state_path = (Path(base) / "self" / "longrun.json"
                               if base else None)
                stoppable = _lrmod.LongRun(
                    state_path=_state_path).active()
            except Exception:
                stoppable = False
        if narrow and not stoppable:
            return None
        stopped = []
        # A running generation: ask it to stop. (A chat turn
        # normally waits behind a generation, so this is the
        # flag the running read already honours.)
        try:
            if runnermod.generation_busy():
                runnermod.request_stop()
                stopped.append("the reply I was writing")
        except Exception:
            pass
        stopped.extend(stop_all_jobs())
        # A live long-run: pause it, never disable it — the
        # owner turns it back on, the stop only pauses.
        try:
            from tools import longrun as lrmod
            state_path = (Path(base) / "self" / "longrun.json"
                          if base else None)
            loop = lrmod.LongRun(state_path=state_path)
            if loop.active():
                loop.pause("stopped by the owner in chat")
                stopped.append("the long-run job")
        except Exception:
            pass
        if not stopped:
            return ("Nothing was running — nothing to stop.")
        if len(stopped) == 1:
            return ("Stopped %s — the step in progress finished "
                    "first, state saved, the rest left open."
                    % stopped[0])
        return ("Stopped %s — the step in progress finished "
                "first, state saved, the rest left open."
                % ", ".join(stopped))
    except Exception:
        return None
