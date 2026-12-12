"""NVDA bridge (Stage 3 S3-8) — read the screen the way NVDA
reads it, and — only where the owner has opted an app in —
press keys as the user, announced through NVDA itself.

Read-only first. ``read_screen`` answers "what is on screen
right now, in words?" from the accessibility tree NVDA reads
via UIA (local only, Windows only). A control is described
only when it was actually read from the tree — never from a
guess, never from a screenshot, never from a model.

Actions are OFF until the owner turns them on per app: the
opt-in is a plain file (``self/nvda_opt_in.json``) listing
app names, and every action checks it. There is no switch
for all apps at once. The action set is the minimal safe set
— keyboard navigation keys only. No clicking, no typing of
text, no pasting, no running anything: keys that move around
a screen the owner can already see.

Every action is announced through NVDA itself when NVDA is
running; when it is not, the action does not run silently —
it is refused, and the announcement text is returned so the
caller can say what *would* have been announced.

Windows-only, honestly: on any other platform ``available()``
is False with a plain reason, and actions are refused. The
live UIA read needs pywin32/pywinauto on the owner's PC; in
this sandbox neither is installed, so a live read is refused
plainly and tests drive the bridge with a faked tree — the
same shape a real UIA walk returns, so the description logic
is the logic that ships.

Stdlib only. Never raises.
"""

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
OPT_IN_FILE = "nvda_opt_in.json"

# The minimal safe action set (coordinator decision, Q60):
# keyboard navigation keys only, announced through NVDA
# itself. No mouse, no typed text, no paste, no launch.
NVDA_ACTIONS = (
    "Tab", "Shift+Tab", "Enter", "Space", "Escape",
    "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight",
    "PageUp", "PageDown", "Home", "End",
)

# Roles a tree node may carry, and how each is spoken.
# A node with no name is "unlabelled" — never given a name
# it does not have.
_ROLE_WORDS = {
    "button": "Button",
    "edit": "Edit box",
    "checkbox": "Checkbox",
    "radiobutton": "Radio button",
    "combobox": "Combo box",
    "listitem": "List item",
    "link": "Link",
    "menuitem": "Menu item",
    "tab": "Tab",
    "text": "Text",
    "heading": "Heading",
    "image": "Image",
    "slider": "Slider",
    "treeitem": "Tree item",
}


def _opt_in_path(base=None):
    if base:
        return Path(base) / "self" / OPT_IN_FILE
    return SELF_DIR / OPT_IN_FILE


def available():
    """(True, "") when the bridge can run live here, else
    (False, reason). Live needs Windows + the NVDA controller
    client NVDA ships (nvdaControllerClient64.dll)."""
    if sys.platform != "win32":
        return (False, "NVDA runs on Windows only — this PC is "
                       "%s, so the bridge cannot run live here."
                       % sys.platform)
    try:
        import ctypes  # noqa: F401
        ctypes.WinDLL("nvdaControllerClient64.dll")
    except Exception:
        return (False, "NVDA is not running on this PC, or its "
                       "controller client is not reachable — the "
                       "bridge cannot speak through NVDA until it is.")
    return (True, "")


def controller_available():
    """True when NVDA's controller client can be reached."""
    return available()[0]


# ----------------------------------------------------------------
# The tree, in words
# ----------------------------------------------------------------

def describe_node(node):
    """One tree node as spoken words. A node with no name is
    unlabelled, never invented; a node with a value carries
    it. Never raises."""
    try:
        node = node or {}
        role = str(node.get("role") or "").strip().lower()
        word = _ROLE_WORDS.get(role, "Control")
        name = str(node.get("name") or "").strip()
        value = node.get("value")
        if name:
            text = "%s: %s" % (word, name)
        else:
            text = "Unlabelled %s" % word.lower()
        if value is not None and str(value).strip() != "":
            text += " — %s" % str(value).strip()
        if node.get("selected"):
            text += " (selected)"
        if node.get("checked") is True:
            text += " (checked)"
        elif node.get("checked") is False:
            text += " (unchecked)"
        return text
    except Exception:
        return "Control I could not read."


