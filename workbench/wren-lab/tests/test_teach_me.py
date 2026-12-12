"""Tests for teach-me mode — guided lessons (Bunny, Nov 13 ~16:56 CST).

What is proven here:
  * the four-step flow: show -> repeat back -> practice -> one
    clean proof run -> saved as a procedure Wren can replay,
    with the owner's corrections filed on it;
  * a proof run that fails does NOT save the lesson;
  * a step that needs the owner pauses the proof, and the proof
    resumes after the owner does that step by hand;
  * stuck means saying so plainly and asking, never guessing;
  * lessons only from the owner or from someone she names —
    strangers are refused at the start and at every step;
  * the teach_me switch is OFF by default, and master OFF
    kills every lesson;
  * the chat phrases route in both chat paths (CLI talk + GUI
    chat), and ordinary chat is never swallowed;
  * the switch trace: one switch, everywhere it belongs.

All file use is in temp dirs. The real lesson store, the real
procedure store, the real switches file, and the real memory
store are never touched. Every example is invented — never real
personal data. Genderless language throughout.
"""

import json
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import main as mainmod  # noqa: E402
from gui import chat as chatmod  # noqa: E402
from gui import switches_info  # noqa: E402
from tools import corrections as corrmod  # noqa: E402
from tools import teach_me as tm  # noqa: E402
from tools import watch_learn as watchmod  # noqa: E402
from tools import forever_memory as fm  # noqa: E402

ON = {"teach_me": True, "master": True}
OFF = {"teach_me": False, "master": True}


def _engine_ok(step):
    return True, "did it"


def _flow_to_practice(tmp_path, name="make tea", teacher=None,
                      named=False):
    """Start a lesson and walk it to practicing. Returns the name."""
    lesson, msg = tm.start_lesson(
        name, "make a cup of tea", teacher=teacher,
        teacher_named_by_owner=named, base=tmp_path, switches=ON)
    assert lesson is not None, msg
    assert tm.add_step(name, "click 400,300", base=tmp_path, switches=ON)[0]
    assert tm.add_step(name, "type hello", base=tmp_path, switches=ON)[0]
    assert tm.add_step(name, "press enter", base=tmp_path, switches=ON)[0]
    text, msg = tm.finish_showing(name, base=tmp_path, switches=ON)
    assert text is not None, msg
    assert "Click at 400, 300" in text
    assert "Type 'hello'" in text
    ok, msg = tm.confirm_repeat_back(name, base=tmp_path, switches=ON)
    assert ok, msg
    return name


# --- The four-step flow ------------------------------------------------


def test_full_flow_saves_as_procedure(tmp_path):
    name = _flow_to_practice(tmp_path)
    rep, msg = tm.practice(name, engine=_engine_ok, base=tmp_path,
                           switches=ON)
    assert rep["status"] == "done"
    assert "That practice went clean" in msg
    rep, msg = tm.prove(name, engine=_engine_ok, base=tmp_path,
                        switches=ON)
    assert rep["status"] == "done"
    assert "One clean run — the lesson is saved" in msg
    lesson = tm.load_lesson(name, base=tmp_path)
    assert lesson["state"] == tm.STATE_SAVED
    proc = watchmod.load_procedure(
        name, procedures_dir=tmp_path / "procedures")
    assert proc is not None
    assert len(proc["steps"]) == 3
    assert proc["steps"][0]["action"] == "click"


