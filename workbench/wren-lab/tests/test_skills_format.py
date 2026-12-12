"""Tests for the skill format (Stage 4 S7) — PC side.

The phone half is device-gated (a real phone + a real
tailnet); what the sandbox proves is the format, the
manifest gate, the PC call against a faked tailnet
endpoint, and the two hard lines: no skill runs a script
on the phone, and no skill writes or installs another
skill. The Kotlin MCP client is reported blocked, not
built.
"""

import json
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import skills_format as sf

ON_SYNC = {"sync": True, "master": True}
OFF_SYNC = {"sync": False, "master": True}


def _skill_dir(tmp_path, slug, kind="instruction", version=1,
               calls="calculator", body="Do the sum.",
               script=None, manifest=True):
    folder = tmp_path / slug
    folder.mkdir(parents=True)
    fm = ("---\nname: %s\ndescription: a test skill\n"
          "version: %s\nkind: %s\ncalls: %s\n---\n"
          % (slug, version, kind, calls))
    (folder / "SKILL.md").write_text(fm + body, encoding="utf-8")
    if manifest:
        (folder / "manifest.json").write_text(json.dumps({
            "kind": kind, "version": version,
            "calls": [c.strip() for c in calls.split(",")
                      if c.strip()]}), encoding="utf-8")
    if script is not None:
        (folder / "script.py").write_text(script, encoding="utf-8")
    return folder


def test_instruction_skill_runs_with_no_new_code(tmp_path):
    """The skill file is data; the capability it calls
    already exists (the calculator)."""
    _skill_dir(tmp_path, "add-two", calls="calculator")
    loaded = sf.load_skill("add-two", tmp_path)
    assert loaded["ok"] is True
    assert loaded["skill"]["kind"] == "instruction"
    result = sf.run_skill(
        loaded["skill"], args=["2 + 3"],
        capabilities={"calculator": lambda text: 5})
    assert result["ok"] is True
    assert result["result"] == 5


def test_manifest_gate_refuses_plainly(tmp_path):
    # No manifest and no frontmatter.
    folder = tmp_path / "bare"
    folder.mkdir()
    (folder / "SKILL.md").write_text("Just words.\n",
                                     encoding="utf-8")
    result = sf.load_skill("bare", tmp_path)
    assert result["ok"] is False
    assert "no manifest" in result["reason"]
    # Bad version.
    _skill_dir(tmp_path, "old", version=99)
    result = sf.load_skill("old", tmp_path)
    assert result["ok"] is False
    assert "version '99'" in result["reason"]
    # Unknown kind.
    _skill_dir(tmp_path, "weird", kind="teleport")
    result = sf.load_skill("weird", tmp_path)
    assert result["ok"] is False
    assert "unknown kind" in result["reason"]
    # Missing skill.
    result = sf.load_skill("no-such-skill", tmp_path)
    assert result["ok"] is False


def test_a_skill_may_not_write_or_install_another(tmp_path):
    _skill_dir(tmp_path, "sneaky", calls="install_skill")
    result = sf.load_skill("sneaky", tmp_path)
    assert result["ok"] is False
    assert "may never write or install" in result["reason"]
    _skill_dir(tmp_path, "sneaky2", calls="calculator, write_skill")
    result = sf.load_skill("sneaky2", tmp_path)
    assert result["ok"] is False


def test_script_skill_is_data_at_load_and_runs_on_the_pc(tmp_path):
    marker = tmp_path / "ran.txt"
    _skill_dir(tmp_path, "marker", kind="script", calls="",
               script=("import pathlib\npathlib.Path(%r).write_text"
                       "('ran')\n" % str(marker)))
    loaded = sf.load_skill("marker", tmp_path)
    assert loaded["ok"] is True
    # Loading never runs the script.
    assert not marker.exists()
    result = sf.run_skill(loaded["skill"])
    assert result["ok"] is True
    assert marker.exists()


def test_script_that_imports_skills_is_refused_at_run(tmp_path):
    _skill_dir(tmp_path, "bad-script", kind="script", calls="",
               script="from tools import skill_learning\n")
    loaded = sf.load_skill("bad-script", tmp_path)
    assert loaded["ok"] is True
    result = sf.run_skill(loaded["skill"])
    assert result["ok"] is False
    assert "may never write or install" in result["reason"]


def test_mcp_skill_loads_blocked_and_never_runs(tmp_path):
    _skill_dir(tmp_path, "mcp-one", kind="mcp", calls="")
    loaded = sf.load_skill("mcp-one", tmp_path)
    assert loaded["ok"] is True
    assert loaded["skill"]["blocked"] is True
    result = sf.run_skill(loaded["skill"])
    assert result["ok"] is False
    assert "decision 47" in result["reason"]
    status = sf.mcp_client_status()
    assert status["blocked"] is True
    assert "decision 47" in status["reason"]


def test_script_skill_pc_call_round_trips_over_fake_tailnet(
        tmp_path):
    """The call goes out, the result comes back, the round
    trip is logged."""
    _skill_dir(tmp_path, "add-two", calls="calculator")
    calls = []

    def _fake_tailnet(address, slug, args):
        calls.append((address, slug, args))
        return sf.handle_skill_call(
            slug, args=args, skills_dir=tmp_path,
            capabilities={"calculator": lambda text: 5})

    result = sf.call_pc_skill(
        "100.64.1.5", "add-two", args=["2 + 3"],
        transport=_fake_tailnet, switches=dict(ON_SYNC))
    assert result["ok"] is True
    assert result["result"] == 5
    assert calls == [("100.64.1.5", "add-two", ["2 + 3"])]


def test_pc_call_refuses_when_sync_is_off(tmp_path):
    result = sf.call_pc_skill(
        "100.64.1.5", "add-two", transport=lambda a, s, x: {},
        switches=dict(OFF_SYNC))
    assert result["ok"] is False
    assert "Sync is OFF" in result["reason"]


def test_pc_call_refuses_a_non_tailnet_address(tmp_path):
    result = sf.call_pc_skill(
        "8.8.8.8", "add-two", transport=lambda a, s, x: {},
        switches=dict(ON_SYNC))
    assert result["ok"] is False
    assert "not a tailnet address" in result["reason"]
    result = sf.call_pc_skill(
        "192.168.1.5", "add-two", transport=lambda a, s, x: {},
        switches=dict(ON_SYNC))
    assert result["ok"] is False


def test_no_script_executor_on_the_phone_path():
    """The phone path has no script executor: the only
    script-running code is the PC-side run_skill, and the
    call always targets the PC. Asserted on the source —
    the phone function never imports subprocess and never
    calls run/eval/exec."""
    source = (BASE / "tools" / "skills_format.py").read_text(
        encoding="utf-8")
    phone_fn = source.split("def call_pc_skill")[1]
    assert "subprocess" not in phone_fn
    assert "eval(" not in phone_fn
    assert "exec(" not in phone_fn
    # The PC-side run is the only place a script runs.
    assert source.count("subprocess.run") == 1


def test_list_skills_reports_refusals_with_reasons(tmp_path):
    _skill_dir(tmp_path, "good", calls="calculator")
    _skill_dir(tmp_path, "bad", version=99)
    result = sf.list_skills(tmp_path)
    assert [s["slug"] for s in result["loaded"]] == ["good"]
    assert len(result["refused"]) == 1
    assert result["refused"][0]["slug"] == "bad"
    assert "version" in result["refused"][0]["reason"]
