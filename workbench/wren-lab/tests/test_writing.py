"""Tests for long-form writing stage 1: the writing job (Wren PC).

What is proven here:
  * detection is narrow — "write an article/book about X, making
    these points" routes to writing; "write a reply", "write a
    note", "write down", a shopping list, and ordinary chat do not;
  * the request parses: topic, points (numbered / semicolons /
    "making these points:"), kind (article vs book), length, tone;
  * the outline comes from the model when it can, and falls back
    to a deterministic shape built only from the owner's own
    points when it cannot — never a made-up plan;
  * a book outline is a tree (parts -> chapters -> sections),
    flattened in document order, rendered with headings by depth;
  * a run writes one section at a time, saves the draft after
    EVERY section, checks every owner point, marks unsourced
    sections opinion-only, and cuts duplicated paragraphs;
  * rewriting one section leaves the rest of the draft
    byte-identical; a failed section stops the job plainly and
    the draft holds what is written so far; "carry on" resumes;
  * nothing is written before the outline is approved, and
    Master OFF / files OFF refuse plainly;
  * the chat branch runs the whole flow (start -> approve -> run)
    and the same branch runs in the CLI talk path and in the GUI
    chat path.

All file use is in temp dirs. The real jobs dir, the real
projects folder, and the real switches file are never touched.
Every example is invented — never real personal data.
Genderless language throughout.
"""

import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import chat as chatmod  # noqa: E402
from tools import forever_memory as fm  # noqa: E402
from tools import writing as wmod  # noqa: E402
import main as mainmod  # noqa: E402

SWITCHES = {"master": True, "files": True}

TOPIC = "why community gardens matter"
POINTS = ["community gardens cut food bills",
          "gardens bring neighbours together",
          "growing food teaches children patience"]
REQUEST = ("Write an article about %s, making these points: "
           "1. %s; 2. %s; 3. %s."
           % (TOPIC, POINTS[0], POINTS[1], POINTS[2]))


# --- Fake brains -------------------------------------------------------

def _fake_outline(prompt, points):
    """An outline in the strict format, one section per point
    plus opening and closing — what a well-behaved model
    returns for the outline prompt."""
    lines = []
    lines.append("1. Opening — why this matters (about 200 words)")
    for i, p in enumerate(points, 2):
        head = " ".join(p.split()[:6]).strip(" ,;:")
        head = head[:1].upper() + head[1:]
        lines.append("%d. %s — %s (about 250 words)"
                     % (i, head, p))
    lines.append("%d. Closing — what it all adds up to "
                 "(about 200 words)" % (len(points) + 2))
    return "\n".join(lines)


def _fake_section(prompt):
    """A section that carries its brief's points: the text
    echoes the points listed under "Points this section must
    carry", so the points checklist can pass. Never adds a
    date, a number, or a quote."""
    lines = []
    in_points = False
    for line in prompt.splitlines():
        if line.startswith("Points this section must carry:"):
            in_points = True
            continue
        if in_points and line.startswith("- "):
            lines.append(line[2:].strip())
        elif in_points and not line.startswith("- "):
            in_points = False
    if not lines:
        lines.append("This section argues its claim in plain words.")
    body = []
    for point in lines:
        body.append("Here is the point in plain words: %s. "
                    "It holds because people see it every day."
                    % point)
    return "\n\n".join(body)


def _fake_generate(task, prompt, max_tokens=None, models_dir=None,
                   temperature=None, **_kw):
    if "Plan an article" in prompt or "Plan a book" in prompt:
        return {"ok": True, "text": _fake_outline(prompt, POINTS)}
    if "Write one section" in prompt:
        return {"ok": True, "text": _fake_section(prompt)}
    return {"ok": False, "error": "unexpected prompt"}


def _failing_generate(task, prompt, max_tokens=None, models_dir=None,
                      temperature=None, **_kw):
    return {"ok": False, "error": "the brain could not answer"}


