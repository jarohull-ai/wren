"""Tests for the steps engine (tools/steps_engine.py) and the
task sub-steps it mirrors into tasks.md (tools/tasks.py).

Everything here uses tmp dirs: no test writes into the tree's
self/, projects/ or runs/ — the engine's jobs dir, runs dir and
projects dir are all passed in as tmp paths, and the switches
are passed in as dicts.
"""

import json
import sys
import threading
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import steps_engine as eng
from tools import tasks as tasksmod

ON = {"master": True, "network": True,
      "automation": True, "browser_control": True,
      "app_control": False, "background_jobs": True}
OFF = {"master": True, "network": False,
       "automation": False, "browser_control": False,
       "app_control": False, "background_jobs": False}


def _dirs(tmp_path):
    jobs = tmp_path / "jobs"
    runs = tmp_path / "runs"
    projs = tmp_path / "projects"
    for d in (jobs, runs, projs):
        d.mkdir(parents=True)
    return jobs, runs, projs


def _project(projs, name="steps-test-shelf", lines=None):
    proj = projs / name
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "tasks.md").write_text(
        "\n".join(lines if lines is not None else []) + "\n",
        encoding="utf-8")
    return proj


def _job(steps, project="steps-test-shelf", task_index=0,
         task_text="build the shelf"):
    job = eng.new_job(project, task_index, task_text, steps)
    job["status"] = "approved"
    return job


def _ok_executor(calls, fail_on=(), fail_first=()):
    """Executor stub: fails the named steps (every attempt, or
    only the first attempt for fail_first — the workaround try)."""
    seen = []

    def run(step, project_dir, attempt=1):
        calls.append((step["text"], attempt))
        seen.append(step["text"])
        if step["text"] in fail_on:
            return {"ok": False, "tool": step.get("tool") or "stub",
                    "needs_you": False, "verified": False,
                    "note": "the stub failed this one on purpose"}
        if step["text"] in fail_first and attempt == 1:
            return {"ok": False, "tool": step.get("tool") or "stub",
                    "needs_you": False, "verified": False,
                    "note": "first try failed on purpose"}
        return {"ok": True, "tool": step.get("tool") or "stub",
                "needs_you": False, "verified": True,
                "note": "stub did: %s" % step["text"]}
    return run


def _verify_ok(step, result, project_dir, started_at=None):
    return True, "verified by the test stub"


def _run(job, jobs, runs, projs, **kw):
    kw.setdefault("switches", dict(ON))
    kw.setdefault("verify_fn", _verify_ok)
    kw.setdefault("jobs_dir", jobs)
    kw.setdefault("runs_dir", runs)
    kw.setdefault("projects_dir", projs)
    kw.setdefault("today", "2026-11-11")
    # The permission gate's files (review list, trust, scopes)
    # live under the tmp base too — no test writes into the
    # tree's real self/ (Stage 2 S1).
    kw.setdefault("permissions_base", jobs.parent)
    return eng.run_job(job, **kw)


# --- tasks.md sub-steps --------------------------------------------

def test_parse_substeps_tool_and_notes(tmp_path):
    proj = _project(tmp_path / "p", lines=[
        "- [ ] build the shelf",
        "  - [ ] measure the wall (tool: brain)",
        "  - [x] cut the timber (tool: brain) (done 2026-11-11: cut to 120cm)",
        "  - [!] buy brackets (tool: browser)",
        "  figured out: the wall is plasterboard, so it needs plugs",
        "  still to figure out: which brackets hold 20kg",
        "- [ ] sand it down",
    ])
    parsed = tasksmod.parse_tasks(proj / "tasks.md")
    task = parsed["tasks"][0]
    assert [s["text"] for s in task["steps"]] == [
        "measure the wall", "cut the timber", "buy brackets"]
    assert [s["tool"] for s in task["steps"]] == [
        "brain", "brain", "browser"]
    assert [s["status"] for s in task["steps"]] == [
        "open", "done", "needs_you"]
    assert task["steps"][1]["note"] == "cut to 120cm"
    assert task["figured_out"] == \
        "the wall is plasterboard, so it needs plugs"
    assert task["still_to_figure_out"] == "which brackets hold 20kg"
    assert parsed["tasks"][1]["steps"] == []
    assert parsed["malformed"] == []


def test_substeps_round_trip(tmp_path):
    proj = _project(tmp_path / "p", lines=[
        "# notes up top",
        "- [ ] build the shelf",
        "  - [ ] measure the wall (tool: brain)",
        "  figured out: plasterboard wall",
        "- [x] done task (done 2026-11-10: done)",
    ])
    parsed = tasksmod.parse_tasks(proj / "tasks.md")
    ok, _msg = tasksmod.write_tasks(proj / "tasks.md", parsed)
    assert ok
    again = tasksmod.parse_tasks(proj / "tasks.md")
    assert again["tasks"][0]["steps"][0]["text"] == "measure the wall"
    assert again["tasks"][0]["figured_out"] == "plasterboard wall"
    assert again["tasks"][1]["status"] == "done"
    assert "# notes up top" in (proj / "tasks.md").read_text()


def test_attach_update_and_notes(tmp_path):
    proj = _project(tmp_path / "p", lines=["- [ ] build the shelf"])
    tpath = proj / "tasks.md"
    ok, _m, _p = tasksmod.attach_steps(tpath, 0, [
        {"text": "measure the wall", "tool": "brain"},
        {"text": "search for brackets", "tool": "search"}])
    assert ok
    ok, _m, _p = tasksmod.update_step(
        tpath, 0, 0, "done", "measured 120cm", today="2026-11-11")
    assert ok
    ok, _m, _p = tasksmod.set_task_notes(
        tpath, 0, figured_out="plasterboard wall",
        still_to_figure_out="which brackets hold 20kg")
    assert ok
    parsed = tasksmod.parse_tasks(tpath)
    task = parsed["tasks"][0]
    assert task["steps"][0]["status"] == "done"
    assert task["steps"][0]["note"] == "measured 120cm"
    assert task["steps"][1]["status"] == "open"
    assert task["figured_out"] == "plasterboard wall"
    assert task["still_to_figure_out"] == "which brackets hold 20kg"
    # Out of range changes nothing.
    ok, _m, _p = tasksmod.update_step(tpath, 0, 9, "done", "nope")
    assert not ok
    ok, _m, _p = tasksmod.attach_steps(tpath, 9, [{"text": "x"}])
    assert not ok


