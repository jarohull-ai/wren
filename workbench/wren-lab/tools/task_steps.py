"""Online task-list steps for Wren PC (V15, #31; browser S2).

Project checklists + local execution already exist
(tools/tasks.py), but a list that says "search for X" or
"download Y" could only be answered by the brain in words.
These are the step executors in NS PC's TaskRun shape:

- search: via the existing tools/research.py (network switch).
- open: via tools/browser.py (Stage 2 S2) — Wren reads the
  page back in her attached browser, or in its own built-in
  Chromium, and the step counts as done only when the read
  comes back. The old OS-browser open (webbrowser) is gone:
  opening without reading back was pretending the step was
  done. A page that cannot be read back counts as failed.
- download: via tools/slot_download.py (hash-verified, #14).
- click / fill: via tools/browser.py's acting half, ONLY
  through :func:`run_browser_action` with ``acting_allowed``
  passed after a permission-gate allow — never from
  :func:`run_step`. A click or a fill is a costly action, so
  the S1 gate asks first; with the unattended switch ON the
  gate allows instead, and ``acting_allowed`` follows that
  verdict — nothing else ever sets it. Until then, acting
  from a job always waits for the owner, and the dry-run
  log is the first step.

Gated on network + master. Honest "Needs you" marking:
login, buy, post, fill a form, pass a CAPTCHA, and control
another app are never attempted silently — they are marked
needs-you and left for the owner. A step reports
done / skipped / needs-you / failed, and the run ends with a
summary of all four.

Stdlib only. Never raises on a run — a failed step is a
report, not a crash.
"""

import re

NEEDS_YOU_WORDS = ("log in", "login", "sign in", "buy", "purchase",
                   "pay for", "post", "comment", "fill in a form",
                   "fill out", "captcha", "verify you are human",
                   "control", "click", "press the button")

SEARCH_RE = re.compile(r"^\s*search(?:\s+for|\s+the web for)?\s+(.+?)\s*$", re.I)
OPEN_RE = re.compile(r"^\s*open\s+(?:the\s+)?(?:link\s+)?(https?://\S+|www\.\S+)\s*$", re.I)
DOWNLOAD_RE = re.compile(
    r"^\s*download\s+(?:the\s+)?(?:file\s+)?(https?://\S+)(?:\s+as\s+(\S+))?\s*$", re.I)
CLICK_RE = re.compile(
    r"^\s*click\s+(?:the\s+)?(.+?)\s+on\s+(https?://\S+|www\.\S+)\s*$", re.I)
FILL_RE = re.compile(
    r"^\s*fill\s+(?:in\s+)?(.+?)\s+with\s+(.+?)\s+on\s+(https?://\S+|www\.\S+)\s*$", re.I)


def classify_step(text):
    """A step's kind: "search", "open", "download", "needs-you",
    or "other". The needs-you check runs first — a step that
    needs the owner is never executed as a search."""
    low = (text or "").lower()
    if any(w in low for w in NEEDS_YOU_WORDS):
        return "needs-you"
    if DOWNLOAD_RE.match((text or "").strip()):
        return "download"
    if OPEN_RE.match((text or "").strip()):
        return "open"
    if SEARCH_RE.match((text or "").strip()):
        return "search"
    return "other"


def _blocked(switches):
    """The network + master gate, in plain words, or ""."""
    switches = switches or {}
    if not switches.get("master", True):
        return "Master switch is OFF — turn it on in the Switches tab to use it."
    if not switches.get("network", False):
        return "the network switch is OFF — turn it on to run online steps."
    return ""


def run_browser_action(text, switches=None, playwright_factory=None,
                       acting_allowed=False, dry_run=False,
                       runs_dir=None):
    """Run one browser ACTION step — "click X on <url>" or
    "fill X with Y on <url>". Returns {"status", "detail"}.

    This is NOT called from :func:`run_step` and never from a
    job: a click or a fill is a costly action, so the S1
    permission gate asks first and the steps engine stops the
    job to ask now. Callers pass ``acting_allowed=True`` only
    after a gate allow. With ``dry_run=True`` the action is
    only logged (Level 1 dry-run) and nothing is executed.
    Without either, the step waits for the owner. Never
    raises."""
    from tools import browser as _browser
    if dry_run:
        logged = _browser.dry_run(text, runs_dir=runs_dir)
        if logged["logged"]:
            return {"status": "done", "detail": logged["detail"]}
        return {"status": "failed", "detail": logged["detail"]}
    m = CLICK_RE.match((text or "").strip())
    action = "click"
    name, value, url = None, None, None
    if m:
        name, url = m.group(1).strip(), m.group(2).strip()
    else:
        m = FILL_RE.match((text or "").strip())
        if not m:
            return {"status": "skipped",
                    "detail": ("not a browser action I know how to "
                               "run: %r" % text)}
        action = "fill"
        name, value, url = (m.group(1).strip(), m.group(2).strip(),
                            m.group(3).strip())
    if url.startswith("www."):
        url = "https://" + url
    if not acting_allowed:
        return {"status": "needs-you",
                "detail": ("Needs you: %r would %s %r on %s — a "
                           "click or a fill needs your yes first, "
                           "unless the unattended switch is ON and "
                           "the action belongs to a named job type."
                           % (text, action, name, url))}
    result = _browser.act_on_page(
        url, action, name, value=value,
        playwright_factory=playwright_factory)
    if result.get("ok") and result.get("verified"):
        return {"status": "done",
                "detail": ("%s %r on %s — read back afterwards: %s"
                           % (action.capitalize(), name, url,
                              " ".join((result.get("read_back") or "")
                                       .split())[:200]))}
    return {"status": "failed",
            "detail": result.get("reason") or "the browser action failed."}