def _book_outline_generate(task, prompt, max_tokens=None,
                           models_dir=None, temperature=None, **_kw):
    if "Plan a book" in prompt:
        return {"ok": True, "text": (
            "Part 1: The idea\n"
            "  Chapter 1: Roots\n"
            "  1. Opening — why gardens matter (about 200 words)\n"
            "  2. Gardens cut food bills — community gardens cut "
            "food bills (about 250 words)\n"
            "Part 2: The people\n"
            "  Chapter 1: Neighbours\n"
            "  1. Gardens bring neighbours together — gardens bring "
            "neighbours together (about 250 words)\n"
            "  2. Growing food teaches children patience — growing "
            "food teaches children patience (about 250 words)\n"
            "  3. Closing — what it all adds up to "
            "(about 200 words)\n")}
    if "Write one section" in prompt:
        return {"ok": True, "text": _fake_section(prompt)}
    return {"ok": False, "error": "unexpected prompt"}


def _start(tmp_path, generate_fn=_fake_generate, request=None):
    req = request or wmod.parse_writing_request(REQUEST)
    assert req is not None
    job, reply = wmod.start_writing_job(
        req, generate_fn=generate_fn,
        jobs_dir=tmp_path / "jobs", projects_dir=tmp_path / "projects",
        switches=dict(SWITCHES))
    assert job is not None, reply
    return job, reply


def _approve_and_run(job, tmp_path, generate_fn=_fake_generate):
    from tools import steps_engine as eng
    _job, err = eng.approve_plan(job)
    assert err is None, err
    wmod.save_writing_job(job, jobs_dir=tmp_path / "jobs")
    return wmod.run_writing_job(
        job, generate_fn=generate_fn,
        jobs_dir=tmp_path / "jobs",
        projects_dir=tmp_path / "projects",
        switches=dict(SWITCHES))


# --- Detection and parsing ----------------------------------------------

def test_detection_routes_long_pieces_only():
    for text in (
            "Write an article about fences, making these points: 1. cedar lasts.",
            "Write a book about my life.",
            "Can you write an essay about rain?",
            "Write a paper about soil, arguing that compost helps.",
            "Write a report about the shelter build."):
        assert wmod.is_writing_request(text), text
    for text in (
            "Write a reply to Sam.",
            "Write a note about the fence.",
            "Write down the shopping list.",
            "Write me a message for Violet.",
            "Write a shopping list.",
            "Write an email to the council.",
            "What is the weather like?",
            "Tell me about community gardens.",
            "Write it down when I say so."):
        assert not wmod.is_writing_request(text), text


def test_parse_topic_points_kind_length_tone():
    req = wmod.parse_writing_request(REQUEST)
    assert req["kind"] == "article"
    assert req["topic"] == TOPIC
    assert req["points"] == POINTS
    assert req["length"] == "medium"
    assert req["tone"] is None
    req = wmod.parse_writing_request(
        "Write a short book about bees in a gentle voice, making "
        "these points: bees pollinate crops; hives need care.")
    assert req["kind"] == "book"
    assert req["topic"] == "bees"
    assert req["points"] == ["bees pollinate crops",
                             "hives need care"]
    assert req["length"] == "short"
    assert req["tone"] == "gentle"
    req = wmod.parse_writing_request(
        "Write an article about fences, about 2000 words.")
    assert req["length"] == "long"
    req = wmod.parse_writing_request(
        "Write an article about fences.")
    assert req["topic"] == "fences"
    assert req["points"] == []


def test_parse_points_numbered_lines_and_semicolons():
    req = wmod.parse_writing_request(
        "Write an article about soil, making these points:\n"
        "1. compost feeds the soil\n2. worms do the work")
    assert req["points"] == ["compost feeds the soil",
                             "worms do the work"]
    req = wmod.parse_writing_request(
        "Write an article about soil, making the point that "
        "compost feeds the soil.")
    assert req["points"] == ["compost feeds the soil"]


def test_rewrite_status_and_approval_detection():
    assert wmod.parse_rewrite_request(
        "rewrite section 2, make it angrier") == (
        2, "make it angrier")
    assert wmod.parse_rewrite_request(
        "Please rewrite section 3.") == (3, "")
    assert wmod.parse_rewrite_request("rewrite the article") is None
    assert wmod.is_writing_status_request("how is my article going?")
    assert wmod.is_writing_status_request("writing status")
    assert not wmod.is_writing_status_request("how is my day going?")
    for yes in ("go", "yes", "write it", "go ahead", "looks good"):
        assert wmod.is_writing_approval(yes)
    assert not wmod.is_writing_approval("go away")
    assert not wmod.is_writing_approval("yes, but change section 2")


