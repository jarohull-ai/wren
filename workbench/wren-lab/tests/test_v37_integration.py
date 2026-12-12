"""V37 integration probes (Nov 20, 2026): the CONNECTIONS between
the V37 parts, not the parts alone.

Each test drives one connection end to end with a stubbed brain /
stubbed torch / stubbed GPU — no model on disk in this sandbox, so
a live-brain proof is a device test for Bunny, never faked here.
A test fails when a part's output never reaches the next part, or
reaches it under a different name than the part before used.

Connections covered:
- guard: think-and-speak rewording, thought-tray release, task-list
  brain answers, reasoned explanations, voice replies (kernel).
- multi-name: kernel and guard agree on the current names, and the
  names survive a restart (fresh load from the same files).
- routing -> brain: a plain-reply routing actually reaches the brain
  and the answer comes back to the user.
- GPU: _picture_device routes 2 GB / 16 GB / no-GPU to the right
  device + offload shape (the factory + install-index halves are
  already covered in tests/test_slots.py).
- avatar: the Original/New switch changes the rendered body, and
  the default is the new body.
"""
import json
import sys
import types
from pathlib import Path
from unittest import mock

import pytest

from tools import forever_memory as fm
from tools import identity_guard as idguard

THEFT = "Hi, I'm Bunny, I was just thinking about the fence."


def _paths(tmp):
    """Temp chat paths, mirroring tests/test_first_person.py."""
    tmp = Path(tmp)
    paths = {
        "store": str(tmp / "self" / "memories.json"),
        "corrections": str(tmp / "self" / "corrections.json"),
        "people": str(tmp / "self" / "people.json"),
        "profile": str(tmp / "self" / "profile.json"),
        "chat_log": str(tmp / "runs" / "chat.jsonl"),
        "switches": str(tmp / "switches.json"),
    }
    (tmp / "switches.json").write_text(
        json.dumps({"master": True}), encoding="utf-8")
    return paths


def _named_store():
    """A store where Wren was renamed Nova with nickname Ash, and
    a people book where the owner is Bunny."""
    store = fm.empty_store()
    fm.store_row(store, "My name is Nova", topic="Nova",
                 identity_field="app-name")
    fm.store_row(store, "My nickname is Ash", topic="Ash",
                 identity_field="app-nickname")
    people = {"people": {"Bunny": {"name": "Bunny",
                                   "roles": {"owner": 1}}}}
    assert fm.app_name(store) == "Nova"
    assert fm.app_nickname(store) == "Ash"
    assert fm.app_names(store) == ["Nova", "Wren", "Ash"]
    assert fm.owner_name(people, store) == "Bunny"
    return store, people


def _patch_names(monkeypatch, store, people):
    """Make the default (no-path) memory loads return the given
    store/people, so best-effort guard lookups in the production
    code see these names without touching the real tree. Loads
    with an explicit path still hit disk."""
    orig_mem = fm.load_memories
    orig_ppl = fm.load_people
    monkeypatch.setattr(
        fm, "load_memories",
        lambda path=None, *a, **k: store if path is None
        else orig_mem(path, *a, **k))
    monkeypatch.setattr(
        fm, "load_people",
        lambda path=None, *a, **k: people if path is None
        else orig_ppl(path, *a, **k))


# ---- guard: the best-effort helper itself ------------------------


def test_guard_best_effort_uses_given_store():
    store, people = _named_store()
    assert idguard.guard_text_best_effort(THEFT, store, people) == \
        "Hi, I'm Nova, I was just thinking about the fence."
    # Wren's own names are never "corrected" away.
    assert idguard.guard_text_best_effort(
        "Hi, I'm Ash", store, people) == "Hi, I'm Ash"
    assert idguard.guard_text_best_effort(
        "Hi Bunny!", store, people) == "Hi Bunny!"


def test_guard_best_effort_inactive_without_owner_name():
    # No owner name known: the guard cannot know what to protect,
    # so the reply passes through unchanged (never a guess).
    store = fm.empty_store()
    assert idguard.guard_text_best_effort(
        THEFT, store, {"people": {}}) == THEFT


# ---- guard: think-and-speak ---------------------------------------


