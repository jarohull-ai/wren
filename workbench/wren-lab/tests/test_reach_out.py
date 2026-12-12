"""Reach out (V40.10, Gate 3): Wren contacting a person on
its own initiative. The switch is the gate, the recipient
rule is hard (allowlisted + trusted + exactly named, never
guessed, never a stranger), the trust ladder is the earning
rule, and every outbound message is one ledger entry + one
plain announcement. A declined reach-out is recorded with
its reason."""

import json

import pytest

from tools import action_ledger as ledger
from tools import message_delivery as md
from tools import permissions as perm
from tools import reach_out as ro
from tools import trust as trustmod
from tools.discord import save_allowlist


def _setup_base(tmp_path, trusted=True, allowlisted=True,
                channel_on=True, reach_out_on=True):
    """A tmp tree with Violet known by told name, trusted,
    and (optionally) on the Discord allowlist, with the
    switches file written. Returns the switches dict."""
    self_dir = tmp_path / "self"
    self_dir.mkdir(parents=True, exist_ok=True)
    book = {"people": {"Violet": {"name": "Violet"},
                       "Sam": {"name": "Sam"}}}
    (self_dir / "people.json").write_text(
        json.dumps(book), encoding="utf-8")
    if trusted:
        assert trustmod.add_trusted("Violet", base=tmp_path)
    if allowlisted:
        assert save_allowlist(
            {"guild": "test", "channel": "general",
             "channel_id": "1",
             "authors": {"owner": "Bunny", "trusted": ["Violet"],
                         "mod": []},
             "dms_allowed": False},
            base=tmp_path)
    switches = {"master": True, "automation": True,
                "reach_out": reach_out_on,
                "discord_text": channel_on,
                "telegram_text": False}
    (self_dir / "switches.json").write_text(
        json.dumps(switches), encoding="utf-8")
    return switches


def _action(recipient="Violet", words="hello", channel="discord"):
    return {"tool": "reach_out", "text": words,
            "target": recipient, "channel": channel}


def _earn_ladder(tmp_path, n=10):
    for _ in range(n):
        perm.reach_out_note_outcome(tmp_path, clean=True)


class _FakeBridge:
    """A bridge whose send either lands or refuses plainly."""

    def __init__(self, sent=True, reason=""):
        self.sent = sent
        self.reason = reason
        self.sent_texts = []

    def send_to_channel(self, text, switches=None):
        self.sent_texts.append(text)
        return {"sent": self.sent, "reason": self.reason}

    def send_to_chat(self, text, switches=None):
        self.sent_texts.append(text)
        return {"sent": self.sent, "reason": self.reason}


# --- The gate ------------------------------------------------------------


def test_reach_out_switch_off_asks(tmp_path):
    switches = _setup_base(tmp_path, reach_out_on=False)
    verdict = perm.resolve(_action(), switches=switches,
                           base=tmp_path, job_type="reach-out")
    assert verdict["verdict"] == "ask"
    assert "reach-out switch is OFF" in verdict["reason"]


def test_reach_out_unknown_recipient_asks_never_sends(tmp_path):
    switches = _setup_base(tmp_path)
    verdict = perm.resolve(_action("Zed"), switches=switches,
                           base=tmp_path, job_type="reach-out")
    assert verdict["verdict"] == "ask"
    assert "does not know" in verdict["reason"]


def test_reach_out_known_but_untrusted_asks(tmp_path):
    # Sam is in the people book but NOT on the trusted list.
    switches = _setup_base(tmp_path)
    verdict = perm.resolve(_action("Sam"), switches=switches,
                           base=tmp_path, job_type="reach-out")
    assert verdict["verdict"] == "ask"
    assert "not on the owner's trusted list" in verdict["reason"]


def test_reach_out_trusted_but_not_allowlisted_asks(tmp_path):
    switches = _setup_base(tmp_path, allowlisted=False)
    verdict = perm.resolve(_action(), switches=switches,
                           base=tmp_path, job_type="reach-out")
    assert verdict["verdict"] == "ask"
    assert "allowlist" in verdict["reason"]


def test_reach_out_channel_switch_off_asks(tmp_path):
    switches = _setup_base(tmp_path, channel_on=False)
    verdict = perm.resolve(_action(), switches=switches,
                           base=tmp_path, job_type="reach-out")
    assert verdict["verdict"] == "ask"
    assert "text switch is OFF" in verdict["reason"]


def test_reach_out_owner_is_not_a_recipient(tmp_path):
    switches = _setup_base(tmp_path)
    verdict = perm.resolve(_action("owner"), switches=switches,
                           base=tmp_path, job_type="reach-out")
    assert verdict["verdict"] == "ask"
    assert "not a reach-out recipient" in verdict["reason"]


def test_reach_out_ladder_not_earned_asks(tmp_path):
    switches = _setup_base(tmp_path)
    verdict = perm.resolve(_action(), switches=switches,
                           base=tmp_path, job_type="reach-out")
    assert verdict["verdict"] == "ask"
    assert "0 of 10" in verdict["reason"]


def test_reach_out_ladder_earned_allows(tmp_path):
    switches = _setup_base(tmp_path)
    _earn_ladder(tmp_path)
    verdict = perm.resolve(_action(), switches=switches,
                           base=tmp_path, job_type="reach-out")
    assert verdict["verdict"] == "allow"
    assert "Violet" in verdict["reason"]


