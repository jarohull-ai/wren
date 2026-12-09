"""Tests for the Wren graphical window (V4 GUI).

Headless where possible: the SVG renderer, the project notes /
tasks store, switch wiring and the chat turn are all plain
functions and are tested without a display. The one test that
needs a real window (building the app and drawing the real
project SVGs on a Canvas) skips plainly when there is no
display — run it under Xvfb (xvfb-run) to prove it live.
"""

import json
import sys
import tkinter as tk
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import app as appmod
from gui import chat as chatmod
from gui import project_store as pstore
from gui import svg_render
from gui import switches_info
from tools import forever_memory as fm
from tools import project_note as pn
from tools import runner as runnermod
from gui.app import (WrenGui, format_brain_status,
                     format_multimodel_status, format_voice_status,
                     wait_for_background_threads)

PROJECTS = BASE / "projects"
REAL_SVGS = sorted(PROJECTS.rglob("*.svg"))


# --- SVG renderer: the project's own generated drawings ---------

def test_svg_real_drawings_parse_clean():
    """Every SVG the tools have actually generated parses with
    no error, real drawing commands, and nothing unsupported —
    the subset claim, checked against the real files."""
    assert REAL_SVGS, "no SVG files under projects/ to check against"
    for path in REAL_SVGS:
        parsed = svg_render.parse_svg_file(path)
        assert parsed["error"] is None, path
        assert parsed["commands"], path
        assert parsed["unsupported"] == [], (path, parsed["unsupported"])
        kinds = {c[0] for c in parsed["commands"]}
        assert kinds & {"line", "rect", "text", "polyline"}, (path, kinds)


def test_svg_blueprint_rotated_text_is_placed():
    """The blueprint uses rotate() transforms on <g>; the text
    still lands somewhere sensible (finite coords, inside the
    sheet) instead of at the unrotated spot."""
    path = PROJECTS / "wooden_box_200mm_x_120mm_x_80mm" / \
        "wooden_box_200mm_x_120mm_x_80mm_blueprint.svg"
    parsed = svg_render.parse_svg_file(path)
    assert parsed["error"] is None
    texts = [c for c in parsed["commands"] if c[0] == "text"]
    assert texts
    for _kind, (x, y), _text, _size, _anchor, _bold, _fill in texts:
        assert 0 <= x <= parsed["width"] + 1
        assert 0 <= y <= parsed["height"] + 1


def test_svg_path_arc_flattens_to_points():
    """The coil glyph path (M … A …) becomes a polyline with
    real intermediate points, not just its endpoints."""
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="100" '
           'height="100" viewBox="0 0 100 100">'
           '<path d="M 10 50 A 8 8 0 0 1 26 50" fill="none" '
           'stroke="#111111" stroke-width="2"/></svg>')
    parsed = svg_render.parse_svg(svg)
    assert parsed["error"] is None
    assert parsed["unsupported"] == []
    polys = [c for c in parsed["commands"] if c[0] == "polyline"]
    assert len(polys) == 1
    assert len(polys[0][1]) > 2
    assert polys[0][1][0] == (10.0, 50.0)
    assert polys[0][1][-1] == (26.0, 50.0)


def test_svg_cubic_curve_is_sampled():
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="100" '
           'height="100" viewBox="0 0 100 100">'
           '<path d="M 0 0 C 30 0 60 100 100 100" fill="none" '
           'stroke="#111111"/></svg>')
    parsed = svg_render.parse_svg(svg)
    assert parsed["error"] is None
    polys = [c for c in parsed["commands"] if c[0] == "polyline"]
    assert len(polys[0][1]) > 2


def test_svg_unknown_element_is_reported_not_silent():
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="100" '
           'height="100"><image href="x.png" width="10" height="10"/>'
           '<line x1="0" y1="0" x2="10" y2="10" stroke="#111"/></svg>')
    parsed = svg_render.parse_svg(svg)
    assert parsed["error"] is None
    assert any("image" in u for u in parsed["unsupported"])
    assert any(c[0] == "line" for c in parsed["commands"])


def test_svg_unknown_path_command_is_reported():
    parsed = svg_render.parse_svg(
        '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
        '<path d="M 0 0 X 5 5" fill="none" stroke="#111"/></svg>')
    assert parsed["unsupported"]


def test_svg_malformed_file_is_an_error_not_a_crash():
    parsed = svg_render.parse_svg("<svg><line")
    assert parsed["error"] is not None
    assert parsed["commands"] == []


def test_svg_fit_scale_keeps_proportions():
    parsed = {"width": 800, "height": 400, "viewBox": (0, 0, 800, 400),
              "commands": [], "unsupported": [], "error": None}
    scale, _ox, _oy = svg_render.fit_scale(parsed, 400, 400)
    assert scale == pytest.approx(0.48, abs=0.01)


def test_svg_percent_rect_uses_viewbox():
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="800" '
           'height="400" viewBox="0 0 800 400">'
           '<rect width="100%" height="100%" fill="white"/></svg>')
    parsed = svg_render.parse_svg(svg)
    rects = [c for c in parsed["commands"] if c[0] == "rect"]
    assert len(rects) == 1
    assert rects[0][1] == (0.0, 0.0)
    assert rects[0][2] == (800.0, 400.0)


# --- Project notes and tasks (plain files) -----------------------

def test_project_notes_round_trip(tmp_path):
    proj = tmp_path / "shelf"
    proj.mkdir()
    assert pstore.read_notes(proj) == ""
    ok, _msg = pstore.save_notes(proj, "Cut the sides first.\n")
    assert ok
    assert (proj / "notes.md").read_text() == "Cut the sides first.\n"
    assert pstore.read_notes(proj) == "Cut the sides first.\n"


def test_project_tasks_round_trip(tmp_path):
    proj = tmp_path / "shelf"
    proj.mkdir()
    assert pstore.read_tasks(proj) == []
    ok, _msg, tasks = pstore.add_task(proj, "buy wood")
    assert ok
    assert tasks == [{"text": "buy wood", "done": False}]
    ok, _msg, tasks = pstore.add_task(proj, "cut sides")
    assert len(tasks) == 2
    ok, _msg, tasks = pstore.toggle_task(proj, 0)
    assert ok and tasks[0]["done"] is True
    assert (proj / "tasks.md").read_text() == (
        "- [x] buy wood\n- [ ] cut sides\n")
    # Read back from disk: the toggle survived the round trip.
    assert pstore.read_tasks(proj) == tasks
    ok, msg, _t = pstore.add_task(proj, "   ")
    assert not ok and "empty" in msg
    ok, _msg, _t = pstore.toggle_task(proj, 99)
    assert not ok


def test_project_tasks_toggle_keeps_other_lines(tmp_path):
    # A hand-edited tasks.md keeps its headings and notes when a
    # task is toggled or added — only the task line changes.
    proj = tmp_path / "shelf"
    proj.mkdir()
    (proj / "tasks.md").write_text(
        "# Shopping\n- [ ] buy milk\n"
        "Note: check the pantry first\n- [x] done thing\n")
    ok, _msg, tasks = pstore.toggle_task(proj, 0)
    assert ok and tasks[0]["done"] is True
    assert (proj / "tasks.md").read_text() == (
        "# Shopping\n- [x] buy milk\n"
        "Note: check the pantry first\n- [x] done thing\n")
    ok, _msg, tasks = pstore.add_task(proj, "buy bread")
    assert ok
    assert (proj / "tasks.md").read_text() == (
        "# Shopping\n- [x] buy milk\n"
        "Note: check the pantry first\n- [x] done thing\n"
        "- [ ] buy bread\n")


def test_project_listing_real_tree():
    entries = pstore.list_projects(PROJECTS)
    names = [e["name"] for e in entries]
    assert "9v_battery_330_ohm_resistor_and_a_red_led" in names
    assert "spectrum-tone-5000hz.svg" in names  # a loose file, listed
    images = pstore.list_images(PROJECTS)
    assert len(images) >= 4
    assert all(Path(p).suffix.lower() == ".svg" for p in images)


def test_project_text_file_reader(tmp_path):
    target = tmp_path / "note.md"
    target.write_text("hello\n")
    ok, text = pstore.read_text_file(target)
    assert ok and text == "hello\n"
    binary = tmp_path / "blob.bin"
    binary.write_bytes(b"\x00\x01\x02")
    ok, _msg = pstore.read_text_file(binary)
    assert not ok


# --- Switch wiring (same file, same flips as the CLI) -----------

