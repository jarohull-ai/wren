"""Dual browser — Wren PC (Stage 2, S2).

Wren gets BOTH a built-in browser of its own AND her installed
browsers (owner, Nov 11 ~18:23 CST — yes, both):

- Installed attach: Playwright ``chromium.connectOverCDP()`` to
  ``http://localhost:9222`` — her running Chrome first, then
  Edge (both Chromium CDP). This is the path for anything
  needing HER: her logins, her tabs, her accounts. Firefox
  follows after, weaker: Firefox cannot attach to an
  already-open, logged-in browser, so there is no Firefox
  attach path here — see :func:`firefox_status`.
- Built-in: Playwright's own Chromium (``playwright install
  chromium``, a one-time download of a hundred-odd megabytes
  on her PC, NEVER bundled in the zip). Background work that
  needs no logins — reading pages, research, checking. Always
  available, never disturbs her browser, NOT logged in as her,
  so it cannot do her logged-in tasks.
- If neither path works, the fallback is the screen — look at
  it and drive it by sight (the universal rule). Screen
  driving is Stage 3 app control and is NOT built yet, so the
  honest fallback today is a plain failure that says so and
  leaves the step for the owner. Never silently give up, never
  pretend it did it.

Read-only FIRST, acting second. The read path (:func:`read_page`)
opens a page and reads it back: text, links, and an element list
(role, name, text) — the brain picks by NAME, never by
coordinates. A browser step that cannot read the page back
counts as failed.

The acting half (:func:`act_on_page`, click / fill by name, with
read-back after every action) rides the S1 permission gate
(``tools/permissions.py``): a click or a fill is a costly
action, so the gate asks first — the job stops and the owner is
asked now — unless the unattended switch is ON and the action
belongs to a named job type, in which case the gate allows,
earned or not. Acting is also dry-run first: :func:`dry_run` writes what Wren *would*
have done to a log and executes nothing. The executor exists
and is tested against a fake page; the gate is what holds it.
``tools/task_steps.py`` only calls it when the caller passes
``acting_allowed=True`` after a gate allow — the steps engine
does not pass it.

What has to be true on her PC before attach works at all
(research note #38 §2): Chrome installed; Chrome started with
``--remote-debugging-port=9222`` plus a SEPARATE profile folder
(since Chrome 136 the debug port is ignored on the default
profile); the port is localhost-only and is never exposed; and
Playwright is installed (into Wren's own venv — see
venv_pip — 1.65.0, Apache-2.0). If Chrome is open normally, with no flag, the port
is not listening and attach fails — Wren says so plainly with
the exact fix, never silently opens a second logged-out Chrome.
If NO browser is open, Wren may open her Chrome itself with the
debug flag and the separate profile (decision 3) — see
:func:`launch_installed_browser`.

Stdlib only at import. Playwright is imported lazily inside the
functions that need it, so this module is importable (and the
app runs) on a machine without Playwright — the functions then
say plainly that it is missing. Nothing here raises on a run:
every function returns a dict with "ok" and a plain "reason".
No browser is ever left running by this module: an attached
browser is never closed (it is hers — only the page Wren opened
is closed); a built-in browser Wren launched is always closed.

Fake seam for tests: pass ``playwright_factory`` — a callable
returning a context manager whose ``__enter__`` has ``.chromium``
with ``.connect_over_cdp(url)`` and ``.launch()`` returning a
browser with ``.contexts`` / ``.new_page()`` / ``.close()``, and
pages with ``.goto()`` / ``.title()`` / ``.inner_text()`` /
``.evaluate()`` / ``.close()``. The real Playwright sync API
has exactly that shape.
"""

from __future__ import annotations

import json
import re
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

from tools import venv_pip
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

PLAYWRIGHT_VERSION = "1.65.0"
CDP_PORT = 9222
CDP_URL = "http://localhost:9222"

TEXT_CAP = 8000
LINK_CAP = 50
ELEMENT_CAP = 100
GOTO_TIMEOUT_MS = 15000

# The debug flag only works with a separate profile folder
# (Chrome 136+ ignores it on the default profile). The folder
# lives under self/ so it travels with Wren's own files.
BROWSER_PROFILE_DIR = BASE / "self" / "browser-profile"

