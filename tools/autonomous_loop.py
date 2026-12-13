"""Lightweight autonomous loop (mini-AGI sandbox) for Wren Linux Edition.

Runs only when the ``autonomous_loop`` switch is ON in ``self/switches.json``
and stops immediately when the switch is turned OFF or ``self/STOP_AUTONOMY``
exists. Uses ``self/active_plan.md`` as persistent working memory across turns,
verifies every step with a zero-token deterministic gate + optional local
Ollama Watchdog (``gemma3:4b``), and logs every step + audit verdict to
``Wren-Knowledge/Autonomy-Journal.md``.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Callable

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

_RAW_SHELL_PREFIXES = (
    "cd ",
    "python ",
    "python3 ",
    "echo ",
    "cat ",
    "touch ",
    "mkdir ",
    "ls ",
    "git ",
    "bash ",
    "sh ",
    "./",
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
            return PLAN_PATH.read_text(encoding="utf-8").strip()[:2500]
    except Exception:
        pass
    return ""


def write_plan(content: str) -> None:
    PLAN_PATH.parent.mkdir(parents=True, exist_ok=True)
    PLAN_PATH.write_text((content or "").strip() + "\n", encoding="utf-8")


def _norm_action(act: str) -> str:
    return re.sub(r"\s+", " ", (act or "").strip().lower())


HEALTH_PATH = BASE / "self" / "autonomy_health.json"
_ACTION_STOPWORDS = {
    "with", "from", "that", "this", "into", "workbench", "tests", "test",
    "file", "files", "create", "implement", "write", "run", "using", "for",
}

def _action_tokens(action: str) -> set:
    return {w for w in re.findall(r"[a-z0-9_./-]{4,}", (action or "").lower())
            if w not in _ACTION_STOPWORDS}

def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)

def _load_health() -> dict:
    try:
        data = json.loads(HEALTH_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}

def _save_health(health: dict) -> None:
    try:
        HEALTH_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = HEALTH_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(health, indent=2) + "\n", encoding="utf-8")
        tmp.replace(HEALTH_PATH)
    except Exception:
        pass

def autonomy_health() -> dict:
    """Persisted circuit-breaker state (survives bridge restarts)."""
    return _load_health()

def autonomy_pause_remaining() -> tuple:
    until = float(_load_health().get("paused_until") or 0)
    remaining = until - time.time()
    return (remaining > 0, int(remaining) if remaining > 0 else 0)

def _action_paths(text: str) -> set:
    return set(re.findall(r"(?:workbench|tools|tests|gui|ui_qt)/[\w./-]+", text or ""))


def _similar_failures(health: dict, action: str) -> int:
    toks = _action_tokens(action)
    paths = _action_paths(action)
    best = 0
    for entry in health.get("failed", []) or []:
        sim = _jaccard(set(entry.get("tokens", []) or []), toks)
        # Same target paths with looser wording are the same task in
        # practice (planner paraphrases evade the plain 0.65 threshold).
        if sim >= 0.65 or (paths & _action_paths(entry.get("action", "")) and sim >= 0.4):
            best = max(best, int(entry.get("failures") or 0))
    return best

def _skip_reason(action: str) -> str:
    paused, remaining = autonomy_pause_remaining()
    if paused:
        return f"autonomy paused by circuit breaker ({remaining}s left)"
    similar = _similar_failures(_load_health(), action)
    if similar >= 2:
        return f"duplicate of a task that already failed {similar}x"
    return ""

QUOTA_RETRY_MAX = 3  # deferrals per task before it counts as a real failure


def _looks_rate_limited(text: str) -> bool:
    t = str(text or "")
    low = t.lower()
    return (t.startswith("Limit zapytań")
            or "rate limit exceeded" in low
            or "quota exceeded" in low
            or "429" in t)


def _is_quota_outcome(res: dict) -> bool:
    if not isinstance(res, dict):
        return False
    if res.get("rate_limited"):
        return True
    if str(res.get("audit") or "").startswith("RATE_LIMITED"):
        return True
    return _looks_rate_limited(str(res.get("summary") or ""))


def _pending_retry() -> dict:
    health = _load_health()
    try:
        after = float(health.get("pending_retry_after") or 0)
    except Exception:
        after = 0.0
    return {"action": str(health.get("pending_retry_action") or ""), "after": after}


def retry_wait_remaining() -> float:
    """Seconds until a deferred (rate-limited) task may be retried."""
    p = _pending_retry()
    if not p["action"]:
        return 0.0
    return max(0.0, p["after"] - time.time())


def _due_pending_action(current_action: str = "") -> str:
    """The deferred action to force, when its cooldown has elapsed and
    the planner did not already pick it again this cycle."""
    p = _pending_retry()
    if p["action"] and p["after"] <= time.time():
        if _norm_action(p["action"]) != _norm_action(current_action or ""):
            return p["action"]
    return ""


def defer_task_for_retry(action: str, delay: float | None = None) -> bool:
    """Park a rate-limited task for retry after cooldown. Returns True
    while retries remain; on exhaustion the pending retry is cleared
    and the caller records one real failure."""
    action = (action or "").strip()
    if not action:
        return False
    health = _load_health()
    streak = int(health.get("quota_streak") or 0) + 1
    now = time.time()
    if streak >= QUOTA_RETRY_MAX:
        health.pop("pending_retry_action", None)
        health.pop("pending_retry_after", None)
        health["quota_streak"] = 0
        health["updated_at"] = now
        _save_health(health)
        return False
    if delay is None:
        try:
            from tools import cloud_api as _cloud_api
            delay = max(float(_cloud_api.cooldown_remaining() or 0), 60.0)
        except Exception:
            delay = 120.0
    delay = min(max(float(delay), 30.0), 900.0)
    health.update(pending_retry_action=action[:300],
                  pending_retry_after=now + delay,
                  quota_streak=streak, updated_at=now)
    _save_health(health)
    return True


def _clear_pending_retry() -> None:
    health = _load_health()
    if any(k in health for k in ("pending_retry_action", "pending_retry_after", "quota_streak")):
        health.pop("pending_retry_action", None)
        health.pop("pending_retry_after", None)
        health["quota_streak"] = 0
        _save_health(health)


def record_cycle_outcome(action: str, ok: bool, audit: str = "") -> None:
    """Circuit breaker: pause after repeated failures (incl. similar tasks)."""
    if str(audit or "").startswith("SKIP"):
        return
    health = _load_health()
    now = time.time()
    if float(health.get("paused_until") or 0) <= now:
        health["paused_until"] = 0
    health["updated_at"] = now
    if ok:
        health.update(consecutive_failures=0, pause_level=0, paused_until=0)
        _save_health(health)
        return
    consecutive = int(health.get("consecutive_failures") or 0) + 1
    health["consecutive_failures"] = consecutive
    entries = health.get("failed", []) or []
    toks = _action_tokens(action)
    found = None
    for entry in entries:
        if _jaccard(set(entry.get("tokens", []) or []), toks) >= 0.65:
            found = entry
            break
    if found is not None:
        found["failures"] = int(found.get("failures") or 0) + 1
        found["last_ts"] = now
    else:
        entries.append({"action": (action or "")[:200],
                        "tokens": sorted(toks)[:40],
                        "failures": 1, "last_ts": now})
    health["failed"] = entries[-20:]
    threshold = int(os.environ.get("WREN_AUTO_MAX_CONSECUTIVE_FAILURES", "3"))
    if consecutive >= threshold or _similar_failures(health, action) >= 3:
        level = int(health.get("pause_level") or 0)
        backoff = min(180 * (2 ** level), 7200)
        health["pause_level"] = level + 1
        health["paused_until"] = now + backoff
        health["consecutive_failures"] = 0
    _save_health(health)


def is_stub_shortcut(action: str) -> bool:
    """Detect raw shell commands or placeholder stub writes in DO: actions."""
    low = (action or "").strip().lower()
    if not low.startswith("do:"):
        return False
    body = low[3:].strip()
    if not body:
        return True
    if any(body.startswith(pfx) for pfx in _RAW_SHELL_PREFIXES):
        return True
    if re.search(r"\bpython3?\s+-c\b", body):
        return True
    cleaned_neg = re.sub(r"\b(?:no|without|non|never|avoid)\b[^.,;]{0,25}\bstubs?\b", "", body)
    if re.search(r"\b(create|add|write|make)\b[^.,;]{0,30}\bstubs?\b", cleaned_neg):
        return True
    return False


def plan_is_all_checked(plan_text: str) -> bool:
    """Return True when the plan contains checked items and zero unchecked `[ ]` items."""
    checked = re.findall(r"^\s*-\s*\[[xX]\]", plan_text or "", re.M)
    unchecked = re.findall(r"^\s*-\s*\[\s\]", plan_text or "", re.M)
    return bool(checked) and not unchecked


def is_invalid_learn_action(action: str) -> bool:
    """Reject LEARN: actions that try to inspect local workbench/ files or git branches."""
    low = (action or "").strip().lower()
    if not low.startswith("learn:"):
        return False
    body = low[6:].strip()
    return bool(
        re.search(r"workbench/|\b(?:experiments|lab_mission|next_milestone)\.md\b|\bgit\s+branch\b|\bbranch\s+is\b|\b\w+\.py\b", body)
    )


def _line_count(path: Path) -> int:
    try:
        return sum(1 for _ in path.open("r", encoding="utf-8", errors="ignore"))
    except Exception:
        return 0


def _workbench_repo_root(path: Path) -> Path | None:
    """Return the enclosing workbench sub-repo, if the path belongs to one."""
    try:
        current = path.resolve()
        current.relative_to(WORKBENCH_DIR.resolve())
    except (OSError, ValueError):
        return None
    try:
        current = path.resolve()
    except OSError:
        current = path
    workbench_root = WORKBENCH_DIR.resolve()
    for parent in (current, *current.parents):
        if parent == workbench_root:
            break
        if (parent / ".git").exists():
            return parent
    return None


def collect_workbench_ground_truth() -> tuple[str, list[Path]]:
    """Collect factual disk state of workbench/ (including sub-repo git status & line counts)."""
    WORKBENCH_DIR.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    changed_files: list[Path] = []

    top_files = sorted(
        p for p in WORKBENCH_DIR.iterdir()
        if not p.name.startswith(".") and p.name != "__pycache__"
    )[:25]
    top_desc = [
        f"{p.name}/" if p.is_dir() else f"{p.name} ({_line_count(p)} lines)"
        for p in top_files
    ]
    lines.append("workbench/ entries: " + (", ".join(top_desc) if top_desc else "(empty)"))

    for sub in top_files:
        if not sub.is_dir() or not (sub / ".git").exists():
            continue
        rel_sub = sub.relative_to(BASE)
        try:
            st = subprocess.check_output(
                ["git", "-C", str(sub), "status", "--short"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=4,
            ).strip()
        except Exception:
            st = ""
        try:
            gl = subprocess.check_output(
                ["git", "-C", str(sub), "log", "-n", "3", "--oneline"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=4,
            ).strip()
        except Exception:
            gl = ""

        st_lines = []
        for ln in st.splitlines():
            fname = ln[3:].strip().strip('"')
            if not fname or fname in (".venv", "__pycache__") or fname.startswith(".pytest_cache"):
                continue
            fpath = sub / fname
            if fpath.is_file():
                changed_files.append(fpath)
                st_lines.append(f"{ln[:2].strip() or '??'} {fname} ({_line_count(fpath)} lines)")
            else:
                st_lines.append(ln.strip())

        lines.append(f"Sub-repo {rel_sub}/ git status: " + ("; ".join(st_lines[:15]) if st_lines else "(clean)"))
        if gl:
            lines.append(f"Sub-repo {rel_sub}/ recent commits:\n" + "\n".join("  " + x for x in gl.splitlines()))

    return "\n".join(lines), changed_files


def _newly_checked_items(prev_plan: str, new_plan: str) -> list[str]:
    prev_unchecked = {
        re.sub(r"^\s*[-*]\s*\[\s*\]\s*", "", ln).strip()
        for ln in (prev_plan or "").splitlines()
        if re.match(r"^\s*[-*]\s*\[\s*\]\s*", ln)
    }
    newly = []
    for ln in (new_plan or "").splitlines():
        if re.match(r"^\s*[-*]\s*\[[xX]\]\s*", ln):
            body = re.sub(r"^\s*[-*]\s*\[[xX]\]\s*", "", ln).strip()
            if body in prev_unchecked or not prev_plan:
                newly.append(body)
    return newly


def _mark_verified_step(prev_plan: str) -> str:
    """Mark only the first unchecked step after deterministic verification passes.

    The planner's proposed checklist is never trusted for state transitions.  The
    controller owns this single deterministic transition, so a model cannot mark
    an arbitrary item or replace the backlog.
    """
    lines = (prev_plan or "").splitlines()
    for i, line in enumerate(lines):
        if re.match(r"^\s*-\s*\[\s\]", line):
            lines[i] = re.sub(r"^(\s*-\s*)\[\s\]", r"\1[x]", line, count=1)
            break
    return "\n".join(lines)


def _extract_workbench_paths(text: str) -> list[Path]:
    found: list[Path] = []
    seen: set[str] = set()
    for m in re.finditer(r"(workbench/[a-zA-Z0-9_./-]+\.(?:py|md|json|txt))", text or ""):
        rel = m.group(1).rstrip(".,;:`'\")")
        if rel in seen:
            continue
        seen.add(rel)
        found.append(BASE / rel)
    return found


def _check_python_substance(path: Path) -> tuple[bool, str]:
    """Verify a Python file compiles cleanly and is not a trivial pass/stub placeholder."""
    try:
        src = path.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        return False, f"Cannot read {path.relative_to(BASE)}: {exc}"
    try:
        tree = ast.parse(src, filename=str(path))
    except SyntaxError as exc:
        return False, f"SyntaxError in {path.relative_to(BASE)} line {exc.lineno}: {exc.msg}"

    code_lines = [
        ln for ln in src.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    if len(code_lines) < 10:
        return False, f"{path.relative_to(BASE)} has only {len(code_lines)} non-comment line(s) — looks like a stub"

    is_test = path.name.startswith("test_") and path.suffix == ".py"
    if not is_test:
        mock_classes = [
            node.name for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef) and node.name.lower().startswith("mock")
        ]
        if mock_classes:
            return False, f"{path.relative_to(BASE)} defines mock production class(es): {', '.join(mock_classes)}"
    elif any(isinstance(node, ast.Assert) and isinstance(node.test, ast.Constant) and node.test.value is True
             for node in ast.walk(tree)):
        return False, f"{path.relative_to(BASE)} contains assert True instead of a real assertion"

    # Reject files where every function body is solely pass / ... / docstring / literal `assert True`
    funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    if funcs:
        non_trivial = 0
        for fn in funcs:
            stmts = [
                s for s in fn.body
                if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str))
            ]
            if not stmts:
                continue
            all_pass_or_true = all(
                isinstance(s, ast.Pass)
                or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and s.value.value is Ellipsis)
                or (isinstance(s, ast.Assert) and isinstance(s.test, ast.Constant) and s.test.value is True)
                for s in stmts
            )
            if not all_pass_or_true:
                non_trivial += 1
        if non_trivial == 0:
            return False, f"{path.relative_to(BASE)} contains only trivial pass/assert True stub function(s)"

    # For tests/test_<mod>.py, reject mock-only theater when a real <mod>.py exists in the same repo
    if is_test:
        mod_stem = path.stem[5:]
        repo_root = path.parent.parent if path.parent.name == "tests" else path.parent
        real_mod = (repo_root / "tools" / f"{mod_stem}.py").is_file() or (repo_root / f"{mod_stem}.py").is_file()
        if real_mod:
            imported_names: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        imported_names.update(alias.name.split("."))
                elif isinstance(node, ast.ImportFrom):
                    if node.module:
                        imported_names.update(node.module.split("."))
                    for alias in node.names:
                        imported_names.add(alias.name)
            if mod_stem not in imported_names:
                return (
                    False,
                    f"{path.relative_to(BASE)} does not import `{mod_stem}` (mock-only test theater rejected)",
                )

    return True, f"{path.relative_to(BASE)} ({len(code_lines)} code lines, AST OK)"


def _run_deterministic_pytest(test_path: Path) -> tuple[bool, str]:
    """Execute real pytest directly (0 tokens) so failing or skipped tests can never pass."""
    import sys

    pytest_bin = BASE / ".venv" / "bin" / "pytest"
    cmd = [str(pytest_bin)] if pytest_bin.is_file() else [sys.executable, "-m", "pytest"]
    run_cwd = test_path.parent.parent if test_path.parent.name == "tests" else test_path.parent
    try:
        target = str(test_path.relative_to(run_cwd))
    except Exception:
        target = str(test_path)
    try:
        rel_disp = str(test_path.relative_to(BASE))
    except Exception:
        rel_disp = test_path.name
    try:
        proc = subprocess.run(
            cmd + ["-q", "--tb=line", target],
            cwd=str(run_cwd),
            capture_output=True,
            text=True,
            timeout=25,
        )
    except Exception as exc:
        return False, f"Deterministic pytest error on {rel_disp}: {exc}"
    out_lines = [ln.strip() for ln in (proc.stdout + "\n" + proc.stderr).splitlines() if ln.strip()]
    tail = " | ".join(out_lines[-3:])[:240] if out_lines else f"exit={proc.returncode}"
    if proc.returncode != 0:
        return False, f"Deterministic pytest FAILED on `{rel_disp}`: {tail}"
    return True, f"pytest PASS ({out_lines[-1] if out_lines else 'ok'})"


def verify_step_deterministic(
    prev_plan: str,
    new_plan: str,
    action: str,
    result_text: str,
    changed_files: list[Path] | None = None,
) -> tuple[bool, str]:
    """Zero-token ground-truth gate verifying real disk state, imports, and real pytest execution."""
    res_low = (result_text or "").lower()
    if "rate limit exceeded" in res_low or "quota exceeded" in res_low:
        return False, "API rate limit / quota exceeded during step execution"
    if "error: file or directory not found" in res_low:
        return False, "Test/command reported file or directory not found"
    if "hello! i am goose" in res_low and (
        "how can i help" in res_low
        or "i am ready to assist" in res_low
        or "what you would like me to do" in res_low
    ):
        return False, "Goose returned an idle greeting instead of executing the engineering task"
    if "tool call could not be parsed" in res_low or "reached its output token limit" in res_low:
        return False, "Goose output was truncated before completing tool call"
    if re.search(r"\b\d+\s+failed\b", res_low) and not re.search(r"\b0\s+failed\b", res_low):
        # Allow if a later rerun in the same Goose session passed cleanly with no failures
        last_summary = re.findall(r"=+\s*([0-9]+\s+(?:passed|failed)[^=]*)=+", res_low)
        if not last_summary or "failed" in last_summary[-1]:
            return False, "Test suite reported failures in step output"

    # Never trust checkbox changes proposed by the planner.  Inspect only the
    # first unchecked item from the previous plan plus the concrete action.
    # This keeps artifact discovery deterministic without allowing the model to
    # replace the backlog or select an arbitrary completed item.
    first_unchecked = next(
        (ln for ln in (prev_plan or "").splitlines()
         if re.match(r"^\s*[-*]\s*\[\s\]", ln)),
        "",
    )
    newly = _newly_checked_items(prev_plan, new_plan)
    check_text = f"{first_unchecked}\n{action or ''}"
    paths = _extract_workbench_paths(check_text)

    # Ignore read-only reference files like LAB_MISSION.md or forever_memory.py when checking new artifacts
    verified_notes: list[str] = []
    for p in paths:
        if p.name in ("LAB_MISSION.md", "forever_memory.py", "test_qt_bridge.py"):
            continue
        if not p.is_file():
            return False, f"Claimed file `{p.relative_to(BASE)}` does not exist on disk"
        if p.suffix == ".py":
            ok_py, detail = _check_python_substance(p)
            if not ok_py:
                return False, detail
            verified_notes.append(detail)
            if p.name.startswith("test_"):
                ok_pt, pt_detail = _run_deterministic_pytest(p)
                if not ok_pt:
                    return False, pt_detail
                verified_notes.append(pt_detail)
        elif p.suffix == ".md":
            non_empty = [ln for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
            if len(non_empty) < 5:
                return False, f"Claimed note `{p.relative_to(BASE)}` has only {len(non_empty)} line(s) — too brief/stub"
            verified_notes.append(f"{p.relative_to(BASE)} ({len(non_empty)} lines)")

    # Validate every newly changed Python file, not only paths named by the
    # planner.  This catches syntax errors in collateral files (for example a
    # broken helper created during the same Goose run) before any [x] transition.
    touched_repos = {
        repo for repo in (_workbench_repo_root(p) for p in paths) if repo is not None
    }
    for p in changed_files or []:
        if not p.is_file() or p.suffix != ".py":
            continue
        if touched_repos and _workbench_repo_root(p) not in touched_repos:
            continue
        if p in paths:
            continue
        ok_py, detail = _check_python_substance(p)
        if not ok_py:
            return False, detail
        verified_notes.append(detail)
        if p.name.startswith("test_"):
            ok_pt, pt_detail = _run_deterministic_pytest(p)
            if not ok_pt:
                return False, pt_detail
            verified_notes.append(pt_detail)

    if verified_notes:
        return True, "Deterministic PASS (" + ", ".join(verified_notes[:4]) + ")"
    # An executed action with no changed plan and no verifiable artifact is a
    # no-op.  It must not be recorded as PASS: otherwise a silently failing
    # executor can look like progress and anchor the next planner cycle on a
    # false success.
    if newly:
        return False, "Step marked [x] but no verifiable artifact on disk (no check, no [x])"
    return False, "REJECT — no verifiable artifact or plan change (no-op)"


def _build_watchdog_excerpt(fp: Path, max_lines: int = 80, max_chars: int = 2400) -> str:
    """Format a compact, complete-outline file excerpt that always fits local 4B context."""
    lines = fp.read_text(encoding="utf-8", errors="ignore").splitlines()
    total = len(lines)
    try:
        rel = fp.relative_to(BASE)
    except Exception:
        rel = fp.name
    full_text = "\n".join(lines)
    if total <= max_lines and len(full_text) <= max_chars:
        return f"--- {rel} ({total} lines, complete) ---\n{full_text}"
    outline = [
        f"  L{idx + 1}: {ln.strip()}"
        for idx, ln in enumerate(lines)
        if re.match(r"^(?:#{1,3}\s+|class\s+|def\s+|async\s+def\s+)", ln.strip())
    ][:35]
    head = "\n".join(lines[:25])[:1000]
    tail = "\n".join(lines[-15:])[:650]
    out_block = "\n".join(outline)[:700]
    body = (
        f"--- {rel} ({total} lines total; outline + head/tail) ---\n"
        + (f"[Outline]\n{out_block}\n" if out_block else "")
        + f"[Lines 1-25]\n{head}\n...\n[Last 15 lines]\n{tail}"
    )
    return body[: max_chars + 160]


def run_local_watchdog(
    step_num: int,
    claimed_items: list[str],
    action: str,
    ground_truth: str,
    result_text: str,
    sample_files: list[Path],
    deterministic_summary: str = "",
) -> tuple[bool, str]:
    """Independent local Ollama Auditor/Watchdog (0 cloud tokens).

    Uses the local GPU worker model (e.g. gemma4-wren:latest) to cross-check
    claimed progress against real disk ground truth and code excerpts.
    """
    try:
        from tools import micro_swarm, ollama
        ping = ollama.ping(timeout=2)
        if not ping.get("ok"):
            return True, "Watchdog skipped (local Ollama offline)"
        model = micro_swarm.pick_worker_model()
        excerpts = []
        for fp in sample_files[:2]:
            if fp.is_file() and fp.suffix in (".py", ".md"):
                excerpts.append(_build_watchdog_excerpt(fp, max_lines=80, max_chars=2400))
        ex_block = ("\n\n" + "\n\n".join(excerpts)) if excerpts else ""
        claimed_str = "; ".join(claimed_items)[:400] if claimed_items else "(no new checkbox marked)"
        det_block = f"Deterministic Gate verdict (real disk AST + real pytest): {deterministic_summary}\n" if deterministic_summary else ""
        sys_p = (
            "You are a strict, independent local Code Auditor (Watchdog). "
            "Compare what the main agent CLAIMED to complete against the REAL disk ground truth, Deterministic Gate verdict, file excerpts, and output. "
            "PASS if the claimed deliverable genuinely exists on disk with substantive real content/code and no test failures. "
            "If the Deterministic Gate already verified real `pytest PASS` and AST OK on disk, TRUST that verification and PASS unless an unrelated deliverable is missing. "
            "REJECT ONLY if a claimed deliverable is missing, trivial/stubbed (empty/pass-only), or tests/commands failed. "
            "Never reject just because a long file is summarized with an outline. "
            "Reply ONLY in two lines:\n"
            "VERDICT: PASS  (or VERDICT: REJECT)\n"
            "REASON: <one concise factual sentence>"
        )
        user_p = (
            f"Step {step_num}\n"
            f"Claimed completed item(s): {claimed_str}\n"
            f"Action executed: {(action or '')[:400]}\n"
            f"{det_block}\n"
            f"Real disk ground truth:\n{(ground_truth or '')[:1200]}\n"
            f"{ex_block}\n\n"
            f"Execution output tail:\n{(result_text or '')[-600:]}"
        )
        res = ollama.generate(model=model, user_text=user_p, system_prompt=sys_p, timeout_s=45)
        if not res.get("ok"):
            return True, f"Watchdog skipped ({res.get('error', 'ollama error')})"
        out = (res.get("text") or res.get("reply") or "").strip()
        m_v = re.search(r"VERDICT:\s*(PASS|REJECT)", out, re.I)
        m_r = re.search(r"REASON:\s*(.+)", out, re.I)
        verdict = m_v.group(1).upper() if m_v else "PASS"
        reason = m_r.group(1).strip().splitlines()[0][:200] if m_r else out[:160].replace("\n", " ")
        # Deterministic ground truth (real pytest PASS on disk) overrides vague excerpt-only Watchdog doubts
        if (
            verdict == "REJECT"
            and "pytest PASS" in (deterministic_summary or "")
            and re.search(r"only.*exist|does not show|not evidenced|outline|partial", reason, re.I)
        ):
            return True, f"Watchdog [{model}] PASS (confirmed by Deterministic pytest PASS)"
        return (verdict != "REJECT"), f"Watchdog [{model}] {verdict}: {reason}"
    except Exception as exc:
        return True, f"Watchdog skipped ({exc})"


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
            m_aud = re.search(r"\*\*Audit:\*\*\s*(.+)$", ent, re.M)
            m_res = re.search(r"\*\*Result:\*\*\s*\n(.+)", ent, re.S)
            hdr = m_hdr.group(1).strip() if m_hdr else "Step"
            act = m_act.group(1).strip() if m_act else ""
            aud = m_aud.group(1).strip() if m_aud else ""
            res_snip = re.sub(r"\s+", " ", m_res.group(1).strip())[:180] if m_res else ""
            if act:
                last_action = act
            aud_part = f" | Audit: {aud}" if aud else ""
            lines.append(f"- {hdr} | Action: {act}{aud_part} | Result: {res_snip}")
        return "\n".join(lines), last_action
    except Exception:
        return "", ""


def append_journal(vault_dir: Path, step_num: int, goal: str, result: str, audit: str = "") -> Path:
    jdir = vault_dir / "Wren-Knowledge"
    jdir.mkdir(parents=True, exist_ok=True)
    jpath = jdir / "Autonomy-Journal.md"
    audit_line = f"**Audit:** {audit}\n\n" if audit else ""
    entry = (
        f"\n## Step {step_num} — {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"**Action:** {goal}\n\n"
        f"{audit_line}"
        f"**Result:**\n{result[:1200]}\n"
    )
    with jpath.open("a", encoding="utf-8") as f:
        if jpath.stat().st_size == 0:
            f.write("# Wren Autonomy Journal\n")
        f.write(entry)
    return jpath


def _call_planner_llm(prompt: str) -> str:
    """Call active LLM directly (never gui_chat.chat_turn, which triggers rule doors)."""
    try:
        from tools import qt_bridge as _qb
        reply = (_qb._call_llm_raw(prompt) or "").strip()
        if reply:
            return reply
    except Exception:
        pass
    try:
        from tools import micro_swarm, ollama
        ping = ollama.ping(timeout=2)
        if ping.get("ok"):
            model = micro_swarm.pick_worker_model()
            res = ollama.generate(model=model, user_text=prompt, timeout_s=90)
            if res.get("ok"):
                return (res.get("text") or res.get("reply") or "").strip()
    except Exception:
        pass
    return ""


EPISODES_PATH = BASE / "self" / "autonomy_episodes.jsonl"


def record_episode(step_num: int, action: str, ok: bool, audit: str, summary: str,
                   path: Path | None = None) -> None:
    """Append one attempt to the episode log (JSON lines). Every try is kept,
    including rejected ones, so later analysis has the failures too."""
    target = path or EPISODES_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "ts": round(time.time(), 1),
        "step": step_num,
        "action": (action or "")[:300],
        "ok": bool(ok),
        "audit": (audit or "")[:300],
        "summary": (summary or "")[:300],
    }
    with target.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def run_one_cycle(
    step_num: int,
    vault_dir: Path,
    run_do_fn,
    run_learn_fn,
    run_worker_fn=None,
    log_fn: Callable[[str], None] | None = None,
) -> dict:
    res = _run_one_cycle_inner(step_num, vault_dir, run_do_fn, run_learn_fn,
                               run_worker_fn, log_fn)
    try:
        record_episode(step_num, res.get("action", ""), res.get("ok", False),
                       res.get("audit", ""), res.get("summary", ""))
        from tools import lessons_memory as _lessons
        if _is_quota_outcome(res):
            # Deferred for retry after cooldown: no failure lesson, no
            # breaker/dedup bookkeeping. Only when retries exhaust does
            # the task count as one real failure.
            if not defer_task_for_retry(res.get("action", "")):
                record_cycle_outcome(res.get("action", ""), False, res.get("audit", ""))
                _lessons.record_from_outcome(res.get("action", ""), False,
                                             res.get("audit", ""), res.get("summary", ""),
                                             source="autonomy")
        else:
            record_cycle_outcome(res.get("action", ""), bool(res.get("ok", False)),
                                 res.get("audit", ""))
            _lessons.record_from_outcome(res.get("action", ""), bool(res.get("ok", False)),
                                         res.get("audit", ""), res.get("summary", ""), source="autonomy")
            if res.get("ok"):
                _clear_pending_retry()
    except Exception:
        pass  # logging must never break the loop
    return res


def _run_one_cycle_inner(
    step_num: int,
    vault_dir: Path,
    run_do_fn,
    run_learn_fn,
    run_worker_fn=None,
    log_fn: Callable[[str], None] | None = None,
) -> dict:
    def _log(msg: str) -> None:
        if log_fn:
            log_fn(msg)

    WORKBENCH_DIR.mkdir(parents=True, exist_ok=True)
    prev_plan = read_plan()
    plan = prev_plan or "(no active plan yet — create a concrete 3-4 step engineering goal in workbench/)"
    recent_journal, last_action = read_recent_journal(vault_dir, max_entries=3)
    ground_truth_before, _ = collect_workbench_ground_truth()

    worker_opt = ""
    try:
        sw = json.loads(SWITCHES_PATH.read_text(encoding="utf-8")) if SWITCHES_PATH.exists() else {}
    except Exception:
        sw = {}
    if run_worker_fn is not None and sw.get("subagent_worker", False):
        worker_opt = " OR WORKER: <focused code/drafting subtask for local GPU micro-swarm>"

    journal_block = (
        f"Recent completed steps (check Audit verdicts; fix any REJECT before moving on, and DO NOT repeat a PASSed action):\n{recent_journal}\n\n"
        if recent_journal else ""
    )
    lessons_block = ""
    try:
        from tools import lessons_memory as _lessons
        _ls = _lessons.summarize_for_planner()
        if _ls:
            lessons_block = f"Lessons learned from past outcomes (apply them; do not repeat failed patterns):\n{_ls}\n\n"
    except Exception:
        lessons_block = ""
    workflow_block = ""
    try:
        from tools import workflow_memory as _wf
        _ws = _wf.summarize_workflows()
        if _ws:
            workflow_block = f"Workflow effectiveness from past episodes (prefer proven workflows; avoid weak ones without changing method):\n{_ws}\n\n"
    except Exception:
        workflow_block = ""
    rollover_block = (
        "MILESTONE ROLLOVER REQUIRED: Every item in the current active plan is ALREADY `[x]`! "
        "Do NOT keep the old completed checklist. In PLAN:, write a BRAND NEW 3-5 item engineering checklist "
        "for the next concrete milestone (e.g. implementing Phase A from NEXT_MILESTONE.md or fixing edge cases in workbench/wren-lab), "
        "with item 1 marked `[x]` (executed NOW in ACTION:) and items 2-5 marked `[ ]`.\n\n"
        if plan_is_all_checked(prev_plan) else ""
    )
    prompt = (
        f"You are running step {step_num} of your safe autonomous engineering loop on Linux.\n"
        f"Current active plan (self/active_plan.md):\n{plan}\n\n"
        f"{rollover_block}"
        f"{journal_block}"
        f"{lessons_block}"
        f"{workflow_block}"
        f"REAL disk ground truth (verified right now):\n{ground_truth_before}\n\n"
        "Rules:\n"
        "1. Pick the FIRST unchecked `[ ]` item from the plan and execute ONE concrete, verifiable step (write full production code, write real edge-case tests, run targeted pytest/benchmarks, or research).\n"
        "2. In PLAN:, mark the step you are executing NOW as `[x]`. Note: an independent Deterministic Gate + local Auditor will verify real files on disk and revert `[x]` to `[ ]` if a file is missing, stubbed, or tests fail. If ALL items are genuinely `[x]` on disk, create a fresh next-milestone 3-5 item checklist.\n"
        "3. NEVER repeat the exact same PASSed action from the previous step. If the previous step was REJECTed by the Auditor, fix the exact reason stated.\n"
        "4. Work strictly inside workbench/ (never use sudo, pacman, /etc/, or modify credentials).\n"
        "5. For DO: actions, ALWAYS write a clear natural-language engineering instruction for Goose (describing exact files, classes, methods, edge cases, and targeted pytest/git commands). NEVER start DO: with raw shell commands like `cd `, `python3 -c`, `echo `, `cat `, NEVER create placeholder stubs (`# stub`, `pass`, `assert True`), and NEVER run pytest on the entire upstream tests/ directory (run only your targeted test files).\n"
        "6. LEARN: is ONLY for researching external technical/scientific topics online — NEVER use LEARN: to review local workbench/ files or git branches (use DO: for local engineering).\n"
        "Reply in this exact format:\n"
        "PLAN:\n<updated 3-5 line markdown checklist with [x] and [ ]>\n"
        f"ACTION:\n<DO: <clear natural-language engineering task for Goose> OR LEARN: <external topic>{worker_opt}>\n"
    )
    reply = _call_planner_llm(prompt)
    m_plan = re.search(r"PLAN:\s*(.+?)(?:\nACTION:|\Z)", reply, re.S)
    m_act = re.search(r"ACTION:\s*(.+)", reply, re.S)
    proposed_plan = m_plan.group(1).strip() if m_plan else prev_plan
    action = m_act.group(1).strip().splitlines()[0].strip() if m_act else ""

    # Anti-repeat, anti-stub, anti-local-LEARN & rollover guard: nudge once if needed.
    nudge_reason = ""
    if action and last_action and _norm_action(action) == _norm_action(last_action):
        nudge_reason = (
            f"You ALREADY executed `{last_action}` in the previous step. "
            "Choose a DIFFERENT, NEXT concrete natural-language engineering step."
        )
    elif action and is_stub_shortcut(action):
        nudge_reason = (
            f"Your proposed action `{action}` is a raw shell/stub shortcut, which is FORBIDDEN. "
            "Rewrite ACTION as a natural-language engineering instruction for Goose (starting with a verb like 'Read ...', 'Implement ...', 'Write ...', 'Run ...') to build real, complete, non-stub code or tests and verify them."
        )
    elif action and is_invalid_learn_action(action):
        nudge_reason = (
            f"Your proposed action `{action}` uses LEARN: for local files/branches, which is FORBIDDEN. "
            "Use DO: to build/test/refine real code in workbench/ instead, and roll PLAN: over to a fresh 3-5 item checklist if all previous items are `[x]`."
        )
    elif plan_is_all_checked(prev_plan) and plan_is_all_checked(proposed_plan):
        nudge_reason = (
            "All items in PLAN: are still `[x]`. Replace PLAN: with a FRESH 3-5 item next-milestone checklist "
            "(item 1 `[x]`, items 2-5 `[ ]`) and execute item 1 with a concrete DO: engineering task."
        )
    if nudge_reason:
        reply2 = _call_planner_llm(prompt + "\nIMPORTANT: " + nudge_reason)
        if reply2:
            reply = reply2
            m_plan = re.search(r"PLAN:\s*(.+?)(?:\nACTION:|\Z)", reply, re.S)
            m_act = re.search(r"ACTION:\s*(.+)", reply, re.S)
            proposed_plan = m_plan.group(1).strip() if m_plan else prev_plan
            action = m_act.group(1).strip().splitlines()[0].strip() if m_act else ""

    if not reply:
        msg = "Planner LLM returned empty response (rate limit or backend unavailable)"
        _log(f"✗ {msg}")
        append_journal(vault_dir, step_num, "(planner unavailable)", msg, audit="REJECT (planner unavailable)")
        return {"ok": False, "action": "planner_error", "summary": msg, "audit": "REJECT (planner unavailable)"}

    if not action:
        if proposed_plan:
            write_plan(proposed_plan)
        append_journal(vault_dir, step_num, "(plan updated only)", reply)
        return {"ok": True, "action": "plan", "summary": reply[:300], "audit": "plan-only"}

    ok_safe, reason = is_safe_task(action)
    if not ok_safe:
        append_journal(vault_dir, step_num, action, f"BLOCKED: {reason}", audit=f"REJECT ({reason})")
        return {"ok": False, "action": action, "summary": reason, "audit": f"REJECT ({reason})"}

    # Final hard block if planner still refused to drop a stub shortcut after nudge
    if is_stub_shortcut(action):
        msg = f"Blocked raw shell/stub shortcut: {action}"
        _log(f"✗ Gate REJECT: {msg}")
        append_journal(vault_dir, step_num, action, msg, audit=f"REJECT ({msg})")
        return {"ok": False, "action": action, "summary": msg, "audit": f"REJECT ({msg})"}

    skip_reason = _skip_reason(action)
    if skip_reason:
        _log(f"✗ Autonomy brake: {skip_reason}")
        append_journal(vault_dir, step_num, action, f"SKIPPED: {skip_reason}",
                       audit="SKIP (autonomy brake)")
        return {"ok": False, "action": action, "summary": skip_reason,
                "audit": "SKIP (autonomy brake)"}

    # A task deferred after a rate limit is retried verbatim once its
    # cooldown elapsed — the planner does not get to reinvent it.
    _due = _due_pending_action(action)
    if _due:
        _log(f"↻ Ponawiam zadanie odłożone po limicie zapytań: {_due[:120]}")
        action = _due

    up = action.upper()
    is_do = False
    if up.startswith("LEARN:"):
        topic = action.split(":", 1)[1].strip()
        out = run_learn_fn(topic)
    elif up.startswith("WORKER:") and run_worker_fn is not None and sw.get("subagent_worker", False):
        subtask = action.split(":", 1)[1].strip()
        out = run_worker_fn(subtask)
    elif up.startswith("DO:"):
        is_do = True
        task = action.split(":", 1)[1].strip()
        out = run_do_fn(task)
    else:
        is_do = True
        out = run_do_fn(action)

    summary = (out.get("reply") or "")[:1000]

    # Rate limit is not a task failure: the executor never ran (its
    # audit log shows zero commands). Defer the same task for retry
    # after cooldown instead of REJECTing it as a no-op — wrapper
    # bookkeeping keeps it out of lessons/breaker/dedup.
    if bool(out.get("rate_limited")) or _looks_rate_limited(summary):
        audit_note = ("RATE_LIMITED — wykonawca zatrzymany limitem zapytań; "
                      "zadanie odłożone do ponowienia po cooldownzie")
        _log(f"⏸ {audit_note}")
        append_journal(vault_dir, step_num, action, summary, audit=audit_note)
        return {"ok": False, "action": action, "summary": summary,
                "audit": audit_note, "rate_limited": True}

    # Verification is deterministic and token-free.  Models may propose or
    # execute work, but never decide PASS/REJECT or mutate checklist state.
    _, changed_after = collect_workbench_ground_truth()
    ok_det, det_msg = verify_step_deterministic(
        prev_plan, proposed_plan, action, summary, changed_files=changed_after
    )
    if not ok_det:
        audit_note = f"REJECT — {det_msg}"
        _log(f"✗ {audit_note} (keeping plan unchecked)")
        append_journal(vault_dir, step_num, action, summary, audit=audit_note)
        return {"ok": False, "action": action, "summary": summary, "audit": audit_note}

    _log(f"✓ {det_msg}")
    audit_note = det_msg

    # Only the deterministic controller may mark the first verified step.
    final_plan = _mark_verified_step(prev_plan)
    if final_plan:
        write_plan(final_plan)
    append_journal(vault_dir, step_num, action, summary, audit=audit_note)
    return {"ok": True, "action": action, "summary": summary, "audit": audit_note}


def should_continue(step_num: int, max_steps: int) -> bool:
    if step_num >= max_steps or STOP_FILE.exists():
        return False
    try:
        sw = json.loads(SWITCHES_PATH.read_text(encoding="utf-8")) if SWITCHES_PATH.exists() else {}
        return bool(sw.get("autonomous_loop", False))
    except Exception:
        return False
