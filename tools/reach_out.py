"""Reach out (V40.10, Gate 3): Wren contacting a person on
its own initiative — the social half of initiative.

The gate is the reach_out switch (default OFF) + the hard
recipient rule in tools/permissions.py (allowlisted + trusted
+ exactly named, never guessed, never a stranger) + the trust
ladder (10 clean runs). This module is the executor: propose
a reach-out, send it through the named channel when the gate
allows, record every outbound message in the action ledger
with a plain announcement, and record declined reach-outs
with their reason — so "why didn't you message Violet?" has
an answer.

The send paths are the existing channel bridges
(tools/discord.py / tools/telegram.py RoomBridge
send_to_channel / send_to_chat) — they refuse plainly when
no channel is named, the switch is off, or the transport is
not live, so a reach-out that cannot actually send is never
claimed as sent. The live-gateway proof is device-gated to
Bunny's T430 (the bridges prove against the fake transport
only on this box).

One idea -> one message: a second message to the same
person needs a new idea, not a repeat of the old one. A
brushed-off recipient ("don't message Violet on your own")
receives nothing further — the self-access brush-off
pattern, per person. A stranger's ask is never forwarded as
Wren's own initiative: reach-out is only for Wren's OWN
ideas or owner-approved deliveries.

Never raises: every function returns a plain dict (or a
list) instead of raising.
"""

import time

from tools import action_ledger as _ledger


def _norm(name):
    return str(name or "").strip().lower()


def _announce(line):
    return " ".join(str(line or "").split())


def propose_reach_out(recipient, words, channel=None,
                      switches=None, base=None, bridge=None):
    """Propose one reach-out: Wren messaging ``recipient``
    with ``words`` through ``channel`` ("discord" or
    "telegram"). The gate decides (permissions.resolve,
    job_type "reach-out"); an allow sends through the
    channel bridge and records one action-ledger entry +
    one plain announcement; an ask parks the proposal on
    the review list and records it in self-changes; a
    brushed-off recipient is never proposed again. Returns
    {"sent", "verdict", "reason", "announcement",
    "brushed_off", "record"}. Never raises."""
    try:
        recipient = " ".join(str(recipient or "").split()).strip()
        words = " ".join(str(words or "").split()).strip()
        channel = (channel or "").strip().lower()
        if not recipient or not words:
            return {"sent": False, "verdict": "ask",
                    "reason": "No recipient or no message — "
                              "nothing was sent.",
                    "announcement": "", "brushed_off": False,
                    "record": None}
        if channel not in ("discord", "telegram"):
            channel = ""
        # A brushed-off recipient is never proposed again.
        try:
            from tools import self_access as _sa
            if _sa.is_brushed_off("reach_out", recipient,
                                  base=base):
                return {"sent": False, "verdict": "ask",
                        "reason": ("You said not to message %s "
                                   "on Wren's own — that stands."
                                   % recipient),
                        "announcement": "", "brushed_off": True,
                        "record": None}
        except Exception:
            pass
        from tools import permissions as _perm
        action = {"tool": "reach_out", "text": words,
                  "target": recipient, "channel": channel}
        verdict = _perm.resolve(action, switches=switches,
                                base=base, job_type="reach-out")
        if verdict.get("verdict") != "allow":
            # Park it on the review list (the owner's yes)
            # and record the proposal, with the reason.
            try:
                _perm.add_review(
                    "Should Wren message %s: %s"
                    % (recipient, words),
                    did_instead="Nothing sent — it waits.",
                    needs="Your yes to message %s."
                          % recipient,
                    level=verdict.get("level") or "ASK",
                    action=action, base=base)
            except Exception:
                pass
            try:
                from tools import self_access as _sa
                _sa.record_change(
                    "reach_out",
                    "Message %s: %s" % (recipient, words),
                    "I would like to message %s: %s"
                    % (recipient, words),
                    base=base, status="proposed")
            except Exception:
                pass
            return {"sent": False,
                    "verdict": verdict.get("verdict") or "ask",
                    "reason": verdict.get("reason") or "",
                    "announcement": "", "brushed_off": False,
                    "record": None}
        # Allowed: send through the channel bridge. The
        # bridge refuses plainly when the transport is not
        # live — a refused send is never claimed as sent.
        sent, send_reason = _send_through_channel(
            recipient, words, channel, switches, base,
            bridge=bridge)
        if not sent:
            try:
                _perm.reach_out_note_outcome(base, clean=False)
            except Exception:
                pass
            record = _ledger.record(
                base=base, action="reach out",
                said="", did=("Tried to message %s through %s "
                              "and it did not send: %s"
                              % (recipient, channel or "a channel",
                                 send_reason)),
                for_whom=recipient, context=words,
                source="own", outcome="failed")
            return {"sent": False, "verdict": "allow",
                    "reason": send_reason,
                    "announcement": _announce(
                        "I tried to message %s and it did not "
                        "send: %s" % (recipient, send_reason)),
                    "brushed_off": False, "record": record}
        try:
            _perm.reach_out_note_outcome(base, clean=True)
        except Exception:
            pass
        record = _ledger.record(
            base=base, action="reach out",
            said=words, did=("Messaged %s through %s"
                             % (recipient, channel or "a channel")),
            for_whom=recipient, context=words,
            source="own", outcome="ok")
        line = "I messaged %s: %s" % (recipient, words)
        return {"sent": True, "verdict": "allow",
                "reason": verdict.get("reason") or "",
                "announcement": _announce(line),
                "brushed_off": False, "record": record}
    except Exception as exc:
        return {"sent": False, "verdict": "ask",
                "reason": ("The reach-out could not be proposed: "
                           "%s" % exc),
                "announcement": "", "brushed_off": False,
                "record": None}


