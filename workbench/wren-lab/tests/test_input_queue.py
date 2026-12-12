"""The waiting line for messages that arrive while Wren is busy
(Bunny, Nov 22 ~07:52 CST).

Phase 1 only: the line itself (tools/input_queue.py). No wiring —
nothing here touches the GUI, the voice loop, or the task paths, so
the friend-scenario live check running on this tree sees the tree
exactly as it is. Unit tests only; no brain, no server.

All tests use invented examples only. Genderless language
throughout.
"""

import sys
import threading
from datetime import datetime
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SOURCE))

from tools import input_queue as iqmod  # noqa: E402


def test_enqueue_order_and_drain():
    queue = iqmod.InputQueue()
    queue.enqueue("first", source="typed")
    queue.enqueue("second", source="spoken")
    queue.enqueue("third", source="typed")
    assert queue.waiting_count() == 3
    assert queue.take_next().text == "first"
    assert queue.take_next().text == "second"
    assert queue.take_next().text == "third"
    assert queue.take_next() is None
    assert queue.waiting_count() == 0


def test_empty_queue():
    queue = iqmod.InputQueue()
    assert queue.waiting_count() == 0
    assert queue.waiting_label() == ""
    assert queue.take_next() is None
    assert queue.take_batch() == []
    assert queue.peek_all() == []


def test_blank_message_never_queues():
    queue = iqmod.InputQueue()
    assert queue.enqueue("") is None
    assert queue.enqueue("   ") is None
    assert queue.enqueue(None) is None
    assert queue.waiting_count() == 0


def test_unknown_source_refused_plainly():
    queue = iqmod.InputQueue()
    with pytest.raises(ValueError):
        queue.enqueue("hello", source="carrier pigeon")
    assert queue.waiting_count() == 0


def test_source_is_recorded_per_message():
    queue = iqmod.InputQueue()
    typed = queue.enqueue("I typed this", source="typed")
    spoken = queue.enqueue("I said this", source="spoken")
    assert typed.source == "typed"
    assert spoken.source == "spoken"
    assert [m.source for m in queue.peek_all()] == ["typed", "spoken"]


def test_enqueue_while_busy_still_stores_in_order():
    # The line never refuses: "busy" is the caller's decision (the
    # GUI enqueues instead of refusing when a generation is
    # running). While a generation is in progress, three messages
    # still land in the line, in order, none lost.
    queue = iqmod.InputQueue()
    busy = True  # stands in for runner.generation_busy()
    for text in ("one", "two", "three"):
        if busy:
            queue.enqueue(text, source="typed")
    assert queue.waiting_count() == 3
    assert [m.text for m in queue.peek_all()] == ["one", "two", "three"]


def test_waiting_label():
    queue = iqmod.InputQueue()
    assert queue.waiting_label() == ""
    queue.enqueue("one")
    assert queue.waiting_label() == "1 message waiting"
    queue.enqueue("two")
    assert queue.waiting_label() == "2 messages waiting"
    queue.take_next()
    assert queue.waiting_label() == "1 message waiting"


def test_same_topic_forms_one_batch():
    queue = iqmod.InputQueue()
    queue.enqueue("what time is the meeting?")
    queue.enqueue("where is the meeting?")
    batch = queue.take_batch()
    assert [m.text for m in batch] == ["what time is the meeting?",
                                       "where is the meeting?"]
    assert queue.waiting_count() == 0


def test_separate_topics_form_separate_batches():
    queue = iqmod.InputQueue()
    queue.enqueue("what time is the meeting?")
    queue.enqueue("remind me to call mum")
    first = queue.take_batch()
    assert [m.text for m in first] == ["what time is the meeting?"]
    second = queue.take_batch()
    assert [m.text for m in second] == ["remind me to call mum"]
    assert queue.waiting_count() == 0


def test_middle_topic_breaks_the_run_without_reordering():
    # Messages are never reordered: a different topic in the middle
    # breaks the run even when a later message matches an earlier one.
    queue = iqmod.InputQueue()
    queue.enqueue("what time is the meeting?")
    queue.enqueue("remind me to call mum")
    queue.enqueue("is the meeting at five?")
    batches = [queue.take_batch() for _ in range(3)]
    assert [[m.text for m in b] for b in batches] == [
        ["what time is the meeting?"],
        ["remind me to call mum"],
        ["is the meeting at five?"],
    ]


