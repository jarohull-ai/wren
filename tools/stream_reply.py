"""Streaming replies — think filter + sentence buffer (V40.10).

The streaming path turns a token stream into spoken sentences:

    token deltas -> ThinkFilter -> SentenceBuffer -> sentences

ThinkFilter drops a reasoning model's private thinking markup
(<think>...</think>) before it can ever reach the speaker or the
chat log. It is a small state machine over the deltas, and it is
split-tag safe: a tag can arrive split across two deltas
("<thi" + "nk>") and the filter still catches it — it never
emits a partial tag, and never swallows a real word that merely
starts with "<".

SentenceBuffer accumulates the filtered text and hands over
only COMPLETE sentences (a sentence ends with . ! or ? followed
by whitespace — the same split as tools/voice.split_sentences,
replicated here so this module stays stdlib-only and cannot
form an import cycle with voice/brain). A trailing partial is
held across deltas and across continuation legs; it is spoken
only at stream end when the reply completed, and NEVER spoken
when the reply ran out of room.

Stdlib only. Never raises on bad input — a malformed delta is
dropped, never passed through as a sentence.
"""

import re

# The tag shapes a reasoning model emits. Both spellings, any
# case — the same shapes tools/say_it.strip_reasoning_tags
# removes from finished text.
_OPEN_RE = re.compile(r"<think(?:ing)?>", re.I)
_CLOSE_RE = re.compile(r"</think(?:ing)?>", re.I)
# Literal tag spellings, for the split-tag hold: a trailing
# suffix of the buffer is held only when it is a prefix of one
# of these (case-insensitive), so "<thi" waits for the next
# delta and "a < b" is spoken at once.
_TAG_SPELLINGS = ("<think>", "<thinking>",
                  "</think>", "</thinking>")


def _trailing_tag_prefix(text):
    """Length of the longest trailing suffix of ``text`` that is
    a proper prefix of a think tag (case-insensitive), or 0.
    The suffix must start with "<" — ordinary text never holds."""
    low = (text or "").lower()
    best = 0
    for spelling in _TAG_SPELLINGS:
        # A suffix of length k is a prefix of the spelling when
        # the spelling starts with it and it is shorter than
        # the spelling (a full tag is found by the regexes, not
        # held).
        for k in range(1, min(len(low), len(spelling))):
            if low[-k:] == spelling[:k]:
                best = max(best, k)
    return best


class ThinkFilter:
    """Incremental <think> filter over token deltas.

    States: OUTSIDE (answer text passes through) and INSIDE
    (thinking is swallowed). feed(delta) returns the answer
    text from that delta (possibly ""), with no think markup
    in it. finish() returns ("", had_unclosed_think) — the
    only text ever held at stream end is a partial tag, which
    is dropped, never spoken.
    """

    OUTSIDE = "outside"
    INSIDE = "inside"

    def __init__(self):
        self.state = self.OUTSIDE
        self._hold = ""
        self.saw_think = False
        self.unclosed = False

    def feed(self, delta):
        """Answer text from one delta, think markup removed.
        Never raises."""
        try:
            text = self._hold + str(delta or "")
        except Exception:
            return ""
        self._hold = ""
        out = []
        try:
            while text:
                if self.state == self.OUTSIDE:
                    # The earliest tag of either kind decides.
                    open_m = _OPEN_RE.search(text)
                    close_m = _CLOSE_RE.search(text)
                    first = None
                    kind = None
                    if open_m and (not close_m
                                   or open_m.start() <= close_m.start()):
                        first, kind = open_m, "open"
                    elif close_m:
                        first, kind = close_m, "close"
                    if first is None:
                        # No whole tag: hold a trailing partial
                        # tag, emit the rest.
                        hold = _trailing_tag_prefix(text)
                        if hold:
                            out.append(text[:-hold])
                            self._hold = text[-hold:]
                        else:
                            out.append(text)
                        break
                    out.append(text[:first.start()])
                    if kind == "open":
                        self.state = self.INSIDE
                        self.saw_think = True
                    # A stray closer outside think is dropped,
                    # like say_it.strip_reasoning_tags does.
                    text = text[first.end():]
                else:
                    close_m = _CLOSE_RE.search(text)
                    if close_m is None:
                        # No closer yet: everything here is
                        # thinking — drop it, except a trailing
                        # partial closer, which the next delta
                        # may complete.
                        hold = _trailing_tag_prefix(text)
                        if hold:
                            self._hold = text[-hold:]
                        break
                    self.state = self.OUTSIDE
                    text = text[close_m.end():]
        except Exception:
            return "".join(out)
        return "".join(out)

    def finish(self):
        """End of stream. Returns (tail, had_unclosed_think).
        The tail is always "" — the only text the filter ever
        holds at stream end is a partial tag ("<th"), which is
        think markup, never a word to speak, so it is dropped.
        had_unclosed_think is True when the stream ended
        inside a think block (everything after its opening tag
        was thinking). Never raises."""
        try:
            if self.state == self.INSIDE:
                self.unclosed = True
                self._hold = ""
                return "", True
            # Outside think: the hold is a partial tag only.
            self._hold = ""
            return "", False
        except Exception:
            return "", False