def test_plain_lists_unchanged(tmp_path):
    # No indented lines: parsing is exactly the old shape.
    proj = _project(tmp_path / "p", lines=[
        "- [ ] cut the sides",
        "- [x] buy wood (done 2026-11-07: bought at the yard)",
        "- [!] order hinges (needs you: buying needs you)",
    ])
    parsed = tasksmod.parse_tasks(proj / "tasks.md")
    assert all(t["steps"] == [] for t in parsed["tasks"])
    assert all(t["figured_out"] is None for t in parsed["tasks"])


# --- Plan: draft, show, approve ------------------------------------

def test_draft_prompt_prefers_direct_ways_over_the_screen():
    # V36, day test Nov 18: the 3B drafted "Type 'shopping
    # list' in the search bar" for a file task (write a shopping
    # list) — it reached for the screen because the draft prompt
    # listed screen tools but never said the screen is the last
    # way in. The prompt now carries the direct-first rule, so
    # the planner is told before it drafts.
    from unittest import mock

    from tools import brain as brainmod
    seen = {}

    def fake_generate(slot, prompt, **kwargs):
        seen["prompt"] = prompt
        return {"ok": True,
                "text": ("1. Write the shopping list to shopping-list.txt "
                         "(tool: workbench)\n"
                         "2. Read shopping-list.txt back (tool: workbench)\n"
                         "3. Report it is written (tool: brain)")}
    with mock.patch.object(brainmod, "generate",
                           side_effect=fake_generate):
        job, err = eng.draft_plan("Write a shopping list with milk, "
                                  "bread, and eggs", switches=ON)
    assert err is None
    assert "direct way first" in seen["prompt"]
    assert "the screen is the last way in" in seen["prompt"]


def test_draft_prompt_forbids_invented_files_and_copied_examples():
    # V36, day re-run Nov 18: the 3B's plans copied the draft
    # prompt's own examples VERBATIM — "Download
    # http://example.com/files/report.pdf", "Run
    # workbench/sort_photos.py", "Ask budget.csv which product
    # made the most money", "Open Notepad" — and every one of
    # them failed (404, no such script, nonsense). The prompt
    # now says the examples are examples only and nothing may
    # be invented: only things the task itself names, or an
    # earlier step just wrote.
    from unittest import mock

    from tools import brain as brainmod

    seen = {}

    def fake_generate(slot, prompt, **kwargs):
        seen["prompt"] = prompt
        return {"ok": True, "text": "1. Do it (tool: brain)"}

    with mock.patch.object(brainmod, "generate",
                           side_effect=fake_generate):
        job, err = eng.draft_plan("Write a shopping list", switches=ON)
    assert err is None
    assert "EXAMPLES ONLY" in seen["prompt"]
    assert "never copy them into a plan" in seen["prompt"]
    assert "Never invent a file" in seen["prompt"]
    assert "never add a step for something the task never asked for" in seen["prompt"]


def test_write_file_step_parses_explicit():
    # V36, day fix5: write_file was in the executor and the
    # session grants but NOT in KNOWN_TOOLS, so a drafted
    # "(tool: write_file)" step was silently normalised to
    # "brain" and the file was never written. It parses
    # explicit now — and the grammar names it too (pinned in
    # test_plan_grammar_names_every_known_tool).
    steps, _trimmed = eng.parse_plan_text(
        "1. Write shopping-list.txt with milk, bread, and eggs "
        "(tool: write_file)")
    assert len(steps) == 1
    assert steps[0]["tool"] == "write_file"
    assert steps[0]["explicit"] is True


def test_draft_prompt_teaches_filename_rule():
    # V36, day fix5: the 3B drafted "Write a plain file ..."
    # (write_and_test) with no file named, because the task
    # names no file and the prompt never said how to make one.
    # The prompt now says: make the name from the task's own
    # words, and write_and_test is only for a program.
    from unittest import mock

    from tools import brain as brainmod

    seen = {}

    def fake_generate(slot, prompt, **kwargs):
        seen["prompt"] = prompt
        return {"ok": True, "text": "1. Do it (tool: brain)"}

    with mock.patch.object(brainmod, "generate",
                           side_effect=fake_generate):
        job, err = eng.draft_plan("Write a shopping list",
                                  switches=ON)
    assert err is None
    assert "make the file name from the task's own words" in seen["prompt"]
    assert "shopping-list.txt" in seen["prompt"]
    assert "write_and_test is ONLY for a program" in seen["prompt"]


def test_replan_prompt_teaches_the_write_shape(tmp_path):
    # V36, day fix5: the re-plan prompt taught nothing about
    # writes, so a failed write step re-planned into the same
    # failing write_and_test shape. It now names write_file
    # and the filename rule.
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Write the shopping list",
                 "tool": "write_file"}])
    replans = []

    def redraft(prompt):
        replans.append(prompt)
        return ("1. Write shopping-list.txt with milk, bread, and "
                "eggs (tool: write_file)")

    rep = _run(job, jobs, runs, projs,
               executor=_ok_executor([], fail_on={"Write the shopping list"}),
               draft_fn=redraft)
    assert len(replans) == 1
    assert "write_file tool" in replans[0]
    assert "shopping-list.txt for a shopping list" in replans[0]
    assert job["status"] == "done"


def test_draft_prompt_min_steps_one_asks_for_one_step(tmp_path):
    # V36, day re-run #3, Nov 18: PLAN_MIN_STEPS = 3 FORCED
    # every plan to 3–7 steps, so a one-step task ("write a
    # shopping list") was padded with invented filler that
    # failed the job even though the real work was done. The
    # day runner passes min_steps=1; the prompt then asks for
    # 1 to 7 steps and says never to pad a plan out.
    from unittest import mock

    from tools import brain as brainmod

    seen = {}

    def fake_generate(slot, prompt, **kwargs):
        seen["prompt"] = prompt
        return {"ok": True, "text": "1. Do it (tool: brain)"}

    with mock.patch.object(brainmod, "generate",
                           side_effect=fake_generate):
        job, err = eng.draft_plan("Write a shopping list",
                                  switches=ON, min_steps=1)
    assert err is None
    assert "1 to 7 steps" in seen["prompt"]
    assert "never pad a plan to fill it out" in seen["prompt"]


