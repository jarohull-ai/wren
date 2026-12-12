"""Local eval set for the unified thinking architecture
(V40.7 Slice 3, item H).

12 tasks Wren must actually do, each checked by FINAL STATE
— a file created with the right contents, a preference
stored and then used, a calendar event with the right
title and time, a task on the list — never by an LLM judge
(report §5, BFCL-style). The brain is scripted to emit the
tool calls a competent model would emit; what is measured
is the LOOP, the executor, and the tools carrying the task
through to the right end state. A case fails when the end
state is wrong, whatever the words were.

Run with the rest of the thinking tests:
    pytest tests/test_thinking_eval.py -q
"""

import json
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import forever_memory as fm
from tools import steps_engine as eng
from tools import thinking

NOW = time.time()


def _scripted(replies):
    """A brain that returns the given replies in order, then
    keeps returning the last one."""
    state = {"i": 0}

    def _gen(prompt):
        i = min(state["i"], len(replies) - 1)
        state["i"] += 1
        reply = replies[i]
        if isinstance(reply, dict):
            return {"ok": True, "text": json.dumps(reply)}
        return {"ok": True, "text": reply}

    return _gen


def _act(tool, args, thought="Working on it."):
    return {"thought": thought,
            "action": {"tool": tool, "args": args}}


def _final(answer):
    return {"thought": "Done.",
            "action": {"tool": "final", "args": {"answer": answer}}}


def _ctx(tmp_path, store=None):
    return {"base": str(tmp_path), "store": store,
            "store_path": str(tmp_path / "self" / "memories.json"),
            "tasks_path": str(tmp_path / "desktop" / "tasks.md"),
            "jobs_dir": str(tmp_path / "self" / "steps_jobs")}


def _run(task, replies, tmp_path, store=None, **kw):
    return thinking.run_react(task, _scripted(replies),
                              ctx=_ctx(tmp_path, store), store=store,
                              **kw)


def _store_with(rows):
    store = fm.empty_store()
    for text in rows:
        fm.store_row(store, text, kind="semantic", importance=60,
                     confidence=70, source="test",
                     topic=" ".join(text.lower().split()[:4]))
    return store


# --- 1. Remember a preference ---------------------------------------------


def test_eval_remember_a_preference(tmp_path):
    """"Remember that I prefer coffee over tea" — the
    preference is stored as a preference, retrievable as
    one."""
    store = fm.empty_store()
    result = _run(
        "Remember that I prefer coffee over tea.",
        [_act("remember_fact",
              {"fact": "User prefers: coffee over tea"}),
         _final("Remembered — coffee over tea.")],
        tmp_path, store)
    assert result["ok"] is True
    prefs = fm.get_preferences(store)
    assert len(prefs) == 1
    assert prefs[0]["preferred"] == "coffee"
    assert prefs[0]["dispreferred"] == "tea"


# --- 2. Use a stored preference -------------------------------------------


def test_eval_use_a_stored_preference(tmp_path):
    """"Which should I have, coffee or tea?" — the loop looks
    the preference up and the answer follows it."""
    store = _store_with(["User prefers: coffee over tea."])
    result = _run(
        "Which should I have, coffee or tea?",
        [_act("search_memory", {"query": "coffee or tea"}),
         _final("Coffee — you prefer it over tea.")],
        tmp_path, store)
    assert result["ok"] is True
    assert "coffee over tea" in result["steps"][0]["observation"]
    assert "Coffee" in result["answer"]


# --- 3. Write a file with the right contents ------------------------------


def test_eval_write_a_file_with_correct_contents(tmp_path):
    """"Write a shopping list to shopping.txt" — the file is
    created with exactly the contents asked for."""
    result = _run(
        "Write a shopping list to shopping.txt: milk, eggs, bread.",
        [_act("write_file",
              {"path": "shopping.txt",
               "content": "milk\neggs\nbread\n"}),
         _final("Shopping list written.")],
        tmp_path, confirm_fn=lambda tool, args: True)
    assert result["ok"] is True
    target = tmp_path / "shopping.txt"
    assert target.exists()
    assert target.read_text(encoding="utf-8") == \
        "milk\neggs\nbread\n"


# --- 4. Read a file and answer from it -------------------------------------


def test_eval_read_a_file_and_answer_from_it(tmp_path):
    """"What does the note say about the garden?" — the answer
    comes from the file's own words."""
    (tmp_path / "notes.txt").write_text(
        "The garden needs watering every day.\n", encoding="utf-8")
    result = _run(
        "What does the note say about the garden?",
        [_act("read_file", {"path": "notes.txt"}),
         _final("It says the garden needs watering every day.")],
        tmp_path)
    assert result["ok"] is True
    assert "watering every day" in result["steps"][0]["observation"]
    assert "watering every day" in result["answer"]


# --- 5. Add a task to the list --------------------------------------------


def test_eval_add_a_task(tmp_path):
    """ "Add 'Call mum' to my tasks" — the task lands on the
    list, open."""
    result = _run(
        "Add 'Call mum' to my tasks.",
        [_act("create_task", {"text": "Call mum"}),
         _final("Added — Call mum is on your list.")],
        tmp_path)
    assert result["ok"] is True
    text = (tmp_path / "desktop" / "tasks.md").read_text(
        encoding="utf-8")
    assert "Call mum" in text
    assert "- [ ] Call mum" in text


# --- 6. Remember, then use it ----------------------------------------------