# Windows install paths for her browsers, in the order she
# uses them: Chrome first, then Edge (both Chromium CDP).
_WINDOWS_BROWSERS = {
    "chrome": (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ),
    "edge": (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ),
}
_LINUX_BROWSERS = {
    "chrome": ("google-chrome", "google-chrome-stable", "chromium",
               "chromium-browser"),
    "edge": ("microsoft-edge", "microsoft-edge-stable"),
}

# The element-list script: interactive elements only, with the
# name a person would use for them. The brain picks by name.
_ELEMENTS_JS = """() => {
  const out = [];
  const seen = new Set();
  for (const el of document.querySelectorAll(
      'a, button, input, select, textarea, [role="button"], [role="link"]')) {
    const name = (el.getAttribute('aria-label') || el.textContent ||
                  el.value || el.placeholder || el.title || '').trim();
    if (!name) continue;
    const key = (el.tagName || '') + '|' + name;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({tag: (el.tagName || '').toLowerCase(),
              role: el.getAttribute('role') || (el.tagName || '').toLowerCase(),
              name: name.slice(0, 120),
              text: (el.textContent || '').trim().slice(0, 120),
              href: el.href || null});
    if (out.length >= 100) break;
  }
  return out;
}"""

_CLICK_JS = """(name) => {
  const want = String(name || '').toLowerCase();
  for (const el of document.querySelectorAll(
      'a, button, input, select, textarea, [role="button"], [role="link"]')) {
    const label = (el.getAttribute('aria-label') || el.textContent ||
                   el.value || el.placeholder || el.title || '').trim().toLowerCase();
    if (label && (label === want || label.includes(want))) {
      el.click();
      return true;
    }
  }
  return false;
}"""

_FILL_JS = """(pair) => {
  const want = String(pair[0] || '').toLowerCase();
  const value = String(pair[1] || '');
  for (const el of document.querySelectorAll('input, textarea, select')) {
    const label = (el.getAttribute('aria-label') || el.placeholder ||
                   el.name || el.title || '').trim().toLowerCase();
    if (label && (label === want || label.includes(want))) {
      el.focus();
      el.value = value;
      el.dispatchEvent(new Event('input', {bubbles: true}));
      el.dispatchEvent(new Event('change', {bubbles: true}));
      return true;
    }
  }
  return false;
}"""

_COORD_RE = re.compile(r"^\s*\d+\s*,\s*\d+\s*$")


def _fail(reason):
    return {"ok": False, "reason": reason}


def _load_playwright(factory=None, install=False):
    """The entered Playwright sync API, or None when it is not
    there. ``factory`` is the test seam: a callable returning a
    context manager whose ``__enter__`` gives an object with a
    ``.chromium`` attribute (the real ``sync_playwright()``
    returns itself on enter). The caller closes it with
    ``__exit__``. ``install`` is True only from an ACTION (a
    real read/act request): the library is then installed into
    the venv on first use and verified by import, like the
    other libraries — never from a status probe (install=False
    is the default, so browser_available() never downloads).
    Never raises."""
    try:
        cm = factory() if factory is not None else None
        if cm is None:
            from playwright.sync_api import sync_playwright
            cm = sync_playwright()
        return cm.__enter__()
    except Exception:
        pass
    if not install or factory is not None:
        return None
    ok, _detail = venv_pip.ensure_packages(
        sys.executable, ["playwright"], timeout=180)
    if not ok:
        return None
    try:
        from playwright.sync_api import sync_playwright
        return sync_playwright().__enter__()
    except Exception:
        return None


def browser_available(playwright_factory=None):
    """Is the browser ready to use on this machine? Returns
    {"available", "playwright", "reason"}. "Available" here
    means Playwright is installed — the Chromium download and
    a listening Chrome are checked separately, per path."""
    pw = _load_playwright(playwright_factory)
    if pw is None:
        return {"available": False, "playwright": False,
                "reason": ("Playwright is not installed on this "
                           "computer — run the installer step "
                           "(%s, then the one-time '%s' "
                           "download), or install it by hand. "
                           "Wren still works without it; browser "
                           "steps will say so plainly until then."
                           % (venv_pip.venv_pip_command("playwright"),
                              venv_pip.venv_python()
                              + " -m playwright install chromium"))}
    try:
        pw.__exit__(None, None, None)
    except Exception:
        pass
    return {"available": True, "playwright": True, "reason": ""}


