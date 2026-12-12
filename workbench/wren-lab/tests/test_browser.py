"""Tests for the dual browser (Stage 2 S2).

The browser is never proven live here: this machine has no
Chrome, no Playwright, and no Chromium binary. What these
tests prove is the shape — connect, list contexts, read a page,
close cleanly — against a fake CDP endpoint (a real local HTTP
server) and a fake Playwright, plus the plain failures when a
path is missing, and the permission shape of the acting half.
Live proof (attach to her real Chrome, built-in Chromium
launch) needs her T430.
"""

import json
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import browser as br
from tools import task_steps as ts

ON = {"master": True, "network": True, "automation": True,
      "browser_control": True}


# --- Fakes ---------------------------------------------------------

class FakePage:
    def __init__(self):
        self.title_text = "Test Page"
        self.text = "Hello world. This is a test page with a Search button."
        self.elements = [
            {"tag": "a", "role": "link", "name": "Home",
             "text": "Home", "href": "https://example.com/home"},
            {"tag": "button", "role": "button", "name": "Search",
             "text": "Search", "href": None},
            {"tag": "input", "role": "textbox", "name": "Email",
             "text": "", "href": None},
        ]
        self.url = ""
        self.closed = False
        self.clicked = []
        self.filled = {}

    def goto(self, url, timeout=None):
        self.url = url

    def title(self):
        return self.title_text

    def inner_text(self, selector):
        return self.text

    def evaluate(self, js, arg=None):
        if "el.click()" in js:
            want = str(arg or "").lower()
            for el in self.elements:
                if want and want in (el["name"] or "").lower():
                    self.clicked.append(el["name"])
                    return True
            return False
        if "el.value = value" in js:
            want, value = arg[0].lower(), arg[1]
            for el in self.elements:
                if want and want in (el["name"] or "").lower():
                    self.filled[el["name"]] = value
                    return True
            return False
        return [dict(e) for e in self.elements]

    def close(self):
        self.closed = True


class FakeContext:
    def __init__(self, page):
        self._page = page

    def new_page(self):
        return self._page


class FakeBrowser:
    def __init__(self, page, attached=True):
        self._page = page
        self.contexts = [FakeContext(page)] if attached else []
        self.closed = False

    def new_page(self):
        return self._page

    def close(self):
        self.closed = True


class FakeChromium:
    def __init__(self, browser):
        self._browser = browser

    def connect_over_cdp(self, url):
        return self._browser

    def launch(self, **kwargs):
        return self._browser


class FakePlaywright:
    def __init__(self, browser):
        self.chromium = FakeChromium(browser)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def make_factory(browser):
    return lambda: FakePlaywright(browser)


class _CdpHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/json/version":
            body = {"Browser": "Chrome/136.0", "Protocol-Version": "1.3"}
        elif self.path == "/json/list":
            body = [{"id": "1", "title": "Tab",
                     "url": "https://example.com", "type": "page"}]
        else:
            self.send_response(404)
            self.end_headers()
            return
        data = json.dumps(body).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture()
def cdp_port():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _CdpHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def _closed_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


# --- Availability / CDP --------------------------------------------

def test_browser_available_shape():
    result = br.browser_available()
    assert set(result) == {"available", "playwright", "reason"}
    assert isinstance(result["available"], bool)
    assert isinstance(result["reason"], str)


def test_load_playwright_factory_failure_is_none():
    assert br._load_playwright(lambda: (_ for _ in ()).throw(
        RuntimeError("nope"))) is None


def test_cdp_status_listening(cdp_port):
    status = br.cdp_status(port=cdp_port)
    assert status["listening"] is True
    assert "Chrome" in status["version"]


def test_cdp_status_not_listening_names_the_fix():
    status = br.cdp_status(port=_closed_port())
    assert status["listening"] is False
    assert "debug flag" in status["reason"]
    assert "9222" in status["reason"] or "port" in status["reason"]


def test_list_cdp_targets(cdp_port):
    result = br.list_cdp_targets(port=cdp_port)
    assert result["ok"] is True
    assert len(result["targets"]) == 1
    assert result["targets"][0]["url"] == "https://example.com"


def test_list_cdp_targets_not_listening_is_a_failure():
    result = br.list_cdp_targets(port=_closed_port())
    assert result["ok"] is False
    assert result["targets"] == []
    assert result["reason"]