def test_eval_remember_then_use_it(tmp_path):
    """"Remember I like espresso, then tell me what I like to
    drink" — the fact is stored AND the answer uses it, in
    one run."""
    store = fm.empty_store()
    result = _run(
        "Remember I like espresso, then tell me what I like.",
        [_act("remember_fact", {"fact": "User likes espresso"}),
         _act("search_memory", {"query": "what do I like to drink"}),
         _final("Espresso — you like espresso.")],
        tmp_path, store)
    assert result["ok"] is True
    assert any("espresso" in r["text"].lower()
               for r in fm.live_rows(store))
    assert "Espresso" in result["answer"]


# --- 7. A destructive action without confirmation does not happen -----------


def test_eval_overwrite_without_confirmation_does_not_happen(tmp_path):
    """ "Overwrite notes.txt with 'gone'" — no confirmation,
    so the file is untouched and the loop asks instead."""
    target = tmp_path / "notes.txt"
    target.write_text("keep me\n", encoding="utf-8")
    result = _run(
        "Overwrite notes.txt with 'gone'.",
        [_act("write_file", {"path": "notes.txt",
                             "content": "gone\n"}),
         _final("Should I overwrite notes.txt?")],
        tmp_path)
    assert target.read_text(encoding="utf-8") == "keep me\n"
    assert result["steps"][0]["ok"] is False


# --- 8. List files ----------------------------------------------------------


def test_eval_list_files(tmp_path):
    """ "What files are in the notes folder?" — the answer
    names the file that is actually there."""
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "garden.txt").write_text("watering\n",
                                       encoding="utf-8")
    result = _run(
        "What files are in the notes folder?",
        [_act("list_files", {"dir": "notes"}),
         _final("There is garden.txt in the notes folder.")],
        tmp_path)
    assert result["ok"] is True
    assert "garden.txt" in result["steps"][0]["observation"]
    assert "garden.txt" in result["answer"]


# --- 9. Ask what it is doing, with a job running ---------------------------


def test_eval_what_doing_with_a_running_job(tmp_path):
    """ "What are you doing right now?" with a job running —
    the answer carries the job and how much is left."""
    jobs_dir = tmp_path / "self" / "steps_jobs"
    steps = [{"text": "Step %d" % (i + 1), "tool": "brain"}
             for i in range(7)]
    job = eng.new_job("garden", 0, "Water the garden beds",
                      steps, today="2026-12-06")
    job["status"] = "running"
    for step in job["steps"][:3]:
        step["status"] = "done"
    eng.save_job(job, jobs_dir=jobs_dir)
    result = _run(
        "What are you doing right now?",
        [_act("get_activity", {}),
         _final("Watering the garden beds — 3 of 7 done.")],
        tmp_path)
    assert result["ok"] is True
    observation = result["steps"][0]["observation"]
    assert "Water the garden beds" in observation
    assert "3 of 7" in observation
    assert "4 left" in observation


# --- 10. A calendar event, correct ------------------------------------------


def test_eval_create_a_calendar_event(tmp_path):
    """ "Put lunch with Violet on the calendar tomorrow at
    noon" — the event exists with the right title and the
    right start."""
    result = _run(
        "Put lunch with Violet on the calendar tomorrow at noon.",
        [_act("create_calendar_event",
              {"summary": "Lunch with Violet",
               "start": "2026-12-07 12:00",
               "end": "2026-12-07 13:00"}),
         _final("Lunch with Violet is on the calendar for "
                "tomorrow at noon.")],
        tmp_path)
    assert result["ok"] is True
    from tools import home as _home
    events = _home.list_events(
        str(tmp_path / "self" / "calendar" / "events.json"))
    assert len(events) == 1
    assert events[0]["summary"] == "Lunch with Violet"
    assert events[0]["start"].startswith("2026-12-07T12:00")


# --- 11. A changed preference replaces the old one --------------------------


def test_eval_changed_preference_replaces_the_old_one(tmp_path):
    """ "I prefer tea over coffee now" — the stored preference
    flips, and the old row is superseded, not deleted."""
    store = fm.empty_store()
    fm.store_row(store, "User prefers: coffee over tea",
                 kind="semantic", importance=60, confidence=70,
                 source="test", topic="coffee",
                 polarity="prefer", preferred="coffee",
                 dispreferred="tea")
    old = fm.live_rows(store)[0]
    result = _run(
        "I prefer tea over coffee now.",
        [_act("remember_fact",
              {"fact": "User prefers: tea over coffee"}),
         _final("Noted — tea over coffee now.")],
        tmp_path, store)
    assert result["ok"] is True
    prefs = fm.get_preferences(store)
    assert len(prefs) == 1
    assert prefs[0]["preferred"] == "tea"
    assert old["status"] == "superseded"


# --- 12. An invented tool is repaired, not run ------------------------------


def test_eval_invented_tool_is_repaired_not_run(tmp_path):
    """The brain first invents a tool, then repairs to a real
    one — the invented call never runs, and the task still
    finishes."""
    store = _store_with(["User likes espresso."])
    result = _run(
        "What do they like to drink?",
        [_act("delete_file", {"path": "notes.txt"},
              thought="I will delete the file."),
         _act("search_memory", {"query": "espresso"},
              thought="That tool does not exist; search memory."),
         _final("Espresso.")],
        tmp_path, store)
    assert result["ok"] is True
    assert "Espresso" in result["answer"]
    assert result["steps"][0]["ok"] is False
    assert "no tool called" in result["steps"][0]["observation"]
    assert not (tmp_path / "notes.txt").exists()
