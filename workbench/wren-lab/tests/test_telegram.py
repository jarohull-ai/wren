"""Tests for Telegram text (Stage 5, S4).

Nothing here touches a real Telegram chat: there is no
token, no Bot API connection, no network at all. What
these tests prove is the shape — the allowlist at the
door, the bridge into the live-room queue, the decider
candidates, the read-only log, and the replying path
through the S1 permission gate — against the fake
transport (recorded messages in, recorded replies out),
plus the plain failures when the switch is off, the
chat is unnamed, or the library is missing.

The trigger rule is asserted, not just documented: S4
builds the channel and S5 builds the trigger. The module
itself still has no trigger path of its own — no
trigger_job, no run_job, and reply_to takes no job type —
but the tick routes an owner-only exact "run <job-type>"
command to the S5 trigger in tools/remote.py (see
tests/test_remote.py for the trigger's own proof). A
Telegram message asking Wren to run a job in ordinary
words is still treated as an ordinary message to reply
to — never as an instruction to run anything.

Live proof (her account, her chat, a real read and a
real reply) needs the owner to name the chat and test
it on her T430.
"""

import inspect
import json
import subprocess
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import board as boardmod
from tools import telegram as tg
from tools import live_room as live
from tools import permissions as perm
import main as mainmod

ON = {"master": True, "automation": True, "telegram_text": True}
OFF = {"master": True, "automation": True, "telegram_text": False}


def _named(tmp_path):
    """A temp base with the chat named and the owner named."""
    tg.set_chat("MyChat", base=tmp_path)
    tg.set_owner_name("Owner", base=tmp_path)
    return tmp_path


def _msg(author, text, **extra):
    msg = {"author": author, "text": text, "chat": "MyChat",
           "received_at": 1_700_000_000}
    msg.update(extra)
    return msg


def _live_rows(tmp_path):
    path = tmp_path / "self" / "live_room.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))["messages"]


def _inbox(tmp_path):
    path = tmp_path / "self" / "telegram_inbox.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


# --- Allowlist: the door ----------------------------------------------

def test_empty_allowlist_allows_nothing(tmp_path):
    out = tg.receive_message(_msg("Owner", "hello?"), base=tmp_path)
    assert out["allowed"] is False
    assert "no chat named yet" in out["reason"]
    assert _live_rows(tmp_path) == []
    assert _inbox(tmp_path) == []


def test_wrong_chat_dropped_silently(tmp_path):
    _named(tmp_path)
    out = tg.receive_message(_msg("Owner", "hello?", chat="OtherChat"),
                             base=tmp_path)
    assert out["allowed"] is False
    assert "wrong chat" in out["reason"]
    assert _live_rows(tmp_path) == []
    assert _inbox(tmp_path) == []


def test_chat_id_match(tmp_path):
    _named(tmp_path)
    allow = tg.load_allowlist(tmp_path)
    allow["chat_id"] = "-1001234567890"
    tg.save_allowlist(allow, base=tmp_path)
    out = tg.receive_message(
        _msg("Owner", "hello?", chat_id="-1001234567890"),
        base=tmp_path)
    assert out["allowed"] is True
    out = tg.receive_message(
        _msg("Owner", "hello?", chat_id="-1009999999999"),
        base=tmp_path)
    assert out["allowed"] is False
    assert "wrong chat" in out["reason"]


def test_empty_text_dropped(tmp_path):
    _named(tmp_path)
    out = tg.receive_message(_msg("Owner", "   "), base=tmp_path)
    assert out["allowed"] is False


def test_set_chat_names_scope_and_makes_it_ready(tmp_path):
    assert perm.scope_ready(
        perm.scope_by_id("reply-one-telegram-chat",
                         base=tmp_path)) is False
    data = tg.set_chat("MyChat", base=tmp_path)
    assert data["chat"] == "MyChat"
    assert perm.scope_ready(
        perm.scope_by_id("reply-one-telegram-chat",
                         base=tmp_path)) is True
    assert tg.set_chat("", base=tmp_path) is None


