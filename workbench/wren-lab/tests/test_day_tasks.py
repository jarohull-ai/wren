"""Tests for the V36 day-of-work skeleton (tools/day_tasks.py):
the task-file reader, the durable day-state file, the day
report, and the day report as a letter.

Everything here uses tmp dirs: no test writes into the tree's
real self/ or Desktop. Live proof — a real Desktop file, a
real day run on her T430 — is device-gated and NOT proven
here; these tests prove the SHAPE (finding, parsing,
classifying, day-state, report, letter) with stand-ins.
"""

import json
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import day_tasks as dt


def _desktop(tmp_path, files):
    desk = tmp_path / "Desktop"
    desk.mkdir(parents=True)
    for name, text in files.items():
        (desk / name).write_text(text, encoding="utf-8")
    return desk


def _items(*texts):
    return [{"text": t, "line": i + 1, "status": "todo",
             "reason": None, "kind": "safe"}
            for i, t in enumerate(texts)]


# --- The forgiving name match --------------------------------------

def test_taskes_matches_tasks(tmp_path):
    desk = _desktop(tmp_path, {"tasks.txt": "Write the list\n"})
    path, score, method = dt.find_task_file_detail(desk, "tasks")
    assert path is not None and path.name == "tasks.txt"
    assert method in ("exact", "fuzzy", "similar")
    assert score >= 0.75


def test_my_tasks_matches_and_txt_beats_md(tmp_path):
    desk = _desktop(tmp_path, {"my tasks.md": "a\n",
                               "tasks.txt": "b\n"})
    path, _s, _m = dt.find_task_file_detail(desk, "tasks")
    assert path.name == "tasks.txt"


def test_no_tasks_file_is_a_plain_no(tmp_path):
    desk = _desktop(tmp_path, {"shopping.txt": "milk\n"})
    path, _s, reason = dt.find_task_file_detail(desk, "tasks")
    assert path is None
    assert "could not find" in reason


def test_no_desktop_is_a_plain_no(tmp_path):
    path, _s, reason = dt.find_task_file_detail(
        tmp_path / "no-such-desktop", "tasks")
    assert path is None
    assert "Desktop" in reason


# --- Parsing: one task per line, plain text only -------------------

def test_parse_numbered_bulleted_and_bare_lines():
    parsed = dt.parse_task_text(
        "1. Write the shopping list\n"
        "- Tidy the desk\n"
        "Research fence prices\n")
    assert [i["text"] for i in parsed["items"]] == [
        "Write the shopping list", "Tidy the desk",
        "Research fence prices"]
    # V36, day fix7 (Nov 18): "Tidy the desk" needs hands in
    # the real world, so it parses as needs-you; the file and
    # research items stay todo.
    assert [i["status"] for i in parsed["items"]] == [
        "todo", "needs_you", "todo"]


def test_parse_skips_blanks_headings_and_separators():
    parsed = dt.parse_task_text(
        "# Today's tasks\n\n1. Write the list\n---\n2. Tidy up\n")
    assert [i["text"] for i in parsed["items"]] == [
        "Write the list", "Tidy up"]
    assert len(parsed["skipped"]) == 2  # heading + separator


def test_parse_ticked_line_is_done_with_the_tick_as_proof():
    parsed = dt.parse_task_text("- [x] Feed the cat\n- [ ] Water the plants\n")
    assert parsed["items"][0]["status"] == "done"
    assert "ticked off" in (parsed["items"][0]["proof"] or "")
    # V36, day fix7 (Nov 18): the unticked line is physical
    # work — it parses as needs-you, not todo.
    assert parsed["items"][1]["status"] == "needs_you"
    assert "hands in the real world" in (
        parsed["items"][1]["reason"] or "")


def test_unparseable_lines_are_needs_you_never_guessed():
    parsed = dt.parse_task_text("???\nstuff\nWhat should I do?\n")
    assert all(i["status"] == "needs_you" for i in parsed["items"])
    assert all(i["reason"] for i in parsed["items"])


