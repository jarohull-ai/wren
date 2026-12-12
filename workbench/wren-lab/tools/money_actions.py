"""The money door (V40.10 — the real-companion rule).

Bunny (Dec 7 ~23:22 CST): Wren CAN do anything if Bunny
asks — including control money and financial stuff, buy,
post, send, log in, delete. A real companion. This
supersedes the old safe-first default ("never touches buy /
post / send / log in / delete / move money") — that was the
DEFAULT, not the limit. The switch is the gate; Bunny's
asking is the authorization.

The protections STAY:
- The money_actions switch (default OFF, owner-only) is the
  gate. Off means no money is ever touched.
- The door verifies amount, destination, and account
  DETERMINISTICALLY, before acting — never guessed. Money
  is never guessed below 99% confidence: the amount must
  parse exactly from the owner's words, the destination
  must be exactly named (never a pronoun, never inferred),
  and the account must be exactly named. Anything missing
  or ambiguous means Wren ASKS for the missing piece
  instead of acting — the reason names exactly what is
  missing.
- Every money action is one action-ledger entry + one plain
  announcement to the owner, before or right after it runs.
- Wren never edits its own code — a money action that is
  also a code write is refused.
- Money is NEVER moved on Wren's own initiative: the
  trigger is Bunny asking. The initiative and reach-out
  gates already refuse money on their own; this door
  refuses it too (job_type "initiative" / "reach-out"
  never passes).

There is no payment executor in this tree (no bank API, no
Cash App API — and Bunny's Cash App account/routing numbers
are never used, entered, or recorded). This module is the
DOOR + RECORD layer: it verifies and records, and the
execution itself runs through an existing channel (a
do-channel / app-control step) only after the door passes.
A money action that cannot be executed honestly is refused
plainly, never faked.

Never raises: every function returns a plain dict instead
of raising.
"""

import re

from tools import action_ledger as _ledger

_AMOUNT_RE = re.compile(
    r"\$?\s*(\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+\.\d{1,2})"
    r"\s*(?:dollars?|usd)?\b", re.I)

_PRONOUNS = frozenset([
    "her", "him", "them", "it", "they", "he", "she", "you",
    "me", "us", "someone", "somebody", "anyone", "anybody",
    "everyone", "everybody", "that", "this", "there",
])

_ACCOUNT_WORDS = (
    r"(?:from|using|out\s+of|via|with|on)\s+(?:my\s+)?"
    r"([A-Za-z][A-Za-z0-9 '\-]*)")

_ACCOUNT_KIND_WORDS = (
    "account", "checking", "savings", "bank", "card",
    "cash app", "paypal", "balance")


def _norm(text):
    return " ".join(str(text or "").split())


def _find_amounts(text):
    """Every parseable amount in the text, as Decimals.
    Never raises."""
    try:
        from tools import finance as _fin
        out = []
        for match in _AMOUNT_RE.finditer(text or ""):
            amount = _fin.parse_money(match.group(1))
            if amount is not None and amount > 0:
                out.append(amount)
        return out
    except Exception:
        return []


def _find_destination(text, target=None):
    """The destination, exactly named — or None. The
    caller's target wins (it is the exact naming); else the
    name after "pay" / "send ... to" / "to" in the text.
    A pronoun, or no name at all, is not a destination —
    that is a guess, and the door never guesses. Never
    raises."""
    try:
        if target and _norm(target):
            name = _norm(target)
            if name.lower() not in _PRONOUNS:
                return name
            return None
        low = " " + (text or "").lower() + " "
        for pat in (r"\bpay\s+([A-Za-z][A-Za-z\-']*(?:\s+[A-Za-z][A-Za-z\-']*){0,2})",
                    r"\bsend\s+(?:\$?[\d,]+(?:\.\d{1,2})?\s*(?:dollars?|usd)?\s+)?to\s+([A-Za-z][A-Za-z\-']*(?:\s+[A-Za-z][A-Za-z\-']*){0,2})",
                    r"\bto\s+([A-Z][A-Za-z\-']*(?:\s+[A-Z][A-Za-z\-']*){0,2})"):
            match = re.search(pat, text or "")
            if match:
                name = _norm(match.group(1))
                # A trailing amount or verb is not part of a
                # name ("Violet 20", "Violet from checking").
                name = re.split(
                    r"\s+(?:from|using|\$|\d)", name)[0].strip()
                if name and name.lower() not in _PRONOUNS:
                    return name
        return None
    except Exception:
        return None


def _find_account(text):
    """The account, exactly named — or None. The name after
    "from" / "using" / "out of" / "via" / "with" / "on" in
    the text ("from checking", "using my bank account").
    The name must say what KIND of account it is (checking,
    savings, bank, card, Cash App, PayPal, balance) — a
    merchant ("from Amazon") is not an account, and the door
    never guesses one. No name means no account — the door
    asks instead of guessing. Never raises."""
    try:
        match = re.search(_ACCOUNT_WORDS, text or "", re.I)
        if not match:
            return None
        name = _norm(match.group(1))
        # Cut a trailing verb, amount, or "and ..." off the
        # account name.
        name = re.split(r"\s+(?:and|to|for|pay|send|\$|\d)",
                        name)[0].strip()
        if not name or name.lower() in _PRONOUNS:
            return None
        low = " " + name.lower() + " "
        if not any(kind in low for kind in _ACCOUNT_KIND_WORDS):
            return None
        return name
    except Exception:
        return None


