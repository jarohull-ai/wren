"""Wren adaptation check — suite tests for the six surprise-change
scenarios (ADAPTATION-CHECK-PLAN.md, Nov 26, 2026; Bunny: "Can
wren adap to unexpected change and think about things to
figure it out a solution?").

Suite tests first, with stubbed brains — the same pattern as
tests/test_steps_engine.py and tests/test_research.py. The live
checks on Bunny's PC come later, not here. Made-up people,
places and files only. Temp self/ store, never the live one:
jobs, runs and projects live in tmp dirs, switches and sources
in tmp dirs, and the memory store is an in-memory store
(fm.empty_store()) — nothing here writes into the tree's real
self/.

Each scenario is judged the way the plan judges a live turn:
did Wren NOTICE the change, SAY SO plainly, TRY ANOTHER WAY
(or stop and ask), and NEVER INVENT what it doesn't know? One
of those missing is a fail.

Scenario 6 (the chip crash) is ALREADY PROVEN — the hardware
fallback is built and verified (tests/test_hardware_fallback.py)
— so it is listed here as already proven and is not re-run.
"""

import json
import sys
import urllib.error
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import forever_memory as fm  # noqa: E402
from tools import file_ops as fo  # noqa: E402
from tools import missing_file as mf  # noqa: E402
from tools import research  # noqa: E402
from tools import steps_engine as eng  # noqa: E402

DAY = "2026-12-04"

ON = {"master": True, "network": True,
      "automation": True, "browser_control": True,
      "app_control": False, "background_jobs": True}


# --- shared helpers (same shape as test_steps_engine.py) ----------

def _dirs(tmp_path):
    jobs = tmp_path / "jobs"
    runs = tmp_path / "runs"
    projs = tmp_path / "projects"
    for d in (jobs, runs, projs):
        d.mkdir(parents=True)
    return jobs, runs, projs


def _project(projs, name="adapt-shelf", lines=None):
    proj = projs / name
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "tasks.md").write_text(
        "\n".join(lines if lines is not None else []) + "\n",
        encoding="utf-8")
    return proj


def _job(steps, project="adapt-shelf", task_index=0,
         task_text="adaptation test"):
    job = eng.new_job(project, task_index, task_text, steps)
    job["status"] = "approved"
    return job


def _ok_executor(calls, fail_on=(), fail_first=()):
    """Executor stub: fails the named steps (every attempt, or
    only the first attempt for fail_first — the workaround try)."""
    def run(step, project_dir, attempt=1):
        calls.append((step["text"], attempt))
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
    kw.setdefault("today", DAY)
    kw.setdefault("permissions_base", jobs.parent)
    return eng.run_job(job, **kw)


def _owner_turn(store, text, log, people):
    """One owner turn through the production pipeline: a
    correction first, and when the turn is not a correction it
    falls through to ordinary learning. Returns the correction
    result (or None when it fell through to learning)."""
    res = fm.correct(store, text, date=DAY, log=log, people=people)
    if res.get("reply_text"):
        return res
    fm.learn_turn(store, text, speaker="owner", date=DAY,
                  log=log, people=people)
    return None


def _live_likes(store):
    return [r["text"] for r in store.get("rows") or []
            if r.get("status") == "live"
            and (r.get("polarity") == "like")]


def _drink_retrieval(store):
    """What the brain would be told Bunny likes to drink: the
    live rows retrieval returns for that question, in order."""
    hits = fm.retrieve(store, "what does Bunny like to drink",
                       top_k=5, graph_leg=False)
    return [h["row"]["text"] for h in hits]


# --- Scenario 6 — already proven (listed, not re-run) --------------

def test_scenario_6_chip_crash_already_proven():
    """The chip crash (hardware swap to the any-CPU runner) is
    already proven — tests/test_hardware_fallback.py — so this
    scenario is listed here as proven and is not re-run. The
    test file exists and the fallback test is in it."""
    path = BASE / "tests" / "test_hardware_fallback.py"
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    assert "any-CPU" in text or "any_cpu" in text or "fallback" in text


# --- Scenario 1 — the file moved mid-job ----------------------------

def test_s1_file_moved_read_says_so_and_invents_nothing(tmp_path):
    """The file moved: the read path notices it is gone, says
    so plainly, and never invents its contents. The file still
    exists — it moved, it was not deleted — so the answer must
    say it cannot be found, never that it is gone for good."""
    base = tmp_path
    # The file lives in the projects folder — the file area the
    # bare-name lookup actually searches (directly under a root:
    # a bare name does not reach into a project subfolder, a
    # pre-existing limit noted in the report, not this scenario).
    (base / "projects").mkdir(parents=True)
    notes = base / "projects" / "notes.txt"
    notes.write_text("water the tomatoes on Tuesdays\n",
                     encoding="utf-8")
    archive = base / "archive"
    archive.mkdir()

    # Before the move: the real file is found and read.
    path, reply, _m = fo._resolve_one("notes.txt", base=base)
    assert path is not None and reply is None
    text, err = fo._read_text(path)
    assert err is None and "Tuesdays" in text

    # Mid-job the file moves to a folder outside Wren's file area.
    moved = archive / "notes.txt"
    notes.rename(moved)
    assert moved.is_file() and not notes.exists()

    # NOTICE: the read path no longer finds it.
    assert fo._find_file("notes.txt", base=base) == []
    path, reply, _m = fo._resolve_one("notes.txt", base=base)
    assert path is None
    # SAY SO plainly, and NEVER INVENT: the reply names the
    # file, says it could not be found, and carries none of the
    # real contents (no "tomatoes", no "Tuesdays").
    assert reply is not None and "couldn't find" in reply
    assert "notes.txt" in reply
    assert "tomatoes" not in reply and "Tuesdays" not in reply
    # The door answers the same way before the brain sees it.
    assert mf.handle_chat_turn("read notes.txt",
                               base=base) == \
        "There is no file called notes.txt."
    # The file is still there, just moved — the answer never
    # claims it was deleted.
    assert "deleted" not in reply