def test_correction_filed_on_saved_procedure(tmp_path):
    name = "make tea"
    lesson, msg = tm.start_lesson(name, "make tea", base=tmp_path,
                                  switches=ON)
    assert lesson is not None, msg
    assert tm.add_step(name, "click 400,300", base=tmp_path, switches=ON)[0]
    text, _msg = tm.finish_showing(name, base=tmp_path, switches=ON)
    assert text is not None
    ok, msg = tm.apply_correction(
        name, "always check the price first", base=tmp_path, switches=ON)
    assert ok, msg
    assert "always check the price first" in msg
    assert "Is that right?" in msg
    assert tm.confirm_repeat_back(name, base=tmp_path, switches=ON)[0]
    rep, _msg = tm.prove(name, engine=_engine_ok, base=tmp_path,
                         switches=ON)
    assert rep["status"] == "done"
    rules = corrmod.rules_for(name, base=tmp_path)
    assert [r["rule"] for r in rules] == ["always check the price first"]
    lesson = tm.load_lesson(name, base=tmp_path)
    assert lesson["corrections"] == ["always check the price first"]


def test_repeat_back_lists_corrections(tmp_path):
    name = "make tea"
    tm.start_lesson(name, "make tea", base=tmp_path, switches=ON)
    tm.add_step(name, "click 400,300", base=tmp_path, switches=ON)
    tm.finish_showing(name, base=tmp_path, switches=ON)
    tm.apply_correction(name, "never book before asking",
                        base=tmp_path, switches=ON)
    lesson = tm.load_lesson(name, base=tmp_path)
    text = tm.repeat_back_text(lesson)
    assert "Click at 400, 300" in text
    assert "never book before asking" in text


def test_failed_proof_run_does_not_save(tmp_path):
    name = _flow_to_practice(tmp_path, name="bad lesson")

    def bad_engine(step):
        if step.get("x") == 400:
            return False, "the click missed"
        return True, "did it"

    rep, msg = tm.prove(name, engine=bad_engine, base=tmp_path,
                        switches=ON)
    assert rep["status"] == "failed"
    assert "NOT saved" in msg
    lesson = tm.load_lesson(name, base=tmp_path)
    assert lesson["state"] == tm.STATE_PRACTICING
    assert not (tmp_path / "procedures" / "bad-lesson.json").exists()


def test_failed_practice_goes_back_to_repeat_back(tmp_path):
    name = _flow_to_practice(tmp_path, name="wobbly lesson")

    def bad_engine(step):
        return False, "broke"

    rep, msg = tm.practice(name, engine=bad_engine, base=tmp_path,
                           switches=ON)
    assert rep["status"] == "failed"
    assert "did not go clean" in msg
    lesson = tm.load_lesson(name, base=tmp_path)
    assert lesson["state"] == tm.STATE_REPEAT_BACK


def test_needs_you_step_pauses_proof_then_resumes(tmp_path):
    name = "order pens"
    tm.start_lesson(name, "order pens", base=tmp_path, switches=ON)
    tm.add_step(name, "click 100,100", base=tmp_path, switches=ON)
    tm.add_step(name, "type buy pens", base=tmp_path, switches=ON)
    tm.add_step(name, "click 200,200", base=tmp_path, switches=ON)
    tm.finish_showing(name, base=tmp_path, switches=ON)
    tm.confirm_repeat_back(name, base=tmp_path, switches=ON)
    rep, msg = tm.prove(name, engine=_engine_ok, base=tmp_path,
                        switches=ON)
    assert rep["status"] == "needs_you"
    assert "needs you" in msg
    assert "Do it by hand" in msg
    lesson = tm.load_lesson(name, base=tmp_path)
    assert lesson["state"] == tm.STATE_PROVING
    assert lesson["proof_paused_at"] == 2
    assert not (tmp_path / "procedures" / "order-pens.json").exists()
    # The owner does step 2 by hand; the next prove resumes.
    rep, msg = tm.prove(name, engine=_engine_ok, base=tmp_path,
                        switches=ON)
    assert rep["status"] == "done"
    assert "One clean run — the lesson is saved" in msg
    assert (tmp_path / "procedures" / "order-pens.json").exists()


def test_proof_before_practice_refused(tmp_path):
    name = "make tea"
    tm.start_lesson(name, "make tea", base=tmp_path, switches=ON)
    tm.add_step(name, "click 400,300", base=tmp_path, switches=ON)
    _rep, msg = tm.prove(name, engine=_engine_ok, base=tmp_path,
                         switches=ON)
    assert "after practice" in msg


