"""Long-run autonomous mode for Wren PC (V15, #4, second half).

Days unattended on a PC that stays on: think ticks, downtime,
a task queue, self-checks, a journal, a daily report, and
state saved after every step — so a restart never loses where
it was. The PC form ports directly (no Doze, no app sandbox).

The long-run half never does anything the owner did not allow:
no logins, no buying, no posting, no control of another app,
no contacting anyone. Its queue is the owner's task lists, run
through the same executors as a manual run. After 3 failures
in a row it pauses and says so in the journal, instead of
spinning forever.

State lives in self/longrun.json. Stdlib only. Never raises —
a failed step is journaled, not a crash.
"""

import json
from datetime import date, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
STATE_FILE = BASE / "self" / "longrun.json"
JOURNAL_FILE = BASE / "self" / "longrun_journal.txt"
REPORTS_DIR = BASE / "self" / "longrun_reports"

# Activity stream, record half (Stage 3 S3-2). One structured
# record per thing Wren does alone, in self/activity.jsonl; the
# journal above stays the human-readable log — the record
# extends it, it does not replace it. Retention follows the
# decided journal rule (decision 14): a month raw, then
# summaries only (see prune_activity).
ACTIVITY_FILE = BASE / "self" / "activity.jsonl"
ACTIVITY_SUMMARY_FILE = BASE / "self" / "activity_summaries.jsonl"
ACTIVITY_RETENTION_DAYS = 30

MAX_FAILURES_BEFORE_PAUSE = 3