def test_gated_items_wait_safe_items_run():
    parsed = dt.parse_task_text(
        "Write the shopping list\n"
        "Buy milk\n"
        "Email Violet about the EP\n"
        "Log in to the bank\n"
        "Delete the old photos\n")
    kinds = {i["text"]: (i["status"], i["kind"])
             for i in parsed["items"]}
    assert kinds["Write the shopping list"] == ("todo", "safe")
    assert kinds["Buy milk"][0] == "needs_you"
    assert kinds["Email Violet about the EP"][0] == "needs_you"
    assert kinds["Log in to the bank"][0] == "needs_you"
    assert kinds["Delete the old photos"][0] == "needs_you"


def test_classify_item_delete_is_gated():
    kind, reason = dt.classify_item("Delete the old backups")
    assert kind == "needs_you"
    assert "delet" in reason


def test_classify_item_physical_work_needs_you():
    # V36, day fix7 (Nov 18): day run #7 proved the cost of
    # handing physical work to the brain — it invented program
    # steps for watering plants and tidying a desk. Hands in
    # the real world go straight to needs-you.
    for item in ("Water the tomato plants", "Tidy the desk",
                 "Clean the kitchen", "Feed the dog",
                 "Wash the dishes"):
        kind, reason = dt.classify_item(item)
        assert kind == "needs_you", item
        assert "hands in the real world" in reason, item


def test_classify_item_digital_lookalikes_stay_safe():
    # The physical rule must not catch file work: tidying the
    # desktop and sorting files are things Wren CAN do.
    for item in ("Tidy the desktop", "Sort the files",
                 "Clean up the downloads",
                 "Write a shopping list with milk, bread, and eggs"):
        kind, _reason = dt.classify_item(item)
        assert kind == "safe", item


def test_read_task_file_empty_is_an_error(tmp_path):
    path = tmp_path / "tasks.txt"
    path.write_text("\n\n", encoding="utf-8")
    parsed, err = dt.read_task_file(path)
    assert parsed is None
    assert "no tasks" in err


# --- Day-state: a file on disk --------------------------------------

def test_day_state_round_trips_and_holds_the_fields(tmp_path):
    state = dt.new_day_state(
        "handle my work for the day", "handle my work for the day",
        _items("Write the list", "Tidy the desk"),
        today="2026-11-17")
    assert state["instruction"] == "handle my work for the day"
    assert state["may_figure_out_more_steps"] is True
    assert state["current"] == {"item_index": None,
                                "item_text": None, "step": None}
    assert state["missed"] is False
    assert state["last_verified_success"] is None
    assert all(i["steps_done"] == [] and i["steps_to_do"] == []
               and i["steps_likely"] == []
               for i in state["items"])
    ok, path = dt.save_day_state(state, base=tmp_path)
    assert ok
    loaded, err = dt.load_day_state("2026-11-17", base=tmp_path)
    assert err is None
    assert loaded["items"][0]["text"] == "Write the list"
    assert Path(path).name == "day-2026-11-17.json"


def test_day_state_re_read_fresh_before_every_item(tmp_path):
    state = dt.new_day_state(
        "handle my work", "handle my work for the day",
        _items("Write the list", "Tidy the desk"),
        today="2026-11-17")
    dt.save_day_state(state, base=tmp_path)
    # Another pass changes the file on disk; the fresh re-read
    # sees it — the runner never trusts a stale copy.
    on_disk, _ = dt.load_day_state("2026-11-17", base=tmp_path)
    dt.update_item(on_disk, 0, "done")
    dt.save_day_state(on_disk, base=tmp_path)
    ctx = dt.day_context(
        dt.load_day_state("2026-11-17", base=tmp_path)[0])
    assert ctx["done"] == ["Write the list"]
    assert ctx["next"] == "Tidy the desk"
    assert "trajectory" not in str(ctx).lower()
    assert ctx["may_figure_out_more_steps"] is True


def test_update_item_rejects_bad_status_and_index(tmp_path):
    state = dt.new_day_state("do it", "handle my work for the day",
                             _items("Write the list"),
                             today="2026-11-17")
    _s, err = dt.update_item(state, 0, "finished")
    assert err is not None
    _s, err = dt.update_item(state, 5, "done")
    assert err is not None
    assert state["items"][0]["status"] == "todo"


