"""Cross-run lessons memory: what worked, what failed, user corrections.

Stdlib only. Machine-readable store in self/lessons.json; the same
lessons are rendered as a human-readable Obsidian note at
<current vault>/Wren-Knowledge/lessons.md so the owner can read and
edit them in Obsidian. The autonomy planner consumes a compact grouped
summary instead of re-learning failures from raw journal text.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
STATE_PATH = BASE / "self" / "lessons.json"

_TASK_CLASSES = [
    ("memory-indexer", ("memoryindexer", "memory-indexer", "memory_indexer", "indeksator")),
    ("benchmark", ("benchmark",)),
    ("promotion-gate", ("promotion", "bramk awansu", "bramka")),
    ("browser", ("browser", "przeglądark", "playwright", "lightpanda", "chromium")),
    ("tests", ("pytest", "test_", "testy", "testów")),
    ("ui", ("qt_bridge", "wren-qt", "window", "okien", "gui")),
    ("memory", ("memory", "pamięć", "vault", "obsidian")),
    ("autonomy", ("autonom",)),
    ("hermes", ("hermes",)),
    ("goose", ("goose",)),
]


def vault_dir() -> Path:
    env = os.environ.get("WREN_VAULT_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    obs = Path.home() / "Documents" / "Obsidian Vault"
    if obs.is_dir():
        return obs
    fallback = BASE / "self" / "vault"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def lessons_note_path() -> Path:
    return vault_dir() / "Wren-Knowledge" / "lessons.md"


def classify_task(text: str) -> str:
    low = (text or "").lower()
    for name, needles in _TASK_CLASSES:
        if any(n in low for n in needles):
            return name
    return "general"


def load_store() -> dict:
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("lessons"), list):
            return data
    except Exception:
        pass
    return {"meta": {}, "lessons": []}


def _save_store(store: dict) -> None:
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(store, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(STATE_PATH)
    except Exception:
        pass


def _key(kind: str, task_class: str, text: str) -> str:
    h = hashlib.sha256(f"{kind}|{task_class}|{(text or '').strip().lower()}".encode("utf-8"))
    return h.hexdigest()[:12]


def render_note(store: dict | None = None) -> str:
    store = store if store is not None else load_store()
    entries = store.get("lessons") or []
    lines = ["# Wren — lekcje (lessons memory)",
             "",
             "Generowane automatycznie z `self/lessons.json` przez `tools/lessons_memory.py`.",
             "Nie usuwaj ręcznie nagłówka; dopiski dopisuj na dole sekcji użytkownika.",
             ""]
    grouped: dict = {}
    for e in entries:
        grouped.setdefault(e.get("kind") or "?", []).append(e)
    for kind in ("user_correction", "task_success", "task_failure"):
        items = grouped.get(kind) or []
        lines.append(f"## {kind} ({len(items)})")
        if not items:
            lines.append("- (brak)")
        for e in items[-30:]:
            ev = f" — dowód: {e['evidence'][:160]}" if e.get("evidence") else ""
            lines.append(f"- [{e.get('task_class')}] {e.get('text', '')[:240]}{ev}")
        lines.append("")
    lines.append("## Notatki użytkownika")
    lines.append("")
    return "\n".join(lines)


def _write_note(store: dict) -> None:
    try:
        path = lessons_note_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render_note(store), encoding="utf-8")
    except Exception:
        pass


def record_lesson(kind: str, text: str, task_class: str | None = None,
                  evidence: str = "", source: str = "chat") -> dict:
    text = (text or "").strip()
    if not text:
        return {}
    task_class = task_class or ("user" if kind == "user_correction" else classify_task(text))
    store = load_store()
    key = _key(kind, task_class, text)
    for existing in store["lessons"]:
        if existing.get("id") == key:
            return existing
    entry = {"id": key, "ts": time.time(), "kind": kind, "task_class": task_class,
             "text": text[:500], "evidence": (evidence or "")[:500], "source": source}
    store["lessons"].append(entry)
    _save_store(store)
    _write_note(store)
    return entry


def record_from_outcome(action: str, ok: bool, audit: str = "", summary: str = "",
                        source: str = "autonomy") -> dict:
    kind = "task_success" if ok else "task_failure"
    text = (action or summary or "").strip()
    if not text or text in ("planner_error", "plan"):
        return {}
    return record_lesson(kind, text, evidence=f"{audit} {summary}".strip()[:500], source=source)


def record_user_correction(text: str, source: str = "chat") -> dict:
    return record_lesson("user_correction", text, task_class="user", source=source)


def counts() -> dict:
    out: dict = {}
    for e in load_store().get("lessons") or []:
        out[e.get("kind") or "?"] = out.get(e.get("kind") or "?", 0) + 1
    return out


def summarize_for_planner(max_chars: int = 1800, kinds=None) -> str:
    """Grouped compact summary: one line per (kind, class), newest text."""
    entries = load_store().get("lessons") or []
    if kinds:
        entries = [e for e in entries if e.get("kind") in kinds]
    groups: dict = {}
    for e in entries:
        gkey = (e.get("kind") or "?", e.get("task_class") or "general")
        g = groups.setdefault(gkey, {"count": 0, "latest": e})
        g["count"] += 1
        if float(e.get("ts") or 0) >= float(g["latest"].get("ts") or 0):
            g["latest"] = e
    ordered = sorted(groups.items(), key=lambda kv: (-kv[1]["count"], -float(kv[1]["latest"].get("ts") or 0)))
    lines = []
    total = 0
    for (kind, tclass), g in ordered:
        line = f"- [{kind}/{tclass} x{g['count']}] {(g['latest'].get('text') or '')[:180]}"
        if total + len(line) > max_chars:
            break
        lines.append(line)
        total += len(line) + 1
    return "\n".join(lines)


def backfill_from_episodes(episodes_path: Path | None = None) -> int:
    """One-time import of autonomy_episodes.jsonl outcomes. Idempotent."""
    store = load_store()
    if (store.get("meta") or {}).get("backfilled_episodes"):
        return 0
    path = episodes_path or (BASE / "self" / "autonomy_episodes.jsonl")
    added = 0
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return 0
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            ep = json.loads(line)
        except Exception:
            continue
        before = len(load_store().get("lessons") or [])
        record_from_outcome(ep.get("action", ""), bool(ep.get("ok", False)),
                            ep.get("audit", ""), ep.get("summary", ""), source="backfill")
        added += max(0, len(load_store().get("lessons") or []) - before)
    store = load_store()
    store.setdefault("meta", {})["backfilled_episodes"] = True
    _save_store(store)
    _write_note(store)
    return added
