"""Tests for remote access (Stage 5, S5).

Nothing here touches a real Tailscale mesh, a real phone,
or a real PC asleep: the sandbox Tailscale client joins as
a client only — it makes outgoing connections, accepts
none, hosts nothing. What these tests prove is the shape —
the tailnet-address check, the token store / rotation /
revocation, the trigger through the S1 gate (allow / ask /
deny, record-only level), the approved-job-only rule, the
trigger log (never the token), the session state, the
listener lifecycle on a real socket (start, stop, refused
connection after the kill), the tiny page, the magic packet
bytes, and the Telegram run-command hook — against tmp
bases and loopback, plus the plain failures when a switch
is off, the config is missing, or the token is wrong.

The record-only rule is asserted, not just documented: a
level-0 job type with the unattended switch ON runs, exactly
like any other named type (Bunny, Nov 11 ~23:57 CST — the
earning gate was removed; the plan's Nov 11 S5 text saying
a trigger "may only run a job type that has already earned
level 4" is superseded). There is no level check anywhere
in the trigger, and no test here encodes one.

Live proof (her phone to the home PC, a real trigger, a
real wake) needs her phone + her PC + her home network —
the device gate, and nothing else counts.
"""

import http.client
import json
import socket
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import earning as earningmod
from tools import permissions as perm
from tools import remote as rem
from tools import steps_engine as eng
from tools import telegram as tg
import main as mainmod
from gui import switches_info

ON = {"master": True, "automation": True, "remote_access": True,
      "telegram_text": True, "unattended": True}
OFF_REMOTE = dict(ON, remote_access=False)
NO_UNATTENDED = dict(ON, unattended=False)


def _switches(**over):
    switches = dict(ON)
    switches.update(over)
    return switches


def _ok_executor(calls):
    def run(step, project_dir, attempt=1):
        calls.append(step.get("text"))
        return {"ok": True, "tool": step.get("tool") or "brain",
                "needs_you": False, "verified": False,
                "note": "done by the test stub"}
    return run


def _job(base, project="morning-briefing", steps=None):
    """An approved, unfinished job of the named type, saved
    into the tmp base's jobs dir, with its project dir made
    so the run can mirror steps to tasks."""
    steps = steps if steps is not None else [
        {"text": "Say the morning briefing", "tool": "brain"}]
    job = eng.new_job(project, 0, "Run the %s" % project, steps)
    job["status"] = "approved"
    jobs_dir = base / "self" / "steps_jobs"
    jobs_dir.mkdir(parents=True, exist_ok=True)
    eng.save_job(job, jobs_dir=jobs_dir)
    (base / "projects" / project).mkdir(parents=True, exist_ok=True)
    return job


def _run_trigger(base, job_type="morning-briefing", **kw):
    calls = []
    kw.setdefault("executor", _ok_executor(calls))
    kw.setdefault("switches", dict(ON))
    res = rem.trigger_job(job_type, source="test", base=base, **kw)
    return res, calls


# --- Addresses: the mesh is tailnet or loopback, nothing else -------


def test_tailnet_addresses_accepted():
    for ip in ("100.64.0.0", "100.64.1.2", "100.100.100.100",
               "100.127.255.255"):
        assert rem.is_tailnet_ip(ip), ip
        assert rem.is_allowed_bind(ip), ip


def test_non_tailnet_addresses_refused():
    for ip in ("100.63.255.255", "100.128.0.1", "8.8.8.8",
               "192.168.1.1", "0.0.0.0", "", "not-an-ip",
               "100.64.1.2/32", None, 123):
        assert not rem.is_tailnet_ip(ip), ip
        assert not rem.is_allowed_bind(ip) or ip == "127.0.0.1", ip


def test_loopback_allowed_only_for_local_use():
    assert rem.is_loopback_ip("127.0.0.1")
    assert rem.is_allowed_bind("127.0.0.1")
    assert not rem.is_loopback_ip("100.64.1.2")
    assert not rem.is_allowed_bind("0.0.0.0")


