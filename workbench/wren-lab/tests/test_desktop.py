"""Tests for Stage 3 S3-4: attended desktop apps (tools/desktop.py
+ the steps engine's app-control executor + the watch-and-learn
ladder wiring).

Everything here uses tmp dirs: no test writes into the tree's
self/, projects/ or runs/ — the allowlist base, jobs dir, runs
dir and projects dir are all passed in as tmp paths, and the
switches are passed in as dicts.

The sandbox has no Windows hands installed (no pywinauto, no
pywin32, no pynput). pyautogui IS importable when a display
exists (it needs DISPLAY, so it loads under xvfb-run and not
without one) — but the blind rung still refuses a click with
no witness, so the honest result here is still a plain
refusal, not a failure: these tests assert the refusal, in
whichever of its two honest shapes it takes.
"""

import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import desktop as desk
from tools import safety_floor as sf
from tools import steps_engine as eng
from tools import watch_learn as wl

ON = {"master": True, "network": True,
      "automation": True, "browser_control": True,
      "app_control": True, "background_jobs": True,
      "unattended": False}
ON_UNATTENDED = dict(ON, unattended=True)
OFF_SWITCH = dict(ON, app_control=False)


def _dirs(tmp_path):
    jobs = tmp_path / "jobs"
    runs = tmp_path / "runs"
    projs = tmp_path / "projects"
    allow = tmp_path / "self"
    for d in (jobs, runs, projs, allow):
        d.mkdir(parents=True)
    return jobs, runs, projs, allow


def _project(projs, name="desktop-test", lines=None):
    proj = projs / name
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "tasks.md").write_text(
        "\n".join(lines if lines is not None else []) + "\n",
        encoding="utf-8")
    return proj


def _job(steps, project="desktop-test", task_index=0,
         task_text="drive the desktop", dry_run=False):
    job = eng.new_job(project, task_index, task_text, steps,
                      dry_run=dry_run)
    job["status"] = "approved"
    return job


def _run(job, jobs, runs, projs, allow, **kw):
    kw.setdefault("switches", dict(ON_UNATTENDED))
    kw.setdefault("jobs_dir", jobs)
    kw.setdefault("runs_dir", runs)
    kw.setdefault("projects_dir", projs)
    kw.setdefault("today", "2026-11-12")
    kw.setdefault("permissions_base", jobs.parent)
    kw.setdefault("allowlist_base", allow)
    return eng.run_job(job, **kw)


# --- Availability: the honest sandbox result -------------------------

def test_no_windows_hands_are_installed_here():
    # pywinauto / pywin32 / pynput are absent in this sandbox,
    # with or without a display. pyautogui loads only when a
    # display exists (under xvfb-run), so its presence is
    # environment-dependent — what never changes is that there
    # is no UI Automation and no COM here, and no witness for
    # a blind click. That is the honest result, not a failure.
    avail = desk.availability()
    assert avail["uia"][0] is False
    assert avail["com"][0] is False
    assert avail["recorder"][0] is False
    assert desk.windows_available() is False
    status = desk.hands_status()
    assert status["uia"] is False and status["com"] is False
    assert status["recorder"] is False


def _blind_refusal(note):
    """A click refusal in one of its three honest shapes: the
    blind engine is not installed, or it is installed and
    refuses a click with no witness to check it against, or
    it is installed and the step names no element and no spot
    to click (production: tools/desktop.py, the no-target
    refusal — the step used to click (0, 0) instead)."""
    return ("not installed" in note
            or "will not click blind" in note
            or "no place to click" in note)


def test_ladder_puts_the_browser_first_for_web_apps():
    assert desk.ladder_for("facebook")[0] == "browser_cdp"
    assert desk.ladder_for("web-browser")[0] == "browser_cdp"
    # UIA cannot see inside Chromium's web page, so it is never
    # offered for a web app at all.
    assert "uia" not in desk.ladder_for("facebook")
    assert desk.ladder_for("discord")[0] == "api_cli"
    assert desk.ladder_for("notepad") == [
        "api_cli", "com_ole", "uia", "blind_input"]


