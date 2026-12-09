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
    r"/etc/",
    r"/boot/",
    r"\.ssh/",
    r"api_keys\.json",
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


def run_one_cycle(step_num: int, vault_dir: Path, run_do_fn, run_learn_fn) -> dict:
    from gui import chat as gui_chat
    from tools import runner as _runner

    WORKBENCH_DIR.mkdir(parents=True, exist_ok=True)
    wb_files = sorted(p.name for p in WORKBENCH_DIR.iterdir() if not p.name.startswith("."))[:20]
    plan = read_plan() or "(no active plan yet — create a small 3-step goal in workbench/)"

    prompt = (
        "You are running one step of your safe autonomous improvement loop on Linux.\n"
        f"Current active plan (self/active_plan.md):\n{plan}\n\n"
        f"Current workbench/ files: {', '.join(wb_files) or '(empty)'}\n\n"
        "Pick ONE small, concrete, safe step to execute right now inside workbench/ or learning a topic.\n"
        "Always mark the step you are executing as [x] in PLAN:. Once every item in PLAN: is [x], replace it with a fresh 3-step goal in workbench/ or LEARN:.\n"
        "Reply in this exact format:\n"
        "PLAN:\n<updated 3-5 line markdown checklist with [x] and [ ]>\n"
        "ACTION:\n<either DO: <concrete workbench task> OR LEARN: <topic>>\n"
    )
    reply = ""
    try:
        from tools import qt_bridge as _qb
        reply = (_qb._call_llm_raw(prompt) or "").strip()
    except Exception:
        reply = ""
    if not reply:
        orig_sys = _runner.SYSTEM_PROMPT
        try:
            res = gui_chat.chat_turn(prompt)
            reply = (res.get("reply") or "").strip()
        finally:
            _runner.SYSTEM_PROMPT = orig_sys
    m_plan = re.search(r"PLAN:\s*(.+?)(?:\nACTION:|\Z)", reply, re.S)
    m_act = re.search(r"ACTION:\s*(.+)", reply, re.S)
    if m_plan:
        write_plan(m_plan.group(1).strip())
    action = m_act.group(1).strip().splitlines()[0].strip() if m_act else ""
    if not action:
        append_journal(vault_dir, step_num, "(plan updated only)", reply)
        return {"ok": True, "action": "plan", "summary": reply[:300]}

    ok_safe, reason = is_safe_task(action)
    if not ok_safe:
        append_journal(vault_dir, step_num, action, f"BLOCKED: {reason}")
        return {"ok": False, "action": action, "summary": reason}

    if action.upper().startswith("LEARN:"):
        topic = action.split(":", 1)[1].strip()
        out = run_learn_fn(topic)
    elif action.upper().startswith("DO:"):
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