# --- Config: named by hand, never guessed ---------------------------


def test_config_tailnet_and_loopback_accepted(tmp_path):
    res = rem.save_config("100.64.1.2", base=tmp_path)
    assert res["ok"]
    assert res["config"]["tailnet_ip"] == "100.64.1.2"
    assert res["config"]["port"] == rem.DEFAULT_PORT
    res = rem.save_config("127.0.0.1", port=9999,
                          mac="AA:BB:CC:DD:EE:FF", base=tmp_path)
    assert res["ok"]
    assert res["config"]["port"] == 9999
    assert res["config"]["mac"] == "AA:BB:CC:DD:EE:FF"


def test_config_public_and_zero_addresses_refused(tmp_path):
    for bad in ("0.0.0.0", "8.8.8.8", "192.168.1.1", "not-an-ip",
                ""):
        res = rem.save_config(bad, base=tmp_path)
        assert not res["ok"], bad
        assert "Tailscale" in res["reason"] or "address" in res["reason"]
    assert rem.load_config(tmp_path) == {}


def test_config_bad_port_and_mac_refused(tmp_path):
    res = rem.save_config("100.64.1.2", port=0, base=tmp_path)
    assert not res["ok"]
    res = rem.save_config("100.64.1.2", port="abc", base=tmp_path)
    assert not res["ok"]
    res = rem.save_config("100.64.1.2", mac="not-a-mac",
                          base=tmp_path)
    assert not res["ok"]
    assert "MAC" in res["reason"]


def test_config_status_names_what_is_missing(tmp_path):
    status = rem.config_status(tmp_path)
    assert "not configured" in status
    assert "remote config" in status
    rem.save_config("100.64.1.2", base=tmp_path)
    status = rem.config_status(tmp_path)
    assert "100.64.1.2" in status
    assert "not set" in status  # no MAC yet


# --- Token: store, rotate, revoke — never logged, never shown ------


def test_token_generate_check_rotate_revoke(tmp_path):
    res = rem.generate_token(base=tmp_path)
    assert res["ok"]
    token = res["token"]
    assert len(token) > 20
    assert rem.check_token(token, base=tmp_path)
    assert not rem.check_token("wrong-token", base=tmp_path)
    assert not rem.check_token("", base=tmp_path)
    assert not rem.check_token(None, base=tmp_path)
    # A second generate refuses — the existing token is never
    # shown again.
    assert not rem.generate_token(base=tmp_path)["ok"]
    rotated = rem.rotate_token(base=tmp_path)
    assert rotated["ok"]
    assert rotated["token"] != token
    assert not rem.check_token(token, base=tmp_path)
    assert rem.check_token(rotated["token"], base=tmp_path)
    assert rem.token_status(base=tmp_path)["has_token"]
    revoked = rem.revoke_token(base=tmp_path)
    assert revoked["ok"]
    assert not rem.check_token(rotated["token"], base=tmp_path)
    assert not rem.token_status(base=tmp_path)["has_token"]
    assert rem.revoke_token(base=tmp_path)["ok"]  # nothing to revoke


def test_token_file_is_0600_and_never_in_the_log(tmp_path):
    import os
    res = rem.generate_token(base=tmp_path)
    token = res["token"]
    mode = oct(os.stat(tmp_path / "self" / "remote_token.json").st_mode)
    assert mode.endswith("600"), mode
    # A refused request with the token in it must not leave the
    # token in the log — the log strips it, and the endpoint
    # never logs it either.
    rem.log_trigger({"source": "test", "job_type": "",
                     "verdict": "refused", "token": token,
                     "reason": "bad token"}, base=tmp_path)
    logged = (tmp_path / "self" / "remote_log.jsonl").read_text(
        encoding="utf-8")
    assert token not in logged
    assert "bad token" in logged


# --- The trigger: gates first, then the job, then the report --------


