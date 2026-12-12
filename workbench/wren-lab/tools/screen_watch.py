"""Screen watch for Wren PC (V15, #15).

Per-session consent, throttled on-change capture only, one-line
summary per change via vision, never stores raw screenshots;
visible indicator; stops on session end or when the Master switch turns off.

Pillow ImageGrab (already a dependency in watch_learn) grabs a
small, downscaled frame; a hash of the frame decides whether
anything changed — an unchanged screen costs nothing and says
nothing. When it changed, the caller summarises the change
(one line, via the vision path) and the session calls on_event
with it. No screenshot file is ever written.

A session is explicit: start_session() after the owner says
yes for THIS session, end_session() at the end. The Master
switch stops it immediately. Stdlib + PIL only. Never raises.
"""

import hashlib
import tempfile
import threading
import time
from pathlib import Path

try:
    from PIL import ImageGrab
except Exception:
    ImageGrab = None

DEFAULT_INTERVAL_SECONDS = 2.0

# Real-time vision (Nov 28, V40.2): the screen half samples
# every half second while the mode is Real-time — a hash-
# compare loop, so an unchanged screen costs nothing but the
# grab. The pictures interval stays 2.0 seconds.
REALTIME_INTERVAL_SECONDS = 0.5


def capture_screenshot(path=None):
    """One full-size screen capture, saved as a PNG file.

    The capture half grounding (Stage 3 S3-5) needs: the
    watching loop above only keeps a small downscaled frame
    hash, never a file — this is the still picture the
    detector, captioner, and OCR read. ``path`` is where to
    save it (a temp file when none is given). Returns
    (path-or-None, error-or-""): a capture that cannot run —
    no display, no ImageGrab — is a plain refusal, never a
    guess, and no file is left behind. Never raises."""
    if ImageGrab is None:
        return None, ("I cannot capture the screen on this "
                      "machine — screen capture is not available.")
    try:
        img = ImageGrab.grab()
    except Exception:
        return None, ("I could not capture the screen on this "
                      "machine — there is no display to grab.")
    try:
        target = Path(path) if path else Path(
            tempfile.mkdtemp(prefix="wren-ground-")) / "screen.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        img.save(str(target), "PNG")
        return str(target), ""
    except Exception:
        return None, "I captured the screen but could not save it."


def _grab_small():
    """One downscaled screen frame, or None when capture is
    impossible on this machine."""
    if ImageGrab is None:
        return None
    try:
        img = ImageGrab.grab()
    except Exception:
        return None
    try:
        img = img.convert("L").resize((160, 90))
        return img.tobytes()
    except Exception:
        return None


def _frame_hash(frame):
    if frame is None:
        return None
    return hashlib.sha256(frame).hexdigest()


class ScreenSession:
    """One watching session. The caller gives on_event(summary)
    and optionally describe_fn(frame_hash) -> one-line summary.
    The loop runs on a daemon thread and is guarded throughout
    — a capture failure ends the session quietly, never a crash."""

    def __init__(self, on_event, describe_fn=None,
                 interval=DEFAULT_INTERVAL_SECONDS):
        self.on_event = on_event
        self.describe_fn = describe_fn
        self.interval = interval
        self.active = False
        self._thread = None
        self._last_hash = None
        self._stop = threading.Event()

    def start(self):
        """Start watching this session. Returns (ok, error) —
        the error is plain when capture is impossible here."""
        if ImageGrab is None:
            return False, ("I cannot watch the screen on this "
                           "machine — screen capture is not available.")
        if self.active:
            return True, ""
        self._stop.clear()
        self._last_hash = None
        self.active = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return True, ""

    def stop(self):
        """Stop watching. Idempotent."""
        self.active = False
        self._stop.set()
        return True

    def _loop(self):
        while self.active and not self._stop.is_set():
            try:
                frame = _grab_small()
                if frame is None:
                    break
                h = _frame_hash(frame)
                if h != self._last_hash:
                    self._last_hash = h
                    summary = None
                    if self.describe_fn is not None:
                        try:
                            summary = self.describe_fn(h)
                        except Exception:
                            summary = None
                    if summary is None:
                        summary = "The screen changed."
                    try:
                        self.on_event(summary)
                    except Exception:
                        pass
            except Exception:
                break
            self._stop.wait(self.interval)
        self.active = False