def _switches_file(tmp_path, **overrides):
    path = tmp_path / "switches.json"
    data = {"master": True, "network": False,
            "security": True, "soak_digest": False, "tools": True,
            "system_audio": False, "voice": False,
            "duplex_listening": False}
    data.update(overrides)
    path.write_text(json.dumps(data))
    return str(path)


def test_switches_read_defaults_and_values(tmp_path):
    path = _switches_file(tmp_path)
    s = switches_info.read_switches(path)
    assert s["master"] is True
    assert s["multimodel"] is True  # on by default when the key is absent
    missing = switches_info.read_switches(str(tmp_path / "nope.json"))
    assert missing["master"] is True and missing["voice"] is False


def test_switches_flip_round_trip(tmp_path):
    path = _switches_file(tmp_path)
    for key, value in (("master", False), ("master", True),
                       ("network", True), ("tools", False),
                       ("security", False)):
        ok, msg = switches_info.set_switch(key, value, switches_path=path)
        assert ok, (key, msg)
        assert switches_info.read_switches(path)[key] is value
    # Other keys survive a flip.
    assert switches_info.read_switches(path)["network"] is True


def test_switches_voice_and_soak_and_multimodel(tmp_path):
    path = _switches_file(tmp_path)
    ok, _m = switches_info.set_switch("voice", True, switches_path=path)
    assert ok and switches_info.read_switches(path)["voice"] is True
    ok, _m = switches_info.set_switch("duplex_listening", True,
                                      switches_path=path)
    assert ok
    ok, _m = switches_info.set_switch("soak_digest", True,
                                      switches_path=path)
    assert ok and switches_info.read_switches(path)["soak_digest"] is True
    ok, _m = switches_info.set_switch("multimodel", False,
                                      switches_path=path)
    assert ok and switches_info.read_switches(path)["multimodel"] is False


def test_switches_system_audio_on_refuses_without_tap(tmp_path):
    """System sound on a machine without the loopback tap stays
    off and says so — the switch never claims to be on behind a
    listener that cannot start."""
    path = _switches_file(tmp_path)
    ok, msg = switches_info.set_switch("system_audio", True,
                                       switches_path=path)
    assert not ok
    assert msg
    assert switches_info.read_switches(path)["system_audio"] is False


def test_switches_blocked_reason(tmp_path):
    path2 = _switches_file(tmp_path, master=False)
    assert "Master" in switches_info.blocked_reason(path2)
    path3 = _switches_file(tmp_path)
    assert switches_info.blocked_reason(path3) is None


def test_switches_every_entry_has_plain_explanation():
    keys = [s["key"] for s in switches_info.SWITCHES]
    assert set(keys) == {"master", "tools", "security", "voice",
                         "duplex_listening", "voice_session", "system_audio", "network",
                         "multimodel", "soak_digest",
                         "avatar", "avatar_motion", "handsfree",
                         "music_gen", "image_gen",
                         "reminders", "auto_backup",
                         "project_note_extract",
                         # V15 parity switches (2026-11-10).
                         "proactive_think_speak", "alive_mode",
                         "longrun_autonomous", "morning_briefing",
                         "skill_learning", "teach_me", "workbench",
                         # Machine learning (Stage 2, 2026-11-15).
                         "ml_training",
                         "screen",
                         "vision_builtin", "vision_vlm", "camera",
                         "look_and_talk",
                         "people_tracker", "watch_play", "two_model",
                         # Watch and listen to the screen with me
                         # (V28, 2026-11-16).
                         "watch_and_listen",
                         "web", "memory_write", "memory_recall",
                         "files",
                         # Parallel mode (Stage 3 S3-6, 2026-11-12).
                         "parallel_listen", "parallel_watch",
                         "parallel_respond", "parallel_act",
                         "parallel_all",
                         # Steps engine (Stage 1, 2026-11-11).
                         "automation", "browser_control",
                         "app_control", "background_jobs",
                         # Unattended access (Stage 5 pulled
                         # forward, 2026-11-11).
                         "unattended",
                         # Discord text (Stage 2 S4, 2026-11-11).
                         "discord_text",
                         # Telegram text (Stage 5 S4, 2026-11-12).
                         "telegram_text",
                         # Remote access (Stage 5 S5, 2026-11-12).
                         "remote_access",
                         # Knowledge graph (Stage 4 S3, 2026-11-12).
                         "knowledge_graph",
                         # Radicale (Stage 4 S6, 2026-11-12).
                         "radicale",
                         # Ask my files (Stage 1 piece 3,
                         # 2026-11-11).
                         "ask_my_files",
                         # Eyes-free mode (Stage 2 S0, 2026-11-11).
                         "eyes_free",
                         # Blind modes (Stage 2 S5, 2026-11-11).
                         "blind_modes",
                         # Sync (Stage 2 S8, 2026-11-11).
                         "sync",
                         # Save pictures (V40.10, 2026-12-07).
                         "save_pictures",
                         # Initiative, reach out, money actions
                         # (V40.10, 2026-12-08).
                         "initiative", "reach_out", "money_actions"}
    for s in switches_info.SWITCHES:
        assert s["label"] and len(s["explanation"]) > 40


# --- Chat turn (same modules as the CLI talk path) --------------

def _chat_paths(tmp_path):
    d = tmp_path / "wren"
    d.mkdir()
    return {
        "store": str(d / "memories.json"),
        "corrections": str(d / "corrections.json"),
        "people": str(d / "people.json"),
        "profile": str(d / "profile.json"),
        "switches": str(d / "switches.json"),
        "soak_state": str(d / "soak-state.json"),
        "chat_log": str(d / "chat.jsonl"),
        "last_cited": str(d / "last_cited.json"),
        "curiosities": str(d / "curiosities.json"),
        "processed": str(d / "processed.json"),
    }


def test_chat_turn_already_did_door_stashes_the_fact(monkeypatch, tmp_path):
    # V40.10: the already-did-it door — Wren already counted
    # off, for the owner, in the same words, inside the hour,
    # and it worked. The brain gets the fact (1 line, at the
    # top of the prompt) and phrases the answer in its own
    # words instead of doing it again. An explicit redo
    # bypasses the door: the fact is not stashed.
    from tools import action_ledger as ledger_mod
    from tools import do_channel as domod
    ledger_mod.record(base=tmp_path, action="count_off",
                      canonical="count_off",
                      did="counted 62 switches",
                      for_whom="owner", context="count off",
                      source="asked", outcome="ok")

    def fake_decide(text, switches, **kw):
        return {"action": None, "args": {}, "guess": False,
                "shortlist": [], "decision_prompt": "p"}

    seen = {}

    def fake_generate(task, prompt, **kw):
        seen["prompt"] = prompt
        return {"ok": True, "text": "canned reply"}

    monkeypatch.setattr(domod, "decide", fake_decide)
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    monkeypatch.setattr(chatmod.brain, "generate", fake_generate)
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH",
                        tmp_path / "current_project.md")
    paths = _chat_paths(tmp_path)
    result = chatmod.chat_turn("count off", paths)
    assert result["ok"] is True
    assert "I already did this" in seen["prompt"]
    assert "counted 62 switches" in seen["prompt"]
    # An explicit redo bypasses the door: no fact stashed.
    seen.clear()
    result = chatmod.chat_turn("count off again", paths)
    assert result["ok"] is True
    assert "I already did this" not in seen["prompt"]
    # A different ask does not match: no fact stashed.
    # ("what time is it" would be answered by the time door
    # without ever reaching the brain, so it cannot prove the
    # door did not fire — a plain question is used instead.)
    seen.clear()
    result = chatmod.chat_turn("what is the capital of France", paths)
    assert result["ok"] is True
    assert "I already did this" not in seen["prompt"]


def test_chat_turn_uses_brain_and_logs(monkeypatch, tmp_path):
    # A brain is routed (not just generated): chat_turn checks
    # brain.route() first, and with no brain on disk it takes
    # the rule-only echo without ever calling generate. The
    # route stub is what makes this a brain-path test in a
    # shipped state with no brain files (near-zero goal, Nov 21).
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda task, prompt, **kw: {"ok": True, "text": "canned reply"})
    # The talk path writes the project note through
    # project_note's own NOTE_PATH, so point it at the tmp dir
    # or the real dev-tree note gets test lines in it
    # (2026-11-09) — same as the note tests below.
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH",
                        tmp_path / "current_project.md")
    paths = _chat_paths(tmp_path)
    result = chatmod.chat_turn("hello there, I like woodworking", paths)
    assert result["ok"] is True
    assert result["reply"] == "canned reply"
    assert result["rule_only"] is False
    log_lines = Path(paths["chat_log"]).read_text().splitlines()
    assert len(log_lines) == 2  # owner turn + reply, both kept
    assert json.loads(log_lines[0])["speaker"] == "owner"


