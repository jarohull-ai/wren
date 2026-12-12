"""The waiting line for messages that arrive while Wren is busy.

Bunny's idea (Nov 22 ~07:52 CST): when Wren is talking, thinking, or
doing any task, and she types something or speaks, that message waits
in a line instead of getting lost. Wren finishes what it is saying
first, then takes the next waiting message and answers it, then the
next — in order, nothing dropped, no matter how many times she talks
to it. The window shows plainly how many messages are waiting.

One line for both sources: typed input and spoken input feed the same
queue, so a heard phrase waits exactly like a typed one.

What this module is and is not:
- It IS the line itself: store in order, count, take the next message,
  and split the waiting line into answer batches.
- It is NOT the wiring: nothing here touches the GUI, the voice loop,
  or the task paths. The wiring (phase 2) enqueues in the GUI's one
  chat-turn path when the brain is busy, and drains when a reply
  finishes. See the hook points in INPUT-QUEUE-DESIGN.md.
- It makes NO brain calls and NO topic judgement beyond plain word
  overlap (below). The brain makes the final call on what an answer
  covers when it drains a batch.

Bundle vs separate (Bunny, Nov 22 ~07:55 CST): when Wren works through
waiting messages it decides from the questions themselves, whether
there is enough space, and whether they are separate topics — same
topic + room to cover it properly -> one answer; separate topics ->
separate answers. The deterministic half of that lives here in
:func:`decide_batches`: consecutive messages that share a topic word
form one batch, and a batch never runs past the room it is given
(``max_chars``). A batch is a run from the FRONT of the line only —
messages are never reordered, so a different topic in the middle
breaks the run even when a later message matches an earlier one.

Topic words are plain word overlap: the message's content words
(lowercase, punctuation stripped, question words and little words
dropped, plurals folded to singular). A message with no content
words at all ("yes", "ok", "thanks") is a continuation — it joins
the batch in progress, because it answers what came just before it.
Word overlap can over-group on a shared common word ("the red car"
and "the red house" share "red"); that is a known limit of the
first pass, and the live test must check it — if it mis-groups in
practice, the grouping rule gets refined, it is not papered over.

The line is in-memory only, for the live session: a restart clears
it, the same as the entry box today. There is no cap — Bunny said
nothing is dropped no matter how many times she talks to it — and
no message is ever split: a single message longer than ``max_chars``
still forms its own batch.

Thread-safe: the GUI enqueues on the main thread while a worker
thread may be finishing a generation, so every mutation holds one
lock. Never raises for ordinary use; a blank message simply does
not queue (the same blank guard the hands-free loop already uses),
and an unknown source is refused plainly.
"""

import re
import threading
from datetime import datetime, timezone

SOURCE_TYPED = "typed"
SOURCE_SPOKEN = "spoken"
_SOURCES = (SOURCE_TYPED, SOURCE_SPOKEN)

# Question words and little words carry no topic: "what time is the
# meeting?" is about "meeting" and "time", not about "what".
_STOPWORDS = frozenset(
    "a an the and or but if so as at by for from in into of off on "
    "to with without about after before between through under over "
    "i you he she it we they me him her us them my your his its our "
    "their this that these those there here am is are was were be "
    "been being do does did done have has had will would can could "
    "shall should may might must what when where who whom which why "
    "how whose not no yes yeah ok okay please just thanks thank".split()
)

_WORD_RE = re.compile(r"[a-z0-9]+")


def _content_words(text):
    """The topic words of a message: lowercase, punctuation stripped,
    stopwords dropped, plurals folded to singular. Words shorter
    than three letters carry no topic ("at 5" is not about "5")."""
    words = set()
    for word in _WORD_RE.findall((text or "").lower()):
        if len(word) < 3 or word in _STOPWORDS:
            continue
        if len(word) > 3 and word.endswith("s") \
                and not word.endswith("ss"):
            word = word[:-1]
        words.add(word)
    return frozenset(words)