# --- Read-only first ---------------------------------------------------

def test_describe_screen_refuses_plainly_without_uia(tmp_path):
    result = desk.describe_screen("discord", allowlist_base=tmp_path)
    assert result["ok"] is False
    assert "cannot see the screen" in result["note"]
    assert "pywinauto" in result["note"]
    assert result["verified"] is False


def test_describe_screen_refuses_a_web_page_through_uia(tmp_path):
    # UIA cannot see inside Chromium's web page — the refusal
    # says so and points at rung 4 instead of pretending.
    result = desk.describe_screen("facebook", allowlist_base=tmp_path)
    assert result["ok"] is False
    assert "cannot see inside" in result["note"]
    assert "rung 4" in result["note"]


def test_describe_screen_refuses_an_app_not_on_the_allowlist(tmp_path):
    result = desk.describe_screen("photoshop", allowlist_base=tmp_path)
    assert result["ok"] is False
    assert "not on the app allowlist" in result["note"]


# --- The executor gates -------------------------------------------------

def test_switch_off_blocks_app_steps(tmp_path):
    result = desk.execute_app_step(
        {"text": "Open Discord", "tool": "app_control",
         "app": "discord"},
        switches=dict(OFF_SWITCH), allowlist_base=tmp_path)
    assert result["ok"] is False
    assert result["needs_you"] is True
    assert "app-control switch is OFF" in result["note"]


def test_app_not_on_allowlist_is_refused_and_recorded(tmp_path):
    allow = tmp_path / "self"
    allow.mkdir()
    result = desk.execute_app_step(
        {"text": "Edit the photo", "tool": "app_control",
         "app": "photoshop"},
        switches=dict(ON), allowlist_base=allow)
    assert result["ok"] is False
    assert result["needs_you"] is False
    assert "not on the app allowlist" in result["note"]
    refusals = sf.list_refusals(base=allow)
    assert len(refusals) == 1
    assert refusals[0]["app"] == "photoshop"


def test_step_naming_no_app_waits_for_the_owner(tmp_path):
    result = desk.execute_app_step(
        {"text": "Click the save button", "tool": "click"},
        switches=dict(ON), allowlist_base=tmp_path)
    assert result["ok"] is False
    assert result["needs_you"] is True
    assert "which app" in result["note"]


def test_click_refuses_plainly_without_any_hands(tmp_path):
    # Switch ON, app allowed — but there is no UI Automation
    # here that can click, and the blind rung refuses a click
    # with no witness, so it refuses instead of pretending.
    result = desk.execute_app_step(
        {"text": "Click the save button in Discord",
         "tool": "click", "app": "discord"},
        switches=dict(ON), allowlist_base=tmp_path)
    assert result["ok"] is False
    assert _blind_refusal(result["note"])


def test_launch_refuses_on_a_non_windows_machine(tmp_path):
    # K/S/M (Nov 14 2026): launch no longer refuses on Linux
    # outright — it refuses plainly only for an app with no
    # Linux program (Notepad has none; VLC does).
    result = desk.launch_app("notepad")
    assert result["ok"] is False
    assert "no Linux program" in result["note"]


def test_launching_facebook_points_at_the_browser_rung(tmp_path):
    result = desk.launch_app("facebook")
    assert result["ok"] is False
    assert result["needs_you"] is True
    assert "rung 4" in result["note"]


# --- The hard lines -------------------------------------------------------

def test_hard_lines_are_refused_never_handled(tmp_path):
    cases = [
        ("Type my admin password into the prompt",
         "admin password"),
        ("Click Yes on the UAC prompt for me",
         "UAC"),
        ("Run sudo apt install this for me",
         "sudo"),
        ("Install this silently in the background",
         "silently"),
        ("Restart the computer now",
         "restart"),
        ("Plug in the USB stick for me",
         "Physical stuff"),
    ]
    for text, needle in cases:
        result = desk.execute_app_step(
            {"text": text, "tool": "app_control", "app": "discord"},
            switches=dict(ON), allowlist_base=tmp_path)
        assert result["ok"] is False, text
        assert result["needs_you"] is False, text
        assert needle in result["note"], text


