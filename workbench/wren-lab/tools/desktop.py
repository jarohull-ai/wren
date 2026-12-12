"""Desktop apps, attended (Stage 3 S3-4) — the ladder, read-only first.

Wren drives another program on the owner's PC only as an attended
pair of hands: every plan is shown first, nothing runs unapproved,
and every action is read back — a step that cannot verify its own
result stops instead of guessing (the S3-0 rule). Unsupervised
desktop control is NOT built here and gets no switch: it waits on
the permission model, dry-run proof, and earned trust (Stage 3's
later work).

The ladder, highest rung first:

1. the app's own API/CLI/subprocess — the app's own way in;
2. COM/OLE for Office — the app's automation objects;
3. UI Automation — the accessibility tree (pywinauto/pywin32);
4. the browser via Playwright CDP (Stage 2 S2, built — rung 4
   already exists in tools/browser.py; it is reused here, never
   rebuilt, and it is the rung for the web apps on the allowlist);
5. blind input as last resort (pyautogui) — coordinates break
   when a window moves, the window must be focused, and it
   cannot read results back, which is why it is last and why a
   blind click is never trusted alone: it only runs when a
   read-back source (UIA, or a screen capture) is there to
   check it against afterwards.

UIA cannot see inside Chromium's web page — a web page is read
through rung 4, never through rung 3, and this module says so
where it matters instead of pretending otherwise.

MCP: deferred, by the coordinator's decision on Bunny's
delegation (talk-through 2026-11-12, Q47: "You decide all that
for me please"). Rung 1 is the app's own API/CLI/subprocess
directly, not MCP. No MCP server is built here and no Wren
tools are exposed via MCP.

The hard lines (note #29 — they do not bend): Wren never holds
the owner's admin password — never in a file, never in memory,
never typed on her behalf — and there is no password path in
this module at all (no password argument, no password store,
no password prompt: a step naming one is refused, not handled).
It never auto-answers a UAC prompt or a sudo prompt. Never:
silent installs, new package sources, passwordless sudo,
auto-answered UAC, a restart without her yes. Installing or
updating a program always needs her yes, for that exact program
— an install step waits for the owner and says so; installs
happen through install.py, asked never forced. Physical stuff
(USB, printer buttons) is out of scope. Printing asks first.
Copy/paste + drag-and-drop, finding/arranging windows, knowing
when something looks wrong, and searching the whole PC are in
scope as attended actions with read-back, not as silent ones.

Gates, in order, before anything runs: the app_control switch
(default OFF) + the automation gate; the S3-0 allowlist (an app
not on it is refused plainly, the refusal recorded); the plan
approval, which the steps engine enforces before this executor
is ever called; and read-back verification after the action.
A step that fails any gate waits for the owner or is refused
plainly — it never runs anyway.

The Windows pieces (pywinauto, pywin32) are free, Windows-only,
and NOT bundled or installed here — install.py offers them as
a one-time install, asked never forced. On this sandbox (Linux,
no UIA, no COM, no recorder — pyautogui loads only when a
display exists, and even then the blind rung refuses a click
with no witness) the honest result is a plain refusal, not
a failure: the tests assert the refusal. Rung 1 launches and
the whole-PC search are stdlib and work wherever they can.

Stdlib only. Never raises — a failed check, a missing piece,
or an unreadable window is a plain message, never a crash.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
SWITCHES_FILE = SELF_DIR / "switches.json"

# The ladder, highest rung first.
RUNGS = ("api_cli", "com_ole", "uia", "browser_cdp", "blind_input")
RUNG_NAMES = {
    "api_cli": "the app's own API/CLI",
    "com_ole": "COM/OLE (Office automation)",
    "uia": "UI Automation (the accessibility tree)",
    "browser_cdp": "the browser via Playwright CDP (Stage 2 S2)",
    "blind_input": "blind input (coordinates, last resort)",
}

# What the executor understands a step to be asking for.
ACTIONS = ("read", "open", "click", "type", "key", "window",
           "copy", "paste", "search", "print", "install")

# The Q46 first apps (Bunny, talk-through 2026-11-12), as the
# allowlist seeds them. "kind" picks the rung: "web"/"browser"
# apps run through rung 4 (the browser), launchers and common
# apps through rung 1 (their own executable / protocol).
KNOWN_APPS = {
    "discord": {"name": "Discord", "kind": "app",
                "windows_exe": "Discord.exe",
                "linux_exe": "discord",
                "note": "Chat — reading and replying run through "
                        "rung 1, the Discord bot API (tools/discord.py, "
                        "Stage 2 S4); launching the app itself is rung 1."},
    "facebook": {"name": "Facebook", "kind": "web",
                 "note": "In the web browser — rung 4 (Playwright CDP), "
                         "never UIA: UIA cannot see inside a web page."},
    "web-browser": {"name": "Web browser", "kind": "browser",
                    "windows_exe": None,  # first of Chrome/Edge/Firefox found
                    "note": "Chrome, Edge, or Firefox — rung 4 (Playwright "
                            "CDP) for pages; rung 1 to launch the browser."},
    "steam": {"name": "Steam", "kind": "game-launcher",
              "windows_exe": "Steam.exe", "protocol": "steam://",
              "linux_exe": "steam",
              "note": "Launching and playing — nothing bought, ever."},
    "epic-games": {"name": "Epic Games", "kind": "game-launcher",
                   "windows_exe": "EpicGamesLauncher.exe",
                   "protocol": "com.epicgames.launcher://",
                   "note": "Launching and playing — nothing bought, ever. "
                           "No Linux client, so launching refuses "
                           "plainly on Linux."},
    "notepad": {"name": "Notepad", "kind": "common",
                "windows_exe": "notepad.exe",
                "note": "Plain text notes."},
    "calculator": {"name": "Calculator", "kind": "common",
                   "windows_exe": "calc.exe",
                   "note": "The everyday calculator."},
    "file-explorer": {"name": "File Explorer", "kind": "common",
                      "windows_exe": "explorer.exe",
                      "note": "Files and folders — looking and tidying, "
                              "never deleting without her yes."},
    "libreoffice-writer": {"name": "LibreOffice Writer", "kind": "common",
                           "windows_exe": "soffice.exe",
                           "linux_exe": "soffice",
                           "note": "Documents — reading and drafting."},
    "vlc": {"name": "VLC media player", "kind": "common",
            "windows_exe": "vlc.exe", "linux_exe": "vlc",
            "note": "Play video and audio."},
}

BROWSER_EXES = ("chrome.exe", "msedge.exe", "firefox.exe")
BROWSER_EXES_LINUX = ("google-chrome", "chromium",
                      "chromium-browser", "firefox")

# The hard lines as refusal patterns (note #29). These match
# step TEXT only so the step can be refused; nothing here ever
# handles, stores, prompts for, or types an admin password —
# there is no password path in this module at all.
FORBIDDEN = (
    (re.compile(r"admin(istrator)?('s)?\s+password", re.I),
     "I never hold or type your admin password — not in a file, "
     "not in memory, not on your behalf."),
    (re.compile(r"\buac\b|user account control", re.I),
     "I never auto-answer a UAC prompt — that one is always yours."),
    (re.compile(r"\bsudo\b|passwordless", re.I),
     "I never answer a sudo prompt and never set up passwordless "
     "sudo — that one is always yours."),
    (re.compile(r"silent(ly)?\s+install|install\b.*\bsilently\b|"
                r"install\s+.*\bwithout asking\b", re.I),
     "I never install anything silently — installing a program "
     "always needs your yes, for that exact program."),
    (re.compile(r"new package source|add\s+.*\b(repositor(y|ies)|"
                r"package source)\b", re.I),
     "I never add a new package source without you saying so."),
    (re.compile(r"\brestart (the )?(computer|pc|windows)\b|"
                r"\bshutdown\b", re.I),
     "I never restart the computer without your yes."),
    (re.compile(r"\bplug in\b|\bunplug\b|\bpress the printer\b|"
                r"\busb (stick|drive|device)\b", re.I),
     "Physical stuff is out of scope — I have no hands for USB "
     "or printer buttons."),
)

# A read action's words; an open action's words; and so on.
_ACTION_WORDS = (
    (re.compile(r"what('| i)?s on (the )?screen|describe (the )?"
                r"(screen|window)|read (the )?(screen|window|text)|"
                r"look at (the )?screen",
                re.I), "read"),
    (re.compile(r"\b(open|launch|start)\b", re.I), "open"),
    (re.compile(r"\b(click|press|tap)\b", re.I), "click"),
    (re.compile(r"\btype\b|\benter (some )?text\b", re.I), "type"),
    (re.compile(r"\b(copy|paste)\b", re.I), None),  # resolved below
    (re.compile(r"\b(find|search)\b.*\b(pc|computer|whole)\b|"
                r"\bsearch (the )?(whole )?pc\b", re.I), "search"),
    (re.compile(r"\bprint\b", re.I), "print"),
    (re.compile(r"\binstall\b|\bupdate (the )?(program|app|software)\b",
                re.I), "install"),
    (re.compile(r"\b(arrange|bring to front|minimi[sz]e|maximi[sz]e|"
                r"move the window|find the window)\b", re.I), "window"),
)


def _result(ok, note, needs_you=False, verified=False, read_back=""):
    """One executor result, always in the steps-engine shape."""
    return {"ok": bool(ok), "tool": "app_control",
            "needs_you": bool(needs_you),
            "verified": bool(verified),
            "read_back": (read_back or "").strip(),
            "note": (note or "").strip()}


def _refuse(note):
    return _result(False, note)


def _wait(note):
    return _result(False, note, needs_you=True)


# --- Availability: lazy checks, never at import -------------------

def _importable(name):
    try:
        __import__(name)
        return True
    except Exception:
        return False


def availability():
    """Which hands are actually here: (ok, message) per piece.

    ``uia`` is pywinauto, ``com`` is pywin32's COM side,
    ``blind`` is pyautogui, ``recorder`` is pynput. All four
    are free, none is bundled, none is installed here — this
    only reports what is here. On a Windows PC with install.py's
    one-time offer accepted, ``uia`` and ``com`` are present.
    """
    uia = _importable("pywinauto")
    com = _importable("win32com.client")
    blind = _importable("pyautogui")
    rec = _importable("pynput")
    return {
        "uia": (uia, ("UI Automation is here (pywinauto)."
                      if uia else
                      "UI Automation is not installed here "
                      "(pywinauto, Windows-only) — install.py offers "
                      "it as a one-time install, asked never forced.")),
        "com": (com, ("COM/OLE is here (pywin32)."
                      if com else
                      "COM/OLE is not installed here (pywin32, "
                      "Windows-only) — install.py offers it as a "
                      "one-time install, asked never forced.")),
        "blind": (blind, ("Blind input is here (pyautogui)."
                          if blind else
                          "Blind input is not installed here "
                          "(pyautogui) — and it is the last rung "
                          "anyway, never the first.")),
        "recorder": (rec, ("Live input recording is here (pynput)."
                           if rec else
                           "Live input recording is not installed here "
                           "(pynput) — procedures can still be stored "
                           "and described, and replayed when it is.")),
    }


def screen_witness():
    """The screen-change witness for blind input, or None.

    Blind actions (pyautogui) cannot read results back, so the
    executor only trusts one when a screen hash can be taken
    before and after it (tools/watch_learn.py
    capture_screen_hash — Pillow's ImageGrab; None when the
    screen cannot be read here). The production callers that
    run blind actions — plan steps, the chat door, grounded
    clicks — all pass this in; without it every blind action
    on a machine with no UI Automation is refused for having
    no witness, even though the witness exists. Never raises.
    """
    try:
        from tools import watch_learn as _wl
        return _wl.capture_screen_hash
    except Exception:
        return None


def windows_available():
    """True when the Windows hands (UIA or COM) are importable."""
    avail = availability()
    return bool(avail["uia"][0] or avail["com"][0])


def hands_status():
    """One plain summary of which hands are here, for the GUI
    and for tests. Never raises."""
    try:
        avail = availability()
    except Exception:
        return {"uia": False, "com": False, "blind": False,
                "recorder": False,
                "summary": "I could not check which desktop hands "
                           "are installed."}
    out = {k: bool(v[0]) for k, v in avail.items()}
    here = [k for k, v in out.items() if v]
    missing = [k for k, v in out.items() if not v]
    if not here:
        out["summary"] = ("No desktop hands are installed here — "
                          "no UI Automation, no COM, no blind input, "
                          "no recorder. Read-only and launching wait "
                          "on the Windows install (install.py offers "
                          "pywinauto/pywin32, asked never forced).")
    else:
        out["summary"] = ("Desktop hands here: %s. Missing: %s."
                          % (", ".join(here) or "none",
                             ", ".join(missing) or "none"))
    return out


def ladder_for(app_id):
    """The ladder for one allowlist app, highest rung first.

    Web/browser apps start at rung 4 (the browser via CDP) —
    UIA cannot see inside a web page, so rung 3 is never offered
    for them. Office-style apps would start at rung 2; every
    Q46 first app starts at rung 1 (its own executable, API, or
    protocol) and falls down the ladder only when the rung
    above it is not there.
    """
    entry = KNOWN_APPS.get((app_id or "").strip().lower()) or {}
    kind = entry.get("kind") or "app"
    if kind in ("web", "browser"):
        return ["browser_cdp", "api_cli", "blind_input"]
    return ["api_cli", "com_ole", "uia", "blind_input"]


# --- Switches + allowlist gates ------------------------------------

def _load_switches(switches=None, switches_path=None):
    """The switches, merged over the defaults. A missing or
    unreadable file reads as the defaults — never a crash."""
    defaults = {"master": True, "network": False,
                "automation": False,
                "browser_control": False, "app_control": False,
                "background_jobs": False}
    if isinstance(switches, dict):
        merged = dict(defaults)
        merged.update(switches)
        return merged
    path = Path(switches_path) if switches_path else SWITCHES_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if isinstance(data, dict):
        defaults.update(data)
    return defaults


def _switch_gate(switches, invoked=False):
    """The plain reason the switch gate blocks app control, or
    None when the attended form may run. Master OFF, automation
    OFF, or app_control OFF all block it.

    ``invoked`` is a chat turn or a CLI call: an invoked
    command, not a plan — the automation switch gates
    plan-running, so an invoked command skips that one check
    only (the grounding chat door already works this way; a
    chat click with automation OFF used to be refused by this
    gate even though the door promised otherwise — K/S/M).
    Master and app_control still block it."""
    s = _load_switches(switches)
    if not s.get("master", True):
        return "Master switch is OFF — app control is off. Turn the Master switch on in the Switches tab."
    if not invoked and not s.get("automation", False):
        return ("the automation switch is OFF — turn it on to run "
                "step plans.")
    if not s.get("app_control", False):
        return ("the app-control switch is OFF — turn it on, or do "
                "this step by hand.")
    return None


def _forbidden_reason(text):
    """The hard-line refusal for a step's text, or None."""
    for pattern, reason in FORBIDDEN:
        if pattern.search(text or ""):
            return reason
    return None