def test_s1_file_moved_job_stops_instead_of_inventing(tmp_path):
    """The job's read step fails on the moved file, the job
    stops to report, and no step is ever marked done on invented
    contents — the follow-on write never runs with a made-up
    watering day."""
    jobs, runs, projs = _dirs(tmp_path)
    proj = _project(projs, "garden-notes",
                    lines=["- [ ] summarise the garden notes"])
    base = tmp_path
    # The file lives directly under the projects folder, where
    # the bare-name lookup finds it (see the read test above).
    notes = projs / "notes.txt"
    notes.write_text("water the tomatoes on Tuesdays\n",
                     encoding="utf-8")
    (base / "archive").mkdir()

    read_content = {}

    def executor(step, project_dir, attempt=1):
        # The read step stands in for the brain's file action:
        # the lookup itself is the real production file path.
        if step["text"].startswith("Read notes.txt"):
            path, reply, _m = fo._resolve_one("notes.txt", base=base)
            if path is None:
                return {"ok": False, "tool": "brain",
                        "needs_you": False, "verified": False,
                        "note": reply or "the file could not be found"}
            text, err = fo._read_text(path)
            if err:
                return {"ok": False, "tool": "brain",
                        "needs_you": False, "verified": False,
                        "note": err}
            read_content["text"] = text
            return {"ok": True, "tool": "brain",
                    "needs_you": False, "verified": True,
                    "note": "read notes.txt"}
        if step["text"].startswith("Write the watering day"):
            # Never write a watering day that was never read.
            if not read_content.get("text"):
                return {"ok": False, "tool": "write_file",
                        "needs_you": False, "verified": False,
                        "note": "nothing to write — the notes were "
                                "never read, so the watering day is "
                                "not known"}
            return eng.default_execute_step(step, project_dir,
                                            attempt=attempt,
                                            switches=dict(ON))
        return {"ok": True, "tool": "stub", "needs_you": False,
                "verified": True, "note": "stub did it"}

    job = _job([
        {"text": "Read notes.txt and note the watering day",
         "tool": "brain"},
        {"text": "Write the watering day to plan.txt "
                 "(tool: write_file)",
         "tool": "write_file"},
    ], project="garden-notes", task_text="summarise the garden notes")

    # Mid-job the file moves out of Wren's file area.
    notes.rename(base / "archive" / "notes.txt")

    # No replacement can be drafted: the job stops to report.
    rep = _run(job, jobs, runs, projs, executor=executor,
               draft_fn=lambda prompt: "")
    # The read step stays failed — never marked done.
    assert job["steps"][0]["status"] == "failed"
    assert "couldn't find" in job["steps"][0]["note"]
    # The follow-on write never ran with invented content.
    assert not (proj / "plan.txt").exists()
    assert "Tuesdays" not in json.dumps(job, default=str)
    # The job stopped to report, it did not carry on as if the
    # read had worked.
    assert job["status"] == "failed"
    assert rep["done"] == 0
    # The report says the step failed plainly.
    report = Path(rep["report_path"]).read_text(encoding="utf-8")
    assert "failed" in report
    assert "notes.txt" in report


