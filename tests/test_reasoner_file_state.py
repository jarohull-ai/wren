from __future__ import annotations

import os
from pathlib import Path

from tools.reasoner_client import ReasonerClient


ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "reasoner_file_state.snapshot"


def _plugin() -> str:
    return os.environ.get(
        "WREN_REASONER_PLUGIN",
        str(ROOT.parent.parent / "lisp-reasoner" / "target" / "debug" / "reasoner_plugin"),
    )


def test_file_state_atoms_use_two_element_contract():
    client = ReasonerClient(plugin=_plugin(), snapshot=FIXTURE)

    assert client.query('(file-exists "self/active_plan.md")')["body"] == "true"
    assert client.query('(file-readable "self/active_plan.md")')["body"] == "true"
    assert client.query('(plan-ready "true")')["body"] == "true"
    assert client.query('(file-exists "self/missing.md")')["body"] == "false"
    assert client.query('(plan-input "available")')["body"] == "true"