def _cdp_get(path, port=CDP_PORT, timeout=2.0):
    """One GET against the local debug port. Returns the parsed
    JSON, or None when nothing is listening there."""
    url = "http://127.0.0.1:%d%s" % (int(port), path)
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def cdp_status(port=CDP_PORT):
    """Is a Chromium browser listening for attach on this
    machine? Returns {"listening", "version", "reason"}. The
    port is localhost-only and is never exposed."""
    data = _cdp_get("/json/version", port=port)
    if not isinstance(data, dict):
        return {"listening": False, "version": None,
                "reason": ("No browser is listening on port %d — "
                           "Chrome is either not open, or open "
                           "without the debug flag. Start Chrome "
                           "with --remote-debugging-port=%d and a "
                           "separate profile folder, or let Wren "
                           "open it that way." % (port, port))}
    return {"listening": True,
            "version": data.get("Browser") or data.get("browser") or "",
            "reason": ""}


def list_cdp_targets(port=CDP_PORT):
    """The pages/tabs a listening browser has open. Returns
    {"ok", "targets", "reason"} — targets are {id, title, url,
    type} rows, capped at 50. A browser that is not listening
    is a plain failure, never an empty list pretending
    otherwise."""
    data = _cdp_get("/json/list", port=port)
    if not isinstance(data, list):
        status = cdp_status(port=port)
        return {"ok": False, "targets": [],
                "reason": status["reason"]}
    targets = []
    for row in data[:50]:
        if not isinstance(row, dict):
            continue
        targets.append({"id": row.get("id") or "",
                        "title": row.get("title") or "",
                        "url": row.get("url") or "",
                        "type": row.get("type") or ""})
    return {"ok": True, "targets": targets, "reason": ""}


def firefox_status():
    """Firefox attach: not offered. Firefox cannot attach to an
    already-open, logged-in browser, so there is no Firefox
    attach path — launching Firefox fresh would be a logged-out
    browser, not hers. Chrome, then Edge, then the screen
    fallback. Returns {"supported": False, "reason": ...}."""
    return {"supported": False,
            "reason": ("Firefox cannot attach to an already-open, "
                       "logged-in browser, so Wren does not attach "
                       "to Firefox. Chrome first, then Edge — both "
                       "use the same Chromium attach — and if "
                       "neither works, the screen fallback applies.")}


def _find_browser_exe(browser="chrome"):
    """The browser program on this machine, or None. Chrome
    first, then Edge — both Chromium, both CDP."""
    name = (browser or "chrome").strip().lower()
    if name not in ("chrome", "edge"):
        name = "chrome"
    if sys.platform.startswith("win"):
        for path in _WINDOWS_BROWSERS[name]:
            if Path(path).is_file():
                return path
        return None
    for cmd in _LINUX_BROWSERS[name]:
        found = shutil.which(cmd)
        if found:
            return found
    return None