def test_trigger_remote_switch_off_refuses_and_runs_nothing(tmp_path):
    _job(tmp_path)
    res, calls = _run_trigger(tmp_path, switches=dict(OFF_REMOTE))
    assert not res["ran"]
    assert "remote access switch is OFF" in res["reason"]
    assert calls == []
    assert not (tmp_path / "runs").exists()


def test_trigger_master_and_automation_off_refuse(tmp_path):
    _job(tmp_path)
    res, _ = _run_trigger(tmp_path, switches=_switches(master=False))
    assert not res["ran"] and "master" in res["reason"].lower()
    res, _ = _run_trigger(tmp_path,
                          switches=_switches(automation=False))
    assert not res["ran"] and "automation" in res["reason"].lower()


def test_trigger_runs(tmp_path):
    _job(tmp_path)
    res, calls = _run_trigger(tmp_path, switches=_switches())
    assert res["ran"]
    assert calls != []


def test_trigger_unattended_off_asks_and_parks_and_runs_nothing(tmp_path):
    _job(tmp_path)
    res, calls = _run_trigger(tmp_path, switches=dict(NO_UNATTENDED))
    assert not res["ran"]
    assert res["verdict"] == "asked"
    assert "review list" in res["reason"]
    assert calls == []
    open_reviews = perm.list_open_reviews(tmp_path)
    assert any("morning-briefing" in (r.get("decision") or "")
               for r in open_reviews)


def test_trigger_level_zero_runs_with_switch_on_record_only(tmp_path):
    """The record-only rule: a level-0 type runs with the
    unattended switch ON — the level is reported, never a
    gate. There is no level-4 refusal anywhere in the
    result."""
    _job(tmp_path)
    assert earningmod.level_for("morning-briefing",
                                base=tmp_path) == 0
    res, calls = _run_trigger(tmp_path)
    assert res["ran"], res
    assert res["verdict"] == "allowed"
    # One clean run records level 1 on the ladder (runs > 0,
    # clean < 10) — the level moved because the run happened,
    # not the other way round. The point is the run happened
    # at level 0: the level never refused it.
    assert res["level"] == 1
    assert res["level"] == earningmod.level_for(
        "morning-briefing", base=tmp_path)
    assert "level 4" not in res["reason"].lower()
    assert calls == ["Say the morning briefing"]
    assert res["report_path"]
    assert Path(res["report_path"]).exists()
    # The remote run is recorded as a trust record: the row
    # in self/job_trust.json carries remote_runs and
    # remote_clean_runs (trust_status() itself only returns
    # the clean/runs/level summary).
    trust_file = json.loads(
        (tmp_path / "self" / "job_trust.json").read_text(
            encoding="utf-8"))
    row = trust_file["job_types"]["morning-briefing"]
    assert row["remote_runs"] == 1
    assert row["remote_clean_runs"] == 1


def test_trigger_no_approved_job_refuses_plainly(tmp_path):
    res, calls = _run_trigger(tmp_path)
    assert not res["ran"]
    assert "approve a plan for it first" in res["reason"]
    assert calls == []


def test_trigger_bad_job_type_refuses(tmp_path):
    _job(tmp_path)
    for bad in ("", "two words", "run this", "a/b"):
        res, calls = _run_trigger(tmp_path, job_type=bad)
        assert not res["ran"], bad
        assert calls == []


def test_trigger_report_back_and_session(tmp_path):
    _job(tmp_path)
    res, _ = _run_trigger(tmp_path)
    assert res["ran"]
    assert "Ran 'morning-briefing' remotely" in res["reason"]
    st = rem.session_status(tmp_path)
    assert st["active"] is True
    assert st["source"] == "test"
    assert st["last_job_type"] == "morning-briefing"
    line = rem.session_line(tmp_path)
    assert line.startswith("REMOTE SESSION ACTIVE")
    assert "morning-briefing" in line
    assert rem.stop_session(tmp_path) is True
    assert rem.session_status(tmp_path)["active"] is False
    assert "No remote session" in rem.session_line(tmp_path)