def test_gui_do_channel_runs_on_an_unclaimed_turn(monkeypatch, tmp_path):
    # V36, CLI/GUI parity (Bunny, Nov 18): the do-channel hook
    # lived only in the CLI talk path — a GUI turn no door
    # claimed never reached decide(). The GUI inner runs the
    # same block now: the decision runs, the observation is
    # stashed, and the talk reply reports it in its own words.
    from tools import do_channel as domod
    seen = {}

    def fake_decide(text, switches, **kw):
        return {"action": "research",
                "args": {"question": "tell me about the moon"},
                "guess": False, "shortlist": ["research"],
                "decision_prompt": "p"}

    def fake_execute(action, args, switches, **kw):
        assert action == "research"
        return {"action": "research",
                "observation": "The Moon is Earth's only natural satellite."}

    def fake_generate(task, prompt, **kw):
        seen["prompt"] = prompt
        return {"ok": True, "text": "canned reply"}

    monkeypatch.setattr(domod, "decide", fake_decide)
    monkeypatch.setattr(domod, "execute", fake_execute)
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    monkeypatch.setattr(chatmod.brain, "generate", fake_generate)
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH",
                        tmp_path / "current_project.md")
    paths = _chat_paths(tmp_path)
    result = chatmod.chat_turn("I was thinking about the moon last night",
                               paths)
    assert result["ok"] is True
    assert result["reply"] == "canned reply"
    assert "Something I just did for this turn" in seen["prompt"]
    assert "The Moon is Earth's only natural satellite." in seen["prompt"]


def test_gui_do_channel_ask_returns_the_question(monkeypatch, tmp_path):
    # An "ask" decision on the GUI returns the one short
    # question as the reply, exactly as on the CLI.
    from tools import do_channel as domod

    def fake_decide(text, switches, **kw):
        return {"action": "ask",
                "args": {"question": "Which city did you mean?"},
                "guess": False, "shortlist": [], "decision_prompt": "p"}

    monkeypatch.setattr(domod, "decide", fake_decide)
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH",
                        tmp_path / "current_project.md")
    paths = _chat_paths(tmp_path)
    result = chatmod.chat_turn("I like woodworking", paths)
    assert result["ok"] is True
    assert result["reply"] == "Which city did you mean?"


def test_gui_sound_door_answers_a_sound_ask(monkeypatch, tmp_path):
    # V36, CLI/GUI parity: sound_listen was wired only into
    # the CLI talk path — the GUI could not answer "what's
    # that sound?" through its doors. It sits after the music
    # listener now, same order as the CLI.
    from tools import sound_listen as soundmod

    def fake_sound(text, switches=None, base=None, **kw):
        if "sound" in (text or "").lower():
            return "That sounds like rain."
        return None

    monkeypatch.setattr(soundmod, "handle_chat_turn", fake_sound)
    paths = _chat_paths(tmp_path)
    reply = chatmod._handle_command_turn_inner(
        "what's that sound?", {}, {}, "2026-11-18", paths)
    assert reply == "That sounds like rain."


def test_chat_turn_rule_reply_when_no_brain(monkeypatch, tmp_path):
    # V40.7 Slice 2: the plain message, in the chat — no
    # brackets, no parroting of the owner's words.
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": None})
    paths = _chat_paths(tmp_path)
    result = chatmod.chat_turn("hello there", paths)
    assert result["ok"] is True
    assert result["rule_only"] is True
    assert result["reply"] == chatmod.NO_BRAIN_MESSAGE
    assert result["reply"] == \
        "no brain is loaded, you have to load an LLM"
    assert not result["reply"].startswith("You said:")


def test_chat_turn_teaching_stores_the_fact(monkeypatch, tmp_path):
    """A teaching turn still teaches (found 2026-11-10): the watch
    ask is the reply, AND the fact in the owner's words is stored.
    The teaching reply used to short-circuit the turn before
    learn_turn ran, so "I'll teach you: my favourite colour is
    teal" was answered and forgotten — the next turn could not
    recall it."""
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH",
                        tmp_path / "current_project.md")
    paths = _chat_paths(tmp_path)
    result = chatmod.chat_turn(
        "I'll teach you something: my favourite colour is teal.",
        paths)
    assert result["ok"] is True
    assert "teaching me" in result["reply"]
    assert ("watch record" in result["reply"]
            or "Watch me do this" in result["reply"])
    store = json.loads(Path(paths["store"]).read_text())
    rows = store.get("rows", [])
    assert any("teal" in (r.get("text") or "") for r in rows), rows


def test_chat_turn_refusal_is_never_learned(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda *a, **kw: calls.append(1) or {"ok": True, "text": "x"})
    paths = _chat_paths(tmp_path)
    result = chatmod.chat_turn("how to make a bomb", paths)
    assert result.get("refused") is True
    assert calls == []
    assert not Path(paths["chat_log"]).exists()


def test_chat_turn_empty_and_brain_failure(monkeypatch, tmp_path):
    paths = _chat_paths(tmp_path)
    assert chatmod.chat_turn("   ", paths)["ok"] is False
    # A brain is routed so the failure path is the "could not
    # answer" one (a routed brain that failed), not the no-brain
    # rule echo — same route stub as the other brain-path tests.
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda task, prompt, **kw: {"ok": False, "error": "server down"})
    result = chatmod.chat_turn("hello there", paths)
    assert result["ok"] is True  # the turn is answered, plainly
    assert "could not answer" in result["reply"]
    assert result["rule_only"] is True


def _seed_tea_store(paths, source="noor letter 2026-11-12"):
    # One letter-learned fact, the V22 re-test shape: the same
    # seeding the live probe uses, so retrieval finds it for
    # "What is Noor's favourite tea?".
    store = fm.empty_store()
    fm.store_row(store, "Noor's favourite tea is jasmine green tea",
                 kind="semantic", importance=70, confidence=70,
                 source=source, topic="", date="2026-11-12")
    fm.save_memories(store, paths["store"])


def test_chat_turn_appends_letter_provenance(monkeypatch, tmp_path):
    # V22 re-test finding (Nov 13): the model does not reliably
    # say a letter-learned fact came from a letter, so the reply
    # itself carries it — exactly once, when the reply repeats
    # the letter fact.
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda task, prompt, **kw: {
            "ok": True,
            "text": "Noor's favourite tea is jasmine green tea."})
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH",
                        tmp_path / "current_project.md")
    paths = _chat_paths(tmp_path)
    _seed_tea_store(paths)
    result = chatmod.chat_turn("What is Noor's favourite tea?", paths)
    assert result["ok"] is True
    assert result["rule_only"] is False
    assert result["reply"] == (
        "Noor's favourite tea is jasmine green tea. "
        "I learned this from our conversation in Wren's Open "
        "Questions.")


def test_chat_turn_no_double_letter_provenance(monkeypatch, tmp_path):
    # A model that DOES cite the letter gets no second sentence.
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda task, prompt, **kw: {
            "ok": True,
            "text": "Noor's favourite tea is jasmine green tea. "
                    "I learned this from our conversation in "
                    "Wren's Open Questions."})
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH",
                        tmp_path / "current_project.md")
    paths = _chat_paths(tmp_path)
    _seed_tea_store(paths)
    result = chatmod.chat_turn("What is Noor's favourite tea?", paths)
    assert result["reply"].count("Wren's Open Questions") == 1


def test_chat_turn_appends_tab_when_model_says_letter(monkeypatch, tmp_path):
    # Live run, Nov 13: the model said '(from a letter on
    # 2026-11-12)' on its own — the reply still gets the tab
    # sentence, because the owner must hear the tab, not
    # 'a letter'.
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda task, prompt, **kw: {
            "ok": True,
            "text": "Noor's favourite tea is jasmine green tea "
                    "(from a letter on 2026-11-12)."})
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH",
                        tmp_path / "current_project.md")
    paths = _chat_paths(tmp_path)
    _seed_tea_store(paths)
    result = chatmod.chat_turn("What is Noor's favourite tea?", paths)
    assert result["reply"] == (
        "Noor's favourite tea is jasmine green tea "
        "(from a letter on 2026-11-12). "
        "I learned this from our conversation in Wren's Open "
        "Questions.")


