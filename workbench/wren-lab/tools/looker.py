"""Random camera look-and-talk for Wren PC (V15, #17).

Looks on its own every 3-15 minutes (the same random roller
as thinking — Bunny confirmed 2026-11-10 ~20:14 that 3-15 min
is fine for looking too), never while the owner types or
speaks, a "Looking now" indicator, per-session consent,
Master switch kill. NO quiet hours (Bunny, Nov 13 ~23:11 —
fixed 22:00-07:00 windows are gone everywhere; the owner
tells Wren, and Wren decides for itself from live context).
NO 24-hour view cooldown (Bunny, Nov 13 ~21:53): the same
view is not repeated because its CONTENT matches the last
description spoken (content-word overlap over 70% = the
same scene, already said), never because a day has not passed.

Hardware-gated: when no camera is found it refuses plainly,
like the image-gen hardware gate. Capture is OpenCV when
installed, otherwise a plain refusal — no fake camera. A look
is described by the VLM (#16) or, when no vision model is
loaded, by the built-in analyse — only what was actually
seen, never guessed.

Real-time vision (Nov 28, V40.2) adds a continuous mode:
one camera held open, frames read about twice a second,
faces detected in memory (no still is ever written for the
feed — only one temp still, overwritten, for the periodic
describe), and the room pipeline fed from the frames. The
random 3-15 minute timer is suspended while continuous is
on — the feed replaces it — and resumes with a fresh delay
when continuous stops. The periodic describe goes through
the seeing loop's describe_async, which skips when a
describe is already running: a busy describe means the
frame is skipped, never queued, and the next interval
describes the latest frame.

Stdlib + OpenCV-when-present only. Never raises.
"""

import os
import random
import re
import tempfile
import threading
import time

MIN_DELAY_SECONDS = 3 * 60
MAX_DELAY_SECONDS = 15 * 60
# Content overlap over this with the last description spoken
# is the same view, already said (§12.1).
REPEAT_OVERLAP = 0.7
# Continuous mode (Nov 28, V40.2): frames a second, and a
# describe every ten seconds to start — a starting guess,
# the machine sets the real pace.
CONTINUOUS_FRAME_INTERVAL_SECONDS = 0.5
CONTINUOUS_DESCRIBE_INTERVAL_SECONDS = 10.0

# Mouth-motion sensing (Nov 28, V40.2 — voice binding,
# §11.12): the mean pixel change in a face's mouth region
# between two frames that counts as the mouth moving. A
# speaking mouth reshapes a lot between two frames half a
# second apart; a still mouth barely changes. Starting
# guess — the real room measures it. The window a face
# counts as speaking after its mouth last moved: 1.5 s,
# three frames at ~2 fps, so a syllable caught between two
# frames still counts.
MOUTH_CHANGE_THRESHOLD = 8.0
MOUTH_MOTION_WINDOW_SECONDS = 1.5


def mouth_change(prev_gray, gray, box):
    """Mean pixel change in the mouth region between two
    grayscale frames — how much the mouth moved. ``box`` is
    a face box in the 0-1000 space; the mouth is the lower
    third of the face. Returns a 0-255-ish score, or 0.0
    when the frames or the box are unusable. Pure numpy,
    no camera, no files. Never raises."""
    try:
        import numpy as np
    except Exception:
        return 0.0
    try:
        if prev_gray is None or gray is None:
            return 0.0
        prev = np.asarray(prev_gray)
        cur = np.asarray(gray)
        if prev.shape != cur.shape or prev.ndim != 2:
            return 0.0
        height, width = prev.shape[:2]
        if height <= 0 or width <= 0:
            return 0.0
        x, y, w, h = [float(v) for v in box]
        # 0-1000 box space -> frame pixels.
        x0 = int(x * width / 1000.0)
        y0 = int(y * height / 1000.0)
        x1 = int((x + w) * width / 1000.0)
        y1 = int((y + h) * height / 1000.0)
        # The mouth is the lower third of the face.
        my0 = y0 + 2 * (y1 - y0) // 3
        x0 = max(0, min(width - 1, x0))
        x1 = max(x0 + 1, min(width, x1))
        my0 = max(0, min(height - 1, my0))
        y1 = max(my0 + 1, min(height, y1))
        prev_m = prev[my0:y1, x0:x1].astype("float32")
        cur_m = cur[my0:y1, x0:x1].astype("float32")
        if prev_m.size == 0:
            return 0.0
        return float(np.mean(np.abs(cur_m - prev_m)))
    except Exception:
        return 0.0


