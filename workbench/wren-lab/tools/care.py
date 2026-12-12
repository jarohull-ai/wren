"""Looking out for Bunny (V40.10, human-like idea 8).

T2 Terminator learns to protect and care. Wren is a
guardian and has a trust model, but does it notice when
Bunny is tired, upset, or confused — and slow down,
re-explain, or just be gentle? Noor does this for Bunny
(go slow, one step at a time, never make her feel stupid).
Wren should have it too: emotional attunement, not just
information.

What this module is: a deterministic, word-based read of
the owner's turn — tired, upset, confused — that adds ONE
plain line to the brain's prompt, so the brain slows down,
re-explains plainly, or is gentle. It is NOT voice-emotion
reading (Wren transcribes speech to text and reasons about
the text; it does not hear tone — that is not built) and
NOT face/body reading (the camera exists, but Wren does
not read expressions or body language — that is not built
either, and the biometric boundary forbids IDENTIFYING
people by face). It reads her WORDS, the way Noor does.

The line is a fact for the brain, never words to read out:
the brain phrases its own gentleness in its own words.
A turn with no signal gets no line — nothing is added, and
the brain is never told Bunny is a mood she is not in.

Never raises. Stdlib only.
"""

import re

# Word signals, in the owner's own words. Each maps to the
# care the brain should show. A match is a whole word or a
# short phrase — "tired" matches, "retired" does not.
_TIRED = (
    r"\btired\b", r"\bexhausted\b", r"\bsleepy\b",
    r"\bworn out\b", r"\bdrained\b", r"\bno energy\b",
    r"\bcan'?t keep (?:my )?eyes open\b",
    r"\bneed (?:a )?(?:rest|sleep|nap)\b",
    r"\bso tired\b",
)

_UPSET = (
    r"\bupset\b", r"\bsad\b", r"\bunhappy\b",
    r"\bcrying\b", r"\btears\b", r"\bhurts?\b",
    r"\bangry\b", r"\bmad\b", r"\bfrustrated\b",
    r"\bstressed\b", r"\banxious\b", r"\bworried\b",
    r"\bscared\b", r"\bafraid\b", r"\bfeel (?:awful|bad|"
    r"terrible|horrible|low)\b", r"\bnot (?:ok|okay|alright|"
    r"all right)\b", r"\bhaving a (?:bad|hard|rough) (?:day|"
    r"time)\b",
)

_CONFUSED = (
    r"\bconfused\b", r"\bdon'?t understand\b",
    r"\bdon'?t get it\b", r"\bdoesn'?t make sense\b",
    r"\blost\b", r"\bwhat (?:do you mean|does that mean)\b",
    r"\bcan you (?:say|explain) that again\b",
    r"\bsay that again\b", r"\bexplain (?:that|it) again\b",
    r"\bi'?m lost\b", r"\btoo (?:much|fast|confusing)\b",
)

_SIGNALS = (
    ("tired", _TIRED),
    ("upset", _UPSET),
    ("confused", _CONFUSED),
)

_CARE_LINES = {
    "tired": ("Bunny seems tired — go slow, one step at a "
              "time, keep it short, and be gentle."),
    "upset": ("Bunny seems upset — be gentle, keep it "
              "simple, and do not press her for details."),
    "confused": ("Bunny seems confused — slow down, "
                 "re-explain in plain words, one step at a "
                 "time, and never make her feel stupid."),
}


def read_care_signals(text):
    """The care signals in one owner turn: a list of
    "tired" / "upset" / "confused" (in that order — tired
    first, because a tired Bunny needs the gentlest pace),
    or [] when there is nothing. Never raises."""
    try:
        low = " " + (text or "").lower() + " "
        found = []
        for name, patterns in _SIGNALS:
            for pat in patterns:
                if re.search(pat, low):
                    found.append(name)
                    break
        return found
    except Exception:
        return []


def care_line(text):
    """The one plain care line for the brain's prompt, or ""
    when the turn carries no signal. The line is a fact for
    the brain, never words to read out — the brain phrases
    its own gentleness in its own words. When more than one
    signal is present, the lines join (tired first). Never
    raises."""
    try:
        signals = read_care_signals(text)
        if not signals:
            return ""
        return " ".join(_CARE_LINES[s] for s in signals)
    except Exception:
        return ""