def test_set_current_and_emergent_steps(tmp_path):
    state = dt.new_day_state("do it", "handle my work for the day",
                             _items("Write the list"),
                             today="2026-11-17")
    _s, err = dt.set_current(state, 0, "Open the file")
    assert err is None
    assert state["current"]["step"] == "Open the file"
    assert state["items"][0]["status"] == "doing"
    _s, err = dt.record_item_steps(
        state, 0, steps_to_do=["Open the file", "Write the list"],
        steps_likely=["Check the spelling"])
    assert err is None
    _s, err = dt.add_emergent_step(state, 0, "Look up the address")
    assert err is None
    assert "Look up the address" in state["items"][0]["steps_to_do"]
    # An emergent step already listed is not added twice.
    dt.add_emergent_step(state, 0, "Open the file")
    assert state["items"][0]["steps_to_do"].count("Open the file") == 1
    # Steps sync from a steps-engine job dict.
    job = {"id": "steps-x", "steps": [
        {"text": "Open the file", "status": "done"},
        {"text": "Write the list", "status": "open"}]}
    dt.sync_item_steps_from_job(state, 0, job)
    assert state["items"][0]["steps_done"] == ["Open the file"]
    assert state["items"][0]["steps_to_do"] == [
        "Write the list", "Look up the address"]
    assert state["items"][0]["job_id"] == "steps-x"


# --- Proof on every run ---------------------------------------------

def test_mark_item_done_needs_proof(tmp_path):
    state = dt.new_day_state("do it", "handle my work for the day",
                             _items("Write the list"),
                             today="2026-11-17")
    _s, err = dt.mark_item_done(state, 0, "")
    assert err is not None
    assert "proof" in err
    assert state["items"][0]["status"] == "todo"
    assert state["items"][0]["last_verified_success"] is None
    _s, err = dt.mark_item_done(
        state, 0, "verified: read shopping.txt back (42 bytes)")
    assert err is None
    assert state["items"][0]["status"] == "done"
    assert state["items"][0]["proof"].startswith("verified:")
    assert state["items"][0]["last_verified_success"] is not None


def test_failure_and_skip_never_stamp_a_success(tmp_path):
    state = dt.new_day_state("do it", "handle my work for the day",
                             _items("Write the list", "Tidy the desk"),
                             today="2026-11-17")
    dt.update_item(state, 0, "failed", reason="the file was locked")
    dt.update_item(state, 1, "skipped", reason="missed — machine off")
    assert state["items"][0]["last_verified_success"] is None
    assert state["items"][1]["last_verified_success"] is None
    assert state["last_verified_success"] is None
    _s, err = dt.record_verified_success(state, when="2026-11-17T10:00:00")
    assert err is None
    assert state["last_verified_success"] == "2026-11-17T10:00:00"


# --- Missed runs are skipped, never dropped --------------------------

def test_missed_items_are_skipped_with_a_reason(tmp_path):
    state = dt.new_day_state("do it", "handle my work for the day",
                             _items("Write the list", "Tidy the desk"),
                             today="2026-11-17")
    dt.update_item(state, 1, "done")
    _s, err = dt.record_missed_items(state, "the machine was asleep")
    assert err is None
    assert state["missed"] is True
    assert state["items"][0]["status"] == "skipped"
    assert "missed" in (state["items"][0]["reason"] or "")
    assert state["items"][1]["status"] == "done"  # done stays done


def test_new_missed_day_state_is_a_record_on_disk(tmp_path):
    state, err = dt.new_missed_day_state(
        "2026-11-16", base=tmp_path, reason="the app was closed")
    assert err is None
    assert state["missed"] is True
    assert state["items"] == []
    loaded, err = dt.load_day_state("2026-11-16", base=tmp_path)
    assert loaded["missed"] is True
    report = dt.format_day_report(loaded)
    assert "MISSED" in report


def test_already_ran_is_the_idempotency_check(tmp_path):
    assert dt.already_ran("2026-11-17", base=tmp_path) is False
    state = dt.new_day_state("do it", "handle my work for the day",
                             _items("Write the list"),
                             today="2026-11-17")
    dt.save_day_state(state, base=tmp_path)
    assert dt.already_ran("2026-11-17", base=tmp_path) is True
    assert dt.already_ran("2026-11-17", base=tmp_path,
                           routine_name="morning") is False


