"""Small stdlib-only client for the standalone lisp-reasoner JFP plugin.

This module is deliberately advisory-only: it asks QUERY/PROVE and returns
the plugin's answer. It never executes an answer and never changes Wren state.
Each request uses a fresh plugin process, a five-second timeout and a 100 KiB
response cap, matching the v0.1 advisory contract.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DEFAULT_SNAPSHOT = BASE / "self" / "reasoner" / "knowledge.snapshot"
DEFAULT_PLUGIN = "reasoner_plugin"
DEFAULT_TIMEOUT = 5.0
MAX_OUTPUT_BYTES = 100 * 1024


class ReasonerClient:
    """Request QUERY or PROVE from a fresh standalone Reasoner process."""

    def __init__(
        self,
        plugin: str | os.PathLike[str] | None = None,
        snapshot: str | os.PathLike[str] = DEFAULT_SNAPSHOT,
        timeout: float = DEFAULT_TIMEOUT,
        max_output_bytes: int = MAX_OUTPUT_BYTES,
    ) -> None:
        self.plugin = str(plugin or os.environ.get("WREN_REASONER_PLUGIN", DEFAULT_PLUGIN))
        self.snapshot = Path(snapshot)
        self.timeout = timeout
        self.max_output_bytes = max_output_bytes

    def query(self, atom: str) -> dict:
        return self.execute("QUERY", atom)

    def prove(self, atom: str) -> dict:
        return self.execute("PROVE", atom)

    def execute(self, command: str, body: str) -> dict:
        """Return a response dict; technical failures never raise."""
        if command not in {"QUERY", "PROVE"}:
            return self._error("unsupported command")
        if not self.snapshot.is_file():
            return self._error(f"snapshot not found: {self.snapshot}")

        msg_id = uuid.uuid4().hex
        frame = (
            f"MSG_ID: {msg_id}\n"
            f"COMMAND: {command}\n"
            f"MESSAGE_BODY: {body}\n\n"
        ).encode("utf-8")
        executable = self._resolve_plugin()
        if executable is None:
            return self._error(f"reasoner plugin not found: {self.plugin}")

        try:
            completed = subprocess.run(
                [executable, "--snapshot", str(self.snapshot)],
                input=frame,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=str(BASE),
                timeout=self.timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return self._error("reasoner timeout")
        except OSError as exc:
            return self._error(f"reasoner process failed: {exc}")

        if len(completed.stdout) > self.max_output_bytes:
            return self._error("reasoner output exceeded 100 KiB")
        if completed.returncode != 0:
            detail = completed.stderr.decode("utf-8", errors="replace").strip()
            return self._error(
                f"reasoner exited with code {completed.returncode}"
                + (f": {detail}" if detail else "")
            )

        try:
            response = self._parse_frame(completed.stdout)
        except ValueError as exc:
            return self._error(f"invalid reasoner response: {exc}")
        if response["msg_id"] != msg_id:
            return self._error("reasoner MSG_ID mismatch")
        if response["status"] not in {"OK", "ERROR"}:
            return self._error("invalid reasoner status")
        response["ok"] = response["status"] == "OK"
        return response

    def _resolve_plugin(self) -> str | None:
        path = Path(self.plugin)
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
        return shutil.which(self.plugin)

    @staticmethod
    def _parse_frame(raw: bytes) -> dict:
        text = raw.decode("utf-8")
        fields = {}
        for line in text.splitlines():
            if not line:
                break
            key, separator, value = line.partition(": ")
            if not separator:
                raise ValueError(f"invalid header: {line}")
            fields[key] = value
        missing = [key for key in ("MSG_ID", "STATUS", "MESSAGE_BODY") if key not in fields]
        if missing:
            raise ValueError(f"missing {', '.join(missing)}")
        return {
            "msg_id": fields["MSG_ID"],
            "status": fields["STATUS"],
            "body": fields["MESSAGE_BODY"],
        }

    @staticmethod
    def _error(message: str) -> dict:
        return {"ok": False, "status": "ERROR", "body": "", "error": message}
