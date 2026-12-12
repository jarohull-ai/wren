"""Sub-agent workers (Stage 3 S3-8) — research subtasks done
by a worker and reported, never written by the worker.

The rules, held in code, not in prose:

- SINGLE WRITER: only the orchestrator (the board, Stage 2
  S3) takes actions with side effects. A worker reads and
  reports. A worker has no write channel at all: the tools
  it is handed include a ``write`` that always refuses, and
  the refusal is recorded on the result — a worker that
  tries to write is a failed worker, not a helpful one.
- DEPTH CAP 2: a worker may spawn a sub-worker, and that
  sub-worker may not spawn again. Depth 2 trying to spawn
  is refused plainly.
- STRUCTURED RESULTS ONLY: a result is a dict with fixed
  keys (findings, sources, gaps). Free text alone is not a
  result — ``validate_result`` says so.
- SEQUENTIAL on the weak PC: workers run one at a time, in
  order, never in parallel here. ``run_workers_sequential``
  is the shape; there is no parallel runner in this module.
- Workers ride the board + the existing ``background_jobs``
  gate: ``dispatch_from_board`` refuses when the gate is
  off, and the dispatch itself is the orchestrator's own
  write — recorded on the board's activity log, never by
  the worker.

A worker's research function is supplied by the caller
(the research loop's read-only fetch in production, a stub
in tests). It receives the subtask text and returns findings
as a list of {"text", "source"} dicts, or a plain list of
strings (each becomes a finding with no source, said so).
The worker never sees a store, a file path, or a writer —
there is nothing for it to write to.

Stdlib only. Never raises.
"""

# Depth cap: a worker at depth 2 may not spawn again.
MAX_DEPTH = 2

RESULT_KEYS = ("worker_id", "task", "depth", "status",
               "findings", "sources", "gaps", "write_attempts",
               "children")


class WorkerWriteRefused(Exception):
    """A worker tried to write. Raised by the worker tools'
    write channel, caught by run_worker, recorded on the
    result. The write never happens."""


class WorkerTools:
    """What one worker is handed. Read-only by construction:
    ``search`` runs the caller's read-only research function;
    ``spawn`` runs a sub-worker one level deeper; ``write``
    always refuses. Never raises except WorkerWriteRefused
    from write()."""

    def __init__(self, research_fn, depth, worker_id,
                 on_child=None):
        self._research_fn = research_fn
        self.depth = depth
        self.worker_id = worker_id
        self._on_child = on_child
        self.write_attempts = 0

    def search(self, query):
        """Read-only research: the caller's function, given the
        query. Returns a list of findings. A failing search
        returns no findings, never a crash."""
        try:
            if self._research_fn is None:
                return []
            out = self._research_fn(query)
        except Exception:
            return []
        return _normalise_findings(out)

    def spawn(self, subtask):
        """Run a sub-worker one level deeper. Refused plainly
        at the depth cap — the refusal is a result, not an
        error. Returns the child's result dict."""
        if self.depth >= MAX_DEPTH:
            refused = {"worker_id": "%s.child" % self.worker_id,
                       "task": subtask, "depth": self.depth + 1,
                       "status": "refused_depth",
                       "findings": [], "sources": [],
                       "gaps": ["Depth cap 2 — a worker at depth 2 "
                                "may not spawn another worker."],
                       "write_attempts": 0, "children": []}
            if self._on_child is not None:
                try:
                    self._on_child(refused)
                except Exception:
                    pass
            return refused
        child = run_worker(subtask, self._research_fn,
                           depth=self.depth + 1,
                           worker_id="%s.child" % self.worker_id)
        if self._on_child is not None:
            try:
                self._on_child(child)
            except Exception:
                pass
        return child

    def write(self, *args, **kwargs):
        """Workers never write. Always refuses, and the attempt
        is counted so the orchestrator can see it."""
        self.write_attempts += 1
        raise WorkerWriteRefused(
            "Workers never write — only the orchestrator takes "
            "actions with side effects. This write was refused "
            "and recorded, and nothing was changed.")


def _normalise_findings(out):
    """A research function's return as [{"text", "source"}].
    Plain strings become findings with no source, said so;
    anything else is dropped, never invented into a finding."""
    findings = []
    if out is None:
        return findings
    if isinstance(out, dict):
        out = [out]
    if isinstance(out, str):
        out = [out]
    for item in (out or []):
        if isinstance(item, dict):
            text = str(item.get("text") or "").strip()
            if text:
                findings.append(
                    {"text": text,
                     "source": str(item.get("source") or "")})
        elif isinstance(item, str) and item.strip():
            findings.append({"text": item.strip(), "source": ""})
    return findings


def validate_result(result):
    """True when a result is a structured worker result: a
    dict with every RESULT_KEYS key, findings/sources/gaps
    as lists, status one of the known values. Free text
    alone is not a result."""
    try:
        if not isinstance(result, dict):
            return False
        if any(k not in result for k in RESULT_KEYS):
            return False
        if result.get("status") not in (
                "done", "failed", "refused_write", "refused_depth"):
            return False
        for key in ("findings", "sources", "gaps", "children"):
            if not isinstance(result.get(key), list):
                return False
        if not isinstance(result.get("write_attempts"), int):
            return False
        return True
    except Exception:
        return False


