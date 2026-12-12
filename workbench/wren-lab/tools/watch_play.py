"""Watch-you-play cheering for Wren PC (V15, #19).

Cheers at good moments only — part beaten, score up, clearly
closer to the goal; never plays, never presses a key. Screen
capture (#15) + OCR for score/win words (#16) feed it, and
the cheer goes to the senses stream, so the thinker decides
when it is spoken, like any other sense moment. A second
cheer is real: a new win word, or a score jump of 100+ since
the last cheer — Wren decides to say something again, on its
own, instead of going quiet for the rest of the session.

The watcher never plays: it has no control path at all, and
its only output is words. Stdlib only. Never raises.
"""

import re

WIN_WORDS = ("you win", "victory", "level complete", "stage clear",
             "mission complete", "you did it", "congratulations",
             "well done", "game over", "you beat", "completed")
SCORE_RE = re.compile(r"(?:score|points?)\s*[:\-]?\s*(\d+)", re.I)


def _score_from_ocr(ocr):
    """The score in OCR text, or None when no score is visible."""
    m = SCORE_RE.search(ocr or "")
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def _win_word_in(ocr_text):
    """The first win word in OCR text, or None. "game over"
    is a losing moment, never a cheer."""
    ocr = (ocr_text or "").lower()
    for word in WIN_WORDS:
        if word in ocr:
            if word == "game over":
                return None
            return word
    return None


def comment_for(ocr_text, game=None, last_score=None):
    """A cheer for what the screen shows, or None when this is
    not a good moment. A win word always cheers; a score that
    rose by a lot cheers; anything else is quiet — never nagging."""
    ocr = (ocr_text or "").lower()
    for word in WIN_WORDS:
        if word in ocr:
            if word == "game over":
                return None  # losing is not a cheering moment
            label = (" in %s" % game) if game else ""
            return "You did it%s — I am cheering you on!" % label
    score = _score_from_ocr(ocr_text)
    if score is not None and last_score is not None and \
            score - last_score >= 100:
        return "Your score jumped to %d — nicely done!" % score
    if score is not None and last_score is None and score >= 100:
        return "You are at %d points — looking good!" % score
    return None


class GameWatcher:
    """One watching session for one game. capture_fn() returns
    OCR text of the current screen (the caller wires screen
    capture + OCR); on_cheer(text) delivers the cheer — the
    caller feeds it to the senses stream, so the thinker
    decides when it is spoken, like any other sense moment.
    A second cheer is real, not dead code (Bunny, Nov 13
    ~23:11): Wren decides to say something again, on its
    own, when a NEW win word appears or the score jumps by
    100 or more since the last cheer — a slow climb counts
    too, because the jump is measured from the last cheer,
    not from the last screen. The same win word sitting on
    the screen does not cheer twice, and a small score rise
    does not either."""

    def __init__(self, game=None, capture_fn=None, on_cheer=None):
        self.game = game
        self.capture_fn = capture_fn
        self.on_cheer = on_cheer
        self.active = False
        self.cheered = False
        self.last_score = None
        # The score at the last cheer, and the win word of
        # the last cheer — the second-cheer gate reads these.
        self.last_cheer_score = None
        self.last_win_word = None

    def start(self, game=None):
        if game:
            self.game = game
        self.active = True
        self.cheered = False
        self.last_score = None
        self.last_cheer_score = None
        self.last_win_word = None
        return True

    def stop(self):
        self.active = False
        return True

    def check(self):
        """One check: look at the screen, cheer at a good moment.
        Returns the cheer text, or None. Never raises."""
        if not self.active or self.capture_fn is None:
            return None
        try:
            ocr = self.capture_fn() or ""
        except Exception:
            return None
        score = _score_from_ocr(ocr)
        cheer = comment_for(ocr, game=self.game,
                            last_score=self.last_score)
        if score is not None:
            self.last_score = score
        if cheer is None and self.cheered:
            # comment_for only fires on a jump within one
            # screen interval; a slow climb that adds up to
            # 100 since the last cheer is a cheer too.
            if score is not None and self.last_cheer_score is not None \
                    and score - self.last_cheer_score >= 100:
                cheer = ("Your score jumped to %d — nicely done!"
                         % score)
        if cheer is None:
            return None
        if self.cheered:
            # The second cheer is real: a NEW win word, or a
            # score jump of 100+ since the last cheer. The
            # same win word still on the screen, or a small
            # rise, stays quiet.
            win_word = _win_word_in(ocr)
            new_win = (win_word is not None
                       and win_word != self.last_win_word)
            jump = (score is not None
                    and self.last_cheer_score is not None
                    and score - self.last_cheer_score >= 100)
            if not (new_win or jump):
                return None
        self.cheered = True
        if score is not None:
            self.last_cheer_score = score
        win_word = _win_word_in(ocr)
        if win_word:
            self.last_win_word = win_word
        try:
            if self.on_cheer:
                self.on_cheer(cheer)
        except Exception:
            pass
        return cheer