def _live_switches():
    """The live switches file, or {} when it cannot be read.
    Only the longrun_autonomous key is ever read here."""
    try:
        data = json.loads((BASE / "self" / "switches.json").read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _blank_state():
    return {"enabled": False, "paused": False, "pause_reason": "",
            "queue": [], "failures_in_a_row": 0,
            "last_tick": None, "last_daily_report": None}


def _load_state(path=None):
    path = Path(path) if path else STATE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _blank_state()
    if not isinstance(data, dict):
        return _blank_state()
    out = _blank_state()
    out.update({k: v for k, v in data.items() if k in out})
    if not isinstance(out["queue"], list):
        out["queue"] = []
    return out


def _save_state(state, path=None):
    path = Path(path) if path else STATE_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


class LongRun:
    """The long-run loop. The caller (GUI timer / CLI daemon)
    calls tick() regularly; tick() does one small step and saves
    state after it, every time."""

    def __init__(self, state_path=None, activity_path=None,
                 journal_path=None, switches=None):
        self.state_path = Path(state_path) if state_path else STATE_FILE
        self.state = _load_state(self.state_path)
        # Activity record paths (Stage 3 S3-2): default to the
        # real files; tests pass tmp paths here.
        self.activity_path = Path(activity_path) if activity_path else None
        self.journal_path = Path(journal_path) if journal_path else None
        # The longrun_autonomous switch (audit gap W1): an
        # explicit dict decides; None reads the live switches
        # file on every check, so flipping the switch takes
        # effect without a restart.
        self.switches = dict(switches) if switches is not None else None

    def _switch_on(self):
        """Whether long-run work is allowed right now."""
        if self.switches is not None:
            return bool(self.switches.get("longrun_autonomous", False))
        return bool(_live_switches().get("longrun_autonomous", False))

    def save(self):
        return _save_state(self.state, self.state_path)

    def enable(self):
        """Turn long-run on — refused (False) when the
        longrun_autonomous switch is OFF. Nothing changes
        on a refusal, and nothing is journaled for it."""
        if not self._switch_on():
            return False
        self.state["enabled"] = True
        self.state["paused"] = False
        self.state["pause_reason"] = ""
        self.journal("Long-run mode enabled.")
        self.save()
        return True

    def disable(self):
        self.state["enabled"] = False
        self.journal("Long-run mode disabled.")
        self.save()
        return True

    def pause(self, reason):
        self.state["paused"] = True
        self.state["pause_reason"] = reason
        self.journal("Paused: %s" % reason)
        self.save()
        return True

    def active(self):
        return bool(self.state.get("enabled")) and not \
            self.state.get("paused")

    def journal(self, line):
        """Append one line to the journal, timestamped. A
        journal failure never breaks the step it records."""
        try:
            path = JOURNAL_FILE
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write("%s %s\n" % (datetime.now().isoformat(), line))
        except OSError:
            pass

    def daily_report_path(self, day=None):
        day = day or date.today().isoformat()
        return REPORTS_DIR / ("report-%s.txt" % day)

    def write_daily_report(self, summary, day=None):
        """Write today's report. Returns the path, or None."""
        try:
            path = self.daily_report_path(day)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("Wren long-run report for %s\n\n%s\n"
                            % (day or date.today().isoformat(), summary),
                            encoding="utf-8")
            self.state["last_daily_report"] = str(path)
            self.save()
            return str(path)
        except OSError:
            return None

    def queue_list(self, lines, source="left by the owner"):
        """Add task lines to the queue. Returns the number added."""
        added = 0
        for line in lines or []:
            line = (line or "").strip()
            if not line:
                continue
            self.state["queue"].append(
                {"text": line, "source": source, "done": False,
                 "failed": False, "added": date.today().isoformat()})
            added += 1
        self.save()
        return added

    def pending_queue(self):
        return [q for q in self.state.get("queue", [])
                if not q.get("done") and not q.get("failed")]

    def mark_step_done(self, text):
        for q in self.state.get("queue", []):
            if q.get("text") == text and not q.get("done"):
                q["done"] = True
                self.state["failures_in_a_row"] = 0
                self.journal("Done: %s" % text)
                self.save()
                return True
        return False

    def mark_step_failed(self, text, reason=""):
        for q in self.state.get("queue", []):
            if q.get("text") == text and not q.get("failed"):
                q["failed"] = True
                self.state["failures_in_a_row"] = \
                    self.state.get("failures_in_a_row", 0) + 1
                self.journal("Failed: %s (%s)" % (text, reason or "no reason given"))
                if self.state["failures_in_a_row"] >= MAX_FAILURES_BEFORE_PAUSE:
                    self.state["paused"] = True
                    self.state["pause_reason"] = (
                        "3 failures in a row — paused instead of spinning.")
                    self.journal("Paused after 3 failures in a row.")
                self.save()
                return True
        return False

    def tick(self, think_fn=None, self_check_fn=None, health_check_fn=None):
        """One long-run step: a think tick, a self-check, then
        the next queued task. Returns what happened, in plain
        words. State is saved after the step, every time.

        health_check_fn (Stage 3 S3-2) is the health watch: it
        returns findings (one line + fix each) or [] on a healthy
        machine. A failing health check is a note, never a broken
        tick — the watch speaks only when something is wrong."""
        if not self._switch_on():
            return ("long-run is off — the longrun_autonomous " "switch is OFF. Turn it on in the Switches tab to use it.")
        if not self.active():
            return "long-run is off or paused."
        self.state["last_tick"] = datetime.now().isoformat()
        done = []
        if think_fn is not None:
            try:
                thought = think_fn()
                if thought:
                    done.append("thought: %s" % thought)
            except Exception as e:
                done.append("think tick failed (%s)" % e)
        if self_check_fn is not None:
            try:
                check = self_check_fn()
                if check:
                    done.append("self-check: %s" % check)
            except Exception as e:
                done.append("self-check failed (%s)" % e)
        if health_check_fn is not None:
            try:
                findings = health_check_fn()
                if findings:
                    if isinstance(findings, str):
                        done.append("health: %s" % findings)
                    else:
                        for f in findings:
                            line = f.get("line", "") if isinstance(f, dict) else str(f)
                            fix = f.get("fix", "") if isinstance(f, dict) else ""
                            done.append("health: %s %s" % (line, fix))
                            record_activity(
                                "health watch spoke: %s" % line,
                                kind="health", tier="measured",
                                evidence=[line, fix] if fix else [line],
                                blind_spots=["I did not check anything beyond "
                                             "the health watch's own checks."],
                                path=self.activity_path,
                                journal_path=self.journal_path)
            except Exception as e:
                done.append("health check failed (%s)" % e)
        self.save()
        return "; ".join(done) if done else "tick done — nothing to do."


# --- Activity stream, record half (Stage 3 S3-2) -----------------------
# One record per thing Wren does alone, with evidence and
# declared blind spots. Two tiers of honesty, per the design:
# "measured" facts are derivable by deterministic code;
# "interpreted" claims are marked as different, never dressed
# up as measured. The briefing and day review answer "what did
# you do while I was away?" / "what did you do yesterday?"
# from these records — the full record with evidence, blind
# spots included.

def record_activity(action, kind="task", evidence=None,
                    blind_spots=None, tier="measured",
                    source="long-run", day=None, time=None,
                    path=None, journal_path=None):
    """Record one thing Wren did alone. Returns the record, or
    None when it could not be written (a failed write is said
    plainly by the caller, never a crash here). The same line
    is also written to the human-readable journal, so the two
    records never drift apart."""
    action = (action or "").strip()
    if not action:
        return None
    if tier not in ("measured", "interpreted"):
        tier = "interpreted"
    stamp = datetime.now()
    record = {
        "date": day or stamp.date().isoformat(),
        "time": time or stamp.time().strftime("%H:%M:%S"),
        "action": action,
        "kind": str(kind or "task"),
        "tier": tier,
        "evidence": [str(e) for e in (evidence or []) if str(e).strip()],
        "blind_spots": [str(b) for b in (blind_spots or [])
                        if str(b).strip()],
        "source": str(source or "long-run"),
    }
    try:
        p = Path(path) if path else ACTIVITY_FILE
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        return None
    try:
        jp = Path(journal_path) if journal_path else JOURNAL_FILE
        jp.parent.mkdir(parents=True, exist_ok=True)
        with open(jp, "a", encoding="utf-8") as f:
            f.write("%s [%s] %s\n" % (stamp.isoformat(), tier, action))
    except OSError:
        pass
    return record


def load_activity(day=None, path=None):
    """All activity records, optionally only one day. A missing
    or broken file reads as no records — never a crash."""
    p = Path(path) if path else ACTIVITY_FILE
    out = []
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except (FileNotFoundError, OSError):
        return out
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict) or not rec.get("action"):
            continue
        if day is not None and str(rec.get("date", "")) != str(day):
            continue
        out.append(rec)
    return out