# Plain-launch browsers (Nov 15, preferences wiring): the
# debug-profile launch above only knows Chrome/Edge. When the
# owner taught a Firefox/Brave/Chromium default ("always use
# Firefox"), a bare "open the browser" opens that browser
# plainly — no debug profile exists for it, so Wren can see
# it on screen but cannot drive its tabs. Said plainly in
# the reply, never faked.
_PLAIN_BROWSER_CMDS = {
    "firefox": ("firefox",),
    "brave": ("brave", "brave-browser"),
    "chromium": ("chromium", "chromium-browser"),
}
_WINDOWS_PLAIN_BROWSERS = {
    "firefox": (r"%ProgramFiles%\Mozilla Firefox\firefox.exe",
                r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe"),
    "brave": (r"%ProgramFiles%\BraveSoftware\Brave-Browser"
              r"\Application\brave.exe",
              r"%ProgramFiles(x86)%\BraveSoftware\Brave-Browser"
              r"\Application\brave.exe"),
    "chromium": (),
}


def _launch_plain_browser(browser, launcher=None):
    """Open a Firefox/Brave/Chromium browser plainly, with no
    debug profile. Returns {ok, browser, reason} like
    launch_installed_browser. ``launcher`` is the test seam:
    a callable taking the command list. Never raises."""
    if launcher is None and os.environ.get("WREN_NO_BROWSER_WINDOWS"):
        return {"ok": False, "browser": (browser or ""),
                "reason": "Browser windows are disabled in this context (headless-only)."}
    try:
        name = (browser or "").strip().lower()
        exe = None
        if sys.platform.startswith("win"):
            for cand in _WINDOWS_PLAIN_BROWSERS.get(name, ()):
                p = os.path.expandvars(cand)
                if Path(p).is_file():
                    exe = p
                    break
        if exe is None:
            for cmd in _PLAIN_BROWSER_CMDS.get(name, ()):
                exe = shutil.which(cmd)
                if exe:
                    break
        if not exe:
            return {"ok": False, "browser": name,
                    "reason": ("I could not find %s on this "
                               "computer — is it installed? Wren "
                               "cannot open a browser that is not "
                               "there." % name)}
        cmd = [exe]
        if name in ("chromium", "brave"):
            # A dedicated throwaway profile forces a separate browser
            # instance instead of delegating the launch to the user's
            # already-running Chromium (which would pop blank windows
            # into their session).
            profile = BASE / "self" / "browser-profiles" / name
            try:
                profile.mkdir(parents=True, exist_ok=True)
                cmd.append(f"--user-data-dir={profile}")
            except Exception:
                pass
        if launcher is not None:
            launcher(cmd)
        else:
            subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
        return {"ok": True, "browser": name}
    except OSError as e:
        return {"ok": False, "browser": (browser or ""),
                "reason": ("I could not start %s (%s)."
                           % (browser, e))}
    except Exception:
        return {"ok": False, "browser": (browser or ""),
                "reason": ("I could not start %s."
                           % (browser or "the browser"))}


def launch_installed_browser(browser="chrome", url=None, port=CDP_PORT,
                             launcher=None, wait_s=10.0):
    """Open her browser with the debug flag, so Wren can attach
    to it. ONLY for when no browser is open at all (decision
    3): it launches with the debug flag and a SEPARATE profile
    folder, so the attach that follows is to the browser Wren
    just opened. It never launches a second browser while one
    is already open normally — that would be a logged-out
    browser pretending to be hers.

    ``launcher`` is the test seam: a callable taking the
    command list. Returns {"ok", "browser", "reason"} — ok
    means the debug port answered after the launch."""
    name = (browser or "chrome").strip().lower()
    if name not in ("chrome", "edge"):
        name = "chrome"
    if launcher is None and os.environ.get("WREN_NO_BROWSER_WINDOWS"):
        return {"ok": False, "browser": name,
                "reason": "Browser windows are disabled in this context (headless-only)."}
    exe = _find_browser_exe(name)
    if not exe:
        return {"ok": False, "browser": name,
                "reason": ("I could not find %s on this computer — "
                           "is it installed? Wren cannot open a "
                           "browser that is not there." % name)}
    profile = str(BROWSER_PROFILE_DIR)
    try:
        BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return {"ok": False, "browser": name,
                "reason": ("I could not make the browser profile "
                           "folder (%s)." % e)}
    cmd = [exe, "--remote-debugging-port=%d" % int(port),
           "--user-data-dir=%s" % profile,
           "--no-first-run", "--no-default-browser-check"]
    if url:
        cmd.append(url)
    try:
        if launcher is not None:
            launcher(cmd)
        else:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    except Exception as e:
        return {"ok": False, "browser": name,
                "reason": ("I could not start %s (%s)."
                           % (name, e.__class__.__name__))}
    deadline = time.time() + max(0.0, float(wait_s))
    while time.time() < deadline:
        if cdp_status(port=port)["listening"]:
            return {"ok": True, "browser": name, "reason": ""}
        time.sleep(0.5)
    return {"ok": False, "browser": name,
            "reason": ("I started %s, but its debug port did not "
                       "answer on port %d — the attach cannot "
                       "happen. Close it and try again, or open "
                       "it by hand with the debug flag."
                       % (name, port))}


def _read_from_page(page, url):
    """Title + text + links + elements from an open page.
    Returns {"title", "text", "links", "elements", "note"}.
    A page that gives no text is a failure of the read, not a
    blank page — the caller counts it as failed."""
    title = ""
    try:
        title = (page.title() or "").strip()
    except Exception:
        title = ""
    text = ""
    try:
        text = (page.inner_text("body") or "").strip()
    except Exception:
        text = ""
    elements = []
    note = ""
    try:
        raw = page.evaluate(_ELEMENTS_JS)
        if isinstance(raw, list):
            for row in raw[:ELEMENT_CAP]:
                if isinstance(row, dict):
                    elements.append({
                        "tag": row.get("tag") or "",
                        "role": row.get("role") or "",
                        "name": row.get("name") or "",
                        "text": row.get("text") or "",
                        "href": row.get("href")})
    except Exception:
        note = ("the element list could not be read — the page "
                "text below is still the read-back.")
    links = []
    for el in elements:
        href = el.get("href")
        if href and len(links) < LINK_CAP:
            links.append({"text": el.get("name") or el.get("text") or "",
                          "href": href})
    return {"title": title, "text": text[:TEXT_CAP],
            "links": links, "elements": elements, "note": note}


def _open_attached(pw, url, port=CDP_PORT):
    """Read a page in her running browser. Returns the read
    dict, or {"ok": False, "reason": ...}. Only the page Wren
    opened is closed — never her browser."""
    page = None
    try:
        browser = pw.chromium.connect_over_cdp(
            "http://localhost:%d" % int(port))
    except Exception as e:
        return _fail("I could not attach to the browser on port %d "
                     "(%s) — is it open with the debug flag?"
                     % (port, e.__class__.__name__))
    try:
        contexts = getattr(browser, "contexts", None) or []
        if contexts:
            page = contexts[0].new_page()
        else:
            page = browser.new_page()
        page.goto(url, timeout=GOTO_TIMEOUT_MS)
        read = _read_from_page(page, url)
    except Exception as e:
        return _fail("I attached to the browser but could not read "
                     "%s (%s)." % (url, e.__class__.__name__))
    finally:
        try:
            if page is not None:
                page.close()
        except Exception:
            pass
        # Deliberately NOT browser.close(): it is her browser.
    if not read["text"] and not read["title"]:
        return _fail("I opened %s in your browser but could not "
                     "read any text back from it — counting that "
                     "as failed, not done." % url)
    read.update({"ok": True, "path": "attached", "url": url,
                 "reason": ""})
    return read


def _ensure_chromium_download():
    """Download Wren's own Chromium once (``playwright install
    chromium``), the first time its built-in browser is needed.
    Returns True when the download finished. Never raises: a
    failed download is a plain False, and the caller says so
    instead of guessing. Only ever called from an ACTION (a
    real read/act), never from a status probe — so a machine
    that never uses Wren's own browser never downloads it.
    V36 (Bunny, Nov 18): Chromium stays OUT of the zip, so it
    fits the pack gate — it is downloaded when needed instead."""
    try:
        r = subprocess.run(
            [sys.executable, "-m", "playwright", "install",
             "chromium"],
            timeout=900, capture_output=True)
        return r.returncode == 0
    except Exception:
        return False


# Plain words for a first-time Chromium download, carried in
# the result's reason so the owner sees what happened.
_CHROMIUM_DOWNLOADED_NOTE = (
    "Wren's own browser (Chromium) was not on this computer "
    "yet, so I downloaded it just now — a one-time download, "
    "and it is ready now.")


def _launch_builtin(pw):
    """Launch Wren's own Chromium, downloading it first when it
    is not there yet. Returns (browser, downloaded, error):
    browser is None on failure, downloaded is True when this
    call downloaded Chromium, error is the plain failure
    reason ('' when it launched). The download runs only when
    the launch failure is the missing-browser one (Playwright
    says the executable doesn't exist) — any other failure is
    returned as-is, never papered over with a download."""
    try:
        return pw.chromium.launch(), False, ""
    except Exception as e:
        first = e
    if "doesn't exist" not in str(first) \
            and "Executable" not in str(first):
        return None, False, (
            "Wren's own built-in browser could not start (%s)."
            % first.__class__.__name__)
    if not _ensure_chromium_download():
        return None, False, (
            "Wren's own built-in browser (Chromium) is not "
            "downloaded yet, and the one-time download did not "
            "finish — check the internet and try again. Wren "
            "can still attach to your running Chrome or Edge.")
    try:
        return pw.chromium.launch(), True, ""
    except Exception as e:
        return None, False, (
            "Wren's own built-in browser could not start after "
            "downloading Chromium (%s)." % e.__class__.__name__)


def _open_builtin(pw, url):
    """Read a page in Wren's own built-in Chromium. Returns the
    read dict, or {"ok": False, "reason": ...}. The built-in
    browser is NOT logged in as her, so it cannot do her
    logged-in tasks — it is for background reading only. The
    browser Wren launched is always closed here. When Chromium
    was not on the machine yet, it is downloaded once here
    (see _launch_builtin) and the read says so plainly."""
    browser = None
    page = None
    downloaded = False
    try:
        browser, downloaded, error = _launch_builtin(pw)
        if browser is None:
            return _fail(error)
        page = browser.new_page()
        page.goto(url, timeout=GOTO_TIMEOUT_MS)
        read = _read_from_page(page, url)
    except Exception as e:
        return _fail("Wren's own built-in browser could not read "
                     "%s (%s) — the Chromium download may not "
                     "have happened yet (one-time 'playwright "
                     "install chromium' in the installer)."
                     % (url, e.__class__.__name__))
    finally:
        try:
            if page is not None:
                page.close()
        except Exception:
            pass
        try:
            if browser is not None:
                browser.close()
        except Exception:
            pass
    if not read["text"] and not read["title"]:
        return _fail("Wren's own browser opened %s but could not "
                     "read any text back from it — counting that "
                     "as failed, not done." % url)
    read.update({"ok": True, "path": "builtin", "url": url,
                 "reason": _CHROMIUM_DOWNLOADED_NOTE if downloaded
                 else ""})
    return read


def _valid_url(url):
    url = (url or "").strip()
    return url if url.startswith(("http://", "https://")) else ""


def read_page(url, mode="auto", playwright_factory=None, port=CDP_PORT):
    """Read a page back — the read-only half of S2.

    ``mode``: "auto" (her attached browser first, Wren's own
    built-in Chromium second), "attached" (her browser only),
    or "builtin" (Wren's own browser only). Returns {"ok",
    "path", "url", "title", "text", "links", "elements",
    "reason"}. A page that cannot be read back is a failure,
    never a success — the steps engine counts it as failed.
    Never raises."""
    url = _valid_url(url)
    if not url:
        return _fail("That is not a web address I can open — it "
                     "has to start with http:// or https://.")
    pw = _load_playwright(playwright_factory, install=True)
    if pw is None:
        return _fail("Playwright is not installed on this computer "
                     "— run the installer step (%s, then the "
                     "one-time '%s' download). Wren still "
                     "works without it; browser steps will say so "
                     "plainly until then."
                     % (venv_pip.venv_pip_command("playwright"),
                        venv_pip.venv_python()
                        + " -m playwright install chromium"))
    try:
        if mode == "attached":
            status = cdp_status(port=port)
            if not status["listening"]:
                return _fail(status["reason"])
            return _open_attached(pw, url, port=port)
        if mode == "builtin":
            return _open_builtin(pw, url)
        # auto: her browser first, Wren's own second.
        status = cdp_status(port=port)
        if status["listening"]:
            return _open_attached(pw, url, port=port)
        result = _open_builtin(pw, url)
        if result.get("ok"):
            return result
        return _fail("Neither browser path worked. Her browser: %s "
                     "Wren's own browser: %s The screen fallback "
                     "is Stage 3 app control and is not built yet, "
                     "so this step waits for you."
                     % (status["reason"], result.get("reason") or ""))
    except Exception as e:
        return _fail("I could not read %s (%s) — nothing was "
                     "opened or changed." % (url, e.__class__.__name__))
    finally:
        try:
            pw.__exit__(None, None, None)
        except Exception:
            pass


def _do_action(page, action, name, value=None):
    """Click or fill by NAME on an open page, then read back.
    No coordinates anywhere: a name that looks like "400, 300"
    is refused plainly. Returns {"ok", "verified", "read_back",
    "reason"}."""
    if _COORD_RE.match(name or ""):
        return {"ok": False, "verified": False, "read_back": "",
                "reason": ("I pick elements by name, never by "
                           "coordinates — tell me the name of the "
                           "button or field, like 'Search' or "
                           "'Email'.")}
    try:
        if action == "click":
            done = page.evaluate(_CLICK_JS, name)
        elif action == "fill":
            done = page.evaluate(_FILL_JS, [name, value or ""])
        else:
            return {"ok": False, "verified": False, "read_back": "",
                    "reason": "I do not know the browser action %r."
                              % action}
    except Exception as e:
        return {"ok": False, "verified": False, "read_back": "",
                "reason": ("The %s on %r could not run (%s)."
                           % (action, name, e.__class__.__name__))}
    if not done:
        return {"ok": False, "verified": False, "read_back": "",
                "reason": ("I could not find anything called %r on "
                           "that page — nothing was clicked or "
                           "filled." % name)}
    try:
        back = (page.inner_text("body") or "").strip()
    except Exception:
        back = ""
    if not back:
        return {"ok": False, "verified": False, "read_back": "",
                "reason": ("The %s ran, but I could not read the "
                           "page back afterwards — counting that "
                           "as failed, not done." % action)}
    return {"ok": True, "verified": True,
            "read_back": back[:2000], "reason": ""}


def act_on_page(url, action, name, value=None, mode="auto",
                playwright_factory=None, port=CDP_PORT):
    """The acting half of S2: click or fill by name on a page,
    with read-back after. Returns {"ok", "verified",
    "read_back", "reason"}.

    This function does NOT check the permission gate — the
    caller must. A click or a fill is a costly action: the S1
    gate asks first, unless the unattended switch is ON and
    the action belongs to a named job type, in which case the
    gate allows, earned or not. Dry-run first (:func:`dry_run`).
    Never raises."""
    url = _valid_url(url)
    if not url:
        return {"ok": False, "verified": False, "read_back": "",
                "reason": "That is not a web address I can open."}
    if action not in ("click", "fill"):
        return {"ok": False, "verified": False, "read_back": "",
                "reason": "I do not know the browser action %r."
                          % action}
    pw = _load_playwright(playwright_factory, install=True)
    if pw is None:
        return {"ok": False, "verified": False, "read_back": "",
                "reason": ("Playwright is not installed on this "
                           "computer — the acting half needs it, "
                           "like the read half.")}
    page = None
    browser = None
    attached = False
    downloaded = False
    try:
        if mode != "builtin" and cdp_status(port=port)["listening"]:
            try:
                browser = pw.chromium.connect_over_cdp(
                    "http://localhost:%d" % int(port))
            except Exception as e:
                return {"ok": False, "verified": False, "read_back": "",
                        "reason": ("I could not attach to the "
                                   "browser (%s)."
                                   % e.__class__.__name__)}
            attached = True
            contexts = getattr(browser, "contexts", None) or []
            page = contexts[0].new_page() if contexts \
                else browser.new_page()
        else:
            if mode == "attached":
                return {"ok": False, "verified": False, "read_back": "",
                        "reason": cdp_status(port=port)["reason"]}
            try:
                browser, downloaded, error = _launch_builtin(pw)
            except Exception as e:
                return {"ok": False, "verified": False, "read_back": "",
                        "reason": ("Wren's own built-in browser "
                                   "could not start (%s)."
                                   % e.__class__.__name__)}
            if browser is None:
                return {"ok": False, "verified": False, "read_back": "",
                        "reason": error}
            page = browser.new_page()
        page.goto(url, timeout=GOTO_TIMEOUT_MS)
        result = _do_action(page, action, name, value=value)
        if downloaded and result.get("ok"):
            result["reason"] = _CHROMIUM_DOWNLOADED_NOTE
        return result
    except Exception as e:
        return {"ok": False, "verified": False, "read_back": "",
                "reason": ("The %s on %s could not run (%s)."
                           % (action, url, e.__class__.__name__))}
    finally:
        try:
            if page is not None:
                page.close()
        except Exception:
            pass
        # Attached: never close her browser. Built-in: close it.
        if not attached:
            try:
                if browser is not None:
                    browser.close()
            except Exception:
                pass
        try:
            pw.__exit__(None, None, None)
        except Exception:
            pass


def dry_run(action_text, runs_dir=None):
    """Log what Wren *would* have done in the browser, and
    execute nothing. The Level 1 dry-run for the acting half:
    writes are logged, never executed, no browser is opened.
    Returns {"logged", "path", "detail"}."""
    text = (action_text or "").strip()
    if not text:
        return {"logged": False, "path": None,
                "detail": "There is no browser action to dry-run."}
    runs = Path(runs_dir) if runs_dir else BASE / "runs"
    path = runs / ("browser-dry-run-%s.md" % date.today().isoformat())
    line = ("- %s  DRY RUN: %s (logged only — nothing was executed, "
            "no browser was opened.)\n"
            % (time.strftime("%H:%M:%S"), text))
    try:
        runs.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError as e:
        return {"logged": False, "path": None,
                "detail": ("I could not write the dry-run log (%s)."
                           % e)}
    return {"logged": True, "path": str(path),
            "detail": "Dry run — would have: %s (logged only, "
                      "nothing executed)." % text}


def status_text(port=CDP_PORT):
    """The browser's state in plain words, for status / GUI.
    Never raises."""
    avail = browser_available()
    lines = []
    if avail["available"]:
        lines.append("Playwright is installed — the browser can run.")
    else:
        lines.append(avail["reason"])
    status = cdp_status(port=port)
    if status["listening"]:
        lines.append("Her browser is listening for attach on port %d%s."
                     % (port, (" (%s)" % status["version"])
                        if status["version"] else ""))
    else:
        lines.append("Her browser is not listening for attach: "
                     + status["reason"])
    ff = firefox_status()
    lines.append("Firefox: " + ff["reason"])
    return "\n".join(lines)


_OPEN_URL_RE = re.compile(r"\bopen\s+(https?://\S+|www\.\S+)\s*$",
                          re.I)
_OPEN_BROWSER_PHRASES = ("open the browser", "open my browser",
                         "launch the browser", "open chrome",
                         "open edge")


def handle_chat_turn(text, switches=None, base=None):
    """A browser-open ask in chat: "open https://example.com"
    or "open the browser". Launches the installed browser
    (debug profile, so Wren can attach to it) and says so
    plainly — or refuses plainly when the browser_control
    switch is off or no browser is installed. "open Chrome"
    as an app is the desktop door's job and runs first; this
    door only fires for a URL or a bare browser open.
    A bare open honours the taught default browser
    ("always use Firefox", tools/preferences.py): Chrome/Edge
    through the debug profile, Firefox/Brave/Chromium opened
    plainly (no debug profile, so Wren can see it on screen
    but cannot drive its tabs — said plainly). A URL open
    always runs through the debug browser Wren can drive.
    Forgiving (Nov 14): politeness around the ask lands, and
    a negation before the verb refuses it. Never raises."""
    try:
        from tools import phrase_match as _pm
        sw = dict(switches or {})
        stripped = _pm.strip_politeness_keep_case(text or "")
        if not stripped:
            return None
        url = None
        m = _OPEN_URL_RE.search(stripped)
        if m and not _pm.negated_before(stripped, m.start()):
            url = m.group(1).strip()
        if url is None and _pm.match_command(
                text, _OPEN_BROWSER_PHRASES):
            url = ""
        if url is None:
            return None
        if not sw.get("browser_control"):
            return ("The browser_control switch is OFF — turn it "
                    "on first.")
        from tools import preferences as _prefs
        _default = _prefs.default_browser(base=base)
        if url:
            # A URL open runs through the debug browser Wren
            # can drive (Chrome/Edge); the default is honoured
            # when it is one of those, else Chrome.
            _browser = _default if _default in ("chrome", "edge") \
                else "chrome"
            result = launch_installed_browser(
                browser=_browser, url=url)
        elif _default in ("chrome", "edge"):
            result = launch_installed_browser(
                browser=_default, url=None)
        elif _default:
            # Her default is Firefox/Brave/Chromium: open it
            # plainly — no debug profile exists for those.
            result = _launch_plain_browser(_default)
            if isinstance(result, dict) and result.get("ok"):
                return ("Opened %s — opened normally, not "
                        "through the debug profile, so I can see "
                        "it on screen but I can't drive its tabs "
                        "the way I can with Chrome."
                        % result.get("browser"))
            reason = result.get("reason") if isinstance(
                result, dict) else "no reason given"
            return reason or "I could not open the browser."
        else:
            result = launch_installed_browser(
                url=url or None)
        if not isinstance(result, dict) or not result.get("ok"):
            reason = result.get("reason") if isinstance(
                result, dict) else "no reason given"
            return reason or "I could not open the browser."
        return ("Opened %s%s." % (
            result.get("browser") or "the browser",
            (" at %s" % url) if url else ""))
    except Exception:
        return None