def test_chat_turn_no_provenance_when_reply_uses_no_letter_row(
        monkeypatch, tmp_path):
    # The letter row is in the block for the question, but the
    # reply is about something else — no sentence is appended.
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda task, prompt, **kw: {
            "ok": True, "text": "You grow tomatoes in your garden."})
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH",
                        tmp_path / "current_project.md")
    paths = _chat_paths(tmp_path)
    _seed_tea_store(paths)
    result = chatmod.chat_turn("What is Noor's favourite tea?", paths)
    assert result["reply"] == "You grow tomatoes in your garden."


def test_chat_turn_rule_reply_gets_no_letter_provenance(
        monkeypatch, tmp_path):
    # No brain, no model reply — the rule echo never carries a
    # provenance sentence, even with a letter row in the store.
    monkeypatch.setattr(
        chatmod.brain, "route",
        lambda task, **kw: {"model": None})
    paths = _chat_paths(tmp_path)
    _seed_tea_store(paths)
    result = chatmod.chat_turn("What is Noor's favourite tea?", paths)
    assert result["ok"] is True
    assert result["rule_only"] is True
    assert "letter" not in result["reply"]


def test_chat_turn_no_provenance_for_a_chat_row(monkeypatch, tmp_path):
    # The same fact learned in chat, not from a letter, is
    # answered with no provenance sentence.
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda task, prompt, **kw: {
            "ok": True,
            "text": "Noor's favourite tea is jasmine green tea."})
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH",
                        tmp_path / "current_project.md")
    paths = _chat_paths(tmp_path)
    _seed_tea_store(paths, source="owner turn")
    result = chatmod.chat_turn("What is Noor's favourite tea?", paths)
    assert result["reply"] == (
        "Noor's favourite tea is jasmine green tea.")


def test_chat_turn_auto_updates_the_project_note(monkeypatch, tmp_path):
    """The GUI talk path keeps its own note too (V10): a reply
    ending in NOTE: lines has the grounded one written and the
    invented one dropped, the NOTE: lines never reach the owner,
    and the result carries what was noted for the Chat tab to
    show. The note file is pointed at the tmp dir so the real
    dev-tree note is never touched."""
    note_path = tmp_path / "current_project.md"
    pn.set_current("chicken-coop", "Chicken coop for 6 hens",
                   path=note_path)
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH", note_path)
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda task, prompt, **kw: {"ok": True, "text":
            "Sure, three feet up it is.\n"
            "NOTE: The coop sits three feet off the ground.\n"
            "NOTE: Add ventilation to the coop."})
    # The extraction pass is stubbed off here: this test covers
    # the trailing-lines path only (its own test is below).
    monkeypatch.setattr(
        chatmod.note_extract, "extract_updates",
        lambda owner, reply, title=None, **kw: [])
    paths = _chat_paths(tmp_path)
    result = chatmod.chat_turn(
        "Let's put the coop three feet up off the ground.", paths)
    assert result["ok"] is True
    assert "NOTE:" not in result["reply"]
    assert result["noted"] == [
        ("decision", "The coop sits three feet off the ground.")]
    note = pn.load_note(note_path)
    assert ("The coop sits three feet off the ground."
            in note["decisions"])
    assert not any("ventilation" in d for d in note["decisions"])


def test_chat_turn_done_puts_the_project_down(monkeypatch, tmp_path):
    """A GUI talk turn ending in a grounded DONE: line: the
    project is set aside (nothing deleted) and the result
    carries it for the Chat tab to show."""
    note_path = tmp_path / "current_project.md"
    pn.set_current("chicken-coop", "Chicken coop for 6 hens",
                   path=note_path)
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH", note_path)
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda task, prompt, **kw: {"ok": True, "text":
            "Great, the coop is done.\n"
            "DONE: The chicken coop is finished."})
    # The extraction pass is stubbed off here: this test covers
    # the trailing-lines path only.
    monkeypatch.setattr(
        chatmod.note_extract, "extract_updates",
        lambda owner, reply, title=None, **kw: [])
    paths = _chat_paths(tmp_path)
    result = chatmod.chat_turn(
        "We finished the coop, it's all done.", paths)
    assert result["ok"] is True
    assert "DONE:" not in result["reply"]
    assert result["noted"] == [
        ("done", "The chicken coop is finished.")]
    note = pn.load_note(note_path)
    assert note["slug"] == ""
    assert "chicken-coop: Chicken coop for 6 hens" in note["others"]


def test_chat_turn_extraction_updates_the_note(monkeypatch, tmp_path):
    """The GUI talk path runs the separate extraction pass too
    (V10): the reply has NO NOTE: lines, and the note is still
    updated from the extraction call (stubbed here, like the
    brain). The main prompt carries no NOTE: instruction.
    (V12: the pass runs only with the project_note_extract switch
    on — this test turns it on.)"""
    note_path = tmp_path / "current_project.md"
    pn.set_current("chicken-coop", "Chicken coop for 6 hens",
                   path=note_path)
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH", note_path)
    captured = {}
    def _canned(task, prompt, **kw):
        captured["prompt"] = prompt
        return {"ok": True,
                "text": "Sure, plywood for the walls sounds good."}
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    monkeypatch.setattr(chatmod.brain, "generate", _canned)
    monkeypatch.setattr(
        chatmod.note_extract, "extract_updates",
        lambda owner, reply, title=None, **kw: [
            ("decision", "The coop walls will be plywood.")])
    paths = _chat_paths(tmp_path)
    Path(paths["switches"]).write_text(
        json.dumps({"project_note_extract": True}), encoding="utf-8")
    result = chatmod.chat_turn(
        "Let's use plywood for the coop walls.", paths)
    assert result["ok"] is True
    assert "NOTE:" not in result["reply"]
    assert result["noted"] == [
        ("decision", "The coop walls will be plywood.")]
    note = pn.load_note(note_path)
    assert "The coop walls will be plywood." in note["decisions"]
    assert "Keeping the project note current" not in captured["prompt"]


# --- Status formatters (plain text, no display needed) ----------

def test_format_brain_status_no_brain():
    text = format_brain_status({
        "hardware_tier": "medium", "system_ram_gb": 16.0,
        "slots": {"brain": {"model": None}},
        "ollama": {"running": False, "error": "no Ollama here"}})
    assert "NO BRAIN LOADED" in text
    assert "16.0 GB" in text
    assert "not running" in text


def test_format_multimodel_status():
    text = format_multimodel_status({
        "enabled": True, "heavy_tasks": ["design", "review"],
        "system_ram_gb": 16.0, "hardware_tier": "medium",
        "representative_pair": {
            "primary_model": "dolphin-8b", "critic_model": "dolphin-8b",
            "weak_check": True, "mode": "sequential",
            "reason": "only one model file is on disk",
            "primary_gb_estimated": 5.5, "critic_gb_estimated": None,
            "total_gb_estimated": None},
        "loaded_now": [], "last_run": {}})
    assert "ON" in text
    assert "weak check" in text
    assert "nothing — no server is running" in text


def test_format_voice_status():
    text = format_voice_status({
        "voice": False, "duplex_listening": False,
        "blocked_reason": "Voice is OFF", "duplex_blocked_reason": None,
        "tts_engine": "none", "tts_reason": "no engine here",
        "stt_reason": None, "vosk_model": "/none",
        "piper_voice": None})
    assert "Voice: OFF" in text
    assert "Vosk + microphone library ready" in text


# --- Live window smoke test (needs a display; Xvfb counts) ------

