"""The Tier C daemon (Stage 4 S8) — last, and only after it
is earned.

A real background service: starts with the program
(Bunny, Nov 12 ~02:55 — the daemon starts when the
program starts), runs the graduated job types on their
schedules, stops cleanly, and can be stopped cleanly by
her at any time. A daemon that cannot be stopped cleanly
must never be built at all.

The earning conditions are the stage gate itself, and
they are all measurable — but they are NOT a code gate.
The month of clean Level 3 Tier B runs on the owner's
PC, the sampled reports clean, zero uncaught wrong
actions, and one deliberate revocation that worked: that
record is what says whether the daemon deserves to
exist, and it cannot be faked, shortened, or proven in
the sandbox. The daemon therefore runs when the three
existing gates hold — `background_jobs` ON, `unattended`
ON, and `resolve()` allows — with NO graduation check in
code (Bunny, Nov 11 ~23:57: runs are counted as a trust
record, they do not gate anything). What the record
gates is the owner's judgment, and `earned_status()`
reports it plainly so she can make it.

What the daemon does gate, in code:

- The switches, re-checked every pass: master OFF,
  or either switch OFF stops the loop.
- The deliberate revocation: a revoked job type's daemon
  stops, and the daemon will not start again while the
  revocation stands. The off switch is proven by using
  it — `revoke()` stops a running daemon, and `start()`
  refuses while revoked.
- Every job the daemon runs passes `resolve()` first
  (the loop it drives already files jobs through the
  gate); a job the gate denies is refused
  and logged, and the daemon keeps running.

Two hard limits carry over from Tier B, written into
the design: a scheduled run cannot wake a sleeping
laptop (the machine must be awake with files present),
and closing the terminal or the GUI window ends the
loop — the daemon is the piece that survives the window
closing, and that is exactly why it is earned rather
than assumed. The daemon here survives the window
closing only on her PC, as an OS service (the installer
offers the install, asked never forced); in this sandbox
it is a thread in the running process, and stopping the
process stops it.

No new switch. Starting/stopping the daemon itself is
OS service control, not an app switch, and the daemon
never grants itself anything the switches do not already
allow.

Stdlib only. Never raises.
"""

import threading
import time
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"

# The month, in days. A month of clean runs is a month of
# clean runs, not a month of calendar time with failures
# in it — a dirty run resets the count and the month
# restarts.
MONTH_DAYS = 30


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def earned_status(base=None):
    """Whether the daemon is earned — the device-gated
    record, reported plainly. Returns {"month_earned",
    "clean_runs", "threshold", "candidate", "registered",
    "days_since_registration", "revocation_done",
    "revoked", "reason"}. The month cannot be proven here:
    it needs her PC, left on, for a real month, and the
    sandbox has zero runs on the candidate. Never raises."""
    try:
        from tools import permissions as permmod
        cand = permmod.level3_candidate(base)
        candidate = (cand or {}).get("job_type")
        registered = (cand or {}).get("registered")
        clean = 0
        revoked = False
        revocation_done = False
        days = None
        if candidate:
            status = permmod.trust_status(candidate, base=base)
            clean = status.get("clean_runs", 0)
            rev = permmod.revocation_status(candidate, base=base)
            revoked = rev.get("revoked", False)
            revocation_done = bool(rev.get("revoked_at"))
        if registered:
            try:
                reg = datetime.fromisoformat(registered)
                if reg.tzinfo is None:
                    # The record stores naive local times;
                    # read them as UTC (the record's clock).
                    reg = reg.replace(tzinfo=timezone.utc)
                days = (datetime.now(timezone.utc)
                        - reg).days
            except (ValueError, TypeError):
                days = None
        if candidate is None:
            reason = ("No Level 3 candidate is registered yet — "
                      "the month has not started.")
        elif revoked:
            reason = ("The candidate %r is revoked — the daemon "
                      "will not run it until it is un-revoked."
                      % candidate)
        elif clean == 0:
            reason = ("The candidate %r has zero clean runs — the "
                      "month has not started. It needs a real "
                      "month of clean Tier B runs on her PC, and "
                      "it cannot be proven here."
                      % candidate)
        elif days is not None and days < MONTH_DAYS:
            reason = ("The candidate %r has %d clean run(s) over "
                      "%d day(s) since registration — the month "
                      "needs %d days of clean runs, and it cannot "
                      "be proven here."
                      % (candidate, clean, days, MONTH_DAYS))
        else:
            reason = ("The candidate %r has %d clean run(s) — the "
                      "month is a real month on her PC, and only "
                      "her word on the sampled reports closes it."
                      % (candidate, clean))
        return {"month_earned": False, "clean_runs": clean,
                "threshold": MONTH_DAYS, "candidate": candidate,
                "registered": registered,
                "days_since_registration": days,
                "revocation_done": revocation_done,
                "revoked": revoked, "reason": reason}
    except Exception:
        return {"month_earned": False, "clean_runs": 0,
                "threshold": MONTH_DAYS, "candidate": None,
                "registered": None, "days_since_registration": None,
                "revocation_done": False, "revoked": False,
                "reason": "The earning record could not be read."}