def camera_available():
    """True when OpenCV is importable AND a camera opens.
    A missing camera is a plain no, never a guess."""
    try:
        import cv2
    except Exception:
        return False
    cap = None
    try:
        cap = cv2.VideoCapture(0)
        ok = cap.isOpened()
        return bool(ok)
    except Exception:
        return False
    finally:
        try:
            if cap is not None:
                cap.release()
        except Exception:
            pass


def capture_once(path):
    """Grab one frame from the camera to path. Returns
    (ok, error) — the error is plain when there is no camera."""
    try:
        import cv2
    except Exception:
        return False, "OpenCV is not installed, so I cannot use the camera."
    cap = None
    try:
        cap = cv2.VideoCapture(0)
        if not cap.isOpened():
            return False, "No camera was found — I cannot look."
        ok, frame = cap.read()
        if not ok or frame is None:
            return False, "The camera did not give me a picture."
        cv2.imwrite(str(path), frame)
        return True, ""
    except Exception as e:
        return False, "The camera failed (%s)." % e
    finally:
        try:
            if cap is not None:
                cap.release()
        except Exception:
            pass


def next_delay(rng=None):
    rng = rng or random
    return rng.randint(MIN_DELAY_SECONDS, MAX_DELAY_SECONDS)


def is_repeat(description, last_description):
    """True when this description is the same view already
    spoken: its content words overlap the last description by
    more than 70%. Repetition is prevented by content, not the
    clock. Never raises."""
    try:
        from tools import senses_stream as streammod
        return streammod.content_overlap(
            description or "", last_description or "") > REPEAT_OVERLAP
    except Exception:
        return False


# The person-would-remark bar (V40.7 Slice 2): a look is worth
# thinking about only when a person in the room would actually
# remark on it — not on every novel or changed thing. A remark
# needs something to remark ON: a living thing, someone doing
# something, something appearing / leaving / going wrong, or
# something unexpected. A plain description of the screen being
# a screen is never worth a remark, however new it is.
_REMARK_LIVING = (
    "person", "someone", "somebody", "people", "person 1",
    "person 2", "person 3", "child", "baby", "woman", "man",
    "cat", "dog", "bird", "face", "hand", "someone's",
)
_REMARK_DOING = (
    "walked", "walking", "leapt", "entered", "entering", "left",
    "leaving", "appeared", "appearing", "disappeared", "looking",
    "waving", "waved", "raised", "raising", "fell", "falling",
    "opened", "opening", "closed", "moving", "moved", "talking",
    "speaking", "laughing", "crying", "sleeping", "eating",
    "running", "standing", "sitting", "typing", "reading",
    "playing", "dancing", "pointing", "reaching", "holding",
    "carrying", "driving", "cooking", "arrived", "arriving",
    "came in", "went out", "looking at the camera",
)
_REMARK_SURPRISE = (
    "suddenly", "unexpected", "strange", "unusual", "different",
    "new ", "broken", "burning", "on fire", "wrong", "missing",
    "fallen", "knocked over", "spilled",
)
_GENERIC_SCREEN = (
    "the screen ", "the screen,", "the screen.", "a window is open",
    "the desktop", "a browser window", "the screen shows",
    "the screen changed", "nothing changed", "the display shows",
    "a blank screen", "an empty screen",
)


def has_something_to_say(description):
    """A look is worth thinking about only when a person would
    actually remark on it. Not \"nothing\", not an error, not
    empty — and not a plain description of the screen being a
    screen. A remark needs something to remark on: a living
    thing, someone doing something, something appearing or
    leaving or going wrong, or something unexpected. The
    description is CONTEXT for the brain, never words to read
    out — this gate only decides whether the sight is worth
    the brain's attention at all."""
    text = (description or "").strip().lower()
    if not text:
        return False
    if text.startswith(("i could not", "no camera", "the camera",
                        "nothing", "i cannot")):
        return False
    words = " " + re.sub(r"[^a-z0-9 ]+", " ", text) + " "
    for marker in _REMARK_LIVING + _REMARK_DOING + _REMARK_SURPRISE:
        if " %s " % marker.strip() in words:
            return True
    # A generic screen-state description, with nothing to
    # remark on in it, stays silent however new it is.
    if text.startswith(_GENERIC_SCREEN):
        return False
    # Anything else that survived the empty/error gates but
    # carries no remark signal is not worth a remark either:
    # a person would not speak up about it.
    return False