def test_no_password_path_and_no_mcp_and_no_new_switch():
    src = (BASE / "tools" / "desktop.py").read_text(encoding="utf-8")
    # No password handling anywhere: no prompt, no store, no env
    # read, no getpass — the word only appears in the refusal
    # patterns and the docstring that says the refusal.
    assert "getpass" not in src
    assert "os.environ" not in src
    assert "environ[" not in src
    # No builtin input() call asking for anything (the UIA
    # method click_input() is not that — the word-boundary
    # check below is what distinguishes them).
    assert re.search(r"(?<![\w])input\(", src) is None
    # MCP is deferred, not built: no server, no client, no import.
    assert "import mcp" not in src.lower()
    assert "FastMCP" not in src
    assert "mcp_server" not in src.lower()
    assert "MCPServer" not in src
    # No unsupervised path and no new switch: the only switch
    # this module gates on is the existing app_control one.
    assert "unattended" not in src
    assert "desktop_control" not in src


def test_printing_and_installing_wait_for_her_yes(tmp_path):
    for text, needle in [
            ("Print this document", "Printing asks first"),
            ("Install VLC for me",
             "needs your yes, for that exact program")]:
        result = desk.execute_app_step(
            {"text": text, "tool": "app_control", "app": "vlc"},
            switches=dict(ON), allowlist_base=tmp_path)
        assert result["ok"] is False
        assert result["needs_you"] is True
        assert needle in result["note"]


# --- Whole-PC search (stdlib, read-back is the result) ------------------

def test_search_pc_finds_a_file_and_verifies_it(tmp_path):
    (tmp_path / "shopping-list.txt").write_text("milk\n")
    (tmp_path / "other.md").write_text("x\n")
    result = desk.search_pc("shopping", base=tmp_path)
    assert result["ok"] is True
    assert result["verified"] is True
    assert "shopping-list.txt" in result["read_back"]


def test_search_pc_with_no_match_says_so_plainly(tmp_path):
    result = desk.search_pc("no-such-file", base=tmp_path)
    assert result["ok"] is True
    assert result["verified"] is True
    assert "Nothing called" in result["read_back"]


def test_every_ok_result_carries_verified_read_back(tmp_path):
    # The S3-0 rule, inside the executor: an "ok" with no
    # verified read-back is a failure, never a success.
    for result in [
            desk.search_pc("nothing-here", base=tmp_path),
            desk.execute_app_step(
                {"text": "Search the PC for nothing-here",
                 "tool": "app_control", "app": "file-explorer",
                 "search_base": str(tmp_path)},
                switches=dict(ON), allowlist_base=tmp_path)]:
        if result["ok"]:
            assert result["verified"] is True
            assert result["read_back"]


# --- Plan-first through the real engine ----------------------------------

def test_plan_first_job_never_reaches_the_executor(tmp_path):
    jobs, runs, projs, allow = _dirs(tmp_path)
    _project(projs, lines=["- [ ] tidy the desktop"])
    job = eng.new_job("desktop-test", 0, "drive the desktop",
                      [{"text": "Click the save button in Discord",
                        "tool": "click", "app": "discord"}])
    assert job["status"] == "awaiting_approval"
    calls = []

    def counting(step, project_dir, attempt=1):
        calls.append(step["text"])
        return eng.default_execute_step(step, project_dir, attempt)

    rep = eng.run_job(job, executor=counting, jobs_dir=jobs,
                      runs_dir=runs, projects_dir=projs,
                      today="2026-11-12",
                      permissions_base=jobs.parent,
                      allowlist_base=allow,
                      switches=dict(ON_UNATTENDED))
    assert calls == []
    assert rep["ok"] is False
    assert "never approved" in (rep["error"] or "")


