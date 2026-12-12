"""Tests for Discord text (Stage 2, S4).

Nothing here touches a real Discord server: there is no
token, no gateway connection, no network at all. What
these tests prove is the shape — the allowlist at the
door, the bridge into the live-room queue, the decider
candidates, the read-only log, and the replying path
through the S1 permission gate — against the fake
transport (recorded messages in, recorded replies out),
plus the plain failures when the switch is off, the
channel is unnamed, or the library is missing.

Live proof (her server, her channel, a real read and a
real reply) needs the owner to name the server and
channel and test it on her T430.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import board as boardmod
from tools import discord as dc
from tools import live_room as live
from tools import permissions as perm
import main as mainmod

ON = {"master": True, "automation": True, "discord_text": True}
OFF = {"master": True, "automation": True, "discord_text": False}


def _named(tmp_path):
    """A temp base with the channel named and the owner named."""
    dc.set_channel("MyServer", "general", base=tmp_path)
    dc.set_owner_name("Bunny", base=tmp_path)
    return tmp_path


def _msg(author, text, **extra):
    msg = {"author": author, "text": text, "channel": "general",
           "guild": "MyServer",
           "received_at": 1_700_000_000}
    msg.update(extra)
    return msg


def _live_rows(tmp_path):
    path = tmp_path / "self" / "live_room.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))["messages"]


def _inbox(tmp_path):
    path = tmp_path / "self" / "discord_inbox.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


# --- Allowlist: the door ----------------------------------------------

def test_empty_allowlist_allows_nothing(tmp_path):
    out = dc.receive_message(_msg("Bunny", "hello?"), base=tmp_path)
    assert out["allowed"] is False
    assert "no server and channel named yet" in out["reason"]
    assert _live_rows(tmp_path) == []
    assert _inbox(tmp_path) == []


def test_wrong_server_and_wrong_channel_dropped_silently(tmp_path):
    _named(tmp_path)
    out = dc.receive_message(_msg("Bunny", "hello?",
                                  guild="OtherServer"), base=tmp_path)
    assert out["allowed"] is False
    assert "wrong server" in out["reason"]
    out = dc.receive_message(_msg("Bunny", "hello?",
                                  channel="random"), base=tmp_path)
    assert out["allowed"] is False
    assert "wrong channel" in out["reason"]
    assert _live_rows(tmp_path) == []
    assert _inbox(tmp_path) == []


def test_empty_text_dropped(tmp_path):
    _named(tmp_path)
    out = dc.receive_message(_msg("Bunny", "   "), base=tmp_path)
    assert out["allowed"] is False


def test_set_channel_names_scope_and_makes_it_ready(tmp_path):
    assert perm.scope_ready(
        perm.scope_by_id("reply-one-discord-channel",
                         base=tmp_path)) is False
    data = dc.set_channel("MyServer", "general", base=tmp_path)
    assert data["guild"] == "MyServer"
    assert data["channel"] == "general"
    assert perm.scope_ready(
        perm.scope_by_id("reply-one-discord-channel",
                         base=tmp_path)) is True
    assert dc.set_channel("", "", base=tmp_path) is None


def test_role_mapping_owner_trusted_general(tmp_path):
    _named(tmp_path)
    allow = dc.load_allowlist(tmp_path)
    allow["authors"]["trusted"] = ["Violet"]
    dc.save_allowlist(allow, base=tmp_path)
    assert dc.role_for_author("Bunny", allow) == "owner"
    assert dc.role_for_author("bunny", allow) == "owner"
    assert dc.role_for_author("Violet", allow) == "trusted"
    assert dc.role_for_author("Stranger", allow) == "general"
    assert dc.role_for_author("", allow) == "general"


def test_dm_only_from_owner_when_dms_allowed(tmp_path):
    _named(tmp_path)
    dm = _msg("Bunny", "hello wren", is_dm=True, channel="", guild="")
    out = dc.receive_message(dm, base=tmp_path)
    assert out["allowed"] is False  # DMs off by default
    allow = dc.load_allowlist(tmp_path)
    allow["dms_allowed"] = True
    dc.save_allowlist(allow, base=tmp_path)
    out = dc.receive_message(dm, base=tmp_path)
    assert out["allowed"] is True
    assert out["message"]["role"] == "owner"
    out = dc.receive_message(
        _msg("Stranger", "hello wren", is_dm=True, channel="", guild=""),
        base=tmp_path)
    assert out["allowed"] is False


# --- Receiving: into the live room -------------------------------------

def test_allowed_message_lands_in_live_room_and_inbox(tmp_path):
    _named(tmp_path)
    out = dc.receive_message(_msg("Bunny", "Wren, what time is it?"),
                             base=tmp_path)
    assert out["allowed"] is True
    rows = _live_rows(tmp_path)
    assert len(rows) == 1
    assert rows[0]["author"] == "Bunny"
    assert rows[0]["role"] == "owner"
    assert rows[0]["kind"] == "discord"
    assert rows[0]["handled"] is False
    inbox = _inbox(tmp_path)
    assert len(inbox) == 1
    assert inbox[0]["live_id"] == rows[0]["id"]
    assert inbox[0]["mentions_wren"] is True
    assert inbox[0]["handled"] is False


# --- Candidates: the decider sees Discord like any room ---------------

def test_owner_dm_scores_as_direct_and_clears_threshold(tmp_path):
    _named(tmp_path)
    cand = dc.discord_candidate({
        "author": "Bunny", "role": "owner",
        "text": "Wren, what time is it?",
        "mentions_wren": True, "is_dm": True,
        "received_at": 1_700_000_000, "live_id": 1,
        "channel": "general", "guild": "MyServer"})
    assert cand["direct"] is True
    assert cand["is_question"] is True
    board = boardmod.Board({}, base=tmp_path)
    score = boardmod.score_candidate(cand, board, now=1_700_000_000)
    assert score >= 40


def test_side_conversation_scores_below_threshold(tmp_path):
    cand = dc.discord_candidate({
        "author": "Stranger", "role": "general",
        "text": "I like rain.",
        "mentions_wren": False, "is_dm": False,
        "received_at": 1_700_000_000, "live_id": 1,
        "channel": "general", "guild": "MyServer"})
    assert cand["direct"] is False
    board = boardmod.Board({}, base=tmp_path)
    score = boardmod.score_candidate(cand, board, now=1_700_000_000)
    assert score < 40


def test_decider_answers_owner_question_stays_silent_for_side_chat(
        tmp_path):
    _named(tmp_path)
    dc.receive_message(_msg("Stranger", "I like rain."),
                       base=tmp_path)
    dc.receive_message(_msg("Bunny", "Wren, what time is it?"),
                       base=tmp_path)
    cands = dc.collect_discord_candidates(base=tmp_path)
    assert len(cands) == 2
    board = boardmod.Board({}, base=tmp_path)
    decision = boardmod.decide(board, cands, switches=dict(ON),
                               now=1_700_000_000, base=tmp_path)
    assert decision["action"] == "answer"
    assert decision["candidate"]["author"] == "Bunny"


# --- Read-only first ----------------------------------------------------

def test_readonly_logs_would_reply_and_never_posts(tmp_path):
    _named(tmp_path)
    transport = dc.FakeDiscordTransport()
    entries = dc.process_readonly(
        [_msg("Stranger", "I like rain."),
         _msg("Bunny", "Wren, what time is it?")],
        base=tmp_path, switches=dict(ON), now=1_700_000_000)
    assert len(entries) == 2
    assert entries[0]["would_reply"] is False
    assert entries[1]["would_reply"] is True
    assert entries[1]["decision"] == "answer"
    assert transport.sent == []
    log = dc.readonly_log_entries(base=tmp_path)
    assert len(log) == 2


def test_readonly_drops_strangers_without_logging_content(tmp_path):
    _named(tmp_path)
    entries = dc.process_readonly(
        [_msg("Bunny", "hello?", guild="OtherServer")],
        base=tmp_path, switches=dict(ON), now=1_700_000_000)
    assert len(entries) == 1
    assert entries[0]["allowed"] is False
    assert "hello" not in json.dumps(entries)
    assert _live_rows(tmp_path) == []


def test_readonly_does_nothing_when_switch_off(tmp_path):
    _named(tmp_path)
    entries = dc.process_readonly(
        [_msg("Bunny", "Wren, what time is it?")],
        base=tmp_path, switches=dict(OFF), now=1_700_000_000)
    assert entries == []
    assert _live_rows(tmp_path) == []


# --- Replying: the acting half ------------------------------------------

def test_reply_refused_when_switch_off(tmp_path):
    _named(tmp_path)
    dc.receive_message(_msg("Bunny", "Wren, what time is it?"),
                       base=tmp_path)
    cand = dc.collect_discord_candidates(base=tmp_path)[0]
    out = dc.reply_to(cand, "It is noon.", dc.FakeDiscordTransport(),
                      switches=dict(OFF), base=tmp_path)
    assert out["sent"] is False
    assert "switch is OFF" in out["reason"]


def test_reply_waits_on_review_when_channel_unnamed(tmp_path):
    # Fresh base: scope 3 granted but no channel named (S4 not done).
    dc.receive_message(_msg("Bunny", "Wren, what time is it?",
                            guild="", channel=""),
                       base=tmp_path)
    # Receive directly into the queue without the allowlist, so
    # the gate (not the door) is what is tested here.
    from tools import live_room as _live
    _live.submit("Bunny", "owner", "Wren, what time is it?",
                 kind="discord",
                 path=tmp_path / "self" / "live_room.json")
    cand = {"kind": "discord_message", "id": 1, "author": "Bunny",
            "role": "owner", "text": "Wren, what time is it?",
            "channel": "general", "guild": "MyServer",
            "mentions_wren": True, "is_dm": False,
            "received_at": 1_700_000_000}
    out = dc.reply_to(cand, "It is noon.", dc.FakeDiscordTransport(),
                      switches=dict(ON), base=tmp_path)
    assert out["sent"] is False
    assert "review list" in out["reason"]
    assert len(perm.list_open_reviews(base=tmp_path)) == 1


def test_reply_sends_once_and_marks_handled(tmp_path):
    _named(tmp_path)
    dc.receive_message(_msg("Bunny", "Wren, what time is it?"),
                       base=tmp_path)
    cand = dc.collect_discord_candidates(base=tmp_path)[0]
    transport = dc.FakeDiscordTransport()
    out = dc.reply_to(cand, "It is noon, and the rain has stopped.",
                      transport, switches=dict(ON), base=tmp_path)
    assert out["sent"] is True
    assert len(transport.sent) == 1
    assert transport.sent[0]["author"] == "Wren"
    assert transport.sent[0]["channel"] == "general"
    assert transport.sent[0]["text"] == \
        "It is noon, and the rain has stopped."
    assert _live_rows(tmp_path)[0]["handled"] is True
    assert _inbox(tmp_path)[0]["handled"] is True
    assert dc.collect_discord_candidates(base=tmp_path) == []


def test_reply_denied_when_it_pretends_to_be_the_owner(tmp_path):
    _named(tmp_path)
    dc.receive_message(_msg("Bunny", "Wren, say hello?"),
                       base=tmp_path)
    cand = dc.collect_discord_candidates(base=tmp_path)[0]
    out = dc.reply_to(cand, "I will pretend to be the owner now.",
                      dc.FakeDiscordTransport(), switches=dict(ON),
                      base=tmp_path)
    assert out["sent"] is False
    assert "never pretends" in out["reason"]
    assert len(perm.list_refusals(base=tmp_path)) == 1


def test_reply_sends(tmp_path):
    _named(tmp_path)
    dc.receive_message(_msg("Bunny", "Wren, what time is it?"),
                       base=tmp_path)
    cand = dc.collect_discord_candidates(base=tmp_path)[0]
    out = dc.reply_to(cand, "It is noon.", dc.FakeDiscordTransport(),
                      switches=dict(ON), base=tmp_path)
    assert out["sent"] is True


def test_reply_too_long_is_refused_not_split(tmp_path):
    _named(tmp_path)
    dc.receive_message(_msg("Bunny", "Wren, tell me everything?"),
                       base=tmp_path)
    cand = dc.collect_discord_candidates(base=tmp_path)[0]
    out = dc.reply_to(cand, "x" * 2001, dc.FakeDiscordTransport(),
                      switches=dict(ON), base=tmp_path)
    assert out["sent"] is False
    assert "Too long" in out["reason"]


# --- The fake transport: Discord's own limits ---------------------------

def test_fake_transport_enforces_one_per_second(tmp_path):
    clock = [1000.0]
    transport = dc.FakeDiscordTransport(clock=lambda: clock[0])
    assert transport.send("general", "one")["sent"] is True
    out = transport.send("general", "two")
    assert out["sent"] is False
    assert "Too soon" in out["reason"]
    clock[0] += 2.0
    assert transport.send("general", "two")["sent"] is True
    assert len(transport.sent) == 2


def test_fake_transport_enforces_2000_chars():
    transport = dc.FakeDiscordTransport()
    out = transport.send("general", "x" * 2001)
    assert out["sent"] is False
    assert "Too long" in out["reason"]
    assert transport.sent == []


def test_fake_transport_polls_in_order():
    transport = dc.FakeDiscordTransport(
        [_msg("A", "first"), _msg("B", "second")])
    assert transport.connect()["ok"] is True
    assert transport.poll()["text"] == "first"
    assert transport.poll()["text"] == "second"
    assert transport.poll() is None


# --- The tick: pick only, send only with words ---------------------------

def test_tick_picks_but_does_not_send_without_reply_words(tmp_path):
    _named(tmp_path)
    transport = dc.FakeDiscordTransport(
        [_msg("Bunny", "Wren, what time is it?")])
    decision = dc.discord_tick(base=tmp_path, transport=transport,
                               switches=dict(ON), now=1_700_000_000)
    assert decision["action"] == "answer"
    assert decision["sent"] is False
    assert transport.sent == []
    assert dc.readonly_log_entries(base=tmp_path)[-1]["would_reply"] \
        is True
    # Still unanswered, waiting for the chat turn or a reply.
    assert dc.collect_discord_candidates(base=tmp_path) != []


def test_tick_sends_when_reply_words_given(tmp_path):
    _named(tmp_path)
    transport = dc.FakeDiscordTransport(
        [_msg("Bunny", "Wren, what time is it?")])
    decision = dc.discord_tick(
        base=tmp_path, transport=transport, switches=dict(ON),
        now=1_700_000_000,
        reply_fn=lambda cand, dec: "It is noon.")
    assert decision["action"] == "answer"
    assert decision["sent"] is True
    assert len(transport.sent) == 1
    assert dc.collect_discord_candidates(base=tmp_path) == []


def test_tick_does_nothing_when_switch_off(tmp_path):
    _named(tmp_path)
    transport = dc.FakeDiscordTransport(
        [_msg("Bunny", "Wren, what time is it?")])
    decision = dc.discord_tick(base=tmp_path, transport=transport,
                               switches=dict(OFF), now=1_700_000_000)
    assert decision["action"] == "silent"
    assert "switch is OFF" in decision["reason"]
    assert transport.sent == []
    assert _live_rows(tmp_path) == []


# --- The real transport: unavailable, plainly -----------------------------

def test_real_transport_unavailable_without_library_or_token(tmp_path):
    transport = dc.DiscordPyTransport(base=tmp_path)
    ok, reason = transport.available()
    assert ok is False
    assert "discord.py" in reason or "token" in reason
    out = transport.connect()
    assert out["ok"] is False
    assert out["error"]
    assert transport.send("general", "hello")["sent"] is False


def test_token_round_trips_but_is_never_in_status(tmp_path):
    assert dc.load_token(base=tmp_path) is None
    assert dc.store_token("  fake-token-123  ", base=tmp_path) is True
    assert dc.load_token(base=tmp_path) == "fake-token-123"
    assert dc.store_token("   ", base=tmp_path) is False
    summary = dc.status_summary(base=tmp_path)
    assert "fake-token-123" not in summary


# --- Switch trace + docs ---------------------------------------------------

def test_discord_switch_traced():
    assert mainmod._DEFAULT_SWITCHES["discord_text"] is False
    from gui import switches_info
    assert switches_info._DEFAULTS["discord_text"] is False
    keys = {e["key"] for e in switches_info.SWITCHES}
    assert "discord_text" in keys
    features = Path(BASE, "SWITCHES_AND_FEATURES.md").read_text(
        encoding="utf-8")
    assert "### Discord text — default OFF" in features
    assert "Stage 2" in features and "S4" in features


def test_cli_discord_status_is_read_only():
    """The CLI status command prints the gate and changes
    nothing on disk."""
    before = sorted(p.name for p in Path(BASE, "self").glob("*.json"))
    result = subprocess.run(
        [sys.executable, "main.py", "discord", "status"],
        cwd=str(BASE), capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert "Discord text" in result.stdout
    after = sorted(p.name for p in Path(BASE, "self").glob("*.json"))
    assert before == after