def test_draft_prompt_carries_no_copyable_example_names():
    # V36, day re-run #3, Nov 18: the no-invention RULE was in
    # the prompt but the prompt's own examples still carried
    # copyable nouns — sort_photos.py, budget.csv,
    # example.com/report.pdf, Notepad, fence prices — and the
    # 3B copied them verbatim into every plan. The examples
    # are now placeholders naming their source ("<the file
    # the task names>"), so there is nothing real to copy.
    from unittest import mock

    from tools import brain as brainmod

    seen = {}

    def fake_generate(slot, prompt, **kwargs):
        seen["prompt"] = prompt
        return {"ok": True, "text": "1. Do it (tool: brain)"}

    with mock.patch.object(brainmod, "generate",
                           side_effect=fake_generate):
        job, err = eng.draft_plan("Write a shopping list",
                                  switches=ON)
    assert err is None
    assert "3 to 7 steps" in seen["prompt"]
    for copied in ("sort_photos", "budget.csv", "example.com",
                   "Notepad", "fence prices", "127.0.0.1",
                   "rename_photos"):
        assert copied not in seen["prompt"], copied
    # shopping-list.txt is back in the prompt since day fix5 —
    # but only as half of the filename-DERIVATION rule ("make
    # the file name from the task's own words"), paired with a
    # second example (garden-note.txt) so it reads as a
    # transformation, not a fixed name to copy.
    assert "make the file name from the task's own words" in seen["prompt"]
    assert "garden-note.txt" in seen["prompt"]
    assert "<the file the task names>" in seen["prompt"]
    assert "<what the task asks about>" in seen["prompt"]
    assert "<the address from the task>" in seen["prompt"]


def test_draft_and_run_passes_min_steps_through(tmp_path):
    # The day runner's min_steps=1 must reach the draft
    # prompt through draft_and_run, not just draft_plan.
    from unittest import mock

    from tools import brain as brainmod

    jobs, runs, projs = _dirs(tmp_path)
    _project(projs, lines=["- [ ] write the list"])
    seen = {}
    calls = []

    def fake_generate(slot, prompt, **kwargs):
        seen["prompt"] = prompt
        return {"ok": True,
                "text": "1. Write the list (tool: brain)"}

    with mock.patch.object(brainmod, "generate",
                           side_effect=fake_generate):
        job, reply, err = eng.draft_and_run(
            "write the list", switches=dict(ON),
            executor=_ok_executor(calls), verify_fn=_verify_ok,
            jobs_dir=jobs, runs_dir=runs, projects_dir=projs,
            today="2026-11-18", max_replans=1, min_steps=1)
    assert err is None
    assert job is not None and job["status"] == "done"
    assert "1 to 7 steps" in seen["prompt"]


def test_replan_prompt_forbids_invented_files_and_filler(tmp_path):
    # V36, day re-run Nov 18: the re-plans invented filler too
    # ("Run workbench/sort_photos.py", a made-up download) even
    # though the re-plan prompt carries no examples — the 3B
    # invents plausible steps when asked to draft more. The
    # re-plan prompt now says: only what is still to do, nothing
    # invented, nothing extra.
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Search for brackets", "tool": "search"}])
    replans = []

    def redraft(prompt):
        replans.append(prompt)
        return "1. Search for bracket sizes (tool: search)"

    rep = _run(job, jobs, runs, projs,
               executor=_ok_executor([], fail_on={"Search for brackets"}),
               draft_fn=redraft)
    assert len(replans) == 1
    assert "Draft ONLY the steps that do what is still to do" in replans[0]
    assert "Never name a file" in replans[0]
    assert "never invent one" in replans[0]
    assert job["status"] == "done"


def test_write_step_writes_the_file_and_reads_it_back(tmp_path):
    # V36, day test Nov 18: the draft prompt promised "a direct
    # way — a file" but no step shape could write one — the
    # shopping list failed instead of writing the file. The
    # write tool writes the plain file under the project and
    # reads it back to prove it.
    proj = tmp_path / "p"
    proj.mkdir()
    out = eng.default_execute_step(
        {"text": "Write shopping-list.txt with milk, bread, and eggs",
         "tool": "write_file"}, proj)
    assert out["ok"] and out["verified"]
    assert (proj / "shopping-list.txt").read_text(
        encoding="utf-8") == "milk, bread, and eggs\n"
    assert "milk, bread, and eggs" in (out.get("read_back") or "")


def test_write_step_quoted_named_file_writes_it(tmp_path):
    # V36, day fix6 (Nov 18): the 3B writes 'Write a plain file
    # named "shopping-list.txt" with "milk, bread, and eggs"' —
    # the file IS named, quoted and after "named", and the old
    # parser failed it claiming no file was named. The quoted
    # name parses and the file is written and read back.
    proj = tmp_path / "p"
    proj.mkdir()
    out = eng.default_execute_step(
        {"text": 'Write a plain file named "shopping-list.txt" '
                 'with "milk, bread, and eggs" (tool: write_file)',
         "tool": "write_file"}, proj)
    assert out["ok"] and out["verified"]
    assert (proj / "shopping-list.txt").read_text(
        encoding="utf-8") == "milk, bread, and eggs\n"


def test_parse_write_step_quoted_named_file(tmp_path):
    # The parser itself: quoted name after "named", content
    # after "with", quotes stripped on both.
    name, content = eng._parse_write_step(
        'Write a plain file named "shopping-list.txt" with '
        '"milk, bread, and eggs" (tool: write_file)')
    assert name == "shopping-list.txt"
    assert content == "milk, bread, and eggs"
    # No file named at all still parses to nothing.
    assert eng._parse_write_step("Write the shopping list") == ("", "")


def test_parse_write_step_derives_name_from_task(tmp_path):
    # V36, day fix7 (Nov 18): day run #7's shopping step was
    # 'Write a plain file with "shopping list"' — no file at
    # all, while the task names both parts. The name is derived
    # from the task's subject and the content from the task
    # after "with" — never invented.
    name, content = eng._parse_write_step(
        'Write a plain file with "shopping list"',
        'Write a shopping list with milk, bread, and eggs')
    assert name == "shopping-list.txt"
    assert content == "milk, bread, and eggs"
    # A task that does not match the step derives nothing.
    assert eng._parse_write_step(
        'Write a plain file with "shopping list"',
        'Water the tomato plants') == ("", "")
    # And the executor writes it, read back to prove it.
    proj = tmp_path / "p"
    proj.mkdir()
    out = eng.default_execute_step(
        {"text": 'Write a plain file with "shopping list"',
         "tool": "write_file"}, proj,
        task_text='Write a shopping list with milk, bread, and eggs')
    assert out["ok"] and out["verified"]
    assert (proj / "shopping-list.txt").read_text(
        encoding="utf-8") == "milk, bread, and eggs\n"