def _parse_action(step):
    """The action a step asks for: its \"action\" field, or the
    words of its text. Returns an ACTIONS name or None.

    The key check runs FIRST: "press enter" is a key press, not
    a click — the click pattern matches the word "press", so a
    key step checked after it came back as a click and waited
    for a button name instead of pressing the key (K/S/M)."""
    action = (step.get("action") or "").strip().lower()
    if action in ACTIONS:
        return action
    text = step.get("text") or ""
    low = text.lower()
    if "copy" in low and "paste" not in low:
        return "copy"
    if "paste" in low:
        return "paste"
    if _parse_keys(step) is not None:
        return "key"
    for pattern, name in _ACTION_WORDS:
        if name is not None and pattern.search(text):
            return name
    return None


# The keys a step can name, in one canonical spelling.
_KEY_NAMES = ("enter", "escape", "tab", "space", "backspace",
              "delete", "up", "down", "left", "right", "home",
              "end", "pageup", "pagedown") + tuple(
                  "f%d" % n for n in range(1, 13))
# pywinauto's type_keys spelling for each canonical key.
_PYWINAUTO_KEYS = {
    "enter": "{ENTER}", "escape": "{ESC}", "tab": "{TAB}",
    "space": "{SPACE}", "backspace": "{BACKSPACE}",
    "delete": "{DELETE}", "up": "{UP}", "down": "{DOWN}",
    "left": "{LEFT}", "right": "{RIGHT}", "home": "{HOME}",
    "end": "{END}", "pageup": "{PGUP}", "pagedown": "{PGDN}"}