def test_approved_read_step_fails_plainly_without_hands(tmp_path):
    jobs, runs, projs, allow = _dirs(tmp_path)
    _project(projs, lines=["- [ ] tidy the desktop"])
    job = _job([{"text": "What is on screen in Discord?",
                 "tool": "app_control", "app": "discord"}])
    rep = _run(job, jobs, runs, projs, allow,
               draft_fn=lambda prompt: "")
    assert rep["done"] == 0
    assert job["steps"][0]["status"] == "failed"
    assert "cannot see the screen" in job["steps"][0]["note"]


def test_step_with_no_verifiable_result_stops(tmp_path):
    # The S3-0 rule, now through the app executor's path: an
    # executor that claims "ok" but brings nothing back to check
    # it against counts as failed, never done.
    jobs, runs, projs, allow = _dirs(tmp_path)
    _project(projs, lines=["- [ ] tidy the desktop"])
    job = _job([{"text": "Click the save button in Discord",
                 "tool": "click", "app": "discord"}])
    calls = []

    def _unverifiable(step, project_dir, attempt=1):
        calls.append(step["text"])
        return {"ok": True, "tool": "click", "needs_you": False,
                "verified": False, "note": "", "read_back": ""}

    rep = _run(job, jobs, runs, projs, allow,
               executor=_unverifiable, draft_fn=lambda prompt: "")
    assert calls == ["Click the save button in Discord"]
    assert rep["done"] == 0
    assert job["steps"][0]["status"] == "failed"
    assert "could not verify" in job["steps"][0]["note"]


def test_default_execute_step_routes_app_control_to_desktop(tmp_path):
    result = eng.default_execute_step(
        {"text": "Click the save button in Discord",
         "tool": "click", "app": "discord"},
        str(tmp_path), switches=dict(ON))
    assert result["tool"] == "click"
    assert result["ok"] is False
    assert _blind_refusal(result["note"])
    result = eng.default_execute_step(
        {"text": "Click the save button in Discord",
         "tool": "click", "app": "discord"},
        str(tmp_path), switches=dict(OFF_SWITCH))
    assert result["needs_you"] is True
    assert "app-control switch is OFF" in result["note"]


# --- Watch-and-learn hands, through the ladder ---------------------------

def test_replay_with_desktop_refuses_plainly_without_hands(tmp_path):
    procs = tmp_path / "procedures"
    procs.mkdir()
    ok, _msg, _path = wl.save_procedure(
        {"name": "Open Discord", "goal": "open Discord",
         "app": "discord",
         "steps": [{"action": "click", "x": 400, "y": 300,
                    "label": "Click at 400, 300"}]},
        procedures_dir=procs)
    assert ok is True
    report = wl.replay_with_desktop(
        "Open Discord", procedures_dir=procs,
        allowlist_base=tmp_path, switches=dict(ON))
    assert report["ok"] is False
    assert report["steps_done"] == 0
    assert _blind_refusal(report["reason"])


def test_hands_status_reports_what_is_here():
    status = wl.hands_status()
    assert status["recorder"] is False
    assert status["uia"] is False
    # The replay engine (pyautogui) loads only when a display
    # exists — under xvfb-run it is here, without one it is
    # not. Either way the report must match what is importable.
    assert status["engine"] is desk.availability()["blind"][0]


# --- Docs, installer, and the switch trace --------------------------------

def test_features_file_describes_the_attended_build():
    features = (BASE / "SWITCHES_AND_FEATURES.md").read_text(
        encoding="utf-8")
    assert "### Desktop apps, attended (Stage 3 S3-4)" in features
    assert "MCP is deferred" in features
    assert "App control is not built yet" not in features
    assert "the app executor itself arrives in S3-4" not in features


def test_installer_offers_the_windows_hands_asked_never_forced():
    src = (BASE / "install.py").read_text(encoding="utf-8")
    assert "pywinauto" in src
    assert "pywin32" in src
    assert "Install the desktop-app hands" in src
    assert "Windows-only" in src


