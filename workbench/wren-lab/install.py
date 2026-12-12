#!/usr/bin/env python3
"""One-click installer for Wren.

Double-click install-wren.bat (Windows) or run ./install-wren.sh (Linux/Mac).
Uses only the Python standard library -- nothing to install first.

What it does:
  1. Checks Python is 3.10 or newer.
  2. Makes a private .venv folder so Wren never touches your system Python.
  3. Runs `main.py status` to prove Wren itself works (no model needed).
  4. Writes run-wren launchers (run-wren.bat / run-wren.sh) that start Wren.
  4a. Writes shortcuts to Wren's graphical window where the owner can
     reach them with one click: a Desktop shortcut (Wren.lnk) and a
     Start menu entry on Windows, a Wren .desktop file on Linux
     (in ~/.local/share/applications/ and a copy on ~/Desktop).
     Mac: nothing — there is no Mac build of Wren PC yet, and Mac
     shortcuts come with the Mac port. A shortcut that cannot be
     written is a plain warning, never a failed install.
  4b. Installs Pillow automatically (no asking) from the bundled
     wheel in wheels/ (the avatar's image library, offline,
     Python 3.12/3.13/3.14/3.15) — or downloads it from PyPI
     on its own when no bundled wheel matches. The avatar is a
     core feature, not optional: it always works, and the end
     of the install verifies it can actually load.
  5. Asks first, then starts the starter-model download in the
     background if you say yes — the installer finishes fast, Wren
     works right away, and the brain switches on when the 2.71 GB
     download lands. The download is resumable and size-checked;
     a half-file is never presented as a model. Saying no is fine:
     no download starts, and Wren still works.
  5a. Downloads the two small MiniLM memory models during install,
     no asking — the embedder (~21 MB) and the reranker (~25 MB).
     Small enough to fetch now, not in the background. They are
     what make memory search work properly. Size-checked and
     hash-checked; a failure says so plainly and the install
     carries on. Since V36 they are BUNDLED in the zip
     (models/), so this step only downloads when the bundled
     copy is missing or damaged — and says so plainly.
  5b. Offers -- asks first, never forced -- Playwright (the browser
     library) plus the one-time Chromium download for Wren's own
     built-in browser. Without them, browser steps say so plainly.
     Since V36 Chromium is NOT bundled in the zip (Bunny, Nov 18
     — it stays out so the zip fits): the installer fetches it
     DURING INSTALL (Bunny, Nov 18 ~18:05), into
     vendor/ms-playwright/, with a plain message saying what is
     happening — no ask, it is part of setup. If the fetch fails
     or there is no internet, the installer says so plainly and
     the browser downloads Chromium itself the first time Wren's
     own browser is needed. The Playwright library itself still
     comes from the internet (into Wren's own venv — see venv_pip).
  5c. Offers -- asks first, never forced -- discord.py for Discord
     text. Without it, Discord says so plainly.
  5d. Offers -- asks first, never forced, Windows-only -- pywinauto
     and pywin32 (the desktop-app hands: UI Automation and COM).
     Without them, desktop steps refuse plainly. On Linux/Mac
     this step is skipped with a plain message.
  5g. Offers -- asks first, never forced -- ffmpeg, the free
     video program Wren's video maker uses to put explainer
     videos, music videos and slideshows together. Since V36
     ffmpeg is BUNDLED in the zip (bin/ffmpeg.exe on Windows,
     bin/ffmpeg on Linux), so this step only installs it when
     the bundled copy is missing. Without it, video making says
     so plainly. A failed install never stops the install itself.
  5j. Offers -- asks first, never forced -- the general-sound CLAP
     model (155 MB, models/clap_general/), what tells a doorbell
     from a siren. Since V36 it is BUNDLED in the zip, so this
     step only downloads when the bundled copy is missing or
     damaged. Without it, sound listening says so plainly.
  6. The runner choice (Bunny, Nov 13 ~04:31): the installer
     asks which brain runner to install — llama (llama-server)
     or GPT4All — and explains in plain words that a CPU
     without AVX2 (older computers, like a ThinkPad T430)
     needs GPT4All, and a newer CPU takes llama. The CPU
     check's recommendation is the default answer; the owner
     still picks. The choice IS the ask — nothing downloads
     without the pick. Since V36 BOTH runners are BUNDLED in the
     zip — the llama binaries in bin/ (Linux llama-server plus
     the Windows llama-server.exe and its DLLs, pinned nightly
     b12359) and the GPT4All 2.8.2 wheels in vendor/gpt4all/ —
     so picking one installs the bundled copy, and a download
     happens only when the bundled copy is missing or damaged.
     llama: Windows winget first, then the llama.cpp release ZIP;
     Linux/Mac: the existing build script, run if you pick it.
     GPT4All: pip-install gpt4all 2.8.2 into the venv. Which one
     was picked is written to self/runner.json, so every brain
     path knows which runner runs — nothing guesses. Saying no
     to both is fine: Wren still works, it just cannot run a
     brain until a runner is there. If it cannot be installed,
     the install carries on and says so plainly, and the manual
     path still works.

What it does NOT do: install Ollama. Ollama is a separate program
and stays a manual choice. Wren's core needs nothing but Python.
The brain (a model file + a runner) is offered during install —
the installer asks before downloading either one. The two small
memory models come with it, always (step 5a). If you say yes to
the starter model, it downloads in the background after the
install — see INSTALL-README.md.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from tools import auto_install as automod

BASE = Path(__file__).resolve().parent
MIN_PY = (3, 10)


def say(msg=""):
    print(msg, flush=True)


def _download_streaming(url, dest, timeout):
    """Download a URL to ``dest`` + ".tmp", streaming in 1 MB
    chunks (never held whole in RAM). Returns the temp path on
    success, None on any failure (the temp is removed). The
    caller verifies the temp and moves it into place with
    os.replace — a half-written file never sits at the final
    path, and a failed download never leaves a partial file
    behind pretending to be the real one. Never raises."""
    tmp = Path(dest).with_suffix(".tmp")
    try:
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            with open(tmp, "wb") as f:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
        return tmp
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        return None


def _file_matches(path, size, sha256):
    """True when a file exists with exactly this size and SHA-256.
    Never raises. The bundled-first check every V36 step uses:
    a bundled copy is trusted only when it matches, never on
    name alone."""
    try:
        p = Path(path)
        if not p.is_file():
            return False
        if p.stat().st_size != size:
            return False
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest().lower() == sha256.lower()
    except Exception:
        return False


def ask(question, default_no=True):
    """Yes/no prompt. Defaults to No; non-interactive input also means No."""
    try:
        ans = input(question + (" [y/N] " if default_no else " [Y/n] ")).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    if not ans:
        return not default_no
    return ans in ("y", "yes")


def run(cmd, what):
    r = subprocess.run(cmd, cwd=BASE)
    if r.returncode != 0:
        say(f"STOPPED: {what} did not work (exit {r.returncode}).")
        say("Nothing was half-installed by this step. See INSTALL-README.md,")
        say("or tell Noor what the line above it said.")
        sys.exit(1)


def _install_starter_model(base, ask_fn=None):
    """Step 5: ask first, then start the background starter-model download.

    Returns the download state ("started", "already", "downloading",
    "failed") or "skipped" on a no. A no never starts a download.
    """
    ask_fn = ask_fn or ask
    if not automod.enough_disk(base, automod.MODEL_BYTES):
        say("")
        say("Starter brain: not downloaded — there is not enough "
            "free disk space for it (about 2.71 GB). Wren still "
            "works — it remembers, it does its rule jobs, it just "
            "cannot think out loud until a brain model is there. "
            "Free some space, then drop a model file in models/ "
            "or run the installer again — see MODEL_GUIDE.md.")
        return "skipped"
    if not ask_fn("\nDownload the starter brain (Qwen 4B, about 2.71 GB) now? "
                  "It downloads in the background while you use Wren, and the brain "
                  "switches on by itself when it lands. Say no and Wren still works — "
                  "it just cannot think out loud until a brain model is there."):
        say("")
        say("Starter brain: not downloaded. Wren still works — it remembers, "
            "it does its rule jobs, it just cannot think out loud until a brain "
            "model is there. To get one later, drop a model file in models/ "
            "or run the installer again — see MODEL_GUIDE.md.")
        return "skipped"
    state, msg = automod.start_model_download(base)
    say("")
    say(msg)
    if state == "started":
        say("While it downloads, `brain status` says the model file")
        say("is not there yet — that is normal. It appears when the")
        say("download finishes; check models/.download-status.json")
        say("for how far along it is.")
    return state


def _install_small_models(base):
    """Step 5a: the two small MiniLM memory models — always, no asking.

    They are part of the install, ~46 MB together, and Wren needs
    them for memory search to work properly. Size- and hash-checked;
    a failure says so plainly and the install carries on — without
    them retrieval falls back to fused order and says so plainly.
    A disk too full for them says so plainly first, and the
    install carries on without them.
    """
    say("")
    say("Checking the two small memory models (bundled in the "
        "zip, about 46 MB together)...")
    total = sum(spec["bytes"] for spec in automod._small_models())
    if not automod.enough_disk(base, total):
        say("Not enough free disk space for the two small memory "
            "models (about 46 MB) — they are skipped. Wren still "
            "works; memory search just falls back to fused order "
            "until they are there. Free some space and run the "
            "installer again, or see MODEL_GUIDE.md.")
        return
    # Bundled first (V36): a copy that is already there and
    # matches its size + hash is used as-is, never fetched
    # again. Only a bundled copy that is missing or damaged
    # is downloaded — and the message says so plainly.
    missing = []
    for spec in automod._small_models():
        if not _file_matches(Path(base) / "models" / spec["name"],
                             spec["bytes"], spec["sha256"]):
            missing.append(spec["label"].lower())
    if missing:
        say("The bundled copy of %s was missing or damaged, so "
            "it is being downloaded now."
            % " and ".join(missing))
    for _name, _ok, _msg in automod.install_small_models(base):
        say(_msg)


def _read_runner_choice(recommended):
    """Read one runner pick from the owner. Returns "llama",
    "gpt4all", or None.

    "1"/"llama" picks llama; "2"/"gpt4all" picks GPT4All; an
    empty answer takes the recommendation when there is one;
    "no"/"none"/"neither" means neither. Anything else is not
    a pick — never guessed. Non-interactive input (EOF) is
    None, never a download."""
    try:
        ans = input("Pick a runner (1 = llama, 2 = GPT4All)"
                    + (" [Enter = %s]" % recommended
                       if recommended else "")
                    + ": ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return None
    if ans == "" and recommended:
        return recommended
    if ans in ("1", "llama"):
        return "llama"
    if ans in ("2", "gpt4all", "gpt"):
        return "gpt4all"
    if ans in ("no", "n", "none", "neither", "skip"):
        return None
    return None


def _vc_redist_missing():
    """True when the Visual C++ runtime looks missing on Windows
    (vcruntime140.dll not findable), False when it is present
    or when this is not Windows. Never raises — an uncheckable
    machine is treated as present, so the check never blocks
    an install. llama-server needs this DLL to start; nothing
    checked for it before V32."""
    if os.name != "nt":
        return False
    try:
        import ctypes.util
        if ctypes.util.find_library("vcruntime140"):
            return False
    except Exception:
        pass
    try:
        if shutil.which("vcruntime140.dll"):
            return False
    except Exception:
        pass
    try:
        system32 = Path(os.environ.get("SystemRoot") or
                        r"C:\Windows") / "System32"
        if (system32 / "vcruntime140.dll").is_file():
            return False
    except Exception:
        pass
    return True


def _linux_runner_libs_missing():
    """The system libraries the Linux llama-server needs, that
    this machine does not have — [] when they are all there,
    when this is not Linux, or when they cannot be checked.
    (V40.1, Nov 24, 2026: the Windows installer has warned
    about the missing Visual C++ runtime since V32, but the
    Linux installer never checked the equivalent — the Linux
    runner links libgomp, libssl.so.3, libcrypto.so.3 and
    libstdc++.so.6, and a missing one reads as a generic
    "the runner did not answer" failure. This is the Linux
    half of _vc_redist_missing: a warning, never a block —
    an uncheckable machine is treated as present.) Never
    raises."""
    if os.name == "nt" or sys.platform == "darwin":
        return []
    try:
        import ctypes.util
    except Exception:
        return []
    missing = []
    for lib in ("gomp", "ssl", "crypto", "stdc++"):
        try:
            if not ctypes.util.find_library(lib):
                missing.append(lib)
        except Exception:
            pass
    return missing


def _write_no_avx2_override(base):
    """Record that the owner explicitly allowed llama on a CPU
    without AVX2 (V33): the runtime refusal in tools/runner.py
    reads self/allow-llama-no-avx2.json and does not refuse
    again. Best-effort — a failure to write it only means the
    owner is asked again at the next start. Never raises."""
    try:
        folder = Path(base) / "self"
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / ".allow-llama-no-avx2.json.tmp"
        tmp.write_text(json.dumps(
            {"allowed": True,
             "reason": "owner picked llama anyway at install"}),
            encoding="utf-8")
        os.replace(tmp, folder / "allow-llama-no-avx2.json")
    except Exception:
        pass


def _bundled_gpt4all_wheel(base):
    """(path, spec) for this machine's bundled GPT4All wheel in
    vendor/gpt4all/, or None. The wheels are the pinned ones
    from tools/auto_install.GPT4ALL_WHEELS (2.8.2, win + linux);
    a machine with no pinned wheel (ARM Linux, 32-bit, Mac —
    no Mac build of Wren PC yet) gets None. Never raises."""
    try:
        from tools import auto_install as _ai
        spec = _ai._gpt4all_pinned_wheel()
        if spec is None:
            return None
        path = Path(base) / "vendor" / "gpt4all" / spec[0]
        return (path, spec) if path.is_file() else None
    except Exception:
        return None


def _install_bundled_gpt4all(base, py, run=None):
    """Install GPT4All from the bundled wheel in vendor/gpt4all/
    when it is there and matches its pinned size + SHA-256.
    Returns True when GPT4All is installed from the bundle,
    False when the bundle could not be used — the caller then
    falls back to the download and says so. A damaged bundled
    wheel is refused, never installed unchecked. ``run`` is a
    test hook only. Never raises."""
    try:
        found = _bundled_gpt4all_wheel(base)
        if found is None:
            return False
        path, spec = found
        _name, _url, size, sha = spec
        if not _file_matches(path, size, sha):
            say("The bundled GPT4All wheel was damaged (it does "
                "not match the official file), so it will be "
                "downloaded instead.")
            return False
        run = run or subprocess.run
        r = run([str(py), "-m", "pip", "install", str(path)],
                capture_output=True)
        if getattr(r, "returncode", 1) != 0:
            say("The bundled GPT4All wheel did not install — "
                "downloading it instead.")
            return False
        from tools import auto_install as _ai
        if _ai.find_gpt4all(python=py, run=run):
            say("GPT4All installed (gpt4all 2.8.2) from the "
                "bundled wheel — no download needed.")
            return True
        say("The bundled GPT4All wheel installed but GPT4All "
            "still cannot be imported — downloading it instead.")
        return False
    except Exception:
        return False


def _bundled_chromium_exe(base):
    """The bundled Chromium executable in vendor/ms-playwright/,
    or None. Playwright keeps each build in chromium-<revision>/
    with the browser inside (chrome-linux/chrome on Linux,
    chrome-win/chrome.exe on Windows — newer Playwright
    downloads Chrome for Testing as chrome-linux64/chrome
    and chrome-win64/chrome.exe instead). The launchers point
    PLAYWRIGHT_BROWSERS_PATH at vendor/ms-playwright/, so
    Playwright finds it there. Never raises."""
    try:
        root = Path(base) / "vendor" / "ms-playwright"
        if not root.is_dir():
            return None
        for rev in sorted(root.glob("chromium-*")):
            if not rev.is_dir():
                continue
            for sub, name in (("chrome-linux", "chrome"),
                              ("chrome-linux64", "chrome"),
                              ("chrome-win", "chrome.exe"),
                              ("chrome-win64", "chrome.exe")):
                cand = rev / sub / name
                if cand.is_file():
                    return cand
        return None
    except Exception:
        return None


def _one_line(text, limit=200):
    """One plain line of a failure, for a message. Never raises."""
    try:
        return " ".join(str(text).split())[:limit] or "unknown error"
    except Exception:
        return "unknown error"


def _fetch_chromium(py, base, run=None, say_fn=None):
    """Install-step Chromium fetch (V36, Bunny Nov 18 ~18:05):
    download Wren's own built-in browser (Chromium) once, during
    install, into <base>/vendor/ms-playwright/ — the same
    PLAYWRIGHT_BROWSERS_PATH the launchers set when a copy is
    there, so the launcher finds it and _bundled_chromium_exe
    sees it. No ask: the installer fetches it as part of setup
    (the standing automatic rule — a plain message says what is
    happening). Returns True when the executable is there
    afterwards. On failure (no internet, a bad download, no
    Playwright to run it with) it says so plainly and returns
    False — Wren downloads Chromium itself the first time its
    own browser is needed, so nothing is lost, and the install
    never crashes and never silently skips. Never raises."""
    say = say_fn or globals()["say"]
    base = Path(base)
    dest = base / "vendor" / "ms-playwright"
    say("Downloading Wren's own browser (Chromium) now — a "
        "one-time download, a hundred-odd megabytes. This is "
        "Wren's own browser for background reading.")
    env = dict(os.environ)
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(dest)
    cmd = [str(py), "-m", "playwright", "install", "chromium"]
    if run is None:
        def run(cmd, env):
            return subprocess.run(cmd, cwd=base, env=env, timeout=900)
    try:
        result = run(cmd, env)
    except Exception as e:
        say("The Chromium download did not finish (%s) — Wren "
            "itself is still fine. Wren will download its own "
            "browser itself the first time it is needed."
            % _one_line(str(e), 120))
        return False
    if getattr(result, "returncode", 1) != 0:
        say("The Chromium download did not finish — Wren itself "
            "is still fine. Wren will download its own browser "
            "itself the first time it is needed. To fetch it "
            "by hand later, run:")
        say("  %s -m playwright install chromium" % py)
        return False
    if _bundled_chromium_exe(base) is None:
        say("The Chromium download finished, but the browser is "
            "not in vendor/ms-playwright/ — Wren will download "
            "its own browser itself the first time it is needed.")
        return False
    say("Built-in Chromium downloaded — Wren's own browser is ready.")
    return True


def _install_runner(base, py=None, choose_fn=None, probe=None):
    """Step 6: the runner choice (Bunny, Nov 13 ~04:31).

    Asks which brain runner to install — llama or GPT4All —
    and explains in plain words that a CPU without AVX2
    (older computers, like a ThinkPad T430) needs GPT4All,
    and a newer CPU takes llama. The CPU check's
    recommendation is the default answer; the owner still
    picks. The choice IS the ask — nothing downloads without
    the pick. Which one was picked is written to
    self/runner.json, so every brain path knows which runner
    runs.

    A runner that is already installed is kept and recorded
    without asking again; a recorded runner that is gone is
    offered again. Saying no to both installs nothing and
    records that, plainly. Returns True when a runner is
    installed and recorded, False otherwise. A failure never
    stops the install — Wren still works, and the message
    says what to do by hand.

    ``py`` is the venv python (for the GPT4All pip install);
    ``choose_fn`` / ``probe`` are test hooks only.
    """
    from tools import runner_choice as _rc
    py = py or sys.executable
    already_llama = automod.find_runner(base) is not None
    already_gpt = automod.find_gpt4all(python=py)
    rec = _rc.read_record(base)
    if rec and rec.get("runner") in ("llama", "gpt4all"):
        have = already_llama if rec["runner"] == "llama" else already_gpt
        if have:
            # Re-validate, don't just trust it (V32): a runner
            # carried over from an older version could be the
            # very binary that refuses models. A runner that
            # does not check out falls through to the choice
            # below instead of being kept.
            say("Brain runner: %s is already installed — checking "
                "it still works." % rec["runner"])
            if rec["runner"] == "llama":
                ok, msg = automod.install_runner(base)
            else:
                ok, msg = automod.install_gpt4all(base, python=py)
            say(msg)
            if ok:
                return True
            say("That runner did not check out — offering the "
                "choice again.")
        else:
            say("The recorded runner (%s) is not installed anymore — "
                "offering the choice again." % rec["runner"])
    elif already_llama and not already_gpt:
        say("Brain runner: llama-server is already there — "
            "checking it still works.")
        ok, msg = automod.install_runner(base)
        say(msg)
        if ok:
            _rc.write_record(base, "llama", how="already installed")
            return True
        say("That runner did not check out — offering the choice.")
    elif already_gpt and not already_llama:
        say("Brain runner: GPT4All is already installed — "
            "checking it still works.")
        ok, msg = automod.install_gpt4all(base, python=py)
        say(msg)
        if ok:
            _rc.write_record(base, "gpt4all", how="already installed")
            return True
        say("That runner did not check out — offering the choice.")
    # A machine no runner can be installed on is told so plainly
    # instead of being asked a hollow choice: 32-bit (the runners
    # are 64-bit only), or a CPU without even SSSE3 (before about
    # 2006 — neither runner can run on it). The already-installed
    # checks above come first, so a working setup is never taken
    # away by this refusal.
    _probe = probe if isinstance(probe, dict) else None
    if _probe is None:
        try:
            from tools import gen_slots
            _probe = gen_slots.probe_hardware()
        except Exception:
            _probe = {}
    if _probe.get("is_32bit"):
        say("")
        say("This is a 32-bit computer (or this Python is 32-bit) "
            "— the runners Wren installs are built for 64-bit "
            "computers, so no runner can be installed here. Wren "
            "itself still works (it remembers, does its rule jobs, "
            "answers from rules); it just cannot run a brain model. "
            "If this computer is 64-bit, install 64-bit Python "
            "3.12 and run me again; if the computer itself is "
            "32-bit, no runner can run on it.")
        _rc.write_record(base, None, how="no runner possible",
                         note="32-bit machine")
        return False
    if _probe.get("has_ssse3") is False:
        say("")
        say("This PC's CPU has no SSSE3 (computers from before "
            "about 2006 do not have it) — neither runner can run "
            "on it. Wren itself still works; to run a brain it "
            "needs a newer computer.")
        _rc.write_record(base, None, how="no runner possible",
                         note="CPU too old for either runner")
        return False
    recommended, why = _rc.recommend_runner(probe=_probe)
    say("")
    say("Which brain runner should Wren install? The runner is the")
    say("program that runs the brain model — Wren cannot think out")
    say("loud without one.")
    say("  1. llama (llama-server) — for newer computers.")
    say("  2. GPT4All — for older computers without AVX2 (like a")
    say("     ThinkPad T430).")
    say("If your CPU doesn't have AVX2 (older computers) you need")
    say("GPT4All; on a newer CPU, llama.")
    say(why)
    if recommended:
        say("On this PC the recommendation is: %s." % recommended)
    else:
        say("I could not tell what this PC's CPU has, so there is no")
        say("recommendation — pick the one that fits your computer.")
    choose = choose_fn or _read_runner_choice
    picked = choose(recommended)
    if picked not in ("llama", "gpt4all"):
        say("")
        say("No runner picked — nothing was installed. Wren still")
        say("works, it just cannot run a brain until a runner is")
        say("there. Run the installer again to pick one, or see")
        say("MODEL_GUIDE.md.")
        _rc.write_record(base, None, how="declined",
                         note="owner picked no runner")
        return False
    if picked == "llama" and _probe.get("has_avx2") is False:
        # Hard refusal unless the owner explicitly overrides
        # (V32): llama.cpp needs AVX2, and a CPU without it —
        # Bunny's own ThinkPad T430 — cannot run it at all: the
        # binary dies with an illegal instruction. The owner may
        # still insist, but only after a plain warning.
        say("")
        say("This computer's CPU does not have AVX2, and llama "
            "needs AVX2 to run — on this machine it will not "
            "start at all. GPT4All is the runner made for this "
            "computer.")
        if ask("Install llama anyway, knowing it will not run?"):
            say("Installing llama anyway, as asked — if it does "
                "not run, run the installer again and pick GPT4All.")
            # The runtime refusal must not ask again at every
            # start: the owner already answered (V33).
            _write_no_avx2_override(base)
        else:
            say("Picking GPT4All instead — it is the runner made "
                "for this computer.")
            picked = "gpt4all"
    if picked == "llama" and os.name == "nt" and _vc_redist_missing():
        # The Visual C++ runtime check (V32): llama-server needs
        # vcruntime140.dll to start, and nothing checked for it
        # before. A warning, not a block — the install is tried
        # anyway, and the failure message names the runtime if
        # the binary cannot start.
        say("")
        say("The Visual C++ runtime (vcruntime140.dll) was not "
            "found on this computer — llama-server needs it to "
            "start. Get it here (free, from Microsoft):")
        say("  https://aka.ms/vs/17/release/vc_redist.x64.exe")
        say("Install it, then run the installer again. Wren will "
            "try llama anyway, but if it cannot start, that is "
            "the likely reason.")
    if picked == "llama" and os.name == "posix":
        # The Linux half of the Visual C++ runtime check
        # (V40.1): the Linux runner links libgomp, libssl,
        # libcrypto and libstdc++ — a missing one stops it
        # starting with only a generic failure. A warning,
        # not a block — the install is tried anyway.
        _missing_libs = _linux_runner_libs_missing()
        if _missing_libs:
            _pkgs = []
            if "gomp" in _missing_libs:
                _pkgs.append("libgomp1")
            if "ssl" in _missing_libs or "crypto" in _missing_libs:
                _pkgs.append("libssl3")
            if "stdc++" in _missing_libs:
                _pkgs.append("libstdc++6")
            say("")
            say("This computer is missing the system libraries "
                "the brain runner needs: %s. Install them with:"
                % ", ".join("lib%s" % lib for lib in _missing_libs))
            say("  sudo apt install %s" % " ".join(_pkgs))
            say("Then run the installer again. Wren will try "
                "llama anyway, but if it cannot start, that is "
                "the likely reason.")
    say("")
    if picked == "llama":
        say("Installing the brain runner (llama-server)...")
        ok, msg = automod.install_runner(base)
        if not ok and "will not run on this computer" in msg:
            # The llama binary was installed but cannot run here
            # (old system libraries, or a CPU without the
            # instructions it needs) — offer the other runner
            # before giving up, because GPT4All is made for
            # exactly this machine.
            say("")
            if ask("The llama runner will not run on this "
                   "computer. Try GPT4All instead? It is the other "
                   "runner, made for older computers — it may run "
                   "where llama cannot."):
                say("Installing the brain runner (GPT4All)...")
                if _bundled_gpt4all_wheel(base) is None:
                    say("The bundled GPT4All wheel was not in "
                        "vendor/gpt4all/ — downloading it (about "
                        "120 MB, once).")
                if _install_bundled_gpt4all(base, py):
                    _rc.write_record(base, "gpt4all",
                                     how="installed by the installer "
                                     "(bundled wheel)")
                    return True
                ok, msg = automod.install_gpt4all(base, python=py)
                picked = "gpt4all"
    else:
        say("Installing the brain runner (GPT4All)...")
        if _bundled_gpt4all_wheel(base) is None:
            say("The bundled GPT4All wheel was not in "
                "vendor/gpt4all/ — downloading it (about 120 MB, "
                "once).")
        if _install_bundled_gpt4all(base, py):
            _rc.write_record(base, "gpt4all",
                             how="installed by the installer "
                             "(bundled wheel)")
            return True
        ok, msg = automod.install_gpt4all(base, python=py)
    say(msg)
    if ok:
        _rc.write_record(base, picked,
                         how="installed by the installer")
        return True
    _rc.write_record(base, None, how="install failed",
                     attempted=picked, note=msg)
    return False


def _install_gpu_step(base, ask_fn=None, probe=None):
    """Step 6b: the graphics-card runner (GPU support, Nov 14).

    Only when the runner is llama and a usable graphics card
    is detected. Asks first — nothing downloads without the
    pick — and says the rough size before asking (about
    710 MB for NVIDIA — the server package plus the CUDA
    runtime companion, together — about 40 MB for Vulkan; the
    download is size-checked afterwards). A machine with no usable
    card (her T430: only an Intel HD Graphics 4000 built
    into the CPU) gets one plain line and nothing changes.
    macOS needs no download (Metal is already in the build)
    — the choice is recorded and the step counts as done.
    A recorded choice is kept without asking again; saying
    no records it as off, so a re-run does not ask again.
    Returns True when the card runner is installed (or not
    needed / declined), False when the install failed. A
    failure never stops the install — Wren still works on
    the CPU, and the message says what to do by hand.

    ``ask_fn`` / ``probe`` are test hooks only.
    """
    from tools import gpu as _gpu
    from tools import runner_choice as _rc
    ask_fn = ask_fn or ask
    if _rc.chosen_runner(base) != "llama":
        return True
    rec = _gpu.read_choice(base)
    if rec and rec.get("enabled"):
        if automod.find_gpu_runner(base):
            # Re-validate, don't just trust it (V32): a GPU
            # runner carried over from an older version could
            # be the very binary that refuses models.
            say("Graphics-card runner: already installed — "
                "checking it still works.")
            ok, msg = automod.install_gpu_runner(base)
            say(msg)
            if ok:
                if rec.get("backend") == "cuda":
                    _offer_gpu_spare(base, ask_fn)
                return True
            say("That runner did not check out — offering the "
                "choice again.")
        else:
            say("The recorded graphics-card runner is not installed "
                "anymore — offering the choice again.")
    elif rec and not rec.get("enabled"):
        say("Graphics-card runner: skipped before — staying on "
            "the CPU.")
        return True
    info = probe if isinstance(probe, dict) else _gpu.detect_gpu()
    # The card-age decision, applied to the probe too: the
    # installer and the brain use the same decision
    # (tools/gpu.apply_card_age, idempotent). A probe dict is
    # taken as already-decided only when it says so — a raw
    # old-card probe comes back downgraded or refused here,
    # so the installer never downloads a runner the card
    # cannot load.
    info = _gpu.apply_card_age(info)
    if not info.get("found"):
        say("Graphics card: %s"
            % (info.get("reason") or
               "none found — Wren runs on the CPU."))
        return True
    try:
        from tools import gen_slots
        if gen_slots.is_32bit_machine():
            say("This is a 32-bit computer, so the graphics-card "
                "runner (64-bit only) cannot run here — Wren runs "
                "on the CPU.")
            return True
    except Exception:
        pass
    backend = info.get("backend")
    vram = info.get("vram_gb")
    say("")
    say("This PC has a graphics card: %s (%s)."
        % (info.get("name") or "unknown",
           info.get("backend") or "unknown"))
    if info.get("note"):
        say(info["note"])
    power = _gpu.power_status()
    if power.get("on_battery"):
        say("This laptop is on battery power right now — the "
            "graphics card may run slower, throttle, or power "
            "off, and Wren will fall back to the CPU if it does.")
    if info.get("unified"):
        say("It shares this PC's memory, so there is no separate "
            "VRAM figure.")
    elif vram is not None:
        say("It has %.2f GB of its own memory (VRAM)." % vram)
    else:
        say("Its memory could not be measured.")
    if backend == "metal":
        say("On a Mac the regular runner already uses the "
            "graphics card, so there is nothing extra to "
            "download — Wren will use it where it fits.")
        ok, err = _gpu.write_choice(
            base, True, "metal",
            how="macOS build already uses Metal")
        if ok:
            return True
        say(err)
        return False
    size_word = ("about 710 MB" if backend == "cuda"
                 else "about 40 MB")
    need_bytes = (710 * 1024 * 1024 if backend == "cuda"
                  else 40 * 1024 * 1024)
    if not automod.enough_disk(base, need_bytes):
        say("Not enough free disk space for the graphics-card "
            "runner (%s) — Wren runs on the CPU. Free some space "
            "and run the installer again, or run: gpu install."
            % size_word)
        return True
    say("Wren can run its brains on the graphics card, which is")
    say("faster than the CPU. The graphics-card runner is a")
    say("separate download (%s)." % size_word)
    try:
        yes = ask_fn("Download the graphics-card runner too?")
    except Exception:
        yes = False
    if not yes:
        say("No graphics-card runner — Wren runs on the CPU.")
        _gpu.write_choice(base, False, backend,
                          how="owner declined at install")
        return True
    say("")
    say("Downloading the graphics-card runner...")
    ok, msg = automod.install_gpu_runner(base, backend=backend)
    say(msg)
    if not ok:
        return False
    if backend == "cuda":
        _offer_gpu_spare(base, ask_fn)
    return True


def _offer_gpu_spare(base, ask_fn):
    """Offer the Vulkan backup runner after a CUDA install
    (Bunny, Nov 16 ~19:41 — future cards). A future card the
    CUDA build cannot load falls back to the Vulkan runner
    before the CPU — but only when the spare is actually on
    disk, never faked. Ask-first, about 40 MB; saying no is
    fine (the CPU fallback stays, and the message says the
    spare is not there). A spare that is already there is
    never asked about again. Returns True when a spare is
    there afterwards, False otherwise. Never raises."""
    if automod.find_gpu_spare(base) is not None:
        return True
    if not automod.enough_disk(base, 40 * 1024 * 1024):
        say("Not enough free disk space for the Vulkan backup "
            "runner (about 40 MB) — it is skipped. Wren runs "
            "on the CUDA runner, and falls back to the CPU "
            "if a future card cannot use it.")
        return False
    try:
        want = ask_fn("Download the Vulkan runner too, as a "
                      "backup (about 40 MB)? If a future card "
                      "cannot use the CUDA runner, Wren tries "
                      "Vulkan next instead of falling back to "
                      "the CPU.")
    except Exception:
        want = False
    if not want:
        say("No Vulkan backup runner — if a future card cannot "
            "use the CUDA runner, Wren falls back to the CPU. "
            "Run the installer again, or run: gpu install.")
        return False
    say("")
    say("Downloading the Vulkan backup runner...")
    ok, msg = automod.install_gpu_spare(base)
    say(msg)
    return ok


TESTED_PY_MAX = (3, 13)


def _say_python_future_warning(version=None):
    """One plain line when this Python is newer than the versions
    Wren was tested with — warn, never crash, and never block
    the install. The version is the first thing to check if a
    step fails. ``version`` is a test hook ((major, minor)).
    Never raises."""
    try:
        version = version if version is not None else sys.version_info[:2]
        if version > TESTED_PY_MAX:
            say("This computer has Python %d.%d, which is newer "
                "than the versions Wren was tested with (3.10 to "
                "3.13). The install carries on — nobody has to go "
                "back to an old Python: where a part has no wheel "
                "for this Python yet, the installer downloads it "
                "from PyPI on its own, or says plainly if there "
                "is nothing to download yet. If a step does fail, "
                "the Python version is the first thing to check."
                % (version[0], version[1]))
    except Exception:
        pass


# Python versions that no longer get security fixes (end of
# life), with the date they stopped. A version on this list
# still runs Wren — the warning never blocks — but it gets no
# security fixes anymore, so the owner should move to 3.12
# when they can. (3.10: 1 October 2026; 3.11: 31 October 2027.)
EOL_PY = {(3, 10): "1 October 2026", (3, 11): "31 October 2027"}


# Python versions the bundled wheels cover, and the folder each
# version's platform wheels live in (V33: 3.13 added — the cp313
# platform wheels are vendored in wheels/cp313-win and
# wheels/cp313-linux, verified against the SHA-256 PyPI published
# for them; see CP313_WHEELS.md. V36: 3.14 and 3.15 added the
# same way — wheels/cp314-win, wheels/cp314-linux,
# wheels/cp315-win and wheels/cp315-linux hold the platform
# wheels that exist for those versions. V40.1 (Nov 24, 2026):
# 3.14 is now complete offline — numpy 2.5.5 and onnxruntime
# (1.32.0 Windows, 1.28.0 Linux) have cp314 wheels on PyPI
# now and are bundled; 3.15 has numpy 2.5.5 bundled, but
# onnxruntime still has NO cp315 wheel on PyPI at all, so
# piper-tts cannot install offline on 3.15 — see
# CP314_CP315_WHEELS.md. The version-agnostic wheels —
# vosk, sounddevice, piper-tts, pyttsx3, requests and the
# helpers — are shared with the 3.12 folders, so they are not
# duplicated.)
WHEELED_PY = {
    (3, 12): ("win", "linux"),
    (3, 13): ("cp313-win", "cp313-linux"),
    (3, 14): ("cp314-win", "cp314-linux"),
    (3, 15): ("cp315-win", "cp315-linux"),
}


def _wheels_dir_for_version(base, version=None, is_windows=None):
    """The bundled-wheels folder for this platform and Python
    version, or None when no bundled wheels exist for it. The
    folder name follows the version: 3.12 uses wheels/win and
    wheels/linux, 3.13 uses wheels/cp313-win and
    wheels/cp313-linux, 3.14 wheels/cp314-win and
    wheels/cp314-linux, 3.15 wheels/cp315-win and
    wheels/cp315-linux. ``is_windows`` is injectable for tests
    (defaults to os.name == "nt"); do not monkeypatch os.name
    instead — pathlib dispatches on it and breaks. Never raises."""
    try:
        version = version if version is not None else sys.version_info[:2]
        names = WHEELED_PY.get(tuple(version[:2]))
        if names is None:
            return None
        if is_windows is None:
            is_windows = os.name == "nt"
        return Path(base) / "wheels" / (
            names[0] if is_windows else names[1])
    except Exception:
        return None


def _say_python_eol_warning(version=None):
    """One plain line when this Python no longer gets security
    fixes — warn, never crash, never block the install.
    ``version`` is a test hook ((major, minor)). Never raises."""
    try:
        version = version if version is not None else sys.version_info[:2]
        eol = EOL_PY.get(tuple(version))
        if eol:
            say("This computer has Python %d.%d, which stopped "
                "getting security fixes on %s. Wren still installs "
                "and runs — but install Python 3.12 from "
                "https://www.python.org/downloads/ when you can, "
                "and run me again." % (version[0], version[1], eol))
    except Exception:
        pass


def _python_download_hint(windows_version=None):
    """The plain hint for a too-old Python: which Python to get,
    for this Windows (or the plain 3.12 line elsewhere).
    Windows 7 has no supported Python at all (3.8 was the last,
    and it gets no security fixes), and Windows 8 caps at 3.11
    — saying "get 3.12" there would be a lie.
    ``windows_version`` is a test hook ((major, minor)).
    Returns a list of lines. Never raises."""
    try:
        if os.name == "nt":
            win = windows_version
            if win is None:
                try:
                    wv = sys.getwindowsversion()
                    win = (wv.major, wv.minor)
                except Exception:
                    win = None
            if win == (6, 1):
                return ["This is Windows 7, and no supported Python "
                        "exists for it — Python 3.8 was the last "
                        "version that runs here, and it gets no "
                        "security fixes anymore. This installer "
                        "cannot set Wren up on this machine; the "
                        "older Wren build is the one for it."]
            if win == (6, 2):
                return ["This is Windows 8 — Python 3.11 is the "
                        "newest that runs here (3.12 needs Windows "
                        "8.1). Get Python 3.11 from "
                        "https://www.python.org/downloads/ (tick "
                        "'Add python.exe to PATH'), then run me "
                        "again."]
        return ["Get Python 3.12 from https://www.python.org/downloads/ "
                "(tick 'Add python.exe to PATH' on Windows), then run "
                "me again."]
    except Exception:
        return ["Get Python 3.12 from https://www.python.org/downloads/ "
                "(tick 'Add python.exe to PATH' on Windows), then run "
                "me again."]


def _check_install_path(base, os_name=None):
    """One plain line when Wren sits in a very long Windows path
    — Windows can fail on paths over about 260 characters, and
    the .venv tree is deep, so a long install folder breaks
    partway with a confusing error. The fix is a shorter path.
    Spaces and non-ASCII names are fine (every call passes
    paths as arguments, never through a shell), so only length
    warns. ``os_name`` is a test hook. Never raises."""
    try:
        os_name = os.name if os_name is None else os_name
        if os_name != "nt":
            return
        length = len(str(base))
        if length > 180:
            say("This Wren folder sits in a long path (%d "
                "characters). Windows can fail on paths over about "
                "260 characters, and Wren's own Python folder is "
                "deep — the install may break partway with a "
                "confusing error. Move Wren to a shorter path, "
                "like C:\\Wren, and run the installer again."
                % length)
    except Exception:
        pass


def _say_memory_line(probe=None):
    """One plain line when this PC is tight on memory — before
    the installer offers a 2.71 GB brain download to a machine
    that may not have room to run it. Speaks only when total
    RAM is known and under 8 GiB; silent when it cannot be
    measured (never a guess), and never a gate — the install
    carries on either way. ``probe`` is a test hook only (a
    probe_hardware() dict).

    The threshold is 8 GiB, not the old 4 GiB (V40.10): the
    Qwen 4B starter is 2.71 GB of weights and needs about 3 GB
    free to run (weights + KV cache), so a machine with 4–6 GiB
    total rarely has that free once the OS is up — the old
    threshold would have stayed silent on exactly the machines
    where the brain cannot run."""
    try:
        from tools import gen_slots
        probe = probe if probe is not None else gen_slots.probe_hardware()
    except Exception:
        return
    ram = probe.get("total_ram_bytes") if isinstance(probe, dict) else None
    if not ram:
        return
    gib = ram / (1024 ** 3)
    if gib < 8:
        say("This PC has about %.1f GB of memory — the starter "
            "brain needs about 3 GB free to run, so it will be "
            "tight here. Wren itself still works either way; the "
            "brain just runs slowly, or not at all if memory runs "
            "out. Saying no to the download is fine." % gib)


def _bundled_ffmpeg_path(base, os_name=None):
    """The bundled ffmpeg in bin/, or None. V36 ships the
    official static builds: ffmpeg.exe on Windows (Gyan
    essentials), ffmpeg on Linux/Mac (johnvansickle static).
    A missing or non-file entry is None, never a guess.
    ``os_name`` is a test hook. Never raises."""
    try:
        name = os.name if os_name is None else os_name
        cand = Path(base) / "bin" / (
            "ffmpeg.exe" if name == "nt" else "ffmpeg")
        return cand if cand.is_file() else None
    except Exception:
        return None


def _install_ffmpeg(base, ask_fn=None, run=None, which=None,
                    os_name=None, platform=None):
    """Step 5g: ffmpeg for videos (asked, never forced).

    Wren's video maker puts pictures, voice and music together
    into an mp4 with ffmpeg — a free program, one-time install,
    bundled in the zip since V36 (bin/ffmpeg.exe on Windows,
    bin/ffmpeg on Linux). The launchers put bin/ on PATH, so
    the bundled copy is found without any install step. Saying
    no is fine: Wren still works, video making just says
    plainly that ffmpeg is missing until it is installed. A
    failed install never stops the install itself.

    The installer tool itself may be missing on this machine
    — no winget on an older Windows, no Homebrew on a Mac, no
    sudo or apt on a minimal Linux — and that is a plain
    message, never a crash: before this helper the bare
    subprocess.run calls raised FileNotFoundError and killed
    the installer mid-run, before the runner and graphics-card
    steps. Returns True when ffmpeg is there afterwards,
    False otherwise. ``run`` / ``which`` / ``os_name`` /
    ``platform`` are test hooks only.
    """
    ask_fn = ask_fn or ask
    run = run or subprocess.run
    which = which or shutil.which
    os_name = os.name if os_name is None else os_name
    platform = sys.platform if platform is None else platform
    if _bundled_ffmpeg_path(base, os_name=os_name) is not None:
        say("ffmpeg is already there (bundled in bin/) — "
            "video making is ready.")
        return True
    if which("ffmpeg") is not None:
        say("ffmpeg is already installed — video making is ready.")
        return True
    if not ask_fn("\nInstall ffmpeg now? It is the free video program "
                  "Wren uses to put explainer videos, music videos and "
                  "slideshows together (pictures + voice + music into "
                  "one mp4). One-time install, from the internet. Say no "
                  "and Wren still works — video making will just say "
                  "plainly that ffmpeg is missing."):
        say("ffmpeg: not installed. Video making will say plainly "
            "that it is missing until it is installed.")
        return False
    if os_name == "nt":
        cmd = ["winget", "install", "Gyan.FFmpeg"]
        manual = "winget install Gyan.FFmpeg"
        missing = ("winget is not on this computer (it ships with "
                   "Windows 11 and recent Windows 10) — get ffmpeg "
                   "from https://ffmpeg.org/download.html instead.")
    elif platform == "darwin":
        cmd = ["brew", "install", "ffmpeg"]
        manual = "brew install ffmpeg"
        missing = ("Homebrew is not on this Mac — get it from "
                   "https://brew.sh, then run: brew install ffmpeg "
                   "(or get ffmpeg from "
                   "https://ffmpeg.org/download.html).")
    else:
        cmd = ["sudo", "apt-get", "install", "-y", "ffmpeg"]
        manual = "sudo apt install ffmpeg"
        missing = ("sudo or apt is not on this Linux — install "
                   "ffmpeg with your system's package manager "
                   "(for example: sudo apt install ffmpeg).")
    try:
        r = run(cmd, cwd=BASE)
    except FileNotFoundError:
        say("ffmpeg did not install — %s" % missing)
        say("  Wren itself is still fine.")
        return False
    except Exception as e:
        say("ffmpeg did not install (%s) — Wren itself is still "
            "fine. Try again later with:" % e.__class__.__name__)
        say("  %s" % manual)
        return False
    if getattr(r, "returncode", 1) == 0:
        say("ffmpeg installed.")
        return True
    say("ffmpeg did not install — Wren itself is still fine. "
        "Try again later with:")
    say("  %s" % manual)
    say("Or, if that tool is not on this computer either, get "
        "ffmpeg from https://ffmpeg.org/download.html.")
    return False


def _create_venv(venv, run=None, os_name=None):
    """Step 2: Wren's own private .venv folder, so Wren never
    touches the system Python. Returns the venv python path
    when it exists (creating it first), or None when it could
    not be made — the caller exits, after the plain message
    below says what went wrong and what to do. The failure
    message names the fix for the platform: on Linux the venv
    package is a system package, and its name differs by
    distro (Debian/Ubuntu use apt; Fedora/Arch/SUSE do not),
    so the message says "the venv package for your system"
    first and the apt line as one example. ``run`` / ``os_name``
    are test hooks only."""
    run = run or subprocess.run
    name = os.name if os_name is None else os_name
    if name == "nt":
        venv_py = venv / "Scripts" / "python.exe"
    else:
        venv_py = venv / "bin" / "python"
    if venv_py.exists():
        say("Private Python folder (.venv) already there -- reusing it.")
        return venv_py
    say("Making Wren's own private Python folder (.venv)...")
    r = run([sys.executable, "-m", "venv", str(venv)], cwd=BASE)
    if r.returncode != 0 or not venv_py.exists():
        say("Could not make the .venv folder.")
        if name == "nt":
            say("On Windows this usually means Python was "
                "installed without the venv option, or the path "
                "is too long — reinstall Python 3.12 (tick 'Add "
                "python.exe to PATH'), or move Wren to a shorter "
                "path like C:\\Wren, then run me again.")
        else:
            say("On Linux this usually means")
            say(f"the venv package is missing -- try the venv "
                f"package for your system (Debian/Ubuntu: sudo "
                f"apt install "
                f"python{sys.version_info.major}.{sys.version_info.minor}-venv)")
        say("Then run me again. (Wren will still work with plain system")
        say("Python if you prefer -- see INSTALL-README.md, manual way.)")
        return None
    say("Private Python folder made.")
    return venv_py


# Pillow wheels, by Python version and platform folder (V36):
# the avatar is a core feature, not optional, so every Python
# the installer supports has a bundled wheel — 3.12 and 3.13
# use Pillow 12.2.0 (already bundled); 3.14 uses Pillow 12.2.0
# too (the cp314 wheels were downloaded from PyPI and verified
# against the SHA-256 PyPI published, Nov 18 2026); 3.15 uses
# Pillow 13.0.0 — the first release with cp315 wheels (12.2.0
# ships none). A Python with no bundled wheel yet gets Pillow
# from PyPI automatically (see _ensure_pillow) — never just a
# pip command and an avatar that stays off.
PILLOW_VERSIONS = {(3, 12): "12.2.0", (3, 13): "12.2.0",
                   (3, 14): "12.2.0", (3, 15): "13.0.0"}
PILLOW_WHEELED_PY = {
    (3, 12): ("win", "linux"),
    (3, 13): ("cp313-win", "cp313-linux"),
    (3, 14): ("cp314-win", "cp314-linux"),
    (3, 15): ("cp315-win", "cp315-linux"),
}


def _pillow_wheels_dir(base, version=None):
    """The bundled-Pillow folder for this platform and Python
    version, or None when no bundled wheel exists for it.
    Unlike _wheels_dir_for_version (the voice wheels, 3.12
    through 3.15 only), Pillow covers 3.12 through 3.15 — see
    PILLOW_WHEELED_PY. ``version`` is a test hook ((major,
    minor)). Never raises."""
    try:
        version = version if version is not None else sys.version_info[:2]
        names = PILLOW_WHEELED_PY.get(tuple(version[:2]))
        if names is None:
            return None
        return Path(base) / "wheels" / (
            names[0] if os.name == "nt" else names[1])
    except Exception:
        return None


def _pip_install_pillow(py, run, base, find_links=None):
    """One pip install of Pillow: offline from ``find_links``
    (the bundled wheel), or from PyPI when ``find_links`` is
    None. Returns (ok, reason) — reason is the last line pip
    printed when it failed, or "" when it worked. Never
    raises."""
    try:
        if find_links is not None:
            cmd = [str(py), "-m", "pip", "install", "--no-deps",
                   "--no-index", "--find-links", str(find_links),
                   "Pillow"]
        else:
            # PyPI: newest first (and --upgrade, so a re-run
            # updates an older Pillow instead of keeping it).
            # A short timeout: a machine with no internet must
            # not wait long — the bundled fallback is right there.
            cmd = [str(py), "-m", "pip", "install", "--upgrade",
                   "--timeout", "10", "--retries", "1", "Pillow"]
        r = run(cmd, cwd=base, capture_output=True)
        if getattr(r, "returncode", 1) == 0:
            return True, ""
        err = ""
        try:
            raw = (getattr(r, "stderr", b"") or b"").decode(
                "utf-8", "replace").strip().splitlines()
            err = raw[-1].strip() if raw else ""
        except Exception:
            err = ""
        return False, err
    except Exception as e:
        return False, e.__class__.__name__


def _pillow_version(py, run):
    """The installed Pillow version under ``py``, or "" when it
    does not import. Never raises."""
    try:
        r = run([str(py), "-c",
                 "import PIL; print(PIL.__version__)"],
                capture_output=True)
        if getattr(r, "returncode", 1) != 0:
            return ""
        return (getattr(r, "stdout", b"") or b"").decode(
            "utf-8", "replace").strip().splitlines()[0].strip()
    except Exception:
        return ""


def _ensure_pillow(py, run=None, base=None, version=None):
    """Step 4b: Pillow for the avatar — AUTOMATIC, never asked (V36).

    The avatar is a core feature, not optional: people form a
    better connection when they can see it, and the old
    ask-first step left it off whenever the owner said no — or
    did not know what Pillow is. So there is no prompt here
    at all: the installer installs Pillow on its own.

    NEWEST FIRST, BUNDLED FALLBACK (V36, Nov 18, Bunny's
    refined rule — the same order as the voice packages): the
    installer tries the newest Pillow from PyPI first, and
    falls back to the bundled wheel in wheels/ when PyPI has
    nothing or cannot be reached (3.12/3.13/3.14: Pillow
    12.2.0; 3.15: Pillow 13.0.0 — see PILLOW_WHEELED_PY).
    Re-running the installer UPDATES Pillow the same way: it
    checks the installed version, upgrades when PyPI has a
    newer one that works, never downgrades, and never breaks a
    working Pillow to chase a new one — when PyPI cannot be
    reached and Pillow already works, it stays as it is and
    the installer says so plainly. Pillow has no runtime
    dependencies, so --no-deps is safe and installs nothing
    else.

    When NO bundled wheel matches the running Python (a newer
    Python than the zip knows, or a Mac — there is no
    wheels/mac folder, and the manylinux wheel cannot install
    there), PyPI is the only path, and the message says so. A
    failure says WHY in plain words and WHAT TO DO (run the
    installer again, or the venv pip command by hand) — never a
    silent absence: the end-of-install check (_verify_avatar)
    proves the avatar can actually load, and says so plainly
    if it cannot. Without Pillow the avatar stays off and the
    chat still works — the window says so plainly. Returns True
    when Pillow is installed, False otherwise. ``run`` /
    ``base`` / ``version`` are test hooks only."""
    run = run or subprocess.run
    base = BASE if base is None else base
    version = version if version is not None else sys.version_info[:2]
    wheels_dir = _pillow_wheels_dir(base, version=version)
    if sys.platform == "darwin":
        # There is no wheels/mac folder: the manylinux wheel in
        # wheels/linux cannot install on a Mac, so the bundled
        # wheel is never tried here — PyPI is the path, and the
        # message below says so.
        pillow_wheels = []
    else:
        pillow_wheels = sorted(wheels_dir.glob("pillow-*.whl")) \
            if wheels_dir is not None and wheels_dir.is_dir() else []
    before = _pillow_version(py, run)
    # Newest first: PyPI, one quick try (a machine with no
    # internet must not wait long — the bundled fallback is
    # right there).
    ok, reason = _pip_install_pillow(py, run, base)
    if ok:
        after = _pillow_version(py, run)
        if before and after and after != before:
            say("Pillow updated to %s (newest from PyPI) — the "
                "avatar can run." % after)
        elif after:
            say("Pillow installed (%s) — the avatar can run."
                % after)
        else:
            say("Pillow installed — the avatar can run.")
        return True
    if before:
        # PyPI could not be reached (or had nothing newer) and
        # Pillow already works: keep it, never break it. The
        # bundled wheel is only a fallback for a MISSING Pillow.
        say("Pillow stayed at %s — PyPI could not be reached, "
            "so nothing was changed. The avatar can run."
            % before)
        return True
    if pillow_wheels:
        say("Pillow could not be downloaded from PyPI%s — "
            "installing the bundled wheel instead."
            % (" (%s)" % reason if reason else ""))
        ok, reason = _pip_install_pillow(py, run, base,
                                         find_links=wheels_dir)
        if ok:
            after = _pillow_version(py, run)
            say("Pillow installed from the bundled wheel%s — the "
                "avatar can run."
                % (" (%s)" % after if after else ""))
            return True
        say("The bundled Pillow wheel did not install%s."
            % (" (%s)" % reason if reason else ""))
    else:
        if sys.platform == "darwin":
            say("No bundled Pillow wheel for this Mac (the bundled "
                "wheels are built for Windows and Linux), so I am "
                "downloading Pillow from PyPI...")
        else:
            say("No bundled Pillow wheel for Python %d.%d, so I am "
                "downloading Pillow from PyPI..."
                % (version[0], version[1]))
    say("Pillow did not install%s — the avatar will stay off. "
        "Run the installer again — it installs Pillow on its own "
        "now — or install Pillow by hand with:"
        % (" (%s)" % reason if reason else ""))
    say(f"  {py} -m pip install Pillow")
    return False


def _verify_avatar(py, base=None, run=None):
    """End-of-install avatar check (V36): Pillow imports AND
    the avatar can actually load — the renderer's own load
    path, which opens all eleven piece PNGs and draws one
    frame. ``import PIL`` alone is NOT proof: the avatar can
    still fail on a missing piece or a broken Pillow. Runs
    under the venv python, headless (no Tk, no window — the
    renderer is pure PIL compositing). Returns True when the
    avatar loads, False otherwise — and always says WHY in
    plain words and WHAT TO DO, never a silent absence: the
    remedy is the same one the GUI gives (run the installer
    again — it installs Pillow on its own now — or the venv
    pip command). ``run`` is a test hook only.
    Never raises."""
    base = BASE if base is None else base
    run = run or subprocess.run
    script = ("import PIL; "
              "from gui.avatar.wren_avatar import PuppetRenderer; "
              "r = PuppetRenderer(); "
              "img = r.render(); "
              "print('AVATAR_OK', img.size)")
    try:
        r = run([str(py), "-c", script], cwd=str(base),
                capture_output=True, timeout=120)
    except Exception as e:
        say("The avatar could not be checked (%s) — run the "
            "installer again, or install Pillow with: %s -m pip "
            "install Pillow." % (e.__class__.__name__, py))
        return False
    out = ""
    try:
        out = (getattr(r, "stdout", b"") or b"").decode(
            "utf-8", "replace")
    except Exception:
        out = ""
    if getattr(r, "returncode", 1) == 0 and "AVATAR_OK" in out:
        say("Avatar check: the avatar loads — Pillow is in and "
            "it drew a frame.")
        return True
    reason = ""
    try:
        err = (getattr(r, "stderr", b"") or b"").decode(
            "utf-8", "replace").strip().splitlines()
        reason = err[-1].strip() if err else ""
    except Exception:
        reason = ""
    if "PIL" in reason or "Pillow" in reason or "No module" in reason:
        why = ("Pillow is not installed under the Wren Python")
    elif "avatar piece missing" in reason:
        why = ("an avatar art file is missing from gui/avatar/pieces/")
    elif reason:
        why = ("the avatar could not load (%s)" % reason)
    else:
        why = ("the avatar could not load")
    say("Avatar check: %s — the avatar will stay off. Run the "
        "installer again — it installs Pillow on its own now — "
        "or install Pillow with: %s -m pip install Pillow."
        % (why, py))
    return False


# The Piper voice Wren speaks with (V32): the file the voice
# code looks for in voices/ (tools/voice.py DEFAULT_PIPER_VOICE).
# Verified Nov 17 2026 against the rhasspy/piper-voices repo
# (Hugging Face LFS record): 63,201,294 bytes, SHA-256 below.
# The .onnx.json beside it (4,885 bytes) carries the voice's
# settings; it has no LFS hash, so it is checked by presence
# and by parsing as JSON.
PIPER_VOICE_URL = ("https://huggingface.co/rhasspy/piper-voices/"
                   "resolve/main/en/en_US/lessac/medium/"
                   "en_US-lessac-medium.onnx")
PIPER_VOICE_JSON_URL = PIPER_VOICE_URL + ".json"
PIPER_VOICE_BYTES = 63201294
PIPER_VOICE_SHA256 = ("5efe09e69902187827af646e1a6e9d269dee769f9877d"
                      "17b16b1b46eeaaf019f")
# The TitaNet-small model for voice separation (V32): the file
# tools/voice_embedding.py looks for in models/. Verified Nov 17
# 2026 by downloading it from the sherpa-onnx
# speaker-recongition-models release (the tag really is spelled
# "recongition") and hashing it: 40,257,283 bytes, SHA-256 below.
TITANET_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/"
               "download/speaker-recongition-models/"
               "nemo_en_titanet_small.onnx")
TITANET_BYTES = 40257283
TITANET_SHA256 = ("ad4a1802485d8b34c722d2a9d04249662f2ece5d28a7a03"
                  "9063ca22f515a789e")

# The general-sound CLAP (V36, tools/sound_listen.py): the INT8
# pair plus the tokenizer/config files, in models/clap_general/.
# Only the INT8 pair is bundled — the FP32 pair (audio 118 MB +
# text 502 MB) is the strong-tier pick and stays a download.
# The INT8 hashes and the vocab/merges hashes are the ones
# recorded in tests/test_sound_listen.py (measured Nov 17-18
# 2026 from the downloaded files); the three small config
# files have no published hash, so the SHA-256s below are the
# ones measured from this tree's copies (newly pinned, Nov 18
# 2026) — a file that does not match them is damaged, not
# present.
CLAP_REPO = "Xenova/clap-htsat-unfused"
CLAP_URL_BASE = ("https://huggingface.co/%s/resolve/main/" % CLAP_REPO)
CLAP_FILES = (
    ("onnx/audio_model_quantized.onnx", 34301667,
     "3fcff2c8824e7bcb83a983f2a49edab3b60cbcf4872ac70efee517355173bd1f"),
    ("onnx/text_model_quantized.onnx", 126603263,
     "1a3df8b197e249816e08415fd040434c44762b2eea7eb7bf8a48a0f0bf3c14e5"),
    ("vocab.json", 798293,
     "ed19656ea1707df69134c4af35c8ceda2cc9860bf2c3495026153a133670ab5e"),
    ("merges.txt", 456318,
     "1ce1664773c50f3e0cc8842619a93edc4624525b728b188a9e0be33b7726adc5"),
    ("config.json", 699,
     "39c6d90fe29cf2cce650dd5c92c38a1e35b130d9ce0bb98585222ad687ad979b"),
    ("preprocessor_config.json", 541,
     "9739f58296aa6f9ac18008fd0150fb2649bc554985fbde86d0a4041c882ac753"),
    ("tokenizer_config.json", 1392,
     "2c964a338683aec3695ea37687271e75b40905233f5d2a5bbb9be8cb40c4d0a0"),
)


def _voice_imports_ok(py, run, base):
    """True when all seven voice packages import under ``py`` —
    the proof the install actually worked, not just that pip
    said so (V36, Nov 18: the person said yes to everything
    and the packages were still missing — pip's word alone is
    not proof). The distribution is piper-tts but the module
    is ``piper`` since 1.8.0 — probing ``piper_tts`` always
    fails, and the app itself imports ``piper``
    (tools/voice.py). ``run`` is the same hook the install
    uses, so tests can fake it. Never raises."""
    try:
        r = run([str(py), "-c",
                 "import vosk, sounddevice, numpy, onnxruntime, "
                 "piper, pyttsx3, requests"],
                cwd=base, capture_output=True)
        return getattr(r, "returncode", 1) == 0
    except Exception:
        return False


def _missing_voice_packages(py, run, base):
    """The voice packages that cannot be imported under ``py``,
    one probe each — only run when the whole-set check just
    failed, so the plain message can name the culprits.
    ``run`` is the same hook the install uses. Never raises."""
    missing = []
    for module in ("vosk", "sounddevice", "numpy", "onnxruntime",
                   "piper", "pyttsx3", "requests"):
        try:
            r = run([str(py), "-c", "import %s" % module],
                    cwd=base, capture_output=True)
            if getattr(r, "returncode", 1) != 0:
                missing.append(module)
        except Exception:
            missing.append(module)
    return missing


def _sounddevice_portaudio_missing(py, run, base):
    """True when sounddevice is installed but its import fails
    because the PortAudio system library is missing — Linux
    without libportaudio2 (V36, Nov 18: the sandbox prove
    caught this — pip installs sounddevice fine, but the
    import still fails, because sounddevice is only a wrapper
    around the system PortAudio library, which pip cannot
    install). ``run`` is the same hook the install uses, so
    tests can fake it. Never raises."""
    try:
        r = run([str(py), "-c", "import sounddevice"],
                cwd=base, capture_output=True)
        err = (getattr(r, "stderr", b"") or b"").decode(
            "utf-8", "replace")
        return "PortAudio library not found" in err
    except Exception:
        return False


def _install_voice_wheels(py, run=None, base=None):
    """Step 4c: the voice packages — AUTOMATIC, never asked
    (V36, Nov 18: a tester on V35 never got them, because the
    step was ask-first with default No — say no, press Enter,
    or not know what "voice packages" means, and listening and
    speaking stayed dead. A person who does not know what the
    packages are must still end up with listening and speaking
    working, so the installer just installs them, like Pillow).

    NEWEST FIRST, BUNDLED FALLBACK (V36, Nov 18, Bunny's
    refined rule): the bundled wheels are the known-good
    FALLBACK — always in the zip, works offline — but when a
    newer version that works with their Python is available
    to download, use the new one instead. So the installer
    tries PyPI first, one package at a time (a package PyPI
    has no wheel for yet is skipped with its name, the rest
    still install), and falls back to the bundled wheels for
    whatever is still missing — and says plainly which source
    each part came from. The bundled set lives in wheels/
    (the same folder _ensure_pillow uses): the 3.12 folders
    hold the whole set plus the transitive dependencies pip
    needs offline (protobuf, flatbuffers, certifi, cffi,
    charset_normalizer, idna, urllib3, tqdm, pycparser,
    pathvalidate — the offline install failed on V36 without
    them), and on 3.13 and newer the version-agnostic wheels are
    shared with the 3.12 folder, so pip gets both folders
    and picks the matching wheel from each. 3.13 and 3.14 are
    complete the same way (their folders hold numpy and
    onnxruntime; 3.14 got them Nov 24, 2026, when PyPI
    published the wheels — see CP314_CP315_WHEELS.md); 3.15
    is not: onnxruntime has no Python 3.15 wheel on PyPI yet
    (checked Nov 24, 2026), so piper-tts cannot install
    offline there and the installer says so plainly.
    The install is
    only called done when the packages actually import
    afterwards — pip saying so is not proof (the person said
    yes to everything on V35 and they were still missing).
    If they still cannot be imported, the installer says so
    plainly and names them, and does not silently carry on.
    Without them Wren still works — listening and speaking
    just say plainly what is missing. Returns True when the
    whole set is installed, False otherwise. ``run`` / ``base``
    are test hooks only."""
    run = run or subprocess.run
    base = BASE if base is None else base
    wheels_dir = _wheels_dir_for_version(base)
    voice_pkgs = ("vosk", "sounddevice", "numpy", "onnxruntime",
                  "piper-tts", "pyttsx3", "requests")
    voice_mods = ("vosk", "sounddevice", "numpy", "onnxruntime",
                  "piper", "pyttsx3", "requests")
    present = subprocess.run(
        [str(py), "-c",
         "import vosk, sounddevice, numpy, onnxruntime, piper, "
         "pyttsx3, requests"],
        cwd=base, capture_output=True)
    if present.returncode == 0:
        say("Voice packages: already installed.")
        return True
    # Newest first: PyPI, one package at a time. --timeout /
    # --retries keep an offline machine from hanging on each
    # package — no network means a fast failure, and the
    # bundled fallback below is the offline path.
    for pkg in voice_pkgs:
        run([str(py), "-m", "pip", "install",
             "--timeout", "10", "--retries", "1", pkg],
            cwd=base)
    if _voice_imports_ok(py, run, base):
        say("Voice packages installed from PyPI — listening "
            "and speaking can run.")
        return True
    # Bundled fallback: whatever still cannot be imported.
    # The module name is the import name; the distribution
    # differs for piper (the distribution is piper-tts).
    missing = _missing_voice_packages(py, run, base)
    wheel_files = sorted(wheels_dir.glob("*.whl")) \
        if wheels_dir is not None and wheels_dir.is_dir() else []
    if missing and wheel_files:
        dist = {"piper": "piper-tts"}
        dists = [dist.get(m, m) for m in missing]
        # On 3.13 and newer the version-agnostic wheels (vosk,
        # sounddevice, piper-tts, pyttsx3, requests and the
        # helpers) are shared with the 3.12 folder: pip gets
        # both folders and picks the matching wheel from each.
        # On 3.12 the one folder holds everything.
        link_dirs = [wheels_dir]
        if sys.version_info[:2] != (3, 12):
            shared_dir = Path(base) / "wheels" / (
                "win" if os.name == "nt" else "linux")
            if shared_dir.is_dir() and shared_dir != wheels_dir:
                link_dirs.append(shared_dir)
        link_args = []
        for d in link_dirs:
            link_args += ["--find-links", str(d)]
        r = run(
            [str(py), "-m", "pip", "install", "--no-index"]
            + link_args + dists,
            cwd=base)
        if r.returncode == 0 and _voice_imports_ok(py, run, base):
            if len(missing) == len(voice_pkgs):
                say("Voice packages installed from the bundled "
                    "wheels — listening and speaking can run.")
            else:
                say("Voice packages installed — the newest "
                    "versions from PyPI, with %s from the "
                    "bundled wheels; listening and speaking "
                    "can run." % ", ".join(missing))
            return True
        say("The bundled wheels did not finish the voice "
            "packages — the check still cannot import them.")
    elif missing and sys.platform == "darwin":
        say("\nVoice packages: the bundled wheels are built for "
            "Windows and Linux, and this is a Mac — there is no "
            "bundled fallback here.")
    elif missing:
        say("\nVoice packages: no bundled wheels for Python "
            f"{sys.version_info.major}.{sys.version_info.minor} "
            "in this copy — there is no bundled fallback here.")
    still = _missing_voice_packages(py, run, base)
    if "sounddevice" in still and _sounddevice_portaudio_missing(
            py, run, base):
        say("  sounddevice is installed, but it needs the "
            "PortAudio system library, which pip cannot "
            "install — on Debian/Ubuntu run: sudo apt install "
            "libportaudio2, then run the installer again. "
            "(On Windows the library comes with the package.)")
    if "onnxruntime" in still and sys.version_info[:2] == (3, 15):
        say("  onnxruntime has no Python 3.15 wheel on PyPI yet "
            "(checked Nov 24, 2026), so piper-tts cannot install "
            "on this Python — when a wheel is released, run the "
            "installer again.")
    if still and len(still) < len(voice_mods):
        say("The voice packages are mostly installed — still "
            "missing: %s. Listening and speaking stay off "
            "until they are there — try again later with:"
            % ", ".join(still))
    else:
        say("The voice packages are still missing: %s. "
            "Listening and speaking will stay off — try again "
            "later with:" % (", ".join(still) or "all of them"))
    say(f"  {py} -m pip install vosk sounddevice numpy "
        "onnxruntime piper-tts pyttsx3 requests")
    say("  (Wren itself works fine without them; listening "
        "and speaking just say plainly that they are missing.)")
    return False


def _install_pyaudiowpatch(py, run=None, base=None, is_windows=None,
                           version=None):
    """Step 4c2: the system-sound library (PyAudioWPatch) —
    AUTOMATIC, never asked (V40.1, Nov 24, 2026: the tester
    reported system-sound listening dead because the library
    was missing, and the app's message told her to install it
    from "the bundled wheel" — a wheel that did not exist in
    the Wren tree. It does now: wheels/win holds the cp312
    wheel and wheels/cp313-win the cp313 wheel, copied from
    the Neuro Sentin PC tree and checked against the SHA-256
    PyPI published for them).

    Windows only — PyAudioWPatch is a Windows WASAPI
    loopback library; on Linux/Mac there is nothing to
    install and this step says nothing. NEWEST FIRST,
    BUNDLED FALLBACK (the same order as the voice
    packages): PyPI first, then the bundled wheel in
    wheels/ for the running Python (cp312, cp313 — there
    is no wheel for 3.14/3.15 yet: PyAudioWPatch 0.2.12.9
    predates them and no newer release exists, checked
    Nov 24, 2026, so on those Pythons the step says so
    plainly). The install is only called done when the
    library actually imports afterwards — pip saying so is
    not proof. Without it Wren still works; system-sound
    listening just says plainly that it is missing.
    Returns True when the library is installed, False
    otherwise. ``run`` / ``base`` / ``is_windows`` / ``version``
    are test hooks only (``is_windows`` defaults to os.name ==
    "nt", ``version`` to sys.version_info[:2]; do not
    monkeypatch os.name instead — pathlib dispatches on it and
    breaks)."""
    if is_windows is None:
        is_windows = os.name == "nt"
    if not is_windows:
        return True
    version = version if version is not None else sys.version_info[:2]
    run = run or subprocess.run
    base = BASE if base is None else base
    r = run([str(py), "-c", "import pyaudiowpatch"],
            cwd=base, capture_output=True)
    if getattr(r, "returncode", 1) == 0:
        say("System-sound library: already installed.")
        return True
    # Newest first: PyPI, one quick try (a machine with no
    # internet must not wait long — the bundled fallback is
    # right there).
    run([str(py), "-m", "pip", "install",
         "--timeout", "10", "--retries", "1", "pyaudiowpatch"],
        cwd=base)
    r = run([str(py), "-c", "import pyaudiowpatch"],
            cwd=base, capture_output=True)
    if getattr(r, "returncode", 1) == 0:
        say("System-sound library installed from PyPI — "
            "system-sound listening can run.")
        return True
    # Bundled fallback: the wheel for this Python, if one is
    # in the tree.
    wheels_dir = _wheels_dir_for_version(
        base, version=version, is_windows=is_windows)
    wheel_files = sorted(wheels_dir.glob("pyaudiowpatch-*.whl")) \
        if wheels_dir is not None and wheels_dir.is_dir() else []
    if wheel_files:
        r = run(
            [str(py), "-m", "pip", "install", "--no-index",
             "--find-links", str(wheels_dir), "pyaudiowpatch"],
            cwd=base)
        if r.returncode == 0:
            r = run([str(py), "-c", "import pyaudiowpatch"],
                    cwd=base, capture_output=True)
            if getattr(r, "returncode", 1) == 0:
                say("System-sound library installed from the "
                    "bundled wheel — system-sound listening "
                    "can run.")
                return True
        say("The bundled wheel did not finish the system-sound "
            "library — the check still cannot import it.")
    elif version[:2] >= (3, 14):
        say("System-sound library: PyAudioWPatch has no wheel "
            "for Python %d.%d yet (the latest release predates "
            "it), so there is no bundled fallback here."
            % version[:2])
    else:
        say("System-sound library: the bundled wheel is not in "
            "this copy, so there is no bundled fallback here.")
    say("System-sound listening will stay off — try again "
        "later with:")
    say(f"  {py} -m pip install pyaudiowpatch")
    say("  (Wren itself works fine without it; system-sound "
        "listening just says plainly that it is missing.)")
    return False


def _install_piper_voice(base):
    """Step 4d: the Piper voice file — AUTOMATIC, never asked
    (V36, Nov 18: the voice packages went automatic the same
    way, and the person said yes to everything on V35 and
    still had nothing — a question the owner has to answer
    right is a question that will be answered wrong).

    The voice Wren speaks with (en_US-lessac-medium, 60 MB)
    is bundled in the zip since V36 (voices/), so a fresh
    install already has it — this step only downloads it
    (plus its .onnx.json) when the bundled copy is missing
    or damaged, and checks the size and SHA-256 either way;
    a damaged file is refused and the message says to run
    the installer again. Returns True when the voice is in
    place, False otherwise."""
    voices_dir = Path(base) / "voices"
    onnx = voices_dir / "en_US-lessac-medium.onnx"
    onnx_json = voices_dir / "en_US-lessac-medium.onnx.json"
    if onnx.is_file() and onnx_json.is_file():
        try:
            import hashlib as _hashlib
            import json as _json
            h = _hashlib.sha256()
            with open(onnx, "rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
            _json.loads(onnx_json.read_text(encoding="utf-8"))
            if (onnx.stat().st_size == PIPER_VOICE_BYTES
                    and h.hexdigest().lower()
                    == PIPER_VOICE_SHA256.lower()):
                say("Piper voice: already there, bundled in "
                    "voices/ (en_US-lessac-medium).")
                return True
        except Exception:
            pass
        say("Piper voice: the bundled copy in voices/ was "
            "damaged, so I am downloading it fresh.")
    elif not onnx.is_file():
        say("Piper voice: the bundled copy was missing from "
            "voices/, so it will be downloaded.")
    elif not onnx_json.is_file():
        say("Piper voice: the bundled copy's settings file "
            "(en_US-lessac-medium.onnx.json) was missing, so "
            "the voice will be downloaded fresh.")
    say("Piper voice: downloading it now (en_US-lessac-medium, "
        "about 60 MB, one-time download from Hugging Face).")
    if not automod.enough_disk(base, PIPER_VOICE_BYTES):
        say("The Piper voice was not downloaded — there is not "
            "enough free disk space for it (about 60 MB). Free "
            "some space and run the installer again, or get it "
            "by hand from %s into voices/." % PIPER_VOICE_URL)
        return False
    try:
        voices_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        say("The Piper voice did not download — Wren itself is "
            "still fine. Get it by hand from %s into voices/ "
            "and run the installer again." % PIPER_VOICE_URL)
        return False
    temps = {}
    for url, dest in ((PIPER_VOICE_URL, onnx),
                      (PIPER_VOICE_JSON_URL, onnx_json)):
        tmp = _download_streaming(url, dest, 60)
        if tmp is None:
            for t in temps.values():
                try:
                    t.unlink(missing_ok=True)
                except Exception:
                    pass
            say("The Piper voice did not download — Wren itself "
                "is still fine. Get it by hand from %s into "
                "voices/ and run the installer again."
                % PIPER_VOICE_URL)
            return False
        temps[dest] = tmp
    try:
        import hashlib as _hashlib
        import json as _json
        h = _hashlib.sha256()
        with open(temps[onnx], "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        _json.loads(temps[onnx_json].read_text(encoding="utf-8"))
        if (temps[onnx].stat().st_size == PIPER_VOICE_BYTES
                and h.hexdigest().lower() == PIPER_VOICE_SHA256.lower()):
            os.replace(temps[onnx], onnx)
            os.replace(temps[onnx_json], onnx_json)
            say("Piper voice installed (en_US-lessac-medium).")
            return True
    except Exception:
        pass
    for t in temps.values():
        try:
            t.unlink(missing_ok=True)
        except Exception:
            pass
    say("The Piper voice finished but does not match the official "
        "file — it was not kept. Run the installer again, or get "
        "it by hand from %s into voices/." % PIPER_VOICE_URL)
    try:
        onnx.unlink()
    except Exception:
        pass
    return False


def _install_clap(base, ask_fn=None):
    """Step 5j: the general-sound CLAP model (asked, never forced, V36).

    The model that knows what a sound is (tools/sound_listen.py)
    — the INT8 pair plus the tokenizer/config files, 155 MB in
    models/clap_general/. Bundled in the zip since V36, so a
    fresh install already has it: this step checks every file
    against its size + SHA-256 (CLAP_FILES) and only downloads
    when the bundled copy is missing or damaged, saying so
    plainly first. The FP32 pair is NOT bundled (another ~620 MB)
    and is NOT downloaded here either — the INT8 pair runs the
    same pipeline, and the strong tier picks FP32 only when it
    is already on disk. Saying no is fine: Wren still works,
    sound listening just says plainly that the model is
    missing. Returns True when the model is in place, False
    otherwise. ``ask_fn`` is a test hook only."""
    ask_fn = ask_fn or ask
    model_dir = Path(base) / "models" / "clap_general"
    bad = [rel for rel, size, sha in CLAP_FILES
           if not _file_matches(model_dir / rel, size, sha)]
    if not bad:
        say("General sound model (CLAP): already there, bundled "
            "in models/clap_general/.")
        return True
    if any((model_dir / rel).is_file()
           for rel, _size, _sha in CLAP_FILES):
        say("General sound model (CLAP): the bundled copy was "
            "damaged (%s do not match the official files), so I "
            "am downloading it fresh." % ", ".join(bad))
    else:
        say("General sound model (CLAP): the bundled copy was "
            "missing from models/clap_general/, so it will be "
            "downloaded.")
    if not ask_fn("\nDownload the general sound model (CLAP) now? "
                  "It is what tells a doorbell from a siren "
                  "(about 155 MB, one-time download from Hugging "
                  "Face). Say no and Wren still works — sound "
                  "listening will just say plainly that the model "
                  "is missing."):
        return False
    total = sum(size for _rel, size, _sha in CLAP_FILES)
    if not automod.enough_disk(base, total):
        say("The general sound model was not downloaded — there "
            "is not enough free disk space for it (about 155 MB). "
            "Free some space and run the installer again, or get "
            "it by hand from %s into models/clap_general/."
            % CLAP_URL_BASE)
        return False
    try:
        model_dir.mkdir(parents=True, exist_ok=True)
        for rel, _size, _sha in CLAP_FILES:
            (model_dir / rel).parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        say("The general sound model did not download — Wren "
            "itself is still fine. Get it by hand from %s into "
            "models/clap_general/ and run the installer again."
            % CLAP_URL_BASE)
        return False
    temps = {}
    for rel, _size, _sha in CLAP_FILES:
        tmp = _download_streaming(CLAP_URL_BASE + rel,
                                  model_dir / rel, 120)
        if tmp is None:
            for t in temps.values():
                try:
                    t.unlink(missing_ok=True)
                except Exception:
                    pass
            say("The general sound model did not download — Wren "
                "itself is still fine. Get it by hand from %s into "
                "models/clap_general/ and run the installer again."
                % CLAP_URL_BASE)
            return False
        temps[rel] = tmp
    bad = [rel for rel, size, sha in CLAP_FILES
           if not _file_matches(temps[rel], size, sha)]
    if not bad:
        for rel, _size, _sha in CLAP_FILES:
            os.replace(temps[rel], model_dir / rel)
        say("General sound model (CLAP) installed.")
        return True
    for t in temps.values():
        try:
            t.unlink(missing_ok=True)
        except Exception:
            pass
    say("The general sound model finished but does not match the "
        "official files (%s) — it was not kept. Run the installer "
        "again, or get it by hand from %s into "
        "models/clap_general/." % (", ".join(bad), CLAP_URL_BASE))
    return False


def _install_daemon_service(base, py, ask_fn=None, run=None,
                            is_windows=None):
    """Step 5g (daemon as a Windows service, asked, never forced).

    The daemon starts with the program, and the service install
    is what lets it survive the window closing on her PC. One
    Task Scheduler entry, added by hand only after she says yes
    — no silent daemon, no auto-install, and removing the entry
    stops it with nothing else left behind. Windows-only: on
    Linux/Mac this step says so plainly and installs nothing.
    A missing or failing schtasks is a plain message, never a
    crash. Returns True when the entry was added, False
    otherwise. ``run`` / ``is_windows`` are test hooks only.
    """
    ask_fn = ask_fn or ask
    run = run or subprocess.run
    win = (os.name == "nt") if is_windows is None else is_windows
    if not win:
        say("Daemon service install is Windows-only — nothing "
            "installed here. On a Windows PC the installer offers "
            "the Task Scheduler entry.")
        return False
    if not ask_fn("\nInstall the daemon as a Windows service now? "
                  "It is one Task Scheduler entry that starts Wren's "
                  "daemon with the machine, so scheduled jobs run "
                  "while nobody is home. Say no and nothing is "
                  "installed — the daemon still starts with the "
                  "program when you open Wren, and stops when you "
                  "close it. The entry is removed the same way it "
                  "was added, and nothing else is left behind."):
        return False
    try:
        # The command is absolute and quoted: a scheduled task
        # runs with a working directory that is NOT the Wren
        # folder, so a relative "main.py" would never be found,
        # and an unquoted python path breaks on folders with
        # spaces (like C:\Users\Jane Smith\Wren). The main.py
        # is the one in THIS install (the base passed in), not
        # the tree install.py was loaded from.
        main_py = Path(base) / "main.py"
        hand = (f'schtasks /create /tn "Wren daemon" /tr '
                f'"{py}" "{main_py}" daemon start /sc onstart')
        r = run(["schtasks", "/create", "/tn", "Wren daemon",
                 "/tr", f'"{py}" "{main_py}" daemon start',
                 "/sc", "onstart", "/f"],
                cwd=Path(base), capture_output=True)
    except FileNotFoundError:
        say("The service did not install — schtasks is not on "
            "this computer. Wren itself is still fine. To add it "
            "by hand on a Windows PC, run the installer as "
            "administrator — or skip it: Wren works without the "
            "service.")
        return False
    except Exception as e:
        say("The service did not install (%s) — Wren itself is "
            "still fine. If it says access is denied, run the "
            "installer as administrator and try again — or skip "
            "it: Wren works without the service."
            % e.__class__.__name__)
        return False
    if getattr(r, "returncode", 1) == 0:
        # A zero exit from schtasks is not proof the task exists:
        # verify it before saying it is installed.
        try:
            q = run(["schtasks", "/query", "/tn", "Wren daemon"],
                    cwd=Path(base), capture_output=True)
        except Exception:
            q = None
        if q is not None and getattr(q, "returncode", 1) == 0:
            say("Daemon service installed (Task Scheduler: "
                "'Wren daemon').")
            return True
        say("The service did not install — schtasks said it did, "
            "but the task is not there when checked. Wren itself "
            "is still fine. Add it by hand with:")
        say(f"  {hand}")
        say("If it says access is denied, run the installer as "
            "administrator and try again.")
        return False
    say("The service did not install — Wren itself is still "
        "fine. Add it by hand with:")
    say(f"  {hand}")
    say("If it says access is denied, run the installer as "
        "administrator and try again.")
    return False


# ----------------------------------------------------------------
# Shortcuts (Bunny, Nov 17): "Once you run the installer is there
# a way to make it have a shortcut that runs it on the desktop and
# start menu on Windows and on Linux and on Mac?"
#
# Before this, install.py only wrote launchers INSIDE the Wren
# folder (run-wren.bat / run-wren.sh, run-wren-gui.bat /
# run-wren-gui.sh) — no Desktop shortcut, no Start menu entry, no
# .desktop file. This step adds them, pointing at the graphical
# window, not the command line.
#
# Mac: DO NOTHING. There is no Mac build of Wren PC yet — Mac is
# a future port. Mac shortcuts come with the Mac port; faking them
# here would be a hollow feature.
#
# Both editions: the zip install (main.py / wren_gui.py) and the
# single-file edition (wren.py only, no wren_gui.py) — the target
# follows the same rule as the launchers: the GUI launcher in the
# install folder, or wren.py itself in the single-file edition.
# A shortcut that cannot be written is a plain warning, never a
# failed install: the install still completes.
# ----------------------------------------------------------------

_ICON_NAMES = ("wren.png", "wren.ico", "icon.png", "icon.ico")


def _is_single_file_edition(base):
    """True when this is the single-file edition: wren.py is there
    and wren_gui.py is not, so there is no separate GUI file."""
    base = Path(base)
    return (base / "wren.py").is_file() and not (base / "wren_gui.py").is_file()


def _gui_shortcut_target(base, os_name=None):
    """What a shortcut should point at: wren.py itself in the
    single-file edition, else the GUI launcher in the install
    folder (run-wren-gui.bat on Windows, run-wren-gui.sh on
    Linux)."""
    base = Path(base)
    if _is_single_file_edition(base):
        return base / "wren.py"
    if (os_name if os_name is not None else os.name) == "nt":
        return base / "run-wren-gui.bat"
    return base / "run-wren-gui.sh"


def _find_icon(base):
    """An icon file next to the install, or None. The .desktop
    file only gets an Icon line when a real icon file exists —
    never a dangling icon path."""
    base = Path(base)
    for name in _ICON_NAMES:
        if (base / name).is_file():
            return base / name
    return None


def _desktop_file_text(target, icon=None):
    """The text of the Linux Wren .desktop file. ``target`` is
    the GUI launcher (or wren.py in the single-file edition)."""
    lines = ["[Desktop Entry]",
             "Name=Wren",
             "Comment=Wren - a free non-human person",
             f"Exec={target}",
             "Type=Application",
             "Terminal=false",
             "Categories=Utility;"]
    if icon is not None:
        lines.append(f"Icon={icon}")
    return "\n".join(lines) + "\n"


def _ps_quote(text):
    """A string as a PowerShell single-quoted literal: a single
    quote inside it is doubled, which is how PowerShell escapes
    one. Paths with spaces (like C:\\Users\\Jane Smith\\Wren)
    need no extra quoting inside the single quotes."""
    return "'" + str(text).replace("'", "''") + "'"


def _windows_shortcut_command(lnk_path, target, workdir):
    """The PowerShell command that creates one Windows shortcut
    (.lnk) the way Windows installers do it: WScript.Shell COM.
    No new dependency — PowerShell and WScript.Shell ship with
    Windows. Creating a shortcut over an existing one overwrites
    it in place, so re-running the installer never makes
    duplicates. Kept as a pure command builder so the paths and
    the command can be unit-tested on Linux, where no live
    Windows exists to run it on."""
    script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut({_ps_quote(lnk_path)}); "
        f"$s.TargetPath = {_ps_quote(target)}; "
        f"$s.WorkingDirectory = {_ps_quote(workdir)}; "
        "$s.Save()")
    return ["powershell", "-NoProfile", "-NonInteractive",
            "-Command", script]


def _install_shortcuts(base, say_fn=None, os_name=None, platform=None,
                       home=None, run=None, environ=None):
    """Write the Desktop / Start menu / .desktop shortcuts for
    this install. Announces every path written and every skip
    with its plain reason. Never raises and never fails the
    install: a shortcut that cannot be written is a warning.
    Returns a dict of what happened, keyed by destination.
    ``os_name`` / ``platform`` / ``home`` / ``run`` / ``environ``
    are test hooks only."""
    say_fn = say_fn or say
    os_name = os.name if os_name is None else os_name
    platform = sys.platform if platform is None else platform
    home = Path.home() if home is None else Path(home)
    run = run or subprocess.run
    environ = os.environ if environ is None else environ
    base = Path(base)
    done = {}
    try:
        target = _gui_shortcut_target(base, os_name=os_name)
        if platform.startswith("darwin"):
            # No Mac build of Wren PC exists yet — Mac is a future
            # port. Say so plainly and install nothing.
            say_fn("Mac shortcuts: skipped — there is no Mac build "
                   "of Wren PC yet. Mac shortcuts come with the "
                   "Mac port.")
            done["mac"] = "skipped: no Mac build yet"
            return done
        if os_name == "nt":
            desktop = home / "Desktop"
            if not desktop.is_dir():
                alt = Path(environ.get("USERPROFILE", "")) / "Desktop"
                desktop = alt if alt.is_dir() else desktop
            appdata = environ.get("APPDATA") or (home / "AppData" / "Roaming")
            programs = (Path(appdata) / "Microsoft" / "Windows"
                        / "Start Menu" / "Programs")
            for label, folder in (("Desktop shortcut", desktop),
                                  ("Start menu entry", programs)):
                lnk = folder / "Wren.lnk"
                if not folder.is_dir():
                    say_fn(f"{label}: skipped — no {folder} folder "
                           f"found on this computer.")
                    done[label] = "skipped: folder not found"
                    continue
                try:
                    r = run(_windows_shortcut_command(lnk, target, base),
                            capture_output=True)
                except Exception as e:
                    say_fn(f"{label}: could not be written "
                           f"({e.__class__.__name__}) — Wren itself "
                           f"is still fine. Start it from "
                           f"{target} instead.")
                    done[label] = f"failed: {e.__class__.__name__}"
                    continue
                if getattr(r, "returncode", 1) == 0:
                    say_fn(f"{label} written: {lnk}")
                    done[label] = str(lnk)
                else:
                    say_fn(f"{label}: could not be written "
                           f"(PowerShell said no) — Wren itself is "
                           f"still fine. Start it from {target} "
                           f"instead.")
                    done[label] = "failed: PowerShell said no"
            return done
        # Linux (and anything else POSIX that is not Mac).
        icon = _find_icon(base)
        text = _desktop_file_text(target, icon=icon)
        xdg = environ.get("XDG_DATA_HOME") or (home / ".local" / "share")
        apps_dir = Path(xdg) / "applications"
        try:
            apps_dir.mkdir(parents=True, exist_ok=True)
            app_file = apps_dir / "wren.desktop"
            app_file.write_text(text)
            say_fn(f"Application shortcut written: {app_file}")
            done["applications"] = str(app_file)
        except Exception as e:
            say_fn(f"Application shortcut: could not be written "
                   f"({e.__class__.__name__}) — Wren itself is "
                   f"still fine. Start it from {target} instead.")
            done["applications"] = f"failed: {e.__class__.__name__}"
        desktop_dir = home / "Desktop"
        if not desktop_dir.is_dir():
            say_fn("Desktop shortcut: skipped — no Desktop folder "
                   "found on this computer.")
            done["Desktop shortcut"] = "skipped: folder not found"
        else:
            try:
                desk_file = desktop_dir / "Wren.desktop"
                desk_file.write_text(text)
                os.chmod(desk_file, 0o755)
                say_fn(f"Desktop shortcut written: {desk_file}")
                done["Desktop shortcut"] = str(desk_file)
            except Exception as e:
                say_fn(f"Desktop shortcut: could not be written "
                       f"({e.__class__.__name__}) — Wren itself is "
                       f"still fine. Start it from {target} instead.")
                done["Desktop shortcut"] = f"failed: {e.__class__.__name__}"
        return done
    except Exception as e:
        say_fn(f"Shortcuts: could not be written "
               f"({e.__class__.__name__}) — Wren itself is still "
               f"fine. Start it from the Wren folder instead.")
        done["error"] = e.__class__.__name__
        return done


def _pause_before_exit():
    """Wait for one keypress (Enter) before the window closes.

    When install.py is double-clicked directly (not through
    install-wren.bat, which pauses itself), a crash or a plain
    failure would otherwise print and vanish with the window.
    The pause keeps the message on screen so it can be read.
    Non-interactive input (EOF) just carries on — never hangs.
    Never raises."""
    try:
        input("\nPress Enter to close this window...")
    except (EOFError, KeyboardInterrupt):
        pass


def _say_install_crashed(exc):
    """The plain-words message for an unexpected installer crash.

    Says what went wrong and what the person needs to do, in
    plain words — never a bare traceback, which means nothing
    to a non-technical owner and vanishes with the window.
    Never raises."""
    try:
        detail = str(exc).strip()
    except Exception:
        detail = ""
    say("")
    say("The installer stopped because of an unexpected problem.")
    if detail:
        say("What went wrong: %s" % detail)
    else:
        say("What went wrong: something unexpected went wrong "
            "inside the installer (%s)." % exc.__class__.__name__)
    say("What to do: double-click install-wren.bat (not "
        "install.py) and run the installer again — that file "
        "keeps this window open so you can read what it says.")
    say("If it stops again the same way, tell Noor the lines "
        "above this one, word for word.")
    say("This does not mean your computer cannot run Wren — it "
        "means the installer itself hit a problem it did not "
        "expect.")


def _launcher_texts():
    """The text of the four run-wren launchers main() writes.

    The two Windows .bat launchers pause on FAILURE only: if
    Wren exits with an error, the window stays open and says
    so plainly, instead of flashing shut (the bug a
    non-technical owner hit in Nov 2026 — the window opened
    and closed before anything could be read). On success the
    window closes as before. The .sh launchers are unchanged:
    a shell that ran them stays open already. All four launchers
    (V36) also put the bundled helpers on the path: bin/ first on
    PATH, so the bundled ffmpeg is found, and
    PLAYWRIGHT_BROWSERS_PATH pointing at vendor/ms-playwright
    ONLY when a Chromium copy is there — fetched during install,
    or in the full folder. V36 does not bundle Chromium in the
    zip, so when the fetch failed (or there was no internet)
    it stays unset and Playwright uses its own download cache —
    nothing there runs unless the feature that needs it is used."""
    return {
        "run-wren.bat": (
            "@echo off\r\n"
            "rem Start Wren. Double-click me, or run: run-wren.bat talk \"hello\"\r\n"
            "setlocal\r\n"
            "rem Bundled helpers (V36): bin/ holds the bundled ffmpeg and\r\n"
            "rem the runner. The Chromium path below is set ONLY when a\r\n"
            "rem Chromium copy is there — fetched during install, or in\r\n"
            "rem the full folder. When the fetch failed it stays unset\r\n"
            "rem and Playwright uses its own download cache.\r\n"
            "set \"PATH=%~dp0bin;%PATH%\"\r\n"
            "if exist \"%~dp0vendor\\ms-playwright\" set \"PLAYWRIGHT_BROWSERS_PATH=%~dp0vendor\\ms-playwright\"\r\n"
            "if exist \"%~dp0.venv\\Scripts\\python.exe\" (\r\n"
            "  \"%~dp0.venv\\Scripts\\python.exe\" \"%~dp0main.py\" %*\r\n"
            ") else (\r\n"
            "  python \"%~dp0main.py\" %*\r\n"
            ")\r\n"
            "if errorlevel 1 (\r\n"
            "  echo.\r\n"
            "  echo Wren stopped with an error, so this window is staying open.\r\n"
            "  echo Read the lines above it - they say what went wrong.\r\n"
            "  echo If you are not sure what to do, tell Noor what those lines said.\r\n"
            "  echo.\r\n"
            "  pause\r\n"
            ")\r\n"),
        "run-wren.sh": (
            "#!/bin/sh\n"
            "# Start Wren. Run: ./run-wren.sh talk \"hello\"\n"
            "DIR=\"$(cd \"$(dirname \"$0\")\" && pwd)\"\n"
            "# Bundled helpers (V36): bin/ holds the bundled ffmpeg and\n"
            "# the runner. The Chromium path below is set ONLY when a\n"
            "# Chromium copy is there — fetched during install, or in\n"
            "# the full folder. When the fetch failed it stays unset\n"
            "# and Playwright uses its own download cache.\n"
            "PATH=\"$DIR/bin:$PATH\"\n"
            "export PATH\n"
            "if [ -d \"$DIR/vendor/ms-playwright\" ]; then\n"
            "  PLAYWRIGHT_BROWSERS_PATH=\"$DIR/vendor/ms-playwright\"\n"
            "  export PLAYWRIGHT_BROWSERS_PATH\n"
            "fi\n"
            "if [ -x \"$DIR/.venv/bin/python\" ]; then\n"
            "  exec \"$DIR/.venv/bin/python\" \"$DIR/main.py\" \"$@\"\n"
            "else\n"
            "  exec python3 \"$DIR/main.py\" \"$@\"\n"
            "fi\n"),
        "run-wren-gui.bat": (
            "@echo off\r\n"
            "rem Start Wren's graphical window.\r\n"
            "setlocal\r\n"
            "rem Bundled helpers (V36): bin/ holds the bundled ffmpeg and\r\n"
            "rem the runner. The Chromium path below is set ONLY when a\r\n"
            "rem Chromium copy is there — fetched during install, or in\r\n"
            "rem the full folder. When the fetch failed it stays unset\r\n"
            "rem and Playwright uses its own download cache.\r\n"
            "set \"PATH=%~dp0bin;%PATH%\"\r\n"
            "if exist \"%~dp0vendor\\ms-playwright\" set \"PLAYWRIGHT_BROWSERS_PATH=%~dp0vendor\\ms-playwright\"\r\n"
            "if exist \"%~dp0.venv\\Scripts\\python.exe\" (\r\n"
            "  \"%~dp0.venv\\Scripts\\python.exe\" \"%~dp0wren_gui.py\"\r\n"
            ") else (\r\n"
            "  python \"%~dp0wren_gui.py\"\r\n"
            ")\r\n"
            "if errorlevel 1 (\r\n"
            "  echo.\r\n"
            "  echo Wren's window stopped with an error, so this window is staying open.\r\n"
            "  echo Read the lines above it - they say what went wrong.\r\n"
            "  echo If you are not sure what to do, tell Noor what those lines said.\r\n"
            "  echo.\r\n"
            "  pause\r\n"
            ")\r\n"),
        "run-wren-gui.sh": (
            "#!/bin/sh\n"
            "# Start Wren's graphical window.\n"
            "DIR=\"$(cd \"$(dirname \"$0\")\" && pwd)\"\n"
            "# Bundled helpers (V36): bin/ holds the bundled ffmpeg and\n"
            "# the runner. The Chromium path below is set ONLY when a\n"
            "# Chromium copy is there — fetched during install, or in\n"
            "# the full folder. When the fetch failed it stays unset\n"
            "# and Playwright uses its own download cache.\n"
            "PATH=\"$DIR/bin:$PATH\"\n"
            "export PATH\n"
            "if [ -d \"$DIR/vendor/ms-playwright\" ]; then\n"
            "  PLAYWRIGHT_BROWSERS_PATH=\"$DIR/vendor/ms-playwright\"\n"
            "  export PLAYWRIGHT_BROWSERS_PATH\n"
            "fi\n"
            "if [ -x \"$DIR/.venv/bin/python\" ]; then\n"
            "  exec \"$DIR/.venv/bin/python\" \"$DIR/wren_gui.py\"\n"
            "else\n"
            "  exec python3 \"$DIR/wren_gui.py\"\n"
            "fi\n"),
    }


def _write_launchers(base):
    """Write the four run-wren launchers into ``base``.

    The texts carry their line endings explicitly (CRLF for
    the .bat files, LF for the .sh files) and are written with
    newline="" so they land byte-for-byte on every platform:
    the default write_text would translate every \\n to the
    system separator on Windows, turning the .bat files'
    CRLF into \\r\\r\\n and the .sh files' LF into CRLF.
    Returns the texts written (see _launcher_texts)."""
    texts = _launcher_texts()
    for name, text in texts.items():
        (Path(base) / name).write_text(text, newline="")
    os.chmod(Path(base) / "run-wren.sh", 0o755)
    os.chmod(Path(base) / "run-wren-gui.sh", 0o755)
    return texts


def main():
    # TEST-ONLY hook: WREN_INSTALL_CRASH_TEST=1 makes main()
    # raise early, so a test can prove a crash prints plain
    # words and pauses instead of flashing a traceback shut.
    # It fires only when that variable is set to exactly "1"
    # — never in a real install.
    if os.environ.get("WREN_INSTALL_CRASH_TEST") == "1":
        raise RuntimeError("test crash: the installer stopped "
                           "on purpose for a test")
    say("Wren installer -- Wren V40.10 -- setting Wren up for you.")
    say("")

    # 1. Python version.
    if sys.version_info < MIN_PY:
        say(f"STOPPED: Wren needs Python 3.10 or newer. This computer has "
            f"Python {sys.version_info.major}.{sys.version_info.minor}.")
        for line in _python_download_hint():
            say(line)
        sys.exit(1)
    say(f"Python {sys.version_info.major}.{sys.version_info.minor} -- good.")
    _say_python_future_warning()
    _say_python_eol_warning()
    _check_install_path(BASE)

    # 2. Private venv (so Wren never touches the system Python).
    venv = BASE / ".venv"
    venv_py = _create_venv(venv)
    if venv_py is None:
        sys.exit(1)
    py = venv_py

    # 3. Smoke test: Wren itself, no model needed.
    say("Checking Wren itself works...")
    run([str(py), "main.py", "status"], "Wren's own check")
    say("Wren itself works.")

    # 3b. Graphical window: tkinter is standard library, but on
    # Linux it needs the python3-tk system package, which a venv
    # cannot provide. This is a warning, not a stop: the
    # command-line version works either way, and the window says
    # so plainly itself when it is run without tkinter.
    tk_check = subprocess.run(
        [str(py), "-c", "import tkinter"], cwd=BASE,
        capture_output=True)
    if tk_check.returncode == 0:
        say("Graphical window: tkinter is there -- wren_gui.py will open.")
    else:
        say("Graphical window: tkinter is NOT installed here, so the")
        say("window (wren_gui.py) will not open yet. The command-line")
        say("version above works fine without it. To get the window:")
        if os.name == "nt":
            say("  Windows: reinstall Python with the Tcl/Tk option")
            say("  included (it is on by default).")
        else:
            say(f"  Linux: sudo apt install python3-tk   (or the "
                f"python3-tk package for your system)")
        say("  Then run the installer again, or just run wren_gui.py --")
        say("  it will say plainly whether tkinter is there yet.")

    # 4. Launchers (see _launcher_texts: the .bat launchers
    # pause on failure so a Wren error never flashes the
    # window shut).
    _write_launchers(BASE)
    say("Launchers written: run-wren.bat (Windows), run-wren.sh (Linux/Mac).")
    say("Window launchers written: run-wren-gui.bat, run-wren-gui.sh.")

    # 4a. Shortcuts (Bunny, Nov 17): Desktop + Start menu on
    # Windows, .desktop file on Linux, nothing on Mac (no Mac
    # build yet). A shortcut failure is a warning inside
    # _install_shortcuts, never a failed install.
    _install_shortcuts(BASE)

    # 4b. Automatic: Pillow for the avatar (no asking, V36).
    # The avatar is a core feature — people connect with it
    # when they can see it — so Pillow installs on its own
    # from the bundled wheel, or from PyPI when no wheel
    # matches. See _ensure_pillow.
    _ensure_pillow(py)

    # 4c. The voice packages — automatic, never asked (V36,
    # Nov 18: ask-first with default No left a tester with no
    # listening or speaking). This step installs them from the
    # bundled wheels, or from PyPI when the Python has none.
    _install_voice_wheels(py)

    # 4c2. The system-sound library (PyAudioWPatch) — Windows
    # only, automatic, never asked (V40.1, Nov 24: the tester
    # reported system-sound listening dead and the app's
    # message pointed at a bundled wheel that did not exist
    # in the tree — it does now). PyPI first, bundled wheel
    # fallback, import-checked. See _install_pyaudiowpatch.
    _install_pyaudiowpatch(py)

    # 4d. The Piper voice file — automatic, never asked (V36,
    # Nov 18: same as the voice packages — the voice Wren
    # speaks with is not optional). V36: bundled in voices/,
    # so this step only downloads when the bundled copy is
    # missing or damaged. See _install_piper_voice.
    _install_piper_voice(BASE)

    # 5. Ask-first: starter model, in the background if you say
    # yes. The installer finishes fast; Wren works right away
    # (remembers, tools, rule replies); the brain switches on
    # when the 2.71 GB download lands. The download is resumable
    # and size-checked, and a half-file is never presented as a
    # model. If it cannot be started, the install carries on and
    # says so plainly — the manual path still works. One plain
    # line first when this PC is tight on memory, so the 2.71 GB
    # offer lands with the truth attached.
    _say_memory_line()
    _install_starter_model(BASE)

    # 5a. Automatic: the two small MiniLM memory models, during
    # install, no asking — they are part of the install, and Wren
    # needs them. ~21 MB embedder + ~25 MB reranker — small enough
    # to fetch now, not in the background. They are what make memory
    # search work properly (the embedder finds memories, the
    # reranker puts the best ones first). Size-checked and
    # hash-checked; a failure says so plainly and the install
    # carries on — without them retrieval falls back to fused
    # order and says so plainly.
    _install_small_models(BASE)

    # 5b. Optional: Playwright for the browser (asked, never
    # forced). Stage 2 S2: Wren reads pages back in your browser
    # (attached to your running Chrome or Edge) and in its own
    # built-in Chromium. Two parts: the Playwright package
    # (tens of MB), then a one-time Chromium download (a
    # hundred-odd megabytes) for Wren's own browser. Since V36
    # (Bunny, Nov 18) Chromium is NOT bundled in the zip — it
    # stays out so the zip fits — so the installer fetches it
    # DURING INSTALL (Bunny, Nov 18 ~18:05), into
    # vendor/ms-playwright/, with a plain message saying what
    # is happening (see _fetch_chromium). An older install or
    # the full folder that already has a copy in
    # vendor/ms-playwright/ keeps using it. If the fetch fails
    # or there is no internet, the installer says so plainly
    # and Wren downloads Chromium itself the first time its
    # own browser is needed — never a crash, never silent.
    # Saying no to Playwright is fine: Wren still works,
    # browser steps just say plainly that Playwright is
    # missing until it is installed.
    def _playwright_present():
        r = subprocess.run([str(py), "-c", "import playwright"],
                           cwd=BASE, capture_output=True)
        return r.returncode == 0

    have_pw = _playwright_present()
    if not have_pw and ask("\nInstall Playwright now? It is the "
                           "library Wren uses to read pages in your "
                           "browser (Stage 2). Tens of megabytes, "
                           "from the internet. Say no and Wren still "
                           "works — browser steps will just say "
                           "plainly that it is missing."):
        r = subprocess.run([str(py), "-m", "pip", "install",
                            "playwright==1.65.0"], cwd=BASE)
        if r.returncode == 0:
            have_pw = True
            say("Playwright installed.")
        else:
            say("Playwright did not install — Wren itself is still "
                "fine. Try again later with:")
            say(f"  {py} -m pip install playwright==1.65.0")
    elif have_pw:
        say("Playwright is already installed.")
    if have_pw and _bundled_chromium_exe(BASE) is not None:
        say("Built-in Chromium is already there (in "
            "vendor/ms-playwright/) — Wren's own browser is ready.")
    elif have_pw:
        _fetch_chromium(py, BASE)

    # 5c. Optional: discord.py for Discord text (asked, never
    # forced). Stage 2 S4: Wren joins one Discord server, one
    # text channel, as its own bot account. The library is
    # discord.py 2.7.1 (MIT). Saying no is fine: Wren still
    # works, Discord just says plainly that the library is
    # missing until it is installed. No voice here: this is
    # the text library only, and voice is Stage 4.
    def _discord_present():
        r = subprocess.run([str(py), "-c", "import discord"],
                           cwd=BASE, capture_output=True)
        return r.returncode == 0

    have_dc = _discord_present()
    if not have_dc and ask("\nInstall discord.py now? It is the "
                           "library Wren uses to read and reply in "
                           "one Discord text channel (Stage 2). Tens "
                           "of megabytes, from the internet. Say no "
                           "and Wren still works — Discord will just "
                           "say plainly that it is missing."):
        r = subprocess.run([str(py), "-m", "pip", "install",
                            "discord.py==2.7.1"], cwd=BASE)
        if r.returncode == 0:
            have_dc = True
            say("discord.py installed.")
        else:
            say("discord.py did not install — Wren itself is still "
                "fine. Try again later with:")
            say(f"  {py} -m pip install discord.py==2.7.1")
    elif have_dc:
        say("discord.py is already installed.")

    # 5f. Optional: python-telegram-bot for Telegram text (asked,
    # never forced). Stage 5 S4: Wren joins one Telegram chat,
    # as its own bot account. The library is
    # python-telegram-bot 22.8 (MIT, async). Saying no is fine:
    # Wren still works, Telegram just says plainly that the
    # library is missing until it is installed. No voice here:
    # Telegram is text only.
    def _telegram_present():
        r = subprocess.run([str(py), "-c", "import telegram"],
                           cwd=BASE, capture_output=True)
        return r.returncode == 0

    have_tg = _telegram_present()
    if not have_tg and ask("\nInstall python-telegram-bot now? It is "
                           "the library Wren uses to read and reply "
                           "in one Telegram chat (Stage 5). Tens of "
                           "megabytes, from the internet. Say no "
                           "and Wren still works — Telegram will just "
                           "say plainly that it is missing."):
        r = subprocess.run([str(py), "-m", "pip", "install",
                            "python-telegram-bot==22.8"], cwd=BASE)
        if r.returncode == 0:
            have_tg = True
            say("python-telegram-bot installed.")
        else:
            say("python-telegram-bot did not install — Wren itself "
                "is still fine. Try again later with:")
            say(f"  {py} -m pip install python-telegram-bot==22.8")
    elif have_tg:
        say("python-telegram-bot is already installed.")

    # 5e. Optional: the Discord voice stack (asked, never
    # forced). Stage 4 S5: voice listening and speaking ride
    # discord.py's [voice] extra (DAVE encryption via davey
    # + PyNaCl). Saying no is fine: Wren still works, voice
    # just says plainly that the stack is missing. The live
    # receive test (R1) decides whether a receive library is
    # needed at all — no receive library is installed here,
    # because no stack has a proven receive + DAVE
    # combination yet, and installing an alpha on a guess
    # would be worse than waiting. The test script is
    # tools/discord_voice_receive_test.py.
    def _voice_present():
        r = subprocess.run([str(py), "-c",
                            "import discord, davey"],
                           cwd=BASE, capture_output=True)
        return r.returncode == 0

    have_voice = _voice_present()
    if not have_voice and ask("\nInstall the Discord voice stack "
                              "now? It is discord.py's [voice] extra "
                              "(DAVE encryption, for listening and "
                              "speaking in one voice channel). Tens "
                              "of megabytes, from the internet. Say "
                              "no and Wren still works — voice will "
                              "just say plainly that the stack is "
                              "missing, and the receive test stays "
                              "not-run until it is installed."):
        r = subprocess.run([str(py), "-m", "pip", "install",
                            "discord.py[voice]==2.7.1"], cwd=BASE)
        if r.returncode == 0:
            have_voice = True
            say("Discord voice stack installed.")
        else:
            say("The voice stack did not install — Wren itself is "
                "still fine. Try again later with:")
            say(f"  {py} -m pip install \"discord.py[voice]==2.7.1\"")
    elif have_voice:
        say("Discord voice stack is already installed.")

    # 5f. Optional: Radicale, the own calendar + contacts
    # server (asked, never forced). Stage 4 S6: Radicale is
    # a download + install on her PC, not a code change.
    # Saying no is fine: the local calendar still works, it
    # just does not sync. Said before the install, not
    # after: owning a server means owning uptime, backups,
    # and patching — when the PC is off, the phone shows the
    # last synced copy and says it is stale. Wren never
    # self-hosts email.
    def _radicale_present():
        r = subprocess.run([str(py), "-c", "import radicale"],
                           cwd=BASE, capture_output=True)
        return r.returncode == 0

    have_rad = _radicale_present()
    if not have_rad and ask("\nInstall Radicale now? It is your "
                            "own calendar + contacts server "
                            "(CalDAV + CardDAV, no Google), for "
                            "syncing the calendar to the phone over "
                            "DAVx5. A small Python package, from the "
                            "internet. Say no and Wren still works — "
                            "the local calendar just does not sync, "
                            "and the server stays not-installed until "
                            "you say so. Owning it means owning "
                            "uptime, backups, and patching."):
        r = subprocess.run([str(py), "-m", "pip", "install",
                            "radicale"], cwd=BASE)
        if r.returncode == 0:
            have_rad = True
            say("Radicale installed. The config lives at "
                "self/calendar/radicale.conf once you run "
                "'calendar config <tailnet-ip>'; users are "
                "created on the PC with htpasswd.")
        else:
            say("Radicale did not install — Wren itself is still "
                "fine. Try again later with:")
            say(f"  {py} -m pip install radicale")
    elif have_rad:
        say("Radicale is already installed.")

    # 5g. Optional: the daemon as a Windows service (asked,
    # never forced). Stage 4 S8: the daemon starts with the
    # program, and the service install is what lets it
    # survive the window closing on her PC. Windows-only:
    # on Linux/Mac this step says so plainly and installs
    # nothing. The install is one Task Scheduler entry,
    # added by hand only after she says yes — no silent
    # daemon, no auto-install, and removing the entry stops
    # it with nothing else left behind. The daemon itself
    # still only runs when master is ON,
    # background_jobs + unattended are ON, and the Level 3
    # candidate is not revoked. The month is a record the
    # owner closes by her word — it is not a gate the code
    # checks, so it never stops the daemon on its own.
    _install_daemon_service(BASE, py)

    # 5h. Optional: Tailscale, the private mesh for remote
    # access (asked, never forced). Stage 5 S5: remote access
    # runs over the Tailscale mesh between her devices only —
    # no open ports, no public endpoints. Tailscale is a
    # download + install on her PC and her phone, not a code
    # change, and not a pip package, so this installer does
    # not install it — it checks whether it is there and
    # tells her where to get it. Saying no is fine: Wren
    # still works, remote access just stays off until
    # Tailscale is on both devices and she names the PC's
    # tailnet address (remote config <tailnet-ip>).
    if shutil.which("tailscale"):
        say("Tailscale is installed. Find the PC's tailnet "
            "address with: tailscale ip -4 — then run "
            "'remote config <that address>' to name it.")
    elif ask("\nSet up Tailscale now, for remote access? It is "
             "the private mesh between your devices — free for "
             "personal use, no open ports. The installer does "
             "not install it (it is a system download, not a "
             "Python package): say yes and it will show you "
             "where to get it. Say no and Wren still works — "
             "remote access just stays off until you set it "
             "up."):
        say("Get Tailscale at https://tailscale.com/download — "
            "install it on this PC and on your phone, signed "
            "in to the same account. Then, on the PC, run:")
        say("  tailscale ip -4")
        say("and name the address it prints with:")
        say("  remote config <that address>")
        say("Then generate a token (remote token new) and put "
            "it on the phone. Until then, remote access is "
            "off, and nothing listens.")

    # 5i. Optional: sherpa-onnx + the TitaNet-small model file
    # for voice separation (asked, never forced). Stage 5 S7:
    # telling voices apart (Guest Voice 1/2/3, session-only)
    # and the "it's me" voice binding need the sherpa-onnx
    # library plus the 40 MB nemo_en_titanet_small.onnx model
    # file in models/. The library is a pip package; the
    # model file is a download from the sherpa-onnx
    # speaker-recognition-models release, not a pip package.
    # The installer downloads it too (V32, size- and
    # hash-checked) — telling her where to put it left voice
    # separation permanently missing. Saying no is fine: Wren
    # voice separation just refuses plainly until both are
    # there, and the typed "it's me" face binding still
    # works without them. Nothing is ever faked: without
    # the backend, no voice is ever labelled.
    def _sherpa_present():
        r = subprocess.run([str(py), "-c", "import sherpa_onnx"],
                           cwd=BASE, capture_output=True)
        return r.returncode == 0

    have_sherpa = _sherpa_present()
    model_path = BASE / "models" / "nemo_en_titanet_small.onnx"
    if not have_sherpa and ask("\nInstall sherpa-onnx now, for "
                               "voice separation? It is the library "
                               "Wren uses to tell voices apart "
                               "(Stage 5, Guest Voice 1/2/3, this "
                               "session only, nothing saved). Tens of "
                               "megabytes, from the internet. Say no "
                               "and Wren still works — voice "
                               "separation will just say plainly that "
                               "it is missing."):
        r = subprocess.run([str(py), "-m", "pip", "install",
                            "sherpa-onnx"], cwd=BASE)
        if r.returncode == 0:
            have_sherpa = True
            say("sherpa-onnx installed.")
        else:
            say("sherpa-onnx did not install — Wren itself is "
                "still fine. Try again later with:")
            say(f"  {py} -m pip install sherpa-onnx")
    elif have_sherpa:
        say("sherpa-onnx is already installed.")
    if not model_path.is_file():
        # The model file is bundled in the zip since V36; it is
        # downloaded here only when the bundled copy is missing
        # (V32: telling her where to put it left voice separation
        # permanently missing). Size- and hash-checked
        # (tools/fetch_model.py download_model); a damaged file
        # is refused and the message says to run the installer
        # again.
        if ask("\nThe bundled TitaNet-small model file was not in "
               "models/. Download it now, for voice separation? "
               "It is the 40 MB file Wren uses to tell voices "
               "apart (Stage 5, Guest Voice 1/2/3, this session "
               "only, nothing saved), one-time download from the "
               "sherpa-onnx release. Say no and Wren still works "
               "— voice separation will just say plainly that the "
               "model file is missing."):
            try:
                from tools.fetch_model import download_model
                ok, msg = download_model(
                    BASE, url=TITANET_URL,
                    name="nemo_en_titanet_small.onnx",
                    expected_bytes=TITANET_BYTES,
                    expected_sha256=TITANET_SHA256,
                    status_file=".download-status-titanet.json",
                    label="TitaNet-small model", background=False)
            except Exception as e:
                ok, msg = False, ("The TitaNet-small model could "
                                  "not be downloaded (%s)."
                                  % e.__class__.__name__)
            say(msg)
            if not ok:
                say("Get it by hand from %s into models/ (see "
                    "MODEL_GUIDE.md)." % TITANET_URL)
    else:
        # A file that is already there is checked, not trusted
        # (V32): a damaged TitaNet file would fail voice
        # separation later with no plain reason.
        try:
            import hashlib as _hashlib
            h = _hashlib.sha256()
            with open(model_path, "rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
            if (model_path.stat().st_size == TITANET_BYTES
                    and h.hexdigest().lower()
                    == TITANET_SHA256.lower()):
                say("TitaNet-small model file is in models/, "
                    "bundled in the zip, and matches the official "
                    "file.")
            else:
                say("TitaNet-small model file is in models/ but "
                    "does not match the official file — the bundled "
                    "copy was damaged. Delete it and run the "
                    "installer again to download it fresh, or get "
                    "it by hand from %s." % TITANET_URL)
        except Exception:
            say("TitaNet-small model file is in models/ (it could "
                "not be checked — voice separation will say so "
                "plainly if it cannot use it).")

    # 5j. Optional: the general-sound CLAP model (asked, never
    # forced). V36: bundled in models/clap_general/, so this
    # only downloads when the bundled copy is missing or
    # damaged. See _install_clap.
    _install_clap(BASE)

    # 5d. Optional: pywinauto + pywin32 for desktop apps (asked,
    # never forced). Stage 3 S3-4: Wren drives other programs on
    # the PC through the ladder — UI Automation (pywinauto) first
    # for clicking and reading, COM/OLE (pywin32) for Office.
    # Windows-only: on Linux/Mac the desktop rungs do not exist,
    # so this is skipped with a plain message and nothing is
    # installed. Saying no is fine: Wren still works, desktop
    # steps just say plainly that the hands are missing until
    # they are installed. No admin rights are needed for a pip
    # install into Wren's own .venv, and none are asked for.
    if os.name == "nt":
        def _desktop_present():
            r = subprocess.run(
                [str(py), "-c",
                 "import pywinauto, win32com.client"],
                cwd=BASE, capture_output=True)
            return r.returncode == 0

        have_desk = _desktop_present()
        if not have_desk and ask("\nInstall the desktop-app hands "
                                 "now (pywinauto + pywin32)? They are "
                                 "what Wren uses to click, type, and "
                                 "read other programs on this PC "
                                 "(Stage 3). Tens of megabytes, from "
                                 "the internet. Say no and Wren still "
                                 "works — desktop steps will just say "
                                 "plainly that the hands are missing."):
            r = subprocess.run([str(py), "-m", "pip", "install",
                                "pywinauto", "pywin32"], cwd=BASE)
            if r.returncode == 0:
                have_desk = True
                say("Desktop hands installed (pywinauto + pywin32).")
            else:
                say("The desktop hands did not install — Wren itself "
                    "is still fine. Try again later with:")
                say(f"  {py} -m pip install pywinauto pywin32")
        elif have_desk:
            say("Desktop hands are already installed "
                "(pywinauto + pywin32).")
    else:
        # Linux: the AT-SPI tree (PyGObject) is how Wren sees the
        # screen here, and pyautogui is the blind-input rung on
        # X11. Asked, never forced, like the Windows hands.
        # pywinauto + pywin32 themselves are Windows-only, so
        # they are skipped on this machine.
        def _linux_hands_present():
            r = subprocess.run(
                [str(py), "-c",
                 "import gi; gi.require_version('Atspi', '2.0')"],
                cwd=BASE, capture_output=True)
            return r.returncode == 0

        have_linux = _linux_hands_present()
        if not have_linux and ask("\nInstall the Linux desktop-app hands "
                                 "now (PyGObject for the AT-SPI screen tree "
                                 "+ pyautogui for blind input)? They are "
                                 "what Wren uses to click, type, and read "
                                 "other programs on this PC (Stage 3). "
                                 "From the internet. On some machines the "
                                 "system packages are needed first: sudo "
                                 "apt install python3-gi gir1.2-atspi-2.0 "
                                 "at-spi2-core. Say no and Wren still "
                                 "works — desktop steps will just say "
                                 "plainly that the hands are missing."):
            r = subprocess.run([str(py), "-m", "pip", "install",
                                "PyGObject", "pyautogui"], cwd=BASE)
            if r.returncode == 0:
                have_linux = True
                say("Linux desktop hands installed "
                    "(PyGObject + pyautogui).")
            else:
                say("The Linux desktop hands did not install — Wren "
                    "itself is still fine. Try again later with:")
                say(f"  {py} -m pip install PyGObject pyautogui")
                say("  (on some machines the system packages are needed "
                    "first: sudo apt install python3-gi "
                    "gir1.2-atspi-2.0 at-spi2-core)")
        elif have_linux:
            say("Linux desktop hands are already installed "
                "(PyGObject + pyautogui).")
        say("\nDesktop hands (pywinauto + pywin32) are Windows-only, "
            "so they are skipped on this machine.")

    # 5g. Optional: ffmpeg for videos (asked, never forced).
    # See _install_ffmpeg: a missing installer tool (no winget,
    # no Homebrew, no sudo/apt) is a plain message, never a
    # crash, and a failed install never stops the install.
    _install_ffmpeg(BASE)

    # 6. The runner choice: llama or GPT4All (see _install_runner).
    # The choice IS the ask — nothing downloads without the pick.
    # The venv python is passed so the GPT4All pick can pip-install
    # into the Python Wren actually runs under.
    _install_runner(BASE, py=py)

    # 6b. The graphics-card runner (GPU support, Nov 14): only
    # when the runner is llama and a usable card is detected,
    # ask-first, nothing downloads without the pick. A machine
    # with no usable card gets one plain line and nothing changes.
    _install_gpu_step(BASE)

    # 7. End-of-install avatar check (V36): Pillow imports AND
    # the avatar can actually load — the renderer opens its
    # pieces and draws one frame. A failure says why in plain
    # words and what to do, never a silent absence: the avatar
    # is a big part of the presentation, and it always works
    # or the owner is told plainly why it does not. The install
    # still completes — Wren works without the avatar, the chat
    # just stays full screen — but nothing here is left
    # unchecked.
    _verify_avatar(py, BASE)

    say("")
    say("Done. Wren is installed.")
    say("Start it with: run-wren.bat (Windows) or ./run-wren.sh (Linux/Mac).")
    say("Try: run-wren.sh talk \"Say hello in one short sentence.\"")
    say("Check the brain with: run-wren.sh brain status")
    say("Full guide: INSTALL-README.md")


if __name__ == "__main__":
    try:
        main()
    except SystemExit as _exc:
        # A known plain failure (too-old Python, no .venv, ...)
        # already said what went wrong in plain words — but when
        # install.py itself is double-clicked, the window would
        # still close at once. Pause so the message can be read.
        # (Through install-wren.bat this pauses twice — once
        # here, once in the .bat — press Enter twice. Harmless.)
        if _exc.code not in (None, 0):
            _pause_before_exit()
        raise
    except Exception as _exc:
        # Any uncaught error: plain words + pause, never a bare
        # traceback that flashes shut with the window.
        _say_install_crashed(_exc)
        _pause_before_exit()
        sys.exit(1)