def _same_topic(left, right):
    """True when two topic-word sets belong together. A message with
    no content words is a continuation — it joins whatever batch is
    in progress, because it answers what came just before it."""
    if not left or not right:
        return True
    return bool(left & right)


def decide_batches(messages, max_chars=None):
    """Split waiting messages into answer batches, in order.

    ``messages`` is a list of :class:`QueuedMessage` (or anything
    with ``.text`` and ``.topic_words``). Consecutive messages that
    share a topic form one batch; a different topic breaks the run,
    and messages are never reordered. When ``max_chars`` is given, a
    batch's joined text must fit inside it — a batch is split when
    the next message would push it past the room, and a single
    message longer than the room still forms its own batch (it is
    never dropped and never split). With no ``max_chars`` there is
    no size opinion: the brain decides the room when it drains.

    Pure: the input list is never changed, and the returned batches
    hold the same message objects.
    """
    batches = []
    current = []
    current_len = 0
    for message in messages or []:
        text = message.text
        if current:
            same = _same_topic(current[-1].topic_words,
                               message.topic_words)
            fits = (max_chars is None
                    or current_len + 1 + len(text) <= max_chars)
            if same and fits:
                current.append(message)
                current_len += 1 + len(text)
                continue
            batches.append(current)
            current = []
            current_len = 0
        current = [message]
        current_len = len(text)
    if current:
        batches.append(current)
    return batches


class QueuedMessage:
    """One message waiting in the line: the words, where they came
    from (``"typed"`` or ``"spoken"``), and when they arrived."""

    def __init__(self, text, source=SOURCE_TYPED, enqueued_at=None):
        self.text = text
        self.source = source
        self.enqueued_at = (
            enqueued_at
            or datetime.now(timezone.utc).isoformat())
        self.topic_words = _content_words(text)

    def __repr__(self):  # pragma: no cover - debugging aid
        return "QueuedMessage(%r, %r)" % (self.text, self.source)


class InputQueue:
    """The waiting line. First in, first out; thread-safe."""

    def __init__(self):
        self._items = []
        self._lock = threading.Lock()

    def enqueue(self, text, source=SOURCE_TYPED):
        """Put a message at the back of the line. Returns the
        :class:`QueuedMessage`, or None when the message is blank —
        a blank message never queues. Raises ValueError for an
        unknown source, so a wiring mistake says so plainly instead
        of silently filing a spoken message as typed."""
        if source not in _SOURCES:
            raise ValueError("unknown input source: %r" % (source,))
        text = (text or "").strip()
        if not text:
            return None
        message = QueuedMessage(text, source=source)
        with self._lock:
            self._items.append(message)
        return message

    def waiting_count(self):
        """How many messages are waiting."""
        with self._lock:
            return len(self._items)

    def waiting_label(self):
        """The plain-words label for the window: "" when nothing is
        waiting, "1 message waiting", "2 messages waiting"."""
        count = self.waiting_count()
        if count == 0:
            return ""
        if count == 1:
            return "1 message waiting"
        return "%d messages waiting" % count

    def peek_all(self):
        """The waiting messages, oldest first. A copy — changing it
        never changes the line."""
        with self._lock:
            return list(self._items)

    def take_next(self):
        """Take the oldest waiting message, or None when the line
        is empty."""
        with self._lock:
            if not self._items:
                return None
            return self._items.pop(0)

    def take_batch(self, max_chars=None):
        """Take the next answer batch off the front of the line: the
        run of consecutive same-topic messages that fits the room
        given. Returns a list (empty when the line is empty). The
        rest of the line stays waiting, in order."""
        with self._lock:
            if not self._items:
                return []
            batches = decide_batches(self._items, max_chars=max_chars)
            first = batches[0]
            del self._items[:len(first)]
            return first

    def clear(self):
        """Empty the line. Returns how many messages were dropped —
        a session-end utility only; nothing in the live flow drops
        a waiting message."""
        with self._lock:
            count = len(self._items)
            self._items = []
            return count
