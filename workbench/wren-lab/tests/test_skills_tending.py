"""Tests for skills tending (Stage 5 S3, decision 76).

Bunny, Nov 12 ~02:55: no cap on skills — "Can't it just
have as many skills as needed?" Tending means: log which
skills get used, retire ONLY the zero-use ones, and retire
means move to self/skills_retired/, never delete.

What is proven here:
  * a run through run_skill logs a use (instruction and
    script), in a temp dir — the real usage log is never
    touched;
  * usage counts and last-used come back from the log;
  * prune is a dry run that retires nothing;
  * retire moves only zero-use skills, keeps used ones, and
    says plainly what it retired and where they went;
  * there is no cap: 25 skills all load and all list;
  * logging never breaks a run.

All file use is in temp dirs. Every example is invented.
"""

import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import skills_format as sfmod  # noqa: E402
from tools import skills_tending as tendmod  # noqa: E402


def _skill_md(name, kind="instruction", calls="calculator"):
    return ("---\nname: %s\ndescription: A test skill.\n"
            "version: 1\nkind: %s\ncalls: %s\n---\nDo the thing.\n"
            % (name, kind, calls))


def _make_skill(skills_dir, slug, kind="instruction"):
    folder = Path(skills_dir) / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(
        _skill_md(slug, kind=kind), encoding="utf-8")
    if kind == "script":
        (folder / "script.py").write_text(
            "print('ran %s')\n" % slug, encoding="utf-8")
    return folder


def _load(skills_dir, slug):
    loaded = sfmod.load_skill(slug, skills_dir=skills_dir)
    assert loaded.get("ok"), loaded
    return loaded["skill"]


def test_run_logs_a_use_for_instruction_skill(tmp_path):
    skills_dir = tmp_path / "skills"
    _make_skill(skills_dir, "add-sums")
    out = sfmod.run_skill(
        _load(skills_dir, "add-sums"),
        args=["2 + 2"],
        capabilities={"calculator": lambda text: "4"},
        skills_dir=skills_dir)
    assert out.get("ok") is True
    counts = tendmod.usage_counts(skills_dir=skills_dir)
    assert counts["counts"] == {"add-sums": 1}
    assert counts["last_used"]["add-sums"]


def test_run_logs_a_use_for_script_skill(tmp_path):
    skills_dir = tmp_path / "skills"
    _make_skill(skills_dir, "say-hi", kind="script")
    out = sfmod.run_skill(_load(skills_dir, "say-hi"),
                          skills_dir=skills_dir)
    assert out.get("ok") is True
    assert "say-hi" in out.get("result", "")
    counts = tendmod.usage_counts(skills_dir=skills_dir)
    assert counts["counts"] == {"say-hi": 1}


def test_failed_run_still_counts_as_used(tmp_path):
    skills_dir = tmp_path / "skills"
    _make_skill(skills_dir, "add-sums")
    out = sfmod.run_skill(
        _load(skills_dir, "add-sums"),
        args=["2 + 2"],
        capabilities={"calculator": lambda text: 1 / 0},
        skills_dir=skills_dir)
    assert out.get("ok") is False
    counts = tendmod.usage_counts(skills_dir=skills_dir)
    assert counts["counts"] == {"add-sums": 1}


def test_blocked_skill_logs_nothing(tmp_path):
    skills_dir = tmp_path / "skills"
    _make_skill(skills_dir, "phone-home", kind="mcp")
    loaded = sfmod.load_skill("phone-home", skills_dir=skills_dir)
    # MCP skills are blocked at load; a blocked skill never
    # runs, so there is nothing to log.
    assert loaded.get("ok") is False or \
        loaded["skill"].get("blocked")
    counts = tendmod.usage_counts(skills_dir=skills_dir)
    assert counts["counts"] == {}


def test_unused_skills_lists_only_zero_use(tmp_path):
    skills_dir = tmp_path / "skills"
    _make_skill(skills_dir, "used-one")
    _make_skill(skills_dir, "never-used")
    sfmod.run_skill(
        _load(skills_dir, "used-one"), args=["2 + 2"],
        capabilities={"calculator": lambda text: "4"},
        skills_dir=skills_dir)
    assert tendmod.unused_slugs(skills_dir=skills_dir) == \
        ["never-used"]


def test_prune_is_a_dry_run_that_retires_nothing(tmp_path):
    skills_dir = tmp_path / "skills"
    _make_skill(skills_dir, "never-used")
    result = tendmod.retire_unused(skills_dir=skills_dir,
                                   dry_run=True)
    assert result["dry_run"] is True
    assert result["would_retire"] == ["never-used"]
    assert result["retired"] == []
    assert (skills_dir / "never-used").is_dir()
    assert "nothing was retired" in result["message"].lower() \
        or "dry run" in result["message"].lower()


def test_retire_moves_only_zero_use_and_says_so(tmp_path):
    skills_dir = tmp_path / "skills"
    _make_skill(skills_dir, "used-one")
    _make_skill(skills_dir, "never-used")
    sfmod.run_skill(
        _load(skills_dir, "used-one"), args=["2 + 2"],
        capabilities={"calculator": lambda text: "4"},
        skills_dir=skills_dir)
    result = tendmod.retire_unused(skills_dir=skills_dir,
                                   dry_run=False)
    assert result["retired"] == ["never-used"]
    assert result["kept"] == ["used-one"]
    assert not (skills_dir / "never-used").exists()
    assert (tmp_path / "skills_retired" / "never-used" /
            "SKILL.md").exists()
    assert (skills_dir / "used-one").is_dir()
    assert "never-used" in result["message"]
    assert "skills_retired" in result["message"]
    # Retiring again retires nothing — the folder is gone
    # from skills/ and the retired copy is left alone.
    again = tendmod.retire_unused(skills_dir=skills_dir,
                                  dry_run=False)
    assert again["retired"] == []
    assert again["kept"] == ["used-one"]


def test_no_cap_on_skills(tmp_path):
    # Bunny, Nov 12 ~02:55: as many skills as needed. 25
    # skills — past the plan's old ~20 — all load and list.
    skills_dir = tmp_path / "skills"
    for i in range(25):
        _make_skill(skills_dir, "skill-%02d" % i)
    result = sfmod.list_skills(skills_dir=skills_dir)
    assert len(result["loaded"]) == 25
    assert not result["refused"]


def test_log_use_never_raises(tmp_path):
    # The log's parent is a file, not a folder — logging
    # fails quietly and the run is unaffected.
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    broken = blocker / "skills"
    assert tendmod.log_use("add-sums", skills_dir=broken) is False
    assert tendmod.usage_counts(skills_dir=broken) == \
        {"counts": {}, "last_used": {}}
    assert tendmod.retire_unused(skills_dir=broken)["message"]


def test_tending_summary_in_plain_words(tmp_path):
    skills_dir = tmp_path / "skills"
    _make_skill(skills_dir, "used-one")
    _make_skill(skills_dir, "never-used")
    sfmod.run_skill(
        _load(skills_dir, "used-one"), args=["2 + 2"],
        capabilities={"calculator": lambda text: "4"},
        skills_dir=skills_dir)
    summary = tendmod.tending_summary(skills_dir=skills_dir)
    assert "2 installed" in summary
    assert "used-one: used 1 time(s)" in summary
    assert "never-used: never used" in summary