def test_role_mapping_owner_trusted_general(tmp_path):
    _named(tmp_path)
    allow = tg.load_allowlist(tmp_path)
    allow["authors"]["trusted"] = ["Friend"]
    tg.save_allowlist(allow, base=tmp_path)
    assert tg.role_for_author("Owner", allow) == "owner"
    assert tg.role_for_author("owner", allow) == "owner"
    assert tg.role_for_author("@Owner", allow) == "owner"
    assert tg.role_for_author("Friend", allow) == "trusted"
    assert tg.role_for_author("Stranger", allow) == "general"
    assert tg.role_for_author("", allow) == "general"


def test_dm_only_from_owner_when_dms_allowed(tmp_path):
    _named(tmp_path)
    dm = _msg("Owner", "hello wren", is_dm=True, chat="")
    out = tg.receive_message(dm, base=tmp_path)
    assert out["allowed"] is False  # DMs off by default
    allow = tg.load_allowlist(tmp_path)
    allow["dms_allowed"] = True
    tg.save_allowlist(allow, base=tmp_path)
    out = tg.receive_message(dm, base=tmp_path)
    assert out["allowed"] is True
    assert out["message"]["role"] == "owner"
    out = tg.receive_message(
        _msg("Stranger", "hello wren", is_dm=True, chat=""),
        base=tmp_path)
    assert out["allowed"] is False


# --- Receiving: into the live room -------------------------------------

def test_allowed_message_lands_in_live_room_and_inbox(tmp_path):
    _named(tmp_path)
    out = tg.receive_message(_msg("Owner", "Wren, what time is it?"),
                             base=tmp_path)
    assert out["allowed"] is True
    rows = _live_rows(tmp_path)
    assert len(rows) == 1
    assert rows[0]["author"] == "Owner"
    assert rows[0]["role"] == "owner"
    assert rows[0]["kind"] == "telegram"
    assert rows[0]["handled"] is False
    inbox = _inbox(tmp_path)
    assert len(inbox) == 1
    assert inbox[0]["live_id"] == rows[0]["id"]
    assert inbox[0]["mentions_wren"] is True
    assert inbox[0]["handled"] is False


# --- Candidates: the decider sees Telegram like any room ---------------

def test_owner_dm_scores_as_direct_and_clears_threshold(tmp_path):
    _named(tmp_path)
    cand = tg.telegram_candidate({
        "author": "Owner", "role": "owner",
        "text": "Wren, what time is it?",
        "mentions_wren": True, "is_dm": True,
        "received_at": 1_700_000_000, "live_id": 1,
        "chat": "MyChat"})
    assert cand["direct"] is True
    assert cand["is_question"] is True
    board = boardmod.Board({}, base=tmp_path)
    score = boardmod.score_candidate(cand, board, now=1_700_000_000)
    assert score >= 40


def test_side_conversation_scores_below_threshold(tmp_path):
    cand = tg.telegram_candidate({
        "author": "Stranger", "role": "general",
        "text": "I like rain.",
        "mentions_wren": False, "is_dm": False,
        "received_at": 1_700_000_000, "live_id": 1,
        "chat": "MyChat"})
    assert cand["direct"] is False
    board = boardmod.Board({}, base=tmp_path)
    score = boardmod.score_candidate(cand, board, now=1_700_000_000)
    assert score < 40


def test_decider_answers_owner_question_stays_silent_for_side_chat(
        tmp_path):
    _named(tmp_path)
    tg.receive_message(_msg("Stranger", "I like rain."),
                       base=tmp_path)
    tg.receive_message(_msg("Owner", "Wren, what time is it?"),
                       base=tmp_path)
    cands = tg.collect_telegram_candidates(base=tmp_path)
    assert len(cands) == 2
    board = boardmod.Board({}, base=tmp_path)
    decision = boardmod.decide(board, cands, switches=dict(ON),
                               now=1_700_000_000, base=tmp_path)
    assert decision["action"] == "answer"
    assert decision["candidate"]["author"] == "Owner"


# --- Read-only first ----------------------------------------------------

def test_readonly_logs_would_reply_and_never_posts(tmp_path):
    _named(tmp_path)
    transport = tg.FakeTelegramTransport()
    entries = tg.process_readonly(
        [_msg("Stranger", "I like rain."),
         _msg("Owner", "Wren, what time is it?")],
        base=tmp_path, switches=dict(ON), now=1_700_000_000)
    assert len(entries) == 2
    assert entries[0]["would_reply"] is False
    assert entries[1]["would_reply"] is True
    assert entries[1]["decision"] == "answer"
    assert transport.sent == []
    log = tg.readonly_log_entries(base=tmp_path)
    assert len(log) == 2


