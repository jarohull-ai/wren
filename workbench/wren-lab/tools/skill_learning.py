"""Skill learning for Wren PC (V15, #13) — find and install a
free tool.

When the owner asks for something Wren cannot do, it finds a
free tool, records the exact tool + source + install, and
installs it ONLY after the owner's explicit yes for THAT exact
tool. Paid or unknown-cost tools are refused, plainly. PC form:
pip packages and apt packages, run without a shell, with a
timeout, capturing output — never elevated, never silent sudo.

A request is a record in self/skill_requests.json: what the
owner asked for, the tool found, where it comes from, what it
costs, and whether the owner said yes. Installing without a
yes is impossible by construction: learn_skill() refuses when
the request is not confirmed.

Stdlib only. Never raises.
"""

import json
import re
import subprocess
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
REQUESTS_FILE = BASE / "self" / "skill_requests.json"

INSTALL_TIMEOUT_SECONDS = 300

# "how do I ..." / "I need a tool to ..." / "can you ...?" shapes
# that mean "I want a capability I do not have".
HOW_RE = re.compile(
    r"^\s*(?:how do i|how can i|how to|i need (?:a )?(?:tool|way|program)"
    r"|can you)\b(.+?)\s*\??\s*$", re.I)

FREE_SOURCES = ("pypi.org", "pip install", "apt", "github.com",
                "gitlab.com", "sourceforge.net", "free")


def _blank():
    return {"requests": []}


def _load(path=None):
    path = Path(path) if path else REQUESTS_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        if path.exists():
            # A corrupt requests file is kept aside, never wiped
            # by the next save: the old requests are preserved
            # and the owner is told, in plain words.
            from tools import safe_io
            kept = safe_io.quarantine_corrupt(path)
            print(safe_io.corrupt_note(path, kept))
        return _blank()
    if not isinstance(data, dict) or not isinstance(
            data.get("requests"), list):
        from tools import safe_io
        kept = safe_io.quarantine_corrupt(path)
        print(safe_io.corrupt_note(path, kept))
        return _blank()
    return data


