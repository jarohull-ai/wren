"""Teach-me mode — guided lessons: show, repeat back, practice, prove.

Bunny, Nov 13 ~16:56 CST, approved with a switch + description,
default OFF. A lesson is a named thing with four steps:

1. SHOW — the owner shows it: they do the thing once while Wren
   records (a live watch session, CLI or the GUI's Watch button),
   or they walk Wren through it in words ("teach step ...").
2. REPEAT BACK — Wren repeats back in plain words what it
   understood, for the owner to correct. Nothing moves on until
   the owner says "that's right".
3. PRACTICE — Wren practices while the owner watches. A practice
   run may fail; a failed practice goes back to repeat-back with
   the failure said plainly, and the owner corrects it.
4. PROVE — ONE clean run. If every step runs clean, the lesson
   is SAVED as a procedure Wren can replay (watch & learn), with
   the owner's corrections filed on it (teach-by-correction). If
   the run fails, the lesson is NOT saved — it goes back to
   practice, and the owner can correct it and prove again. A step
   that needs the owner (buy, post, send, log in) pauses the
   proof: the owner does that step by hand, and the proof resumes
   after it. That step is the owner's, not Wren's, and it does
   not count against the run. A failed step ends the proof.

STUCK — at any point, if Wren cannot do a step or does not
understand, it says so plainly and asks the owner what to do.
It never guesses, never invents a step, never fills a gap with
something it made up. A stuck lesson waits until the owner
says what to do (show the part again, or abandon it).

WHO CAN TEACH — lessons only from the OWNER, or from someone
she is with that SHE says can teach: "let Violet teach you
<name>". A stranger is refused plainly. The owner can always
step in on a lesson, whoever is teaching it.

WHAT THIS BUILDS ON — it does not rebuild it:
- Teach-by-correction (Stage 4 S2, tools/corrections.py): the
  owner's one-line rules for a procedure, shown back before
  every replay, a failed replay demoting the procedure.
- Watch & learn (tools/watch_learn.py): recording (live input
  or typed steps in plain words) and replaying, with the
  needs-you gate that never buys, posts, sends or logs in.
- Learning by looking it up or asking the owner (the research
  loop, the ask-or-lookup rule): changeable information is
  never set permanently — ask first, look it up if she does
  not know or is not around.
Teach-me mode is the guided shape on top of those three: a
lesson is a named thing with the four steps above, and a saved
lesson IS a procedure Wren can replay.

SAFETY — the same rules as everywhere else:
- The teach_me switch must be ON (default OFF). Master OFF
  stops every step of a lesson, including
  mid-practice and mid-proof. The sandbox still refuses
  system paths and Wren's own code.
- A lesson never runs anything on its own: practice and proof
  run through watch_learn.replay_procedure, on the owner's
  say-so, in the open. Model output never triggers code
  execution — the brain-marker path is permanently out, and
  nothing here re-adds it.
- A step that would buy, post, send, or log in NEVER runs in
  a practice or proof run. The run stops at that step and says
  so plainly (watch_learn's needs-you gate).
- Recording captures everything typed, including anything
  typed into a password field — do not record a login.

STORAGE — one plain JSON file per lesson under
``self/teach_me/<slug>.json``. A saved lesson is ALSO a
procedure under ``procedures/<slug>.json`` (watch_learn), so
``watch replay <name>`` and ``watch list`` see it. Draft
procedures used for practice and proof live under
``self/teach_me/drafts/`` and are removed when the lesson is
saved or abandoned. Deleting a lesson file never deletes the
saved procedure — the procedure is Wren's now, the lesson
was the way it learned it.

Stdlib only, plus tools/watch_learn, tools/corrections and
tools/safe_io. Never raises.
"""

import json
import re
from datetime import date
from pathlib import Path

from tools import safe_io
from tools import watch_learn as watchmod

BASE = Path(__file__).resolve().parent.parent
SWITCHES_FILE = BASE / "self" / "switches.json"

# --- States ------------------------------------------------------------
STATE_SHOWING = "showing"
STATE_REPEAT_BACK = "repeat_back"
STATE_PRACTICING = "practicing"
STATE_PROVING = "proving"
STATE_SAVED = "saved"
STATE_STUCK = "stuck"
STATE_ABANDONED = "abandoned"

OPEN_STATES = (STATE_SHOWING, STATE_REPEAT_BACK, STATE_PRACTICING,
               STATE_PROVING, STATE_STUCK)

SWITCH_KEY = "teach_me"

TEACH_ME_DESCRIPTION = (
    "Teach-me mode — guided lessons: you show Wren how to do "
    "something, Wren repeats back in plain words what it "
    "understood so you can correct it, Wren practices while you "
    "watch, and Wren proves it with one clean run before the "
    "lesson is saved. If Wren gets stuck it says so plainly and "
    "asks, it never guesses. Lessons only from you, or from "
    "someone you are with that you say can teach. The Master "
    "switch still stops every lesson at once."
)


def lessons_dir(base=None):
    """The folder lessons live in."""
    return _root(base) / "self" / "teach_me"


def _root(base=None):
    """The tree root: the given base, or this module's tree.
    Resolved at call time, so tests can point the module at a
    temp tree by setting teach_me.BASE."""
    return Path(base) if base else BASE