# The sentence split — the same rule as
# tools/voice.split_sentences (replicated here so this module
# stays stdlib-only): a sentence ends with . ! or ? followed
# by whitespace. A trailing fragment with no terminator is
# NOT a sentence yet.
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def split_sentences_like_voice(text):
    """Split ``text`` the way tools/voice.split_sentences does.
    Kept as a function so tests can assert the two agree. The
    split runs on the raw text and each part is stripped after
    — stripping first would eat the space between a held
    partial and the next delta, joining words together."""
    raw = _SENTENCE_SPLIT_RE.split(text or "")
    return [p.strip() for p in raw if p.strip()]


class ContinuationSeam:
    """The start of a continuation leg, held back briefly.

    A continuation leg may re-say the last few words of what
    was already said, and it may be the DONE sentinel (the
    model saying the answer was already complete). Both must
    be caught BEFORE the text reaches the sentence buffer —
    once a sentence is spoken it cannot be taken back. So the
    leg's first words are held until there are enough of them
    to tell (13 words — the overlap is at most 12), or the
    leg ends. feed(text) returns text safe to speak (possibly
    ""); finish() returns any held text at leg end. is_done
    is True when the leg was a DONE sentinel — the caller
    discards the leg and ends the reply. Never raises.
    """

    HOLD_WORDS = 13

    def __init__(self):
        self._held = ""
        self.is_done = False
        self._opened = False

    @staticmethod
    def _looks_done(text):
        upper = (text or "").strip().upper()
        return (upper in ("DONE", "DONE.")
                or upper.startswith(("DONE\n", "DONE. ")))

    def feed(self, text):
        """Hold the leg's opening words; return text safe to
        speak once enough words have arrived to rule out a
        DONE opening. After the opening is released, later
        text passes straight through. Never raises."""
        if self.is_done:
            return ""
        if self._opened:
            try:
                return str(text or "")
            except Exception:
                return ""
        try:
            self._held += str(text or "")
        except Exception:
            return ""
        if len(self._held.split()) < self.HOLD_WORDS:
            return ""
        # Enough words to tell: a DONE opening is caught here,
        # before a word of it is spoken.
        if self._looks_done(self._held):
            self.is_done = True
            self._held = ""
            return ""
        out, self._held = self._held, ""
        self._opened = True
        return out

    def finish(self):
        """Leg end: the held opening words, or "" when the leg
        was a DONE sentinel (or the opening already went out).
        Never raises."""
        if self.is_done or self._opened:
            return ""
        try:
            held = self._held
            self._held = ""
            if self._looks_done(held):
                self.is_done = True
                return ""
            return held
        except Exception:
            return ""


class SentenceBuffer:
    """Accumulate filtered text; hand over complete sentences.

    feed(text) returns the complete sentences that became
    ready (possibly []). flush(complete) ends the stream:
    when complete is True the trailing remainder is returned
    as a final sentence (a reply that ended without a
    terminator is still spoken whole); when complete is False
    (the reply ran out of room) the remainder is DROPPED and
    recorded in dropped_fragment — a half sentence never
    leaves the speaker. Never raises.
    """

    def __init__(self):
        self._buf = ""
        self.dropped_fragment = ""
        self.sentences_out = 0

    def feed(self, text):
        """Complete sentences from ``text``. Never raises."""
        try:
            self._buf += str(text or "")
        except Exception:
            return []
        if not self._buf.strip():
            return []
        # Split on the RAW buffer: the split consumes the
        # whitespace after a terminator, but a held partial
        # keeps its trailing space, so the next delta's words
        # join it with a space instead of gluing on.
        raw_parts = _SENTENCE_SPLIT_RE.split(self._buf)
        parts = [p.strip() for p in raw_parts if p.strip()]
        if not parts:
            return []
        last = parts[-1]
        if last and last[-1] in ".!?":
            ready, self._buf = parts, ""
        else:
            ready, self._buf = parts[:-1], raw_parts[-1]
        out = [s for s in ready if s and s.strip()]
        self.sentences_out += len(out)
        return out

    def flush(self, complete):
        """End-of-stream remainder. Returns [sentence] when the
        reply completed and a remainder exists, else [].
        Never raises."""
        try:
            rest = (self._buf or "").strip()
            self._buf = ""
            if not rest:
                return []
            if not complete:
                self.dropped_fragment = rest
                return []
            self.sentences_out += 1
            return [rest]
        except Exception:
            return []