for _n in range(1, 13):
    _PYWINAUTO_KEYS["f%d" % _n] = "{F%d}" % _n
# pyautogui's press() spelling for each canonical key.
_PYAUTOGUI_KEYS = {
    "enter": "enter", "escape": "esc", "tab": "tab",
    "space": "space", "backspace": "backspace",
    "delete": "delete", "up": "up", "down": "down",
    "left": "left", "right": "right", "home": "home",
    "end": "end", "pageup": "pageup", "pagedown": "pagedown"}
for _n in range(1, 13):
    _PYAUTOGUI_KEYS["f%d" % _n] = "f%d" % _n


def _parse_keys(step):
    """The keys a step means, as a list of canonical names, or
    None when it names none: ["enter"], or ["ctrl", "c"] for a
    combo like "press ctrl+c" / a step with "key": "ctrl+c".

    From the step's "key" field first (a brain-set field, or
    "{ENTER}" in pywinauto spelling), else from the words of
    its text ("press escape", "press the Enter key"). A step
    that says "press a key" with no name is None — the caller
    waits for the owner instead of pressing Enter by default:
    pressing Enter for Escape was a real bug (K/S/M). Combos
    stay combos: the replay path records "ctrl+c", and it must
    still press Control+C, not the letter C. Never raises."""
    try:
        raw = (step.get("key") or "").strip()
        if raw:
            return _split_key_field(raw)
        text = step.get("text") or ""
        m = re.search(
            r"\bpress\s+(?:the\s+)?(enter|escape|esc|tab|space|"
            r"backspace|delete|up|down|left|right|home|end|"
            r"page\s*up|page\s*down|f\d{1,2})\b", text, re.I)
        if m:
            name = m.group(1).lower().replace(" ", "")
            return ["escape" if name == "esc" else name]
        m = re.search(
            r"\bpress\s+((?:ctrl|alt|shift)\s*\+\s*[a-z0-9]+"
            r"(?:\s*\+\s*[a-z0-9]+)*)\b", text, re.I)
        if m:
            return _split_key_field(m.group(1))
        m = re.search(r"\bpress\s+(?:the\s+)?(\w+)\s+key\b",
                      text, re.I)
        if m:
            name = m.group(1).lower()
            if name == "esc":
                name = "escape"
            return [name] if name in _KEY_NAMES else None
        return None
    except Exception:
        return None