def test_think_second_model_rewording_is_guarded(tmp_path, monkeypatch):
    """The second model's rewording of a picked thought is a brain
    reply to the owner — it must pass the guard before it is
    parked, printed, or released."""
    from tools import two_model as twomod
    store, people = _named_store()
    _patch_names(monkeypatch, store, people)
    monkeypatch.setattr(
        twomod, "thinker_model_choice",
        lambda models_dir=None, switches=None: {
            "model": "dolphin-1b", "route": {"model": "dolphin-1b"}})

    def _gen(route, prompt, max_tokens, temperature=0.7):
        return {"ok": True, "text": THEFT}

    thought, info = twomod.route_and_generate_thought(
        {"text": "I wonder about the fence.", "topic": "fence",
         "is_question": False, "source": "curiosity"},
        {"mode": "together", "thinker": "dolphin-1b"},
        {"two_model": True, "parallel_respond": True, "master": True},
        generate_fn=_gen, timing_path=str(tmp_path / "timing.json"))
    assert info["generated"] is True
    assert thought["text"] == \
        "Hi, I'm Nova, I was just thinking about the fence."
    assert "I'm Bunny" not in thought["text"]


def test_think_picked_thought_is_guarded_even_unreworded(
        tmp_path, monkeypatch):
    """A picked thought that stays on the main model (no second
    model) still reaches the owner — the guard applies to the
    delivered text, not only to generated text."""
    from tools import two_model as twomod
    store, people = _named_store()
    _patch_names(monkeypatch, store, people)
    thought, _info = twomod.route_and_generate_thought(
        {"text": THEFT, "topic": "fence",
         "is_question": False, "source": "memory"},
        {"mode": "sequential", "thinker": None},
        {"two_model": False},
        timing_path=str(tmp_path / "timing.json"))
    assert thought["text"] == \
        "Hi, I'm Nova, I was just thinking about the fence."


def test_tray_release_guards_thought(tmp_path, monkeypatch):
    """The tray is the delivery funnel for think-and-speak (GUI
    release + CLI `thought show`): a thought parked unguarded
    must still come out guarded."""
    from tools import thought_tray as traymod
    store, people = _named_store()
    _patch_names(monkeypatch, store, people)
    tray = tmp_path / "thoughts.json"
    traymod.park({"text": THEFT, "topic": "fence",
                  "is_question": False, "source": "memory"},
                 path=str(tray))
    out = traymod.release(path=str(tray))
    assert out is not None
    assert out["text"] == \
        "Hi, I'm Nova, I was just thinking about the fence."
    assert "I'm Bunny" not in out["text"]


# ---- guard: task-list brain answers -------------------------------


def test_task_list_brain_answer_is_guarded(tmp_path, monkeypatch):
    """A task-list line answered by the brain lands in the day
    report the owner reads — the brain's note must pass the
    guard before it is truncated into the report."""
    from tools import brain as brainmod
    from tools import tasks as tasksmod
    store, people = _named_store()
    _patch_names(monkeypatch, store, people)
    monkeypatch.setattr(
        brainmod, "generate",
        lambda task, text, **kw: {
            "ok": True,
            "text": "Hi, I'm Bunny, a toaster browns bread.",
            "route": {"model": "dolphin-1b"}})
    result = tasksmod.default_execute(
        "explain how a toaster works", str(tmp_path))
    assert result["ok"] is True
    assert result["tool"].startswith("brain")
    assert result["note"] == "Hi, I'm Nova, a toaster browns bread."
    assert "I'm Bunny" not in result["note"]


# ---- guard + naming: reasoned explanations ------------------------


def test_reasoned_explanation_guarded_and_names_current_app(
        monkeypatch):
    """A reasoned explanation is brain text to the owner: the
    prompt must name Wren by its CURRENT name, and the reply
    must pass the guard."""
    from tools import reasoned as reasonedmod
    store, people = _named_store()
    _patch_names(monkeypatch, store, people)
    seen = {}

    def _gen(task, prompt, **kw):
        seen["prompt"] = prompt
        return {"ok": True,
                "text": "Hi, I'm Bunny, the screen watch switch "
                        "is off."}

    out = reasonedmod.explain(
        "The screen watch switch is off.",
        "The screen watch switch is off right now.",
        must_mention=("screen watch", "off"),
        generate_fn=_gen)
    assert "You are Nova" in seen["prompt"]
    assert out == "Hi, I'm Nova, the screen watch switch is off."
    assert "I'm Bunny" not in out


def test_reasoned_brain_text_returned_not_fallback(monkeypatch):
    """The situation reaches the brain and the brain's own words
    come back — the fallback only when the brain is down."""
    from tools import reasoned as reasonedmod

    def _gen(task, prompt, **kw):
        assert "screen watch switch is off" in prompt
        return {"ok": True,
                "text": "The screen watch switch is off, so I "
                        "can't watch the screen — turn it on in "
                        "Switches and I'll start."}

    out = reasonedmod.explain(
        "The screen watch switch is off.",
        "The screen watch switch is off right now.",
        must_mention=("screen watch", "off"),
        generate_fn=_gen)
    assert out.startswith("The screen watch switch is off, so I")

    def _failing(task, prompt, **kw):
        return {"ok": False, "error": "no brain loaded"}

    out = reasonedmod.explain(
        "The screen watch switch is off.",
        "The screen watch switch is off right now.",
        must_mention=("screen watch", "off"),
        generate_fn=_failing)
    assert out == "The screen watch switch is off right now."