def test_clean_section_text_strips_label_echo():
    # A first line that just repeats the heading goes.
    assert wmod._clean_section_text(
        "Opening\nSome words here.", "Opening") == "Some words here."
    # A first line that starts with the heading as a label
    # ("Section 1 — ...") loses the label, keeps the words.
    assert wmod._clean_section_text(
        "Section 1 — Growing Our Own: the text.",
        "Section 1") == "Growing Our Own: the text."
    # Anything else is left alone — the words are never edited.
    assert wmod._clean_section_text(
        "Section 2 is where the argument turns.",
        "Opening") == "Section 2 is where the argument turns."
    assert wmod._clean_section_text(
        "```\nPlain words.\n```", "Opening") == "Plain words."


def test_outline_edit_parsing():
    assert wmod.parse_outline_edit("drop section 3") == ("drop", 3)
    assert wmod.parse_outline_edit(
        "move section 2 up") == ("move", 2, "up")
    assert wmod.parse_outline_edit(
        "make it shorter") == ("length", "short")
    assert wmod.parse_outline_edit(
        "add a section about water") == ("add", "water")
    assert wmod.parse_outline_edit("looks good") is None


# --- Outline --------------------------------------------------------------

def test_outline_from_model_and_deterministic_fallback(tmp_path):
    job, reply = _start(tmp_path)
    secs = wmod.flatten_sections(job["writing"]["outline"])
    assert len(secs) == 5  # opening + 3 points + closing
    assert secs[0]["heading"] == "Opening"
    assert secs[-1]["heading"] == "Closing"
    assert "Say go" in reply
    assert job["status"] == "awaiting_approval"
    # Every owner point is carried by at least one section.
    carried = set()
    for sec in secs:
        carried.update(sec.get("points") or [])
    assert carried == {0, 1, 2}
    # The fallback: no model, still a real outline from the
    # owner's own points — never a made-up plan.
    job2, reply2 = _start(tmp_path, generate_fn=_failing_generate)
    secs2 = wmod.flatten_sections(job2["writing"]["outline"])
    assert len(secs2) == 5
    assert secs2[1]["claim"] == POINTS[0]
    assert "starter shape" in reply2


def test_book_outline_is_a_tree(tmp_path):
    req = wmod.parse_writing_request(
        "Write a book about %s, making these points: 1. %s; 2. %s; "
        "3. %s." % (TOPIC, POINTS[0], POINTS[1], POINTS[2]))
    job, _reply = wmod.start_writing_job(
        req, generate_fn=_book_outline_generate,
        jobs_dir=tmp_path / "jobs",
        projects_dir=tmp_path / "projects", switches=dict(SWITCHES))
    outline = job["writing"]["outline"]
    assert [n["kind"] for n in outline] == ["part", "part"]
    assert outline[0]["heading"] == "The idea"
    secs = wmod.flatten_sections(outline)
    assert len(secs) == 5
    assert [s["heading"] for s in secs] == [
        "Opening", "Gardens cut food bills",
        "Gardens bring neighbours together",
        "Growing food teaches children patience", "Closing"]
    draft = wmod.render_draft(job)
    assert "## Part 1: The idea" in draft
    assert "### Chapter 1: Roots" in draft
    # Section headings appear once the sections are written.
    report = _approve_and_run(job, tmp_path,
                              generate_fn=_book_outline_generate)
    assert report["ok"] is True, report
    draft = (tmp_path / "projects" / job["writing"]["slug"]
             / "draft.md").read_text(encoding="utf-8")
    assert "#### Opening" in draft
    assert "#### Gardens cut food bills" in draft


