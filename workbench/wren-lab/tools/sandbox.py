"""Sandboxed runner for Wren-written scripts (audit gap G2).

A script Wren writes (workbench/ or projects/) runs here, never
with Wren's own permissions and never through the plain
allow-listed runner: the script is copied into a scratch folder,
checked before it runs, and run with the isolated interpreter
(``python -I`` — no user site, no PYTHONPATH), a scrubbed
environment, no network imports, a time limit, and capped
output. Every run is logged to runs/workbench.log like every
other workbench run.

What the sandbox is, honestly: a restricted runner, not a
sealed operating-system sandbox. It blocks the dangerous
imports and calls it can see (network, subprocess, running
Wren's own code, deleting or renaming outside the scratch
folder), and it runs with the scratch folder as the working
directory so plain relative file work lands there. A script
that builds a path out of pieces at run time could still
reach outside the scratch folder — the check cannot see a
path that does not exist until the script runs. That is why
the run is also gated (the workbench switch, master) and why
the result is always
shown to the owner: the sandbox bounds the blast, it does
not make a hostile script safe. Never run a script here
that the owner did not ask Wren to write or run.

Scripts from workbench/downloads do NOT run here — those go
through the hash-verified runner (tools/workbench.py
run_downloaded_script), which is the only way a downloaded
script ever runs.

Stdlib only. Never raises — a refused or failed run is a
dict, never a crash.
"""

import ast
import os
import shutil
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SANDBOX_DIR = BASE / "workbench" / "sandbox"
RUN_TIMEOUT_SECONDS = 30
STDOUT_CAP = 2000
STDERR_CAP = 500

# Roots a Wren-written script may live under. workbench/ holds
# the scripts Wren writes (tools/engineering.py writes
# workbench/<name>.py); projects/ holds project scripts. The
# app's own code (main.py, tools/, gui/, install.py) and the
# memory store (self/) are never under these roots — see
# _roots() below, which derives them from the tree root.

# Imports that are never allowed in a sandboxed script: the
# network, running other programs, reaching into the process,
# and Wren's own code. A script that imports one of these is
# refused before it runs, plainly.
BLOCKED_IMPORTS = {
    "socket", "ssl", "urllib", "http", "requests", "ftplib",
    "smtplib", "imaplib", "poplib", "telnetlib", "subprocess",
    "ctypes", "multiprocessing", "concurrent",
    "tools", "gui", "main",
}

# Attribute names that are never allowed on any object: running
# or killing other programs, and deleting, renaming, or
# re-permissioning files outside the scratch folder.
BLOCKED_ATTRS = {
    "system", "popen", "execv", "execl", "execve", "execlp",
    "execvp", "execlpe", "execvpe", "spawnl", "spawnlp", "spawnv",
    "spawnvp", "spawnlpe", "spawnvpe", "fork", "forkpty", "kill",
    "killpg", "remove", "unlink", "rmdir", "rename", "replace",
    "chmod", "chown", "symlink", "link",
}

# Calls that touch a path: a literal string argument that is an
# absolute path or climbs out ("..") is refused. Computed
# paths cannot be seen statically — the scratch-folder working
# directory is what contains those.
_PATH_CALLS = {
    "open", "io.open", "Path", "write_text", "read_text",
    "write_bytes", "read_bytes", "mkdir", "rmdir", "unlink",
    "rename", "replace", "glob", "rglob", "listdir", "scandir",
    "walk", "exists", "is_file", "is_dir", "stat", "chmod",
    "chown", "symlink", "link", "join",
}

# Calls that are never allowed, whatever they are called on:
# evaluating or compiling code at run time, and importing by
# name at run time.
BLOCKED_CALLS = {"eval", "exec", "compile", "__import__",
                 "breakpoint"}

# The unrestricted-terminal switch (Bunny, Nov 14 ~04:32 CST):
# when it is ON, the blocks above lift for the things that let
# a script reach out and connect like a real terminal or
# Python — the network imports, running other programs, and
# evaluating code at run time. What NEVER lifts, switch or no
# switch: Wren's own code (the tools/gui/main imports), killing
# other programs, deleting/renaming/re-permissioning files, the
# debugger hook, reaching into dunder internals, and opening a
# path outside the script's own folder (absolute paths and
# ".." climbs). The folder rules in resolve_script and the
# system-path check lift for nothing either — a script still
# only ever runs from workbench/ or projects/, never from
# Wren's own code tree or a system folder.


def _is_absolute_or_climbing(value):
    """True when a literal string is an absolute path or climbs
    out of its folder with ".."."""
    if not isinstance(value, str):
        return False
    text = value.replace("\\", "/")
    if text.startswith("/") or text.startswith("~"):
        return True
    if len(text) >= 2 and text[1] == ":":
        return True
    parts = [p for p in text.split("/") if p]
    return ".." in parts


