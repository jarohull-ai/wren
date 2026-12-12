"""Standing likes and defaults (Nov 15, 2026) — the
owner's stated preferences, stored as data and consulted
where the action happens, so she never re-explains them.

What lives here (self/preferences.json, plain JSON the
owner can read and edit by hand):
- defaults.browser: "firefox" / "chrome" / "edge" — the
  browser a generic "open the browser" opens, and the
  fallback when no browser is named. An explicitly named
  browser always wins over the default.
- defaults.search_site: the site "look it up" means —
  handed to the brain in its prompt (the search door does
  not site-scope queries; the brain opens the site).
- defaults.later_minutes: what "later" means for her,
  when she has taught it ("later means 2 hours") —
  otherwise "later" still asks, never guessed.
- likes: free-form "I like X" rows, kept so the brain's
  prompt can say them plainly.

Taught in plain words ("always use Firefox", "my
favourite browser is Firefox", "when I say look it up,
use this site", "later means 2 hours"), listed with
"what are my preferences", forgotten with "stop always
using Firefox" / "forget my browser preference".

The brain half: preferences_block() returns the lines
the talk path injects into the brain's prompt, so a
preference reaches turns no door claims ("look it up")
too. The action half: default_browser() is consulted by
the desktop/browser launch paths.

Stdlib only. Never raises.
"""

import json
import re
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
PREFS_FILE = SELF_DIR / "preferences.json"

_BROWSERS = ("firefox", "chrome", "edge", "chromium", "brave")
_BROWSER_WORDS = ("browser",)

_ALWAYS_BROWSER_RE = re.compile(
    r"^always\s+use\s+(firefox|chrome|edge|chromium|brave)"
    r"(?:\s+(?:from now on|as my browser|for browsing))?\s*$",
    re.I)
_FAV_BROWSER_RE = re.compile(
    r"^(?:my\s+)?(?:favourite|favorite|preferred)\s+browser\s+is\s+"
    r"(firefox|chrome|edge|chromium|brave)\s*$", re.I)
_LIKE_BROWSER_RE = re.compile(
    r"^i\s+like\s+(firefox|chrome|edge|chromium|brave)\s*$", re.I)
_LOOK_UP_SITE_RE = re.compile(
    r"^when i say\s+look (?:it )?up,?\s+use\s+(.+?)\s*$", re.I)
_LATER_RE = re.compile(
    r"^later\s+means\s+(.+?)\s*$", re.I)
_LIST_PHRASES = (
    "what are my preferences",
    "list my preferences",
    "show my preferences",
    "what do i like",
)
_FORGET_BROWSER_RE = re.compile(
    r"^(?:stop\s+always\s+using|forget\s+(?:my\s+)?browser"
    r"\s+preference|forget\s+that\s+(?:i\s+)?always\s+use)"
    r"(?:\s+(firefox|chrome|edge|chromium|brave))?\s*$", re.I)
_FORGET_SITE_RE = re.compile(
    r"^forget\s+(?:my\s+)?(?:look-up|lookup|search)\s+site\s*$",
    re.I)


def _path(base=None):
    if base:
        return Path(base) / "self" / "preferences.json"
    return PREFS_FILE


def _blank():
    return {"defaults": {}, "likes": []}


def load_prefs(base=None):
    """The preferences dict; blank when the file is missing
    or corrupt. Never raises."""
    try:
        data = json.loads(_path(base).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return _blank()
        out = _blank()
        if isinstance(data.get("defaults"), dict):
            out["defaults"] = dict(data["defaults"])
        if isinstance(data.get("likes"), list):
            out["likes"] = [str(x) for x in data["likes"]]
        return out
    except Exception:
        return _blank()


def _save(prefs, base=None):
    try:
        p = _path(base)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(prefs, indent=2),
                       encoding="utf-8")
        tmp.replace(p)
        return True
    except Exception:
        return False


def default_browser(base=None):
    """The owner's default browser name, or None. Never
    raises."""
    try:
        b = load_prefs(base=base)["defaults"].get("browser")
        return b if b in _BROWSERS else None
    except Exception:
        return None


def default_search_site(base=None):
    """The site "look it up" means, or None. Never raises."""
    try:
        s = load_prefs(base=base)["defaults"].get("search_site")
        return s or None
    except Exception:
        return None