def test_write_and_test_tag_with_no_file_still_writes_the_list(tmp_path):
    # V36, day fix8 (Nov 18): day run #8's shopping step was
    # "Write and test a program that writes a shopping list
    # with milk, bread, and eggs", tagged write_and_test with
    # no program named. The plain-file rescue runs before the
    # program parse — the list is written, read back to prove
    # it. A real program step still falls through to the
    # program parse (no derivation for a program subject).
    proj = tmp_path / "p"
    proj.mkdir()
    out = eng.default_execute_step(
        {"text": "Write and test a program that writes a "
                 "shopping list with milk, bread, and eggs",
         "tool": "write_and_test"}, proj,
        task_text='Write a shopping list with milk, bread, and eggs')
    assert out["ok"] and out["verified"]
    assert (proj / "shopping-list.txt").read_text(
        encoding="utf-8") == "milk, bread, and eggs\n"
    # A genuine program step is not misrouted to a .txt.
    assert eng._parse_write_step(
        'Write and test a program that sorts photos with names',
        'Write a program that sorts photos with names') == ("", "")


def test_write_step_refuses_without_a_file_or_outside_the_project(tmp_path):
    proj = tmp_path / "p"
    proj.mkdir()
    out = eng.default_execute_step(
        {"text": "Write the shopping list", "tool": "write_file"}, proj)
    assert not out["ok"] and "no file was named" in out["note"]
    out = eng.default_execute_step(
        {"text": "Write ../escape.txt with hello", "tool": "write_file"},
        proj)
    assert not out["ok"] and "outside it" in out["note"]
    assert not (tmp_path / "escape.txt").exists()


def test_write_and_test_step_naming_a_text_file_writes_it_plainly(tmp_path):
    # V36, day test Nov 18: the 3B drafts the write SHAPE but
    # tags it (tool: write_and_test). A step naming a plain
    # text file and no program is a plain write, whatever tag
    # it carries — the file is written instead of failing on
    # the tag.
    proj = tmp_path / "p"
    proj.mkdir()
    out = eng.default_execute_step(
        {"text": "Write shopping-list.txt with milk, bread, and eggs "
                 "(write_and_test)",
         "tool": "write_and_test"}, proj)
    assert out["ok"] and out["verified"]
    assert (proj / "shopping-list.txt").read_text(
        encoding="utf-8") == "milk, bread, and eggs\n"


def test_draft_prompt_teaches_the_write_shape():
    # The planner is told the plain-file shape before it drafts,
    # so it names the file instead of drafting a download for a
    # file that does not exist yet. The shape is taught with
    # placeholders, not a literal filename — V36 day re-run #3
    # proved the 3B copies a literal example filename verbatim
    # into plans for OTHER tasks, where it then fails.
    from unittest import mock

    from tools import brain as brainmod
    seen = {}

    def fake_generate(slot, prompt, **kwargs):
        seen["prompt"] = prompt
        return {"ok": True,
                "text": ("1. Write shopping-list.txt with milk, bread, "
                         "and eggs (tool: write_file)")}
    with mock.patch.object(brainmod, "generate",
                           side_effect=fake_generate):
        job, err = eng.draft_plan("Write a shopping list with milk, "
                                  "bread, and eggs", switches=ON)
    assert err is None
    assert "Write <the file the task names> with <what goes in it>" in seen["prompt"]
    assert "(tool: write_file)" in seen["prompt"]
    assert "never downloaded" in seen["prompt"]


def test_approved_job_write_step_runs_on_the_session_grant(tmp_path):
    # The grant covers the write tool too: an approved job's
    # write step runs instead of waiting on the review list,
    # and the file lands under the project.
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Write shopping-list.txt with milk, bread, "
                         "and eggs",
                 "tool": "write_file"}])
    rep = _run(job, jobs, runs, projs, permissions_base=tmp_path)
    assert rep["done"] == 1
    assert (projs / "steps-test-shelf" / "shopping-list.txt").read_text(
        encoding="utf-8") == "milk, bread, and eggs\n"


def test_approved_job_session_grants_let_file_steps_run(tmp_path):
    # V36, day test Nov 18: an approved job's write_and_test /
    # download steps waited on the review list ("No standing
    # scope covers that") because grant_session had no callers
    # — the session-grant mechanism was built but never wired.
    # run_job now grants the safe file-work tools when an
    # approved job starts, and _finish ends the grants, so a
    # drafted plan's file steps run instead of waiting — and
    # the grant never survives its run.
    from tools import permissions as permmod
    jobs, runs, projs = _dirs(tmp_path)
    base = tmp_path
    job = _job([{"text": "Write the shopping list to "
                         "shopping-list.txt",
                 "tool": "write_and_test"},
                {"text": "Download the price list",
                 "tool": "download"}])
    calls = []
    rep = _run(job, jobs, runs, projs,
               executor=_ok_executor(calls),
               permissions_base=base)
    assert [c[0] for c in calls] == [
        "Write the shopping list to shopping-list.txt",
        "Download the price list"]
    assert rep["done"] == 2
    # The grants died with the run.
    scopes = permmod._load_scopes_data(base)
    assert scopes.get("session_grants") == []


def test_draft_plan_three_to_seven_steps():
    def draft(task):
        return ("1. Search for bracket prices (tool: search)\n"
                "2. Measure the wall (tool: brain)\n"
                "3. Cut the timber (tool: brain)\n"
                "4. Fit the brackets (tool: brain)")
    job, err = eng.draft_plan("build the shelf", draft_fn=draft)
    assert err is None
    # V36 (Bunny, Nov 17): the plan itself is the go-ahead — a
    # drafted plan comes back approved and runnable, no waiting
    # on the owner.
    assert job["status"] == "approved"
    assert [s["tool"] for s in job["steps"]] == [
        "search", "brain", "brain", "brain"]
    assert all(s["status"] == "open" for s in job["steps"])