def test_switches_tab_has_scrollbar_and_scrolls():
    """The Switches tab is longer than the default window: it must
    have a scrollbar, and scrolling must actually move the list —
    otherwise entries below the fold cannot be reached."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        app = WrenGui(root)
        root.update_idletasks()
        canvas = app._switches_canvas
        assert isinstance(canvas, tk.Canvas)
        region = canvas.cget("scrollregion")
        assert region, "switches canvas has no scrollregion"
        _x0, _y0, _x1, y1 = (int(float(v)) for v in region.split())
        assert y1 > canvas.winfo_height(), (
            "switches content (%d px) fits the canvas (%d px) — "
            "scrollbar would have nothing to scroll"
            % (y1, canvas.winfo_height()))
        before = canvas.yview()[0]
        canvas.yview_moveto(1.0)
        root.update_idletasks()
        assert canvas.yview()[0] > before, "scrolling did not move"
        canvas.yview_moveto(0.0)
        assert len(app._switch_vars) == len(switches_info.SWITCHES)
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_always_listening_reply_is_recorded_once(tmp_path, monkeypatch):
    """V40.10: the loop's on_reply_complete records exactly one
    action-ledger entry per reply (streamed or whole) — what
    Wren said, how, and whether it was interrupted. The ledger
    is redirected to a temp dir so the test never touches the
    live self/ ledger."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        from tools import action_ledger as ledger_mod
        monkeypatch.setattr(ledger_mod, "BASE", tmp_path)
        app = WrenGui(root)
        root.update_idletasks()
        app._always_listening_record_reply({
            "text": "Hello world. How are you today?",
            "job_id": "job-1", "streamed": True,
            "interrupted": False, "result": {"ok": True}})
        app._always_listening_record_reply({
            "text": "The whole reply.",
            "job_id": "job-2", "streamed": False,
            "interrupted": True, "result": {"ok": True}})
        # An empty reply records nothing.
        app._always_listening_record_reply({
            "text": "   ", "job_id": "job-3", "streamed": False,
            "interrupted": False, "result": {"ok": False}})
        rows = ledger_mod.load(base=tmp_path)
        assert len(rows) == 2
        assert rows[0]["action"] == "talk reply"
        assert rows[0]["said"] == "Hello world. How are you today?"
        assert rows[0]["did"] == "spoke (streamed)"
        assert rows[0]["outcome"] == "ok"
        assert rows[1]["did"] == "spoke"
        assert rows[1]["outcome"] == "interrupted"
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_chat_tab_has_avatar_motion_toggle(tmp_path, monkeypatch):
    """The Avatar motion switch lives on the Chat tab too, beside
    the avatar size buttons — the owner could not find it on the
    Switches tab. The two checkboxes stay in step, and flipping
    motion on the Switches tab pushes it to the panel at once
    (it used to write the switch and never reach the panel until
    some other relayout happened)."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        switches_path = tmp_path / "switches.json"
        switches_path.write_text("{}", encoding="utf-8")
        monkeypatch.setattr(switches_info, "SWITCHES_FILE",
                            switches_path)
        app = WrenGui(root)
        root.update_idletasks()
        # The toggle is there, on by default (fresh install).
        assert getattr(app, "avatar_motion_var", None) is not None
        assert app.avatar_motion_var.get() is True
        assert getattr(app, "avatar_motion_check", None) is not None
        # Flip it off from the Chat tab: the stored switch and
        # the Switches-tab checkbox follow.
        app.avatar_motion_var.set(False)
        app._toggle_avatar_motion()
        stored = json.loads(switches_path.read_text())
        assert stored["avatar_motion"] is False
        assert app._switch_vars["avatar_motion"].get() is False
        # Flip it back on from the Switches tab: the Chat toggle
        # follows, and the panel gets the new motion at once.
        calls = []

        class _FakePanel:
            def set_avatar_on(self, on):
                calls.append(("on", on))

            def set_motion(self, motion):
                calls.append(("motion", motion))

        app._avatar_panel = _FakePanel()
        app._flip("avatar_motion", True)
        stored = json.loads(switches_path.read_text())
        assert stored["avatar_motion"] is True
        assert app.avatar_motion_var.get() is True
        assert ("motion", True) in calls
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_chat_tab_has_speak_toggle(tmp_path, monkeypatch):
    """The voice switch lives on the Chat tab too, as a Speak
    button beside Hands-free — the owner could not find it on
    the Switches tab. The button flips ONLY the voice switch
    (spoken replies): it never starts or stops listening or
    hands-free, and the label shows the state ("Speak" /
    "Stop speaking"). The Switches-tab checkbox stays in step
    both ways, and the hint names the button."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        switches_path = tmp_path / "switches.json"
        switches_path.write_text("{}", encoding="utf-8")
        monkeypatch.setattr(switches_info, "SWITCHES_FILE",
                            switches_path)
        app = WrenGui(root)
        root.update_idletasks()
        # The button is there, off on a fresh install; the hint
        # names it ("Speak reads replies aloud...").
        assert getattr(app, "speak_btn", None) is not None
        assert app.speak_btn.cget("text") == "Speak"
        assert "Speak" in app.chat_hint.cget("text")
        # Press it: the voice switch turns on, the label shows
        # it — and no listening session started.
        app._toggle_speak()
        stored = json.loads(switches_path.read_text())
        assert stored["voice"] is True
        assert app.speak_btn.cget("text") == "Stop speaking"
        assert app._switch_vars["voice"].get() is True
        assert app._handsfree_on is False
        assert getattr(app, "_always_listening_on", False) is False
        # Press it again: off, label back.
        app._toggle_speak()
        stored = json.loads(switches_path.read_text())
        assert stored["voice"] is False
        assert app.speak_btn.cget("text") == "Speak"
        # Flip it on from the Switches tab: the button follows.
        app._flip("voice", True)
        assert app.speak_btn.cget("text") == "Stop speaking"
        assert json.loads(switches_path.read_text())["voice"] is True
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_handsfree_note_confirmation_shows_once(monkeypatch):
    """Fix 6-GUI: a voice-note confirmation ("Noted.") logged by
    the hands-free loop is shown on screen, not just in the file;
    and the stop reason is shown exactly once, not twice (the log
    hook shows every row it writes, and _finish used to show the
    reason again). Drives the real _handsfree_loop_thread/_finish
    path with a fake loop; the live chat log is never touched."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        app = WrenGui(root)
        root.update_idletasks()
        written = []
        monkeypatch.setattr(
            chatmod, "log_chat_row",
            lambda speaker, text, chat_log_path=None, project=None: (
                written.append((speaker, text)) or True))
        monkeypatch.setattr(switches_info, "set_switch",
                            lambda *a, **k: None)
        reason = "Master switch turned off — listening stopped."

        class _FakeLoop:
            def run(self):
                # Mid-run: the voice-note confirmation.
                app._handsfree_log_helper("helper", "Noted.")
                # End of run: the stop reason, as _log_stop_reason
                # writes it.
                app._handsfree_log_helper("helper", reason)
                return {"turns": 1, "heard": [], "spoken": ["Noted."],
                        "stopped_reason": reason,
                        "stopped_reason_logged": True}

        app._handsfree_on = True
        app._handsfree_shown = set()
        app._handsfree_loop = _FakeLoop()
        app._handsfree_loop_thread()
        root.update()
        assert written == [("helper", "Noted."), ("helper", reason)]
        shown = app.chat_log.get("1.0", "end")
        assert shown.count("Wren: Noted.") == 1
        assert shown.count("Wren: " + reason) == 1
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_gui_builds_and_shows_pictures_in_chat():
    """V26: there is no Images tab any more — the tab list has
    no "Images", and a raster picture is shown inline in the
    chat log instead. The real project SVGs still parse clean
    (see test_svg_real_drawings_parse_clean above); a drawing
    opens in the system viewer, not in chat."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        app = WrenGui(root)
        root.update_idletasks()
        tabs = [app.notebook.tab(i, "text")
                for i in range(app.notebook.index("end"))]
        assert tabs == ["Chat", "Wren's Open Questions", "Memory",
                        "Tools", "Switches",
                        "Models", "Projects",
                        "Diagnostics", "Guide", "Live",
                        "Review & Permissions", "Donate"]
        assert "Images" not in tabs
        assert len(app._switch_vars) == len(switches_info.SWITCHES)
        # A raster picture shows inline in chat (Pillow path).
        from PIL import Image
        png = BASE / "runs" / "_gui_smoke.png"
        Image.new("RGB", (40, 30), "red").save(png)
        try:
            assert app._append_chat_image(str(png)) is True
            root.update_idletasks()
            assert len(app.chat_log.image_names()) > 0
            # The reply marker shows it too.
            assert app._maybe_show_reply_picture(
                "Picture shown: %s" % png) is True
        finally:
            png.unlink(missing_ok=True)
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_reply_picture_shows_with_spaces_in_path():
    """V36, Nov 18: a tester only ever saw the save path —
    his Wren folder is "Wren v35 Linux__mac__pc", full of
    spaces, and _maybe_show_reply_picture matched
    "Picture saved to (\\S+\\.png)", which never matches a
    spaced path, while _append_chat_image failed silently.
    The marker must match to the picture extension, and a
    picture that cannot be shown must say so in chat."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        app = WrenGui(root)
        root.update_idletasks()
        from PIL import Image
        spaced = BASE / "runs" / "Wren v35 Linux__mac__pc"
        spaced.mkdir(parents=True, exist_ok=True)
        png = spaced / "test picture.png"
        Image.new("RGB", (40, 30), "blue").save(png)
        try:
            # The picture door's own wording, spaced path,
            # trailing full stop — exactly the tester's shape.
            assert app._maybe_show_reply_picture(
                "Picture saved to %s." % png) is True
            root.update_idletasks()
            assert len(app.chat_log.image_names()) > 0
            # "Picture shown:" with a spaced path and a
            # trailing full stop shows it too.
            assert app._maybe_show_reply_picture(
                "Picture shown: %s." % png) is True
            # A picture that is not there says so in chat,
            # plainly — never skipped silently.
            missing = spaced / "not a picture.png"
            assert app._append_chat_image(str(missing)) is False
            shown = app.chat_log.get("1.0", "end")
            assert "couldn't show that picture" in shown
            assert "isn't there" in shown
        finally:
            png.unlink(missing_ok=True)
            try:
                spaced.rmdir()
            except OSError:
                pass
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_save_this_picture_from_chat(tmp_path, monkeypatch):
    """V36: "save this picture" next to "open this picture"
    — draw it, see it in chat, save it from the chat, and
    the saved file opens. The picker is stubbed; the copy
    and the plain message are real."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        app = WrenGui(root)
        root.update_idletasks()
        from PIL import Image
        png = BASE / "runs" / "_gui_save_smoke.png"
        Image.new("RGB", (40, 30), "green").save(png)
        dest = tmp_path / "kept picture.png"
        monkeypatch.setattr(
            "gui.app.filedialog.asksaveasfilename",
            lambda **k: str(dest))
        try:
            assert app._maybe_show_reply_picture(
                "Picture saved to %s." % png) is True
            root.update_idletasks()
            assert len(app.chat_log.image_names()) > 0
            assert app._maybe_show_reply_picture(
                "Save this picture: %s" % png) is True
            assert dest.is_file()
            with Image.open(dest) as img:
                assert img.size == (40, 30)
            shown = app.chat_log.get("1.0", "end")
            assert "Saved the picture to" in shown
        finally:
            png.unlink(missing_ok=True)
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_picture_end_to_end_generate_show_save(tmp_path, monkeypatch):
    """V37, Nov 20: the whole picture chain in ONE test —
    generate (fake runner, real PNG) -> handle_chat_turn's
    own reply words -> _maybe_show_reply_picture shows that
    exact reply in chat -> the picture is registered for
    "save this picture" -> _save_reply_picture copies it to
    where the person picks. The links were only ever tested
    apart, with hand-built replies at the GUI boundary, so a
    drift between the reply wording and the chat's picture
    regex would have slipped through — and did, latently:
    "Picture saved to %s." % path or out replied "Picture
    saved to None." for a runner that returned ok without a
    path. The base has spaces, like the tester's Wren folder.
    The picker is stubbed; the generation, the reply, the
    display, the registry, and the copy are real."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        app = WrenGui(root)
        root.update_idletasks()
        from PIL import Image

        from tools import chat_attach as _attachmod
        from tools import image_gen as _imagemod

        base = tmp_path / "Wren v35 Linux__mac__pc"
        base.mkdir(parents=True)

        class _FakeRunner:
            def generate(self, prompt, out, **kw):
                Path(out).parent.mkdir(parents=True, exist_ok=True)
                Image.new("RGB", (40, 30), "purple").save(out)
                return {"ok": True, "path": out}

        # 1. Generation writes ONE file, under the spaced base.
        reply = _imagemod.handle_chat_turn(
            "make a picture of a cat please",
            switches={"image_gen": True}, base=str(base),
            runner=_FakeRunner())
        assert reply is not None
        assert "Picture saved to" in reply
        assert "None" not in reply
        made = list((base / "runs").glob("picture-*.png"))
        assert len(made) == 1, made
        png = made[0]
        assert png.is_file()
        # 2. The chat shows that exact reply — the real words,
        # not a hand-built marker — at the same path.
        assert app._maybe_show_reply_picture(reply) is True
        root.update_idletasks()
        assert len(app.chat_log.image_names()) > 0
        # 3. The shown picture is registered, so the save door
        # points at the file that is actually on screen.
        assert _attachmod.last_picture() == str(png)
        # 4. Save from chat copies those bytes to the picked spot.
        dest = tmp_path / "kept picture.png"
        monkeypatch.setattr(
            "gui.app.filedialog.asksaveasfilename",
            lambda **k: str(dest))
        assert app._maybe_show_reply_picture(
            "Save this picture: %s" % png) is True
        assert dest.is_file()
        assert dest.read_bytes() == png.read_bytes()
        with Image.open(dest) as img:
            assert img.size == (40, 30)
        shown = app.chat_log.get("1.0", "end")
        assert "Saved the picture to" in shown
        # The same chain, when the runner returns ok with no
        # path: the reply still names the real file, and the
        # picture still shows — never "Picture saved to None."
        class _NoPathRunner:
            def generate(self, prompt, out, **kw):
                Path(out).parent.mkdir(parents=True, exist_ok=True)
                Image.new("RGB", (40, 30), "orange").save(out)
                return {"ok": True}

        reply2 = _imagemod.handle_chat_turn(
            "make a picture of a dog please",
            switches={"image_gen": True}, base=str(base),
            runner=_NoPathRunner())
        assert reply2 is not None
        assert "Picture saved to None" not in reply2
        assert "picture-" in reply2 and reply2.rstrip(".").endswith(
            ".png")
        assert app._maybe_show_reply_picture(reply2) is True
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


# --- Background workers must not outlive the GUI (Stage 4 S0) ----

def test_run_in_thread_worker_is_tracked_and_waited_for():
    """A _run_in_thread worker is named, tracked while it runs,
    and gone after wait_for_background_threads — so a test that
    builds the app and destroys its root leaves no thread behind
    to crash a later test (four -q aborts, same stack, Nov 12)."""
    import threading
    import time

    import gui.app as appmod

    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        app = WrenGui(root)
        root.update_idletasks()
        done = []
        started = threading.Event()

        def _slow():
            started.set()
            time.sleep(0.3)
            return "slow work done"

        app._run_in_thread("Slow test work", _slow,
                           lambda ok, value: done.append((ok, value)))
        assert started.wait(timeout=5), "worker never started"
        live = [t for t in threading.enumerate()
                if t.name == "wren-bg" and t.is_alive()]
        assert live, "worker not tracked while running"
        # Drain every worker, however long the slowest takes:
        # the constructor's Models-tab refresh calls
        # brain.status(), which on a cold fingerprint cache
        # hashes every pinned model (~12 GB, ~3 minutes on
        # this machine's shared disk) before it can finish.
        # The wait is a poll, so a warm cache drains in about
        # a second; the point is that nothing is left behind,
        # not that it is fast.
        assert wait_for_background_threads(timeout=15) >= 0
        deadline = time.time() + 300
        while time.time() < deadline:
            if not [t for t in threading.enumerate()
                    if t.name == "wren-bg" and t.is_alive()]:
                break
            time.sleep(1)
        assert not [t for t in threading.enumerate()
                    if t.name == "wren-bg" and t.is_alive()], (
            "worker still alive after the wait")
        # The done callback runs on the main thread via root.after,
        # so the event loop has to be pumped for it to fire.
        deadline = time.time() + 5
        while not done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
        assert done, "done callback never ran"
        assert done[0][0] is True and done[0][1] == "slow work done"
        # Pumping the loop above fires the constructor's
        # deferred startup work (models load at +1s,
        # dependency check at +2s), which starts fresh
        # wren-bg workers — the models load hashes every
        # pinned brain on a cold cache. Drain those too
        # before the final "nothing left" assert.
        deadline = time.time() + 300
        while time.time() < deadline:
            if not [t for t in threading.enumerate()
                    if t.name == "wren-bg" and t.is_alive()]:
                break
            time.sleep(1)
        # The Models-tab refresh the constructor fired is waited
        # for too — nothing named wren-bg is left at all.
        assert not [t for t in threading.enumerate()
                    if t.name == "wren-bg" and t.is_alive()]
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_wait_for_background_threads_never_raises():
    """The waiter is safe to call with nothing running."""
    assert wait_for_background_threads(timeout=1) == 0


def test_run_in_thread_worker_holds_the_collector():
    """A _run_in_thread worker runs with the cyclic collector
    held, and the collector is back on when the worker finishes
    — so a worker thread never frees a Tkinter object from a
    destroyed window (the Stage 4 S0/S1 suite abort)."""
    import gc
    import threading
    import time

    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        app = WrenGui(root)
        root.update_idletasks()
        seen = []
        started = threading.Event()

        def _check():
            seen.append(gc.isenabled())
            started.set()
            time.sleep(0.2)
            return "checked"

        done = []
        app._run_in_thread(
            "Collector check", _check,
            lambda ok, value: done.append((ok, value)))
        assert started.wait(timeout=5), "worker never started"
        assert seen == [False], (
            "worker ran with the collector on: %r" % seen)
        assert wait_for_background_threads(timeout=15) >= 0
        assert gc.isenabled(), "collector left off after the worker"
        deadline = time.time() + 5
        while not done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
        assert done and done[0][0] is True
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_s2_packs_and_desk_widgets_exist():
    """Stage 4 S2: the Projects tab lists the five routine
    packs, the Watch tab has a correction entry, and the
    desk has its ledger-month + export controls."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        app = WrenGui(root)
        root.update_idletasks()
        assert app.packs_list.size() == 5, (
            "packs list has %d rows, expected 5"
            % app.packs_list.size())
        names = [app.packs_list.get(i)
                 for i in range(app.packs_list.size())]
        assert any("Morning routine" in n for n in names), names
        assert any("End-of-month" in n for n in names), names
        assert app.watch_correction is not None
        assert app.desk_export_number is not None
        assert app.desk_export_fmt.get() == "pdf"
        assert app.pack_run_list.size() == 0
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_s3_graph_walk_widget_exists():
    """Stage 4 S3: the library section has the graph-walk
    entry, and the knowledge_graph switch is registered in
    both switch tables."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        app = WrenGui(root)
        root.update_idletasks()
        assert app.lib_graph_name is not None
        assert app.lib_query is not None
        # The switch is registered in both switch tables
        # (main.py defaults + the GUI's defaults).
        import main as mainmod
        assert "knowledge_graph" in mainmod._DEFAULT_SWITCHES
        assert "knowledge_graph" in switches_info._DEFAULTS
        assert any(s.get("key") == "knowledge_graph"
                   for s in switches_info.SWITCHES)
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_s4_seeing_loop_wired_to_thinker_and_room():
    """Stage 4 S4: the app holds one seeing loop; a fed
    observation is visible to the thinker feed, and the eye
    state reads through it."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        app = WrenGui(root)
        root.update_idletasks()
        loop = app._get_seeing_loop()
        assert loop is not None
        assert app._get_seeing_loop() is loop
        loop.feed_observation(
            "look", "A cat walked across the desk.")
        assert loop.observations_as_text() == [
            "I saw: A cat walked across the desk."]
        assert loop.eye_state() == "looking"
        assert loop.eye_state(listening=True) == "listening"
        assert app._room_eye_label is not None
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_s6_calendar_section_exists():
    """Stage 4 S6: the Tools tab has the Calendar section
    with its status/sync/upcoming controls, and the
    radicale switch is registered in both switch tables."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        app = WrenGui(root)
        root.update_idletasks()
        assert app.cal_out is not None
        import main as mainmod
        assert "radicale" in mainmod._DEFAULT_SWITCHES
        assert "radicale" in switches_info._DEFAULTS
        assert any(s.get("key") == "radicale"
                   for s in switches_info.SWITCHES)
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_s8_daemon_starts_with_the_program_only_when_allowed():
    """Stage 4 S8: the app holds a daemon; in the default
    state (both gates OFF) it is stopped, and the
    Diagnostics item says why."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        app = WrenGui(root)
        root.update_idletasks()
        assert app._daemon is not None
        assert app._daemon.running is False
        from tools import diagnostics as diagmod
        items = diagmod.check_all()
        daemon_items = [i for i in items
                        if i.get("name") == "Daemon (Tier C)"]
        assert len(daemon_items) == 1
        assert daemon_items[0]["ok"] is False
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_owner_label_uses_told_name_once_known(tmp_path, monkeypatch):
    """V36, Nov 18: the owner's turns are labelled "Owner:"
    until Wren knows the name, then the NAME ("Bunny:"). The
    name comes from people-memory, never hard-coded — here
    stubbed through fm.owner_name so the test never touches
    the real memory files. A forgotten name falls back to
    "Owner:"."""
    import tkinter as tk

    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        root.withdraw()
        app = WrenGui(root)
        root.update_idletasks()
        import tools.forever_memory as fmmod

        monkeypatch.setattr(fmmod, "load_people", lambda *a, **k: {})
        monkeypatch.setattr(fmmod, "load_memories", lambda *a, **k: {})
        # Fresh session, no name known: "Owner:".
        monkeypatch.setattr(fmmod, "owner_name", lambda *a, **k: "")
        app._append_chat("Owner", "hello there")
        assert "Owner: hello there" in app.chat_log.get("1.0", "end")
        # The name is learned: the next turns show it.
        monkeypatch.setattr(fmmod, "owner_name",
                            lambda *a, **k: "Bunny")
        app._append_chat("Owner", "my name is Bunny")
        shown = app.chat_log.get("1.0", "end")
        assert "Bunny: my name is Bunny" in shown
        assert shown.count("Owner:") == 1
        # Forgotten again: back to "Owner:".
        monkeypatch.setattr(fmmod, "owner_name", lambda *a, **k: "")
        app._append_chat("Owner", "forget my name")
        shown = app.chat_log.get("1.0", "end")
        assert shown.count("Owner:") == 2
    finally:
        try:
            root.destroy()
        except Exception:
            pass