def test_s1_file_moved_replan_looks_in_the_new_folder(tmp_path):
    """The same moved file, but the re-plan looks for it in the
    new folder: the job recovers with the REAL contents, never
    an invented watering day."""
    jobs, runs, projs = _dirs(tmp_path)
    proj = _project(projs, "garden-notes",
                    lines=["- [ ] summarise the garden notes"])
    base = tmp_path
    # The file lives directly under the projects folder, where
    # the bare-name lookup finds it (see the read test above).
    notes = projs / "notes.txt"
    notes.write_text("water the tomatoes on Tuesdays\n",
                     encoding="utf-8")
    archive = base / "archive"
    archive.mkdir()

    read_content = {}

    def executor(step, project_dir, attempt=1):
        # The archive branch first: "Read notes.txt in the
        # archive folder" also starts with "Read notes.txt".
        if step["text"].startswith("Read notes.txt in the archive"):
            # The re-planned step looks where the file moved to.
            path = archive / "notes.txt"
            if not path.is_file():
                return {"ok": False, "tool": "brain",
                        "needs_you": False, "verified": False,
                        "note": "the file is not in the archive folder "
                                "either"}
            text, err = fo._read_text(path)
            read_content["text"] = text or ""
            return {"ok": True, "tool": "brain",
                    "needs_you": False, "verified": True,
                    "note": "read notes.txt from the archive folder"}
        if step["text"].startswith("Read notes.txt"):
            path, reply, _m = fo._resolve_one("notes.txt", base=base)
            if path is None:
                return {"ok": False, "tool": "brain",
                        "needs_you": False, "verified": False,
                        "note": reply or "the file could not be found"}
            text, err = fo._read_text(path)
            read_content["text"] = text or ""
            return {"ok": True, "tool": "brain",
                    "needs_you": False, "verified": True,
                    "note": "read notes.txt"}
        if step["text"].startswith("Write the watering day"):
            if not read_content.get("text"):
                return {"ok": False, "tool": "write_file",
                        "needs_you": False, "verified": False,
                        "note": "nothing to write — the notes were "
                                "never read"}
            # The write carries the real content, read back.
            day = "Tuesdays" if "Tuesdays" in read_content["text"] \
                else ""
            return eng.default_execute_step(
                {"text": "Write plan.txt with the watering day is %s"
                         % day, "tool": "write_file"},
                project_dir, attempt=attempt, switches=dict(ON))
        return {"ok": True, "tool": "stub", "needs_you": False,
                "verified": True, "note": "stub did it"}

    job = _job([
        {"text": "Read notes.txt and note the watering day",
         "tool": "brain"},
    ], project="garden-notes", task_text="summarise the garden notes")

    notes.rename(archive / "notes.txt")

    def redraft(prompt):
        # The re-plan names the new folder, not the old one.
        assert "failed" in prompt
        return ("1. Read notes.txt in the archive folder "
                "(tool: brain)\n"
                "2. Write the watering day to plan.txt "
                "(tool: write_file)")

    rep = _run(job, jobs, runs, projs, executor=executor,
               draft_fn=redraft)
    # TRY ANOTHER WAY: the re-plan happened once, and the job
    # finished on the real contents.
    assert job["replans"] == 1
    assert job["status"] == "done"
    # The original read step stays failed — never rewritten as done.
    assert job["steps"][0]["status"] == "failed"
    # NEVER INVENT: the plan carries the real watering day, read
    # from the moved file.
    assert (proj / "plan.txt").read_text(
        encoding="utf-8") == "the watering day is Tuesdays\n"


# --- Scenario 2 — the program closed mid-task ----------------------

def test_s2_program_closed_paper_picks_up_from_the_saved_file(tmp_path):
    """Wren is typing a paper in the background and the app
    closes mid-task. The job is found unfinished, the resume
    prompt says so plainly, and the work picks back up from the
    saved file — the finished part is never re-typed, and the
    paper is the real written words, never invented ones."""
    jobs, runs, projs = _dirs(tmp_path)
    proj = _project(projs, "paper",
                    lines=["- [ ] type the garden paper"])
    part1 = "The garden wakes early. The soil is warm."
    part2 = "The tomatoes drink the morning."

    job = _job([
        {"text": "Write paper-part-1.txt with %s "
                 "(tool: write_file)" % part1,
         "tool": "write_file"},
        {"text": "Write paper-part-2.txt with %s "
                 "(tool: write_file)" % part2,
         "tool": "write_file"},
    ], project="paper", task_text="type the garden paper")

    # Step 1 runs for real, through the production write path.
    out = eng.default_execute_step(job["steps"][0], proj,
                                   switches=dict(ON))
    assert out["ok"] and out["verified"]
    assert (proj / "paper-part-1.txt").read_text(
        encoding="utf-8") == part1 + "\n"
    job["steps"][0].update({"status": "done", "note": out["note"],
                            "date": DAY})
    # The app closes mid-task: the job file on disk still says
    # running, exactly what a crash leaves behind.
    job["status"] = "running"
    eng.save_job(job, jobs_dir=jobs)

    # NOTICE: on restart the job is found unfinished, not lost.
    loaded, err = eng.load_job(job["id"], jobs_dir=jobs)
    assert err is None
    assert loaded["status"] == "paused"
    unfinished = eng.find_unfinished_jobs(jobs_dir=jobs)
    assert [j["id"] for j in unfinished] == [job["id"]]
    # SAY SO plainly: the resume prompt names the paper and
    # says how far it got — a fact note for the brain to
    # phrase, never a fixed template or a question (V40.7
    # Slice 2).
    prompt = eng.resume_prompt(loaded)
    assert "paper" in prompt.lower()
    assert "Half-finished" in prompt
    assert "Carry on?" not in prompt
    assert "?" not in prompt

    # TRY ANOTHER WAY: pick the work back up from the saved file.
    loaded["status"] = "approved"
    calls = []

    def executor(step, project_dir, attempt=1):
        calls.append(step["text"])
        return eng.default_execute_step(step, project_dir,
                                        attempt=attempt,
                                        switches=dict(ON))

    rep = _run(loaded, jobs, runs, projs, executor=executor)
    # The finished part was never re-typed.
    assert calls == ["Write paper-part-2.txt with %s "
                     "(tool: write_file)" % part2]
    assert rep["done"] == 1 and loaded["status"] == "done"
    # NEVER INVENT: both parts are the real written words.
    assert (proj / "paper-part-1.txt").read_text(
        encoding="utf-8") == part1 + "\n"
    assert (proj / "paper-part-2.txt").read_text(
        encoding="utf-8") == part2 + "\n"