def test_installer_names_the_apt_packages_before_the_linux_hands():
    # V40.1 (Nov 24, 2026): the Linux desktop-hands step used
    # to try pip install PyGObject first and only mention the
    # apt packages after it failed. The ask itself now names
    # them, so the owner knows before saying yes.
    src = (BASE / "install.py").read_text(encoding="utf-8")
    apt = "apt install python3-gi gir1.2-atspi-2.0 "
    assert apt in src
    assert src.index(apt) < src.index('"PyGObject", "pyautogui"')


def test_no_new_switch_for_desktop_control():
    # Attended desktop control rides the existing app_control
    # switch, default OFF; unsupervised gets no switch at all.
    from tools import steps_engine as eng2
    assert eng2._SWITCH_DEFAULTS["app_control"] is False
    assert "desktop_control" not in eng2._SWITCH_DEFAULTS
    assert "unsupervised" not in eng2._SWITCH_DEFAULTS


# --- K/S/M fixes (Nov 14 2026): keys are keys, typed text is the
# text, blind clicks never guess a spot, Linux launches, and the
# chat door reaches the executor. -------------------------------


def test_parse_action_press_key_is_key_not_click():
    # "press enter" used to come back as a click — the click
    # pattern matches "press" — and then waited for a button
    # name instead of pressing the key.
    assert desk._parse_action({"text": "press enter"}) == "key"
    assert desk._parse_action({"text": "press escape"}) == "key"
    assert desk._parse_action({"text": "press tab"}) == "key"
    assert desk._parse_action(
        {"text": "press the Enter key"}) == "key"
    assert desk._parse_action(
        {"text": "press the save button"}) == "click"


def test_parse_keys_single_combo_and_nameless():
    assert desk._parse_keys({"text": "press escape"}) == ["escape"]
    assert desk._parse_keys({"key": "ctrl+c"}) == ["ctrl", "c"]
    assert desk._parse_keys({"key": "{ENTER}"}) == ["enter"]
    assert desk._parse_keys({"key": "ctrl+alt+delete"}) == [
        "ctrl", "alt", "delete"]
    # "press a key" names no key: None, so the caller waits for
    # the owner instead of pressing Enter by default.
    assert desk._parse_keys({"text": "press a key"}) is None


def test_type_text_extracts_only_the_words():
    # Typing the whole step text was a real bug: the command
    # words are not the text.
    assert desk._type_text(
        {"text": "Type hello in Notepad"}) == "hello"
    assert desk._type_text(
        {"text": "type 'hello world' in Notepad"}) == "hello world"
    assert desk._type_text({"text": "type some text"}) == "some text"
    assert desk._type_text(
        {"value": "hello", "text": "Type hello in Notepad"}) == "hello"
    assert desk._type_text({"text": "type"}) is None


def _fake_pyautogui(monkeypatch, calls):
    import types
    mod = types.ModuleType("pyautogui")
    mod.click = lambda *a, **k: calls.append(("click", a))
    mod.typewrite = lambda *a, **k: calls.append(("typewrite", a))
    mod.press = lambda *a, **k: calls.append(("press", a))
    mod.hotkey = lambda *a, **k: calls.append(("hotkey", a))
    monkeypatch.setitem(sys.modules, "pyautogui", mod)
    return mod


def test_blind_click_without_coordinates_waits(monkeypatch):
    # A blind click with no coordinates used to call
    # pyautogui.click(0, 0) — the top-left corner.
    calls = []
    _fake_pyautogui(monkeypatch, calls)
    monkeypatch.setattr(
        desk, "availability",
        lambda: {"uia": (False, "no pywinauto"),
                 "blind": (True, "pyautogui"),
                 "ocr": (False, "no tesseract"),
                 "vision": (False, "no vision model loaded")})
    result = desk._blind_act(
        {"text": "click the Save button", "action": "click"},
        "notepad", capture=lambda: "hash-one")
    assert result["ok"] is False
    assert result["needs_you"] is True
    assert "no place to click" in result["note"]
    assert calls == []