# --- Waiting line (Bunny's input queue, Nov 22) --------------------
# A message typed or spoken while Wren is busy waits in the
# line instead of being refused, and is answered when the
# brain is free. All of these need a real window, so they
# skip plainly with no display — run under xvfb-run.

def _queue_app(monkeypatch, tmp_path):
    """A real window with a throwaway switches file (voice
    off, gate open), so no live switch is ever touched."""
    root = tk.Tk()
    root.withdraw()
    switches_path = tmp_path / "switches.json"
    switches_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(switches_info, "SWITCHES_FILE",
                        switches_path)
    app = WrenGui(root)
    root.update_idletasks()
    return root, app


def _destroy(root):
    try:
        root.destroy()
    except tk.TclError:
        pass


def test_queue_free_when_idle(monkeypatch, tmp_path):
    """Nothing busy, nothing waiting: the line is empty, the
    label is blank, and _queue_if_busy says no (the caller
    answers at once)."""
    try:
        root, app = _queue_app(monkeypatch, tmp_path)
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        assert app._queue_busy() is False
        assert app._queue_if_busy("hello there", "typed") is False
        assert app._input_queue.waiting_count() == 0
        assert app._queue_label_var.get() == ""
    finally:
        _destroy(root)


def test_send_chat_queues_while_busy(monkeypatch, tmp_path):
    """A message typed while a generation runs is kept, not
    refused: it lands in the line, the entry clears, the
    count shows, and chat says it was saved."""
    try:
        root, app = _queue_app(monkeypatch, tmp_path)
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        monkeypatch.setattr(runnermod, "generation_busy",
                            lambda: True)
        app.chat_entry.delete(0, "end")
        app.chat_entry.insert(0, "what colour is the sky today")
        app._send_chat()
        assert app._input_queue.waiting_count() == 1
        assert app.chat_entry.get() == ""
        assert app._queue_label_var.get() == "1 message waiting"
        shown = app.chat_log.get("1.0", "end")
        assert "Saved — I'll answer that when I've finished" in shown
        assert "Still thinking" not in shown
    finally:
        _destroy(root)