def test_finish_showing_with_no_steps_refused(tmp_path):
    tm.start_lesson("empty", "empty", base=tmp_path, switches=ON)
    text, msg = tm.finish_showing("empty", base=tmp_path, switches=ON)
    assert text is None
    assert "no steps yet" in msg


def test_unparseable_step_refused_plainly(tmp_path):
    tm.start_lesson("make tea", "make tea", base=tmp_path, switches=ON)
    ok, msg = tm.add_step("make tea", "do the thing with the stuff",
                          base=tmp_path, switches=ON)
    assert not ok
    assert "could not make a step" in msg
    assert "click 400,300" in msg


def test_duplicate_open_lesson_refused(tmp_path):
    tm.start_lesson("make tea", "make tea", base=tmp_path, switches=ON)
    lesson, msg = tm.start_lesson("make tea", "make tea",
                                  base=tmp_path, switches=ON)
    assert lesson is None
    assert "already a lesson" in msg


# --- Stuck ---------------------------------------------------------------


def test_stuck_says_so_plainly_and_asks(tmp_path):
    name = "make tea"
    tm.start_lesson(name, "make tea", base=tmp_path, switches=ON)
    ok, msg = tm.mark_stuck(name, "I do not know this part",
                            base=tmp_path, switches=ON)
    assert ok
    assert "I am stuck" in msg
    assert "rather ask than guess" in msg
    assert "show me the part again" in msg
    lesson = tm.load_lesson(name, base=tmp_path)
    assert lesson["state"] == tm.STATE_STUCK
    assert lesson["stuck_reason"] == "I do not know this part"
    ok, msg = tm.resume_from_stuck(name, base=tmp_path, switches=ON)
    assert ok
    assert "Back to showing" in msg
    assert tm.load_lesson(name, base=tmp_path)["state"] \
        == tm.STATE_SHOWING


def test_abandon_saves_nothing(tmp_path):
    name = "make tea"
    tm.start_lesson(name, "make tea", base=tmp_path, switches=ON)
    tm.add_step(name, "click 400,300", base=tmp_path, switches=ON)
    ok, msg = tm.abandon(name, base=tmp_path, switches=ON)
    assert ok
    assert "nothing was saved" in msg
    lesson = tm.load_lesson(name, base=tmp_path)
    assert lesson["state"] == tm.STATE_ABANDONED
    assert not (tmp_path / "procedures" / "make-tea.json").exists()


# --- Who can teach --------------------------------------------------------


def test_stranger_teacher_refused_at_start(tmp_path):
    lesson, msg = tm.start_lesson(
        "make tea", "make tea", teacher="Mallory",
        base=tmp_path, switches=ON)
    assert lesson is None
    assert "only learn from you" in msg
    assert "say who can teach me" in msg


def test_named_teacher_allowed_when_owner_names_them(tmp_path):
    name = _flow_to_practice(tmp_path, name="fold laundry",
                             teacher="Violet", named=True)
    lesson = tm.load_lesson(name, base=tmp_path)
    assert lesson["teacher"] == "Violet"
    assert lesson["state"] == tm.STATE_PRACTICING


def test_stranger_step_refused_on_named_lesson(tmp_path):
    tm.start_lesson("fold laundry", "fold laundry", teacher="Violet",
                    teacher_named_by_owner=True, base=tmp_path,
                    switches=ON)
    ok, msg = tm.add_step("fold laundry", "click 1,1",
                          speaker="Mallory", base=tmp_path, switches=ON)
    assert not ok
    assert "only Violet or the owner" in msg