def test_outline_edits_drop_move_length_add(tmp_path):
    job, _reply = _start(tmp_path)
    _job, err = wmod.apply_outline_edit(job, ("drop", 5))
    assert err is None, err
    assert len(wmod.flatten_sections(job["writing"]["outline"])) == 4
    _job, err = wmod.apply_outline_edit(job, ("move", 2, "down"))
    assert err is None, err
    secs = wmod.flatten_sections(job["writing"]["outline"])
    assert secs[1]["heading"] == "Gardens bring neighbours together"
    _job, err = wmod.apply_outline_edit(job, ("length", "short"))
    assert err is None, err
    assert all(s["budget"] == 150 for s in
               wmod.flatten_sections(job["writing"]["outline"]))
    _job, err = wmod.apply_outline_edit(job, ("add", "water"))
    assert err is None, err
    assert len(wmod.flatten_sections(job["writing"]["outline"])) == 5
    # Dropping the last section is refused, and the outline is
    # left exactly as it was.
    job2, _r = _start(tmp_path, generate_fn=_failing_generate)
    _job, err = wmod.apply_outline_edit(job2, ("drop", 1))
    assert err is None
    for _i in range(3):
        _job, err = wmod.apply_outline_edit(job2, ("drop", 1))
        assert err is None
    assert len(wmod.flatten_sections(job2["writing"]["outline"])) == 1
    _job, err = wmod.apply_outline_edit(job2, ("drop", 1))
    assert err is not None
    assert len(wmod.flatten_sections(job2["writing"]["outline"])) == 1
    # An approved job's outline cannot be edited any more.
    from tools import steps_engine as eng
    _job, err = eng.approve_plan(job)
    assert err is None
    _job, err = wmod.apply_outline_edit(job, ("drop", 1))
    assert err is not None


# --- Running -----------------------------------------------------------------

def test_run_writes_sections_saves_draft_and_checks_points(tmp_path):
    job, _reply = _start(tmp_path)
    report = _approve_and_run(job, tmp_path)
    assert report["ok"] is True, report
    assert report["sections_done"] == 5
    assert job["status"] == "done"
    draft_path = tmp_path / "projects" / job["writing"]["slug"] \
        / "draft.md"
    assert draft_path.exists()
    draft = draft_path.read_text(encoding="utf-8")
    assert "Sourced parts: none yet" in draft
    assert "## Opening" in draft
    for point in POINTS:
        assert point.split()[0] in draft
    check = report["check"]
    assert check["points_missing"] == [], check
    assert len(check["points_present"]) == 3
    assert len(check["opinion_only"]) == 5
    assert "all 3 of your points are in it" in check["summary"]
    # The draft header carries the honesty lines.
    assert "check any fact in it before you use it" in draft


def test_stitch_cuts_duplicated_paragraphs(tmp_path):
    job, _reply = _start(tmp_path)

    def _repeating_generate(task, prompt, max_tokens=None,
                            models_dir=None, temperature=None, **_kw):
        if "Plan an article" in prompt:
            return {"ok": True,
                    "text": _fake_outline(prompt, POINTS)}
        if "Write one section" in prompt:
            return {"ok": True, "text": (
                "Here is the point in plain words: %s. It holds "
                "because people see it every day.\n\n"
                "Here is the point in plain words: %s. It holds "
                "because people see it every day."
                % (POINTS[0], POINTS[0]))}
        return {"ok": False, "error": "unexpected prompt"}

    report = _approve_and_run(job, tmp_path,
                              generate_fn=_repeating_generate)
    assert report["ok"] is True, report
    draft = (tmp_path / "projects" / job["writing"]["slug"]
             / "draft.md").read_text(encoding="utf-8")
    # 10 identical paragraphs went in; 5 came out — one per
    # section, because a section is never emptied by the
    # stitch even when every paragraph in it repeats.
    assert draft.count("Here is the point in plain words") == 5
    assert report["check"]["duplicates_removed"] == 5


def test_rewrite_one_section_leaves_the_rest_identical(tmp_path):
    job, _reply = _start(tmp_path)
    report = _approve_and_run(job, tmp_path)
    assert report["ok"] is True
    before = dict(job["writing"]["sections"])
    before_texts = {k: v["text"] for k, v in before.items()}

    def _angry_generate(task, prompt, max_tokens=None,
                        models_dir=None, temperature=None, **_kw):
        if "Rewrite this section" in prompt:
            return {"ok": True, "text": (
                "This section is rewritten, angrier now: %s. "
                "And that is that." % POINTS[1])}
        return _fake_generate(task, prompt, max_tokens, models_dir,
                              temperature)

    ok, reply = wmod.rewrite_section(
        job, 2, "make it angrier", generate_fn=_angry_generate,
        jobs_dir=tmp_path / "jobs",
        projects_dir=tmp_path / "projects", switches=dict(SWITCHES))
    assert ok is True, reply
    after = job["writing"]["sections"]
    for key, text in before_texts.items():
        if key != "s2":
            assert after[key]["text"] == text
    assert "angrier now" in after["s2"]["text"]
    assert "Section 2 rewritten" in reply