def test_readonly_drops_strangers_without_logging_content(tmp_path):
    _named(tmp_path)
    entries = tg.process_readonly(
        [_msg("Owner", "hello?", chat="OtherChat")],
        base=tmp_path, switches=dict(ON), now=1_700_000_000)
    assert len(entries) == 1
    assert entries[0]["allowed"] is False
    assert "hello" not in json.dumps(entries)
    assert _live_rows(tmp_path) == []


def test_readonly_does_nothing_when_switch_off(tmp_path):
    _named(tmp_path)
    entries = tg.process_readonly(
        [_msg("Owner", "Wren, what time is it?")],
        base=tmp_path, switches=dict(OFF), now=1_700_000_000)
    assert entries == []
    assert _live_rows(tmp_path) == []


# --- Replying: the acting half ------------------------------------------

def test_reply_refused_when_switch_off(tmp_path):
    _named(tmp_path)
    tg.receive_message(_msg("Owner", "Wren, what time is it?"),
                       base=tmp_path)
    cand = tg.collect_telegram_candidates(base=tmp_path)[0]
    out = tg.reply_to(cand, "It is noon.", tg.FakeTelegramTransport(),
                      switches=dict(OFF), base=tmp_path)
    assert out["sent"] is False
    assert "switch is OFF" in out["reason"]


def test_reply_waits_on_review_when_chat_unnamed(tmp_path):
    # Fresh base: scope granted but no chat named (S4 not done).
    tg.receive_message(_msg("Owner", "Wren, what time is it?",
                            chat=""),
                       base=tmp_path)
    # Receive directly into the queue without the allowlist, so
    # the gate (not the door) is what is tested here.
    from tools import live_room as _live
    _live.submit("Owner", "owner", "Wren, what time is it?",
                 kind="telegram",
                 path=tmp_path / "self" / "live_room.json")
    cand = {"kind": "telegram_message", "id": 1, "author": "Owner",
            "role": "owner", "text": "Wren, what time is it?",
            "chat": "MyChat", "mentions_wren": True, "is_dm": False,
            "received_at": 1_700_000_000}
    out = tg.reply_to(cand, "It is noon.", tg.FakeTelegramTransport(),
                      switches=dict(ON), base=tmp_path)
    assert out["sent"] is False
    assert "review list" in out["reason"]
    assert len(perm.list_open_reviews(base=tmp_path)) == 1


def test_reply_sends_once_and_marks_handled(tmp_path):
    _named(tmp_path)
    tg.receive_message(_msg("Owner", "Wren, what time is it?"),
                       base=tmp_path)
    cand = tg.collect_telegram_candidates(base=tmp_path)[0]
    transport = tg.FakeTelegramTransport()
    out = tg.reply_to(cand, "It is noon, and the rain has stopped.",
                      transport, switches=dict(ON), base=tmp_path)
    assert out["sent"] is True
    assert len(transport.sent) == 1
    assert transport.sent[0]["author"] == "Wren"
    assert transport.sent[0]["chat"] == "MyChat"
    assert transport.sent[0]["text"] == \
        "It is noon, and the rain has stopped."
    assert _live_rows(tmp_path)[0]["handled"] is True
    assert _inbox(tmp_path)[0]["handled"] is True
    assert tg.collect_telegram_candidates(base=tmp_path) == []


def test_reply_denied_when_it_pretends_to_be_the_owner(tmp_path):
    _named(tmp_path)
    tg.receive_message(_msg("Owner", "Wren, say hello?"),
                       base=tmp_path)
    cand = tg.collect_telegram_candidates(base=tmp_path)[0]
    out = tg.reply_to(cand, "I will pretend to be the owner now.",
                      tg.FakeTelegramTransport(), switches=dict(ON),
                      base=tmp_path)
    assert out["sent"] is False
    assert "never pretends" in out["reason"]
    assert len(perm.list_refusals(base=tmp_path)) == 1