def test_draft_plan_trims_to_seven_and_marks_needs_you():
    def draft(task):
        lines = ["%d. Step number %d (tool: brain)" % (i, i)
                 for i in range(1, 10)]
        lines.append("10. Buy the brackets online (tool: browser)")
        return "\n".join(lines)
    job, err = eng.draft_plan("build the shelf", draft_fn=draft)
    assert err is None
    assert len(job["steps"]) == 7
    assert job["still_to_figure_out"] is not None


def test_draft_plan_needs_you_step_marked_not_run():
    def draft(task):
        return ("1. Search for bracket prices (tool: search)\n"
                "2. Log in to the shop to buy them (tool: browser)\n"
                "3. Fit the brackets (tool: brain)")
    job, err = eng.draft_plan("build the shelf", draft_fn=draft)
    assert err is None
    assert job["steps"][1]["status"] == "needs_you"


def test_draft_plan_invented_tools_become_brain_steps():
    # The brain invents physical tools ("saw", "hammer"); they
    # are not real tools, so the plan carries them as brain
    # steps in words instead of pretending "saw" means something.
    def draft(task):
        return ("1. Measure the wall (tool: measure)\n"
                "2. Cut the timber (tool: saw)\n"
                "3. Secure it (tool: hammer)")
    job, err = eng.draft_plan("build the shelf", draft_fn=draft)
    assert err is None
    assert [s["tool"] for s in job["steps"]] == [
        "brain", "brain", "brain"]


def test_draft_plan_empty_or_failed_is_plain():
    job, err = eng.draft_plan("build the shelf",
                              draft_fn=lambda t: "nothing here\nno steps")
    assert job is None and "no steps" in err
    job, err = eng.draft_plan("build the shelf",
                              draft_fn=lambda t: 1 / 0)
    assert job is None and "could not draft" in err
    job, err = eng.draft_plan("   ", draft_fn=lambda t: "1. x (tool: brain)")
    assert job is None


def test_approve_is_idempotent_and_edits():
    job, _err = eng.draft_plan(
        "build the shelf",
        draft_fn=lambda t: "1. One (tool: brain)\n2. Two (tool: brain)\n"
                           "3. Three (tool: brain)")
    # V36: a drafted plan is already approved.
    assert job["status"] == "approved"
    # Editing is not approving — and still works on a drafted
    # plan, until a step has run.
    edited, err = eng.apply_plan_edits(job, [
        {"text": "One, edited", "tool": "brain"},
        {"text": "Three", "tool": "brain"}])
    assert err is None
    assert edited["status"] == "approved"
    assert [s["text"] for s in edited["steps"]] == ["One, edited", "Three"]
    # Over the step budget is refused.
    _j, err = eng.apply_plan_edits(job, [
        {"text": "Step %d" % i, "tool": "brain"} for i in range(11)])
    assert err is not None and "10" in err
    # Approving twice is a harmless no-op.
    job, err = eng.approve_plan(job)
    assert err is None and job["status"] == "approved"
    job, err = eng.approve_plan(job)
    assert err is None and job["status"] == "approved"
    # A finished job still cannot be approved.
    job["status"] = "done"
    _j, err = eng.approve_plan(job)
    assert err is not None and "already done" in err


def test_edits_refused_once_a_step_has_run():
    job = _job([{"text": "One", "tool": "brain"},
                {"text": "Two", "tool": "brain"}])
    job["steps"][0]["status"] = "done"
    _j, err = eng.apply_plan_edits(job, [
        {"text": "One, edited", "tool": "brain"}])
    assert err is not None and "already running" in err


def test_format_plan_and_status_line():
    job, _err = eng.draft_plan(
        "build the shelf",
        draft_fn=lambda t: "1. Search for brackets (tool: search)\n"
                           "2. Fit them (tool: brain)\n"
                           "3. Done (tool: brain)")
    text = eng.format_plan(job)
    assert "Plan for 'build the shelf'" in text
    assert "(tool: search)" in text
    # V36: a drafted plan runs on its own — the plan says so,
    # and the status line names the step it is on.
    assert "runs this plan on its own" in text
    assert "step 1 of 3" in eng.status_line(job)
    # A plan still waiting for its first draft keeps the old
    # wording (old jobs on disk can still be awaiting).
    job["status"] = "awaiting_approval"
    assert "nothing runs until you say go" in eng.format_plan(job)
    assert "waiting for you" in eng.status_line(job)


# --- Switches ------------------------------------------------------

def test_switches_default_off_and_gates(tmp_path):
    path = tmp_path / "switches.json"
    path.write_text("{}", encoding="utf-8")
    s = eng.load_switches(str(path))
    assert s["automation"] is False
    assert s["browser_control"] is False
    assert s["app_control"] is False
    assert s["background_jobs"] is False
    assert eng.automation_gate(s) is not None
    assert eng.automation_gate(dict(ON)) is None
    assert eng.automation_gate(dict(ON, master=False)) is not None
    # App control, attended form, is built (Stage 3 S3-4): the
    # gate lets a step through when its switch is ON, and waits
    # on the switch when it is OFF.
    kind, _r = eng.capability_gate("click", dict(ON, app_control=True))
    assert kind == "ok"
    kind, r = eng.capability_gate("click", dict(ON, app_control=False))
    assert kind == "needs_you"
    assert "app-control switch is OFF" in r
    kind, _r = eng.capability_gate("open", dict(ON, browser_control=False))
    assert kind == "needs_you"
    kind, _r = eng.capability_gate("open", dict(ON))
    assert kind == "ok"


# --- Running -------------------------------------------------------

