"""Shared test fixtures.

Two rules live here.

1. After every test, wait for any GUI background worker still
   running. ``App._run_in_thread`` workers are daemon threads; a
   test that builds the app and destroys its root leaves them
   running, and one once crashed the suite while a later test
   started a llama server (Stage 4 S0, Nov 12 — four ``-q``
   aborts at the same stack, ``-v`` runs completing). The wait is
   a no-op when the GUI was never imported, and it never fails a
   test.

2. A GUI built in a test never starts a real server. ``WrenGui``
   schedules its startup model load with after(1000); the design
   intent (gui/app.py) is that it never fires in a test, because
   mainloop never runs there — but tests that pump the event loop
   (root.update(), for thread callbacks) DO fire after()
   callbacks, and a pumped loop past 1s starts a real 8B
   llama-server: 5 GB, an OOM kill, and a leaked registry entry
   + worker thread that fail the thread tests, the model-picker
   no-server test, and the multimodel status test (staging suite,
   Nov 14 — twice, identically, 3625 passed / 5 failed). The
   load logic itself is covered by the direct startup_load tests
   (fake loaders, no GUI), so neutering the GUI callback here
   loses no coverage: building the GUI in a test loads nothing.
"""

import os
import sys

import pytest


@pytest.fixture(autouse=True)
def _wait_for_gui_background_threads():
    yield
    try:
        appmod = sys.modules.get("gui.app")
        if appmod is None:
            return
        appmod.wait_for_background_threads(timeout=15)
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _no_real_startup_model_load_in_tests(monkeypatch):
    # Resolve through sys.modules, NOT `import gui.app as`:
    # the `as` form binds via the parent package's `app`
    # attribute, which a sys.modules-eviction test can leave
    # pointing at a stale second module instance while
    # `from gui.app import WrenGui` (what tests build from)
    # resolves through sys.modules — the neuter then patches
    # the wrong class and a real server leaks (V36 pack6 hunt,
    # Nov 18). sys.modules is the canonical module.
    try:
        import gui.app  # noqa: F401  (ensures it is imported)
        appmod = sys.modules["gui.app"]
    except Exception:
        return
    monkeypatch.setattr(
        appmod.WrenGui, "_startup_load_models",
        lambda self: None)


@pytest.fixture(autouse=True)
def _no_real_embedder_server_in_tests(monkeypatch):
    # Prevent unit tests that go through do_channel.decide() from
    # spawning a real llama-server embedder process and waiting up to
    # 120s for /health before falling back to keyword search.
    # Opt back in for live embedder tests with WREN_DISABLE_EMBEDDER=0.
    if "WREN_DISABLE_EMBEDDER" not in os.environ:
        monkeypatch.setenv("WREN_DISABLE_EMBEDDER", "1")