def _send_through_channel(recipient, words, channel, switches,
                          base=None, bridge=None):
    """Send ``words`` to ``recipient`` through the named
    channel's bridge. Returns (sent, reason). The bridge is
    injected for tests (a fake transport); otherwise a live
    RoomBridge is built for the channel. Never raises."""
    try:
        if not channel:
            return (False, "No channel named — Wren only "
                    "reaches out through a channel it was put "
                    "in (Discord or Telegram).")
        if bridge is None:
            try:
                if channel == "discord":
                    from tools import discord as _dmod
                    bridge = _dmod.RoomBridge(base=base)
                else:
                    from tools import telegram as _tmod
                    bridge = _tmod.RoomBridge(base=base)
            except Exception as exc:
                return (False, "The %s bridge could not be "
                        "built: %s" % (channel, exc))
        try:
            if channel == "discord":
                result = bridge.send_to_channel(words,
                                                switches=switches)
            else:
                result = bridge.send_to_chat(words,
                                             switches=switches)
        except Exception as exc:
            return (False, "The %s send failed: %s"
                    % (channel, exc))
        if isinstance(result, dict) and result.get("sent"):
            return (True, result.get("reason") or "")
        reason = ""
        if isinstance(result, dict):
            reason = str(result.get("reason") or "").strip()
        return (False, reason or ("The %s send did not go "
                                  "through." % channel))
    except Exception as exc:
        return (False, "The send could not run: %s" % exc)


def decline_reach_out(recipient, words, reason, base=None):
    """Record a reach-out Wren decided NOT to make, with its
    reason — the same as the delivery policy, so "why didn't
    you message Violet?" has an answer. One action-ledger
    entry (action "reach out (declined)") + a plain
    announcement line. Returns {"announcement", "record"}.
    Never raises."""
    try:
        recipient = " ".join(str(recipient or "").split()).strip()
        words = " ".join(str(words or "").split()).strip()
        reason = " ".join(str(reason or "").split()).strip() \
            or "Wren decided not to reach out."
        record = _ledger.record(
            base=base, action="reach out (declined)",
            said="", did=("Decided not to message %s: %s"
                          % (recipient, reason)),
            for_whom=recipient, context=words,
            source="own", outcome="declined")
        line = _announce(
            "I decided not to message %s: %s"
            % (recipient, reason))
        return {"announcement": line, "record": record}
    except Exception:
        return {"announcement": "", "record": None}


def mark_brushed_off(recipient, base=None):
    """The owner said "don't message X on your own": that
    recipient is blocked — a brushed-off recipient receives
    nothing further. Returns True when recorded. Never
    raises."""
    try:
        from tools import self_access as _sa
        return bool(_sa.mark_brushed_off("reach_out",
                                         recipient, base=base))
    except Exception:
        return False


def is_brushed_off(recipient, base=None):
    """True when the owner blocked reach-outs to this
    recipient. Never raises."""
    try:
        from tools import self_access as _sa
        return bool(_sa.is_brushed_off("reach_out", recipient,
                                       base=base))
    except Exception:
        return False


def reach_out_candidates(base=None, owner_names=None):
    """Triggers from the delivery queue (V40.10, Gate 3):
    pending messages whose recipient passes the hard
    recipient rule — trusted, allowlisted, exactly named —
    so Wren can propose reaching out to them. Oldest first,
    one candidate per message: {"recipient", "words",
    "channel", "entry_id", "sender"}. A pending message for
    someone else, an untrusted sender, or a stranger is
    never a candidate. Never raises."""
    try:
        from tools import message_delivery as _md
        from tools import permissions as _perm
        out = []
        for row in _md.pending_all(base):
            if row.get("recipient_kind") != "person":
                continue
            recipient = (row.get("recipient") or "").strip()
            words = (row.get("words") or "").strip()
            if not recipient or not words:
                continue
            ok, _reason, channel = \
                _perm._reach_out_recipient_check(
                    recipient, "",
                    _switches_for_check(base), base)
            if not ok:
                continue
            out.append({"recipient": recipient, "words": words,
                        "channel": channel or "",
                        "entry_id": row.get("id"),
                        "sender": (row.get("sender") or "")
                        .strip() or "someone"})
        return out
    except Exception:
        return []


def _switches_for_check(base=None):
    """The live switches, for the recipient check in
    reach_out_candidates. Never raises; {} when unreadable
    (the check then fails closed — nothing is a candidate
    without its channel switch on)."""
    try:
        from pathlib import Path
        from tools import steps_engine as _se
        path = None
        if base is not None:
            path = Path(base) / "self" / "switches.json"
        return _se.load_switches(path) or {}
    except Exception:
        return {}