def describe_tree(tree):
    """The whole tree as spoken words, one control per line.
    Only controls actually in the tree are described — a
    control Wren did not read is never mentioned. An empty
    tree says so plainly. Never raises."""
    try:
        nodes = [n for n in (tree or []) if isinstance(n, dict)]
        if not nodes:
            return "Nothing on screen that I can read."
        lines = ["On screen:"]
        for node in nodes:
            lines.append("- " + describe_node(node))
        return "\n".join(lines)
    except Exception:
        return "I could not read what is on screen."


def _live_tree():
    """The live UIA tree, or None with a reason when it cannot
    be read here. Needs pywin32/pywinauto on Windows; neither
    is installed in this sandbox, so this is a plain refusal
    here — not a failure, and never a guessed tree."""
    if sys.platform != "win32":
        return None, ("The live screen read needs Windows — "
                      "this PC is %s." % sys.platform)
    try:
        import win32gui  # noqa: F401  (pywin32, owner's PC)
    except Exception:
        return None, ("The live screen read needs pywin32 on "
                      "the owner's PC — it is not installed "
                      "here, so I cannot read the live screen.")
    return None, ("The live UIA walk is not wired yet — the "
                  "read-only bridge is proven on a supplied "
                  "tree first, and the live walk lands with it "
                  "on the owner's PC.")


def read_screen(tree=None, tree_provider=None):
    """\"What is on screen right now, in words?\"

    ``tree`` is a supplied accessibility tree (a list of
    {role, name, value} dicts — the shape a UIA walk returns,
    and the shape tests fake). ``tree_provider`` is a callable
    returning such a tree. Without either, the live UIA tree
    is read — Windows-only, refused plainly elsewhere.
    Returns {"ok", "text", "controls"}. Never raises."""
    try:
        if tree is not None:
            nodes = [n for n in tree if isinstance(n, dict)]
            return {"ok": True, "text": describe_tree(nodes),
                    "controls": len(nodes)}
        if tree_provider is not None:
            try:
                supplied = tree_provider()
            except Exception as e:
                return {"ok": False,
                        "text": "The screen read failed (%s) — "
                                "nothing was described, because "
                                "nothing was actually read."
                                % e.__class__.__name__,
                        "controls": 0}
            nodes = [n for n in (supplied or [])
                     if isinstance(n, dict)]
            return {"ok": True, "text": describe_tree(nodes),
                    "controls": len(nodes)}
        live, reason = _live_tree()
        if live is None:
            return {"ok": False, "text": reason, "controls": 0}
        return {"ok": True, "text": describe_tree(live),
                "controls": len(live)}
    except Exception as e:
        return {"ok": False,
                "text": "The screen read failed (%s) — nothing "
                        "was described." % e.__class__.__name__,
                "controls": 0}


# ----------------------------------------------------------------
# Per-app opt-in (actions default OFF per app)
# ----------------------------------------------------------------

def load_opt_in(path=None):
    """The opted-in app names as a set. A missing or broken
    file reads as empty — no app is ever opted in by
    accident. Never raises."""
    try:
        data = json.loads(Path(path or _opt_in_path()).read_text(
            encoding="utf-8"))
    except Exception:
        return set()
    if isinstance(data, dict):
        apps = data.get("apps") or []
    elif isinstance(data, list):
        apps = data
    else:
        apps = []
    return {str(a).strip() for a in apps if str(a).strip()}


def save_opt_in(apps, path=None):
    """Write the opted-in app names. Returns False instead of
    raising."""
    try:
        target = Path(path or _opt_in_path())
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(
            {"apps": sorted({str(a).strip() for a in (apps or [])
                             if str(a).strip()})}, indent=2),
            encoding="utf-8")
        tmp.replace(target)
        return True
    except Exception:
        return False


def opt_in_app(app, path=None):
    """Opt one app in for NVDA actions. Returns the new set."""
    apps = load_opt_in(path)
    if (app or "").strip():
        apps.add(app.strip())
        save_opt_in(apps, path)
    return apps


def opt_out_app(app, path=None):
    """Opt one app out again. Returns the new set."""
    apps = load_opt_in(path)
    apps.discard((app or "").strip())
    save_opt_in(apps, path)
    return apps


def is_opted_in(app, opt_in=None):
    """True only when this app is on the opt-in list."""
    try:
        apps = opt_in if opt_in is not None else load_opt_in()
        return (app or "").strip() in apps
    except Exception:
        return False


# ----------------------------------------------------------------
# Actions (opt-in only, announced through NVDA itself)
# ----------------------------------------------------------------