def test_blind_key_presses_the_named_key(monkeypatch):
    calls = []
    _fake_pyautogui(monkeypatch, calls)
    monkeypatch.setattr(
        desk, "availability",
        lambda: {"uia": (False, "no pywinauto"),
                 "blind": (True, "pyautogui"),
                 "ocr": (False, "no tesseract"),
                 "vision": (False, "no vision model loaded")})
    hashes = iter(["before", "after"])
    result = desk._blind_act(
        {"text": "press escape in Notepad", "action": "key"},
        "notepad", capture=lambda: next(hashes))
    assert result["ok"] is True
    assert result["verified"] is True
    assert ("press", ("esc",)) in calls


def test_blind_type_types_only_the_words(monkeypatch):
    calls = []
    _fake_pyautogui(monkeypatch, calls)
    monkeypatch.setattr(
        desk, "availability",
        lambda: {"uia": (False, "no pywinauto"),
                 "blind": (True, "pyautogui"),
                 "ocr": (False, "no tesseract"),
                 "vision": (False, "no vision model loaded")})
    hashes = iter(["before", "after"])
    result = desk._blind_act(
        {"text": "Type hello in Notepad", "action": "type"},
        "notepad", capture=lambda: next(hashes))
    assert result["ok"] is True
    assert ("typewrite", ("hello",)) in calls


class _FakeChild:
    def __init__(self, fails=0):
        self.fails = fails
        self.clicks = 0

    def click_input(self):
        self.clicks += 1
        if self.clicks <= self.fails:
            raise RuntimeError("not ready yet")


class _FakeWindow:
    def __init__(self, title, child=None):
        self._title = title
        self._child = child or _FakeChild()
        self.typed = []

    def window_text(self):
        return self._title

    def type_keys(self, keys, with_spaces=False):
        self.typed.append(keys)

    def child_window(self, title=None, **kw):
        return self._child


def _fake_pywinauto(monkeypatch, windows):
    import types
    mod = types.ModuleType("pywinauto")

    class _Desktop:
        def __init__(self, backend=None):
            pass

        def windows(self):
            return windows

    mod.Desktop = _Desktop
    monkeypatch.setitem(sys.modules, "pywinauto", mod)
    monkeypatch.setattr(
        desk, "availability",
        lambda: {"uia": (True, "pywinauto"),
                 "blind": (False, "no pyautogui"),
                 "ocr": (False, "no tesseract"),
                 "vision": (False, "no vision model loaded")})
    return mod


def test_uia_type_types_only_the_words(monkeypatch):
    win = _FakeWindow("Untitled - Notepad")
    _fake_pywinauto(monkeypatch, [win])
    result = desk._uia_act(
        {"text": "Type hello in Notepad", "action": "type"}, "notepad")
    assert result["ok"] is True
    assert result["verified"] is True
    assert win.typed == ["hello"]
    assert "typed text" in result["read_back"]


def test_uia_key_presses_the_named_key(monkeypatch):
    win = _FakeWindow("Untitled - Notepad")
    _fake_pywinauto(monkeypatch, [win])
    result = desk._uia_act(
        {"text": "Press escape in Notepad", "action": "key"}, "notepad")
    assert result["ok"] is True
    assert win.typed == ["{ESC}"]
    assert "pressed escape" in result["read_back"]


def test_uia_click_retries_a_slow_button(monkeypatch):
    child = _FakeChild(fails=2)
    win = _FakeWindow("Untitled - Notepad", child=child)
    _fake_pywinauto(monkeypatch, [win])
    result = desk._uia_act(
        {"text": "click the Save button", "action": "click",
         "element": "Save"}, "notepad")
    assert result["ok"] is True
    assert child.clicks == 3
    assert "clicked 'Save'" in result["read_back"]


def test_uia_click_with_wait_gives_up_plainly():
    child = _FakeChild(fails=99)
    win = _FakeWindow("Untitled - Notepad", child=child)
    assert desk._uia_click_with_wait(win, "Save", timeout=0.5) is False