def test_trigger_log_records_every_attempt(tmp_path):
    _job(tmp_path)
    _run_trigger(tmp_path, switches=dict(OFF_REMOTE))
    _run_trigger(tmp_path)
    rows = rem.read_log(tmp_path)
    assert len(rows) == 2
    assert rows[0]["verdict"] == "allowed"
    assert rows[1]["verdict"] == "refused"
    assert rows[0]["job_type"] == "morning-briefing"


def test_parse_run_command_exact_form_only():
    assert rem.parse_run_command("run morning-briefing") == \
        "morning-briefing"
    assert rem.parse_run_command("  run morning-briefing  ") == \
        "morning-briefing"
    assert rem.parse_run_command("RUN morning-briefing") == \
        "morning-briefing"
    for not_a_trigger in (
            "Wren, run the morning briefing now, please",
            "run", "run ", "run two words",
            "I run every morning", "run the shop",
            "", None):
        assert rem.parse_run_command(not_a_trigger) is None, \
            not_a_trigger


# --- Session and stop: the PC can always see it and end it -------------


def test_stop_request_reaches_another_process(tmp_path):
    _job(tmp_path)
    res, _ = _run_trigger(tmp_path)
    assert res["ran"]
    assert rem.session_status(tmp_path)["active"] is True
    assert not rem.stop_requested(tmp_path)
    out = rem.request_stop(tmp_path, source="test")
    assert out["session_was_active"] is True
    assert rem.session_status(tmp_path)["active"] is False
    # The stop request is a file, so a listener owned by
    # another process (the GUI tick, a foreground remote
    # start loop) reads it and stops on its next check.
    assert rem.stop_requested(tmp_path) is True
    rem.clear_stop_request(tmp_path)
    assert rem.stop_requested(tmp_path) is False


def test_request_stop_without_a_session_is_still_a_stop(tmp_path):
    out = rem.request_stop(tmp_path, source="test")
    assert out["session_was_active"] is False
    assert rem.stop_requested(tmp_path) is True


# --- Wake-on-LAN: the bytes, exactly ----------------------------------


def test_magic_packet_bytes_exact():
    packet = rem.build_magic_packet("AA:BB:CC:DD:EE:FF")
    assert packet is not None
    assert len(packet) == 102
    assert packet[:6] == b"\xff" * 6
    assert packet[6:] == bytes.fromhex("AABBCCDDEEFF") * 16
    assert rem.build_magic_packet("not-a-mac") is None
    assert rem.build_magic_packet("") is None
    assert rem.parse_mac("aa-bb-cc-dd-ee-ff") == \
        bytes.fromhex("AABBCCDDEEFF")
    assert rem.parse_mac("AA:BB:CC:DD:EE") is None


def test_magic_packet_sent_through_an_injected_socket():
    """The packet goes out with the right bytes to the right
    destination — proven through an injected socket, because
    the sandbox refuses every real UDP sendto (PermissionError
    on a plain loopback sendto, no broadcast flag at all).
    That is an environment limit, not a code defect: the real
    send is device-gated to her PC, where WoL is proven live."""
    sent = []

    class FakeSocket:
        def sendto(self, data, addr):
            sent.append((data, addr))

        def close(self):
            pass

    res = rem.send_magic_packet("AA:BB:CC:DD:EE:FF",
                                broadcast="192.168.1.255", port=9,
                                sock=FakeSocket())
    assert res["ok"], res
    assert len(sent) == 1
    data, addr = sent[0]
    assert data == rem.build_magic_packet("AA:BB:CC:DD:EE:FF")
    assert len(data) == 102
    assert addr == ("192.168.1.255", 9)
    assert "Ethernet only" in res["reason"]
    assert "Wi-Fi wake is not promised" in res["reason"]


def test_wake_without_a_mac_refuses_plainly(tmp_path):
    res = rem.wake_pc(base=tmp_path)
    assert not res["ok"]
    assert "No Wake-on-LAN MAC" in res["reason"]
    assert "has to be awake" in res["reason"]


# --- The endpoint: pure handle() --------------------------------------


