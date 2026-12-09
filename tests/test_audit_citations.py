from tools.autonomous_loop import _check_audit_citations

SRC = "\n".join(
    [
        "import os",
        "",
        "def alpha_worker():",
        "    return os.getpid()",
    ]
    + ["x = 1"] * 15
    + ["BETA_FLAG = 1", "def gamma_step():", "    pass"]
)


def _write_report(tmp_path, body: str):
    (tmp_path / "tools").mkdir(exist_ok=True)
    (tmp_path / "tools" / "mod.py").write_text(SRC, encoding="utf-8")
    report = tmp_path / "REPORT.md"
    report.write_text("## mod.py\n" + body, encoding="utf-8")
    return report


def test_valid_symbol_and_line_pass(tmp_path):
    report = _write_report(tmp_path, "- `alpha_worker` (line 3) is the entry point\n- `BETA_FLAG` at line 19\n")
    ok, detail = _check_audit_citations(report)
    assert ok, detail


def test_symbol_missing_from_file_rejected(tmp_path):
    report = _write_report(tmp_path, "- `ghost_helper` handles retries\n")
    ok, detail = _check_audit_citations(report)
    assert not ok
    assert "ghost_helper" in detail


def test_symbol_far_from_cited_line_rejected(tmp_path):
    report = _write_report(tmp_path, "- `alpha_worker` (line 19) loops forever\n")
    ok, detail = _check_audit_citations(report)
    assert not ok
    assert "alpha_worker" in detail


def test_subheading_keeps_file_context(tmp_path):
    report = _write_report(tmp_path, "### Critical\n- `ghost_helper` (line 3) is broken\n")
    ok, detail = _check_audit_citations(report)
    assert not ok
    assert "ghost_helper" in detail


def test_line_beyond_end_of_file_rejected(tmp_path):
    report = _write_report(tmp_path, "- `gamma_step` (line 500) is slow\n")
    ok, detail = _check_audit_citations(report)
    assert not ok
    assert "500" in detail


def test_missing_source_file_rejected(tmp_path):
    report = tmp_path / "REPORT.md"
    report.write_text("## nowhere.py\n- `alpha_worker` (line 3)\n", encoding="utf-8")
    ok, detail = _check_audit_citations(report)
    assert not ok
    assert "nowhere.py" in detail


def test_plain_words_and_no_heading_are_ignored(tmp_path):
    report = tmp_path / "NOTES.md"
    report.write_text("Strengths: `strengths` and `ghost_helper` without a py heading.\n", encoding="utf-8")
    ok, detail = _check_audit_citations(report)
    assert ok, detail


def test_target_file_line_sets_context(tmp_path):
    report = tmp_path / "PLAN.md"
    report.write_text(
        "### 3. Guardrails\n"
        "- **Target File/Function:** `tools/mod.py` -> `alpha_worker()`\n"
        "- **Risk:** `ghost_helper` (line 3) may hang\n",
        encoding="utf-8",
    )
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "mod.py").write_text(SRC, encoding="utf-8")
    ok, detail = _check_audit_citations(report)
    assert not ok
    assert "ghost_helper" in detail