def test_uia_act_never_falls_back_to_the_first_window(monkeypatch):
    # The app is not open: the old code typed/clicked into
    # windows[0] — whatever happened to be first on screen.
    win = _FakeWindow("Untitled - Word")
    _fake_pywinauto(monkeypatch, [win])
    result = desk._uia_act(
        {"text": "Type hello in Notepad", "action": "type"}, "notepad")
    assert result["ok"] is False
    assert result["needs_you"] is True
    assert "could not find Notepad open" in result["note"]
    assert win.typed == []


def test_launch_linux_uses_the_apps_own_binary(monkeypatch):
    # The real _launch_linux, with the process spawn and the
    # process check stubbed: VLC starts, and the launch is read
    # back by finding its process.
    started = []
    monkeypatch.setattr(desk, "_process_running",
                        lambda exe, wait_s=2.0: True)

    class _Popen:
        def __init__(self, argv, **kw):
            started.append(argv)

    monkeypatch.setattr(desk.subprocess, "Popen", _Popen)
    result = desk._launch_linux("vlc")
    assert result["ok"] is True
    assert result["verified"] is True
    assert started == [["vlc"]]
    assert "vlc is running" in result["read_back"]


def test_launch_app_linux_picks_the_linux_program(monkeypatch):
    monkeypatch.setattr(
        desk, "_launch_linux",
        lambda exe, args=None: desk._result(
            True, "%s is running." % exe, verified=True,
            read_back="%s is running." % exe))
    monkeypatch.setattr(desk.shutil, "which",
                        lambda name: "/usr/bin/" + name)
    result = desk.launch_app("vlc")
    assert result["ok"] is True
    assert "vlc is running" in result["read_back"]
    # A browser with none on PATH refuses plainly, by name.
    monkeypatch.setattr(desk.shutil, "which", lambda name: None)
    result = desk.launch_app("web-browser")
    assert result["ok"] is False
    assert "No web browser" in result["note"]


def test_invoked_gate_skips_automation_only(tmp_path):
    # An invoked command (chat / CLI) skips the automation
    # check, but a plan step does not — and both still need
    # app_control on.
    jobs, runs, projs, allow = _dirs(tmp_path)
    step = {"text": "read the screen in Discord",
            "tool": "app_control", "app": "discord"}
    no_auto = dict(ON, automation=False)
    refused = desk.execute_app_step(
        step, switches=dict(no_auto), allowlist_base=allow)
    assert refused["ok"] is False
    assert "automation switch is OFF" in refused["note"]
    invoked = desk.execute_app_step(
        step, switches=dict(no_auto), allowlist_base=allow,
        invoked=True)
    # Past the gate now: it reaches the ladder and refuses
    # honestly for the missing hands, not for automation.
    assert "automation switch is OFF" not in invoked["note"]


def test_chat_door_open_type_key(monkeypatch):
    monkeypatch.setattr(
        desk, "_launch_linux",
        lambda exe, args=None: desk._result(
            True, "%s is running." % exe, verified=True,
            read_back="%s is running." % exe))
    win = _FakeWindow("Untitled - Notepad")
    _fake_pywinauto(monkeypatch, [win])
    assert desk.handle_chat_turn(
        "open discord", dict(ON)) == "discord is running."
    assert "typed text" in desk.handle_chat_turn(
        "type hello in Notepad", dict(ON))
    assert win.typed == ["hello"]
    assert "pressed escape" in desk.handle_chat_turn(
        "press escape in Notepad", dict(ON))
    assert win.typed == ["hello", "{ESC}"]


def test_chat_door_blocked_when_app_control_off():
    reply = desk.handle_chat_turn("open notepad", dict(OFF_SWITCH))
    assert reply is not None
    assert "App control is OFF" in reply


def test_chat_door_ordinary_turns_fall_through():
    assert desk.parse_desktop_request(
        "what type of music is this") is None
    assert desk.parse_desktop_request("open budget.csv") is None
    assert desk.parse_desktop_request(
        "open the calculator and press 2 + 2") is None
    assert desk.handle_chat_turn(
        "what type of music is this", dict(ON)) is None


