from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.reasoner_client import ReasonerClient


SNAPSHOT = """\
(fact :id "f-001" :subject "sensor-1" :relation "temperature" :object "high" :source "event-001")
(rule :id "r-001" :premises ((temperature "high")) :conclusion (fan "on"))
"""


def _write_snapshot(tmp_path: Path) -> Path:
    path = tmp_path / "self" / "reasoner" / "knowledge.snapshot"
    path.parent.mkdir(parents=True)
    path.write_text(SNAPSHOT, encoding="utf-8")
    return path


def _plugin_path() -> Path:
    configured = os.environ.get("WREN_REASONER_PLUGIN")
    if configured:
        return Path(configured)
    return ROOT.parent / "lisp-reasoner" / "target" / "debug" / "reasoner_plugin"


@pytest.fixture()
def reasoner(tmp_path: Path) -> ReasonerClient:
    plugin = _plugin_path()
    if not plugin.is_file():
        pytest.skip("reasoner_plugin is not built")
    return ReasonerClient(plugin=plugin, snapshot=_write_snapshot(tmp_path))


def test_query_and_prove_use_snapshot(reasoner: ReasonerClient):
    assert reasoner.query('(fan "on")')['body'] == "true"
    assert reasoner.query('(fan "off")')['body'] == "false"
    proof = reasoner.prove('(fan "off")')
    assert proof["ok"] is True
    assert ":conclusion unknown" in proof["body"]
    error = reasoner.execute("QUERY", "not-an-atom")
    assert error["status"] == "ERROR"


def test_invalid_command_and_missing_snapshot_are_errors(tmp_path: Path):
    client = ReasonerClient(plugin=_plugin_path(), snapshot=tmp_path / "missing.snapshot")
    missing = client.query('(fan "on")')
    assert missing["status"] == "ERROR"
    assert "snapshot not found" in missing["error"]

    snapshot = _write_snapshot(tmp_path)
    invalid = ReasonerClient(plugin=_plugin_path(), snapshot=snapshot).execute("NOPE", "(fan \"on\")")
    assert invalid == {
        "ok": False,
        "status": "ERROR",
        "body": "",
        "error": "unsupported command",
    }


def test_timeout_returns_error_without_raising(tmp_path: Path):
    plugin = tmp_path / "slow_plugin.py"
    plugin.write_text("#!/usr/bin/env python3\nimport time\ntime.sleep(1)\n", encoding="utf-8")
    plugin.chmod(plugin.stat().st_mode | stat.S_IXUSR)
    client = ReasonerClient(plugin=plugin, snapshot=_write_snapshot(tmp_path), timeout=0.01)

    response = client.query('(fan "on")')
    assert response["status"] == "ERROR"
    assert response["error"] == "reasoner timeout"


def test_msg_id_mismatch_returns_error(tmp_path: Path):
    plugin = tmp_path / "wrong_id_plugin.py"
    plugin.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "sys.stdin.read()\n"
        "print('MSG_ID: wrong-id')\n"
        "print('STATUS: OK')\n"
        "print('MESSAGE_BODY: true')\n"
        "print()\n",
        encoding="utf-8",
    )
    plugin.chmod(plugin.stat().st_mode | stat.S_IXUSR)
    client = ReasonerClient(plugin=plugin, snapshot=_write_snapshot(tmp_path))

    response = client.query('(fan "on")')
    assert response["status"] == "ERROR"
    assert response["error"] == "reasoner MSG_ID mismatch"