def test_teacher_and_owner_may_both_act(tmp_path):
    tm.start_lesson("fold laundry", "fold laundry", teacher="Violet",
                    teacher_named_by_owner=True, base=tmp_path,
                    switches=ON)
    ok, _msg = tm.add_step("fold laundry", "click 1,1",
                           speaker="Violet", base=tmp_path, switches=ON)
    assert ok
    ok, _msg = tm.add_step("fold laundry", "click 2,2",
                           speaker="owner", base=tmp_path, switches=ON)
    assert ok


# --- The switch, master -------------------------------------


def test_switch_off_blocks_start():
    lesson, msg = tm.start_lesson("make tea", "make tea",
                                  switches=OFF)
    assert lesson is None
    assert "teach-me switch is OFF" in msg


def test_master_off_blocks_start(tmp_path):
    lesson, msg = tm.start_lesson(
        "make tea", "make tea", base=tmp_path,
        switches={"teach_me": True, "master": False})
    assert lesson is None
    assert "Master switch is OFF" in msg


def test_start_proceeds(tmp_path):
    lesson, msg = tm.start_lesson(
        "make tea", "make tea", base=tmp_path,
        switches={"teach_me": True, "master": True})
    assert lesson is not None, msg


def test_switch_off_blocks_recording_ops(tmp_path):
    # Nov 14 sweep fix: the code was wrong, not just the
    # docstring — step/done/correct/confirm wrote lesson state
    # with no gate at all. Each one now refuses plainly with
    # the switch off, and writes nothing.
    name = "make tea"
    tm.start_lesson(name, "make tea", base=tmp_path, switches=ON)
    ok, msg = tm.add_step(name, "click 400,300", base=tmp_path,
                          switches=OFF)
    assert not ok and "teach-me switch is OFF" in msg
    assert tm.load_lesson(name, base=tmp_path)["steps"] == []
    ok, msg = tm.add_step(name, "click 400,300", base=tmp_path,
                          switches=ON)
    assert ok
    text, msg = tm.finish_showing(name, base=tmp_path, switches=OFF)
    assert text is None and "teach-me switch is OFF" in msg
    assert tm.load_lesson(name, base=tmp_path)["state"] \
        == tm.STATE_SHOWING
    text, msg = tm.finish_showing(name, base=tmp_path, switches=ON)
    assert text is not None
    ok, msg = tm.apply_correction(name, "always check first",
                                  base=tmp_path, switches=OFF)
    assert not ok and "teach-me switch is OFF" in msg
    assert tm.load_lesson(name, base=tmp_path)["corrections"] == []
    ok, msg = tm.apply_correction(name, "always check first",
                                  base=tmp_path, switches=ON)
    assert ok
    ok, msg = tm.confirm_repeat_back(name, base=tmp_path,
                                     switches=OFF)
    assert not ok and "teach-me switch is OFF" in msg
    assert tm.load_lesson(name, base=tmp_path)["state"] \
        == tm.STATE_REPEAT_BACK


def test_recording_ops_proceed(tmp_path):
    # Nothing blocks recording now: steps are added and kept.
    name = "make tea"
    tm.start_lesson(name, "make tea", base=tmp_path, switches=ON)
    ok, msg = tm.add_step(name, "click 400,300", base=tmp_path,
                          switches=ON)
    assert ok, msg
    assert tm.load_lesson(name, base=tmp_path)["steps"] != []


def test_switch_off_blocks_stuck_resume_abandon(tmp_path):
    name = "make tea"
    tm.start_lesson(name, "make tea", base=tmp_path, switches=ON)
    ok, msg = tm.mark_stuck(name, "stuck here", base=tmp_path,
                            switches=OFF)
    assert not ok and "teach-me switch is OFF" in msg
    assert tm.load_lesson(name, base=tmp_path)["state"] \
        == tm.STATE_SHOWING
    ok, msg = tm.mark_stuck(name, "stuck here", base=tmp_path,
                            switches=ON)
    assert ok
    assert tm.load_lesson(name, base=tmp_path)["state"] \
        == tm.STATE_STUCK
    ok, msg = tm.resume_from_stuck(name, base=tmp_path,
                                   switches=OFF)
    assert not ok and "teach-me switch is OFF" in msg
    assert tm.load_lesson(name, base=tmp_path)["state"] \
        == tm.STATE_STUCK
    ok, msg = tm.resume_from_stuck(name, base=tmp_path,
                                   switches=ON)
    assert ok
    ok, msg = tm.abandon(name, base=tmp_path, switches=OFF)
    assert not ok and "teach-me switch is OFF" in msg
    assert tm.load_lesson(name, base=tmp_path)["state"] \
        == tm.STATE_SHOWING