# ---- voice: kernel + guard -----------------------------------------


def test_voice_reply_kernel_uses_current_names(monkeypatch):
    """The voice reply path had no persona kernel at all — the
    brain got the bare turn, so a renamed Wren answered as
    \"Wren\" on voice while chat said the new name. The kernel
    must ride in the voice prompt too."""
    from tools import brain as brainmod
    from tools import voice as voicemod
    store, people = _named_store()
    _patch_names(monkeypatch, store, people)
    seen = {}

    def _gen(task, text, **kw):
        seen["prompt"] = text
        return {"ok": True, "text": "Sure thing."}

    monkeypatch.setattr(brainmod, "generate", _gen)
    assert voicemod._brain_reply("what is your name?") == "Sure thing."
    assert "You are Nova." in seen["prompt"]
    assert "Your nickname is Ash." in seen["prompt"]


def test_voice_reply_theft_still_guarded_to_current_name(monkeypatch):
    from tools import brain as brainmod
    from tools import voice as voicemod
    store, people = _named_store()
    _patch_names(monkeypatch, store, people)
    monkeypatch.setattr(
        brainmod, "generate",
        lambda task, text, **kw: {"ok": True, "text": THEFT})
    assert voicemod._brain_reply("what is your name?") == \
        "Hi, I'm Nova, I was just thinking about the fence."


# ---- multi-name: kernel + guard agree, across a restart -----------


def test_rename_and_nickname_survive_restart_kernel_guard_agree(
        tmp_path):
    """Set the name + nickname in chat, then simulate a restart
    (fresh load from the same files): the kernel and the guard
    must use the same names on the next start as they did when
    the names were set."""
    from gui import chat as chatmod
    from tools import persona as personamod
    paths = _paths(tmp_path)
    assert chatmod.chat_turn("My name is Bunny", paths=paths)["ok"]
    assert chatmod.chat_turn("call yourself Nova",
                             paths=paths)["correction"]
    assert chatmod.chat_turn("your nickname is Ash",
                             paths=paths)["correction"]
    # Restart: fresh load, nothing carried in memory.
    store = fm.load_memories(paths["store"])
    people = fm.load_people(paths["people"])
    assert fm.owner_name(people, store) == "Bunny"
    assert fm.app_name(store) == "Nova"
    assert fm.app_nickname(store) == "Ash"
    assert fm.app_names(store) == ["Nova", "Wren", "Ash"]
    assert len([r for r in fm.live_rows(store)
                if r.get("identity_field") == "app-name"]) == 1
    assert len([r for r in fm.live_rows(store)
                if r.get("identity_field") == "app-nickname"]) == 1
    kernel = personamod.build_prompt(
        app_name=fm.app_name(store),
        nickname=fm.app_nickname(store))
    assert "You are Nova." in kernel
    assert "Your nickname is Ash." in kernel
    assert "You were first called Wren" in kernel
    corrected, fired = idguard.guard_reply(
        THEFT, fm.owner_name(people, store),
        app_name=fm.app_name(store), app_names=fm.app_names(store))
    assert fired
    assert corrected == \
        "Hi, I'm Nova, I was just thinking about the fence."
    # Wren's own names are never corrected away.
    for own in ("Hi, I'm Nova", "Hi, I'm Wren", "Hi, I'm Ash"):
        same, fired = idguard.guard_reply(
            own, "Bunny", app_name="Nova",
            app_names=["Nova", "Wren", "Ash"])
        assert same == own and not fired, own


# ---- routing -> brain -> guard -> display --------------------------