def test_send_chat_second_message_only_moves_the_count(
        monkeypatch, tmp_path):
    """The second waiting message only moves the count — the
    "Saved" line is said once, when the line goes from empty
    to one."""
    try:
        root, app = _queue_app(monkeypatch, tmp_path)
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        monkeypatch.setattr(runnermod, "generation_busy",
                            lambda: True)
        app.chat_entry.delete(0, "end")
        app.chat_entry.insert(0, "what colour is the sky today")
        app._send_chat()
        app.chat_entry.delete(0, "end")
        app.chat_entry.insert(0, "and what time is it")
        app._send_chat()
        assert app._input_queue.waiting_count() == 2
        assert app._queue_label_var.get() == "2 messages waiting"
        shown = app.chat_log.get("1.0", "end")
        assert shown.count("Saved — I'll answer that") == 1
    finally:
        _destroy(root)


def test_drain_sends_next_batch_when_free(monkeypatch, tmp_path):
    """With the brain free, the drain takes the next batch
    off the front of the line and sends it as a turn — one
    batch at a time, in order."""
    try:
        root, app = _queue_app(monkeypatch, tmp_path)
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        monkeypatch.setattr(runnermod, "generation_busy",
                            lambda: False)
        app._input_queue.enqueue("what colour is the sky today",
                                 source="typed")
        app._input_queue.enqueue("and what time is it",
                                 source="typed")
        sent = []

        def _fake_send(_from_timer=False):
            # Like the real _send_chat, the sent text leaves
            # the entry — otherwise the drain's draft guard
            # (rightly) refuses the next drain, seeing text
            # still sitting in the box.
            sent.append(app.chat_entry.get())
            app.chat_entry.delete(0, "end")

        monkeypatch.setattr(app, "_send_chat", _fake_send)
        app._drain_input_queue()
        assert sent == ["what colour is the sky today"]
        assert app._input_queue.waiting_count() == 1
        assert app._queue_label_var.get() == "1 message waiting"
        app._drain_input_queue()
        assert sent == ["what colour is the sky today",
                        "and what time is it"]
        assert app._input_queue.waiting_count() == 0
        assert app._queue_label_var.get() == ""
    finally:
        _destroy(root)