class Looker:
    """The look loop: per-session consent, random cadence,
    busy guard. The caller gives describe_fn(path) ->
    description text and on_look(text). All state is plain
    data."""

    def __init__(self, describe_fn=None, on_look=None,
                 on_looking=None, is_busy=None, on_frame=None):
        self.describe_fn = describe_fn
        self.on_look = on_look
        self.on_looking = on_looking
        self.is_busy = is_busy
        # Stage 5 S6: the camera-aware room pipeline reads
        # the still after a successful capture — on_frame is
        # called with the still's path, whether or not the
        # description was worth saying. The pipeline needs
        # frames even when nothing is worth saying, because
        # entering is about faces, not descriptions.
        self.on_frame = on_frame
        self.consent = False
        self.active = False
        self.last_look_at = None
        self.next_at = None
        # The last description spoken — the content dedupe
        # reads this, not a clock.
        self.last_description = None
        # Continuous real-time watching (Nov 28, V40.2).
        self.continuous = False
        self._continuous_thread = None
        self._continuous_stop = None
        self._continuous_capture = None
        # Mouth-motion state (Nov 28, V40.2 — voice binding,
        # §11.12): the last grayscale frame, and the face
        # boxes whose mouth moved recently, (box, monotonic).
        # In memory only, forgotten when continuous stops.
        self._prev_gray = None
        self._mouth_boxes = []

    def mouth_moving_boxes(self, now=None, window=None):
        """Face boxes (0-1000 space) whose mouth moved within
        the last ``window`` seconds. The room pipeline maps
        these to Face labels. Empty when nobody's mouth is
        moving, or when the camera is not running. Never
        raises."""
        try:
            now = now if now is not None else time.monotonic()
            window = MOUTH_MOTION_WINDOW_SECONDS \
                if window is None else float(window)
            live = [(box, at) for box, at in self._mouth_boxes
                    if now - at <= window]
            self._mouth_boxes = live
            # One entry per box: a mouth that moved on two
            # frames in a row is still one moving mouth.
            seen = []
            for box, _at in live:
                if box not in seen:
                    seen.append(box)
            return seen
        except Exception:
            return []

    def _mouth_update(self, frame, boxes):
        """Score mouth motion in this frame against the last
        one, and remember the boxes whose mouth moved. The
        frame is a numpy array from the camera; the boxes
        are the 0-1000 detections for it. Never raises."""
        try:
            import numpy as np
        except Exception:
            return
        try:
            if frame is None or getattr(frame, "shape", None) is None:
                return
            if len(frame.shape) == 2:
                gray = np.asarray(frame).astype("uint8")
            elif len(frame.shape) == 3:
                gray = np.asarray(frame).mean(axis=2).astype("uint8")
            else:
                return
            now = time.monotonic()
            if self._prev_gray is not None:
                for box in (boxes or []):
                    if mouth_change(self._prev_gray, gray, box) \
                            >= MOUTH_CHANGE_THRESHOLD:
                        self._mouth_boxes.append((tuple(box), now))
            # Keep only the recent window — old motion is
            # not speech.
            self._mouth_boxes = [
                (box, at) for box, at in self._mouth_boxes
                if now - at <= MOUTH_MOTION_WINDOW_SECONDS]
            self._prev_gray = gray
        except Exception:
            pass

    def start_continuous(self, on_boxes=None,
                         describe_async_fn=None,
                         frame_interval=None,
                         describe_interval=None,
                         capture=None, detect_fn=None):
        """Hold the camera open and watch continuously: read a
        frame about twice a second, detect faces in memory,
        hand the boxes to ``on_boxes`` (the room pipeline),
        and every ``describe_interval`` seconds write one
        temp still and ask ``describe_async_fn`` to describe
        it — the seeing loop's describe_async, which skips
        when a describe is already running, so a busy
        describe means the frame is skipped, never queued.

        ``capture`` and ``detect_fn`` are for scripted tests:
        a capture-like object with read()/release()/isOpened()
        and a detector like room_vision.detect_faces_array.
        Production passes neither and the camera is opened
        here. Returns (ok, error) — a plain refusal when
        there is no camera, or when the session is not on.
        The random timer is suspended while continuous runs.
        Never raises."""
        try:
            if self.continuous:
                return True, ""
            if not self.active or not self.consent:
                return False, ("looking is not on for this session")
            frame_interval = CONTINUOUS_FRAME_INTERVAL_SECONDS \
                if frame_interval is None else float(frame_interval)
            describe_interval = CONTINUOUS_DESCRIBE_INTERVAL_SECONDS \
                if describe_interval is None else float(describe_interval)
            cap = capture
            if cap is None:
                try:
                    import cv2
                except Exception:
                    return False, ("OpenCV is not installed, so I "
                                   "cannot use the camera.")
                cap = cv2.VideoCapture(0)
                try:
                    if not cap.isOpened():
                        cap.release()
                        return False, ("No camera was found — I "
                                       "cannot look.")
                except Exception:
                    return False, ("No camera was found — I "
                                   "cannot look.")
            else:
                try:
                    if not cap.isOpened():
                        return False, ("No camera was found — I "
                                       "cannot look.")
                except Exception:
                    return False, ("No camera was found — I "
                                   "cannot look.")
            if detect_fn is None:
                try:
                    from tools import room_vision as rvmod
                    detect_fn = rvmod.detect_faces_array
                except Exception:
                    detect_fn = None
            self._continuous_capture = cap
            self._continuous_stop = threading.Event()
            self.continuous = True
            thread = threading.Thread(
                target=self._continuous_loop,
                args=(on_boxes, describe_async_fn,
                      frame_interval, describe_interval,
                      detect_fn),
                daemon=True)
            self._continuous_thread = thread
            thread.start()
            return True, ""
        except Exception as e:
            self.continuous = False
            return False, "Continuous watching failed (%s)." \
                % e.__class__.__name__

    def _continuous_loop(self, on_boxes, describe_async_fn,
                         frame_interval, describe_interval,
                         detect_fn):
        """The continuous thread: read, detect, hand the
        boxes on, describe on the interval. A failed read
        is a missed frame, not a crash — the loop waits and
        tries again. Never raises."""
        try:
            cap = self._continuous_capture
            stop = self._continuous_stop
            last_describe = 0.0
            # The still writer is imported once, before the
            # first frame: importing it inside the describe
            # branch stalled the frame loop mid-stream for
            # the whole import (on a loaded box the first
            # import took over a minute, and no box was fed
            # until it finished). No cv2 means no describes,
            # never no frames — as before.
            try:
                import cv2 as _cv2
            except Exception:
                _cv2 = None
            # Bug V2 (vision cycle, Dec 5): every describe used
            # ONE shared still file, so a slow describe (a VLM
            # takes seconds) read a LATER frame than the one it
            # was called with — the loop overwrote the file on
            # the next interval while the describe was still
            # running. Each describe now gets its own file, so
            # a describe always reads the frame it was called
            # with. Old stills are swept (older than 5 minutes
            # — far longer than any describe) so they do not
            # accumulate.
            still_dir = tempfile.gettempdir()
            still_counter = [0]

            def _sweep_old_stills():
                try:
                    now_s = time.time()
                    for name in os.listdir(still_dir):
                        if not name.startswith(
                                "wren_look_realtime_"):
                            continue
                        if not name.endswith(".jpg"):
                            continue
                        try:
                            p = os.path.join(still_dir, name)
                            if now_s - os.path.getmtime(p) > 300:
                                os.unlink(p)
                        except Exception:
                            pass
                except Exception:
                    pass
            while stop is not None and not stop.is_set():
                try:
                    ok, frame = cap.read()
                except Exception:
                    ok, frame = False, None
                if ok and frame is not None:
                    boxes = []
                    if detect_fn is not None:
                        try:
                            found = detect_fn(frame)
                            boxes = (found or {}).get("boxes") or []
                        except Exception:
                            boxes = []
                    # Mouth motion (voice binding, §11.12):
                    # which face's mouth is moving in this
                    # frame — scored before the boxes are
                    # handed on, so the pipeline reads fresh
                    # motion for the same frame.
                    try:
                        self._mouth_update(frame, boxes)
                    except Exception:
                        pass
                    try:
                        if on_boxes is not None:
                            on_boxes(list(boxes))
                    except Exception:
                        pass
                    now = time.time()
                    if describe_async_fn is not None and \
                            now - last_describe >= describe_interval:
                        last_describe = now
                        try:
                            if _cv2 is not None:
                                _sweep_old_stills()
                                still_counter[0] += 1
                                still_path = os.path.join(
                                    still_dir,
                                    "wren_look_realtime_%d.jpg"
                                    % still_counter[0])
                                _cv2.imwrite(still_path, frame)
                                describe_async_fn(still_path)
                        except Exception:
                            pass
                try:
                    stop.wait(frame_interval)
                except Exception:
                    time.sleep(frame_interval)
        except Exception:
            pass

    def stop_continuous(self):
        """Stop continuous watching and release the camera.
        The random timer resumes with a fresh delay, so a
        look does not fire the moment continuous stops.
        Returns True. Never raises."""
        try:
            if self._continuous_stop is not None:
                self._continuous_stop.set()
            thread = self._continuous_thread
            if thread is not None and thread.is_alive():
                thread.join(timeout=2.0)
            cap = self._continuous_capture
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
            self._continuous_capture = None
            self._continuous_thread = None
            self._continuous_stop = None
            self.continuous = False
            # Mouth motion dies with continuous watching:
            # the last frame and the moving boxes are
            # session-only, never kept past the session.
            self._prev_gray = None
            self._mouth_boxes = []
            try:
                self.next_at = time.time() + next_delay()
            except Exception:
                pass
            return True
        except Exception:
            self.continuous = False
            return True

    def start_session(self):
        """Per-session consent: the owner said yes to looking
        for THIS session. Returns (ok, error)."""
        if not camera_available():
            return False, ("No camera was found on this machine — "
                           "I cannot look, and I will not pretend I can.")
        self.consent = True
        self.active = True
        self.next_at = time.time() + next_delay()
        return True, ""

    def end_session(self):
        self.stop_continuous()
        self.consent = False
        self.active = False
        return True

    def should_look(self, now=None, hour=None):
        now = now if now is not None else time.time()
        if not self.active or not self.consent:
            return False, "looking is not on for this session"
        if self.continuous:
            return False, ("continuous watching is on — the "
                           "random timer is suspended")
        if self.is_busy is not None:
            try:
                if self.is_busy():
                    return False, "busy"
            except Exception:
                pass
        if self.next_at is not None and now < self.next_at:
            return False, "not time yet"
        return True, ""

    def look_once(self, path="/tmp/wren_look.jpg", now=None):
        """One look: capture, describe, deliver when there is
        something to say. Returns (delivered, text_or_error)."""
        now = now if now is not None else time.time()
        ok, reason = self.should_look(now=now)
        if not ok:
            return False, reason
        self.next_at = now + next_delay()
        try:
            if self.on_looking:
                self.on_looking()
        except Exception:
            pass
        ok, err = capture_once(path)
        if not ok:
            return False, err
        try:
            if self.on_frame is not None:
                self.on_frame(path)
        except Exception:
            pass
        description = ""
        if self.describe_fn is not None:
            try:
                description = self.describe_fn(path) or ""
            except Exception as e:
                description = ""
        if not has_something_to_say(description):
            return False, "nothing worth saying in this view"
        if is_repeat(description, self.last_description):
            return False, "already talked about this view — same scene"
        self.last_description = description
        self.last_look_at = now
        # The raw description goes to the look feed — context
        # for the brain, never a framed sentence. The brain
        # phrases anything said about the look, in its own
        # words (V40.7); nothing here is spoken verbatim.
        text = description
        try:
            if self.on_look:
                self.on_look(text)
        except Exception:
            pass
        return True, text