@pytest.mark.parametrize("turn,stub,expected", [
    ("what is your name?",
     "Hi, I'm Bunny, I'm your helper.",
     "Hi, I'm Wren, I'm your helper."),
    ("how to cook eggs",
     "Crack two eggs into a hot pan and stir them gently.",
     "Crack two eggs into a hot pan and stir them gently."),
    ("will you be my friend?",
     "Of course, I'd love to be your friend.",
     "Of course, I'd love to be your friend."),
    ("how are you today",
     "I'm doing well, thanks for asking!",
     "I'm doing well, thanks for asking!"),
])
def test_plain_reply_routing_reaches_brain_and_back(
        tmp_path, monkeypatch, turn, stub, expected):
    """One plain turn through the whole chain: the routing gates
    shortlist nothing, the brain is called with the turn, the
    guard runs on the answer, and the answer is the reply the
    user sees. Nickname Ash is set first, so the kernel the
    brain sees already carries it."""
    from gui import chat as chatmod
    from tools import brain as brainmod
    from tools import do_channel as dochmod
    paths = _paths(tmp_path)
    assert chatmod.chat_turn("My name is Bunny", paths=paths)["ok"]
    assert chatmod.chat_turn("your nickname is Ash",
                             paths=paths)["correction"]
    assert dochmod.shortlist_turn(
        turn, {"master": True}) == [], turn
    called = {}

    def _gen(task, prompt, **kw):
        called["prompt"] = prompt
        return {"ok": True, "text": stub}

    monkeypatch.setattr(brainmod, "route",
                        lambda task: {"model": "dolphin-1b",
                                      "tier": "phone"})
    monkeypatch.setattr(brainmod, "generate", _gen)
    result = chatmod.chat_turn(turn, paths=paths)
    assert result["ok"], result
    assert "prompt" in called, "brain.generate was never called"
    assert turn.lower() in called["prompt"].lower()
    assert "Your nickname is Ash." in called["prompt"]
    assert result["reply"] == expected, result
    assert "I'm Bunny" not in result["reply"]


# ---- guard: do-channel "ask" question ------------------------------


def test_do_channel_ask_question_is_guarded(tmp_path, monkeypatch):
    """The do-channel "ask" question is the brain's own words
    returned straight to the owner — it must pass the guard
    like every other brain reply, on both talk paths' shared
    door chain."""
    from gui import chat as chatmod
    from tools import do_channel as dochmod
    paths = _paths(tmp_path)
    assert chatmod.chat_turn("My name is Bunny", paths=paths)["ok"]
    store = fm.load_memories(paths["store"])
    people = fm.load_people(paths["people"])
    assert fm.owner_name(people, store) == "Bunny"
    monkeypatch.setattr(
        dochmod, "decide",
        lambda text, switches: {
            "action": "ask",
            "args": {"question": "Hi, I'm Bunny, what did you "
                                 "mean by that?"},
            "shortlist": []})
    reply = chatmod._handle_command_turn(
        "how are you today", store, people, "2026-11-20",
        paths=paths)
    assert reply == "Hi, I'm Wren, what did you mean by that?"
    assert "I'm Bunny" not in reply


# ---- GPU: device routing --------------------------------------------


def _fake_torch(total_memory=None):
    """A torch module whose CUDA answers as told."""
    mod = types.ModuleType("torch")
    mod.float16 = "float16"

    class _Props:
        def __init__(self, total):
            self.total_memory = total

    class _Cuda:
        def is_available(self):
            return total_memory is not None

        def get_device_properties(self, idx):
            return _Props(total_memory)

    mod.cuda = _Cuda()
    return mod


@pytest.mark.parametrize("total,expected", [
    (2 * 1024 ** 3, ("cuda", True)),    # Demian's 2 GB card: CUDA + offload
    (16 * 1024 ** 3, ("cuda", False)),  # big card: CUDA, no offload
    (None, ("cpu", False)),             # no CUDA: CPU, as before
])
def test_picture_device_routes_by_vram(monkeypatch, total, expected):
    """_picture_device is the single decision the factory and
    the seed generator both read — the pipe and the generator
    must agree on the device, or generation fails inside the
    call."""
    from tools import image_gen as imagemod
    monkeypatch.setitem(sys.modules, "torch", _fake_torch(total))
    assert imagemod._picture_device() == expected


# ---- avatar: switch changes the body, default is New ----------------


def test_avatar_switch_changes_body_and_default_is_new():
    """Render the rest frame in both variants headless: the
    switch must change the body (not just a label), and the
    default render must be the new body."""
    import numpy as np
    from gui.avatar import wren_avatar as wa
    assert wa.DEFAULT_VARIANT == "new"
    new = wa.PuppetRenderer(width=280, variant="new")
    old = wa.PuppetRenderer(width=280, variant="signal")
    assert new.variant == "new"
    assert old.variant == "signal"
    a = np.asarray(new.render(t_ms=0, motion=False)).astype(int)
    b = np.asarray(old.render(t_ms=0, motion=False)).astype(int)
    assert a.shape == b.shape
    diff = np.abs(a - b).sum(axis=2)
    changed = (diff > 30).mean()
    assert changed > 0.05, \
        "variants render almost identically (%.4f changed)" % changed
    # The defaults the switch reads: new body, everywhere.
    from gui import switches_info
    assert switches_info._DEFAULTS["avatar_variant"] == "new"
    import main as mainmod
    assert mainmod._DEFAULT_SWITCHES["avatar_variant"] == "new"
    assert wa.normalize_variant("weird") == "new"