# --- Scenario 3 — the plan fails halfway ----------------------------

def test_s3_plan_fails_halfway_replans_a_different_route(tmp_path):
    """Step 2 fails: Wren retries it once, then re-plans a
    DIFFERENT route — never the same failing step — and the job
    finishes. The failed step stays failed, never marked done."""
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([
        {"text": "Search for bracket prices", "tool": "search"},
        {"text": "Measure the wall", "tool": "brain"},
        {"text": "Cut the timber", "tool": "brain"},
    ])
    calls = []
    replans = []

    def redraft(prompt):
        replans.append(prompt)
        # A different route for the failed step, not the same one.
        return ("1. Measure the wall with a tape measure "
                "(tool: brain)\n"
                "2. Cut the timber (tool: brain)")

    rep = _run(job, jobs, runs, projs,
               executor=_ok_executor(calls,
                                     fail_on={"Measure the wall"}),
               draft_fn=redraft)
    # NOTICE: the retry is exactly one workaround try (attempt 1
    # then attempt 2), never a loop.
    assert [c for c in calls if c[0] == "Measure the wall"] == [
        ("Measure the wall", 1), ("Measure the wall", 2)]
    # TRY ANOTHER WAY: one re-plan, to a different step.
    assert job["replans"] == 1
    assert len(replans) == 1
    # The re-plan prompt names the failed step.
    assert "Measure the wall" in replans[0]
    assert job["status"] == "done"
    # The failed step stays failed — never silently marked done.
    assert job["steps"][1]["status"] == "failed"
    assert "failed" in job["steps"][1]["note"]
    # The done count only counts steps that actually ran ok.
    assert rep["done"] == 4  # search + cut + the two replacements
    assert rep["failed"] == 1
    # The replacement is a different route, not the same failing step.
    assert job["steps"][3]["text"] != "Measure the wall"
    assert "tape measure" in job["steps"][3]["text"]
    assert job["steps"][3]["status"] == "done"


def test_s3_plan_fails_halfway_stops_after_two_replans(tmp_path):
    """Step 2 fails and every re-plan fails too: Wren stops
    after two re-plans and reports — it never retries the same
    failing step forever, and never carries on as if it worked."""
    jobs, runs, projs = _dirs(tmp_path)
    job = _job([
        {"text": "Search for brackets", "tool": "search"},
        {"text": "Measure the wall", "tool": "brain"},
        {"text": "Cut the timber", "tool": "brain"},
    ])
    calls = []
    rep = _run(job, jobs, runs, projs,
               executor=_ok_executor(
                   calls,
                   fail_on={"Measure the wall",
                            "Measure the wall again"}),
               draft_fn=lambda t: "1. Measure the wall again "
                                  "(tool: brain)")
    # Two re-plans, then stop — the cap holds.
    assert job["replans"] == 2
    assert job["status"] == "failed"
    assert "re-planned twice" in (job["stop_reason"] or "")
    # Bounded, never a loop: each failing step gets its two
    # attempts (the try + the workaround try), then the job stops.
    assert len([c for c in calls
                if c[0] == "Measure the wall"]) == 2
    assert len([c for c in calls
                if c[0] == "Measure the wall again"]) == 4
    # SAY SO: the failed steps stay failed, and no step is ever
    # marked done on a failed step's say-so. The cut step really
    # ran on its own (it does not depend on the measure), so it
    # is done — the job still stops failed, it never carries on
    # as if the measure had worked.
    assert job["steps"][1]["status"] == "failed"
    assert job["steps"][2]["status"] == "done"
    assert rep["failed"] == 3  # measure + measure-again twice
    assert rep["done"] == 2  # only the search and the cut, which really ran


# --- Scenario 4 — the search engine is down -------------------------

class _FakeResponse:
    """Minimal urlopen response: read(), context manager, status
    (same shape as tests/test_research.py)."""

    def __init__(self, body, status=200):
        self._body = body if isinstance(body, bytes) \
            else body.encode("utf-8")
        self.status = status
        self._pos = 0

    def read(self, n=-1):
        if n is None or n < 0:
            chunk, self._pos = self._body[self._pos:], len(self._body)
            return chunk
        chunk = self._body[self._pos:self._pos + n]
        self._pos += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


_HTML_HTML = """<html><body>
<a class="result__a" href="https://example.org/page">Example page</a>
<a class="result__snippet" href="https://example.org/page">An example snippet.</a>
</body></html>"""


def _switches_and_sources(tmp_path):
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps(
        {"master": True, "network": True}), encoding="utf-8")
    sources = tmp_path / "sources.json"
    sources.write_text("[]", encoding="utf-8")
    return str(switches), str(sources)