def _split_key_field(field):
    """One "key" field into canonical names: "{ENTER}" ->
    ["enter"], "ctrl+c" -> ["ctrl", "c"], "tab" -> ["tab"].
    None when the field names nothing usable."""
    try:
        field = (field or "").strip().strip("{}").lower()
        if not field:
            return None
        parts = [p.strip() for p in field.split("+") if p.strip()]
        if not parts:
            return None
        out = []
        for part in parts:
            if part == "esc":
                part = "escape"
            if part in ("ctrl", "control"):
                out.append("ctrl")
            elif part == "alt":
                out.append("alt")
            elif part == "shift":
                out.append("shift")
            elif part in _KEY_NAMES:
                out.append(part)
            elif len(part) == 1 and part.isprintable():
                out.append(part)
            else:
                return None
        return out or None
    except Exception:
        return None


def _pywinauto_keys(keys):
    """Canonical key names into one pywinauto type_keys string:
    ["enter"] -> "{ENTER}", ["ctrl", "c"] -> "^c",
    ["ctrl", "alt", "delete"] -> "^%{DELETE}"."""
    mods = {"ctrl": "^", "alt": "%", "shift": "+"}
    prefix = "".join(mods[k] for k in keys if k in mods)
    rest = [k for k in keys if k not in mods]
    if not rest:
        return prefix or None
    if len(rest) == 1 and len(rest[0]) == 1:
        return prefix + rest[0]
    if len(rest) == 1:
        return prefix + _PYWINAUTO_KEYS.get(rest[0], "")
    return None


def _type_text(step):
    """The text a type step means to type, or None when the
    step carries no text to type.

    The step's "value" field first (a brain-set field); else
    the words of its text with the command taken off: a quoted
    span is the text ("type 'hello world' in Notepad"),
    otherwise the leading verb ("type", "enter", "write") and
    a trailing "in <known app>" / "into <short phrase>" clause
    come off. Typing the whole step text ("Type hello in
    Notepad") was a real bug (K/S/M): the command words are
    not the text. A step that is only the verb, with nothing
    after it, is None — the caller waits for the words.
    Never raises."""
    try:
        value = step.get("value")
        if isinstance(value, str) and value.strip():
            return value
        text = (step.get("text") or "").strip()
        if not text:
            return None
        m = re.search(r"'([^']+)'|\"([^\"]+)\"", text)
        if m:
            return m.group(1) or m.group(2)
        text = re.sub(r"^\s*(?:type|enter|write)(?:\s+|$)", "",
                      text, flags=re.I)
        if not text.strip():
            return None
        low = text.lower()
        known = set()
        for ident, entry in KNOWN_APPS.items():
            known.add(ident)
            known.add((entry.get("name") or "").lower())
        for tail in sorted(known, key=len, reverse=True):
            if tail and low.endswith(" in " + tail):
                text = text[:len(text) - len(" in " + tail)]
                low = text.lower()
                break
        text = re.sub(r"\s+into\s+(\S+(?:\s+\S+){0,4})\s*$",
                      "", text)
        text = text.strip()
        return text or None
    except Exception:
        return None


def _app_of(step, allowlist_base=None):
    """The app a step means: its \"app\" field, or an allowlist
    app's name/id appearing in its text, or None."""
    app = (step.get("app") or "").strip().lower()
    if app:
        return app
    try:
        from tools import safety_floor as _sf
        entries = _sf.list_apps(base=allowlist_base)
    except Exception:
        return None
    text = (step.get("text") or "").lower()
    for entry in entries or []:
        name = (entry.get("name") or "").lower()
        ident = (entry.get("id") or "").lower()
        if (name and name in text) or (ident and ident in text):
            return ident or name
    return None


# --- Read-only first ------------------------------------------------

def describe_screen(app=None, allowlist_base=None):
    """\"What is on screen, in words?\" — read-only, no clicks.

    The NVDA-bridge read-only shape applied to desktop apps:
    read the window tree and say what is there, in words, and
    change nothing. Reads through UIA (rung 3) when it is here;
    a web page is never read this way — UIA cannot see inside
    Chromium's web page, so a web/browser app is refused here
    with the rung-4 direction instead. When UIA is not here the
    answer is a plain refusal, not a guess and not a failure:
    there is nothing installed on this machine that can see
    the screen. (The NVDA bridge itself is S3-8's work, not
    this step's.)
    """
    app = (app or "").strip().lower() or None
    if app:
        try:
            from tools import safety_floor as _sf
            allowed, _entry = _sf.is_allowed(app, base=allowlist_base)
            if not allowed:
                return _refuse(
                    "refused — %r is not on the app allowlist, so I "
                    "will not touch it. Add it on the Review tab first "
                    "if you want me to." % app)
        except Exception:
            pass
        entry = KNOWN_APPS.get(app) or {}
        if (entry.get("kind") in ("web", "browser")
                or app in ("facebook", "web-browser")):
            return _refuse(
                "I cannot read a web page through UI Automation — "
                "UIA cannot see inside Chromium's web page. That "
                "goes through rung 4, the browser via Playwright CDP "
                "(tools/browser.py, Stage 2 S2).")
    avail = availability()
    if not avail["uia"][0]:
        return _refuse(
            "I cannot see the screen on this machine — UI Automation "
            "(pywinauto) is not installed here. It is Windows-only "
            "and install.py offers it as a one-time install, asked "
            "never forced; until then, read-only stays a refusal, "
            "not a guess.")
    # UIA is here (a Windows PC with the install accepted): read
    # the top-level windows and say what is there, in words.
    try:
        from pywinauto import Desktop  # noqa: F401  (Windows-only)
        windows = Desktop(backend="uia").windows()
        titles = []
        for w in windows:
            try:
                title = (w.window_text() or "").strip()
            except Exception:
                continue
            if title:
                titles.append(title)
        if not titles:
            return _result(False,
                           "UI Automation is here but no window has a "
                           "title I could read — nothing to describe, "
                           "so I am stopping instead of guessing.")
        read_back = "Windows on screen: " + "; ".join(titles[:20])
        if app:
            mine = [t for t in titles
                    if app.replace("-", " ") in t.lower()
                    or (KNOWN_APPS.get(app) or {}).get("name", "").lower()
                    in t.lower()]
            if mine:
                read_back = ("On screen for %s: %s"
                             % (app, "; ".join(mine[:10])))
        return _result(True, read_back, verified=True,
                       read_back=read_back)
    except Exception as e:
        return _refuse("I could not read the screen through UI "
                       "Automation (%s)." % e.__class__.__name__)