def default_later_minutes(base=None):
    """What "later" means for her in minutes, or None when
    she has not taught it. Never raises."""
    try:
        m = load_prefs(base=base)["defaults"].get("later_minutes")
        return int(m) if m else None
    except Exception:
        return None


def set_default(key, value, base=None):
    """Store one default. Returns True. Never raises."""
    try:
        prefs = load_prefs(base=base)
        if value is None:
            prefs["defaults"].pop(key, None)
        else:
            prefs["defaults"][key] = value
        return _save(prefs, base=base)
    except Exception:
        return False


def preferences_block(base=None):
    """The lines for the brain's prompt, or "" when she has
    taught nothing. Plain words, so the brain can say when
    one is in play. Never raises."""
    try:
        prefs = load_prefs(base=base)
        lines = []
        d = prefs.get("defaults") or {}
        if d.get("browser"):
            lines.append("The owner always uses %s as the "
                         "browser — open that one when they say "
                         "'the browser'." % d["browser"])
        if d.get("search_site"):
            lines.append("When the owner says 'look it up', "
                         "they mean use %s." % d["search_site"])
        if d.get("later_minutes"):
            lines.append("When the owner says 'later', they "
                         "mean in about %d minutes."
                         % int(d["later_minutes"]))
        for like in prefs.get("likes") or []:
            lines.append("The owner likes %s." % like)
        return "\n".join(lines)
    except Exception:
        return ""


def handle_chat_turn(text, base=None):
    """The preferences teaching door. Returns the reply, or
    None when the turn is not a preference turn. A taught
    preference is echoed back, so she can correct it.
    Never raises."""
    try:
        from tools import phrase_match as _pm
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        if _pm.match_exact(text, _LIST_PHRASES):
            prefs = load_prefs(base=base)
            d = prefs.get("defaults") or {}
            likes = prefs.get("likes") or []
            if not d and not likes:
                return ("You haven't taught me any preferences "
                        "yet — say \"always use Firefox\" or "
                        "\"when I say look it up, use this site\" "
                        "and I'll remember it.")
            lines = ["What you've taught me to remember:"]
            if d.get("browser"):
                lines.append("- always use %s as the browser"
                             % d["browser"])
            if d.get("search_site"):
                lines.append("- 'look it up' means use %s"
                             % d["search_site"])
            if d.get("later_minutes"):
                lines.append("- 'later' means in about %d minutes"
                             % int(d["later_minutes"]))
            for like in likes:
                lines.append("- you like %s" % like)
            return "\n".join(lines)
        m = _FORGET_BROWSER_RE.match(stripped)
        if m:
            set_default("browser", None, base=base)
            return ("Okay — no default browser any more. I'll "
                    "open whichever browser is first when you "
                    "say 'the browser'.")
        if _FORGET_SITE_RE.match(stripped):
            set_default("search_site", None, base=base)
            return ("Okay — 'look it up' doesn't mean a "
                    "particular site any more.")
        m = _ALWAYS_BROWSER_RE.match(stripped) or \
            _FAV_BROWSER_RE.match(stripped) or \
            _LIKE_BROWSER_RE.match(stripped)
        if m:
            browser = m.group(1).lower()
            set_default("browser", browser, base=base)
            return ("Got it — I'll always use %s when you say "
                    "'the browser'. Say 'stop always using' if "
                    "you change your mind." % browser)
        m = _LOOK_UP_SITE_RE.match(stripped)
        if m:
            site = m.group(1).strip().strip("\"'")
            if site:
                set_default("search_site", site, base=base)
                return ("Got it — when you say 'look it up', "
                        "I'll use %s." % site)
            return None
        m = _LATER_RE.match(stripped)
        if m:
            from tools import proactive_state as _ps
            until = _ps.parse_duration(m.group(1))
            if until is not None:
                import time as _time
                minutes = max(
                    1, int(round((until - _time.time()) / 60.0)))
                set_default("later_minutes", minutes, base=base)
                return ("Got it — when you say 'later', I'll "
                        "take it to mean in about %d minutes."
                        % minutes)
            return None
        return None
    except Exception:
        return None