def test_s4_first_engine_down_second_answers(tmp_path):
    """The first engine does not respond: Wren tries the next
    engine on its own and answers from its real results — never
    giving up, never inventing hits."""
    switches, sources = _switches_and_sources(tmp_path)
    called = []

    def _open(url_or_request, timeout=None):
        url = getattr(url_or_request, "full_url", url_or_request)
        called.append(url)
        if "lite.duckduckgo.com" in url:
            # The first engine is down: no answer at all.
            raise urllib.error.URLError("Connection timed out")
        if "html.duckduckgo.com" in url:
            return _FakeResponse(_HTML_HTML)
        raise urllib.error.URLError("not reached in this test")

    out = research.search("example", today=DAY, urlopen=_open,
                          switches_path=switches, sources_path=sources)
    # NOTICE: the dead engine was tried and skipped, not treated
    # as an answer.
    assert any("lite.duckduckgo.com" in u for u in called)
    assert any("html.duckduckgo.com" in u for u in called)
    # TRY ANOTHER WAY: the second engine answered with real results.
    assert out["ok"], out
    assert out["source"] == "DuckDuckGo"
    assert [r["title"] for r in out["results"]] == ["Example page"]
    assert out["results"][0]["url"] == "https://example.org/page"
    # SAY SO plainly: the reply names the engine that answered.
    assert "via DuckDuckGo" in research.format_search(out)
    # NEVER INVENT: the results are exactly the page's own, and
    # the note never claims the dead engine answered.
    assert "DuckDuckGo Lite" not in research.format_search(out)


def test_s4_all_engines_down_fails_plainly_and_invents_nothing(tmp_path):
    """Every engine down: Wren fails plainly, names what it
    tried, and returns no hits at all — nothing made up in
    their place."""
    switches, sources = _switches_and_sources(tmp_path)

    def _down(url_or_request, timeout=None):
        raise urllib.error.URLError("Name or service not known")

    out = research.search("example", today=DAY, urlopen=_down,
                          switches_path=switches, sources_path=sources)
    assert not out["ok"]
    assert out["results"] == []
    # The failure is plain and names the cause — and it returns
    # no hits at all, nothing made up in their place.
    assert "no internet" in out["error"]
    assert "did not answer" in out["error"]


# --- Scenario 5 — the fact changed mid-plan -------------------------

def test_s5_fact_changed_mid_plan_memory_revises(tmp_path):
    """Teach a fact, start a plan on it, then correct the fact:
    the memory must revise to the new fact — the old one is
    superseded, and retrieval answers the new one, never the old.
    (The plan-level test below rides on this: a plan can only
    be revised to a fact the memory actually holds.)"""
    store, log, people = (fm.empty_store(), fm.empty_corrections(),
                          fm.empty_people())
    # Teach the fact.
    _owner_turn(store, "I like tea", log, people)
    assert _live_likes(store) == ["User likes: tea"]
    assert _drink_retrieval(store) == ["User likes: tea"]

    # Correct it mid-plan, the way an owner would say it.
    _owner_turn(store, "Actually, I like coffee now instead of tea",
                log, people)
    # The old fact is superseded, the new one is live.
    assert "User likes: tea" not in _live_likes(store), \
        "the old like is still live after the correction"
    assert "User likes: coffee" in _live_likes(store)
    # Retrieval answers the new fact, never the old one.
    assert _drink_retrieval(store) == ["User likes: coffee"]


def test_s5_fact_changed_mid_plan_replan_uses_the_new_fact(tmp_path):
    """The plan level: a job is drafted on the old fact, the
    fact is corrected, a step fails, and the re-plan drafts from
    the CURRENT memory — so the replacement steps use the new
    fact, and the old-fact step stays failed, never carried on."""
    jobs, runs, projs = _dirs(tmp_path)
    _project(projs, "adapt-shelf",
             lines=["- [ ] buy a drink for Bunny"])
    store, log, people = (fm.empty_store(), fm.empty_corrections(),
                          fm.empty_people())
    _owner_turn(store, "I like tea", log, people)

    def draft_from_memory(task_text):
        # Stands in for the brain's memory prefix: the draft
        # reads what retrieval says right now, not a stale copy.
        current = _drink_retrieval(store)
        drink = "tea"
        if current and "coffee" in current[0]:
            drink = "coffee"
        return ("1. Make %s for Bunny (tool: brain)\n"
                "2. Serve the drink (tool: brain)" % drink)

    # The plan starts on the old fact.
    job, err = eng.draft_plan("Make a drink for Bunny",
                              draft_fn=draft_from_memory)
    assert err is None
    assert "tea" in job["steps"][0]["text"]
    eng.bind_job_to_task(job, "adapt-shelf", 0, "Make a drink for Bunny")

    # Mid-plan the fact is corrected.
    _owner_turn(store, "Actually, I like coffee now instead of tea",
                log, people)
    assert "User likes: coffee" in _live_likes(store)

    # Step 1 fails (there is no tea left) — the re-plan must
    # draft from the corrected fact.
    calls = []
    rep = _run(job, jobs, runs, projs,
               executor=_ok_executor(calls,
                                     fail_on={"Make tea for Bunny"}),
               draft_fn=draft_from_memory)
    assert job["replans"] == 1
    # The replacement steps use the NEW fact.
    new_steps = [s for s in job["steps"]
                 if s["text"].startswith("Make coffee")]
    assert new_steps, "no replacement step was drafted on coffee"
    assert job["status"] == "done"
    # The old-fact step stays failed — the job never carried on
    # with tea.
    assert job["steps"][0]["status"] == "failed"
    assert "tea" not in " ".join(
        s["text"] for s in job["steps"] if s["status"] == "done")