# --- Yesterday's report, read before today starts --------------------

def test_yesterday_context_is_in_the_fresh_re_read(tmp_path):
    yday = dt.new_day_state(
        "handle my work", "handle my work for the day",
        _items("Write the list"), today="2026-11-16")
    dt.update_item(yday, 0, "needs_you", reason="needs a login")
    dt.save_day_state(yday, base=tmp_path)
    today = dt.new_day_state(
        "handle my work", "handle my work for the day",
        _items("Tidy the desk"), today="2026-11-17")
    ctx = dt.day_context(today, base=tmp_path)
    assert ctx["yesterday"] is not None
    assert ctx["yesterday"]["date"] == "2026-11-16"
    assert "Write the list" in ctx["yesterday"]["report"]
    assert ctx["yesterday"]["needs_you"][0][0] == "Write the list"
    # No base given: no yesterday — the re-read needs the disk.
    assert dt.day_context(today)["yesterday"] is None
    # No yesterday on disk: a plain error, never an invention.
    # (2026-11-15's yesterday is 2026-11-14, which was never saved.)
    rep, err = dt.yesterday_context("2026-11-15", base=tmp_path)
    assert rep is None and err is not None


# --- Routine runs are day-states --------------------------------------

def test_routine_run_is_a_day_state(tmp_path):
    state = dt.new_routine_state(
        "Morning check", _items("Check the inbox", "Water the plants"),
        finish_line="inbox checked and plants watered",
        slot="2026-11-17 08:00", today="2026-11-17")
    assert state["kind"] == "routine"
    assert state["routine_name"] == "Morning check"
    assert state["instruction"] == "Morning check"
    assert state["canonical_intent"] == "run routine Morning check"
    assert state["finish_line"] == "inbox checked and plants watered"
    assert state["slot"] == "2026-11-17 08:00"
    assert state["may_figure_out_more_steps"] is True
    ok, path = dt.save_day_state(state, base=tmp_path)
    assert ok
    assert Path(path).name == "routine-morning-check-2026-11-17.json"
    loaded, err = dt.load_day_state(
        "2026-11-17", base=tmp_path, routine_name="Morning check")
    assert err is None
    assert loaded["kind"] == "routine"
    report = dt.format_day_report(loaded)
    assert "Routine 'Morning check'" in report
    assert "Done means: inbox checked and plants watered" in report


# --- The day report ----------------------------------------------------

def test_day_report_lists_everything_and_hides_nothing(tmp_path):
    state = dt.new_day_state(
        "handle my work for the day", "handle my work for the day",
        _items("Write the list", "Buy milk", "Tidy the desk"),
        today="2026-11-17")
    dt.mark_item_done(state, 0, "verified: read list.txt back")
    dt.update_item(state, 1, "needs_you",
                   reason="buying needs you")
    dt.update_item(state, 2, "failed", reason="the file was locked")
    report = dt.format_day_report(state)
    assert "Done 1, failed 1, skipped 0, needs you 1." in report
    assert "Write the list — proof: verified: read list.txt back" \
        in report
    assert "Tidy the desk — the file was locked" in report
    assert "Buy milk — buying needs you" in report
    assert "Still to do (0):" in report


def test_record_item_lesson_writes_one_lesson(tmp_path):
    ok, msg = dt.record_item_lesson(
        "Tidy the desk", "the file was locked", base=tmp_path)
    assert ok, msg
    from tools import corrections as corr
    lessons = corr.lessons_for("day-work", base=tmp_path)
    assert len(lessons) == 1
    assert "Tidy the desk" in lessons[0]["rule"]
    assert "the file was locked" in lessons[0]["rule"]


# --- The day report as a letter ----------------------------------------

def _letter_tree(tmp_path):
    root = tmp_path / "tree"
    (root / "self").mkdir(parents=True)
    (root / "self" / "switches.json").write_text(
        json.dumps({"master": True}),
        encoding="utf-8")
    return root


