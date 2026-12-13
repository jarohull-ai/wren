"""Workflow effectiveness memory: which ways of working actually work.

Reads autonomy_episodes.jsonl (already recorded outcomes) and derives
per-(executor, task-class) statistics: counts, success rate and average
executor duration. The planner consumes the compact summary instead of
re-discovering by trial and error which workflow fits which task class.
Stdlib only; no new storage — episodes are the source of truth.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
EPISODES_PATH = BASE / "self" / "autonomy_episodes.jsonl"

_DURATION_RE = re.compile(r"finished in ([0-9]+(?:\.[0-9]+)?)s")


def _executor_of(summary: str) -> str:
    s = summary or ""
    if s.startswith("[Goose"):
        return "goose"
    if s.startswith("[Hermes"):
        return "hermes"
    if "Worker finished" in s or s.startswith("[Worker"):
        return "worker"
    return "other"


def _duration_of(summary: str):
    m = _DURATION_RE.search(summary or "")
    return float(m.group(1)) if m else None


def workflow_stats(episodes_path: Path | None = None) -> dict:
    """{(executor, task_class): {ok, fail, avg_duration_s, n}} from episodes."""
    from tools.lessons_memory import classify_task

    path = episodes_path or EPISODES_PATH
    stats: dict = {}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return stats
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            ep = json.loads(line)
        except Exception:
            continue
        audit = str(ep.get("audit") or "")
        if audit.startswith("SKIP"):
            continue
        key = (_executor_of(str(ep.get("summary") or "")),
               classify_task(str(ep.get("action") or "")))
        bucket = stats.setdefault(key, {"ok": 0, "fail": 0, "durations": []})
        if ep.get("ok"):
            bucket["ok"] += 1
        else:
            bucket["fail"] += 1
        dur = _duration_of(str(ep.get("summary") or ""))
        if dur is not None:
            bucket["durations"].append(dur)
    for bucket in stats.values():
        ds = bucket.pop("durations")
        bucket["n"] = bucket["ok"] + bucket["fail"]
        bucket["avg_duration_s"] = round(sum(ds) / len(ds), 1) if ds else None
    return stats


def summarize_workflows(max_chars: int = 700, episodes_path: Path | None = None) -> str:
    """One line per (executor, class), most-tried first, with a verdict tag."""
    stats = workflow_stats(episodes_path)
    if not stats:
        return ""
    ordered = sorted(stats.items(), key=lambda kv: -kv[1]["n"])
    lines = []
    total = 0
    for (executor, tclass), s in ordered:
        n = s["n"]
        rate = (s["ok"] / n) if n else 0.0
        if n >= 3 and rate >= 0.6:
            tag = "sprawdzony"
        elif n >= 3 and rate <= 0.3:
            tag = "słaby — unikaj bez zmiany metody"
        else:
            tag = "mieszany"
        avg = f"{s['avg_duration_s']:.0f}s śr." if s.get("avg_duration_s") is not None else "brak czasu"
        line = f"- {executor}/{tclass}: {s['ok']} ok / {s['fail']} fail ({avg}) [{tag}]"
        if total + len(line) > max_chars:
            break
        lines.append(line)
        total += len(line) + 1
    return "\n".join(lines)