def _endpoint(tmp_path, **kw):
    token = rem.generate_token(base=tmp_path)["token"]
    rem.save_config("127.0.0.1", base=tmp_path)
    kw.setdefault("switches", dict(ON))
    ep = rem.RemoteEndpoint(base=tmp_path, **kw)
    return ep, token


def test_handle_non_tailnet_source_refused_even_with_a_token(tmp_path):
    ep, token = _endpoint(tmp_path)
    code, _ctype, body = ep.handle(
        source_ip="8.8.8.8", method="GET", path="/",
        header_token=token)
    assert code == 403
    assert b"never serves the public internet" in body
    rows = rem.read_log(tmp_path)
    assert rows and rows[0]["verdict"] == "refused"
    assert token not in json.dumps(rows)


def test_handle_bad_or_missing_token_refused(tmp_path):
    ep, token = _endpoint(tmp_path)
    for bad in ("wrong-token", ""):
        code, _ctype, _body = ep.handle(
            source_ip="127.0.0.1", method="GET", path="/",
            header_token=bad)
        assert code == 401, bad
    code, _ctype, body = ep.handle(
        source_ip="127.0.0.1", method="GET", path="/",
        header_token=token)
    assert code == 200


def test_handle_page_lists_tasks_and_controls(tmp_path):
    _job(tmp_path)
    ep, token = _endpoint(tmp_path)
    code, ctype, body = ep.handle(
        source_ip="127.0.0.1", method="GET", path="/",
        header_token=token)
    assert code == 200
    assert "text/html" in ctype
    text = body.decode("utf-8")
    assert "morning-briefing" in text
    assert "Stop the remote session" in text
    assert "Wake the PC" in text
    code, _ctype, body = ep.handle(
        source_ip="127.0.0.1", method="GET", path="/status",
        header_token=token)
    assert code == 200
    status = json.loads(body.decode("utf-8"))
    assert status["listening"] is False
    assert "not running" in status["reason"]


def test_handle_trigger_runs_a_real_job(tmp_path):
    # A calculator step runs through the real default
    # executor with no brain — the trigger path end to end.
    _job(tmp_path, steps=[{"text": "molar mass of H2O",
                           "tool": "calculator"}])
    ep, token = _endpoint(tmp_path)
    code, _ctype, body = ep.handle(
        source_ip="127.0.0.1", method="POST", path="/trigger",
        body=("job_type=morning-briefing&token=%s" % token).encode(
            "utf-8"))
    assert code == 200
    assert b"Ran 'morning-briefing'" in body
    assert rem.session_status(tmp_path)["active"] is True


def test_handle_trigger_refusal_is_plain_text_not_a_run(tmp_path):
    ep, token = _endpoint(tmp_path)
    code, _ctype, body = ep.handle(
        source_ip="127.0.0.1", method="POST", path="/trigger",
        body=("job_type=morning-briefing&token=%s" % token).encode(
            "utf-8"))
    assert code == 200
    assert b"Did not run" in body
    assert b"approve a plan for it first" in body
    assert rem.session_status(tmp_path)["active"] is False


def test_handle_stop_and_wake(tmp_path):
    _job(tmp_path)
    res, _ = _run_trigger(tmp_path)
    assert res["ran"]
    ep, token = _endpoint(tmp_path)
    code, _ctype, body = ep.handle(
        source_ip="127.0.0.1", method="POST", path="/stop",
        body=("token=%s" % token).encode("utf-8"))
    assert code == 200
    assert b"session is ended" in body
    assert rem.session_status(tmp_path)["active"] is False
    assert rem.stop_requested(tmp_path) is True
    code, _ctype, body = ep.handle(
        source_ip="127.0.0.1", method="POST", path="/wake",
        body=("token=%s" % token).encode("utf-8"))
    assert code == 400
    assert b"No Wake-on-LAN MAC" in body
    code, _ctype, _body = ep.handle(
        source_ip="127.0.0.1", method="GET", path="/nope",
        header_token=token)
    assert code == 404


# --- The listener: a real socket, a real kill --------------------------