def test_day_letter_goes_in_the_letters_folder(tmp_path):
    root = _letter_tree(tmp_path)
    # Parsed items, so the gated ones really are needs-you
    # (a hand-built item list would leave them "todo").
    parsed = dt.parse_task_text(
        "Write the list\nBuy milk\nLog in to the bank\n")
    state = dt.new_day_state(
        "handle my work for the day", "handle my work for the day",
        parsed["items"], today="2026-11-17")
    dt.mark_item_done(state, 0, "verified: read list.txt back")
    res = dt.write_day_letter(state, base=root, today="2026-11-17")
    assert res["ok"], res
    letter = Path(res["path"])
    assert letter.is_file()
    assert letter.parent.name == "outbox"
    text = letter.read_text(encoding="utf-8")
    # What it couldn't do, in plain words, with what blocked it.
    assert "Buy milk" in text
    assert "Log in to the bank" in text
    # What it can do: the done item rides in the spark line.
    assert "Write the list" in text
    # Numbered questions she can answer by number.
    assert "1. For 'Buy milk'" in text
    # The state remembers the letter.
    assert state["letter_path"] == res["path"]
    # A second call does not write a second letter.
    res2 = dt.write_day_letter(state, base=root, today="2026-11-17")
    assert res2["ok"]
    assert res2["path"] == res["path"]
    assert len(list((root / "self" / "noor" / "outbox").glob("*.md"))) == 1


def test_no_waiting_items_means_no_letter(tmp_path):
    root = _letter_tree(tmp_path)
    state = dt.new_day_state(
        "handle my work", "handle my work for the day",
        _items("Write the list"), today="2026-11-17")
    dt.mark_item_done(state, 0, "verified: read list.txt back")
    res = dt.write_day_letter(state, base=root, today="2026-11-17")
    assert not res["ok"]
    assert res["path"] is None
    assert not (root / "self" / "noor").exists()


# --- Desktop file -> day-state, one call --------------------------------

def test_load_tasks_into_day_state(tmp_path):
    desk = _desktop(tmp_path, {
        "tasks.txt": "Write the list\nBuy milk\n"})
    state, err = dt.load_tasks_into_day_state(
        "handle my work for the day", "handle my work for the day",
        desktop_dir=desk, base=tmp_path, today="2026-11-17")
    assert err is None, err
    assert state["source_file"].endswith("tasks.txt")
    assert [i["text"] for i in state["items"]] == [
        "Write the list", "Buy milk"]
    assert state["items"][1]["status"] == "needs_you"
    loaded, _err = dt.load_day_state("2026-11-17", base=tmp_path)
    assert loaded["id"] == state["id"]


def test_load_tasks_into_day_state_no_file_is_plain(tmp_path):
    desk = _desktop(tmp_path, {"notes.txt": "hello\n"})
    state, err = dt.load_tasks_into_day_state(
        "handle my work", "handle my work for the day",
        desktop_dir=desk, base=tmp_path, today="2026-11-17")
    assert state is None
    assert "could not find" in err


def test_day_item_outcome_done_when_file_exists(tmp_path):
    # V36, day fix9 (Nov 18): a job that failed on padding
    # steps after the real work is done still counts the item
    # done — the file is the proof, not the plan's bookkeeping.
    from tools import do_channel as dc

    proj = tmp_path / "plan"
    proj.mkdir()
    (proj / "shopping-list.txt").write_text(
        "milk, bread, and eggs\n", encoding="utf-8")
    assert dc._day_item_outcome_done(
        "Write a shopping list with milk, bread, and eggs",
        {"project": "plan"}, tmp_path) is True
    # Missing file, wrong content, no job: all False.
    assert dc._day_item_outcome_done(
        "Write a shopping list with milk, bread, and eggs",
        {"project": "other"}, tmp_path) is False
    (proj / "shopping-list.txt").write_text(
        "something else\n", encoding="utf-8")
    assert dc._day_item_outcome_done(
        "Write a shopping list with milk, bread, and eggs",
        {"project": "plan"}, tmp_path) is False
    assert dc._day_item_outcome_done(
        "Write a shopping list with milk, bread, and eggs",
        None, tmp_path) is False
    assert dc._day_item_outcome_done(
        "Water the tomato plants",
        {"project": "plan"}, tmp_path) is False