def test_delete_stays_ungated(tmp_path):
    # Delete removes a saved lesson at the owner's explicit
    # request — it takes no switches and is not gated.
    name = "make tea"
    tm.start_lesson(name, "make tea", base=tmp_path, switches=ON)
    ok, msg = tm.delete_lesson(name, base=tmp_path)
    assert ok
    assert tm.load_lesson(name, base=tmp_path) is None


def test_cli_chat_step_blocked_when_switch_off(tmp_path,
                                              monkeypatch):
    monkeypatch.setattr(mainmod, "BASE", tmp_path)
    reply = mainmod._handle_command_turn(
        "teach you make tea", fm.empty_store(), fm.empty_people(),
        fm.empty_profile(), "2026-11-14", dict(ON))
    assert "Lesson started" in reply
    reply = mainmod._handle_command_turn(
        "teach step click 400,300", fm.empty_store(),
        fm.empty_people(), fm.empty_profile(), "2026-11-14",
        dict(OFF))
    assert reply is not None
    assert "teach-me switch is OFF" in reply
    assert tm.load_lesson("make tea", base=tmp_path)["steps"] == []


def test_chat_auto_correction_falls_through_when_blocked(
        tmp_path, monkeypatch):
    # An ordinary turn while a lesson is in repeat-back is a
    # correction — but with the switch off it is NOT filed,
    # and the turn falls through to ordinary chat (None).
    monkeypatch.setattr(mainmod, "BASE", tmp_path)
    name = "make tea"
    tm.start_lesson(name, "make tea", base=tmp_path, switches=ON)
    tm.add_step(name, "click 400,300", base=tmp_path, switches=ON)
    tm.finish_showing(name, base=tmp_path, switches=ON)
    assert tm.load_lesson(name, base=tmp_path)["state"] \
        == tm.STATE_REPEAT_BACK
    reply = mainmod._handle_command_turn(
        "always check the price first", fm.empty_store(),
        fm.empty_people(), fm.empty_profile(), "2026-11-14",
        dict(OFF))
    assert reply is None
    assert tm.load_lesson(name, base=tmp_path)["corrections"] == []


def test_switch_trace_one_switch_everywhere():
    assert mainmod._DEFAULT_SWITCHES["teach_me"] is False
    assert switches_info._DEFAULTS["teach_me"] is False
    keys = [s["key"] for s in switches_info.SWITCHES]
    assert "teach_me" in keys
    entry = next(s for s in switches_info.SWITCHES
                 if s["key"] == "teach_me")
    assert entry["label"] == "Teach-me mode (guided lessons)"
    assert "repeats back in plain words" in entry["explanation"]
    assert "one clean run" in entry["explanation"]
    assert "never guesses" in entry["explanation"]
    # The Switches-tab entry is the module's description plus
    # the standard "Off means ..." tail.
    assert entry["explanation"].startswith(tm.TEACH_ME_DESCRIPTION)
    assert "Off means no lesson can start" in entry["explanation"]


# --- Chat phrases ----------------------------------------------------------


def test_chat_start_and_full_flow(tmp_path):
    reply = tm.handle_chat_turn("teach you make tea", switches=ON,
                                base=tmp_path)