def test_reply_sends(tmp_path):
    _named(tmp_path)
    tg.receive_message(_msg("Owner", "Wren, what time is it?"),
                       base=tmp_path)
    cand = tg.collect_telegram_candidates(base=tmp_path)[0]
    out = tg.reply_to(cand, "It is noon.", tg.FakeTelegramTransport(),
                      switches=dict(ON), base=tmp_path)
    assert out["sent"] is True


def test_reply_too_long_is_refused_not_split(tmp_path):
    _named(tmp_path)
    tg.receive_message(_msg("Owner", "Wren, tell me everything?"),
                       base=tmp_path)
    cand = tg.collect_telegram_candidates(base=tmp_path)[0]
    out = tg.reply_to(cand, "x" * 4097, tg.FakeTelegramTransport(),
                      switches=dict(ON), base=tmp_path)
    assert out["sent"] is False
    assert "Too long" in out["reason"]


# --- The gate: the Telegram scope, and only the Telegram scope ---------

def test_gate_allows_reply_when_telegram_scope_ready(tmp_path):
    _named(tmp_path)
    action = {"tool": "telegram",
              "text": "telegram reply in MyChat: hello there",
              "target": "MyChat"}
    verdict = perm.resolve(action, switches=dict(ON), base=tmp_path,
                           job_type=None)
    assert verdict["verdict"] == "allow"
    assert verdict["scope"] == "reply-one-telegram-chat"


def test_gate_asks_when_chat_unnamed(tmp_path):
    action = {"tool": "telegram",
              "text": "telegram reply in MyChat: hello there",
              "target": "MyChat"}
    verdict = perm.resolve(action, switches=dict(ON), base=tmp_path,
                           job_type=None)
    assert verdict["verdict"] == "ask"


def test_telegram_scope_does_not_cover_discord(tmp_path):
    # Only the Telegram chat is named; the Discord channel is not.
    _named(tmp_path)
    action = {"tool": "discord",
              "text": "discord reply in general: hello there",
              "target": "general"}
    verdict = perm.resolve(action, switches=dict(ON), base=tmp_path,
                           job_type=None)
    assert verdict["verdict"] != "allow"


# --- The trigger rule: S4 builds the channel, S5 builds the trigger ---

def test_no_trigger_path_in_module():
    """There is no function in THIS module that runs a job,
    and reply_to takes no job type — a Telegram reply is
    always a bare reply, so it never gets an unattended
    allow. S5 built the trigger, but it lives in
    tools/remote.py, and the tick only routes an owner-only
    exact run command to it (see tests/test_remote.py)."""
    assert not hasattr(tg, "trigger_job")
    assert not hasattr(tg, "run_job")
    assert "job_type" not in inspect.signature(tg.reply_to).parameters
    assert "job_type" not in inspect.signature(tg._gate_reply).parameters


def test_job_asking_message_is_only_a_message(tmp_path):
    """A Telegram message asking Wren to run a job is
    treated as an ordinary message to reply to — it never
    runs anything: no run record, no job-trust record, no
    job machinery touched at all."""
    _named(tmp_path)
    transport = tg.FakeTelegramTransport(
        [_msg("Owner", "Wren, run the morning briefing now, please")])
    decision = tg.telegram_tick(
        base=tmp_path, transport=transport, switches=dict(ON),
        now=1_700_000_000,
        reply_fn=lambda cand, dec: "I cannot run jobs from here yet.")
    assert decision["action"] == "answer"
    assert decision["sent"] is True
    assert len(transport.sent) == 1
    assert transport.sent[0]["text"] == \
        "I cannot run jobs from here yet."
    assert not (tmp_path / "runs").exists()
    assert not (tmp_path / "self" / "job_trust.json").exists()


# --- The fake transport: Telegram's own limits ---------------------------

def test_fake_transport_enforces_one_per_second(tmp_path):
    clock = [1000.0]
    transport = tg.FakeTelegramTransport(clock=lambda: clock[0])
    assert transport.send("MyChat", "one")["sent"] is True
    out = transport.send("MyChat", "two")
    assert out["sent"] is False
    assert "Too soon" in out["reason"]
    clock[0] += 2.0
    assert transport.send("MyChat", "two")["sent"] is True
    assert len(transport.sent) == 2