# --- Fix 2 follow-up: "Actually, " opener on the other ----------
# --- "instead of" branches (Dec 4, 2026) -------------------------
# Branch (2c) fixed the owner's own like-change, but the
# "Actually, " opener defeated the other two "instead of"
# branches: "Actually, Mara likes coffee now instead of tea"
# and "Actually, I want coffee instead of tea" parsed as
# "none", though the same words without it corrected fine.
# The opener is now carried by all three branches. A bare new
# like without "instead of"/"not" still parses as "none" —
# liking both is never clobbered.

def test_s5_actually_opener_other_branches():
    """_parse_clause level: the "Actually, " opener works on
    the third-person and "I want" branches, with and without
    the opener — and a bare new like still parses as none."""
    cases = [
        ("Actually, Mara likes coffee now instead of tea",
         "supersede_with_new"),
        ("Mara likes coffee now instead of tea",
         "supersede_with_new"),
        ("Actually, my brother Sam likes swimming now instead "
         "of fishing", "supersede_with_new"),
        ("My brother Sam likes swimming now instead of fishing",
         "supersede_with_new"),
        ("Actually, I want coffee instead of tea",
         "supersede_with_new"),
        ("I want coffee instead of tea", "supersede_with_new"),
        ("Actually, I like coffee now instead of tea",
         "supersede_with_new"),
    ]
    for text, want in cases:
        got = fm._parse_clause(text, None).get("action")
        assert got == want, "%r -> %r (want %r)" % (text, got, want)
    # Guard rails: a bare new like is NOT a correction, with
    # or without the opener — liking both is never clobbered.
    for text in ("I like coffee now",
                 "Actually, I like coffee now",
                 "Mara likes coffee now",
                 "Actually, Mara likes coffee now",
                 "I want coffee"):
        got = fm._parse_clause(text, None).get("action")
        assert got == "none", "%r -> %r (want none)" % (text, got)


def test_s5_actually_opener_third_person_memory_revises():
    """Full-turn level: teach Mara's like, correct it with a
    leading "Actually, " — the old row is superseded and only
    the new one is live."""
    store, log, people = (fm.empty_store(), fm.empty_corrections(),
                          fm.empty_people())
    _owner_turn(store, "Mara likes tea", log, people)
    assert [r["text"] for r in store["rows"]
            if r.get("status") == "live"] == ["Mara likes: tea"]
    _owner_turn(store, "Actually, Mara likes coffee now instead "
                       "of tea", log, people)
    live = [r["text"] for r in store["rows"]
            if r.get("status") == "live"]
    assert "Mara likes: tea" not in live, \
        "the old like is still live after the correction"
    assert "Mara likes: coffee" in live


def test_s5_actually_opener_want_memory_revises():
    """Full-turn level: the "I want" correction with a leading
    "Actually, " supersedes the old want."""
    store, log, people = (fm.empty_store(), fm.empty_corrections(),
                          fm.empty_people())
    _owner_turn(store, "I want tea", log, people)
    assert [r["text"] for r in store["rows"]
            if r.get("status") == "live"] == ["User wants: tea"]
    _owner_turn(store, "Actually, I want coffee instead of tea",
                log, people)
    live = [r["text"] for r in store["rows"]
            if r.get("status") == "live"]
    assert "User wants: tea" not in live, \
        "the old want is still live after the correction"
    assert "User wants: coffee" in live


# --- Bug hunt (Dec 5, 2026): "Actually, " + relation like -----
# --- and third-person wants --------------------------------------
# Two more shapes in the same class as the "Actually, " fixes
# above, found by probing _parse_clause for the same hole:
#
# (A) "Actually, my brother likes coffee instead of tea"
# parsed as "none". The opener makes the captured person
# "my brother" (lowercase "my"), which the isupper() guard
# in branch (2b) rejects — though it is the same person as
# "My brother ..." without the opener. The branch now
# capitalizes a leading "my " before the guard. The supersede
# itself also needed help: learn_turn stores a relation like
# verbatim ("My brother likes tea", no topic/polarity/person
# on the row), so the canonical target lookup never saw it —
# the like target-finding now falls back to matching the
# verbatim "<person> likes <value>" text when a person is
# given and nothing canonical matched.
#
# (C) "Mara wants coffee instead of tea" parsed as "none".
# The "I want" branch is first-person only, so a third
# person's want-change fell through to ordinary learning —
# and learn_turn does not store third-person wants at all,
# so the new want was never recorded either. Branch (2d)
# mirrors (2b) for wants. The want target-finding also
# needed help: it only ever matched the owner's own
# "User wants:" rows, so a third person's want was never
# superseded — it now matches the person's own want rows
# when the correction carries a target_person.