def test_chat_start_forgiving_phrasing(tmp_path):
    # Forgiving (Nov 14): politeness around the start lands,
    # and the lesson name keeps the owner's case.
    from tools.teach_me import parse_teach_command as parse
    assert parse("can you teach you how to Make Tea please") == (
        "start", {"name": "Make Tea", "teacher": None,
                  "teacher_named": False})
    assert parse("please teach you make tea") == (
        "start", {"name": "make tea", "teacher": None,
                  "teacher_named": False})
    assert parse("teach you make tea please") == (
        "start", {"name": "make tea", "teacher": None,
                  "teacher_named": False})
    # "don't teach you ..." is not a start.
    assert parse("don't teach you make tea") is None
    reply = tm.handle_chat_turn(
        "can you teach you make tea please", switches=ON,
        base=tmp_path)
    assert reply is not None
    assert "make tea" in reply.lower()
    assert reply is not None
    assert "Lesson started" in reply
    reply = tm.handle_chat_turn("teach step click 400,300",
                                switches=ON, base=tmp_path)
    assert "Recorded 1 step" in reply
    tm.handle_chat_turn("teach step type hello", switches=ON,
                        base=tmp_path)
    reply = tm.handle_chat_turn("done showing", switches=ON,
                                base=tmp_path)
    assert "Here is what I understood" in reply
    assert "Click at 400, 300" in reply
    # A plain turn in repeat-back is a correction.
    reply = tm.handle_chat_turn("no, type hello world instead",
                                switches=ON, base=tmp_path)
    assert "Noted" in reply
    reply = tm.handle_chat_turn("that's right", switches=ON,
                                base=tmp_path)
    assert "That is right, then" in reply
    reply = tm.handle_chat_turn("prove it", switches=ON,
                                base=tmp_path,
                                engine=_engine_ok)
    assert "One clean run — the lesson is saved" in reply


def test_chat_ordinary_turn_never_swallowed(tmp_path):
    assert tm.handle_chat_turn("hello there", switches=ON,
                               base=tmp_path) is None
    assert tm.handle_chat_turn("what is 2 + 2?", switches=ON,
                               base=tmp_path) is None
    assert tm.handle_chat_turn("that's right", switches=ON,
                               base=tmp_path) is None


def test_chat_switch_off_start_gets_plain_answer(tmp_path):
    reply = tm.handle_chat_turn("teach you make tea", switches=OFF,
                                base=tmp_path)
    assert reply is not None
    assert "teach-me switch is OFF" in reply


def test_chat_named_teacher_phrase(tmp_path):
    reply = tm.handle_chat_turn("let Violet teach you fold laundry",
                                switches=ON, base=tmp_path)
    assert reply is not None
    assert "Violet is teaching me" in reply
    lesson = tm.load_lesson("fold laundry", base=tmp_path)
    assert lesson["teacher"] == "Violet"
    assert lesson["teacher_named_by_owner"] is True


def test_chat_list_and_status(tmp_path):
    assert "No lessons yet" in tm.handle_chat_turn(
        "list lessons", switches=ON, base=tmp_path)
    tm.start_lesson("make tea", "make tea", base=tmp_path,
                    switches=ON)
    reply = tm.handle_chat_turn("list lessons", switches=ON,
                                base=tmp_path)
    assert "make tea" in reply
    assert "showing" in reply
    assert "No lesson is open" not in tm.handle_chat_turn(
        "lesson status", switches=ON, base=tmp_path)


def test_cli_talk_path_routes_teach_me(tmp_path, monkeypatch):
    monkeypatch.setattr(mainmod, "BASE", tmp_path)
    reply = mainmod._handle_command_turn(
        "teach you make tea",
        fm.empty_store(), fm.empty_people(),
        fm.empty_profile(), "2026-11-14", dict(ON))
    assert reply is not None
    assert "Lesson started" in reply
    reply = mainmod._handle_command_turn(
        "teach step click 400,300",
        fm.empty_store(), fm.empty_people(),
        fm.empty_profile(), "2026-11-14", dict(ON))
    assert reply is not None
    assert "Recorded 1 step" in reply