def _save(data, path=None):
    path = Path(path) if path else REQUESTS_FILE
    tmp = path.with_suffix(".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def parse_skill_request(text):
    """The capability the owner is asking for, or None when the
    turn is not a skill request. Forgiving (Nov 14): politeness
    around the request ("please, how do I ...?") lands. The
    match stays start-anchored on purpose: the "can you" shape
    would swallow ordinary chat ("can you tell me about the
    fence") if it searched anywhere — and a "tell me about X"
    ask is chat about X, never a capability ask."""
    from tools import phrase_match as _pm
    stripped = _pm.strip_politeness_keep_case(text or "")
    m = HOW_RE.match(stripped)
    if not m:
        return None
    what = (m.group(1) or "").strip()
    if not what:
        return None
    low = what.lower()
    if low.startswith(("tell me about", "talk about", "tell me",
                       "talk to me about", "talk to me")):
        return None
    # Knowledge first (mis-routing fix, Nov 20): a "how to"
    # that asks the brain to TELL something it may know
    # ("how to cook eggs", "how do I boil an egg") is a
    # question, never a capability ask — the brain answers
    # from what it knows, and only if it does not know does
    # Wren offer to look it up / learn / be taught. A "how
    # to" that names a build or a computer task ("how do I
    # convert pdf to text") still parses, as before. A social
    # question ("will you be my friend?") is never a skill
    # request either — there is no tool to find for it.
    if _pm.is_knowledge_howto(stripped) or \
            _pm.is_social(stripped):
        return None
    return what


def _is_free_source(tool, source, cost):
    """Free means the cost says free and the source is a known
    free one. Unknown cost is refused, never assumed free."""
    cost = (cost or "").strip().lower()
    if cost not in ("free", "free and open source", "open source",
                    "$0", "0"):
        return False
    src = (source or "").lower()
    return any(s in src for s in FREE_SOURCES)


def request_skill(what, tool, source, cost="free", path=None):
    """Record a found tool. Returns (request, error): error is a
    plain refusal when the tool is paid or its cost is unknown —
    a refused request is never recorded as installable."""
    if not _is_free_source(tool, source, cost):
        return None, ("I will not install %s — it is not a free "
                      "tool I can verify (%s, %s). Paid or "
                      "unknown-cost tools are refused."
                      % (tool, source, cost or "unknown cost"))
    data = _load(path)
    req = {"id": len(data["requests"]) + 1, "what": what,
           "tool": tool, "source": source, "cost": cost,
           "confirmed": False, "installed": False, "result": ""}
    data["requests"].append(req)
    if not _save(data, path):
        return None, ("I could not record that skill request — "
                      "the requests file could not be saved, so "
                      "nothing was recorded.")
    return req, ""


def list_skill_requests(path=None):
    return list(_load(path)["requests"])


def skill_request_by_id(request_id, path=None):
    for req in list_skill_requests(path):
        if req.get("id") == request_id:
            return req
    return None


def confirm_skill(request_id, yes, path=None):
    """The owner's explicit yes (or no) for THAT exact tool.
    Returns (request, error)."""
    data = _load(path)
    for req in data["requests"]:
        if req.get("id") == request_id:
            req["confirmed"] = bool(yes)
            if not _save(data, path):
                return req, ("I could not save your yes for %s — "
                             "nothing was recorded, please say yes "
                             "again." % req.get("tool"))
            if yes:
                return req, ""
            return req, "Understood — I will not install %s." % req.get("tool")
    return None, "There is no skill request #%s." % request_id


def _install_command(tool, source):
    """The exact install command for a recorded tool: pip for a
    PyPI package, apt for a system package. Returns a list (no
    shell) or None when the source does not name a safe install."""
    tool = (tool or "").strip()
    if not tool or not re.fullmatch(r"[A-Za-z0-9_.\-]+", tool):
        return None
    src = (source or "").lower()
    if "pypi" in src or "pip install" in src:
        return ["python3", "-m", "pip", "install", tool]
    if "apt" in src:
        return ["apt", "install", "-y", tool]
    return None


def learn_skill(request_id, path=None, run_fn=None):
    """Install a confirmed skill request. Refuses — plainly —
    when the request does not exist, is not confirmed, is
    already installed, or has no safe install command. Never
    elevated, never a shell, always a timeout. Returns
    (ok, message)."""
    data = _load(path)
    req = None
    for r in data["requests"]:
        if r.get("id") == request_id:
            req = r
            break
    if req is None:
        return False, "There is no skill request #%s." % request_id
    if req.get("installed"):
        return True, "%s is already installed." % req.get("tool")
    if not req.get("confirmed"):
        return False, ("I will not install %s until you say yes to "
                       "that exact tool — say \"yes, install %s\"."
                       % (req.get("tool"), req.get("tool")))
    cmd = _install_command(req.get("tool"), req.get("source"))
    if cmd is None:
        req["result"] = "no safe install command for this source"
        _save(data, path)
        return False, ("I found %s at %s, but I do not have a safe "
                       "way to install it from there — I will not "
                       "guess an install command."
                       % (req.get("tool"), req.get("source")))
    run = run_fn or (lambda c: subprocess.run(
        c, capture_output=True, text=True,
        timeout=INSTALL_TIMEOUT_SECONDS))
    try:
        proc = run(cmd)
    except Exception as e:
        req["result"] = "install failed: %s" % e
        _save(data, path)
        return False, "Installing %s failed (%s) — nothing was changed." % (req.get("tool"), e)
    rc = getattr(proc, "returncode", 1)
    if rc == 0:
        req["installed"] = True
        req["result"] = "installed"
        if not _save(data, path):
            return True, ("%s is installed now, but I could not "
                          "record that — the requests file could "
                          "not be saved, so it will look "
                          "uninstalled until it is recorded again."
                          % req.get("tool"))
        return True, "%s is installed now." % req.get("tool")
    err = (getattr(proc, "stderr", "") or "")[-300:]
    req["result"] = "install failed: %s" % err
    _save(data, path)
    return False, "Installing %s failed — %s" % (req.get("tool"), err or "no error message")
