"""3-layer Micro-Swarm (Worker -> Automated Gate -> Architect escalation).

Runs heavy/repetitive subtasks on a free local Ollama worker model
(e.g. gemma4:e4b-it-qat), verifies output with a zero-token Python gate
(non-empty check + Python AST/compile check for code blocks), retries up to
2 times locally on failure, and escalates to Wren (Architect) if still failing.
"""

from __future__ import annotations

import os
import re
from typing import Callable

from tools import ollama

PREFERRED_WORKERS = (
    "gemma4:e4b-it-qat",
    "gemma3:4b",
    "llama3.2:3b",
    "gemma3:1b",
)


def pick_worker_model() -> str:
    env_m = (os.environ.get("WREN_WORKER_MODEL") or "").strip()
    if env_m:
        return env_m
    listed = ollama.list_models(timeout=2)
    models = listed.get("models") or [] if listed.get("ok") else []
    for pref in PREFERRED_WORKERS:
        if pref in models:
            return pref
    return models[0] if models else "gemma4:e4b-it-qat"


def verify_output(text: str) -> tuple[bool, str]:
    clean = (text or "").strip()
    if len(clean) < 10:
        return False, "Output too short or empty"
    py_blocks = re.findall(r"```(?:python|py)\s*\n(.*?)```", clean, flags=re.S | re.I)
    for idx, code in enumerate(py_blocks, 1):
        try:
            compile(code, f"<worker_block_{idx}>", "exec")
        except SyntaxError as exc:
            return False, f"Python SyntaxError in block #{idx} line {exc.lineno}: {exc.msg}"
    if py_blocks:
        return True, f"PASS ({len(py_blocks)} Python block(s) compiled cleanly)"
    return True, f"PASS ({len(clean)} chars)"


def run_worker(
    task: str,
    max_attempts: int = 2,
    log_fn: Callable[[str], None] | None = None,
) -> dict:
    def _log(msg: str) -> None:
        if log_fn:
            log_fn(msg)

    model = pick_worker_model()
    sys_prompt = (
        "You are Wren's local Worker subagent. Execute the assigned subtask concisely, "
        "accurately, and directly. If you write Python code, put it in ```python blocks "
        "and ensure valid syntax. No fluff."
    )
    prompt = task.strip()
    last_out = ""
    last_gate = "No output"

    for attempt in range(1, max(1, max_attempts) + 1):
        _log(f"→ Worker [{model}] attempt {attempt}/{max_attempts}...")
        res = ollama.chat(
            model=model,
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": prompt},
            ],
            timeout=90,
        )
        if not res.get("ok"):
            last_gate = f"Ollama error: {res.get('error', 'unknown')}"
            _log(f"✗ {last_gate}")
            continue
        last_out = (res.get("reply") or res.get("content") or "").strip()
        ok_gate, last_gate = verify_output(last_out)
        if ok_gate:
            _log(f"✓ Gate: {last_gate}")
            return {
                "ok": True,
                "model": model,
                "attempts": attempt,
                "gate": last_gate,
                "output": last_out,
                "escalate": False,
            }
        _log(f"✗ Gate FAIL: {last_gate} — retrying locally...")
        prompt = (
            f"Original task:\n{task.strip()}\n\n"
            f"Your previous attempt failed automated verification: {last_gate}\n"
            "Fix the issue and return a clean, valid answer."
        )

    _log("⚠ Worker failed all attempts — escalating to Wren (Architect)")
    return {
        "ok": False,
        "model": model,
        "attempts": max_attempts,
        "gate": last_gate,
        "output": last_out,
        "escalate": True,
    }