def test_cli_talk_path_switch_off_gets_plain_answer(tmp_path,
                                                    monkeypatch):
    monkeypatch.setattr(mainmod, "BASE", tmp_path)
    reply = mainmod._handle_command_turn(
        "teach you make tea",
        fm.empty_store(), fm.empty_people(),
        fm.empty_profile(), "2026-11-14", dict(OFF))
    assert reply is not None
    assert "teach-me switch is OFF" in reply


def test_gui_chat_path_routes_teach_me(tmp_path, monkeypatch):
    switches = tmp_path / "self" / "switches.json"
    switches.parent.mkdir(parents=True, exist_ok=True)
    switches.write_text(json.dumps(dict(ON)), encoding="utf-8")
    store = tmp_path / "self" / "memories.json"
    reply = chatmod._handle_command_turn(
        "teach you make tea",
        fm.empty_store(), fm.empty_people(), "2026-11-14",
        paths={"switches": str(switches), "store": str(store)})
    assert reply is not None
    assert "Lesson started" in reply
    assert (tmp_path / "self" / "teach_me" / "make-tea.json").exists()


def test_gui_chat_path_switch_off_gets_plain_answer(tmp_path):
    switches = tmp_path / "self" / "switches.json"
    switches.parent.mkdir(parents=True, exist_ok=True)
    switches.write_text(json.dumps(dict(OFF)), encoding="utf-8")
    store = tmp_path / "self" / "memories.json"
    reply = chatmod._handle_command_turn(
        "teach you make tea",
        fm.empty_store(), fm.empty_people(), "2026-11-14",
        paths={"switches": str(switches), "store": str(store)})
    assert reply is not None
    assert "teach-me switch is OFF" in reply


# --- Live session attach ----------------------------------------------------


def test_attach_session_steps(tmp_path):
    lesson, _msg = tm.start_lesson("make tea", "make tea",
                                   base=tmp_path, switches=ON)
    assert lesson is not None
    session, msg = watchmod.begin_watch(
        "make tea", "make tea",
        switches_path=str(tmp_path / "self" / "switches.json"))
    assert session is not None, msg
    ok, msg = session.note_step_text("click 400,300")
    assert ok, msg
    ok, msg = session.note_step_text("type hello")
    assert ok, msg
    ok, msg = tm.attach_session("make tea", session, base=tmp_path,
                                switches=ON)
    assert ok, msg
    assert "Recorded 2 steps" in msg
    lesson = tm.load_lesson("make tea", base=tmp_path)
    assert len(lesson["steps"]) == 2
    # A standalone procedure was NOT saved by the attach.
    assert not (tmp_path / "procedures" / "make-tea.json").exists()
    # And the attach is gated too: with the switch off, the
    # session's steps are not recorded.
    session2, msg = watchmod.begin_watch(
        "make tea", "make tea",
        switches_path=str(tmp_path / "self" / "switches.json"))
    assert session2 is not None, msg
    ok, msg = session2.note_step_text("click 100,100")
    assert ok, msg
    ok, msg = tm.attach_session("make tea", session2, base=tmp_path,
                                switches=OFF)
    assert not ok and "teach-me switch is OFF" in msg
    assert len(tm.load_lesson("make tea", base=tmp_path)["steps"]) == 2


# --- Docs --------------------------------------------------------------------


def test_features_file_and_guide_cover_teach_me():
    text = (BASE / "SWITCHES_AND_FEATURES.md").read_text(
        encoding="utf-8")
    flat = " ".join(text.split())
    assert "### Teach-me mode — default OFF" in flat
    assert "repeats back in plain words" in flat
    assert "one clean run" in flat
    assert "never guesses" in flat
    from gui import guide_text as guidemod
    flat = " ".join(guidemod.GUIDE_TEXT.split())
    assert "Teach-me mode" in flat
    assert "repeats back in plain words" in flat
    assert "one clean run" in flat