def run_step(text, switches=None, search_fn=None, download_fn=None,
             browser_reader=None):
    """Run one online step. Returns {"status", "detail"} where
    status is done / skipped / needs-you / failed. The injected
    fns are test hooks; production uses research.search,
    tools/browser.read_page, and slot_download.download."""
    kind = classify_step(text)
    if kind == "needs-you":
        return {"status": "needs-you",
                "detail": ("Needs you: %r needs a login, a purchase, "
                           "a post, a form, a CAPTCHA, or control of "
                           "another app — I will not do that silently."
                           % text)}
    if kind == "other":
        return {"status": "skipped",
                "detail": "not an online step I know how to run: %r" % text}
    blocked = _blocked(switches)
    if blocked:
        return {"status": "failed", "detail": blocked}
    if kind == "search":
        query = SEARCH_RE.match(text.strip()).group(1).strip()
        search = search_fn
        if search is None:
            from tools import research as _research
            search = _research.search
        try:
            result = search(query)
        except Exception as e:
            return {"status": "failed",
                    "detail": "the search for %r failed (%s)." % (query, e)}
        if isinstance(result, dict) and result.get("results"):
            top = result["results"][0]
            title = top.get("title") or top.get("url") or ""
            return {"status": "done",
                    "detail": "Searched %r — top result: %s" % (query, title)}
        if isinstance(result, dict) and result.get("error"):
            return {"status": "failed",
                    "detail": "the search for %r failed (%s)." % (query, result["error"])}
        return {"status": "done",
                "detail": "Searched %r — nothing found." % query}
    if kind == "open":
        url = OPEN_RE.match(text.strip()).group(1).strip()
        if url.startswith("www."):
            url = "https://" + url
        # Read-only half (Stage 2 S2): open AND read back, in
        # her attached browser first, Wren's own built-in
        # Chromium second. A page that cannot be read back
        # counts as failed — opening without reading was
        # pretending the step was done.
        from tools import browser as _browser
        reader = browser_reader or _browser.read_page
        try:
            read = reader(url)
        except Exception as e:
            return {"status": "failed",
                    "detail": ("I could not read %s (%s)."
                               % (url, e.__class__.__name__))}
        if not isinstance(read, dict) or not read.get("ok"):
            reason = (read or {}).get("reason") if isinstance(read, dict) \
                else ""
            return {"status": "failed",
                    "detail": reason or ("I could not read %s back."
                                         % url)}
        snippet = " ".join((read.get("text") or "").split())[:200]
        title = (read.get("title") or "").strip()
        head = ("%s — " % title) if title else ""
        return {"status": "done",
                "detail": ("Read %s (%s browser) — %s%s"
                           % (url, read.get("path") or "?",
                              head, snippet))}
    if kind == "download":
        m = DOWNLOAD_RE.match(text.strip())
        url, name = m.group(1).strip(), m.group(2)
        downloader = download_fn
        if downloader is None:
            from tools import slot_download as _dl
            downloader = _dl.download
        try:
            result = downloader(url, dest_name=name)
        except Exception as e:
            return {"status": "failed",
                    "detail": "the download of %s failed (%s)." % (url, e)}
        if isinstance(result, dict) and result.get("ok"):
            return {"status": "done",
                    "detail": "Downloaded %s (%d bytes, sha256 %s)."
                              % (result.get("path"), result.get("bytes", 0),
                                 (result.get("sha256") or "")[:12])}
        err = (result or {}).get("error") if isinstance(result, dict) else ""
        return {"status": "failed",
                "detail": "the download of %s failed (%s)." % (url, err or "unknown error")}
    return {"status": "skipped", "detail": "nothing to run."}


def run_steps(steps, switches=None, between_steps=None, **kwargs):
    """Run a list of steps in order. Returns {"results", "summary"}
    — the summary counts done / skipped / needs-you / failed.

    ``between_steps`` is an optional pause point, called after
    every step as ``between_steps(index, step, result)`` — the
    heartbeat Q4 shape (Bunny, Nov 22): pause, answer anything
    waiting, continue. It is a notification, not a handshake:
    the run does not wait for it, and a callback that raises
    never breaks the run (its exception is swallowed here).
    When None (the default) the run is exactly as before."""
    results = []
    counts = {"done": 0, "skipped": 0, "needs-you": 0, "failed": 0}
    for index, step in enumerate(steps or []):
        result = run_step(step, switches=switches, **kwargs)
        counts[result["status"]] = counts.get(result["status"], 0) + 1
        results.append({"step": step, "status": result["status"],
                        "detail": result["detail"]})
        if between_steps is not None:
            try:
                between_steps(index, step, result)
            except Exception:
                pass
    summary = ("done %d, skipped %d, needs-you %d, failed %d"
               % (counts["done"], counts["skipped"],
                  counts["needs-you"], counts["failed"]))
    return {"results": results, "summary": summary}
