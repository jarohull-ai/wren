"""Gated workbench: allow-listed commands only, every run logged.
No sudo, no rm -rf, no shell pipes, no uploads, no silent installs.
"""
import subprocess
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
ALLOWED = {"python3", "git", "ls", "cat", "echo", "pwd"}
BLOCKED_WORDS = ("sudo", "rm -rf", "curl", "wget", "ssh", "scp",
                 "pip install", "|", ">", "&&")


def run(cmd):
    """cmd: list of strings. Returns dict, always logged to runs/."""
    log = BASE / "runs" / "workbench.log"
    entry = {"command": cmd}
    if not cmd or cmd[0] not in ALLOWED:
        entry["refused"] = f"command not on allow-list: {cmd[0] if cmd else ''}"
    elif any(b in " ".join(cmd) for b in BLOCKED_WORDS):
        entry["refused"] = "blocked word in command (sudo/network/shell)"
    else:
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=30, cwd=str(BASE))
            entry["returncode"] = r.returncode
            entry["stdout"] = r.stdout[:2000]
            entry["stderr"] = r.stderr[:500]
        except Exception as e:
            entry["error"] = str(e)
    with log.open("a") as f:
        f.write(repr(entry) + "\n")
    return entry


# --- chat tool-call path (audit gap G1, Nov 13) ----------------------
# The brain can write code; this is how it runs it and uses the
# result. A script Wren wrote (workbench/ or projects/) runs in
# the sandbox (tools/sandbox.py) — never with Wren's own
# permissions, never from its own code tree, never from
# downloads/ (those keep the hash-verified runner above).
#
# Gates, in order: master OFF refuses;
# the workbench switch OFF refuses; the sandbox's own checks
# (folder, .py, static scan) refuse. The result is always
# returned to the caller, which shows it to the owner — a run
# is never silent.
#
# The permission gate's resolve() is NOT called here, on
# purpose: resolve() denies whenever the automation switch is
# OFF, because it gates step plans, and a chat run is not a
# step plan (chat never calls resolve() anywhere else either
# — chores, calculator, and memory all run on their switch).
# What the chat path does enforce is the gate's hard stops —
# master — plus the workbench switch and
# the sandbox itself (the sandbox refuses system paths and
# Wren's own code). The old deny-always wall is gone
# (Nov 24, owner order).
import re as _re

_SCRIPT_REF_RE = _re.compile(
    r"(?:workbench|projects)/[\w\-./]+\.py|[\w\-]+\.py")


def parse_script_ref(text):
    """The script reference in a step or a chat turn, plus any
    words after it as arguments. Returns (ref, args): ref is
    None when no .py path is named. "Run workbench/sort.py"
    gives ("workbench/sort.py", []); "run sort.py --fast"
    gives ("sort.py", ["--fast"])."""
    text = (text or "")
    m = _SCRIPT_REF_RE.search(text)
    if not m:
        return None, []
    ref = m.group(0)
    rest = text[m.end():].strip()
    args = rest.split() if rest else []
    return ref, args


def run_chat_script(script_ref, switches=None, base=None, args=None):
    """Run a Wren-written script from chat or a step plan, in
    the sandbox. Returns the sandbox result dict: returncode,
    stdout, stderr — or "refused" with the plain reason. Never
    raises."""
    root = Path(base).resolve() if base else BASE
    if switches is None:
        try:
            from tools import steps_engine as _se
            switches = _se.load_switches()
        except Exception:
            switches = {}
    if not switches.get("master", True):
        return {"command": ["sandbox", str(script_ref)],
                "refused": "Master switch is OFF — nothing runs. Turn the Master switch on in the Switches tab."}
    if not switches.get("workbench", True):
        return {"command": ["sandbox", str(script_ref)],
                "refused": ("The workbench switch is OFF — turn it "
                            "on to run a script.")}
    from tools import sandbox as _sb
    return _sb.run_script(script_ref, args=args, base=root)


def format_run_result(result, ref):
    """One run as plain words for chat: what ran, whether it
    worked, and the first of what it said. Never raises."""
    try:
        if result.get("refused"):
            return ("I could not run %s: %s"
                    % (ref, result["refused"]))
        if result.get("error"):
            return ("Running %s failed before it could finish "
                    "(%s)." % (ref, result["error"]))
        code = result.get("returncode")
        out = (result.get("stdout") or "").strip()
        err = (result.get("stderr") or "").strip()
        if code == 0:
            line = "I ran %s — it finished cleanly" % ref
            if out:
                line += ":\n%s" % out[:500]
            return line
        line = ("I ran %s — it stopped with exit code %s"
                % (ref, code))
        if err:
            line += ":\n%s" % err[:500]
        elif out:
            line += ":\n%s" % out[:500]
        if result.get("sandbox_dir"):
            line += ("\nAny files it made are in %s."
                     % result["sandbox_dir"])
        return line
    except Exception:
        return "I ran %s, but I could not read back what happened." % ref
# Downloaded scripts live ONLY in workbench/downloads, and only
# Python scripts inside it are run — no shell, timeout, captured
# output, never elevated. A script whose hash does not verify
# against its sidecar is refused, plainly.
DOWNLOADS_DIR = BASE / "workbench" / "downloads"
RUN_TIMEOUT_SECONDS = 60


def run_downloaded_script(name, args=None, downloads_dir=None):
    """Run a downloaded Python script from the workbench
    downloads directory. Returns a dict like run(): returncode,
    stdout, stderr — or "refused" when the script is outside
    the downloads dir, is not a .py file, or its hash does not
    verify. Never elevated, never a shell."""
    from tools import slot_download as _dl
    ddir = Path(downloads_dir) if downloads_dir else DOWNLOADS_DIR
    try:
        script = (ddir / name).resolve()
        root = ddir.resolve()
    except Exception as e:
        return {"command": ["python3", name], "refused": str(e)}
    if root not in script.parents and script != root:
        return {"command": ["python3", name],
                "refused": "script is outside the downloads directory"}
    if script.suffix != ".py" or not script.is_file():
        return {"command": ["python3", name],
                "refused": "only Python scripts in workbench/downloads can run"}
    check = _dl.verify(script)
    if not check.get("ok"):
        return {"command": ["python3", str(script)],
                "refused": check.get("error") or "hash did not verify"}
    cmd = ["python3", str(script)] + [str(a) for a in (args or [])]
    log = BASE / "runs" / "workbench.log"
    entry = {"command": cmd}
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=RUN_TIMEOUT_SECONDS, cwd=str(BASE))
        entry["returncode"] = r.returncode
        entry["stdout"] = r.stdout[:2000]
        entry["stderr"] = r.stderr[:500]
    except Exception as e:
        entry["error"] = str(e)
    try:
        with log.open("a") as f:
            f.write(repr(entry) + "\n")
    except OSError:
        pass
    return entry


# NOTE: brain replies must never trigger a script run. An
# earlier build added a "[run script: ...]" marker scan here
# and in gui/chat.py; it was removed Nov 13 because model
# output must not cause code to run on its own. Scripts run
# only from a step in a plan Wren drafted on its own
# (tools/steps_engine.py) or an explicit owner command
# ("run workbench/x.py").
