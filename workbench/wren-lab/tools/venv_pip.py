"""The venv pip command (V36, Nov 18).

Wren runs from its own private .venv (run-wren.bat uses
"%~dp0.venv\\Scripts\\python.exe"), so a bare "pip install ..."
in a message installs into the SYSTEM Python and Wren still
cannot see the package — the tester proved it: the messages
gave the wrong command. Every missing-dependency message in
the app must print the exact command using the venv Python —
on Windows `.venv\\Scripts\\python.exe -m pip install ...`,
on Linux `.venv/bin/python -m pip install ...` — never bare
"pip install". One helper, so every site says the same right
thing; the installer already installs the pieces itself, so
these messages should almost never appear.

No Wren imports here on purpose — every tools module can
import this without a cycle.
"""

import os
import sys

# Import name -> pip name, where they differ. (piper-tts 1.8.0
# imports as `piper`, not `piper_tts` — the V35 probe checked
# the wrong name and reported it missing when it was there.)
PIP_NAMES = {"piper": "piper-tts"}


def pip_name(module):
    """The pip package name for an import name."""
    return PIP_NAMES.get(module, module)


def venv_python(py=None):
    """The venv Python, as the user types it in the Wren folder.

    ``py`` wins when given. Otherwise the running interpreter
    when it already lives in a .venv (the shipped app runs
    under its own .venv, so this is the right absolute path),
    else the platform default relative path for the Wren
    folder. Never raises.
    """
    if py:
        return str(py)
    try:
        exe = sys.executable or ""
        if ".venv" in exe.replace("\\", "/"):
            return exe
    except Exception:
        pass
    if os.name == "nt":
        return r".venv\Scripts\python.exe"
    return ".venv/bin/python"


def venv_pip_command(*packages, py=None):
    """The exact command that installs ``packages`` into Wren's
    venv — never a bare "pip install"."""
    return "%s -m pip install %s" % (
        venv_python(py), " ".join(packages))


def venv_pip_command_for_imports(*modules, py=None):
    """The venv pip command for a list of IMPORT names (piper
    becomes piper-tts, the rest pass through unchanged)."""
    return venv_pip_command(
        *(pip_name(m) for m in modules), py=py)


def ensure_packages(py, packages, imports=None, pip_map=None,
                    run=None, timeout=600):
    """Install ``packages`` into the venv (newest from PyPI) and
    VERIFY each one really imports — pip's exit code is not
    proof (V36, Nov 18: a tester "installed" packages into the
    wrong Python, and a mixed-index torch/torchvision pair
    "installed" fine but could not import). One retry on
    failure, then a plain message naming the venv command —
    never a silent carry-on. ``imports`` is the list of module
    names to verify (defaults to the package names); ``pip_map``
    maps an import name to its pip name where they differ
    (beyond the piper->piper-tts rule). ``run`` is a test hook.
    Returns (ok, detail). Never raises.

    Call this only from an ACTION (a real request to use the
    capability), never from a status probe — installing on a
    status check would download on every Models-screen look.
    """
    import subprocess
    run = run or subprocess.run
    py = venv_python(py)
    imports = list(imports or packages)
    pip_map = pip_map or {}

    def _pip(m):
        return pip_map.get(m, pip_name(m))

    missing = [m for m in imports if not _import_ok(py, m, run)]
    if not missing:
        return True, "All installed."
    pip_ok = False
    # PEP 668 (Debian/Ubuntu/Fedora, pip >= 23.1): a system
    # Python refuses "pip install" outright ("externally-managed
    # environment") unless --break-system-packages is passed.
    # The flag goes only on a POSIX system Python — the exact
    # case that fails without it. A venv is exempt from PEP 668
    # so it never needs the flag (and an old pip < 23.1 would
    # reject the unknown option), and Windows has no PEP 668 at
    # all. The auto-install already installs into system
    # site-packages when there is no venv, so the flag permits
    # what the code already attempts rather than escalating
    # anything. (Nov 23: the unpack has no venv, so the
    # duckdb auto-install always fell back to system pip and
    # always failed here.)
    _break = (os.name != "nt"
              and ".venv" not in str(py).replace("\\", "/"))
    _extra = ["--break-system-packages"] if _break else []
    for _attempt in (1, 2):
        r = run([py, "-m", "pip", "install"] + _extra
                + [_pip(m) for m in missing],
                capture_output=True, timeout=timeout)
        if getattr(r, "returncode", 1) == 0:
            pip_ok = True
        missing = [m for m in imports if not _import_ok(py, m, run)]
        if not missing:
            return True, "Installed %s — verified by import." % (
                ", ".join(packages))
    if pip_ok:
        # pip says it installed, but the import still fails
        # (pyautogui without a display is the known case — it
        # is installed here and cannot import headless). Say
        # that plainly, not "could not install".
        return False, (
            "Installed %s, but it still cannot be imported "
            "(%s). It may need something else on this machine "
            "— a display, a system library — or a restart. "
            "Try again later with:\n  %s"
            % (", ".join(packages), ", ".join(missing),
               venv_pip_command(*(_pip(m) for m in missing), py=py)))
    return False, (
        "Could not install %s — still missing: %s. Try again "
        "later with:\n  %s"
        % (", ".join(packages), ", ".join(missing),
           venv_pip_command(*(_pip(m) for m in missing), py=py)))


def _import_ok(py, module, run):
    """True when ``import module`` works under ``py``. Never raises."""
    try:
        r = run([str(py), "-c", "import %s" % module],
                capture_output=True, timeout=60)
        return getattr(r, "returncode", 1) == 0
    except Exception:
        return False