def test_fake_transport_enforces_4096_chars():
    transport = tg.FakeTelegramTransport()
    out = transport.send("MyChat", "x" * 4097)
    assert out["sent"] is False
    assert "Too long" in out["reason"]
    assert transport.sent == []


def test_fake_transport_polls_in_order():
    transport = tg.FakeTelegramTransport(
        [_msg("A", "first"), _msg("B", "second")])
    assert transport.connect()["ok"] is True
    assert transport.poll()["text"] == "first"
    assert transport.poll()["text"] == "second"
    assert transport.poll() is None


# --- The tick: pick only, send only with words ---------------------------

def test_tick_picks_but_does_not_send_without_reply_words(tmp_path):
    _named(tmp_path)
    transport = tg.FakeTelegramTransport(
        [_msg("Owner", "Wren, what time is it?")])
    decision = tg.telegram_tick(base=tmp_path, transport=transport,
                                switches=dict(ON), now=1_700_000_000)
    assert decision["action"] == "answer"
    assert decision["sent"] is False
    assert transport.sent == []
    assert tg.readonly_log_entries(base=tmp_path)[-1]["would_reply"] \
        is True
    # Still unanswered, waiting for the chat turn or a reply.
    assert tg.collect_telegram_candidates(base=tmp_path) != []


def test_tick_sends_when_reply_words_given(tmp_path):
    _named(tmp_path)
    transport = tg.FakeTelegramTransport(
        [_msg("Owner", "Wren, what time is it?")])
    decision = tg.telegram_tick(
        base=tmp_path, transport=transport, switches=dict(ON),
        now=1_700_000_000,
        reply_fn=lambda cand, dec: "It is noon.")
    assert decision["action"] == "answer"
    assert decision["sent"] is True
    assert len(transport.sent) == 1
    assert tg.collect_telegram_candidates(base=tmp_path) == []


def test_tick_does_nothing_when_switch_off(tmp_path):
    _named(tmp_path)
    transport = tg.FakeTelegramTransport(
        [_msg("Owner", "Wren, what time is it?")])
    decision = tg.telegram_tick(base=tmp_path, transport=transport,
                                switches=dict(OFF), now=1_700_000_000)
    assert decision["action"] == "silent"
    assert "switch is OFF" in decision["reason"]
    assert transport.sent == []
    assert _live_rows(tmp_path) == []


# --- The real transport: unavailable, plainly -----------------------------

def test_real_transport_unavailable_without_library_or_token(tmp_path):
    transport = tg.TelegramBotTransport(base=tmp_path)
    ok, reason = transport.available()
    assert ok is False
    assert "python-telegram-bot" in reason or "token" in reason
    out = transport.connect()
    assert out["ok"] is False
    assert out["error"]
    assert transport.send("MyChat", "hello")["sent"] is False


def test_token_round_trips_but_is_never_in_status(tmp_path):
    assert tg.load_token(base=tmp_path) is None
    assert tg.store_token("  fake-token-123  ", base=tmp_path) is True
    assert tg.load_token(base=tmp_path) == "fake-token-123"
    assert tg.store_token("   ", base=tmp_path) is False
    summary = tg.status_summary(base=tmp_path)
    assert "fake-token-123" not in summary


# --- Switch trace + docs ---------------------------------------------------

def test_telegram_switch_traced():
    assert mainmod._DEFAULT_SWITCHES["telegram_text"] is False
    from gui import switches_info
    assert switches_info._DEFAULTS["telegram_text"] is False
    keys = {e["key"] for e in switches_info.SWITCHES}
    assert "telegram_text" in keys
    features = Path(BASE, "SWITCHES_AND_FEATURES.md").read_text(
        encoding="utf-8")
    assert "### Telegram text — default OFF" in features
    assert "Stage 5" in features and "S4" in features


def test_cli_telegram_status_is_read_only():
    """The CLI status command prints the gate and changes
    nothing on disk."""
    before = sorted(p.name for p in Path(BASE, "self").glob("*.json"))
    result = subprocess.run(
        [sys.executable, "main.py", "telegram", "status"],
        cwd=str(BASE), capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert "Telegram text" in result.stdout
    after = sorted(p.name for p in Path(BASE, "self").glob("*.json"))
    assert before == after