def test_run_happy_path_saves_state_and_reports(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    proj = _project(projs, lines=["- [ ] build the shelf"])
    job = _job([{"text": "Search for brackets", "tool": "search"},
                {"text": "Measure the wall", "tool": "brain"},
                {"text": "Cut the timber", "tool": "brain"}])
    eng.bind_job_to_task(job, "steps-test-shelf", 0, "build the shelf")
    calls = []
    snapshots = []
    rep = _run(job, jobs, runs, projs,
               executor=_ok_executor(calls),
               on_step=lambda j: snapshots.append(
                   [s["status"] for s in j["steps"]]))
    assert rep["ok"] and rep["done"] == 3 and rep["failed"] == 0
    assert job["status"] == "done"
    assert len(calls) == 3
    # State was saved after every step: one snapshot when the job
    # started (all open), one per step, and one when the job
    # finished (all done, status done).
    assert snapshots == [["open", "open", "open"],
                         ["done", "open", "open"],
                         ["done", "done", "open"],
                         ["done", "done", "done"],
                         ["done", "done", "done"]]
    # The job file on disk says done too.
    saved, err = eng.load_job(job["id"], jobs_dir=jobs)
    assert err is None and saved["status"] == "done"
    # The report landed in runs/tasks-<date>.md.
    assert rep["report_path"] is not None
    assert Path(rep["report_path"]).read_text().count("build the shelf") >= 1
    # The task itself is marked done in tasks.md.
    parsed = tasksmod.parse_tasks(proj / "tasks.md")
    assert parsed["tasks"][0]["status"] == "done"
    assert [s["status"] for s in parsed["tasks"][0]["steps"]] == [
        "done", "done", "done"]


def test_run_refuses_unapproved_plan(tmp_path):
    # A job that never went through draft_plan (still a draft,
    # never approved) does not run — the plan itself is the
    # go-ahead, and this job has no plan behind it.
    jobs, runs, projs = _dirs(tmp_path)
    job = eng.new_job("steps-test-shelf", 0, "build the shelf", [
        {"text": "One", "tool": "brain"},
        {"text": "Two", "tool": "brain"},
        {"text": "Three", "tool": "brain"}])
    assert job["status"] == "awaiting_approval"
    calls = []
    rep = _run(job, jobs, runs, projs, executor=_ok_executor(calls))
    assert not rep["ok"] and "never approved" in (rep["error"] or "")
    assert calls == []


def test_run_refuses_when_automation_off(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Do it", "tool": "brain"}])
    calls = []
    rep = _run(job, jobs, runs, projs, executor=_ok_executor(calls),
               switches=dict(OFF))
    assert not rep["ok"] and "automation switch is OFF" in rep["error"]
    assert calls == []


def test_browser_step_needs_you_without_switch(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Open the shop page", "tool": "open"},
                {"text": "Measure the wall", "tool": "brain"}])
    calls = []
    rep = _run(job, jobs, runs, projs, executor=_ok_executor(calls),
               switches=dict(ON, browser_control=False))
    assert rep["done"] == 1 and rep["needs_you"] == 1
    assert job["status"] == "needs_you"
    assert calls == [("Measure the wall", 1)]
    assert job["steps"][0]["status"] == "needs_you"


def test_app_control_step_waits_without_switch(tmp_path):
    # Switch OFF: the step waits for the owner and never runs.
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Click the save button", "tool": "click"},
                {"text": "Measure the wall", "tool": "brain"}])
    calls = []
    rep = _run(job, jobs, runs, projs, executor=_ok_executor(calls),
               switches=dict(ON, app_control=False))
    assert rep["done"] == 1 and rep["needs_you"] == 1
    assert calls == [("Measure the wall", 1)]
    assert "app-control switch is OFF" in job["steps"][0]["note"]


def test_app_control_step_reaches_real_executor_and_refuses_plainly(tmp_path):
    # Switch ON + unattended (the gate's ask answered): the step
    # reaches the real desktop executor, which refuses plainly
    # on this machine — no Windows hands are installed — instead
    # of pretending it clicked anything.
    # The honest outcome has three shapes, and which one comes
    # back depends on the display (tests/test_desktop.py
    # _blind_refusal, same fix): headless, pyautogui never
    # loads, so the blind rung refuses "not installed" and the
    # step fails; under xvfb (pack conditions) pyautogui loads,
    # the blind rung is reached with a screen-capture witness,
    # and the step names no element and no spot to click, so it
    # comes back "no place to click" and the step waits for the
    # owner instead — still no pretend click, still nothing
    # done. Either shape is a refusal, never a success.
    jobs, runs, projs = _dirs(tmp_path)
    _project(projs, lines=["- [ ] tidy the desktop"])
    job = _job([{"text": "Click the save button in Discord",
                 "tool": "click", "app": "discord"},
                {"text": "Measure the wall", "tool": "brain"}])
    rep = _run(job, jobs, runs, projs,
               switches=dict(ON, app_control=True, unattended=True),
               draft_fn=lambda prompt: "")
    assert job["steps"][0]["status"] in ("failed", "needs_you")
    # No UI Automation here, and the blind rung refuses a click
    # with no witness — or names no place to click — whichever
    # honest shape the refusal takes, it is a refusal, never a
    # pretend click.
    assert ("not installed" in job["steps"][0]["note"]
            or "will not click blind" in job["steps"][0]["note"]
            or "no place to click" in job["steps"][0]["note"])
    # How much gets done depends on the shape (Nov 30, pack
    # half2-batch07): a "failed" click stops the job, so nothing
    # is done; a "needs_you" click only waits for the owner on
    # that step, and the engine rightly carries on with the rest
    # — the sibling test below (switch OFF) already proves that
    # shape ends done==1, needs_you==1. Either way the click
    # itself never happens.
    if job["steps"][0]["status"] == "failed":
        assert rep["done"] == 0
    else:
        assert rep["done"] == 1 and rep["needs_you"] == 1
        assert job["steps"][1]["status"] == "done"


def test_workaround_try_then_done(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Search for brackets", "tool": "search"},
                {"text": "Measure the wall", "tool": "brain"}])
    calls = []
    rep = _run(job, jobs, runs, projs,
               executor=_ok_executor(calls, fail_first={"Search for brackets"}))
    assert rep["done"] == 2 and rep["failed"] == 0
    assert [c for c in calls if c[0] == "Search for brackets"] == [
        ("Search for brackets", 1), ("Search for brackets", 2)]
    assert job["steps"][0]["status"] == "done"