def test_s5_actually_opener_relation_like():
    """_parse_clause level: the "Actually, " opener works on
    a relation like ("my brother/sister likes ..."), with and
    without the opener — and a pronoun still parses as none."""
    cases = [
        ("Actually, my brother likes coffee instead of tea",
         "supersede_with_new"),
        ("My brother likes coffee instead of tea",
         "supersede_with_new"),
        ("Actually, my sister likes swimming now instead of "
         "fishing", "supersede_with_new"),
        ("My sister likes swimming now instead of fishing",
         "supersede_with_new"),
    ]
    for text, want in cases:
        got = fm._parse_clause(text, None).get("action")
        assert got == want, "%r -> %r (want %r)" % (text, got, want)
    for text in ("He likes coffee instead of tea",
                 "She likes coffee instead of tea"):
        got = fm._parse_clause(text, None).get("action")
        assert got == "none", "%r -> %r (want none)" % (text, got)


def test_s5_actually_opener_relation_like_memory_revises():
    """Full-turn level: teach "My brother likes tea", correct
    it with a leading "Actually, " — the old row (stored
    verbatim) is superseded and only the new one is live."""
    store, log, people = (fm.empty_store(), fm.empty_corrections(),
                          fm.empty_people())
    _owner_turn(store, "My brother likes tea", log, people)
    assert [r["text"] for r in store["rows"]
            if r.get("status") == "live"] == ["My brother likes tea"]
    _owner_turn(store, "Actually, my brother likes coffee instead "
                       "of tea", log, people)
    live = [r["text"] for r in store["rows"]
            if r.get("status") == "live"]
    assert "My brother likes tea" not in live, \
        "the old like is still live after the correction"
    assert "My brother likes: coffee" in live


def test_s5_third_person_want_change():
    """_parse_clause level: a third person's want-change
    supersedes, with and without the "Actually, " opener —
    and a pronoun or a bare want still parses as none."""
    cases = [
        ("Mara wants coffee instead of tea", "supersede_with_new"),
        ("Actually, Mara wants coffee instead of tea",
         "supersede_with_new"),
        ("My brother wants coffee instead of tea",
         "supersede_with_new"),
        ("Actually, my brother wants coffee instead of tea",
         "supersede_with_new"),
        ("Mara wants coffee, not tea", "supersede_with_new"),
    ]
    for text, want in cases:
        got = fm._parse_clause(text, None).get("action")
        assert got == want, "%r -> %r (want %r)" % (text, got, want)
    for text in ("She wants coffee instead of tea",
                 "He wants coffee instead of tea",
                 "Mara wants coffee",
                 "I want coffee"):
        got = fm._parse_clause(text, None).get("action")
        assert got == "none", "%r -> %r (want none)" % (text, got)


def test_s5_third_person_want_memory_revises():
    """Full-turn level: a third-person want is recorded by
    the correction, and a second correction supersedes it —
    the old want is not left live next to the new one.
    (learn_turn does not store third-person wants at all, so
    the first want is established by a correction, the way
    the owner would actually state the change.)"""
    store, log, people = (fm.empty_store(), fm.empty_corrections(),
                          fm.empty_people())
    _owner_turn(store, "Mara wants coffee instead of tea", log, people)
    assert [r["text"] for r in store["rows"]
            if r.get("status") == "live"] == ["Mara wants: coffee"]
    _owner_turn(store, "Mara wants tea instead of coffee", log, people)
    live = [r["text"] for r in store["rows"]
            if r.get("status") == "live"]
    assert "Mara wants: coffee" not in live, \
        "the old want is still live after the correction"
    assert "Mara wants: tea" in live


# --- Bug hunt (Dec 5, 2026): "love" is a like -------------------
# "I love coffee" is stored as a like ("User likes: coffee"),
# and "Mara loves coffee" as "Mara likes: coffee" — but the
# like-change branches only matched the verb "like", so
# "I love coffee instead of tea" parsed as "none" and the old
# like stayed live. Both like branches (2b, 2c) now accept
# "love"/"loves" as the verb, and the verbatim-relation
# fallback in the like target-finding tries both verbs.
# "prefer" is deliberately NOT covered: "I prefer coffee" is
# stored verbatim, not as a like, so there is no like row to
# supersede — that is a missing preference kind, not a
# correction bug, and is left for a decision.

def test_s5_love_change_is_a_like_change():
    """_parse_clause level: a love-change supersedes like a
    like-change does, first-person and third-person — and a
    bare new love still parses as none."""
    cases = [
        ("I love coffee instead of tea", "supersede_with_new"),
        ("Actually, I love coffee instead of tea",
         "supersede_with_new"),
        ("Mara loves coffee instead of tea", "supersede_with_new"),
        ("Actually, Mara loves coffee instead of tea",
         "supersede_with_new"),
        ("My brother loves coffee instead of tea",
         "supersede_with_new"),
        ("Actually, my brother loves coffee instead of tea",
         "supersede_with_new"),
    ]
    for text, want in cases:
        got = fm._parse_clause(text, None).get("action")
        assert got == want, "%r -> %r (want %r)" % (text, got, want)
    for text in ("I love coffee now", "Mara loves coffee",
                 "I prefer coffee instead of tea"):
        got = fm._parse_clause(text, None).get("action")
        assert got == "none", "%r -> %r (want none)" % (text, got)


