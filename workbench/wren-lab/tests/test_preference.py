"""Preferences (V40.7): "I prefer X instead of Y" is a stored
PREFERENCE — a durable, structured preference fact — not just
a remembered sentence. A correction ("actually I prefer tea
now") supersedes the old preference; the old row stays in the
store, superseded, never deleted. When Wren later faces the
choice, the stored preference is surfaced to the decider /
brain through the thinker memory-read path.
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import forever_memory as fm
from tools import thinker_memory as tmem


def _store_with_preference():
    store = fm.empty_store()
    fm.learn_turn(store, "I prefer coffee instead of tea",
                  speaker="owner")
    return store


def test_prefer_instead_of_stores_a_preference_fact():
    """Stating "I prefer coffee instead of tea" stores a
    preference fact — retrievable AS a preference, with the
    preferred thing, the dispreferred alternative, and the
    topic — not just as a raw memory sentence."""
    store = _store_with_preference()
    prefs = fm.get_preferences(store)
    assert len(prefs) == 1, [r.get("text") for r in fm.live_rows(store)]
    row = prefs[0]
    assert row.get("polarity") == "prefer"
    assert row.get("preferred") == "coffee"
    assert row.get("dispreferred") == "tea"
    assert row.get("topic") == "coffee"
    assert row.get("status") == "live"
    assert "coffee" in row.get("text") and "tea" in row.get("text")


def test_prefer_without_an_alternative_still_stores():
    """'I prefer tea' names no alternative and still files as
    a preference fact."""
    store = fm.empty_store()
    fm.learn_turn(store, "I prefer tea", speaker="owner")
    prefs = fm.get_preferences(store)
    assert len(prefs) == 1
    assert prefs[0].get("preferred") == "tea"
    assert prefs[0].get("dispreferred") is None


def test_preference_returned_when_the_choice_is_queried():
    """The preference is returned when the coffee-vs-tea
    choice is queried — and not when an unrelated choice is
    queried."""
    store = _store_with_preference()
    found = fm.preferences_for(store, "should I have coffee or tea?")
    assert len(found) == 1
    assert found[0].get("preferred") == "coffee"
    assert found[0].get("dispreferred") == "tea"
    assert fm.preferences_for(store, "should I walk the dog?") == []


def test_preference_is_surfaced_to_the_decider_read_path():
    """The thinker memory-read path — what the decider
    consults — surfaces the stored preference when the
    choice is in the context, so the brain uses it instead
    of guessing."""
    store = _store_with_preference()
    read = tmem.read_for_thinker(
        thought=None, context="coffee or tea?", store=store,
        people=fm.empty_people())
    texts = [m.get("text") or "" for m in read.get("memories") or []]
    assert any("prefers" in t and "coffee" in t for t in texts), texts


def test_correction_supersedes_the_old_preference():
    """'Actually I prefer tea now' supersedes the old
    coffee-over-tea preference: the old row stays in the
    store with status superseded (never deleted, never
    rewritten), and only the new preference is live — and
    it is the one the choice query returns."""
    store = _store_with_preference()
    old_id = fm.get_preferences(store)[0]["id"]
    fm.learn_turn(store, "actually I prefer tea now", speaker="owner")
    prefs = fm.get_preferences(store)
    assert len(prefs) == 1, [r.get("text") for r in prefs]
    assert prefs[0].get("preferred") == "tea"
    old = fm.get_row(store, old_id)
    assert old is not None
    assert old.get("status") == "superseded"
    assert old.get("text") == "User prefers: coffee over tea"
    assert old.get("superseded_by") == prefs[0]["id"]
    found = fm.preferences_for(store, "coffee or tea?")
    assert len(found) == 1
    assert found[0].get("preferred") == "tea"


def test_reversed_preference_supersedes_too():
    """'I prefer tea instead of coffee' flips the same pair,
    so it supersedes the old preference as well."""
    store = _store_with_preference()
    fm.learn_turn(store, "I prefer tea instead of coffee",
                  speaker="owner")
    prefs = fm.get_preferences(store)
    assert len(prefs) == 1
    assert prefs[0].get("preferred") == "tea"
    assert prefs[0].get("dispreferred") == "coffee"


def test_unrelated_preference_does_not_supersede():
    """'I prefer coffee over juice' is about other items —
    coffee still wins over tea too, so the old preference
    stays live alongside the new one."""
    store = _store_with_preference()
    fm.learn_turn(store, "I prefer coffee over juice", speaker="owner")
    prefs = fm.get_preferences(store)
    assert len(prefs) == 2, [r.get("text") for r in prefs]
    assert {p.get("dispreferred") for p in prefs} == {"tea", "juice"}