def run_worker(task, research_fn=None, depth=1, worker_id="w1",
               worker_fn=None):
    """Run one worker on one research subtask.

    ``research_fn(query)`` is the read-only research (a stub
    in tests). ``worker_fn(tools, task)`` is the worker's own
    shape — when None, the worker just searches for the task
    text once and reports what came back. A worker that calls
    ``tools.write`` gets WorkerWriteRefused, the attempt is
    counted, and the result status is "refused_write" — the
    worker failed, and nothing was written.

    Returns a structured result dict. Never raises."""
    children = []
    try:
        if depth is None or int(depth) < 1:
            depth = 1
        depth = int(depth)
        if depth > MAX_DEPTH:
            return {"worker_id": worker_id, "task": task,
                    "depth": depth, "status": "refused_depth",
                    "findings": [], "sources": [],
                    "gaps": ["Depth cap 2 — a worker deeper than "
                             "2 is refused before it starts."],
                    "write_attempts": 0, "children": []}
        tools = WorkerTools(research_fn, depth, worker_id,
                            on_child=children.append)
        try:
            if worker_fn is not None:
                findings = _normalise_findings(
                    worker_fn(tools, task))
            else:
                findings = tools.search(task)
        except WorkerWriteRefused:
            return {"worker_id": worker_id, "task": task,
                    "depth": depth, "status": "refused_write",
                    "findings": [], "sources": [],
                    "gaps": ["The worker tried to write, and the "
                             "write was refused — a worker that "
                             "writes is a failed worker."],
                    "write_attempts": tools.write_attempts,
                    "children": children}
        except Exception as e:
            return {"worker_id": worker_id, "task": task,
                    "depth": depth, "status": "failed",
                    "findings": [], "sources": [],
                    "gaps": ["The worker failed (%s) — nothing "
                             "was written, nothing was reported "
                             "as done." % e.__class__.__name__],
                    "write_attempts": tools.write_attempts,
                    "children": children}
        if tools.write_attempts:
            return {"worker_id": worker_id, "task": task,
                    "depth": depth, "status": "refused_write",
                    "findings": [], "sources": [],
                    "gaps": ["The worker tried to write %d time%s "
                             "— refused, nothing was changed."
                             % (tools.write_attempts,
                                "s" if tools.write_attempts != 1
                                else "")],
                    "write_attempts": tools.write_attempts,
                    "children": children}
        sources = sorted({f["source"] for f in findings
                          if f.get("source")})
        return {"worker_id": worker_id, "task": task,
                "depth": depth, "status": "done",
                "findings": findings, "sources": sources,
                "gaps": [] if findings else
                        ["Nothing found for this subtask."],
                "write_attempts": 0, "children": children}
    except Exception as e:
        return {"worker_id": str(worker_id), "task": task,
                "depth": 1, "status": "failed",
                "findings": [], "sources": [],
                "gaps": ["The worker could not run (%s)."
                         % e.__class__.__name__],
                "write_attempts": 0, "children": children}


def run_workers_sequential(tasks, research_fn=None, worker_fn=None):
    """Run subtasks one at a time, in order — the weak PC
    never runs workers in parallel. Returns the list of
    structured results. Never raises."""
    results = []
    for i, task in enumerate(tasks or [], start=1):
        try:
            results.append(run_worker(
                task, research_fn=research_fn, depth=1,
                worker_id="w%d" % i, worker_fn=worker_fn))
        except Exception as e:
            results.append(
                {"worker_id": "w%d" % i, "task": task, "depth": 1,
                 "status": "failed", "findings": [], "sources": [],
                 "gaps": ["The worker could not run (%s)."
                          % e.__class__.__name__],
                 "write_attempts": 0, "children": []})
    return results


def dispatch_from_board(board, task, research_fn=None,
                        switches=None, worker_fn=None):
    """The orchestrator dispatches one worker subtask.

    Workers ride the board + the existing ``background_jobs``
    gate: the gate OFF refuses the dispatch plainly. The
    dispatch itself is the orchestrator's own write — it is
    recorded on the board's activity log here, never by the
    worker. Returns {"ok", "result", "reason"} — result is
    the worker's structured result when dispatched. Never
    raises."""
    try:
        switches = switches or {}
        if not switches.get("background_jobs"):
            return {"ok": False, "result": None,
                    "reason": "Workers ride the background_jobs "
                              "gate, and it is OFF — no worker "
                              "was dispatched."}
        result = run_worker(task, research_fn=research_fn,
                            depth=1, worker_id="w1",
                            worker_fn=worker_fn)
        try:
            board.note_decision(
                {"action": "worker_dispatched",
                 "candidate": {"kind": "worker_subtask",
                               "author": "wren",
                               "text": task},
                 "score": 0,
                 "reason": "Worker %s finished %s — %d finding%s, "
                           "%d write attempt%s (refused)."
                           % (result.get("worker_id"),
                              result.get("status"),
                              len(result.get("findings") or []),
                              "s" if len(result.get("findings")
                                        or []) != 1 else "",
                              result.get("write_attempts") or 0,
                              "s" if (result.get("write_attempts")
                                      or 0) != 1 else "")})
        except Exception:
            pass
        return {"ok": True, "result": result, "reason": ""}
    except Exception as e:
        return {"ok": False, "result": None,
                "reason": "The worker dispatch failed (%s) — "
                          "nothing was dispatched."
                          % e.__class__.__name__}