def activity_summary(day, path=None, journal_path=None):
    """The full record for one day, with evidence and blind
    spots — the answer to "what did you do yesterday?" /
    "what did you do while I was away?". Measured facts and
    interpreted claims are labelled differently, and the things
    not seen are stated plainly. Never invents: a day with no
    records says so."""
    records = load_activity(day, path)
    if not records:
        return ("On %s I did nothing alone that I recorded — either "
                "I did nothing, or nothing was written down. I did "
                "not see anything that happened while I was off."
                % day)
    lines = ["What I did on %s:" % day]
    unseen = []
    for rec in records:
        tier = rec.get("tier", "measured")
        label = "measured" if tier == "measured" else "interpreted — my reading, not a measured fact"
        lines.append("- [%s] %s" % (label, rec.get("action", "")))
        for ev in rec.get("evidence", []):
            lines.append("    evidence: %s" % ev)
        if not rec.get("evidence"):
            lines.append("    evidence: none recorded")
        for spot in rec.get("blind_spots", []):
            unseen.append(spot)
    if unseen:
        lines.append("Things I did not see:")
        for spot in unseen:
            lines.append("- %s" % spot)
    else:
        lines.append("Things I did not see: none declared — "
                     "every record above says what it rests on.")
    return "\n".join(lines)


def what_did_you_do_yesterday(day=None, path=None, journal_path=None):
    """\"What did you do yesterday?\" — the full record for the
    day before `day` (default today), evidence and blind spots
    included. The short form is never the only form: the design's
    gate requires one thing not seen to be in the answer, and
    activity_summary always carries the blind spots."""
    from datetime import timedelta as _td

    base = date.fromisoformat(str(day)[:10]) if day else date.today()
    yesterday = (base - _td(days=1)).isoformat()
    return activity_summary(yesterday, path, journal_path)


def prune_activity(today=None, path=None, summary_path=None,
                   keep_days=ACTIVITY_RETENTION_DAYS):
    """Journal retention for the activity record (decision 14):
    a month raw, then summaries only. Records older than
    `keep_days` are replaced by one summary line per day in the
    summaries file — routine lines counted, failure lines kept
    word for word — and the raw lines are dropped. Returns
    {"summarised_days": n, "records_dropped": n}. Never raises."""
    from datetime import timedelta as _td

    try:
        day = date.fromisoformat(str(today)[:10]) if today else date.today()
    except ValueError:
        day = date.today()
    cutoff = (day - _td(days=keep_days)).isoformat()
    p = Path(path) if path else ACTIVITY_FILE
    records = load_activity(path=p)
    old = [r for r in records if str(r.get("date", "")) < cutoff]
    if not old:
        return {"summarised_days": 0, "records_dropped": 0}
    by_day = {}
    for r in old:
        by_day.setdefault(str(r.get("date", "")), []).append(r)
    try:
        sp = Path(summary_path) if summary_path else ACTIVITY_SUMMARY_FILE
        sp.parent.mkdir(parents=True, exist_ok=True)
        with open(sp, "a", encoding="utf-8") as f:
            for d in sorted(by_day):
                rows = by_day[d]
                kinds = {}
                for r in rows:
                    kinds[r.get("kind", "task")] = \
                        kinds.get(r.get("kind", "task"), 0) + 1
                failures = [r.get("action", "") for r in rows
                            if r.get("kind") == "failure"]
                f.write(json.dumps({
                    "date": d, "count": len(rows), "by_kind": kinds,
                    "failures": failures}, ensure_ascii=False) + "\n")
    except OSError:
        return {"summarised_days": 0, "records_dropped": 0}
    keep = [r for r in records if str(r.get("date", "")) >= cutoff]
    try:
        with open(p, "w", encoding="utf-8") as f:
            for r in keep:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return {"summarised_days": len(by_day), "records_dropped": len(old)}
