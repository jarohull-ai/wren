"""Provenance check for ML training data (Nov 15, 2026) —
the trust gate training data must pass.

This module is what is LEFT of ``tools/ml_scrubber.py``
after Bunny ordered the secret-stripping out (Nov 15
~04:02 CST). The scrubber did two jobs in one module:
stripping secrets out of text, and refusing examples that
did not come from the owner. The secret-stripping is gone
— the owner's own words go into training as given,
including anything she wants the model to know — and this
module keeps only the second job: provenance.

Why it stays: Bunny's trust rule (Nov 15 ~04:01 CST) —
Wren must be aware of who it is talking to and cannot
trust just everyone; it mostly trusts only the owner and
trusted people the owner chooses, and is very cautious
with anyone else. Training is the sharp end of that rule:
other people's words must never become training data,
because training bakes words in and they cannot be taken
back out. So an example's ``source`` must be "owner" /
"owner-confirmed" and its ``speaker``, when present, must
be the owner. Anything else is refused, and the example
is stored nowhere.

What this module does NOT do (said plainly): it does not
strip, clean, or change any text. It does not check for
secrets — that check was removed by the owner's order.
It DOES know the owner-chosen trusted-people list now
(Nov 15, 2026 — the trust-model build): pass the list as
``trusted`` and a trusted person's words may enter training
(source "trusted", or source "owner-confirmed" with a
trusted speaker). Without the list, provenance is exactly
owner / owner-confirmed, nothing wider — the callers that
do not pass it keep the old behaviour.

Stdlib only. Never raises.
"""

_TEXT_FIELDS = ("prompt", "completion", "chosen", "rejected")


def check_example(example, trusted=None):
    """Provenance-check one training example. Returns
    (ok, reason).

    ``example`` is a dict with at least one text field
    (prompt / completion / chosen / rejected) and optional
    ``source`` and ``speaker``. ``source`` defaults to
    "owner" when absent. ``trusted`` is the owner-chosen
    trusted-people list (names) — when given, a trusted
    person's words may enter training: source "trusted"
    with a trusted speaker, or source "owner-confirmed"
    with a trusted speaker (the owner confirmed them).
    Without it, only the owner's words pass, exactly as
    before. Anything not from the owner or a trusted person
    is refused. Never raises.
    """
    try:
        if not isinstance(example, dict):
            return False, "That is not a training example."
        trusted_names = {str(n).strip().lower()
                         for n in (trusted or [])
                         if str(n).strip()}
        source = str(example.get("source") or "owner").strip().lower()
        if source not in ("owner", "owner-confirmed", "trusted"):
            return False, (
                "Refused — that example is not from the owner, "
                "and only the owner's words go into training.")
        speaker = example.get("speaker")
        if speaker is not None:
            who = str(speaker).strip().lower()
            if who == "owner":
                pass
            elif who in trusted_names:
                if source not in ("trusted", "owner-confirmed"):
                    return False, (
                        "Refused — that example is from %s, and "
                        "their words only go into training as a "
                        "trusted person's words or with the "
                        "owner's confirmation."
                        % str(speaker).strip())
            else:
                return False, (
                    "Refused — that example is from someone else, "
                    "and other people's words are never trained on.")
        elif source == "trusted":
            return False, (
                "Refused — a trusted example must name who said "
                "it.")
        if not any(field in example and example[field] is not None
                   for field in _TEXT_FIELDS):
            return False, (
                "Refused — the example has no text to train on.")
        for field in _TEXT_FIELDS:
            if field not in example or example[field] is None:
                continue
            if not str(example[field]).strip():
                return False, (
                    "Refused — the %s is empty." % field)
        return True, ""
    except Exception:
        return False, (
            "Refused — I could not check that example, so it "
            "is not going into training.")