def test_firefox_status_is_honest():
    result = br.firefox_status()
    assert result["supported"] is False
    assert "Firefox" in result["reason"]
    assert "logged-in" in result["reason"]


# --- Read-only half --------------------------------------------------

def test_read_page_attached_closes_page_not_browser(cdp_port):
    page = FakePage()
    browser = FakeBrowser(page, attached=True)
    result = br.read_page("https://example.com", mode="auto",
                          playwright_factory=make_factory(browser),
                          port=cdp_port)
    assert result["ok"] is True
    assert result["path"] == "attached"
    assert result["title"] == "Test Page"
    assert "Hello world" in result["text"]
    assert result["links"] == [{"text": "Home",
                                "href": "https://example.com/home"}]
    assert [e["name"] for e in result["elements"]] == \
        ["Home", "Search", "Email"]
    assert page.closed is True
    assert browser.closed is False  # her browser stays open


def test_read_page_builtin_closes_what_it_launched():
    page = FakePage()
    browser = FakeBrowser(page, attached=False)
    result = br.read_page("https://example.com", mode="auto",
                          playwright_factory=make_factory(browser),
                          port=_closed_port())
    assert result["ok"] is True
    assert result["path"] == "builtin"
    assert page.closed is True
    assert browser.closed is True


class _MissingThenPresentChromium(FakeChromium):
    """Launch fails the missing-browser way first, then works —
    the shape of a machine where Chromium was never downloaded."""

    def __init__(self, browser):
        super().__init__(browser)
        self.launches = 0

    def launch(self, **kwargs):
        self.launches += 1
        if self.launches == 1:
            raise Exception(
                "Executable doesn't exist at "
                "/home/x/.cache/ms-playwright/chromium-1254/"
                "chrome-linux/chrome")
        return self._browser


def _factory_with_chromium(browser, chromium):
    pw = FakePlaywright(browser)
    pw.chromium = chromium
    return lambda: pw


def test_read_page_builtin_downloads_chromium_once_when_missing(
        monkeypatch):
    # V36 (Bunny, Nov 18): Chromium stays out of the zip — the
    # first built-in read downloads it once and says so plainly.
    page = FakePage()
    browser = FakeBrowser(page, attached=False)
    chromium = _MissingThenPresentChromium(browser)
    calls = []
    monkeypatch.setattr(
        br, "_ensure_chromium_download",
        lambda: calls.append(1) or True)
    result = br.read_page(
        "https://example.com", mode="auto",
        playwright_factory=_factory_with_chromium(browser, chromium),
        port=_closed_port())
    assert result["ok"] is True
    assert result["path"] == "builtin"
    assert len(calls) == 1
    assert chromium.launches == 2
    assert "downloaded it just now" in result["reason"]


def test_read_page_builtin_failed_download_fails_plainly(monkeypatch):
    page = FakePage()
    browser = FakeBrowser(page, attached=False)
    chromium = _MissingThenPresentChromium(browser)
    monkeypatch.setattr(br, "_ensure_chromium_download", lambda: False)
    result = br.read_page(
        "https://example.com", mode="auto",
        playwright_factory=_factory_with_chromium(browser, chromium),
        port=_closed_port())
    assert result["ok"] is False
    assert "not downloaded yet" in result["reason"]
    assert "did not finish" in result["reason"]


def test_read_page_builtin_other_launch_failure_does_not_download(
        monkeypatch):
    # A launch failure that is NOT the missing browser must not
    # trigger a download — the failure is returned as-is.
    page = FakePage()
    browser = FakeBrowser(page, attached=False)

    class _BrokenChromium(FakeChromium):
        def launch(self, **kwargs):
            raise RuntimeError("sandbox refuses to launch")

    calls = []
    monkeypatch.setattr(
        br, "_ensure_chromium_download",
        lambda: calls.append(1) or True)
    result = br.read_page(
        "https://example.com", mode="auto",
        playwright_factory=_factory_with_chromium(
            browser, _BrokenChromium(browser)),
        port=_closed_port())
    assert result["ok"] is False
    assert calls == []
    assert "could not start" in result["reason"]