def test_bare_acknowledgement_joins_the_batch_in_progress():
    # "yes" / "ok" / "thanks" carry no topic of their own — they
    # answer what came just before them, so they join its batch.
    queue = iqmod.InputQueue()
    queue.enqueue("what time is the meeting?")
    queue.enqueue("yes")
    queue.enqueue("thanks")
    batch = queue.take_batch()
    assert [m.text for m in batch] == ["what time is the meeting?",
                                       "yes", "thanks"]


def test_shared_common_word_over_groups():
    # Known limit of plain word overlap, pinned here so it is not
    # hidden: "the red car" and "the red house" share "red", so
    # they group together. The brain makes the final call when it
    # drains a batch, and the live test must check this case.
    queue = iqmod.InputQueue()
    queue.enqueue("I like the red car")
    queue.enqueue("what about the red house?")
    batch = queue.take_batch()
    assert len(batch) == 2


def test_max_chars_splits_a_batch():
    queue = iqmod.InputQueue()
    queue.enqueue("what time is the meeting?")   # 26 chars
    queue.enqueue("where is the meeting?")       # 22 chars
    queue.enqueue("is the meeting at five?")     # 24 chars
    # 26 + 1 + 22 = 49 fits in 50; adding the third (74) does not.
    first = queue.take_batch(max_chars=50)
    assert [m.text for m in first] == ["what time is the meeting?",
                                       "where is the meeting?"]
    second = queue.take_batch(max_chars=50)
    assert [m.text for m in second] == ["is the meeting at five?"]


def test_single_message_longer_than_the_room_stays_whole():
    # A message is never dropped and never split mid-message, even
    # when it alone is longer than the room given.
    queue = iqmod.InputQueue()
    queue.enqueue("what time is the meeting?")
    batch = queue.take_batch(max_chars=10)
    assert [m.text for m in batch] == ["what time is the meeting?"]


def test_decide_batches_is_pure():
    messages = [iqmod.QueuedMessage("what time is the meeting?"),
                iqmod.QueuedMessage("remind me to call mum")]
    before = list(messages)
    batches = iqmod.decide_batches(messages)
    assert messages == before
    assert [[m.text for m in b] for b in batches] == [
        ["what time is the meeting?"], ["remind me to call mum"]]


def test_decide_batches_empty_and_single():
    assert iqmod.decide_batches([]) == []
    assert iqmod.decide_batches(None) == []
    one = [iqmod.QueuedMessage("hello there")]
    assert iqmod.decide_batches(one) == [one]


def test_enqueued_at_is_set_and_in_order():
    queue = iqmod.InputQueue()
    first = queue.enqueue("one")
    second = queue.enqueue("two")
    seen = [datetime.fromisoformat(m.enqueued_at)
            for m in (first, second)]
    assert seen[0] <= seen[1]


def test_peek_all_is_a_copy():
    queue = iqmod.InputQueue()
    queue.enqueue("one")
    seen = queue.peek_all()
    seen.clear()
    assert queue.waiting_count() == 1


def test_take_batch_leaves_the_rest_waiting_in_order():
    queue = iqmod.InputQueue()
    queue.enqueue("what time is the meeting?")
    queue.enqueue("remind me to call mum")
    queue.enqueue("call mum after lunch")
    assert [m.text for m in queue.take_batch()] == \
        ["what time is the meeting?"]
    assert [m.text for m in queue.peek_all()] == \
        ["remind me to call mum", "call mum after lunch"]


def test_clear_reports_how_many_were_dropped():
    queue = iqmod.InputQueue()
    queue.enqueue("one")
    queue.enqueue("two")
    assert queue.clear() == 2
    assert queue.waiting_count() == 0
    assert queue.clear() == 0


def test_concurrent_enqueue_loses_nothing():
    queue = iqmod.InputQueue()
    wanted = set()

    def add_many(tag):
        for i in range(50):
            text = "%s-%d" % (tag, i)
            wanted.add(text)
            queue.enqueue(text)

    threads = [threading.Thread(target=add_many, args=(tag,))
               for tag in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert queue.waiting_count() == 100
    assert {m.text for m in queue.peek_all()} == wanted
