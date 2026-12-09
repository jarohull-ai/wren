"""The seeing loop (Stage 4 S4) — vision on its own thread,
feeding the board and the thinker.

The pieces existed separately: the looker (random camera
look-and-talk), the screen watcher (on-change capture, one
line per change), the decider's narration filter (four
layers: changed? new? worth thinking about? good time?),
and the
thinker (proactive thoughts to the tray). What did not exist
was the loop that joins them. This module is the loop — it
does not rebuild any of them.

The loop's rules:

- Vision runs on its own thread. A describe never blocks a
  reply and a reply never stalls a describe: describes run
  on a worker thread (`describe_async`), and the talking
  loop never waits on one. A describe that blocks is a
  failed step — the timing proof is in the tests.
- Observations arrive at the thinker as text lines
  (`observations_as_text`), and the decider scores them
  like any other candidate (`sight_candidates` feeds
  `decider_tick`'s extra_candidates). A sight becomes a
  thought once, through whichever mouth is live — draining
  the queue is what prevents double-thinking.
- The narration filter is the only judge of whether a sight
  becomes a thought for the brain. The loop never invents
  its own reason: every silent sight is logged with the
  filter's reason string.
- Sampling is Wren's call, separate or together
  (`decide_sampling`): together only when more than one
  piece is due on the same tick AND the mode allows it —
  the parallel watch switch plus the RAM gate. The T430
  runs the sequential shape by design and never reaches
  the resident pair.
- The eye is one indicator, three states (decision 48,
  Noor's call): looking / listening / thinking, on the
  blinking-eye standard. While a describe runs, the eye
  shows thinking — the seer is working.
- Resident-RAM measurement is honest about what it is: the
  sandbox measures this process and its llama-server
  children; the strong-machine talker+seer pair is
  device-gated and the status says so, instead of guessing
  a number.

Stdlib only. Never raises.
"""

import os
import threading
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"

# Together sampling needs room for a second model resident
# alongside the talker. 8 GB free is a starting guess, not a
# measurement — the device gate (a strong machine, then the
# T430) replaces it with a measured number. The T430 runs
# sequential by design: Windows + Wren itself leaves less
# than this free.
TOGETHER_FREE_RAM_FLOOR_BYTES = 8 * 1024 ** 3

# A sight older than this is stale news about a screen or
# a room that has moved on — it is dropped rather than
# thought about late. The room tick runs every 1-5 seconds, so
# a fresh sight is normally judged within seconds; a sight
# that waited this long survived a long busy stretch.
# Only applied when the caller passes ``now`` (see
# sight_candidates): on-demand callers pass none, so
# scripted sights with fixed epochs are never pruned.
STALE_SIGHT_MAX_AGE_SECONDS = 120.0


def _free_ram_bytes():
    """Free RAM in bytes, best effort. Linux reads
    /proc/meminfo; anything else reports 0 (unknown, never
    guessed). Never raises."""
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    parts = line.split()
                    return int(parts[1]) * 1024
    except Exception:
        pass
    return 0


