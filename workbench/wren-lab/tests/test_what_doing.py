"""Ask Wren what it's doing (V40.7 Slice 3, item G).

The user asks "what are you doing?" or "how much do you
have left to do?" and Wren answers in its OWN words — the
facts come from the real state (running jobs, steps
done/left, open tasks, the decider's last decision, the
thinker), and the brain phrases the answer. No canned
sentence anywhere: the tests assert the FACTS reach the
brain's prompt, never that a specific sentence came out.
"""

import json
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import activity as actmod
from tools import steps_engine as eng
from gui import chat as chatmod

NOW = time.time()


def _running_job(tmp_path, done=3, total=7):
    """A running job in the tmp tree's steps_jobs dir: ``done``
    steps done out of ``total``, the rest open."""
    jobs_dir = tmp_path / "self" / "steps_jobs"
    steps = [{"text": "Step %d" % (i + 1), "tool": "brain"}
             for i in range(total)]
    job = eng.new_job("garden", 0, "Water the garden beds",
                      steps, today="2026-12-06")
    job["status"] = "running"
    for step in job["steps"][:done]:
        step["status"] = "done"
    eng.save_job(job, jobs_dir=jobs_dir)
    return job


def _gui_paths(tmp_path):
    sw = tmp_path / "switches.json"
    sw.write_text(json.dumps({"master": True}), encoding="utf-8")
    return {"store": str(tmp_path / "self" / "memories.json"),
            "corrections": str(tmp_path / "self" / "corrections.json"),
            "people": str(tmp_path / "self" / "people.json"),
            "profile": str(tmp_path / "self" / "profile.json"),
            "chat_log": str(tmp_path / "runs" / "chat.jsonl"),
            "switches": str(sw),
            "proactive_state": str(tmp_path / "proactive_state.json")}


# --- The provider --------------------------------------------------------


def test_provider_reports_running_job_with_steps_done_and_left(tmp_path):
    _running_job(tmp_path, done=3, total=7)
    activity = actmod.current_activity(base=str(tmp_path), now=NOW)
    assert activity["busy"] is True
    assert activity["idle"] is False
    assert len(activity["jobs"]) == 1
    job = activity["jobs"][0]
    assert "Water the garden" in job["task"]
    assert job["status"] == "running"
    assert job["done"] == 3
    assert job["total"] == 7
    assert job["left"] == 4
    assert job["current_step"] == "Step 4"
    facts = actmod.activity_facts(activity)
    assert "Water the garden" in facts
    assert "3 of 7" in facts
    assert "4 left" in facts
    assert "Step 4" in facts


def test_provider_reports_paused_job_as_paused_not_running(tmp_path):
    job = _running_job(tmp_path, done=2, total=5)
    job["status"] = "paused"
    eng.save_job(job, jobs_dir=tmp_path / "self" / "steps_jobs")
    activity = actmod.current_activity(base=str(tmp_path), now=NOW)
    assert activity["busy"] is False
    assert activity["idle"] is False
    facts = actmod.activity_facts(activity)
    assert "Paused halfway" in facts
    assert "2 of 5" in facts


def test_provider_reports_idle_when_nothing_is_running(tmp_path):
    activity = actmod.current_activity(base=str(tmp_path), now=NOW)
    assert activity["busy"] is False
    assert activity["idle"] is True
    assert activity["jobs"] == []
    facts = actmod.activity_facts(activity)
    assert "Nothing running" in facts


def test_detection_matches_the_asks_and_not_a_plan_for_later():
    for ask in ("what are you doing?",
                "What are you doing right now?",
                "what are you up to?",
                "how much do you have left to do?",
                "how much is left to do?",
                "are you busy?",
                "what are you working on?",
                "how far along are you?"):
        assert actmod.is_what_doing_question(ask), ask
    for not_ask in ("what are you doing tonight?",
                    "what are you doing tomorrow?",
                    "hello there",
                    "what is the weather today?",
                    "stop that"):
        assert not actmod.is_what_doing_question(not_ask), not_ask


# --- Through the chat turn, to the brain ---------------------------------


def _stub_brain(monkeypatch, seen):
    def _canned(route, prompt, **kw):
        seen["prompt"] = prompt
        return {"ok": True, "text": "Just watering the garden."}

    monkeypatch.setattr(chatmod.brain, "route",
                        lambda route: {"model": "fake", "tier": "mid"})
    monkeypatch.setattr(chatmod.brain, "generate", _canned)


def test_what_doing_question_reaches_the_brain_with_activity_facts(
        tmp_path, monkeypatch):
    """A chat question reaches the brain WITH the activity
    facts in its prompt — the job, the steps done, the steps
    left. The reply itself is the stub's, never asserted:
    the brain's words are its own."""
    _running_job(tmp_path, done=3, total=7)
    seen = {}
    _stub_brain(monkeypatch, seen)
    result = chatmod.chat_turn("what are you doing?",
                               paths=_gui_paths(tmp_path))
    assert result["ok"] is True
    prompt = seen.get("prompt", "")
    assert "Water the garden" in prompt
    assert "3 of 7" in prompt
    assert "4 left" in prompt
    # The facts ride in the prompt — no canned sentence was
    # ever returned by a door.
    assert "Just watering the garden." in result["reply"]


def test_what_doing_when_idle_reaches_the_brain_as_idle(
        tmp_path, monkeypatch):
    """With nothing running, the brain is told Wren is idle —
    and phrases that itself. The facts say idle; the words
    are the brain's, never a hard-coded "just hanging out"."""
    seen = {}
    _stub_brain(monkeypatch, seen)
    result = chatmod.chat_turn("how much do you have left to do?",
                               paths=_gui_paths(tmp_path))
    assert result["ok"] is True
    prompt = seen.get("prompt", "")
    assert "Nothing running" in prompt
    # No hard-coded idle sentence anywhere in the prompt:
    # the brain chooses the words.
    assert "just hanging out" not in prompt.lower()


def test_ordinary_chat_does_not_carry_activity_facts(
        tmp_path, monkeypatch):
    """An ordinary turn never inherits the activity facts —
    the stash is keyed by the turn text."""
    _running_job(tmp_path, done=3, total=7)
    seen = {}
    _stub_brain(monkeypatch, seen)
    result = chatmod.chat_turn("hello, how are you?",
                               paths=_gui_paths(tmp_path))
    assert result["ok"] is True
    assert "Water the garden" not in seen.get("prompt", "")