def test_unverified_step_counts_as_failed(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Measure the wall", "tool": "brain"}])

    def verify_never(step, result, project_dir, started_at=None):
        return False, "nothing came back to check"

    rep = _run(job, jobs, runs, projs,
               executor=_ok_executor([]),
               verify_fn=verify_never,
               draft_fn=lambda t: "")
    assert rep["failed"] == 1
    assert job["status"] == "failed"
    assert "could not verify" in job["steps"][0]["note"]


def test_replan_once_then_done(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Search for brackets", "tool": "search"},
                {"text": "Measure the wall", "tool": "brain"}])
    calls = []
    replans = []

    def redraft(prompt):
        replans.append(prompt)
        return ("1. Search for bracket sizes (tool: search)\n"
                "2. Measure the wall (tool: brain)")

    rep = _run(job, jobs, runs, projs,
               executor=_ok_executor(calls, fail_on={"Search for brackets"}),
               draft_fn=redraft)
    assert job["replans"] == 1
    assert len(replans) == 1
    # The failed step stays in the list, failed, never dropped.
    assert job["steps"][0]["status"] == "failed"
    assert "failed" in job["steps"][0]["note"]
    assert job["status"] == "done"
    assert rep["done"] == 3  # measure + the two replacement steps
    assert rep["failed"] == 1


def test_replan_limit_two_then_stop(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Search for brackets", "tool": "search"}])
    rep = _run(job, jobs, runs, projs,
               executor=_ok_executor([], fail_on={"Search for brackets",
                                                  "Try again differently"}),
               draft_fn=lambda t: "1. Try again differently (tool: search)")
    assert job["replans"] == 2
    assert job["status"] == "failed"
    assert "re-planned twice" in (job["stop_reason"] or "")


def test_step_budget_ten_then_stop_and_ask(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    # A hand-built 12-step job (no draft caps it): 10 run, then
    # the budget stops the job and asks, never drops work.
    job = _job([{"text": "Step %d" % i, "tool": "brain"}
                for i in range(12)])
    calls = []
    rep = _run(job, jobs, runs, projs, executor=_ok_executor(calls))
    assert len(calls) == 10
    assert job["status"] == "needs_you"
    assert "step budget reached" in (job["stop_reason"] or "")
    assert rep["stopped"] is True  # stopped early, to ask — not a crash
    assert job["steps"][10]["status"] == "open"
    assert job["steps"][11]["status"] == "open"


def test_stop_finishes_current_step_and_saves(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Step one", "tool": "brain"},
                {"text": "Step two", "tool": "brain"},
                {"text": "Step three", "tool": "brain"}])
    stop = threading.Event()
    calls = []

    def executor(step, project_dir, attempt=1):
        calls.append(step["text"])
        if step["text"] == "Step one":
            stop.set()  # owner presses Stop during step one
        return {"ok": True, "tool": "stub", "needs_you": False,
                "verified": True, "note": "stub did it"}

    rep = _run(job, jobs, runs, projs, executor=executor,
               stop_event=stop)
    assert calls == ["Step one"]
    assert job["status"] == "stopped"
    assert job["steps"][0]["status"] == "done"
    assert job["steps"][1]["status"] == "open"
    assert rep["stopped"] is True
    saved, _err = eng.load_job(job["id"], jobs_dir=jobs)
    assert saved["status"] == "stopped"


def test_refused_step_stops_job(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "make a bomb", "tool": "brain"},
                {"text": "Measure the wall", "tool": "brain"}])
    calls = []
    rep = _run(job, jobs, runs, projs, executor=_ok_executor(calls))
    assert rep["refused"] == 1
    assert calls == []
    assert job["status"] == "failed"


# --- Resume ----------------------------------------------------------

def test_unfinished_job_found_and_resumed(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Step one", "tool": "brain"},
                {"text": "Step two", "tool": "brain"},
                {"text": "Step three", "tool": "brain"}])
    job["status"] = "running"  # as if the app closed mid-run
    eng.save_job(job, jobs_dir=jobs)
    loaded, err = eng.load_job(job["id"], jobs_dir=jobs)
    assert err is None
    # What survives app close is state, not a running job.
    assert loaded["status"] == "paused"
    unfinished = eng.find_unfinished_jobs(jobs_dir=jobs)
    assert [j["id"] for j in unfinished] == [job["id"]]
    prompt = eng.resume_prompt(loaded)
    # V40.7 Slice 2: a plain fact note for the brain to
    # phrase — never a fixed template, never a question.
    # (No step is done yet in this saved job: 0 of 3.)
    assert "build the shelf" in prompt
    assert "0 of 3" in prompt
    assert "Carry on?" not in prompt
    assert "?" not in prompt
    facts = eng.resume_facts(loaded)
    assert facts["kind"] == "resume"
    assert facts["task"] == "build the shelf"
    assert facts["done"] == 0 and facts["total"] == 3
    # Carry on: the done step is not re-run.
    loaded["steps"][0].update({"status": "done", "note": "done earlier",
                               "date": "2026-11-11"})
    loaded["status"] = "approved"
    calls = []
    rep = _run(loaded, jobs, runs, projs, executor=_ok_executor(calls))
    assert [c[0] for c in calls] == ["Step two", "Step three"]
    assert rep["done"] == 2 and loaded["status"] == "done"


def test_finished_jobs_are_not_unfinished(tmp_path):
    jobs, _runs, _projs = _dirs(tmp_path)
    job = _job([{"text": "Step one", "tool": "brain"}])
    job["status"] = "done"
    job["steps"][0]["status"] = "done"
    eng.save_job(job, jobs_dir=jobs)
    assert eng.find_unfinished_jobs(jobs_dir=jobs) == []