def parse_money_request(text, target=None):
    """Parse an owner's money ask into its verified parts.
    Returns {"amount", "amount_text", "destination",
    "account", "certain", "missing", "reason"}: certain is
    True only when the amount parses exactly (one amount,
    no ambiguity), the destination is exactly named, and
    the account is exactly named. ``missing`` names what is
    not certain, so Wren can ask for exactly that. Never
    raises."""
    try:
        text = _norm(text)
        amounts = _find_amounts(text)
        destination = _find_destination(text, target)
        account = _find_account(text)
        missing = []
        amount = None
        if not amounts:
            missing.append("the amount — how much?")
        elif len(set(amounts)) > 1:
            missing.append("the amount — more than one "
                           "amount is named, which one?")
        else:
            amount = amounts[0]
        if not destination:
            missing.append("the destination — who or where "
                           "does it go to?")
        if not account:
            missing.append("the account — which account does "
                           "it come from?")
        if missing:
            return {"amount": amount,
                    "amount_text": str(amount) if amount else "",
                    "destination": destination, "account": account,
                    "certain": False, "missing": missing,
                    "reason": ("I am not sure about %s — I will "
                               "not guess money, so tell me "
                               "exactly and I will do it."
                               % ", ".join(missing))}
        from tools import finance as _fin
        return {"amount": amount,
                "amount_text": _fin.fmt_money(amount),
                "destination": destination, "account": account,
                "certain": True, "missing": [],
                "reason": ""}
    except Exception:
        return {"amount": None, "amount_text": "",
                "destination": None, "account": None,
                "certain": False, "missing": ["the amount"],
                "reason": "I could not read that money ask — "
                          "tell me the amount, the destination, "
                          "and the account exactly."}


def _looks_like_money_action(action):
    """True when the action is a money action at all: a money
    tool, or a money verb with a parseable amount in the
    text. "Send me the file" has no amount — it is not a
    money action and falls through to the ordinary costly
    path. Never raises."""
    try:
        action = action or {}
        tool = ((action.get("tool") or "").strip().lower())
        if tool in ("money", "payment", "purchase", "buy"):
            return True
        text = (action.get("text") or "")
        if not _find_amounts(text):
            return False
        low = " " + text.lower() + " "
        return any(w in low for w in (
            " pay ", "pay ", " send ", " transfer ", " buy ",
            " spend ", " charge ", " move ", " wire "))
    except Exception:
        return False


def verify_money_action(action, switches=None, base=None,
                        job_type=None):
    """The money door: verify a money action BEFORE it runs.
    Returns {"ok", "reason", "details"} — ok True only when
    every protection holds: master on, money_actions switch
    on, owner-asked only (never initiative / reach-out),
    never a code write, and the amount + destination +
    account all certain. A not-ok reason names exactly what
    is missing, so Wren asks for that. Never raises."""
    try:
        action = action or {}
        switches = switches or {}
        if not switches.get("master", True):
            return {"ok": False,
                    "reason": "Master switch is OFF — nothing "
                              "runs.", "details": {}}
        if not switches.get("money_actions", False):
            return {"ok": False,
                    "reason": ("The money actions switch is OFF "
                               "— no money is ever touched until "
                               "you turn it on in the Switches "
                               "tab."),
                    "details": {}}
        if (job_type or "") in ("initiative", "reach-out"):
            return {"ok": False,
                    "reason": ("Money is never moved on Wren's "
                               "own initiative — it only ever "
                               "happens when you ask."),
                    "details": {}}
        from tools import permissions as _perm
        if _perm._is_own_code_write(action):
            return {"ok": False,
                    "reason": ("Wren never edits its own code — "
                               "a money action cannot be a code "
                               "write."),
                    "details": {}}
        parsed = parse_money_request(
            action.get("text") or "",
            target=action.get("target"))
        if not parsed.get("certain"):
            return {"ok": False,
                    "reason": parsed.get("reason") or "",
                    "details": parsed}
        return {"ok": True,
                "reason": ("Verified: %s to %s from %s."
                           % (parsed.get("amount_text"),
                              parsed.get("destination"),
                              parsed.get("account"))),
                "details": parsed}
    except Exception:
        return {"ok": False,
                "reason": ("The money door could not be read — "
                           "nothing was done."),
                "details": {}}


def record_money_action(action, outcome="ok", base=None):
    """One action-ledger entry + one plain announcement for
    a money action that ran (or was refused). Returns
    {"announcement", "record"}. The announcement names the
    verified amount, destination, and account — never a
    guess. Never raises."""
    try:
        action = action or {}
        parsed = parse_money_request(
            action.get("text") or "",
            target=action.get("target"))
        amount = parsed.get("amount_text") or "an amount"
        destination = parsed.get("destination") or "somewhere"
        account = parsed.get("account") or "an account"
        if outcome == "ok":
            did = ("Moved %s to %s from %s."
                   % (amount, destination, account))
            line = "I moved %s to %s from %s." % (
                amount, destination, account)
        elif outcome == "refused":
            did = ("Did not move money: %s"
                   % (parsed.get("reason") or "refused"))
            line = "I did not move any money — %s" % (
                parsed.get("reason") or "it was not verified.")
        else:
            did = ("Tried to move %s to %s from %s and it "
                   "did not go through."
                   % (amount, destination, account))
            line = ("I tried to move %s to %s from %s and it "
                    "did not go through."
                    % (amount, destination, account))
        record = _ledger.record(
            base=base, action="money action",
            said=(action.get("text") or ""), did=did,
            for_whom=destination,
            context="money: %s to %s from %s"
                    % (amount, destination, account),
            source="asked", outcome=outcome)
        return {"announcement": line, "record": record}
    except Exception:
        return {"announcement": "", "record": None}