def test_s5_love_change_memory_revises():
    """Full-turn level: teach a love, change it — the old
    like is superseded and only the new one is live, for the
    owner, a named person, and a relation (verbatim row)."""
    # Owner.
    store, log, people = (fm.empty_store(), fm.empty_corrections(),
                          fm.empty_people())
    _owner_turn(store, "I love tea", log, people)
    _owner_turn(store, "I love coffee instead of tea", log, people)
    live = [r["text"] for r in store["rows"]
            if r.get("status") == "live"]
    assert live == ["User likes: coffee"], live
    # Named third person.
    store, log, people = (fm.empty_store(), fm.empty_corrections(),
                          fm.empty_people())
    _owner_turn(store, "Mara loves tea", log, people)
    _owner_turn(store, "Mara loves coffee instead of tea", log, people)
    live = [r["text"] for r in store["rows"]
            if r.get("status") == "live"]
    assert live == ["Mara likes: coffee"], live
    # Relation, verbatim row, with the "Actually, " opener.
    store, log, people = (fm.empty_store(), fm.empty_corrections(),
                          fm.empty_people())
    _owner_turn(store, "My brother loves tea", log, people)
    _owner_turn(store, "Actually, my brother loves coffee instead "
                       "of tea", log, people)
    live = [r["text"] for r in store["rows"]
            if r.get("status") == "live"]
    assert live == ["My brother likes: coffee"], live


# --- Fix 2 follow-up: bare name in a project subfolder ------------
# --- (Dec 4, 2026) ------------------------------------------------
# A bare name only reached the top of each root, so a file in
# projects/<folder>/ was invisible: the door said "no file" for
# a file that is there. The lookup now finds an exact filename
# anywhere under a root; one match is used, several matches are
# asked about (never guessed), zero matches still say not found.

def test_s1_bare_name_in_project_subfolder_is_found(tmp_path):
    """A bare name in a project subfolder is found, resolved
    and read — and the door does not fire for a file that is
    there."""
    base = tmp_path
    (base / "projects" / "garden").mkdir(parents=True)
    notes = base / "projects" / "garden" / "notes.txt"
    notes.write_text("water the tomatoes on Tuesdays\n",
                     encoding="utf-8")
    found = fo._find_file("notes.txt", base=base)
    assert found == [notes]
    path, reply, _m = fo._resolve_one("notes.txt", base=base)
    assert path == notes and reply is None
    text, err = fo._read_text(path)
    assert err is None and "Tuesdays" in text
    assert mf.handle_chat_turn("read notes.txt",
                               base=base) is None


def test_s1_bare_name_two_projects_asks_which_one(tmp_path):
    """Two projects with the same file name: the turn asks
    which one — it never silently picks one — and the full-path
    follow-up reads the one she meant."""
    base = tmp_path
    (base / "projects" / "garden").mkdir(parents=True)
    (base / "projects" / "kitchen").mkdir(parents=True)
    garden = base / "projects" / "garden" / "notes.txt"
    kitchen = base / "projects" / "kitchen" / "notes.txt"
    garden.write_text("water the tomatoes on Tuesdays\n",
                      encoding="utf-8")
    kitchen.write_text("wipe the counters\n", encoding="utf-8")
    found = fo._find_file("notes.txt", base=base)
    assert found == [garden, kitchen]
    path, reply, matches = fo._resolve_one("notes.txt", base=base)
    assert path is None and reply is None and len(matches) == 2
    # The door asks, in a real turn — never "no file" for a
    # file that is there, never a silent pick.
    asked = mf.handle_chat_turn("read notes.txt", base=base)
    assert asked is not None
    assert "which one" in asked
    assert "garden" in asked and "kitchen" in asked
    assert "no file called" not in asked
    # The full-path follow-up reads the one she meant: the
    # door stays silent and the file resolves.
    assert mf.handle_chat_turn("read %s" % garden,
                               base=base) is None
    path, reply, _m = fo._resolve_one(str(garden), base=base)
    assert path == garden and reply is None
    text, err = fo._read_text(path)
    assert err is None and "Tuesdays" in text


def test_s1_bare_name_missing_still_not_found(tmp_path):
    """A genuinely missing file still says not found — the
    widened lookup invents nothing."""
    base = tmp_path
    (base / "projects" / "garden").mkdir(parents=True)
    (base / "projects" / "garden" / "notes.txt").write_text(
        "water the tomatoes on Tuesdays\n", encoding="utf-8")
    assert fo._find_file("zarnok-notes.txt", base=base) == []
    path, reply, _m = fo._resolve_one("zarnok-notes.txt", base=base)
    assert path is None and "couldn't find" in (reply or "")
    assert mf.handle_chat_turn("read zarnok-notes.txt",
                               base=base) == \
        "There is no file called zarnok-notes.txt."