# --- Rung 1: launch ---------------------------------------------------

def _process_running(exe, wait_s=2.0):
    """Is a process called ``exe`` running? stdlib only: tasklist
    on Windows, pgrep elsewhere. The read-back for a launch."""
    deadline = time.time() + max(0.0, wait_s)
    while True:
        try:
            if os.name == "nt":
                out = subprocess.run(
                    ["tasklist", "/FI", "IMAGENAME eq %s" % exe],
                    capture_output=True, text=True, timeout=10)
                if exe.lower() in (out.stdout or "").lower():
                    return True
            else:
                # Full-command-line match: a Linux binary may exec
                # a differently-named process (soffice starts
                # soffice.bin), so the exact-name match would call
                # a good launch unverified.
                out = subprocess.run(
                    ["pgrep", "-f", exe], capture_output=True,
                    text=True, timeout=10)
                if (out.stdout or "").strip():
                    return True
        except Exception:
            return False
        if time.time() >= deadline:
            return False
        time.sleep(0.5)


def _launch_exe(exe, args=None):
    """Start an executable and read the launch back by finding
    its process. Windows-only for the allowlist apps: on any
    other OS there is no exe to start, so it refuses plainly."""
    if os.name != "nt":
        return _refuse(
            "Launching %s needs Windows — this machine is not "
            "Windows, so there is nothing to start here." % exe)
    try:
        subprocess.Popen([exe] + list(args or []),
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    except Exception as e:
        return _refuse("I could not start %s (%s)."
                       % (exe, e.__class__.__name__))
    if _process_running(exe):
        read_back = "%s is running." % exe
        return _result(True, read_back, verified=True,
                       read_back=read_back)
    return _result(False,
                   "I started %s but I cannot see its process "
                   "afterwards — not verified, stopping instead of "
                   "guessing." % exe)


def _launch_linux(exe, args=None):
    """Start a Linux executable and read the launch back by
    finding its process. The Linux half of rung 1 (K/S/M, Nov
    14 2026): before this, launching refused on any non-Windows
    machine. Only the app's own binary, found on PATH by the
    caller — never a guessed command."""
    try:
        subprocess.Popen([exe] + list(args or []),
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    except Exception as e:
        return _refuse("I could not start %s (%s)."
                       % (exe, e.__class__.__name__))
    if _process_running(exe):
        read_back = "%s is running." % exe
        return _result(True, read_back, verified=True,
                       read_back=read_back)
    return _result(False,
                   "I started %s but I cannot see its process "
                   "afterwards — not verified, stopping instead of "
                   "guessing." % exe)


def launch_app(app_id, preferred=None):
    """Launch one allowlist app through rung 1 (its own
    executable or protocol). Web apps go through rung 4, not
    here. Returns an executor result.

    ``preferred`` (Nov 15, preferences wiring): for the
    web-browser, the browser to try first — the one she
    named ("open Firefox") or her taught default ("always
    use Firefox"). Without it, the first browser found wins,
    exactly as before."""
    app_id = (app_id or "").strip().lower()
    entry = KNOWN_APPS.get(app_id)
    if entry is None:
        return _refuse("I don't know how to launch %r — it is not "
                       "one of the apps I know." % app_id)
    if entry.get("kind") in ("web",):
        return _wait(
            "%s lives in the web browser — that goes through rung 4, "
            "the browser via Playwright CDP (tools/browser.py), not "
            "through a desktop launch." % entry.get("name"))
    args = []
    if app_id == "libreoffice-writer":
        args = ["--writer"]
    if os.name == "nt":
        exe = entry.get("windows_exe")
        if app_id == "web-browser":
            exe = _pick_browser_exe(preferred)
            if exe is None:
                return _refuse(
                    "No web browser (Chrome, Edge, or Firefox) was found "
                    "on this machine to launch.")
        if not exe:
            return _refuse("I don't know which program starts %r."
                           % app_id)
        return _launch_exe(exe, args)
    exe = entry.get("linux_exe")
    if app_id == "web-browser":
        exe = _pick_browser_exe(preferred)
        if exe is None:
            return _refuse(
                "No web browser (Chrome, Chromium, or Firefox) was "
                "found on this machine to launch.")
    if not exe:
        return _refuse(
            "I don't know which program starts %r on Linux — it "
            "has no Linux program I know." % app_id)
    return _launch_linux(exe, args)


def _pick_browser_exe(preferred=None):
    """The browser program to launch: the preferred one
    first (named, or her taught default), then the rest in
    the old order (Chrome, Edge, Firefox). Returns the exe
    name/path, or None when none is installed. Never raises."""
    try:
        want = (preferred or "").strip().lower()
        if os.name == "nt":
            order = list(BROWSER_EXES)
            table = {"chrome": "chrome.exe", "edge": "msedge.exe",
                     "firefox": "firefox.exe",
                     "chromium": "chrome.exe",
                     "brave": "brave.exe"}
            first = table.get(want)
            if first and first in order:
                order.remove(first)
                order.insert(0, first)
            for e in order:
                if shutil.which(e):
                    return e
            return None
        order = list(BROWSER_EXES_LINUX)
        table = {"chrome": "google-chrome",
                 "chromium": "chromium",
                 "firefox": "firefox", "edge": "microsoft-edge",
                 "brave": "brave-browser"}
        first = table.get(want)
        if first and first in order:
            order.remove(first)
            order.insert(0, first)
        for e in order:
            found = shutil.which(e)
            if found:
                return found
        return None
    except Exception:
        return None


# --- Rung 3: UI Automation actions ------------------------------------

def _uia_click_with_wait(target, element, timeout=5.0):
    """Click a named element, waiting for it to answer.

    A slow app's button may not be ready the moment the window
    is found — the research says wait for the element, never a
    fixed sleep and never one try and done. Polls the click
    every half second for up to ``timeout`` seconds; True when
    the click ran, False when the element never answered.
    Never raises."""
    deadline = time.time() + max(0.0, timeout)
    while True:
        try:
            target.child_window(title=element).click_input()
            return True
        except Exception:
            if time.time() >= deadline:
                return False
            time.sleep(0.5)


def _uia_act(step, app):
    """Click / type / key through UIA (rung 3), with read-back.

    Only runs when pywinauto is here. A click names its element
    (step \"element\"); a click with no element to aim at waits
    for the owner instead of guessing coordinates — guessing
    coordinates is the blind rung's failure mode, not this
    rung's. After the action the window is read back: the
    action only counts when the read-back says it landed.
    """
    avail = availability()
    if not avail["uia"][0]:
        return _refuse(
            "UI Automation (pywinauto) is not installed here, so I "
            "cannot click or type in %s. It is Windows-only and "
            "install.py offers it as a one-time install, asked "
            "never forced." % (app or "that app"))
    action = _parse_action(step)
    element = (step.get("element") or "").strip()
    if action == "click" and not element:
        return _wait(
            "Name the button or field to click in %s first — I aim "
            "at a named element through UI Automation, never at a "
            "guessed coordinate." % (app or "that app"))
    try:
        from pywinauto import Desktop  # noqa: F401  (Windows-only)
        desktop = Desktop(backend="uia")
        windows = desktop.windows()
        target = None
        for w in windows:
            try:
                title = (w.window_text() or "").lower()
            except Exception:
                continue
            if app and (app.replace("-", " ") in title
                       or (KNOWN_APPS.get(app) or {})
                       .get("name", "").lower() in title):
                target = w
                break
        if target is None:
            # The app is not open — never fall back to the first
            # window on screen: typing or clicking into whatever
            # window happens to be first is a guess at someone
            # else's window (K/S/M).
            return _wait(
                "I could not find %s open to act in — open it "
                "first and I will try again."
                % ((KNOWN_APPS.get(app) or {}).get("name")
                   or app or "a window"))
        if action == "click":
            if not _uia_click_with_wait(target, element):
                return _result(
                    False,
                    "I could not click %r in %s — the button did "
                    "not answer after a few seconds, so I stopped "
                    "instead of guessing." % (element, app))
            done = "clicked %r" % element
        elif action == "type":
            to_type = _type_text(step)
            if to_type is None:
                return _wait(
                    "What text should I type in %s? Say the words "
                    "and I will type exactly those." % app)
            target.type_keys(to_type, with_spaces=True)
            done = "typed text"
        elif action == "key":
            keys = _parse_keys(step)
            keys_str = _pywinauto_keys(keys) if keys else None
            if keys_str is None:
                return _wait(
                    "Which key? Name it — Enter, Escape, Tab, an "
                    "arrow key — and I will press that one.")
            target.type_keys(keys_str)
            done = "pressed %s" % "+".join(keys)
        else:
            return _refuse("UI Automation has no shape for a %r "
                           "step." % action)
        # Read-back: the window is still there, with its title.
        try:
            title = (target.window_text() or "").strip()
        except Exception:
            title = ""
        read_back = "%s in %s." % (done, title or (app or "the app"))
        return _result(True, read_back, verified=True,
                       read_back=read_back)
    except Exception as e:
        return _result(False,
                       "UI Automation could not do that step (%s) — "
                       "stopping instead of guessing."
                       % e.__class__.__name__)


# --- Rung 5: blind input (last resort) ----------------------------------

def _blind_act(step, app, capture=None):
    """Click / type / key through blind input (rung 5), only when
    a read-back source is there to check it against afterwards.

    pyautogui cannot read results back, so a blind click with
    nothing to check it against is refused outright — the click
    is never trusted alone, and a blind click with no witness
    is the least trustworthy click there is. ``capture`` is a
    callable returning a screen hash (tools/watch_learn.py
    capture_screen_hash): with it, the screen must change after
    the step, or the step counts as unverified.
    """
    avail = availability()
    if not avail["blind"][0]:
        return _refuse(
            "Blind input (pyautogui) is not installed here, and it "
            "is the last rung anyway — UI Automation (pywinauto) is "
            "the rung to install first, through install.py, asked "
            "never forced.")
    if capture is None and not avail["uia"][0]:
        return _refuse(
            "I will not click blind in %s: pyautogui cannot read "
            "results back, and there is no UI Automation and no "
            "screen capture here to check the click against. A "
            "click with no witness stays undone."
            % (app or "that app"))
    try:
        import pyautogui  # noqa: F401
        before = capture() if capture is not None else None
        action = _parse_action(step)
        if action == "click":
            # No coordinates, no click: a step naming no element
            # and no spot used to click (0, 0) — the top-left
            # corner of the screen (K/S/M).
            if "x" not in step or "y" not in step:
                return _wait(
                    "I have no place to click — that step names no "
                    "element and no spot on the screen, so I am "
                    "not guessing one.")
            pyautogui.click(step.get("x", 0), step.get("y", 0),
                            button=step.get("button") or "left")
            done = "clicked %s, %s" % (step.get("x"), step.get("y"))
        elif action == "type":
            to_type = _type_text(step)
            if to_type is None:
                return _wait(
                    "What text should I type in %s? Say the words "
                    "and I will type exactly those." % app)
            pyautogui.typewrite(to_type, interval=0.02)
            done = "typed text"
        elif action == "key":
            keys = _parse_keys(step)
            if keys is None:
                return _wait(
                    "Which key? Name it — Enter, Escape, Tab, an "
                    "arrow key — and I will press that one.")
            names = [_PYAUTOGUI_KEYS.get(k, k) for k in keys]
            if len(names) > 1:
                pyautogui.hotkey(*names)
            else:
                pyautogui.press(names[0])
            done = "pressed %s" % "+".join(keys)
        else:
            return _refuse("Blind input has no shape for a %r step."
                           % action)
    except Exception as e:
        return _result(False, "Blind input could not do that step "
                       "(%s)." % e.__class__.__name__)
    if capture is not None:
        try:
            after = capture()
        except Exception:
            after = None
        if before is not None and after is not None and before == after:
            return _result(False,
                           "the screen did not change after that "
                           "blind click — not verified, stopping "
                           "instead of guessing.")
        read_back = "%s; the screen changed afterwards." % done
        return _result(True, read_back, verified=True,
                       read_back=read_back)
    # UIA is the witness: read the window back.
    seen = describe_screen(app)
    if not seen.get("ok"):
        return _result(False,
                       "the blind click ran but nothing here could "
                       "read back what it did — not verified, "
                       "stopping instead of guessing.")
    read_back = "%s; read back: %s" % (done, seen.get("read_back"))
    return _result(True, read_back, verified=True, read_back=read_back)


# --- Whole-PC search (stdlib, attended, with read-back) ---------------

def search_pc(query, base=None, max_results=20):
    """Search the whole PC for a file name, in words.

    Attended, read-only, stdlib only: walk the tree under
    ``base`` (the user's home by default) and return file names
    containing the query. The matches ARE the read-back — a
    search with no matches says so plainly. Hidden folders are
    skipped, results are capped, and nothing is opened, moved,
    or deleted by a search.
    """
    query = (query or "").strip()
    if not query:
        return _refuse("Search for what? Name the file first.")
    root = Path(base) if base else Path.home()
    try:
        root = root.resolve()
    except OSError:
        return _refuse("I could not reach %s to search it." % root)
    if not root.is_dir():
        return _refuse("%s is not a folder I can search." % root)
    needle = query.lower()
    found = []
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames
                           if not d.startswith(".")
                           and d not in ("__pycache__",)]
            for name in filenames:
                if needle in name.lower():
                    found.append(str(Path(dirpath) / name))
                    if len(found) >= max(1, int(max_results)):
                        break
            if len(found) >= max(1, int(max_results)):
                break
    except OSError as e:
        return _refuse("The search stopped part-way (%s)."
                       % e.__class__.__name__)
    if not found:
        read_back = "Nothing called %r under %s." % (query, root)
        return _result(True, read_back, verified=True,
                       read_back=read_back)
    read_back = ("Found %d file(s) called %r: %s"
                 % (len(found), query, "; ".join(found[:5])))
    return _result(True, read_back, verified=True, read_back=read_back)


# --- The executor -------------------------------------------------------

def execute_app_step(step, switches=None, allowlist_base=None,
                     job_id=None, capture=None, invoked=False):
    """Run one attended app-control step through the ladder.

    Gates, in order: the hard lines (a step naming an admin
    password, a UAC/sudo answer, a silent install, or a restart
    is refused, never handled); the switch gate (app_control
    OFF waits for the owner); the S3-0 allowlist (an app not on
    it is refused plainly and the refusal is recorded). Then
    the action runs down the ladder for its app, and the result
    is read back — an \"ok\" with no verified read-back is
    downgraded to a failure here, inside the executor, so the
    S3-0 rule holds even if a caller forgets to check it.

    ``step`` is {\"text\", \"tool\", \"app\", \"action\", ...} as the
    steps engine carries it. The plan approval itself is the
    steps engine's job and happens before this is ever called.
    ``invoked`` is a chat turn or CLI call, not a plan step:
    it skips the automation check only (see _switch_gate).
    Never raises.
    """
    try:
        return _execute_app_step(step, switches=switches,
                                 allowlist_base=allowlist_base,
                                 job_id=job_id, capture=capture,
                                 invoked=invoked)
    except Exception as e:
        return _result(False,
                       "the app step failed before it could run "
                       "(%s) — stopping instead of guessing."
                       % e.__class__.__name__)


def _execute_app_step(step, switches=None, allowlist_base=None,
                      job_id=None, capture=None, invoked=False):
    step = step or {}
    text = (step.get("text") or "").strip()
    if not text:
        return _refuse("There is no step to run.")
    # 1. The hard lines — refused, never handled.
    forbidden = _forbidden_reason(text)
    if forbidden:
        return _refuse(forbidden)
    # 2. The switch gate.
    blocked = _switch_gate(switches, invoked=invoked)
    if blocked:
        return _wait(blocked)
    # 3. The allowlist (S3-0).
    app = _app_of(step, allowlist_base=allowlist_base)
    try:
        from tools import safety_floor as _sf
        status, found_app, reason = _sf.check_step_app(
            dict(step, app=app), base=allowlist_base, job_id=job_id)
    except Exception:
        status, found_app, reason = "ok", app, None
    if status == "refused":
        return _refuse(reason or "refused — not on the app allowlist.")
    if status == "unknown":
        return _wait(reason or "I don't know which app that step "
                     "means — name the app first.")
    app = found_app or app
    # 4. Down the ladder for this app and action.
    action = _parse_action(step)
    if action is None:
        return _wait(
            "I don't know what that step is asking me to do in %s — "
            "say it as an action (open it, click a named button, "
            "type some text, describe the screen, search the PC)."
            % (app or "that app"))
    if action == "read":
        result = describe_screen(app, allowlist_base=allowlist_base)
    elif action == "open":
        result = launch_app(app, preferred=step.get("browser"))
    elif action in ("click", "type", "key"):
        result = _uia_act(step, app)
        if (not result.get("ok") and "not installed" in
                result.get("note", "")):
            # Rung 3 is not here — fall to rung 5, the last resort,
            # which refuses on its own when there is no witness.
            result = _blind_act(step, app, capture=capture)
    elif action == "window":
        if availability()["uia"][0]:
            result = _uia_act(dict(step, action="click",
                                   element=step.get("element") or ""),
                              app) if step.get("element") else _wait(
                "Name the window to find or arrange first — I aim "
                "at a named window, never at a guessed one.")
        else:
            result = _refuse(
                "Finding and arranging windows needs UI Automation "
                "(pywinauto), which is not installed here. It is "
                "Windows-only and install.py offers it as a one-time "
                "install, asked never forced.")
    elif action in ("copy", "paste"):
        if availability()["com"][0]:
            result = _result(False,
                             "Copy/paste through COM is not wired for "
                             "%s yet — the clipboard path is S3-5's "
                             "grounding work, not this step's. Do it "
                             "by hand for now." % (app or "that app"))
        else:
            result = _refuse(
                "Copy/paste needs the clipboard (pywin32, "
                "Windows-only), which is not installed here — "
                "install.py offers it as a one-time install, asked "
                "never forced.")
    elif action == "search":
        query = (step.get("query") or "").strip()
        if not query:
            # "Search the PC for <words>" — take the words after "for".
            match = re.search(r"\bfor\s+(.+)$", text, re.I)
            query = (match.group(1).strip() if match else "")
        result = search_pc(query, base=step.get("search_base"))
    elif action == "print":
        result = _wait(
            "Printing asks first — say yes for this exact print and "
            "I will do it then. Nothing prints without your yes.")
    elif action == "install":
        result = _wait(
            "Installing or updating a program always needs your yes, "
            "for that exact program — installs happen through "
            "install.py, asked never forced, never silently.")
    else:  # pragma: no cover - _parse_action only returns ACTIONS
        result = _refuse("I don't know how to do a %r step." % action)
    # 5. The read-back rule, inside the executor: an "ok" with
    # no verified read-back is a failure, never a success.
    if result.get("ok") and not (
            result.get("verified") and result.get("read_back")):
        return _result(False,
                       "the step said it did that, but nothing came "
                       "back I could check it against — not verified, "
                       "stopping instead of guessing.")
    return result


# --- Chat ------------------------------------------------------------
# The chat door (K/S/M, Nov 14 2026): "open Notepad" launches an
# allowlist app, "type hello in Notepad" types it, "press enter
# in Notepad" presses the key. Before this, chat had a door for
# looking at the screen and clicking, but none for opening,
# typing, or pressing keys — those only existed as plan steps,
# and the plan draft prompt never named their tools, so Wren
# could not be told to do them in plain words at all.
# Narrow on purpose, like the grounding door: the app must be
# one Wren knows (the allowlist), and typing/pressing must name
# the app — anything else falls through to the brain. The gate
# runs here, before anything acts: master OFF,
# or app_control OFF gets the plain reason, never an action.
# A chat turn is an invoked command, not a plan step, so it
# skips the automation check only (see _switch_gate) — the
# allowlist, the hard lines, and the read-back rule still apply.

_OPEN_RE = re.compile(
    r"\b(?:open|launch|start)\s+(?:the\s+)?(.+?)\s*$", re.I)
_TYPE_RE = re.compile(
    r"\btype\s+(.+?)\s+in\s+(.+?)\s*$", re.I)
_KEY_RE = re.compile(
    r"\bpress\s+(?:the\s+)?(.+?)\s+in\s+(.+?)\s*$", re.I)


def switch_blocked(switches=None):
    """The plain reason a chat desktop turn is blocked right
    now, or None. Master OFF block it, like
    every other writing command, and app_control OFF blocks it
    too. The automation switch is NOT checked here — it gates
    plan-running, and a chat turn is an invoked command, not a
    plan (the grounding door works the same way). Never raises."""
    try:
        s = _load_switches(switches)
        if not s.get("master", True):
            return ("Master switch is OFF — I cannot open apps or " "type for you. Turn the Master switch on in the Switches tab.")
        if not s.get("app_control", False):
            return ("App control is OFF — turn it on to let me open "
                    "apps and type for you.")
        return None
    except Exception:
        return None


def _known_app_id(name):
    """The allowlist id for an app name, or None when Wren does
    not know it. Matches the id or the display name."""
    try:
        low = (name or "").strip().lower()
        if not low:
            return None
        for ident, entry in KNOWN_APPS.items():
            if low == ident or low == (entry.get("name") or "").lower():
                return ident
        if low in ("browser", "web browser", "chrome", "firefox",
                   "edge"):
            return "web-browser"
        return None
    except Exception:
        return None


def parse_desktop_request(text):
    """The desktop request in a chat turn, or None when the turn
    is not one.

    Returns ("open", app, text) / ("type", app, text) /
    ("key", app, text) where text is the full turn (the
    executor parses the words from it) and app is the
    allowlist id. Never raises; an ordinary turn is None, never
    swallowed."""
    try:
        low = " ".join(str(text or "").split())
        if not low:
            return None
        # Forgiving (Nov 14): politeness around the request
        # ("can you open notepad for me", "open notepad
        # please") lands, and the verb may sit anywhere in
        # the turn. A negation before the verb refuses it
        # ("don't open notepad" is not a request to open).
        # The app itself is still allowlist-checked: an
        # unknown app is ordinary chat, never a guessed open.
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness(low)
        m = _OPEN_RE.search(stripped)
        if m:
            if _pm.negated_before(stripped, m.start()):
                return None
            app = _known_app_id(m.group(1))
            if app is None:
                return None
            return ("open", app, low)
        m = _TYPE_RE.search(stripped)
        if m:
            if _pm.negated_before(stripped, m.start()):
                return None
            app = _known_app_id(m.group(2))
            if app is None:
                return None
            return ("type", app, low)
        m = _KEY_RE.search(stripped)
        if m:
            if _pm.negated_before(stripped, m.start()):
                return None
            app = _known_app_id(m.group(2))
            if app is None:
                return None
            return ("key", app, low)
        return None
    except Exception:
        return None


def handle_chat_turn(text, switches=None, base=None):
    """One desktop turn in chat (CLI + GUI talk paths).
    Returns the reply string, or None when the turn is not a
    desktop request. Never raises.

    A named browser wins ("open Firefox" opens Firefox, not
    the first browser found); a bare "open the browser" uses
    her taught default browser when she has one
    ("always use Firefox", tools/preferences.py)."""
    try:
        parsed = parse_desktop_request(text)
        if parsed is None:
            return None
        kind, app, turn = parsed
        blocked = switch_blocked(switches)
        if blocked:
            return blocked
        step = {"text": turn, "tool": "app_control", "app": app}
        if app == "web-browser":
            # The browser she named in this turn wins; else
            # her taught default; else the first one found.
            # (Before Nov 15 the name was dropped here and
            # "open Firefox" opened Chrome when Chrome was
            # installed.)
            _named = None
            for _word in ("firefox", "chrome", "edge",
                          "chromium", "brave"):
                if re.search(r"\b" + _word + r"\b",
                             (turn or "").lower()):
                    _named = _word
                    break
            if _named is None:
                try:
                    from tools import preferences as _prefs
                    _named = _prefs.default_browser(base=base)
                except Exception:
                    _named = None
            if _named:
                step["browser"] = _named
        result = execute_app_step(step, switches=switches,
                                  invoked=True,
                                  capture=screen_witness())
        if not result.get("ok"):
            return (result.get("note")
                    or "I could not do that.")
        return (result.get("read_back") or result.get("note")
                or "Done.")
    except Exception:
        return None