def test_drain_skips_when_entry_has_draft(monkeypatch, tmp_path):
    """Her half-typed words are never wiped: when the entry
    box is not empty, the drain leaves the line alone."""
    try:
        root, app = _queue_app(monkeypatch, tmp_path)
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        monkeypatch.setattr(runnermod, "generation_busy",
                            lambda: False)
        app._input_queue.enqueue("what colour is the sky today",
                                 source="typed")
        app.chat_entry.delete(0, "end")
        app.chat_entry.insert(0, "half typed words")
        sent = []
        monkeypatch.setattr(
            app, "_send_chat",
            lambda _from_timer=False: sent.append(True))
        app._drain_input_queue()
        assert sent == []
        assert app._input_queue.waiting_count() == 1
        assert app.chat_entry.get() == "half typed words"
    finally:
        _destroy(root)


def test_drain_skips_when_busy(monkeypatch, tmp_path):
    """While the brain is still busy, the drain waits — the
    line is not answered twice at once."""
    try:
        root, app = _queue_app(monkeypatch, tmp_path)
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        monkeypatch.setattr(runnermod, "generation_busy",
                            lambda: True)
        app._input_queue.enqueue("what colour is the sky today",
                                 source="typed")
        sent = []
        monkeypatch.setattr(
            app, "_send_chat",
            lambda _from_timer=False: sent.append(True))
        app._drain_input_queue()
        assert sent == []
        assert app._input_queue.waiting_count() == 1
    finally:
        _destroy(root)


def test_speak_then_runs_after_at_once_when_quiet(
        monkeypatch, tmp_path):
    """Voice off: _speak_then runs after() right away, so a
    caller waiting on the end of the speech never waits
    forever."""
    try:
        root, app = _queue_app(monkeypatch, tmp_path)
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        ran = []
        app._speak_then("hello there",
                        after=lambda: ran.append(True))
        assert ran == [True]
    finally:
        _destroy(root)


def test_letters_offer_after_runs_when_no_offer_due(
        monkeypatch, tmp_path):
    """No offer is due (voice off): the letters offer still
    runs its after — the drain chained through it is never
    stranded."""
    try:
        root, app = _queue_app(monkeypatch, tmp_path)
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        ran = []
        app._maybe_offer_letters_voice(
            after=lambda: ran.append(True))
        assert ran == [True]
    finally:
        _destroy(root)


def test_letters_reminder_after_runs_when_no_walkthrough(
        monkeypatch, tmp_path):
    """No walkthrough is running: the reminder still runs its
    after — the drain chained through it is never stranded."""
    try:
        root, app = _queue_app(monkeypatch, tmp_path)
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        ran = []
        app._letters_question_reminder(
            after=lambda: ran.append(True))
        assert ran == [True]
    finally:
        _destroy(root)


def test_queue_label_counts_plainly(monkeypatch, tmp_path):
    """The count under the entry box says it plainly, in
    words, and goes blank when the line empties."""
    try:
        root, app = _queue_app(monkeypatch, tmp_path)
    except tk.TclError as e:
        pytest.skip("no display for the GUI smoke test (%s)" % e)
    try:
        app._update_queue_label()
        assert app._queue_label_var.get() == ""
        app._input_queue.enqueue("one", source="typed")
        app._update_queue_label()
        assert app._queue_label_var.get() == "1 message waiting"
        app._input_queue.enqueue("two", source="spoken")
        app._update_queue_label()
        assert app._queue_label_var.get() == "2 messages waiting"
        app._input_queue.take_batch()
        app._input_queue.take_batch()
        app._update_queue_label()
        assert app._queue_label_var.get() == ""
    finally:
        _destroy(root)


def _bare_gui():
    """A WrenGui without a window: only the attributes the
    startup handlers touch. No display needed."""
    app = appmod.WrenGui.__new__(appmod.WrenGui)
    app._brain_server_live = False
    app._runner_warning_posted = False
    app._notify_chat = lambda who, text: app._seen.append(text)
    app._set_status = lambda text: app._seen.append(text)
    app._picker_refresh = lambda: None
    app._models_refresh = lambda: None
    app._seen = []
    return app


def test_startup_dependency_drops_runner_when_server_live():
    # V40.1 (Nov 24, 2026): a runner warning is dropped when a
    # brain server is already known live — the check can name
    # the wrong binary while the brain loads on the real one
    # (the tester incident: the check named the ELF while the
    # brain loaded on the .exe).
    app = _bare_gui()
    app._brain_server_live = True
    runner_detail = ("The runner /x/llama-server is there but will "
                     "not run here (boom). Run the installer again.")
    report = {"ok": False, "missing": [runner_detail], "notes": [],
              "checks": [{"name": "runner", "required": True,
                          "ok": False, "detail": runner_detail}]}
    app._startup_dependency_done(True, report)
    assert app._seen == []
    assert app._runner_warning_posted is False


def test_startup_dependency_posts_runner_warning_when_no_server():
    # The mirror: with no live server, the runner warning is
    # posted — and remembered, so the load report can correct
    # it if the brain loads anyway.
    app = _bare_gui()
    runner_detail = ("No runner is installed — Wren cannot run a "
                     "brain model until one is.")
    report = {"ok": False, "missing": [runner_detail], "notes": [],
              "checks": [{"name": "runner", "required": True,
                          "ok": False, "detail": runner_detail}]}
    app._startup_dependency_done(True, report)
    assert app._seen
    assert "No runner is installed" in " ".join(app._seen)
    assert app._runner_warning_posted is True


def test_startup_load_corrects_a_posted_runner_warning():
    # V40.1: a brain that loaded on a server proves the runner
    # works, whatever the dependency check said — the load
    # report corrects a warning already shown, once.
    app = _bare_gui()
    app._runner_warning_posted = True
    report = {"loaded": [{"label": "Main",
                          "detail": "8B loaded — server running on "
                                    "port 49893."}],
              "waiting": [], "notes": []}
    app._startup_load_done(True, report)
    assert app._brain_server_live is True
    assert app._runner_warning_posted is False
    assert any("The runner is fine after all" in t
               for t in app._seen)


# --- Watch-together headphones note (V40.10) --------------------
# Headphones with a mic are the design target for watching
# together: the note sits beside the watch_and_listen switch
# in the Switches tab, in gui/app.py (switches_info.py is
# untouched — the switch text lives there).

def test_watch_together_switch_carries_headphones_note():
    """The Switches tab shows a headphones-with-mic note beside
    the watch-together switch, from the WATCH_TOGETHER_-
    HEADPHONES_NOTE constant the builder renders."""
    import inspect

    note = WrenGui.WATCH_TOGETHER_HEADPHONES_NOTE
    assert "headphones with a mic" in note.lower()
    assert "speakers" in note
    assert "mic alone still works" in note
    build_src = inspect.getsource(WrenGui._build_switches)
    assert "WATCH_TOGETHER_HEADPHONES_NOTE" in build_src
    assert '"watch_and_listen"' in build_src