def drafts_dir(base=None):
    """The folder draft procedures for practice/proof live in."""
    return lessons_dir(base) / "drafts"


def lesson_path(name, base=None):
    """The file for one lesson, by name."""
    slug = watchmod.slugify(name)
    return lessons_dir(base) / ("%s.json" % slug)


# --- The gate ----------------------------------------------------------


def switch_blocked(switches=None, switches_path=None):
    """The plain reason teach-me is blocked right now, or None.

    The teach_me switch must be ON (default OFF). Master OFF
    blocks, like every other writing command. A
    switches dict is checked directly when given; otherwise the
    switches file is read, the same way watch_learn does it. A
    missing or unreadable file blocks nothing except the
    teach_me switch itself, which defaults OFF — teach-me never
    runs on a machine that never turned it on.
    """
    try:
        if switches is not None:
            data = dict(switches or {})
        else:
            path = (Path(switches_path) if switches_path
                    else SWITCHES_FILE)
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            if not isinstance(data, dict):
                data = {}
        if not data.get("master", True):
            return "Master switch is OFF — tools are off. Turn the Master switch on in the Switches tab."
        if not data.get(SWITCH_KEY, False):
            return ("The teach-me switch is OFF — turn it on to "
                    "start a guided lesson.")
        return None
    except Exception:
        return None


def teacher_allowed(teacher, teacher_named_by_owner=False,
                    trusted=None):
    """May this teacher teach? Returns (ok, reason).

    The owner always may. A named teacher may only when the
    owner named them for this lesson — "let Violet teach you
    <name>" is the owner's say-so, and nothing else is — OR
    when the teacher is on the owner's trusted list (Nov 15,
    trust model): the list is the standing say-so, so a
    trusted person may teach without being named for each
    lesson. A stranger is refused plainly.
    """
    name = str(teacher or "").strip()
    if not name or name.lower() == "owner":
        return True, ""
    if teacher_named_by_owner:
        return True, ""
    trusted_names = {str(n).strip().lower()
                     for n in (trusted or []) if str(n).strip()}
    if name.lower() in trusted_names:
        return True, ""
    return False, ("I only learn from you, or from someone you "
                   "say can teach me — say who can teach me this "
                   "one first (\"let %s teach you <name>\")."
                   % name)


def _speaker_allowed(lesson, speaker):
    """May this speaker act on this lesson? The owner always
    may; the recorded teacher may; anyone else is refused."""
    who = str(speaker or "owner").strip() or "owner"
    if who.lower() == "owner":
        return True, ""
    teacher = str((lesson or {}).get("teacher") or "owner")
    if who.lower() == teacher.lower():
        return True, ""
    return False, ("That lesson belongs to %s — only %s or the "
                   "owner can change it." % (teacher, teacher))


# --- Lesson files ------------------------------------------------------


def _new_lesson(name, goal, teacher, teacher_named_by_owner):
    return {
        "name": str(name).strip(),
        "slug": watchmod.slugify(name),
        "goal": str(goal or "").strip(),
        "teacher": str(teacher or "owner").strip() or "owner",
        "teacher_named_by_owner": bool(teacher_named_by_owner),
        "state": STATE_SHOWING,
        "state_before_stuck": "",
        "steps": [],
        "corrections": [],
        "stuck_reason": "",
        "practice_runs": 0,
        "proof_runs": 0,
        "proof_paused_at": 0,
        "last_practice_note": "",
        "last_proof_note": "",
        "created": date.today().isoformat(),
        "saved_as": "",
    }


def _save(lesson, base=None):
    """Write a lesson file. Returns (ok, message)."""
    try:
        path = lesson_path(lesson.get("name"), base)
        path.parent.mkdir(parents=True, exist_ok=True)
        safe_io.atomic_write_json(path, dict(lesson))
        return True, ""
    except OSError as e:
        return False, ("I could not save that lesson (%s) — "
                       "nothing was written." % e)


def load_lesson(name, base=None):
    """One lesson by name, or None."""
    try:
        path = lesson_path(name, base)
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        return data
    except (OSError, ValueError):
        return None