def _check_ast(tree):
    """The static check on a parsed script. Returns (ok,
    reason): the first blocked thing found, or ok."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif node.module:
                names = [node.module]
            for name in names:
                top = (name or "").split(".")[0]
                if top in BLOCKED_IMPORTS:
                    return False, ("that script imports %r, which "
                                   "the sandbox does not allow "
                                   "(no network, no running other "
                                   "programs, no Wren's own code)."
                                   % top)
        if isinstance(node, ast.Attribute):
            if node.attr in BLOCKED_ATTRS:
                return False, ("that script uses .%s, which the "
                               "sandbox does not allow."
                               % node.attr)
            if node.attr.startswith("__") and node.attr not in (
                    "__name__", "__file__"):
                return False, ("that script reaches into %r, which "
                               "the sandbox does not allow."
                               % node.attr)
        if isinstance(node, ast.Name):
            if node.id in BLOCKED_CALLS:
                return False, ("that script uses %s, which the "
                               "sandbox does not allow." % node.id)
            if node.id.startswith("__") and node.id not in (
                    "__name__", "__file__"):
                return False, ("that script reaches into %r, which "
                               "the sandbox does not allow."
                               % node.id)
        if isinstance(node, ast.Call):
            func = node.func
            name = None
            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute):
                name = func.attr
            if name in BLOCKED_CALLS:
                return False, ("that script calls %s, which the "
                               "sandbox does not allow." % name)
            if name in _PATH_CALLS:
                for arg in node.args:
                    if isinstance(arg, ast.Constant) and \
                            _is_absolute_or_climbing(arg.value):
                        return False, ("that script opens a path "
                                       "outside its own folder "
                                       "(%r) — the sandbox only "
                                       "lets a script work inside "
                                       "its own folder."
                                       % arg.value)
    return True, ""


def _roots(base):
    """The sandbox's folders for one tree: the allowed script
    roots (workbench/, projects/), the downloads folder (never
    sandboxed — hash-verified runner only), and the scratch
    folder scripts run in. ``base`` is the tree root; the
    production tree when none is given."""
    root = Path(base).resolve() if base else BASE
    return {
        "root": root,
        "allowed": ((root / "workbench").resolve(),
                    (root / "projects").resolve()),
        "downloads": (root / "workbench" / "downloads").resolve(),
        "scratch": (root / "workbench" / "sandbox").resolve(),
    }


def resolve_script(ref, base=None):
    """The script file a reference names, or (None, reason).
    A reference is a path under workbench/ or projects/ —
    "workbench/sort.py", "projects/coop/sort.py", or a bare
    "sort.py" (looked for in workbench/ first, then
    projects/). Anything else — an absolute path, a climb
    out, a non-.py file, a script under tools/, gui/, self/,
    or workbench/downloads/ — is refused, plainly."""
    root = _roots(base)["root"]
    ref = (ref or "").strip().replace("\\", "/")
    if not ref:
        return None, "no script was named."
    if ref.startswith("/") or (len(ref) >= 2 and ref[1] == ":") \
            or ref.startswith("~"):
        return None, ("that script is outside the folders Wren "
                      "may run scripts from — give me a path under "
                      "workbench/ or projects/.")
    parts = [p for p in ref.split("/") if p]
    if ".." in parts:
        return None, ("that script climbs out of its folder — "
                      "give me a path under workbench/ or "
                      "projects/.")
    candidates = []
    if len(parts) > 1:
        candidates.append(root.joinpath(*parts))
    else:
        candidates.append(root / "workbench" / parts[0])
        candidates.append(root / "projects" / parts[0])
    for cand in candidates:
        try:
            script = cand.resolve()
        except Exception:
            continue
        if script.suffix != ".py":
            return None, ("only Python scripts can run in the "
                          "sandbox — %r is not a .py file." % ref)
        if not script.is_file():
            continue
        if script == _roots(base)["downloads"] or \
                _roots(base)["downloads"] in script.parents:
            return None, ("scripts in workbench/downloads run only "
                          "through the hash-verified runner, never "
                          "through the sandbox.")
        allowed = False
        for full in _roots(base)["allowed"]:
            if script == full or full in script.parents:
                allowed = True
                break
        if not allowed:
            return None, ("that script is outside the folders Wren "
                          "may run scripts from (workbench/ or "
                          "projects/) — Wren's own code and system "
                          "files never run.")
        try:
            from tools import permissions as _perm
            if _perm._is_system_path(str(script)):
                return None, ("system files are a no-touch zone — "
                              "that script never runs.")
        except Exception:
            pass
        return script, ""
    return None, ("I could not find a script called %r under "
                  "workbench/ or projects/." % ref)


def check_script(path, base=None):
    """The static checks on a script file: it exists, it is a
    .py file under workbench/ or projects/ (never downloads/,
    never Wren's own code), and its code passes the import and
    call scan. Returns (ok, reason). Never raises."""
    root = _roots(base)["root"]
    try:
        script = Path(path)
        if not script.is_absolute():
            script = (root / script).resolve()
        else:
            script = script.resolve()
    except Exception as e:
        return False, "that script path could not be read (%s)." % e
    if script.suffix != ".py":
        return False, "only Python scripts can run in the sandbox."
    if not script.is_file():
        return False, "I could not find that script."
    downloads = _roots(base)["downloads"]
    if script == downloads or downloads in script.parents:
        return False, ("scripts in workbench/downloads run only "
                       "through the hash-verified runner, never "
                       "through the sandbox.")
    allowed = False
    for full in _roots(base)["allowed"]:
        if script == full or full in script.parents:
            allowed = True
            break
    if not allowed:
        return False, ("that script is outside the folders Wren "
                       "may run scripts from (workbench/ or "
                       "projects/) — Wren's own code and system "
                       "files never run.")
    try:
        from tools import permissions as _perm
        if _perm._is_system_path(str(script)):
            return False, ("system files are a no-touch zone — "
                           "that script never runs.")
    except Exception:
        pass
    try:
        text = script.read_text(encoding="utf-8")
    except OSError as e:
        return False, "that script could not be read (%s)." % e
    try:
        tree = ast.parse(text)
    except SyntaxError as e:
        return False, ("that script does not parse (%s) — fix it "
                       "first, then run it." % e)
    return _check_ast(tree)


def _scrubbed_env():
    """The environment a sandboxed script runs with: the
    owner's environment minus anything that could smuggle a
    module path or a secret in. PYTHONPATH and friends go, and
    so does any variable whose name smells like a credential."""
    env = dict(os.environ)
    for key in list(env):
        upper = key.upper()
        if upper.startswith("PYTHON") or any(
                word in upper for word in
                ("KEY", "TOKEN", "SECRET", "PASSWORD", "AUTH",
                 "CREDENTIAL", "PRIVATE", "BEARER", "SESSION",
                 "COOKIE")):
            env.pop(key, None)
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def run_script(ref_or_path, args=None, timeout=None, base=None,
               sandbox_dir=None):
    """Run a Wren-written script in the sandbox. ``ref_or_path``
    is a script reference (see resolve_script) or a path to a
    .py file under workbench/ or projects/. Returns a dict
    like tools/workbench.run: returncode, stdout, stderr — or
    "refused" when the script is outside the allowed folders,
    is not a .py file, or fails the static scan. The script is
    copied into the scratch folder and run there with the
    isolated interpreter, so plain relative file work lands in
    the scratch folder and the original is never modified by
    the run. Every run is logged to runs/workbench.log. Never
    raises."""
    root = _roots(base)["root"]
    sdir = Path(sandbox_dir) if sandbox_dir else (
        _roots(base)["scratch"] if base else SANDBOX_DIR)
    entry = {"command": ["sandbox", str(ref_or_path)]}
    ref = str(ref_or_path or "")
    script, reason = resolve_script(ref, base=root)
    if script is None:
        entry["refused"] = reason
        _log(entry, root)
        return entry
    ok, reason = check_script(script, base=root)
    if not ok:
        entry["refused"] = reason
        _log(entry, root)
        return entry
    try:
        sdir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        entry["refused"] = ("the sandbox folder could not be made "
                            "ready (%s)." % e)
        _log(entry, root)
        return entry
    copy = sdir / script.name
    try:
        shutil.copyfile(script, copy)
    except OSError as e:
        entry["refused"] = ("that script could not be copied into "
                            "the sandbox (%s)." % e)
        _log(entry, root)
        return entry
    cmd = [sys.executable, "-I", str(copy)] + \
        [str(a) for a in (args or [])]
    entry = {"command": cmd, "sandbox_dir": str(sdir),
             "script": str(script)}
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=timeout or RUN_TIMEOUT_SECONDS,
                           cwd=str(sdir), env=_scrubbed_env(),
                           stdin=subprocess.DEVNULL)
        entry["returncode"] = r.returncode
        entry["stdout"] = (r.stdout or "")[:STDOUT_CAP]
        entry["stderr"] = (r.stderr or "")[:STDERR_CAP]
    except subprocess.TimeoutExpired:
        entry["refused"] = ("that script ran past the %d-second "
                            "limit and was stopped."
                            % (timeout or RUN_TIMEOUT_SECONDS))
    except Exception as e:
        entry["error"] = str(e)
    _log(entry, root)
    return entry


def _log(entry, root=None):
    """One run, one line in runs/workbench.log — the same log
    the allow-listed runner writes, so every run is in one
    place. A log failure never breaks the run."""
    try:
        log = (Path(root) if root else BASE) / "runs" / "workbench.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as f:
            f.write(repr(entry) + "\n")
    except OSError:
        pass
