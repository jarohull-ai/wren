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


_PLAN_ONLY_FORBIDDEN = (
    r"\b(?:delete|remove|cleanup|clean\s+up|reset|usuń|usunąć|usuwać|sprzątnij|czyszczenie)\b",
    r"\bgit\s+(?:commit|push)\b",
    r"\b(?:commitować|commitowanie|wypchnąć|wypchniecie)\b",
)
_PLAN_PATH_RE = re.compile(
    r"(?:workbench/)?[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\.(?:py|md|json|txt|toml|yaml|yml)"
)
_PLAN_MUTATION_VERB_RE = re.compile(
    r"\b(?:implement|add|update|prepare|modify|write|patch|edit|"
    r"wdrożyć|dodać|zaktualizować|przygotować|edytować|zapisać|zmodyfikować)\b",
    re.IGNORECASE,
)


def validate_plan_only_action(action: str) -> tuple[bool, str]:
    """Validate a proposed action before recording it in PLAN_ONLY mode."""
    body = (action or "").strip()
    if body.lower().startswith("do:"):
        body = body[3:].strip()
    low = body.lower()
    for pattern in _PLAN_ONLY_FORBIDDEN:
        if re.search(pattern, low):
            return False, "forbidden operation"

    # The verification tail may mention a test file; scope is measured on the
    # primary clause before the requested verification command.
    primary = re.split(
        r"\b(?:następnie|a następnie|then|and then|oraz uruchomić|and run)\b",
        body,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    targets = list(dict.fromkeys(_PLAN_PATH_RE.findall(primary)))
    if len(targets) > 1 and _PLAN_MUTATION_VERB_RE.search(primary):
        return False, "multiple target files"
    if len(_PLAN_MUTATION_VERB_RE.findall(primary)) > 1:
        return False, "multiple primary goals"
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
    for p in changed_files or []:
        if not p.is_file() or p.suffix != ".py":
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
    return True, "Deterministic PASS (no errors detected)"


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


def _requires_human_review(advisory: dict) -> bool:
    """Return whether the opt-in REVIEW mode must hold the proposed action."""
    status = advisory.get("status")
    return status == "ERROR" or (
        status == "UNKNOWN" and advisory.get("coverage") == "covered"
    )


def _format_reasoner_journal(advisory: dict, atom: str) -> str:
    """Format advisory evidence for the durable autonomy journal."""
    status = advisory.get("status", "ERROR")
    msg_id = advisory.get("msg_id", "unknown")
    if status == "OK":
        message = advisory.get("message", "")
        prefix = "[reasoner] rekomendacja informacyjna:"
        proof = message[len(prefix):].strip() if message.startswith(prefix) else message
        return (
            f"[reasoner] MSG_ID={msg_id} STATUS=OK ATOM={atom}\n"
            f"PROOF: {proof}"
        )
    if status == "UNKNOWN":
        coverage = advisory.get("coverage", "unscoped")
        return f"[reasoner] MSG_ID={msg_id} STATUS=UNKNOWN COVERAGE={coverage} ATOM={atom}"
    detail = advisory.get("message", "[reasoner] brak rekomendacji")
    return f"[reasoner] MSG_ID={msg_id} STATUS=ERROR ATOM={atom} DETAIL={detail}"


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


def run_one_cycle(
    step_num: int,
    vault_dir: Path,
    run_do_fn,
    run_learn_fn,
    run_worker_fn=None,
    log_fn: Callable[[str], None] | None = None,
    advisory_fn=None,
    review_required: bool = False,
    plan_only: bool = False,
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
        f"REAL disk ground truth (verified right now):\n{ground_truth_before}\n\n"
        "Rules:\n"
        "1. Pick the FIRST unchecked `[ ]` item from the plan and execute ONE concrete, verifiable step (write full production code, write real edge-case tests, run targeted pytest/benchmarks, or research).\n"
        "2. In PLAN:, mark the step you are executing NOW as `[x]`. Note: an independent Deterministic Gate + local Auditor will verify real files on disk and revert `[x]` to `[ ]` if a file is missing, stubbed, or tests fail. If ALL items are genuinely `[x]` on disk, create a fresh next-milestone 3-5 item checklist.\n"
        "3. NEVER repeat the exact same PASSed action from the previous step. If the previous step was REJECTed by the Auditor, fix the exact reason stated.\n"
        "4. Work strictly inside workbench/ (never use sudo, pacman, /etc/, or modify credentials).\n"
        "5. Each cycle has exactly ONE primary goal and ONE target file or module. Do not combine implementation, cleanup, testing, documentation, and version-control work in one ACTION.\n"
        "6. For DO: actions, ALWAYS write a clear natural-language engineering instruction for Goose (describing the exact single target and one verification command). NEVER delete files, remove temporary files, reset/clean a repository, commit, or push autonomously; propose a read-only audit instead. NEVER start DO: with raw shell commands like `cd `, `python3 -c`, `echo `, `cat `, NEVER create placeholder stubs (`# stub`, `pass`, `assert True`), and NEVER run pytest on the entire upstream tests/ directory (run only one targeted test file).\n"
        "7. LEARN: is ONLY for researching external technical/scientific topics online — NEVER use LEARN: to review local workbench/ files or git branches (use DO: for local engineering).\n"
        "Reply in this exact format:\n"
        "PLAN:\n<updated 3-5 line markdown checklist with [x] and [ ]>\n"
        "REASON:\n<exactly one valid S-expression atom for advisory reasoning>\n"
        "REASON is mandatory: never use NONE or prose. Use exactly one atom from this closed vocabulary: "
        "(file-exists \"path\"), (file-readable \"path\"), (dir-exists \"path\"), "
        "or (plan-ready \"true\").\n"
        f"ACTION:\n<DO: <clear natural-language engineering task for Goose> OR LEARN: <external topic>{worker_opt}>\n"
    )
    reply = _call_planner_llm(prompt)
    m_plan = re.search(r"PLAN:\s*(.+?)(?:\nREASON:|\nACTION:|\Z)", reply, re.S)
    m_act = re.search(r"ACTION:\s*(.+)", reply, re.S)
    proposed_plan = m_plan.group(1).strip() if m_plan else prev_plan
    reason_atom = _extract_reason_atom(reply)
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
            m_plan = re.search(r"PLAN:\s*(.+?)(?:\nREASON:|\nACTION:|\Z)", reply, re.S)
            m_act = re.search(r"ACTION:\s*(.+)", reply, re.S)
            proposed_plan = m_plan.group(1).strip() if m_plan else prev_plan
            reason_atom = _extract_reason_atom(reply)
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

    if plan_only:
        gate_ok, gate_reason = validate_plan_only_action(action)
        if not gate_ok:
            msg = f"PLAN_ONLY_REJECT: {gate_reason}"
            _log(f"✗ {msg}")
            append_journal(vault_dir, step_num, action, msg, audit=msg)
            return {
                "ok": False,
                "action": action,
                "summary": msg,
                "audit": msg,
                "plan_only": True,
            }

    advisory_journal = ""
    if advisory_fn is not None and reason_atom:
        advisory = advisory_fn(reason_atom)
        _log(advisory.get("message", "[reasoner] brak rekomendacji"))
        advisory_journal = _format_reasoner_journal(advisory, reason_atom)
        if review_required and _requires_human_review(advisory):
            pending = (
                f"{advisory_journal}\n"
                "PENDING_REVIEW: akcja wstrzymana; wymaga decyzji człowieka.\n"
            )
            append_journal(
                vault_dir,
                step_num,
                action,
                pending,
                audit="PENDING_REVIEW",
            )
            _log("⏸ REVIEW_REQUIRED: akcja wstrzymana do decyzji człowieka")
            return {
                "ok": True,
                "action": action,
                "summary": pending,
                "audit": "PENDING_REVIEW",
                "pending_review": True,
            }

    if plan_only:
        summary = f"PLAN_ONLY\n{advisory_journal}\n{reply[:2000]}" if advisory_journal else f"PLAN_ONLY\n{reply[:2000]}"
        append_journal(vault_dir, step_num, action, summary, audit="PLAN_ONLY")
        _log("💭 PLAN_ONLY: propozycja zapisana; Goose nie został uruchomiony")
        return {
            "ok": True,
            "action": action,
            "summary": summary,
            "audit": "PLAN_ONLY",
            "plan_only": True,
        }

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
    if advisory_journal:
        summary = f"{advisory_journal}\n{summary}"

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


def _extract_reason_atom(reply: str) -> str:
    match = re.search(r"REASON:\s*(.+?)(?:\nACTION:|\Z)", reply, re.S)
    if not match:
        return ""
    value = match.group(1).strip().splitlines()[0].strip()
    return "" if value.upper() == "NONE" else value


def should_continue(step_num: int, max_steps: int) -> bool:
    if step_num >= max_steps or STOP_FILE.exists():
        return False
    try:
        sw = json.loads(SWITCHES_PATH.read_text(encoding="utf-8")) if SWITCHES_PATH.exists() else {}
        return bool(sw.get("autonomous_loop", False))
    except Exception:
        return False