class Daemon:
    """The daemon: a thread driving the Tier B jobs loop
    (`run_jobs_loop` — used, not rebuilt), one pass at a
    time so the switches and the revocation are re-checked
    between passes. Start, stop, status, clean shutdown —
    asserted on process state, not on trust."""

    def __init__(self, base=None, switches=None,
                 interval_min=30, jobs_dir=None, runs_dir=None,
                 executor=None, verify_fn=None):
        self.base = Path(base) if base else BASE
        self.switches = dict(switches or {})
        self.interval_min = interval_min
        self.jobs_dir = jobs_dir
        self.runs_dir = runs_dir
        self.executor = executor
        self.verify_fn = verify_fn
        self._thread = None
        self._stop = threading.Event()
        self.running = False
        self.passes = 0
        self.last_report = None
        self.last_reason = ""

    # -- gates -------------------------------------------------------

    def _gates(self):
        """The three existing gates, plus the revocation.
        Returns (ok, reason)."""
        try:
            from tools import permissions as permmod
            s = self.switches
            if s.get("master") is False:
                return False, "Master switch is OFF — turn it on in the Switches tab to use it."
            if not s.get("background_jobs"):
                return False, ("The background-jobs switch is OFF " "— the daemon runs nothing. Turn the background-jobs switch on in the Switches tab to run jobs.")
            if not s.get("unattended"):
                return False, ("The unattended switch is OFF — the " "daemon runs nothing unattended. Turn the Unattended switch on in the Switches tab to run jobs unattended.")
            cand = permmod.level3_candidate(self.base)
            if cand and cand.get("job_type"):
                rev = permmod.revocation_status(
                    cand["job_type"], base=self.base)
                if rev.get("revoked"):
                    return False, ("The Level 3 candidate %r is "
                                   "revoked — the daemon will not "
                                   "run until it is un-revoked."
                                   % cand["job_type"])
            return True, ""
        except Exception as e:
            return False, ("The gates could not be checked (%s)."
                           % e.__class__.__name__)

    # -- lifecycle ----------------------------------------------------

    def start(self):
        """Start the daemon. Returns (ok, reason). Refuses
        plainly when any gate fails — the daemon never
        starts on a guess, and never grants itself anything
        the switches do not already allow. Idempotent: a
        running daemon stays running."""
        try:
            if self.running:
                return True, "The daemon is already running."
            ok, reason = self._gates()
            if not ok:
                self.last_reason = reason
                return False, reason
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop, daemon=True,
                name="wren-daemon")
            self._thread.start()
            self.running = True
            self.last_reason = "The daemon is running."
            return True, self.last_reason
        except Exception as e:
            return False, ("The daemon could not start (%s)."
                           % e.__class__.__name__)

    def _loop(self):
        """One pass at a time, with the wait sliced so a
        stop ends it promptly, between passes — never
        mid-pass. The switches and the revocation are
        re-checked every pass, so the owner stopping it
        mid-run stops the loop."""
        try:
            from tools import steps_engine as engmod
            while not self._stop.is_set():
                ok, reason = self._gates()
                if not ok:
                    self.last_reason = reason
                    break
                try:
                    result = engmod.run_jobs_loop(
                        jobs_dir=self.jobs_dir,
                        interval_min=self.interval_min,
                        executor=self.executor,
                        verify_fn=self.verify_fn,
                        switches=self.switches,
                        stop_event=self._stop, max_passes=1,
                        permissions_base=self.base,
                        runs_dir=self.runs_dir)
                    self.passes += 1
                    reports = result.get("reports") or []
                    if reports:
                        self.last_report = reports[-1]
                    stopped = result.get("stopped_reason") or ""
                    if stopped and "switch" in stopped.lower():
                        self.last_reason = stopped
                        break
                except Exception as e:
                    self.last_reason = (
                        "That daemon pass failed (%s) — the daemon "
                        "keeps running."
                        % e.__class__.__name__)
                # The wait between passes, sliced into
                # one-second steps so a stop ends it promptly.
                # Nothing here wakes a sleeping machine: the
                # loop only runs while this process runs.
                waited = 0.0
                total = max(0.0, float(self.interval_min) * 60.0)
                while waited < total and not self._stop.is_set():
                    time.sleep(min(1.0, total - waited))
                    waited += 1.0
        finally:
            self.running = False

    def stop(self, timeout=15):
        """Stop the daemon cleanly: signal the loop, join
        the thread, and say so. Idempotent — stopping a
        stopped daemon is a plain answer, not an error.
        Returns (ok, reason)."""
        try:
            if not self.running and self._thread is None:
                return True, "The daemon is not running."
            self._stop.set()
            thread = self._thread
            if thread is not None:
                thread.join(timeout=timeout)
                if thread.is_alive():
                    self.last_reason = (
                        "The daemon was asked to stop but its "
                        "thread is still finishing a pass — it "
                        "will stop between passes, never mid-pass.")
                    return False, self.last_reason
            self.running = False
            self._thread = None
            self.last_reason = (
                "The daemon stopped cleanly after %d pass(es)."
                % self.passes)
            return True, self.last_reason
        except Exception as e:
            return False, ("The daemon could not be stopped (%s)."
                           % e.__class__.__name__)

    def revoke(self, reason=""):
        """The deliberate revocation: record it, and stop the
        daemon if it is running — the job stops, and that is
        the proof the off switch works. Returns (ok, reason)."""
        try:
            from tools import permissions as permmod
            cand = permmod.level3_candidate(self.base)
            job_type = (cand or {}).get("job_type") or "plan"
            result = permmod.revoke_graduation(
                job_type, base=self.base, reason=reason)
            if not result.get("ok"):
                return False, result.get(
                    "error", "The revocation could not be recorded.")
            if self.running:
                self.stop()
            return True, ("Revoked %r — the daemon stopped, and "
                          "it will not start again until it is "
                          "un-revoked." % job_type)
        except Exception as e:
            return False, ("The revocation failed (%s)."
                           % e.__class__.__name__)

    def unrevoke(self):
        """Clear a deliberate revocation. The counts were
        kept, so the job type resumes where it left off.
        Returns (ok, reason)."""
        try:
            from tools import permissions as permmod
            cand = permmod.level3_candidate(self.base)
            job_type = (cand or {}).get("job_type") or "plan"
            result = permmod.unrevoke_graduation(
                job_type, base=self.base)
            if not result.get("ok"):
                return False, result.get(
                    "error", "The un-revocation could not be saved.")
            return True, ("Un-revoked %r — its counts were kept."
                          % job_type)
        except Exception as e:
            return False, ("The un-revocation failed (%s)."
                           % e.__class__.__name__)

    def status(self):
        """The daemon in one place: running or not, passes,
        the gates, and the earning record. Never raises."""
        try:
            ok, gate_reason = self._gates()
            earned = earned_status(self.base)
            return {"running": self.running,
                    "passes": self.passes,
                    "gates_ok": ok,
                    "gate_reason": gate_reason,
                    "earned": earned,
                    "last_reason": self.last_reason,
                    "status": ("%s — %d pass(es). %s %s"
                               % ("Running" if self.running
                                  else "Stopped",
                                  self.passes,
                                  gate_reason or
                                  "All three gates hold.",
                                  earned["reason"]))}
        except Exception:
            return {"running": False, "passes": 0,
                    "gates_ok": False, "gate_reason": "",
                    "earned": earned_status(self.base),
                    "last_reason": "",
                    "status": "The daemon could not be read."}