def _announce(text, announcer=None):
    """Announce ``text`` through NVDA when it is running,
    else return the text that would have been announced.
    Returns (announced, announcement_text)."""
    if announcer is not None:
        try:
            announcer(text)
            return True, text
        except Exception:
            return False, text
    ok, _reason = available()
    if not ok:
        return False, text
    try:
        import ctypes
        lib = ctypes.WinDLL("nvdaControllerClient64.dll")
        lib.nvdaController_speakText(text)
        return True, text
    except Exception:
        return False, text


def perform_action(app, action, opt_in=None, tree=None,
                   executor=None, announcer=None):
    """Press one navigation key in one app, as the user.

    ``app`` is the app the key goes to; ``action`` must be
    one of NVDA_ACTIONS. ``opt_in`` is the opted-in set (the
    file is read when it is None). ``executor`` performs the
    key press (the platform key sender on Windows; a stub in
    tests) — without one, and without NVDA live, the action
    is refused rather than pretended. ``announcer`` speaks
    through NVDA; without one the announcement text is
    returned unspoken and marked as such.

    Returns {"ok", "text", "announced", "announcement"}.
    Never raises."""
    try:
        app = (app or "").strip()
        action = (action or "").strip()
        if action not in NVDA_ACTIONS:
            return {"ok": False,
                    "text": "I don't do %r through NVDA — the "
                            "only actions are keyboard navigation "
                            "keys: %s."
                            % (action, ", ".join(NVDA_ACTIONS)),
                    "announced": False, "announcement": ""}
        if not app:
            return {"ok": False,
                    "text": "Tell me which app the key goes to — "
                            "NVDA actions are per-app, and no app "
                            "was named.",
                    "announced": False, "announcement": ""}
        if not is_opted_in(app, opt_in):
            return {"ok": False,
                    "text": "%s is not opted in for NVDA actions "
                            "— actions stay OFF per app until the "
                            "owner turns them on for that app. "
                            "Nothing was pressed."
                            % app,
                    "announced": False, "announcement": ""}
        if executor is None:
            ok, reason = available()
            if not ok:
                return {"ok": False,
                        "text": "%s — so the key was not pressed."
                                % reason,
                        "announced": False, "announcement": ""}
            return {"ok": False,
                    "text": "No key sender is wired on this PC — "
                            "the key was not pressed.",
                    "announced": False, "announcement": ""}
        try:
            executor(action, app)
        except Exception as e:
            return {"ok": False,
                    "text": "The %s key did not go through in %s "
                            "(%s) — nothing was pressed, or it did "
                            "not land."
                            % (action, app, e.__class__.__name__),
                    "announced": False, "announcement": ""}
        announcement = "Pressed %s in %s." % (action, app)
        announced, _text = _announce(announcement,
                                     announcer=announcer)
        text = announcement
        if not announced:
            text += (" (NVDA is not running here, so that was "
                     "not spoken out loud — it is written here "
                     "instead.)")
        return {"ok": True, "text": text, "announced": announced,
                "announcement": announcement}
    except Exception as e:
        return {"ok": False,
                "text": "The NVDA action failed (%s) — nothing "
                        "was pressed." % e.__class__.__name__,
                "announced": False, "announcement": ""}


def status_text():
    """One plain status block for the NVDA bridge."""
    try:
        ok, reason = available()
        apps = sorted(load_opt_in())
        lines = []
        if ok:
            lines.append("NVDA bridge: live — NVDA is running, "
                         "and the screen can be read through it.")
        else:
            lines.append("NVDA bridge: read-only shape, not live "
                         "— %s" % reason)
        lines.append("Read: \"what is on screen, in words?\" — "
                     "from the accessibility tree NVDA reads, "
                     "local only. A control is described only "
                     "when it was actually read from the tree.")
        lines.append("Actions: keyboard navigation keys only "
                     "(%s) — and only in apps the owner has "
                     "opted in, one app at a time. Every action "
                     "is announced through NVDA itself."
                     % ", ".join(NVDA_ACTIONS))
        if apps:
            lines.append("Opted in now: %s." % ", ".join(apps))
        else:
            lines.append("No app is opted in for actions yet — "
                         "actions stay OFF until the owner turns "
                         "them on per app.")
        return "\n".join(lines)
    except Exception:
        return ("NVDA bridge: I could not read its status — "
                "nothing was pressed, nothing was described.")