def test_read_page_attached_mode_without_cdp_fails_plainly():
    page = FakePage()
    browser = FakeBrowser(page, attached=True)
    result = br.read_page("https://example.com", mode="attached",
                          playwright_factory=make_factory(browser),
                          port=_closed_port())
    assert result["ok"] is False
    assert "debug flag" in result["reason"]


def test_read_page_no_playwright_fails_plainly():
    result = br.read_page(
        "https://example.com",
        playwright_factory=lambda: (_ for _ in ()).throw(
            ImportError("no playwright")))
    assert result["ok"] is False
    assert "Playwright" in result["reason"]


def test_read_page_bad_url_fails_plainly():
    result = br.read_page("not a web address",
                          playwright_factory=make_factory(
                              FakeBrowser(FakePage())))
    assert result["ok"] is False
    assert "http" in result["reason"]


def test_read_page_blank_page_counts_as_failed(cdp_port):
    page = FakePage()
    page.title_text = ""
    page.text = ""
    browser = FakeBrowser(page, attached=True)
    result = br.read_page("https://example.com", mode="auto",
                          playwright_factory=make_factory(browser),
                          port=cdp_port)
    assert result["ok"] is False
    assert "could not read" in result["reason"]


# --- Acting half -----------------------------------------------------

def test_act_click_found_reads_back(cdp_port):
    page = FakePage()
    browser = FakeBrowser(page, attached=True)
    result = br.act_on_page("https://example.com", "click", "Search",
                            playwright_factory=make_factory(browser),
                            port=cdp_port)
    assert result["ok"] is True
    assert result["verified"] is True
    assert "Hello world" in result["read_back"]
    assert page.clicked == ["Search"]
    assert browser.closed is False


def test_act_click_missing_name_fails_plainly(cdp_port):
    page = FakePage()
    browser = FakeBrowser(page, attached=True)
    result = br.act_on_page("https://example.com", "click", "Nope",
                            playwright_factory=make_factory(browser),
                            port=cdp_port)
    assert result["ok"] is False
    assert result["verified"] is False
    assert "could not find" in result["reason"]
    assert page.clicked == []


def test_act_coordinates_are_refused(cdp_port):
    page = FakePage()
    browser = FakeBrowser(page, attached=True)
    result = br.act_on_page("https://example.com", "click", "400, 300",
                            playwright_factory=make_factory(browser),
                            port=cdp_port)
    assert result["ok"] is False
    assert "never by coordinates" in result["reason"]
    assert page.clicked == []


def test_act_fill_by_name(cdp_port):
    page = FakePage()
    browser = FakeBrowser(page, attached=True)
    result = br.act_on_page("https://example.com", "fill", "Email",
                            value="a@example.com",
                            playwright_factory=make_factory(browser),
                            port=cdp_port)
    assert result["ok"] is True
    assert result["verified"] is True
    assert page.filled == {"Email": "a@example.com"}


def test_act_unknown_action_fails_plainly():
    result = br.act_on_page("https://example.com", "scroll", "Search")
    assert result["ok"] is False


# --- Dry-run log -------------------------------------------------------

def test_dry_run_logs_and_executes_nothing(tmp_path):
    # dry_run takes no browser at all: there is nothing in it
    # that could open one.
    result = br.dry_run("Click 'Search' on https://example.com",
                        runs_dir=tmp_path)
    assert result["logged"] is True
    logged = (tmp_path / result["path"].split("/")[-1]).read_text(
        encoding="utf-8")
    assert "DRY RUN" in logged
    assert "nothing was executed" in logged


def test_dry_run_empty_action_is_not_logged(tmp_path):
    result = br.dry_run("   ", runs_dir=tmp_path)
    assert result["logged"] is False


# --- Installed-browser launch ------------------------------------------

def test_launch_installed_browser_uses_debug_flag_and_profile(
        tmp_path, monkeypatch):
    monkeypatch.setattr(br, "BROWSER_PROFILE_DIR", tmp_path / "profile")
    monkeypatch.setattr(br, "_find_browser_exe",
                        lambda name="chrome": "/bin/true")
    seen = []

    def _launcher(cmd):
        seen.append(cmd)

    result = br.launch_installed_browser(
        "chrome", launcher=_launcher, port=_closed_port(), wait_s=0)
    assert result["ok"] is False  # port never answers in the test
    assert "did not answer" in result["reason"]
    assert seen
    cmd = seen[0]
    assert "--remote-debugging-port=" in " ".join(cmd)
    assert "--user-data-dir=" in " ".join(cmd)


