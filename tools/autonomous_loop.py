"""Lightweight autonomous loop (mini-AGI sandbox) for Wren Linux Edition.

Runs only when the ``autonomous_loop`` switch is ON in ``self/switches.json``
and stops immediately when the switch is turned OFF or ``self/STOP_AUTONOMY``
exists. Uses ``self/active_plan.md`` as persistent working memory across turns
and logs every step + reflection to ``Wren-Knowledge/Autonomy-Journal.md``.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SWITCHES_PATH = BASE / "self" / "switches.json"
PLAN_PATH = BASE / "self" / "active_plan.md"
STOP_FILE = BASE / "self" / "STOP_AUTONOMY"
WORKBENCH_DIR = BASE / "workbench"

BLOCKED_PATTERNS = (
    r"\brm\s+-rf\s+/(?:\s|$)",
    r"\bmkfs\b",
    r"\bdd\s+if=",
    r"\bshutdown\b",
    r"\breboot\b",
    r"\bpoweroff\b",
    r"\bsudo\b",
    r"\bpacman\b",
    r"sudoers",
    r"/etc/",
    r"/boot/",
    r"\.ssh/",
    r"api_keys\.json",
    r"secrets\.yaml",
    r"email_config\.json",
    r"\bgit\s+push\b.*(?:--force|\s-f\b)",
    r"\bgit\s+reset\s+--hard\b",
)


def is_safe_task(text: str) -> tuple[bool, str]:
    low = (text or "").lower()
    for pat in BLOCKED_PATTERNS:
        if re.search(pat, low):
            return False, f"Blocked by safety filter ({pat})"
    return True, "ok"


def read_plan() -> str:
    try:
        if PLAN_PATH.exists():
            return PLAN_PATH.read_text(encoding="utf-8").strip()[:2000]
    except Exception:
        pass
    return ""


def write_plan(content: str) -> None:
    PLAN_PATH.parent.mkdir(parents=True, exist_ok=True)
    PLAN_PATH.write_text((content or "").strip() + "\n", encoding="utf-8")


def read_recent_journal(vault_dir: Path, max_entries: int = 3) -> tuple[str, str]:
    """Return (summary_text, last_action) from the most recent Autonomy-Journal entries."""
    jpath = vault_dir / "Wren-Knowledge" / "Autonomy-Journal.md"
    try:
        if not jpath.exists():
            return "", ""
        raw = jpath.read_text(encoding="utf-8", errors="ignore")
        chunks = re.split(r"\n(?=## Step )", raw)
        entries = [c.strip() for c in chunks if c.strip().startswith("## Step ")]
        if not entries:
            return "", ""
        recent = entries[-max_entries:]
        last_action = ""
        lines = []
        for ent in recent:
            m_hdr = re.search(r"^##\s*(.+)$", ent, re.M)
            m_act = re.search(r"\*\*Action:\*\*\s*(.+)$", ent, re.M)
            m_res = re.search(r"\*\*Result:\*\*\s*\n(.+)", ent, re.S)
            hdr = m_hdr.group(1).strip() if m_hdr else "Step"
            act = m_act.group(1).strip() if m_act else ""
            res_snip = re.sub(r"\s+", " ", m_res.group(1).strip())[:220] if m_res else ""
            if act:
                last_action = act
            lines.append(f"- {hdr} | Action: {act} | Result: {res_snip}")
        return "\n".join(lines), last_action
    except Exception:
        return "", ""


def append_journal(vault_dir: Path, step_num: int, goal: str, result: str) -> Path:
    jdir = vault_dir / "Wren-Knowledge"
    jdir.mkdir(parents=True, exist_ok=True)
    jpath = jdir / "Autonomy-Journal.md"
    entry = (
        f"\n## Step {step_num} — {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"**Action:** {goal}\n\n"
        f"**Result:**\n{result[:1200]}\n"
    )
    with jpath.open("a", encoding="utf-8") as f:
        if jpath.stat().st_size == 0:
            f.write("# Wren Autonomy Journal\n")
        f.write(entry)
    return jpath


def _norm_action(act: str) -> str:
    return re.sub(r"\s+", " ", (act or "").strip().lower())


def is_stub_shortcut(action: str) -> bool:
    """Detect lazy shell one-liners or placeholder stub writes in DO: actions."""
    low = (action or "").strip().lower()
    if not low.startswith("do:"):
        return False
    body = low[3:].strip()
    if re.search(r"\bpython3?\s+-c\b", body) and any(k in body for k in ("open(", "write(", "stub", "pass")):
        return True
    if re.search(r"\b(echo|cat)\b.*>\s*\S+\.(py|md)", body) and len(body) < 220:
        return True
    if "stub" in body and ("create" in body or "add" in body or "write" in body):
        return True
    return False


def _call_planner_llm(prompt: str) -> str:
    try:
        from tools import qt_bridge as _qb
        reply = (_qb._call_llm_raw(prompt) or "").strip()
        if reply:
            return reply
    except Exception:
        pass
    from gui import chat as gui_chat
    from tools import runner as _runner
    orig_sys = _runner.SYSTEM_PROMPT
    try:
        res = gui_chat.chat_turn(prompt)
        return (res.get("reply") or "").strip()
    finally:
        _runner.SYSTEM_PROMPT = orig_sys


def run_one_cycle(step_num: int, vault_dir: Path, run_do_fn, run_learn_fn, run_worker_fn=None) -> dict:
    WORKBENCH_DIR.mkdir(parents=True, exist_ok=True)
    wb_files = sorted(p.name for p in WORKBENCH_DIR.iterdir() if not p.name.startswith("."))[:25]
    plan = read_plan() or "(no active plan yet — create a concrete 3-4 step engineering goal in workbench/)"
    recent_journal, last_action = read_recent_journal(vault_dir, max_entries=3)

    worker_opt = ""
    try:
        sw = json.loads(SWITCHES_PATH.read_text(encoding="utf-8")) if SWITCHES_PATH.exists() else {}
    except Exception:
        sw = {}
    if run_worker_fn is not None and sw.get("subagent_worker", False):
        worker_opt = " OR WORKER: <focused code/drafting subtask for local GPU micro-swarm>"

    journal_block = (
        f"Recent completed steps (DO NOT repeat the last action):\n{recent_journal}\n\n"
        if recent_journal else ""
    )
    prompt = (
        f"You are running step {step_num} of your safe autonomous engineering loop on Linux.\n"
        f"Current active plan (self/active_plan.md):\n{plan}\n\n"
        f"{journal_block}"
        f"Current workbench/ files: {', '.join(wb_files) or '(empty)'}\n\n"
        "Rules:\n"
        "1. Pick the FIRST unchecked `[ ]` item from the plan and execute ONE concrete, verifiable step (write full production code, write real edge-case tests, run pytest/benchmarks, or research).\n"
        "2. In PLAN:, mark the step you are executing NOW as `[x]`. If ALL items are already `[x]`, create a fresh next-milestone 3-4 item checklist building on existing workbench/ work.\n"
        "3. NEVER repeat the exact same action from the previous step. Always advance forward.\n"
        "4. Work strictly inside workbench/ (never use sudo, pacman, /etc/, or modify credentials).\n"
        "5. For DO: actions, ALWAYS write a clear natural-language engineering instruction for Goose (describing exact classes, functions, edge cases, and commands to run, e.g. 'Read LAB_MISSION.md and implement the full EpisodicConsolidator class in workbench/wren-lab/tools/episodic_consolidator.py with dedup, contradiction detection, decay, and atomic JSON I/O'). NEVER output raw shell one-liners like `python3 -c \"open(...).write(...)\"` and NEVER create placeholder stubs (`# stub`, `pass`, `assert True`).\n"
        "Reply in this exact format:\n"
        "PLAN:\n<updated 3-5 line markdown checklist with [x] and [ ]>\n"
        f"ACTION:\n<DO: <clear natural-language engineering task for Goose> OR LEARN: <topic>{worker_opt}>\n"
    )
    reply = _call_planner_llm(prompt)
    m_plan = re.search(r"PLAN:\s*(.+?)(?:\nACTION:|\Z)", reply, re.S)
    m_act = re.search(r"ACTION:\s*(.+)", reply, re.S)
    action = m_act.group(1).strip().splitlines()[0].strip() if m_act else ""

    # Anti-repeat & anti-stub guard: nudge once if LLM repeats last action or emits a lazy shell stub.
    if action and last_action and _norm_action(action) == _norm_action(last_action):
        nudge = (
            prompt
            + f"\nIMPORTANT: You ALREADY executed `{last_action}` in the previous step. "
            "Mark that item `[x]` and choose a DIFFERENT, NEXT concrete step (e.g. write full implementation, write real unit tests, run benchmarks, or start the next milestone)."
        )
        reply2 = _call_planner_llm(nudge)
        if reply2:
            reply = reply2
            m_plan = re.search(r"PLAN:\s*(.+?)(?:\nACTION:|\Z)", reply, re.S)
            m_act = re.search(r"ACTION:\s*(.+)", reply, re.S)
            action = m_act.group(1).strip().splitlines()[0].strip() if m_act else ""
    elif action and is_stub_shortcut(action):
        nudge = (
            prompt
            + f"\nIMPORTANT: Your proposed action `{action}` is a shell one-liner or stub shortcut, which is FORBIDDEN. "
            "Rewrite ACTION as a natural-language engineering instruction for Goose to implement real, complete, non-stub code or comprehensive pytest tests and verify them."
        )
        reply2 = _call_planner_llm(nudge)
        if reply2:
            reply = reply2
            m_plan = re.search(r"PLAN:\s*(.+?)(?:\nACTION:|\Z)", reply, re.S)
            m_act = re.search(r"ACTION:\s*(.+)", reply, re.S)
            action = m_act.group(1).strip().splitlines()[0].strip() if m_act else ""

    if m_plan:
        write_plan(m_plan.group(1).strip())
    if not action:
        append_journal(vault_dir, step_num, "(plan updated only)", reply)
        return {"ok": True, "action": "plan", "summary": reply[:300]}

    ok_safe, reason = is_safe_task(action)
    if not ok_safe:
        append_journal(vault_dir, step_num, action, f"BLOCKED: {reason}")
        return {"ok": False, "action": action, "summary": reason}

    up = action.upper()
    if up.startswith("LEARN:"):
        topic = action.split(":", 1)[1].strip()
        out = run_learn_fn(topic)
    elif up.startswith("WORKER:") and run_worker_fn is not None and sw.get("subagent_worker", False):
        subtask = action.split(":", 1)[1].strip()
        out = run_worker_fn(subtask)
    elif up.startswith("DO:"):
        task = action.split(":", 1)[1].strip()
        out = run_do_fn(task)
    else:
        out = run_do_fn(action)

    summary = (out.get("reply") or "")[:1000]
    append_journal(vault_dir, step_num, action, summary)
    return {"ok": True, "action": action, "summary": summary}


def should_continue(step_num: int, max_steps: int) -> bool:
    if step_num >= max_steps or STOP_FILE.exists():
        return False
    try:
        sw = json.loads(SWITCHES_PATH.read_text(encoding="utf-8")) if SWITCHES_PATH.exists() else {}
        return bool(sw.get("autonomous_loop", False))
    except Exception:
        return False