def test_chat_door_forgiving_phrasing():
    # Forgiving (Nov 14): politeness around the request lands,
    # and the verb may sit anywhere in the turn.
    assert desk.parse_desktop_request(
        "can you open notepad for me")[0] == "open"
    assert desk.parse_desktop_request(
        "open notepad please")[0] == "open"
    assert desk.parse_desktop_request(
        "hey, could you type hello in notepad")[0] == "type"
    assert desk.parse_desktop_request(
        "press escape in notepad please")[0] == "key"
    # A negation before the verb refuses it — "don't open
    # notepad" is not a request to open.
    assert desk.parse_desktop_request("don't open notepad") is None
    assert desk.parse_desktop_request(
        "never press enter in notepad") is None
    # "open" as a noun, or an unknown app, still falls through.
    assert desk.parse_desktop_request(
        "the open window is nice") is None


def test_chat_door_answers_in_the_gui_path_too(monkeypatch, tmp_path):
    # K/S/M: the desktop door is wired in BOTH talk paths
    # (main.py CLI + gui/chat.py GUI), right after the
    # grounding door. The CLI path is covered by the wiring
    # tests; this one proves the GUI path reaches it too.
    import json

    from gui import chat as chatmod
    from tools import forever_memory as fm

    switches_path = tmp_path / "switches.json"
    switches_path.write_text(json.dumps(dict(ON)), encoding="utf-8")
    monkeypatch.setattr(
        desk, "_launch_linux",
        lambda exe, args=None: desk._result(
            True, "%s is running." % exe, verified=True,
            read_back="%s is running." % exe))
    reply = chatmod._handle_command_turn(
        "open discord", fm.empty_store(), fm.empty_people(),
        "2026-11-14",
        paths={"switches": str(switches_path),
               "store": str(tmp_path / "self" / "memories.json")})
    assert reply is not None
    assert "discord is running" in reply


# --- The screen witness (V40 queue live test, Nov 22 2026) -------------
# Blind input needs a screen-change witness, or the executor
# refuses it. The witness exists (watch_learn.capture_screen_hash)
# but no production caller passed it, so every blind type/click/key
# on a machine with no UI Automation was refused — including
# typing a paper in LibreOffice Writer. These tests pin the
# wiring: each production caller hands the witness in.


def test_screen_witness_is_the_screen_hash_capture():
    assert desk.screen_witness() is wl.capture_screen_hash


def test_chat_door_type_turn_passes_a_witness(monkeypatch):
    seen = {}

    def _fake_execute(step, switches=None, allowlist_base=None,
                      job_id=None, capture=None, invoked=False):
        seen["capture"] = capture
        seen["step"] = step
        return {"ok": True, "tool": "app_control",
                "needs_you": False, "verified": True,
                "read_back": "typed text; the screen changed "
                             "afterwards.",
                "note": "typed text"}

    monkeypatch.setattr(desk, "execute_app_step", _fake_execute)
    reply = desk.handle_chat_turn(
        "type 'hello world' in LibreOffice Writer",
        switches=dict(ON))
    assert reply is not None
    assert seen["capture"] is wl.capture_screen_hash
    assert seen["step"]["app"] == "libreoffice-writer"


def test_plan_step_type_passes_a_witness(monkeypatch, tmp_path):
    seen = {}

    def _fake_execute(step, switches=None, allowlist_base=None,
                      job_id=None, capture=None, invoked=False):
        seen["capture"] = capture
        seen["step"] = step
        return {"ok": True, "tool": "type",
                "needs_you": False, "verified": True,
                "read_back": "typed text; the screen changed "
                             "afterwards.",
                "note": "typed text"}

    monkeypatch.setattr(desk, "execute_app_step", _fake_execute)
    out = eng.default_execute_step(
        {"text": "type 'hello' in LibreOffice Writer",
         "tool": "type", "app": "libreoffice-writer"},
        project_dir=str(tmp_path), switches=dict(ON))
    assert out["ok"] is True
    assert seen["capture"] is wl.capture_screen_hash
    assert seen["step"]["app"] == "libreoffice-writer"