def test_launch_installed_browser_missing_is_plain(monkeypatch):
    monkeypatch.setattr(br, "_find_browser_exe",
                        lambda name="chrome": None)
    result = br.launch_installed_browser("chrome", wait_s=0)
    assert result["ok"] is False
    assert "could not find" in result["reason"]


# --- Task-steps wiring ---------------------------------------------------

def test_open_step_reads_back_through_reader():
    def _reader(url):
        return {"ok": True, "path": "attached", "url": url,
                "title": "Shop", "text": "Fence panels from £12.",
                "links": [], "elements": [], "reason": ""}

    result = ts.run_step("open https://example.com/shop",
                         switches=ON, browser_reader=_reader)
    assert result["status"] == "done"
    assert "Shop" in result["detail"]
    assert "Fence panels" in result["detail"]


def test_open_step_failed_read_is_failed_not_done():
    def _reader(url):
        return {"ok": False, "reason": "Playwright is not installed."}

    result = ts.run_step("open https://example.com",
                         switches=ON, browser_reader=_reader)
    assert result["status"] == "failed"
    assert "Playwright" in result["detail"]


def test_open_step_without_playwright_fails_plainly(monkeypatch):
    # No reader, no Playwright: the step fails with the plain
    # reason — it never falls back to opening the OS browser
    # and pretending it read the page. Playwright is simulated
    # absent (the loader stubbed to None) rather than assumed
    # absent: the suite's own auto-installs can install it
    # (PEP 668 fix, Nov 23), so the ambient state no longer
    # proves anything. The stub takes the exact path genuine
    # absence takes inside read_page.
    monkeypatch.setattr(br, "_load_playwright",
                        lambda *a, **k: None)
    result = ts.run_step("open https://example.com", switches=ON)
    assert result["status"] == "failed"
    assert "Playwright" in result["detail"]


def test_open_step_still_needs_the_network_switch():
    result = ts.run_step("open https://example.com",
                         switches={"master": True, "network": False})
    assert result["status"] == "failed"
    assert "network switch" in result["detail"]


def test_run_browser_action_waits_without_allowance():
    result = ts.run_browser_action(
        "click Search on https://example.com")
    assert result["status"] == "needs-you"
    assert "needs your yes" in result["detail"]


def test_run_browser_action_dry_run_logs_only(tmp_path):
    result = ts.run_browser_action(
        "click Search on https://example.com", dry_run=True,
        runs_dir=tmp_path)
    assert result["status"] == "done"
    assert "Dry run" in result["detail"]
    assert list(tmp_path.glob("browser-dry-run-*.md"))


def test_run_browser_action_allowed_acts_and_reads_back(cdp_port):
    page = FakePage()
    browser = FakeBrowser(page, attached=True)
    result = ts.run_browser_action(
        "click Search on https://example.com",
        playwright_factory=make_factory(browser),
        acting_allowed=True)
    # No CDP is listening on the default port here, so the
    # acting half takes the built-in path on the fake.
    assert result["status"] == "done"
    assert "Hello world" in result["detail"]
    assert page.clicked == ["Search"]


def test_run_browser_action_unknown_text_is_skipped():
    result = ts.run_browser_action("do something vague",
                                   acting_allowed=True)
    assert result["status"] == "skipped"


def test_status_text_never_raises():
    text = br.status_text(port=_closed_port())
    assert isinstance(text, str)
    assert "Firefox" in text


def test_load_playwright_install_failure_is_none(monkeypatch):
    # V36 (Nov 18): an action installs Playwright on first use;
    # a failed install returns None (the caller refuses plainly
    # with the venv command) — never a crash, never a hang.
    monkeypatch.setattr(
        br.venv_pip, "ensure_packages",
        lambda *a, **k: (False, "Could not install playwright"))
    assert br._load_playwright(install=True) is None


def test_load_playwright_status_probe_never_installs(monkeypatch):
    # browser_available() is a status probe: it must never
    # download, even when Playwright is missing.
    def _boom(*a, **k):
        raise AssertionError("status probe must never install")

    monkeypatch.setattr(br.venv_pip, "ensure_packages", _boom)
    assert br._load_playwright() is None
    assert br._load_playwright(install=False) is None