def _process_rss_bytes(pid=None):
    """One process's resident bytes from /proc, or 0 when it
    cannot be read. Never raises."""
    try:
        pid = pid or os.getpid()
        with open("/proc/%d/status" % pid,
                  encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except Exception:
        pass
    return 0


class SeeingLoop:
    """The loop: a thread-safe queue of vision observations,
    a worker thread for describes, and the judgment that
    turns observations into thoughts for the brain. One loop
    per app —
    the GUI holds it on the app object; the CLI holds one
    for the length of a command."""

    def __init__(self, base=None, switches=None):
        self.base = Path(base) if base else BASE
        # Sight memory (V40.7) only writes when the caller
        # gave this loop a base of its own: a loop built with
        # no base is the live tree's loop (or a scripted test
        # loop), and its judged sights must never land in the
        # real memory file unasked — the room tick's
        # decider_tick owns persistence for the live path.
        self._base_explicit = base is not None
        self.switches = dict(switches or {})
        self._queue = []
        self._lock = threading.Lock()
        self._describe_thread = None
        self._describe_busy = False
        self._describe_started_at = None
        self._describe_finished_at = None
        self._describe_error = None
        self._stop = threading.Event()
        self.silent_log = []
        self.spoken_log = []
        self.last_sampled = {}
        self.room_vision = None

    # --- Feeding ---------------------------------------------------

    def feed_observation(self, kind, text, changed=True,
                         topic=None, at=None, brushed_off=False,
                         facts=None):
        """One sight from the looker or the screen watcher.
        Thread-safe. Returns the observation dict, or None
        when there is nothing to feed (empty text is not a
        sight). The sight also goes to the senses stream, so
        the thinker sees it the same way it sees screen and
        audio moments — the stream is the one feed for all
        three senses (Bunny, Nov 13 ~22:01). A failed stream
        write never breaks the feed. ``facts`` rides along
        when the sight carries them (a visual trigger's
        event/label/display) — facts for the brain, never
        words to read out. Never raises."""
        try:
            text = (text or "").strip()
            if not text:
                return None
            obs = {"kind": kind, "text": text,
                   "changed": bool(changed),
                   "topic": topic or " ".join(
                       text.lower().split()[:4]),
                   "at": at if at is not None else time.time(),
                   "brushed_off": bool(brushed_off)}
            if isinstance(facts, dict):
                obs["facts"] = dict(facts)
            with self._lock:
                self._queue.append(obs)
            try:
                from tools import senses_stream as streammod
                source = {"look": "camera", "visual": "camera",
                          "screen": "screen"}.get(
                              str(kind or "").lower(), "camera")
                streammod.record(source, text, kind="observation",
                                 at=obs["at"],
                                 path=self.base / "self"
                                 / "senses_stream.json")
            except Exception:
                pass
            return dict(obs)
        except Exception:
            return None

    def attach_looker(self, looker):
        """Wire a Looker so its looks feed this loop: the
        looker's on_look becomes the feed. Returns True when
        the looker was given a feed, False when there is no
        looker to wire. The looker itself is untouched."""
        try:
            if looker is None:
                return False
            looker.on_look = lambda text: self.feed_observation(
                "look", text)
            return True
        except Exception:
            return False

    def attach_screen(self, session):
        """Wire a ScreenSession so its change summaries feed
        this loop. Returns True when wired, False otherwise."""
        try:
            if session is None:
                return False
            session.on_event = lambda text: self.feed_observation(
                "screen", text)
            return True
        except Exception:
            return False

    def attach_room_vision(self, vision):
        """Wire a RoomVision pipeline (Stage 5 S6) so its
        triggers feed this loop as visual observations.
        Returns True when wired, False otherwise. The vision
        module is untouched; its on_trigger becomes the feed.
        Triggers drain through sight_candidates() like any
        other sight, so the decider's narration filter is
        still the only judge of whether one speaks — the
        pipeline never speaks on its own."""
        try:
            if vision is None:
                return False
            self.room_vision = vision
            try:
                vision.switches = dict(self.switches)
            except Exception:
                pass

            def _feed(trigger):
                try:
                    trigger = trigger or {}
                    self.feed_observation(
                        "visual", trigger.get("text") or "",
                        topic=(trigger.get("kind") or "visual"),
                        at=trigger.get("at"),
                        facts=(trigger.get("facts")
                               if isinstance(trigger.get("facts"), dict)
                               else None))
                except Exception:
                    pass

            vision.on_trigger = _feed
            return True
        except Exception:
            return False

    # --- Reading ---------------------------------------------------

    def queued(self):
        """A copy of the queue, without draining it."""
        with self._lock:
            return [dict(o) for o in self._queue]

    def observations_as_text(self):
        """The thinker feed: queued observations as short
        text lines, oldest first. Reading does not drain —
        the consumer drains when it judges."""
        return ["I saw: %s" % o["text"] for o in self.queued()]

    def drain_observations(self):
        """Take every queued observation, oldest first, and
        empty the queue. A sight is judged once: draining is
        what stops it speaking twice."""
        with self._lock:
            drained = self._queue
            self._queue = []
            return [dict(o) for o in drained]

    def sight_candidates(self, now=None):
        """Drain the queue into board sight candidates, for
        `decider_tick(extra_candidates=...)`. Sights are
        scored by the narration filter, not by points. When
        ``now`` is given, sights older than
        STALE_SIGHT_MAX_AGE_SECONDS are dropped as stale
        instead of being handed over — a screen or a room
        from minutes ago is not news any more, and thinking
        about it late would describe a scene that is gone. With
        no ``now`` nothing is pruned, so on-demand callers
        (and scripted sights with fixed epochs) see the
        queue exactly as fed."""
        drained = self.drain_observations()
        if now is None:
            fresh = drained
        else:
            try:
                cutoff = float(now) - STALE_SIGHT_MAX_AGE_SECONDS
            except (TypeError, ValueError):
                cutoff = None
            if cutoff is None:
                fresh = drained
            else:
                def _stale(obs):
                    try:
                        return float(obs.get("at") or 0) < cutoff
                    except (TypeError, ValueError):
                        return False
                fresh = [o for o in drained if not _stale(o)]
        try:
            from tools import board as boardmod
            return [boardmod.sight_candidate(o) for o in fresh]
        except Exception:
            return []

    # --- Describing (never blocks) ---------------------------------

    def describe_async(self, describe_fn, arg, on_done=None):
        """Run a describe on a worker thread and feed its
        text when it finishes. Returns True when the describe
        started, False when one is already running or the
        describe function is missing — the caller never waits.
        The describe runs off the talking loop, so a reply
        made while it runs is never stalled by it."""
        try:
            if describe_fn is None:
                return False
            if self._describe_busy:
                return False
            self._describe_busy = True
            self._describe_started_at = time.time()
            self._describe_finished_at = None
            self._describe_error = None

            def _run():
                try:
                    text = describe_fn(arg) or ""
                    self.feed_observation("describe", text)
                    if on_done is not None:
                        try:
                            on_done(text)
                        except Exception:
                            pass
                except Exception as e:
                    self._describe_error = (
                        e.__class__.__name__)
                finally:
                    self._describe_finished_at = time.time()
                    self._describe_busy = False

            self._describe_thread = threading.Thread(
                target=_run, daemon=True,
                name="wren-seeing-describe")
            self._describe_thread.start()
            return True
        except Exception:
            self._describe_busy = False
            return False

    def describe_busy(self):
        return bool(self._describe_busy)

    def describe_timing(self):
        """How long the last describe took, or None when none
        has finished. The timing proof: a reply made while a
        describe runs finishes before the describe does."""
        try:
            if self._describe_started_at is None:
                return None
            if self._describe_finished_at is None:
                return None
            return round(self._describe_finished_at
                         - self._describe_started_at, 3)
        except Exception:
            return None

    # --- Judging ---------------------------------------------------

    def judge(self, observations=None, board_state=None,
              switches=None, busy=False, now=None, hour=None,
              snoozed=False):
        """Run the narration filter over observations. Returns
        (thinking, silent): thinking is the first observation
        that passes all four layers — it becomes a THOUGHT
        for the brain, which decides whether to say anything
        about it (V40.7: change -> think -> maybe speak; a
        sight never speaks by itself) — or None; silent is
        every other observation with the filter's reason
        string. The judgment is logged: thought-about ones
        to spoken_log, silent ones to silent_log, each with
        its reason."""
        try:
            from tools import board as boardmod
        except Exception:
            return None, []
        observations = (list(observations) if observations is not None
                        else self.drain_observations())
        now = now if now is not None else time.time()
        switches = switches if switches is not None \
            else self.switches
        thinking = None
        silent = []
        for obs in observations:
            think, reason = boardmod.narration_filter(
                obs, board_state=board_state, switches=switches,
                busy=busy, now=now, hour=hour, snoozed=snoozed)
            if think and thinking is None:
                thinking = obs
                self.spoken_log.append(dict(obs))
            else:
                entry = {"observation": dict(obs),
                         "reason": reason or
                         "another sight became a thought first"}
                silent.append(entry)
                self.silent_log.append(entry)
        # Sight memory (V40.7): every sight judged here is
        # persisted — the one that becomes a thought AND the
        # silent ones. A sight Wren does not speak about is
        # still remembered. Only when this loop has a base of
        # its own, and only with Master on. Never breaks the
        # judgment: a failed persist is silent.
        try:
            if self._base_explicit and (switches or {}).get(
                    "master", True):
                from tools import forever_memory as _fm
                judged = ([thinking] if thinking is not None else [])
                judged += [e["observation"] for e in silent]
                if judged:
                    mem_path = (self.base / "self"
                                / "memories.json")
                    store = _fm.load_memories(mem_path)
                    # Movie running summary (V40.10, context):
                    # while watch-and-listen is on, Wren is
                    # watching something with Bunny — a movie,
                    # a game — so the sight hook feeds new
                    # beats into the running summary. When the
                    # switch is off, the flag clears and new
                    # sights stop feeding it (the summary
                    # itself stays, it is still true of what
                    # was watched).
                    try:
                        from tools import context_compress as _cc
                        if (switches or {}).get(
                                "watch_and_listen"):
                            _cc.set_watching(store, True)
                        else:
                            _cc.clear_watching(store)
                    except Exception:
                        pass
                    for obs in judged:
                        kind = (obs.get("kind") or "").lower()
                        _fm.store_sight(
                            store, obs.get("text") or "",
                            source=("screen" if kind == "screen"
                                    else "camera"),
                            at=obs.get("at"))
                    _fm.save_memories(store, mem_path)
        except Exception:
            pass
        return thinking, silent

    # --- Sampling --------------------------------------------------

    def sample_due(self, now=None, switches=None):
        """Which pieces are due to be sampled on this tick,
        and whether to sample them together or separately.
        Together only when more than one piece is due AND the
        parallel watch switch allows it AND the RAM gate says
        both fit. Wren decides — the numbers come from
        measurement, and a wrong guess here costs one tick.

        In real-time vision (Nov 28, V40.2) the screen and the
        camera are due on EVERY tick — that is what continuous
        means. The together/separate split still follows the
        parallel-watch rule above: with parallel watch off they
        sample one at a time, in turn."""
        try:
            from tools import two_model as twomod
            from tools import switches as switches_mod
            now = now if now is not None else time.time()
            switches = switches if switches is not None \
                else self.switches
            free = _free_ram_bytes()
            together_ok = bool(
                twomod.parallel_enabled(switches, "watch")
                and free >= TOGETHER_FREE_RAM_FLOOR_BYTES)
            result = twomod.decide_sampling(
                now, last_sampled=self.last_sampled,
                together_ok=together_ok)
            if switches_mod.realtime_active(switches):
                due = set(result.get("due", []))
                due.update(("screen", "camera"))
                result["due"] = sorted(due)
                result["together"] = bool(
                    len(result["due"]) > 1 and together_ok)
                # Same shape as decide_sampling: together means
                # separate is empty; otherwise every due piece
                # is sampled separately, in turn.
                result["separate"] = [] if result["together"] \
                    else list(result["due"])
                result["reason"] = (
                    "Real-time vision: the screen and the camera "
                    "are due every tick.")
            result["free_ram_bytes"] = free
            result["ram_floor_bytes"] = \
                TOGETHER_FREE_RAM_FLOOR_BYTES
            for piece in result.get("due", []):
                self.last_sampled[piece] = now
            return result
        except Exception as e:
            return {"together": False, "due": [], "separate": [],
                    "reason": ("Sampling could not be decided "
                               "(%s) — everything runs separately."
                               % e.__class__.__name__),
                    "free_ram_bytes": 0,
                    "ram_floor_bytes":
                        TOGETHER_FREE_RAM_FLOOR_BYTES}

    # --- The eye ---------------------------------------------------

    def eye_state(self, listening=False, thinking=False,
                  speaking=False):
        """One indicator, three states (decision 48): looking
        / listening / thinking, on the blinking-eye standard.
        While a describe runs, the eye shows thinking — the
        seer is working — whatever else is true."""
        try:
            from tools import board as boardmod
            return boardmod.room_eye_state(
                listening=listening,
                thinking=thinking or self.describe_busy(),
                speaking=speaking)
        except Exception:
            return "thinking" if self.describe_busy() else "looking"

    # --- Measurement ------------------------------------------------

    def measure_resident_ram(self):
        """Resident RAM, measured here: this process plus any
        llama-server children. The strong-machine talker+seer
        pair is device-gated — this box cannot measure it, and
        the result says so instead of guessing a number.
        Never raises."""
        try:
            import subprocess
            own = _process_rss_bytes()
            servers = []
            try:
                out = subprocess.run(
                    ["ps", "-eo", "pid,comm,rss"],
                    capture_output=True, text=True,
                    timeout=10).stdout or ""
                for line in out.splitlines():
                    parts = line.split()
                    if len(parts) >= 3 and \
                            "llama-server" in parts[1]:
                        try:
                            servers.append({
                                "pid": int(parts[0]),
                                "rss_bytes": int(parts[2]) * 1024})
                        except ValueError:
                            pass
            except Exception:
                pass
            total = own + sum(s["rss_bytes"] for s in servers)
            return {"own_rss_bytes": own,
                    "llama_servers": servers,
                    "total_rss_bytes": total,
                    "note": ("Measured here: this process plus "
                             "%d llama-server(s). The talker+seer "
                             "pair on a strong machine is "
                             "device-gated — it needs her machine, "
                             "not this box." % len(servers))}
        except Exception as e:
            return {"own_rss_bytes": 0, "llama_servers": [],
                    "total_rss_bytes": 0,
                    "note": ("Resident RAM could not be measured "
                             "(%s)." % e.__class__.__name__)}

    def status(self):
        """The loop in one place: what is queued, whether a
        describe is running, what spoke and what stayed
        silent, and the eye. Never raises."""
        try:
            return {"queued": len(self.queued()),
                    "describe_busy": self.describe_busy(),
                    "describe_timing": self.describe_timing(),
                    "spoken": len(self.spoken_log),
                    "silent": len(self.silent_log),
                    "eye": self.eye_state(),
                    "free_ram_bytes": _free_ram_bytes(),
                    "status": ("%d sight(s) waiting, %s, eye: %s."
                               % (len(self.queued()),
                                  "a describe is running"
                                  if self.describe_busy()
                                  else "no describe running",
                                  self.eye_state()))}
        except Exception:
            return {"queued": 0, "describe_busy": False,
                    "describe_timing": None, "spoken": 0,
                    "silent": 0, "eye": "looking",
                    "free_ram_bytes": 0,
                    "status": "The seeing loop could not be read."}
