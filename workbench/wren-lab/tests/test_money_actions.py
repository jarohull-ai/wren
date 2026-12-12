"""The money door (V40.10 — the real-companion rule): Wren
CAN move money when Bunny asks, through the money_actions
switch and a door that verifies amount + destination +
account deterministically BEFORE acting. Money is never
guessed below 99% confidence — anything missing or
ambiguous means Wren asks for exactly that. Every money
action is one ledger entry + one plain announcement. Money
is never moved on Wren's own initiative, and Wren never
edits its own code."""

from decimal import Decimal

from tools import action_ledger as ledger
from tools import money_actions as money
from tools import permissions as perm


def _switches(**kw):
    sw = {"master": True, "automation": True,
          "money_actions": True}
    sw.update(kw)
    return sw


def _action(text, target=None, tool="money", job_type="plan"):
    action = {"tool": tool, "text": text}
    if target is not None:
        action["target"] = target
    return action


# --- parsing: certain only when all three are exact ---------------------


def test_parse_certain_when_all_three_exact():
    parsed = money.parse_money_request(
        "pay Violet $20 from checking")
    assert parsed["certain"] is True
    assert parsed["amount"] == Decimal("20.00")
    assert parsed["amount_text"] == "$20.00"
    assert parsed["destination"] == "Violet"
    assert parsed["account"] == "checking"
    assert parsed["missing"] == []


def test_parse_uncertain_names_what_is_missing():
    parsed = money.parse_money_request("pay Violet $20")
    assert parsed["certain"] is False
    assert "the account" in " ".join(parsed["missing"])
    parsed = money.parse_money_request("pay her $20 from checking")
    assert parsed["certain"] is False
    assert "the destination" in " ".join(parsed["missing"])
    parsed = money.parse_money_request(
        "pay Violet from checking")
    assert parsed["certain"] is False
    assert "the amount" in " ".join(parsed["missing"])
    parsed = money.parse_money_request(
        "pay Violet $20 or $30 from checking")
    assert parsed["certain"] is False
    assert "the amount" in " ".join(parsed["missing"])


def test_parse_amount_must_be_exact():
    parsed = money.parse_money_request(
        "send $1,200.50 to Violet from savings")
    assert parsed["certain"] is True
    assert parsed["amount"] == Decimal("1200.50")


# --- the door ------------------------------------------------------------


def test_door_allows_verified_owner_asked_action(tmp_path):
    verdict = perm.resolve(
        _action("pay Violet $20 from checking"),
        switches=_switches(), base=tmp_path, job_type="plan")
    assert verdict["verdict"] == "allow"
    assert "Verified" in verdict["reason"]
    assert "$20.00" in verdict["reason"]
    assert "Violet" in verdict["reason"]
    assert "checking" in verdict["reason"]


def test_door_switch_off_refuses(tmp_path):
    verdict = perm.resolve(
        _action("pay Violet $20 from checking"),
        switches=_switches(money_actions=False),
        base=tmp_path, job_type="plan")
    assert verdict["verdict"] == "ask"
    assert "money actions switch is OFF" in verdict["reason"]


def test_door_uncertain_asks_naming_what_is_missing(tmp_path):
    verdict = perm.resolve(
        _action("pay Violet $20"),
        switches=_switches(), base=tmp_path, job_type="plan")
    assert verdict["verdict"] == "ask"
    assert "the account" in verdict["reason"]
    verdict = perm.resolve(
        _action("pay her $20 from checking"),
        switches=_switches(), base=tmp_path, job_type="plan")
    assert verdict["verdict"] == "ask"
    assert "the destination" in verdict["reason"]


def test_door_never_on_initiative_or_reach_out(tmp_path):
    for job in ("initiative", "reach-out"):
        verdict = perm.resolve(
            _action("pay Violet $20 from checking"),
            switches=_switches(), base=tmp_path, job_type=job)
        # The initiative / reach-out gate answers first (its
        # switch is off here) — either way the verdict is ask
        # and no money moves on Wren's own.
        assert verdict["verdict"] == "ask"
    # The money door itself refuses initiative jobs too,
    # with the money reason.
    for job in ("initiative", "reach-out"):
        door = money.verify_money_action(
            _action("pay Violet $20 from checking"),
            switches=_switches(), base=tmp_path, job_type=job)
        assert door["ok"] is False
        assert "own initiative" in door["reason"]


def test_door_unattended_never_bypasses_verification(tmp_path):
    # Unattended ON must never move unverified money.
    verdict = perm.resolve(
        _action("pay Violet $20"),
        switches=_switches(unattended=True),
        base=tmp_path, job_type="plan")
    assert verdict["verdict"] == "ask"
    assert "the account" in verdict["reason"]


def test_door_never_a_code_write(tmp_path):
    verdict = perm.resolve(
        {"tool": "money",
         "text": "pay Violet $20 from checking and write tools/x.py",
         "target": "tools/x.py"},
        switches=_switches(), base=tmp_path, job_type="plan")
    assert verdict["verdict"] == "ask"


def test_send_me_the_file_is_not_a_money_action(tmp_path):
    # No amount: not a money action — the ordinary costly
    # path asks, exactly as before (not the money door).
    verdict = perm.resolve(
        _action("send me the file", tool="send"),
        switches=_switches(), base=tmp_path, job_type="plan")
    assert verdict["verdict"] == "ask"
    assert "money" not in verdict["reason"].lower() \
        or "cost" in verdict["reason"].lower()


# --- record: one ledger entry + one plain announcement -------------------


def test_record_money_action_ledger_and_announcement(tmp_path):
    result = money.record_money_action(
        _action("pay Violet $20 from checking"),
        outcome="ok", base=tmp_path)
    assert "I moved $20.00 to Violet from checking." == \
        result["announcement"]
    rows = ledger.load(base=tmp_path)
    assert len(rows) == 1
    assert rows[0]["action"] == "money action"
    assert rows[0]["for_whom"] == "Violet"
    assert rows[0]["outcome"] == "ok"
    assert "$20.00" in rows[0]["did"]


def test_record_refused_money_action(tmp_path):
    result = money.record_money_action(
        _action("pay Violet $20"),
        outcome="refused", base=tmp_path)
    assert "did not move any money" in result["announcement"]
    rows = ledger.load(base=tmp_path)
    assert len(rows) == 1
    assert rows[0]["outcome"] == "refused"