def test_failed_section_stops_and_carry_on_resumes(tmp_path):
    job, _reply = _start(tmp_path)

    def _fails_on_second(task, prompt, max_tokens=None,
                         models_dir=None, temperature=None, **_kw):
        # The second section fails on both attempts (the retry
        # included), so the job must stop plainly.
        if "Plan an article" in prompt:
            return {"ok": True,
                    "text": _fake_outline(prompt, POINTS)}
        if "gardens cut food bills" in prompt.lower():
            return {"ok": False, "error": "the brain could not answer"}
        return {"ok": True, "text": _fake_section(prompt)}

    report = _approve_and_run(job, tmp_path,
                              generate_fn=_fails_on_second)
    assert report["ok"] is False
    assert report["sections_done"] == 1
    assert job["status"] == "stopped"
    draft_path = tmp_path / "projects" / job["writing"]["slug"] \
        / "draft.md"
    draft = draft_path.read_text(encoding="utf-8")
    assert "## Opening" in draft
    assert "Closing" not in draft
    # Carry on with a working brain finishes the piece.
    report2 = wmod.run_writing_job(
        job, generate_fn=_fake_generate,
        jobs_dir=tmp_path / "jobs",
        projects_dir=tmp_path / "projects",
        switches=dict(SWITCHES))
    assert report2["ok"] is True, report2
    assert job["status"] == "done"


def test_nothing_written_before_approval(tmp_path):
    job, _reply = _start(tmp_path)
    report = wmod.run_writing_job(
        job, generate_fn=_fake_generate,
        jobs_dir=tmp_path / "jobs",
        projects_dir=tmp_path / "projects",
        switches=dict(SWITCHES))
    assert report["ok"] is False
    assert "never approved" in report["error"]
    assert not (tmp_path / "projects").exists()


def test_gates_refuse_plainly(tmp_path):
    req = wmod.parse_writing_request(REQUEST)
    for switches, needle in (
            ({"master": False,
              "files": True}, "Master switch is OFF"),
            ({"master": True,
              "files": False}, "files switch is OFF")):
        job, reply = wmod.start_writing_job(
            req, generate_fn=_fake_generate,
            jobs_dir=tmp_path / "jobs",
            projects_dir=tmp_path / "projects", switches=switches)
        assert job is None
        assert needle in reply
    # The chat branch refuses the same way.
    reply = wmod.handle_chat_turn(
        REQUEST, switches={"master": False,
                           "files": True},
        jobs_dir=tmp_path / "jobs",
        projects_dir=tmp_path / "projects")
    assert "Master switch is OFF" in reply


def test_job_save_load_and_carry_on_prompt(tmp_path):
    job, _reply = _start(tmp_path)
    job["status"] = "running"
    wmod.save_writing_job(job, jobs_dir=tmp_path / "jobs")
    loaded, err = wmod.load_writing_job(job["id"],
                                        jobs_dir=tmp_path / "jobs")
    assert err is None
    # A job found "running" comes back paused, never running.
    assert loaded["status"] == "paused"
    assert "paused" in (loaded.get("stop_reason") or "")
    pending = wmod.find_pending_writing_job(
        jobs_dir=tmp_path / "jobs")
    assert pending is not None
    assert pending["id"] == job["id"]
    assert "1 of 5 sections" in wmod.job_status(pending) or \
        "0 of 5 sections" in wmod.job_status(pending)


# --- Chat branch --------------------------------------------------------------