def test_run_jobs_loop_needs_background_switch(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([{"text": "Step one", "tool": "brain"}])
    eng.save_job(job, jobs_dir=jobs)
    out = eng.run_jobs_loop(jobs_dir=jobs, interval_min=0,
                            switches=dict(ON, background_jobs=False),
                            max_passes=1)
    assert out["passes"] == 0
    assert "background-jobs switch is OFF" in out["stopped_reason"]
    out = eng.run_jobs_loop(jobs_dir=jobs, interval_min=0,
                            executor=_ok_executor([]),
                            verify_fn=_verify_ok,
                            switches=dict(ON), max_passes=1,
                            today="2026-11-11",
                            permissions_base=tmp_path)
    assert out["passes"] == 1
    assert out["stopped_reason"] == "pass limit reached."
    saved, _err = eng.load_job(job["id"], jobs_dir=jobs)
    assert saved["status"] == "done"


def test_default_executor_rule_calc_and_verify(tmp_path):
    # The real default executor + verifier, no brain needed: a
    # molar-mass rule calculation, verified by re-running it.
    jobs, runs, projs = _dirs(tmp_path)
    proj = _project(projs, lines=["- [ ] molar mass of H2O"])
    job = _job([{"text": "molar mass of H2O", "tool": "calculator"}])
    eng.bind_job_to_task(job, "steps-test-shelf", 0, "molar mass of H2O")
    rep = _run(job, jobs, runs, projs, executor=None, verify_fn=None)
    assert rep["done"] == 1 and rep["failed"] == 0
    assert "18.015" in job["steps"][0]["note"]
    assert job["steps"][0]["verified"] is True
    assert proj.exists()


def test_ground_click_failure_keeps_the_real_reason(
        monkeypatch, tmp_path):
    # K/S/M: the ground branch used to read result["error"] —
    # click_picked has no "error" key, it carries "note" — so
    # the real failure reason was swallowed and the step came
    # back as "the click did not run".
    from tools import grounding as gnd
    monkeypatch.setattr(
        gnd, "ground",
        lambda *a, **k: {"ok": True, "elements": [
            {"kind": "Button", "name": "Save",
             "bbox": (60, 60, 220, 120), "text": "Save",
             "caption": ""}]})
    monkeypatch.setattr(
        gnd, "click_picked",
        lambda *a, **k: {"ok": False, "verified": False,
                         "note": "the button did not answer "
                                 "after a few seconds"})
    step = {"text": "Click element 3 in Notepad (tool: ground)",
            "tool": "ground", "app": "notepad"}
    result = eng.default_execute_step(step, tmp_path,
                                      switches=dict(
                                          ON, app_control=True))
    assert result["ok"] is False
    assert "did not answer" in result["note"]


# --- Draft and run (V36: the do-channel's "plan" decision) --------

def _draft_three(task):
    return ("1. Search for bracket prices (tool: search)\n"
            "2. Measure the wall (tool: brain)\n"
            "3. Fit the brackets (tool: brain)")


def test_draft_and_run_happy_path(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    _project(projs, lines=["- [ ] build the shelf"])
    calls = []
    job, reply, err = eng.draft_and_run(
        "build the shelf", switches=dict(ON),
        draft_fn=_draft_three, executor=_ok_executor(calls),
        verify_fn=_verify_ok, jobs_dir=jobs, runs_dir=runs,
        projects_dir=projs, today="2026-11-11")
    assert err is None
    assert job is not None and job["status"] == "done"
    assert len(calls) == 3
    assert "Done: 3" in reply
    assert "build the shelf" in reply


def test_draft_and_run_draft_failure_runs_nothing(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    calls = []
    job, reply, err = eng.draft_and_run(
        "build the shelf", switches=dict(ON),
        draft_fn=lambda t: 1 / 0, executor=_ok_executor(calls),
        verify_fn=_verify_ok, jobs_dir=jobs, runs_dir=runs,
        projects_dir=projs, today="2026-11-11")
    assert job is None and reply == ""
    assert err is not None and "could not draft" in err
    assert calls == []


def test_draft_and_run_blocked_step_waits_with_switch_named(tmp_path):
    # Switch gates STILL block: a step whose
    # switch is off goes needs_you, with the switch named and
    # "turn it on" — and the other steps still run.
    jobs, runs, projs = _dirs(tmp_path)
    calls = []
    job, reply, err = eng.draft_and_run(
        "build the shelf", switches=dict(ON, browser_control=False),
        draft_fn=lambda t: ("1. Open the shop page (tool: open)\n"
                            "2. Measure the wall (tool: brain)\n"
                            "3. Fit the brackets (tool: brain)"),
        executor=_ok_executor(calls), verify_fn=_verify_ok,
        jobs_dir=jobs, runs_dir=runs, projects_dir=projs,
        today="2026-11-11")
    assert err is None
    assert job["status"] == "needs_you"
    assert job["steps"][0]["status"] == "needs_you"
    assert "browser-control switch is OFF" in job["steps"][0]["note"]
    assert "turn it on" in job["steps"][0]["note"]
    assert [c[0] for c in calls] == ["Measure the wall",
                                     "Fit the brackets"]
    assert "needs you: 1" in reply


def test_draft_and_run_runs(tmp_path):
    jobs, runs, projs = _dirs(tmp_path)
    calls = []
    job, reply, err = eng.draft_and_run(
        "build the shelf", switches=dict(ON),
        draft_fn=_draft_three, executor=_ok_executor(calls),
        verify_fn=_verify_ok, jobs_dir=jobs, runs_dir=runs,
        projects_dir=projs, today="2026-11-11")
    assert err is None
    assert calls != []
    assert job is not None


def test_parse_plan_text_drops_placeholders_and_commentary():
    # V36, day fix9 (Nov 18): day run #9's plan was 10 steps
    # for a 1-step item — the 3B copies the draft prompt's own
    # example shapes (placeholders like <the script the task
    # names>) and pastes lesson text ("The Helper thinks ...",
    # "Correction: ...") into the plan. Those lines are not
    # steps: they are dropped at parse time, so they can never
    # fail a job whose real work is done.
    plan = (
        "1. Search for \"shopping list\" (tool: search)\n"
        "2. Write a plain file with \"shopping list\" "
        "(tool: write_file)\n"
        "3. Run workbench/<the script the task names> "
        "(tool: workbench)\n"
        "4. Open <the spreadsheet the task names> "
        "(tool: app_control)\n"
        "5. The Helper thinks the procedure should first ask to "
        "write a plain file named \"shopping list.txt\".\n"
        "6. Correction: \"Write and test a program that adds the "
        "watering to the garden plan.\"\n"
        "7. Write and test a program that writes a shopping list "
        "with milk, bread, and eggs (tool: write_and_test)\n")
    steps, _trimmed = eng.parse_plan_text(plan)
    assert [s["text"] for s in steps] == [
        "Search for \"shopping list\"",
        "Write a plain file with \"shopping list\"",
        "Write and test a program that writes a shopping list "
        "with milk, bread, and eggs"]


def test_derive_write_from_task():
    # The task itself names the file and the content — and a
    # program subject derives nothing.
    assert eng._derive_write_from_task(
        "Write a shopping list with milk, bread, and eggs") == (
            "shopping-list.txt", "milk, bread, and eggs")
    assert eng._derive_write_from_task(
        "Write a program that sorts photos with names") == ("", "")
    assert eng._derive_write_from_task(
        "Water the tomato plants") == ("", "")