class ListenerTest(unittest.TestCase):
    """Start/stop/status on process state, over loopback with
    an ephemeral port — the kill is verified by a refused
    connection, not by a log line."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.token = rem.generate_token(base=self.base)["token"]
        rem.save_config("127.0.0.1", base=self.base)
        self.ep = rem.RemoteEndpoint(
            base=self.base, bind="127.0.0.1", port=0,
            switches=dict(ON))

    def tearDown(self):
        try:
            self.ep.stop()
        except Exception:
            pass
        self.tmp.cleanup()

    def _get_status(self):
        conn = http.client.HTTPConnection(
            "127.0.0.1", self.ep.port, timeout=2)
        try:
            conn.request("GET", "/status?token=%s" % self.token)
            return conn.getresponse().status
        finally:
            conn.close()

    def test_start_serves_and_stop_refuses(self):
        res = self.ep.start()
        assert res["ok"], res
        assert self.ep.listening() is True
        assert self._get_status() == 200
        res = self.ep.stop()
        assert res["ok"]
        assert self.ep.listening() is False
        with self.assertRaises((ConnectionRefusedError, OSError)):
            self._get_status()

    def test_start_with_remote_switch_off_refuses(self):
        ep = rem.RemoteEndpoint(
            base=self.base, bind="127.0.0.1", port=0,
            switches=dict(OFF_REMOTE))
        res = ep.start()
        assert not res["ok"]
        assert "remote access switch is OFF" in res["reason"]
        assert ep.listening() is False

    def test_start_without_a_token_refuses(self):
        rem.revoke_token(base=self.base)
        res = self.ep.start()
        assert not res["ok"]
        assert "No token" in res["reason"]

    def test_ensure_listener_kills_on_master_off(self):
        res = self.ep.start()
        assert res["ok"], res
        assert self._get_status() == 200
        self.ep.ensure_listener(switches=_switches(master=False))
        assert self.ep.listening() is False
        with self.assertRaises((ConnectionRefusedError, OSError)):
            self._get_status()

    def test_ensure_listener_never_restarts(self):
        # A stopped listener stays stopped until the owner
        # starts it by hand — a tick never re-opens the door.
        assert self.ep.listening() is False
        self.ep.ensure_listener(switches=dict(ON))
        assert self.ep.listening() is False


# --- The Telegram hook: owner only, exact form only --------------------


def _named_dm(tmp_path):
    tg.set_chat("MyChat", base=tmp_path)
    tg.set_owner_name("Owner", base=tmp_path)
    allow = tg.load_allowlist(tmp_path)
    allow["dms_allowed"] = True
    tg.save_allowlist(allow, base=tmp_path)


def _dm(author, text):
    return {"author": author, "text": text, "chat": "",
            "chat_id": "owner-dm-1" if author == "Owner" else "dm-2",
            "is_dm": True, "received_at": 1_700_000_000}


def _tick(tmp_path, messages, switches, reply_fn=None):
    transport = tg.FakeTelegramTransport(messages)
    return tg.telegram_tick(
        base=tmp_path, transport=transport, switches=switches,
        now=1_700_000_000, reply_fn=reply_fn), transport


def test_telegram_owner_run_command_triggers(tmp_path):
    _named_dm(tmp_path)
    _job(tmp_path, steps=[{"text": "molar mass of H2O",
                          "tool": "calculator"}])
    calls = []
    decision, transport = _tick(
        tmp_path, [_dm("Owner", "run morning-briefing")],
        switches=dict(ON),
        reply_fn=lambda cand, dec: calls.append(cand) or "nope")
    assert decision["action"] == "answer"
    assert calls == [], "the trigger answers itself — no reply_fn"
    assert decision["sent"] is True
    assert len(transport.sent) == 1
    assert "Ran 'morning-briefing' remotely" in \
        transport.sent[0]["text"]
    assert rem.session_status(tmp_path)["active"] is True


def test_telegram_non_owner_run_command_is_just_a_message(tmp_path):
    _named_dm(tmp_path)
    _job(tmp_path)
    decision, transport = _tick(
        tmp_path, [_dm("Stranger", "run morning-briefing")],
        switches=dict(ON),
        reply_fn=lambda cand, dec: "Hello, I am Wren.")
    # The stranger's DM is dropped at the door, so nothing is
    # picked at all — and nothing ran either way.
    assert not (tmp_path / "runs").exists()
    assert rem.session_status(tmp_path)["active"] is False


def test_telegram_owner_run_command_in_a_group_chat_is_a_message(tmp_path):
    # A run command from someone who is not the named owner,
    # in the named group chat, is an ordinary message.
    tg.set_chat("MyChat", base=tmp_path)
    tg.set_owner_name("Owner", base=tmp_path)
    _job(tmp_path)
    seen = []
    decision, transport = _tick(
        tmp_path,
        [{"author": "Guest", "text": "run morning-briefing",
          "chat": "MyChat", "received_at": 1_700_000_000}],
        switches=dict(ON),
        reply_fn=lambda cand, dec: seen.append(cand) or
        "I cannot run jobs from a chat message.")
    assert not (tmp_path / "runs").exists()
    assert rem.session_status(tmp_path)["active"] is False


def test_telegram_natural_language_run_is_just_a_message(tmp_path):
    _named_dm(tmp_path)
    _job(tmp_path)
    decision, transport = _tick(
        tmp_path,
        [_dm("Owner", "Wren, run the morning briefing now, please")],
        switches=dict(ON),
        reply_fn=lambda cand, dec: "I cannot run jobs from here yet.")
    assert decision["sent"] is True
    assert transport.sent[0]["text"] == \
        "I cannot run jobs from here yet."
    assert not (tmp_path / "runs").exists()


def test_telegram_readonly_run_command_is_logged_not_run(tmp_path):
    _named_dm(tmp_path)
    _job(tmp_path)
    decision, transport = _tick(
        tmp_path, [_dm("Owner", "run morning-briefing")],
        switches=dict(ON), reply_fn=None)
    assert decision["action"] == "answer"
    assert decision["sent"] is False
    assert "read-only" in decision["reply_reason"]
    assert not (tmp_path / "runs").exists()
    entries = tg.readonly_log_entries(base=tmp_path)
    assert entries and entries[0].get("would_trigger") is True
    assert entries[0].get("trigger_job_type") == "morning-briefing"


def test_telegram_run_command_refused_when_remote_off(tmp_path):
    _named_dm(tmp_path)
    _job(tmp_path)
    decision, transport = _tick(
        tmp_path, [_dm("Owner", "run morning-briefing")],
        switches=dict(OFF_REMOTE),
        reply_fn=lambda cand, dec: "should not be called")
    assert decision["sent"] is True
    assert "remote access switch is OFF" in transport.sent[0]["text"]
    assert not (tmp_path / "runs").exists()


# --- Switch trace: one switch, everywhere it belongs -------------------


def test_switch_trace_and_features_file():
    assert mainmod._DEFAULT_SWITCHES["remote_access"] is False
    assert switches_info._DEFAULTS["remote_access"] is False
    keys = [s["key"] for s in switches_info.SWITCHES]
    assert "remote_access" in keys
    # The audit-gap fixes remove two switches (people_session
    # and robot_camera, both duplicates) — the counts move
    # 62 -> 60, 63 -> 61, 60 -> 58. Teach-me mode adds one
    # switch (teach_me, default OFF) — the counts move
    # 60 -> 61, 61 -> 62, 58 -> 59. The sweep fixes (Nov 14)
    # remove two dead switches (mic, avatar_pieces) — the
    # counts move 61 -> 59, 62 -> 60, 59 -> 57. The Machine
    # learning switch (Nov 15, Stage 2) adds one switch —
    # the counts move 59 -> 60, 60 -> 61, 57 -> 58. The
    # avatar_variant setting (Nov 20, V37) adds one entry —
    # the counts move 61 -> 62, 62 -> 63, 59 stays 59 — and
    # no heading (documented in the existing Avatar section).
    # Private Mode removal (Nov 24) removes one switch —
    # the counts move 62 -> 61, 63 -> 62, 59 -> 58.
    # The vision_mode setting (Nov 28, V40.2) adds one entry —
    # the counts move 61 -> 62, 62 -> 63, 58 stays 58 — and
    # no heading (documented in the existing Vision section).
    assert len(mainmod._DEFAULT_SWITCHES) == 67
    assert len(switches_info._DEFAULTS) == 68
    assert len(switches_info.SWITCHES) == 62
    text = (BASE / "SWITCHES_AND_FEATURES.md").read_text(
        encoding="utf-8")
    assert "### Remote access — default OFF (Stage 5 S5)" in text
    # Stage 5 S6 adds exactly one heading (the camera-aware
    # room section) and no switch — the trace counts above
    # are unchanged, the heading count moves 83 -> 84.
    assert "### The room, with camera awareness — no new " \
        "switch (Stage 5 S6)" in text
    # Stage 5 S7 adds exactly one heading (the owner
    # recognition section) and no switch — the trace counts
    # above are unchanged, the heading count moves 84 -> 85.
    assert "### Owner recognition, safe version — no new " \
        "switch (Stage 5 S7)" in text
    # The letters version adds exactly one heading (the
    # letters section) and no switch — the trace counts above
    # are unchanged, the heading count moves 85 -> 86.
    assert "### Wren's Open Questions — no new switch " \
        "(Letters version)" in text
    # The theme version adds exactly one heading (the window
    # colour section) and no switch — the trace counts above
    # are unchanged, the heading count moves 86 -> 87.
    assert "### Window colour — no new switch (Theme)" in text
    # The video maker version adds exactly one heading (the video
    # maker section) and no switch — the trace counts above
    # are unchanged, the heading count moves 87 -> 88.
    assert "### Video maker — no new switch" in text
    # The music listener version adds exactly one heading (the
    # listening-to-music section) and no switch — the trace
    # counts above are unchanged, the heading count moves
    # 88 -> 89.
    assert "### Listening to music — no new switch" in text
    # The audit-gap fixes remove two sections (People session
    # tracker, a duplicate of People tracker, and Robot camera,
    # a duplicate of Camera) and add no heading — the count
    # moves 89 -> 87. Teach-me mode adds exactly one heading
    # (the teach-me section) and one switch — the heading count
    # moves 87 -> 88. GPU support adds exactly one heading
    # (the GPU section) and no switch — the heading count
    # moves 88 -> 89. The sweep fixes (Nov 14) remove two
    # sections (the dead mic and pieced-avatar switch sections)
    # — the heading count moves 89 -> 87. The Machine learning
    # version adds exactly one heading (the machine learning
    # section) and one switch — the heading count moves
    # 87 -> 88. The trust model (Nov 15) adds exactly one
    # heading (the trust section) and no switch — the heading
    # count moves 88 -> 89. The Pictures and files in chat
    # section (Nov 15, V26) adds exactly one heading (the
    # pictures-and-files-in-chat section) and no switch — the
    # heading count moves 89 -> 90. The Self-access section
    # (Nov 16, V27) adds one heading — 90 -> 91. The
    # Watch-and-listen section (Nov 16, V28, item 3), the
    # Self-summary section (Nov 16, V28, item 9) and the
    # Learned voice section (Nov 16, V28, item 8) add three
    # headings — 91 -> 94. V36 (Nov 18) adds two more: the Hearing sounds section and the day-runner section, 94 -> 96. The Private Mode removal (Nov 24) takes its section out — the heading count moves 96 -> 95.
    assert "### People session tracker" not in text
    assert "### Robot camera" not in text
    assert "### Teach-me mode — default OFF" in text
    assert "### GPU support — no new switch" in text
    assert "### Machine learning — default ON where the " \
        "machine can train, OFF where it cannot" in text
    assert "### Trust — who is safe and who is not" in text
    assert text.count("### ") == 95