def test_chat_branch_start_approve_run_end_to_end(tmp_path):
    jobs = tmp_path / "jobs"
    projects = tmp_path / "projects"
    reply = wmod.handle_chat_turn(
        REQUEST, switches=dict(SWITCHES), generate_fn=_fake_generate,
        jobs_dir=jobs, projects_dir=projects)
    assert "Outline for" in reply
    assert "Say go" in reply
    # A second writing request while one waits: plain answer,
    # no new job.
    reply2 = wmod.handle_chat_turn(
        "Write an article about bees.", switches=dict(SWITCHES),
        generate_fn=_fake_generate, jobs_dir=jobs,
        projects_dir=projects)
    assert "already a article waiting" in reply2
    # Status while waiting.
    assert "0 of 5 sections" in wmod.handle_chat_turn(
        "how is my article going?", switches=dict(SWITCHES),
        generate_fn=_fake_generate, jobs_dir=jobs,
        projects_dir=projects)
    # "go" writes it.
    reply3 = wmod.handle_chat_turn(
        "go", switches=dict(SWITCHES), generate_fn=_fake_generate,
        jobs_dir=jobs, projects_dir=projects)
    assert "Done — 5 sections written" in reply3
    assert "all 3 of your points are in it" in reply3
    # After it is done, a bare "yes" is ordinary chat again.
    assert wmod.handle_chat_turn(
        "yes", switches=dict(SWITCHES), generate_fn=_fake_generate,
        jobs_dir=jobs, projects_dir=projects) is None
    # Ordinary chat falls through.
    assert wmod.handle_chat_turn(
        "What is the weather like?", switches=dict(SWITCHES),
        generate_fn=_fake_generate, jobs_dir=jobs,
        projects_dir=projects) is None


def test_chat_branch_outline_edit_rewrite_and_drop(tmp_path):
    jobs = tmp_path / "jobs"
    projects = tmp_path / "projects"
    wmod.handle_chat_turn(
        REQUEST, switches=dict(SWITCHES), generate_fn=_fake_generate,
        jobs_dir=jobs, projects_dir=projects)
    reply = wmod.handle_chat_turn(
        "drop section 5", switches=dict(SWITCHES),
        generate_fn=_fake_generate, jobs_dir=jobs,
        projects_dir=projects)
    assert "Changed. Here is the outline now" in reply
    assert "Closing" not in reply
    reply = wmod.handle_chat_turn(
        "drop it", switches=dict(SWITCHES),
        generate_fn=_fake_generate, jobs_dir=jobs,
        projects_dir=projects)
    assert "Dropped it" in reply
    assert wmod.find_pending_writing_job(jobs_dir=jobs) is None
    # A rewrite of a section that is not written yet says so.
    wmod.handle_chat_turn(
        REQUEST, switches=dict(SWITCHES), generate_fn=_fake_generate,
        jobs_dir=jobs, projects_dir=projects)
    reply = wmod.handle_chat_turn(
        "rewrite section 2", switches=dict(SWITCHES),
        generate_fn=_fake_generate, jobs_dir=jobs,
        projects_dir=projects)
    assert "not written yet" in reply


def test_cli_and_gui_branches_route_writing(tmp_path, monkeypatch):
    monkeypatch.setattr(wmod, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(wmod, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr("tools.brain.generate",
                        lambda *a, **k: _fake_generate(*a, **k))
    store = fm.empty_store()
    people = fm.empty_people()
    profile = fm.empty_profile()
    reply = mainmod._handle_command_turn(
        REQUEST, store, people, profile, "2026-11-11",
        dict(SWITCHES))
    assert reply is not None and "Outline for" in reply
    assert "Say go" in reply
    reply = chatmod._handle_command_turn(
        "go", store, people, "2026-11-11", paths={})
    assert reply is not None and "Done — 5 sections written" in reply
    # Ordinary chat still falls through in both paths.
    assert mainmod._handle_command_turn(
        "What is the meaning of life?", store, people, profile,
        "2026-11-11", dict(SWITCHES)) is None
    assert chatmod._handle_command_turn(
        "What is the meaning of life?", store, people, "2026-11-11",
        paths={}) is None
    # "What is the weather like?" is NOT ordinary chat any more:
    # the paraphrase layer (Stage 2) reads it as a weather ask
    # ("what's the weather" is the authored example), so the
    # research door claims it and refuses plainly — the network
    # switch is off here — instead of letting the brain guess
    # the weather. Both paths agree. They word the same refusal
    # differently (the CLI path returns the research door's
    # "network switch is OFF" fallback, the GUI path the
    # do-channel's "Network tools switch is off" template), so
    # assert the substance — the switch named and the word
    # "off" — which is the design's own check in research.py,
    # not the exact wording.
    reply = mainmod._handle_command_turn(
        "What is the weather like?", store, people, profile,
        "2026-11-11", dict(SWITCHES))
    assert reply is not None
    assert "network" in reply.lower() and "off" in reply.lower(), reply
    reply = chatmod._handle_command_turn(
        "What is the weather like?", store, people, "2026-11-11",
        paths={})
    assert reply is not None
    assert "network" in reply.lower() and "off" in reply.lower(), reply