def test_reach_out_money_never_auto_allows(tmp_path):
    switches = _setup_base(tmp_path)
    _earn_ladder(tmp_path)
    verdict = perm.resolve(
        _action(words="send Violet $20"), switches=switches,
        base=tmp_path, job_type="reach-out")
    assert verdict["verdict"] == "ask"
    assert "money" in verdict["reason"]


def test_reach_out_unattended_never_bypasses_recipient_rule(tmp_path):
    # Unattended ON must never send to an unlisted stranger.
    switches = _setup_base(tmp_path)
    switches["unattended"] = True
    verdict = perm.resolve(_action("Zed"), switches=switches,
                           base=tmp_path, job_type="reach-out")
    assert verdict["verdict"] == "ask"
    assert "does not know" in verdict["reason"]


def test_reach_out_trust_ladder_counts_and_resets(tmp_path):
    assert perm.reach_out_trust(tmp_path) == 0
    assert perm.reach_out_note_outcome(tmp_path, clean=True) == 1
    assert perm.reach_out_note_outcome(tmp_path, clean=True) == 2
    assert perm.reach_out_note_outcome(tmp_path, clean=False) == 0
    assert perm.reach_out_trust(tmp_path) == 0


# --- Propose / send / decline --------------------------------------------


def test_propose_reach_out_sends_when_allowed(tmp_path):
    switches = _setup_base(tmp_path)
    _earn_ladder(tmp_path)
    bridge = _FakeBridge(sent=True)
    result = ro.propose_reach_out(
        "Violet", "dinner is at 7", channel="discord",
        switches=switches, base=tmp_path, bridge=bridge)
    assert result["sent"] is True
    assert bridge.sent_texts == ["dinner is at 7"]
    assert "Violet" in result["announcement"]
    assert "dinner is at 7" in result["announcement"]
    rows = ledger.load(base=tmp_path)
    assert len(rows) == 1
    assert rows[0]["action"] == "reach out"
    assert rows[0]["said"] == "dinner is at 7"
    assert rows[0]["outcome"] == "ok"


def test_propose_reach_out_failed_send_is_never_claimed_sent(tmp_path):
    switches = _setup_base(tmp_path)
    _earn_ladder(tmp_path)
    bridge = _FakeBridge(sent=False,
                         reason="the transport is not live")
    result = ro.propose_reach_out(
        "Violet", "dinner is at 7", channel="discord",
        switches=switches, base=tmp_path, bridge=bridge)
    assert result["sent"] is False
    assert "not live" in result["reason"]
    assert "did not send" in result["announcement"]
    rows = ledger.load(base=tmp_path)
    assert len(rows) == 1
    assert rows[0]["outcome"] == "failed"
    # A failed send resets the ladder.
    assert perm.reach_out_trust(tmp_path) == 0


def test_propose_reach_out_asks_parks_on_review_list(tmp_path):
    switches = _setup_base(tmp_path)
    # Ladder not earned: the gate asks.
    result = ro.propose_reach_out(
        "Violet", "dinner is at 7", channel="discord",
        switches=switches, base=tmp_path,
        bridge=_FakeBridge())
    assert result["sent"] is False
    assert result["verdict"] == "ask"
    assert result["record"] is None
    entries = perm._load_review(tmp_path)["entries"]
    assert len(entries) == 1
    assert "Violet" in entries[0]["decision"]
    assert entries[0]["status"] == "open"


def test_decline_reach_out_recorded_with_reason(tmp_path):
    result = ro.decline_reach_out(
        "Violet", "dinner is at 7",
        "I do not trust the message enough to send it",
        base=tmp_path)
    assert "Violet" in result["announcement"]
    assert "do not trust" in result["announcement"]
    rows = ledger.load(base=tmp_path)
    assert len(rows) == 1
    assert rows[0]["action"] == "reach out (declined)"
    assert "do not trust" in rows[0]["did"]
    assert rows[0]["outcome"] == "declined"


def test_brushed_off_recipient_receives_nothing(tmp_path):
    switches = _setup_base(tmp_path)
    _earn_ladder(tmp_path)
    assert ro.mark_brushed_off("Violet", base=tmp_path)
    assert ro.is_brushed_off("Violet", base=tmp_path)
    bridge = _FakeBridge(sent=True)
    result = ro.propose_reach_out(
        "Violet", "dinner is at 7", channel="discord",
        switches=switches, base=tmp_path, bridge=bridge)
    assert result["sent"] is False
    assert result["brushed_off"] is True
    assert bridge.sent_texts == []
    assert ledger.load(base=tmp_path) == []


def test_reach_out_candidates_from_delivery_queue(tmp_path):
    _setup_base(tmp_path)
    md.store_message("Violet", "dinner is at 7", sender="Sam",
                     base=tmp_path)
    md.store_message("Zed", "hello there", sender="Sam",
                     base=tmp_path)
    md.store_message("the garden", "water the roses",
                     recipient_kind="task", base=tmp_path)
    cands = ro.reach_out_candidates(base=tmp_path)
    assert len(cands) == 1
    assert cands[0]["recipient"] == "Violet"
    assert cands[0]["words"] == "dinner is at 7"
    assert cands[0]["channel"] == "discord"