def list_lessons(base=None):
    """Every lesson, oldest first."""
    try:
        rows = []
        folder = lessons_dir(base)
        if not folder.is_dir():
            return []
        for path in sorted(folder.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get("name"):
                rows.append(data)
        return rows
    except Exception:
        return []


def open_lesson_named(name, base=None):
    """An open lesson by name (showing, repeat-back, practicing,
    proving, or stuck), or None."""
    lesson = load_lesson(name, base)
    if lesson is None:
        return None
    if lesson.get("state") in OPEN_STATES:
        return lesson
    return None


def open_lessons(base=None):
    """Every open lesson, oldest first."""
    return [row for row in list_lessons(base)
            if row.get("state") in OPEN_STATES]


def _status_line(lesson):
    state = lesson.get("state") or ""
    steps = len(lesson.get("steps") or [])
    teacher = lesson.get("teacher") or "owner"
    if state == STATE_SAVED:
        return ("- %s: saved (%d steps) — taught by %s, replay it "
                "with 'watch replay %s'."
                % (lesson.get("name"), steps, teacher,
                   lesson.get("name")))
    if state == STATE_STUCK:
        return ("- %s: stuck — %s"
                % (lesson.get("name"),
                   lesson.get("stuck_reason") or "waiting"))
    if state == STATE_ABANDONED:
        return "- %s: abandoned, nothing saved." % lesson.get("name")
    return ("- %s: %s (%d step%s so far) — taught by %s"
            % (lesson.get("name"), state, steps,
               "" if steps == 1 else "s", teacher))


def lesson_status(name, base=None):
    """A lesson's standing in plain words, or None."""
    lesson = load_lesson(name, base)
    if lesson is None:
        return None
    return _status_line(lesson)


# --- Step 1: show ------------------------------------------------------


def start_lesson(name, goal, teacher=None, teacher_named_by_owner=False,
                 base=None, switches=None, trusted=None):
    """Start a guided lesson. Returns (lesson_or_None, message).

    Refuses when the switch / master blocks it,
    when the teacher is a stranger, when the name is missing,
    or when a lesson with that name is already open. The goal
    is what the thing is for — when no goal is given, the name
    itself is the goal, so a lesson is never started without
    knowing what it is for.
    """
    blocked = switch_blocked(switches)
    if blocked:
        return None, blocked
    if trusted is None:
        # The trusted list, read here so a person the owner
        # trusted yesterday counts today.
        try:
            from tools import trust as _trustmod
            trusted = _trustmod.list_trusted(base)
        except Exception:
            trusted = []
    ok, reason = teacher_allowed(teacher, teacher_named_by_owner,
                                 trusted=trusted)
    if not ok:
        return None, reason
    name = str(name or "").strip()
    if not name:
        return None, "Give the lesson a name first."
    if not watchmod.slugify(name):
        return None, ("That name has no letters or numbers in it — "
                       "give the lesson a name I can save it under.")
    if open_lesson_named(name, base) is not None:
        return None, ("There is already a lesson called %r open — "
                      "finish it, or abandon it first." % name)
    goal = str(goal or "").strip() or name
    lesson = _new_lesson(name, goal, teacher, teacher_named_by_owner)
    saved, msg = _save(lesson, base)
    if not saved:
        return None, msg
    who = lesson["teacher"]
    if who.lower() == "owner":
        return lesson, ("Lesson started: %s — show me how, once, "
                        "one step at a time. Do it while I watch, "
                        "or tell me each step with 'teach step "
                        "<step>'. Say 'done showing' when that is "
                        "everything." % name)
    return lesson, ("Lesson started: %s — %s is teaching me. Show "
                    "me how, once, one step at a time, and say "
                    "'done showing' when that is everything."
                    % (name, who))


def begin_live_showing(name, goal, teacher=None,
                       teacher_named_by_owner=False, base=None,
                       switches=None, window_fn=None):
    """Start a lesson AND a live watch session for it. Returns
    (lesson, session, message). The session records live input
    (or typed steps, when no recorder is installed) while the
    owner does the thing; finish_live_showing attaches the
    recorded steps to the lesson instead of saving a standalone
    procedure. The lesson is the procedure being learned."""
    lesson, msg = start_lesson(
        name, goal, teacher=teacher,
        teacher_named_by_owner=teacher_named_by_owner,
        base=base, switches=switches)
    if lesson is None:
        return None, None, msg
    session, watch_msg = watchmod.begin_watch(
        name, goal, window_fn=window_fn)
    if session is None:
        # The watch could not start (master
        # moved under us, or no goal) — the lesson stays open
        # in showing, steps by typing still work.
        return lesson, None, (msg + " " + watch_msg)
    return lesson, session, watch_msg


def attach_steps(name, steps, speaker="owner", base=None):
    """Attach recorded steps to an open lesson in showing.
    Returns (ok, message). Steps are watch_learn step dicts;
    they are re-checked the same way a saved procedure's steps
    are, so a hand-edited step that buys, posts, sends or logs
    in is caught here, not at replay time."""
    lesson = load_lesson(name, base)
    if lesson is None:
        return False, "There is no lesson called %r." % name
    ok, reason = _speaker_allowed(lesson, speaker)
    if not ok:
        return False, reason
    if lesson.get("state") != STATE_SHOWING:
        return False, ("That lesson is %s — I only take new steps "
                       "while you are showing me."
                       % (lesson.get("state") or "not open"))
    steps = [dict(s) for s in (steps or [])]
    if not steps:
        return False, ("Nothing was recorded — no steps to add. "
                       "Do the thing once while watching, then "
                       "finish.")
    problem = watchmod._validate_steps(steps)
    if problem:
        return False, problem
    lesson["steps"].extend(steps)
    saved, msg = _save(lesson, base)
    if not saved:
        return False, msg
    return True, ("Recorded %d step%s into the lesson %r — %d "
                  "step%s so far. Say 'done showing' when that "
                  "is everything."
                  % (len(steps), "" if len(steps) == 1 else "s",
                     name, len(lesson["steps"]),
                     "" if len(lesson["steps"]) == 1 else "s"))


def attach_session(name, session, speaker="owner", base=None,
                   switches=None):
    """Attach a finished watch session's steps to a lesson.
    Stops the session first (buffered typing is flushed), then
    attaches. Returns (ok, message). Gated like start: a lesson
    records only while the teach_me switch is on."""
    if session is None:
        return False, "Nothing is being watched."
    blocked = switch_blocked(switches)
    if blocked:
        return False, blocked
    try:
        session.stop()
    except Exception:
        pass
    return attach_steps(name, list(getattr(session, "steps", []) or []),
                        speaker=speaker, base=base)


def finish_live_showing(name, session, speaker="owner", base=None,
                        switches=None):
    """Finish a live showing session into the lesson. Returns
    (ok, message). The lesson stays in showing until the owner
    says 'done showing' — finishing the watch only ends the
    recording, not the showing step. Gated like start: a lesson
    records only while the teach_me switch is on."""
    blocked = switch_blocked(switches)
    if blocked:
        return False, blocked
    return attach_session(name, session, speaker=speaker, base=base,
                          switches=switches)


def add_step(name, step_text, speaker="owner", base=None,
             switches=None):
    """Record one described step, in the owner's words, while
    showing. Returns (ok, message). The forms are the same as
    watch & learn's typed steps: 'click 400,300', 'type hello',
    'press enter', 'wait 3', 'open notepad', 'scroll up 3'. A
    step that cannot be parsed is refused plainly — Wren never
    guesses what a step means. Gated on the teach_me switch
    (Nov 14 sweep fix): with the switch off or master off,
    nothing is recorded."""
    blocked = switch_blocked(switches)
    if blocked:
        return False, blocked
    lesson = load_lesson(name, base)
    if lesson is None:
        return False, "There is no lesson called %r." % name
    ok, reason = _speaker_allowed(lesson, speaker)
    if not ok:
        return False, reason
    if lesson.get("state") != STATE_SHOWING:
        return False, ("That lesson is %s — I only take new steps "
                       "while you are showing me."
                       % (lesson.get("state") or "not open"))
    step = watchmod.parse_step_text(step_text)
    if step is None:
        return False, ("I could not make a step out of %r — say it "
                       "as 'click 400,300', 'type hello', 'press "
                       "enter', 'wait 3', 'open notepad', or "
                       "'scroll up 3'." % (step_text or ""))
    return attach_steps(name, [step], speaker=speaker, base=base)


# --- Step 2: repeat back -----------------------------------------------


def repeat_back_text(lesson):
    """The lesson, repeated back in plain words: each step in
    order, numbered, in the owner's words where they were
    given — plus every correction so far, so the owner sees
    what Wren was told."""
    steps = list((lesson or {}).get("steps") or [])
    if not steps:
        return ("I have no steps for %r yet — show me first."
                % (lesson.get("name") or "this lesson"))
    lines = ["Here is what I understood for %r:"
             % lesson.get("name")]
    for i, step in enumerate(steps, 1):
        lines.append("%d. %s" % (i, watchmod.describe_step(step)))
    corrections = list((lesson or {}).get("corrections") or [])
    if corrections:
        lines.append("You also told me:")
        for rule in corrections:
            lines.append("- %s" % rule)
    lines.append("Is that right? Say 'that's right', or correct me.")
    return "\n".join(lines)


def finish_showing(name, speaker="owner", base=None, switches=None):
    """End the showing step: the lesson moves to repeat-back,
    and Wren repeats back what it understood. Returns
    (text_or_None, message). Gated on the teach_me switch
    (Nov 14 sweep fix) — with the switch off or master off,
    the lesson does not move."""
    blocked = switch_blocked(switches)
    if blocked:
        return None, blocked
    lesson = load_lesson(name, base)
    if lesson is None:
        return None, "There is no lesson called %r." % name
    ok, reason = _speaker_allowed(lesson, speaker)
    if not ok:
        return None, reason
    if lesson.get("state") != STATE_SHOWING:
        return None, ("That lesson is %s — I only repeat back "
                      "after you have shown me."
                      % (lesson.get("state") or "not open"))
    if not lesson.get("steps"):
        return None, ("There are no steps yet — show me the thing "
                      "first, then say 'done showing'.")
    lesson["state"] = STATE_REPEAT_BACK
    saved, msg = _save(lesson, base)
    if not saved:
        return None, msg
    return repeat_back_text(lesson), ""


def apply_correction(name, correction, speaker="owner", base=None,
                     switches=None):
    """File one correction on the lesson, in the owner's words.
    Returns (ok, message). A correction is one line, 300
    characters at most — short enough to show back before a
    run. It stays on the lesson, and it is filed on the saved
    procedure too (teach-by-correction) when the lesson saves.
    Corrections are only taken while the lesson is in
    repeat-back: that is the step for correcting what Wren
    understood. Gated on the teach_me switch (Nov 14 sweep
    fix) — with the switch off or master off,
    nothing is filed."""
    blocked = switch_blocked(switches)
    if blocked:
        return False, blocked
    lesson = load_lesson(name, base)
    if lesson is None:
        return False, "There is no lesson called %r." % name
    ok, reason = _speaker_allowed(lesson, speaker)
    if not ok:
        return False, reason
    if lesson.get("state") != STATE_REPEAT_BACK:
        return False, ("That lesson is %s — corrections belong to "
                       "the repeat-back step, after I repeat what "
                       "I understood." % (lesson.get("state")
                                          or "not open"))
    text = " ".join(str(correction or "").split())
    if not text:
        return False, "Tell me the correction — one line, in your words."
    if len(text) > 300:
        return False, ("That correction is %d characters — keep it "
                       "to one line (300 characters or fewer) so it "
                       "can be shown back before a run." % len(text))
    lesson["corrections"].append(text)
    saved, msg = _save(lesson, base)
    if not saved:
        return False, msg
    return True, ("Noted: %s — here is what I have now:\n%s"
                  % (text, repeat_back_text(lesson)))


def confirm_repeat_back(name, speaker="owner", base=None,
                        switches=None):
    """The owner says the repeat-back is right: the lesson
    moves to practicing. Returns (ok, message). Gated on the
    teach_me switch (Nov 14 sweep fix) — with the switch off or
    master off, the lesson does not move."""
    blocked = switch_blocked(switches)
    if blocked:
        return False, blocked
    lesson = load_lesson(name, base)
    if lesson is None:
        return False, "There is no lesson called %r." % name
    ok, reason = _speaker_allowed(lesson, speaker)
    if not ok:
        return False, reason
    if lesson.get("state") != STATE_REPEAT_BACK:
        return False, ("That lesson is %s — I only move to "
                       "practice after the repeat-back."
                       % (lesson.get("state") or "not open"))
    lesson["state"] = STATE_PRACTICING
    saved, msg = _save(lesson, base)
    if not saved:
        return False, msg
    return True, ("That is right, then — now I will practice while "
                  "you watch. Say 'practice' and I will run the "
                  "steps; say 'prove it' when you want the one "
                  "clean run that saves the lesson.")


# --- Step 3 + 4: practice and proof ------------------------------------


def _draft_procedure(lesson, base=None):
    """The lesson as a procedure dict, for practice/proof replays."""
    return {
        "name": lesson.get("name"),
        "goal": lesson.get("goal"),
        "created": lesson.get("created") or date.today().isoformat(),
        "steps": [dict(s) for s in (lesson.get("steps") or [])],
        "notes": "",
    }


def _run_replay(lesson, engine=None, base=None, switches=None,
                window_checker=None, capture=None, verify=False,
                start_index=0):
    """Replay the lesson's steps from a draft procedure. Returns
    the watch_learn replay report. The draft lives under
    self/teach_me/drafts/ so practice and proof never touch a
    saved procedure. The lesson's own corrections are shown
    back first, in the report text."""
    folder = drafts_dir(base)
    folder.mkdir(parents=True, exist_ok=True)
    proc = _draft_procedure(lesson, base)
    ok, msg, _path = watchmod.save_procedure(
        proc, procedures_dir=folder, overwrite=True)
    if not ok:
        return {"ok": False, "status": "refused", "results": [],
                "stuck_step": None, "reason": msg, "steps_done": 0,
                "checked_screen": False}
    try:
        switches_path = str(_root(base) / "self" / "switches.json")
        report = watchmod.replay_procedure(
            lesson.get("name"), procedures_dir=folder, engine=engine,
            window_checker=window_checker, capture=capture,
            verify=verify, start_index=start_index,
            switches_path=switches_path)
    except Exception as e:
        return {"ok": False, "status": "failed", "results": [],
                "stuck_step": None,
                "reason": ("The replay broke (%s) — nothing ran."
                           % e.__class__.__name__),
                "steps_done": 0, "checked_screen": False}
    corrections = list(lesson.get("corrections") or [])
    if corrections:
        report = dict(report)
        report["corrections"] = "\n".join(
            "You told me: %s" % rule for rule in corrections)
    return report


def _format_run(report, lesson):
    """A replay report in plain words, corrections first."""
    parts = []
    if report.get("corrections"):
        parts.append(report["corrections"])
    parts.append(watchmod.format_replay(report))
    return "\n".join(parts)


def practice(name, engine=None, base=None, switches=None,
             window_checker=None, capture=None, verify=False):
    """One practice run, while the owner watches. Returns
    (report_or_None, message). A clean practice stays in
    practicing — the owner asks for the proof run when ready.
    A failed practice goes back to repeat-back, with the
    failure said plainly, so the owner can correct it. A
    practice run never saves anything."""
    lesson = load_lesson(name, base)
    if lesson is None:
        return None, "There is no lesson called %r." % name
    if lesson.get("state") not in (STATE_PRACTICING, STATE_PROVING):
        return None, ("That lesson is %s — practice comes after "
                      "the repeat-back."
                      % (lesson.get("state") or "not open"))
    blocked = switch_blocked(switches)
    if blocked:
        return None, blocked
    if not lesson.get("steps"):
        return None, "There are no steps to practice yet."
    report = _run_replay(lesson, engine=engine, base=base,
                         switches=switches,
                         window_checker=window_checker,
                         capture=capture, verify=verify)
    lesson["practice_runs"] = int(lesson.get("practice_runs") or 0) + 1
    if report.get("status") == "done" and report.get("ok"):
        lesson["last_practice_note"] = "clean run"
        _save(lesson, base)
        return report, (_format_run(report, lesson) +
                        "\nThat practice went clean. Say 'prove it' "
                        "when you want the one clean run that saves "
                        "the lesson.")
    if report.get("status") == "needs_you":
        # Paused, not failed: the step needs the owner. Practice
        # starts over from the top next time — practice runs are
        # for learning, so starting over is fine.
        lesson["last_practice_note"] = report.get("reason") or "needs you"
        _save(lesson, base)
        return report, (_format_run(report, lesson) +
                        "\nThat step needs you — do it by hand, then "
                        "say 'practice' again and I will run the "
                        "steps from the top.")
    lesson["last_practice_note"] = report.get("reason") or "failed"
    lesson["state"] = STATE_REPEAT_BACK
    _save(lesson, base)
    return report, (_format_run(report, lesson) +
                    "\nThat practice did not go clean, so the "
                    "lesson is not saved. Tell me what was wrong "
                    "and I will fix my understanding — then we "
                    "practice again.")


def prove(name, engine=None, base=None, switches=None,
          window_checker=None, capture=None, verify=False):
    """The one clean run. Returns (report_or_None, message).

    Clean (every step done, status done) means SAVED: the
    lesson becomes a procedure Wren can replay, and the
    owner's corrections are filed on it. A step that needs the
    owner pauses the proof: the owner does that step by hand,
    and the next prove resumes after it — the run stays one
    run, and the hand-done step does not count against it. A
    failed step ends the proof outright: the lesson is NOT
    saved, it goes back to practicing, and the failure is said
    plainly.
    """
    lesson = load_lesson(name, base)
    if lesson is None:
        return None, "There is no lesson called %r." % name
    if lesson.get("state") not in (STATE_PRACTICING, STATE_PROVING):
        return None, ("That lesson is %s — the proof run comes "
                      "after practice."
                      % (lesson.get("state") or "not open"))
    blocked = switch_blocked(switches)
    if blocked:
        return None, blocked
    if not lesson.get("steps"):
        return None, "There are no steps to prove yet."
    start = int(lesson.get("proof_paused_at") or 0)
    lesson["state"] = STATE_PROVING
    _save(lesson, base)
    report = _run_replay(lesson, engine=engine, base=base,
                         switches=switches,
                         window_checker=window_checker,
                         capture=capture, verify=verify,
                         start_index=start)
    lesson["proof_runs"] = int(lesson.get("proof_runs") or 0) + 1
    total = len(lesson.get("steps") or [])
    done = int(report.get("steps_done") or 0) + start
    if report.get("status") == "done" and report.get("ok") \
            and done >= total:
        # One clean run — save it as a procedure Wren can replay.
        proc = _draft_procedure(lesson, base)
        proc_dir = _root(base) / "procedures"
        ok, msg, path = watchmod.save_procedure(
            proc, procedures_dir=proc_dir, overwrite=False)
        if not ok:
            lesson["state"] = STATE_PRACTICING
            lesson["last_proof_note"] = msg
            _save(lesson, base)
            return report, (_format_run(report, lesson) +
                            "\nThe run was clean, but I could not "
                            "save the lesson: %s" % msg)
        from tools import corrections as corrmod
        for rule in (lesson.get("corrections") or []):
            try:
                corrmod.add_correction(lesson.get("name"), rule,
                                       base=_root(base))
            except Exception:
                pass
        lesson["state"] = STATE_SAVED
        lesson["saved_as"] = str(path)
        lesson["proof_paused_at"] = 0
        lesson["last_proof_note"] = "clean run — saved"
        _save(lesson, base)
        try:
            draft = drafts_dir(base) / ("%s.json"
                                        % lesson.get("slug"))
            draft.unlink(missing_ok=True)
        except OSError:
            pass
        return report, (_format_run(report, lesson) +
                        "\nOne clean run — the lesson is saved. "
                        "I can do %r now, any time you ask."
                        % lesson.get("name"))
    if report.get("status") == "needs_you":
        # Paused, not failed: the owner does that step by hand,
        # and the next prove resumes after it.
        stuck = report.get("stuck_step")
        lesson["proof_paused_at"] = int(stuck or 0)
        lesson["last_proof_note"] = report.get("reason") or "needs you"
        _save(lesson, base)
        return report, (_format_run(report, lesson) +
                        "\nThe proof paused there — that step needs "
                        "you. Do it by hand, then say 'prove it' "
                        "again and I will carry on from the next "
                        "step. The run stays one run.")
    lesson["state"] = STATE_PRACTICING
    lesson["proof_paused_at"] = 0
    lesson["last_proof_note"] = report.get("reason") or "failed"
    _save(lesson, base)
    return report, (_format_run(report, lesson) +
                    "\nThat proof run failed, so the lesson is NOT "
                    "saved. Tell me what was wrong and I will fix "
                    "my understanding — then we practice again and "
                    "prove again.")


# --- Stuck / resume / abandon ------------------------------------------


def mark_stuck(name, reason, speaker="owner", base=None,
               switches=None):
    """Wren says it is stuck, plainly, and asks the owner what
    to do. Returns (ok, message). Nothing is guessed, nothing
    is filled in — the lesson waits. Gated on the teach_me
    switch (Nov 14 sweep fix) — with the switch off or master
    off, the lesson does not move."""
    blocked = switch_blocked(switches)
    if blocked:
        return False, blocked
    lesson = load_lesson(name, base)
    if lesson is None:
        return False, "There is no lesson called %r." % name
    ok, why = _speaker_allowed(lesson, speaker)
    if not ok:
        return False, why
    if lesson.get("state") not in OPEN_STATES:
        return False, ("That lesson is %s — there is nothing to "
                       "be stuck on." % (lesson.get("state")
                                         or "not open"))
    reason = " ".join(str(reason or "").split()) or "I do not know how"
    lesson["state_before_stuck"] = lesson.get("state") or ""
    lesson["state"] = STATE_STUCK
    lesson["stuck_reason"] = reason
    saved, msg = _save(lesson, base)
    if not saved:
        return False, msg
    return True, ("I am stuck on %r: %s. I do not know how to go "
                  "on, and I would rather ask than guess. Tell me "
                  "what to do — show me the part again, or say "
                  "'abandon the lesson'."
                  % (name, reason))


def resume_from_stuck(name, speaker="owner", base=None,
                      switches=None):
    """The owner says what to do after a stuck lesson: it goes
    back to showing, so the stuck part can be shown again.
    Returns (ok, message). Gated on the teach_me switch
    (Nov 14 sweep fix) — with the switch off or master off,
    the lesson does not move."""
    blocked = switch_blocked(switches)
    if blocked:
        return False, blocked
    lesson = load_lesson(name, base)
    if lesson is None:
        return False, "There is no lesson called %r." % name
    ok, reason = _speaker_allowed(lesson, speaker)
    if not ok:
        return False, reason
    if lesson.get("state") != STATE_STUCK:
        return False, ("That lesson is %s — it is not stuck."
                       % (lesson.get("state") or "not open"))
    lesson["state"] = STATE_SHOWING
    lesson["stuck_reason"] = ""
    saved, msg = _save(lesson, base)
    if not saved:
        return False, msg
    return True, ("Back to showing %r — show me the part I was "
                  "stuck on, one step at a time." % name)


def abandon(name, speaker="owner", base=None, switches=None):
    """Abandon a lesson. Returns (ok, message). Nothing is
    saved — the draft is removed, and a saved procedure (if
    the lesson already saved one) stays, because the procedure
    is Wren's now and the lesson was only the way it learned
    it. Gated on the teach_me switch (Nov 14 sweep fix) — with
    the switch off or master off, the lesson
    is left alone."""
    blocked = switch_blocked(switches)
    if blocked:
        return False, blocked
    lesson = load_lesson(name, base)
    if lesson is None:
        return False, "There is no lesson called %r." % name
    ok, reason = _speaker_allowed(lesson, speaker)
    if not ok:
        return False, reason
    lesson["state"] = STATE_ABANDONED
    saved, msg = _save(lesson, base)
    if not saved:
        return False, msg
    try:
        draft = drafts_dir(base) / ("%s.json" % lesson.get("slug"))
        draft.unlink(missing_ok=True)
    except OSError:
        pass
    return True, ("Lesson %r abandoned — nothing was saved."
                  % name)


def delete_lesson(name, base=None):
    """Delete a lesson file. Returns (ok, message). A saved
    procedure is NOT deleted with it — delete that with
    'watch delete <name>' if that is what you mean."""
    lesson = load_lesson(name, base)
    if lesson is None:
        return False, "There is no lesson called %r." % name
    try:
        lesson_path(name, base).unlink(missing_ok=True)
    except OSError as e:
        return False, ("I could not delete that lesson (%s)." % e)
    return True, ("Lesson %r deleted. Its saved procedure, if it "
                  "has one, is still there — 'watch delete %s' "
                  "removes that too." % (name, name))


# --- Chat / CLI phrasing -------------------------------------------------


def parse_teach_command(text):
    """Parse one teach-me turn. Returns (action, args) or None.

    Start phrases name the lesson: "teach you <name>", "let me
    teach you <name>", "teach you how to <name>", "let <person>
    teach you <name>". The rest only fire when a lesson is
    open — they are state-gated in handle_chat_turn, so an
    ordinary "that's right" in chat is never swallowed.
    Forgiving (Nov 14): politeness around the turn ("can you
    teach you ...", "... please") is stripped first, so the
    phrases land however she says them. The lesson name keeps
    the owner's own case.
    """
    from tools import phrase_match as _pm
    t = _pm.strip_politeness_keep_case(text)
    if not t:
        return None
    low = t.lower()
    m = re.match(r"let\s+(.+?)\s+teach\s+you\s+(.+)$", t, re.I)
    if m and m.group(1).strip().lower() not in ("me",):
        name = m.group(2).strip()
        if name.lower().startswith("how to "):
            name = name[len("how to "):].strip()
        return ("start", {"name": name,
                          "teacher": m.group(1).strip(),
                          "teacher_named": True})
    m = re.match(r"(?:let\s+me\s+)?teach\s+you\s+(?:how\s+to\s+)?(.+)$",
                 t, re.I)
    if m and m.group(1).strip():
        return ("start", {"name": m.group(1).strip(),
                          "teacher": None, "teacher_named": False})
    m = re.match(r"teach\s+step\s+(.+)$", low)
    if m and m.group(1).strip():
        return ("step", {"text": t[len("teach step "):].strip()})
    if low in ("done showing", "finished showing",
               "that's all the steps", "that's everything"):
        return ("done", {})
    if low in ("that's right", "that's correct", "yes that's right",
               "yes, that's right", "correct", "that's it"):
        return ("confirm", {})
    m = re.match(r"correction:\s*(.+)$", low)
    if m and m.group(1).strip():
        return ("correct", {"text": t[len("correction:"):].strip()})
    if low in ("practice", "practice it", "let's practice",
               "lets practice", "practice the lesson"):
        return ("practice", {})
    if low in ("prove it", "do the proof run", "proof run",
               "prove the lesson"):
        return ("prove", {})
    m = re.match(r"(?:we'?re|i'?m|it'?s)\s+stuck(?:\s*[:\-]\s*(.+))?$",
                 low)
    if m:
        return ("stuck", {"reason": (m.group(1) or "").strip()})
    if low in ("resume the lesson", "keep going",
               "carry on with the lesson"):
        return ("resume", {})
    if low in ("abandon the lesson", "stop the lesson",
               "forget the lesson", "abandon lesson"):
        return ("abandon", {})
    if low in ("lessons", "list lessons", "show lessons",
               "my lessons"):
        return ("list", {})
    m = re.match(r"(?:lesson\s+status|show\s+lesson)\s+(.+)$", low)
    if m and m.group(1).strip():
        return ("show", {"name": m.group(1).strip()})
    if low in ("lesson status", "teach me status"):
        return ("status", {})
    return None


def _current_lesson(base=None):
    """The open lesson, when exactly one is open — the turn
    belongs to it. None when none, or more than one, is open."""
    open_rows = open_lessons(base)
    if len(open_rows) == 1:
        return open_rows[0]
    return None


def handle_chat_turn(text, switches=None, paths=None, speaker="owner",
                     engine=None, base=None):
    """One teach-me turn in chat (GUI + CLI talk path). Returns
    the reply string, or None when the turn is not teach-me.

    Start and list phrases always answer. The rest only fire
    when a lesson is open in the right state — an ordinary
    turn in chat is never swallowed. A turn while a lesson is
    in repeat-back that is not a command is a correction:
    that is the step for correcting what Wren understood.
    Never raises.
    """
    try:
        root = Path(base) if base else None
        parsed = parse_teach_command(text)
        if parsed is None:
            lesson = _current_lesson(root)
            if lesson is not None \
                    and lesson.get("state") == STATE_REPEAT_BACK:
                ok, msg = apply_correction(
                    lesson.get("name"), text, speaker=speaker,
                    base=root, switches=switches)
                if ok:
                    return msg
            return None
        action, args = parsed
        if action == "list":
            rows = list_lessons(root)
            if not rows:
                return ("No lessons yet — say 'teach you <name>' "
                        "to start one.")
            return "\n".join(_status_line(row) for row in rows)
        if action == "status":
            lesson = _current_lesson(root)
            if lesson is None:
                return ("No lesson is open right now.")
            return _status_line(lesson)
        if action == "show":
            status = lesson_status(args.get("name"), base=root)
            if status is None:
                return ("There is no lesson called %r."
                        % args.get("name"))
            lesson = load_lesson(args.get("name"), base=root)
            detail = repeat_back_text(lesson) \
                if lesson.get("state") == STATE_REPEAT_BACK else ""
            return status + (("\n" + detail) if detail else "")
        if action == "start":
            blocked = switch_blocked(switches)
            if blocked:
                return blocked
            # Trust (Nov 15): when no teacher is named in the
            # turn, the teacher is the one talking — a trusted
            # person teaching in their own words is the
            # teacher, not the owner. An unknown speaker never
            # reaches here through the talk path (the trust
            # guard asks the owner first), and teacher_allowed
            # refuses them anyway when called directly.
            _teacher = args.get("teacher")
            if not _teacher and speaker not in (None, "", "owner"):
                _teacher = speaker
            _lesson, msg = start_lesson(
                args.get("name"), args.get("name"),
                teacher=_teacher,
                teacher_named_by_owner=args.get("teacher_named",
                                                False),
                base=root, switches=switches)
            return msg
        lesson = _current_lesson(root)
        if lesson is None:
            # Explicit teach-me phrases with no lesson open get
            # a plain answer; ambiguous ones ("that's right",
            # "prove it") fall through to ordinary chat.
            if action in ("step", "done"):
                return ("No lesson is open right now — say "
                        "'teach you <name>' to start one.")
            return None
        name = lesson.get("name")
        if action == "step":
            ok, msg = add_step(name, args.get("text"),
                               speaker=speaker, base=root,
                               switches=switches)
            return msg
        if action == "done":
            _text, msg = finish_showing(name, speaker=speaker,
                                        base=root,
                                        switches=switches)
            return _text if _text else msg
        if action == "correct":
            ok, msg = apply_correction(name, args.get("text"),
                                       speaker=speaker, base=root,
                                       switches=switches)
            return msg
        if action == "confirm":
            ok, msg = confirm_repeat_back(name, speaker=speaker,
                                          base=root,
                                          switches=switches)
            return msg
        if action == "practice":
            _rep, msg = practice(name, engine=engine, base=root,
                                 switches=switches)
            return msg
        if action == "prove":
            _rep, msg = prove(name, engine=engine, base=root,
                              switches=switches)
            return msg
        if action == "stuck":
            ok, msg = mark_stuck(name, args.get("reason") or
                                 "I do not know how",
                                 speaker=speaker, base=root,
                                 switches=switches)
            return msg
        if action == "resume":
            ok, msg = resume_from_stuck(name, speaker=speaker,
                                        base=root,
                                        switches=switches)
            return msg
        if action == "abandon":
            ok, msg = abandon(name, speaker=speaker, base=root,
                              switches=switches)
            return msg
        return None
    except Exception:
        return None
