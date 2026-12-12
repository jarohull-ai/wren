"""Tests for audit gap 2: the brain can read its own capability
list (Wren PC).

What is proven here:
  * the summary and the answer are built from the live switch
    list (gui/switches_info.SWITCHES + live states) — what is
    on, the rule that anything not listed is something it
    cannot do right now, what Wren never does, and the two ways
    of thinking: "can't yet" means "try to make a way" (safe
    first), and wonder why things are instead of taking them at
    face value;
  * the GUI defaults match main.py's defaults key for key, so
    the list can never claim a switch is off when the CLI
    treats it as on (the gap-2 defaults fix);
  * detection is narrow — "what can you do?" and its polite /
    indirect forms answer; "what can you do about the fence?"
    and other requests do not;
  * "can you...?" about a switched-off capability is answered
    deterministically from the live list — the prompt block
    alone did not stop any brain (1B, 3B and 8B all claimed
    the screen with Screen watch off) — and a near miss ("can
    you watch a movie?", "can you listen to me?") never
    matches;
  * the "what can you do?" branch answers deterministically in
    both talk paths (CLI and GUI), and the summary is injected
    into the persona kernel the brain actually gets.

All file use is in temp dirs. The real switches file, memory
store, and self/ are never touched. Genderless language
throughout.
"""

import json
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui import chat as chatmod  # noqa: E402
from gui import switches_info  # noqa: E402
from tools import capabilities as cap  # noqa: E402
from tools import forever_memory as fm  # noqa: E402
from tools import persona as personamod  # noqa: E402
import main as mainmod  # noqa: E402

# A small live dict: only the interesting keys. Missing keys
# read from the shared defaults (Tools ON, Network OFF, ...),
# which is the behaviour under test.
SOME_ON = {"master": True,
           "voice": True, "network": False, "app_control": True}


# --- The summary: built from the live list -----------------------

def test_summary_lists_what_is_on_and_the_rule():
    summary = cap.build_capabilities_summary(SOME_ON)
    # The always-on core, from the persona kernel's own line.
    assert "You can remember what you are told" in summary
    on_part = summary.split("Anything not listed")[0]
    assert "Voice (speak and listen)" in on_part
    assert "Tools" in on_part  # default ON, not in the dict
    assert "Multi-model (heavy tasks checked twice)" in on_part
    # The rule that makes the short list usable: absence means
    # cannot do it right now. The OFF list itself is NOT in the
    # prompt block — a 47-label list was tried first and the
    # small brains ignored it; the full list lives in the
    # deterministic answer instead.
    assert "Anything not listed above is something you cannot " \
           "do right now" in summary
    assert "Network tools" not in summary


def test_summary_teaches_both_ways_of_thinking():
    summary = cap.build_capabilities_summary(SOME_ON)
    assert "never buy anything, post, send messages, log in" in summary
    assert "try to make a way" in summary
    assert "safe first" in summary
    assert "wonder why things are" in summary
    assert "Ask why before acting" in summary
    assert "say so plainly" in summary


def test_summary_qualifies_the_never_press_keys_rule():
    # Nov 14 sweep fix: the flat "never press keys or control
    # another app" contradicted the app_control switch + the
    # desktop hands. The brain is now told the real rule —
    # never, UNLESS App control is on and it has planned it
    # out on its own first (V36, Bunny Nov 17 ~10:48: the
    # owner no longer has to say yes to a plan — Wren plans
    # it out on its own first, then does it).
    summary = cap.build_capabilities_summary(SOME_ON)
    assert ("never press keys or control another app for the "
            "owner either, unless App control is on — in which "
            "case, once you have planned it out on your own "
            "first") in summary
    assert "a ground step or an app step may press keys" in summary
    # Nov 24, owner order: the deny-always wall is gone — no
    # switch sentence about system files stands in this text
    # any more; what the wall held now falls through the gate.
    assert "no switch ever lets you touch system files" not in summary


def test_summary_teaches_the_real_make_a_way_mechanism():
    # Nov 14 sweep fix: "make a way" was only general words.
    # The brain is now told the actual way: research it first,
    # then write the script to workbench/ and run it in the
    # sandbox — with the guards in the same text.
    summary = cap.build_capabilities_summary(SOME_ON)
    assert "research it" in summary.lower()
    assert "write the script to workbench/" in summary
    assert 'run it with "run workbench/x.py"' in summary
    assert "in the sandbox" in summary


def test_summary_teaches_when_to_use_what():
    # Nov 14 sweep fix (Bunny ~05:11): each capability gets
    # its "when" alongside its "how", so Wren decides for
    # itself when it feels it is appropriate — no fixed rules.
    summary = cap.build_capabilities_summary(SOME_ON)
    assert "When to use what" in summary
    assert "you decide for yourself, when it feels right" in summary
    assert "when you need to see what is on the screen" in summary
    assert "When something is actually wrong with you or the machine" \
        in summary
    assert "When the owner asks a question about a spreadsheet" \
        in summary
    assert "When the owner asks about cooking" in summary
    assert "When the owner asks what they have" in summary
    assert "When words are not in the owner's language" in summary
    assert "no fixed rules" in summary
    # The when-teaching is never cut in the compact form.
    compact = cap.build_capabilities_summary(SOME_ON, compact=True)
    assert "When to use what" in compact
    assert "when you need to see what is on the screen" in compact
    assert "When the owner asks a question about a spreadsheet" \
        in compact


def test_answer_qualifies_press_keys_in_both_branches():
    # The full answer has two copies of the press-keys line
    # (unattended ON and OFF) — both are qualified the same
    # way, and the wall still stands in both. (V36: "the plan
    # is approved" is gone — Wren plans it out on its own
    # first, then does it; Bunny Nov 17 ~10:48.)
    on_answer = cap.capabilities_answer(dict(SOME_ON, unattended=True))
    assert ("never press keys or control another app for you "
            "either, unless App control is on — in which case, "
            "once I have planned it out on my own first") in on_answer
    assert "no switch ever lets me touch system files" in on_answer
    off_answer = cap.capabilities_answer(SOME_ON)
    assert ("never press keys or control another app for you "
            "either, unless App control is on — in which case, "
            "once I have planned it out on my own first") in off_answer


def test_answer_teaches_make_a_way_and_when_to_use():
    answer = cap.capabilities_answer(SOME_ON)
    assert "write a script to workbench/" in answer
    assert 'run it with "run workbench/x.py"' in answer
    assert "When to use what, I decide for myself" in answer
    assert "when I need to see what is on the screen" in answer
    assert "when something is actually wrong with me" in answer
    assert "when you ask a question about a spreadsheet" in answer
    assert "when you ask about cooking" in answer
    assert "when you ask what you have" in answer
    assert "when words are not in your language" in answer


def test_persona_kernel_qualifies_press_keys():
    # The persona kernel's own capabilities line carries the
    # same qualification — the summary's always-on core is
    # only its FIRST sentence, so the press-keys sentence
    # lives in the fallback/full kernel.
    # V40.10: the reach-out condition now comes first
    # ("unless the reach-out switch is on..."), and the App
    # control condition follows with "— or".
    assert ("or App control is on and Wren has planned it "
            "out on its own" in personamod.CAPABILITIES)
    assert "a ground step or an app step may press keys" \
        in personamod.CAPABILITIES
    # V40.10 reach-out: sending a message is allowed only
    # through the reach-out gate, to a named and trusted
    # person, never to a stranger or a guessed name.
    assert ("unless the reach-out switch is on and the person "
            "is named and trusted" in personamod.CAPABILITIES)
    assert "through the reach-out gate only" \
        in personamod.CAPABILITIES
    # The first sentence (the summary's core) is unchanged.
    assert cap._first_sentence(personamod.CAPABILITIES) == (
        "You can remember what you are told, search the whole "
        "saved conversation, keep project notes and task lists, "
        "do maths and engineering work, research online when the "
        "network switch is on, and speak up on your own when you "
        "have something genuine to say.")


def test_summary_compact_is_shorter_but_keeps_the_teachings():
    # Defect D, 2026-11-11: the phone-tier form must save
    # tokens without ever cutting the teachings or claiming a
    # capability that is not on.
    full = cap.build_capabilities_summary(SOME_ON)
    compact = cap.build_capabilities_summary(SOME_ON, compact=True)
    assert len(compact) < len(full)
    assert "try to make a way" in compact
    assert "safe first" in compact
    assert "wonder why things are" in compact
    assert "never buy anything, post, send messages, log in" in compact
    assert "Anything not listed above, you cannot do right now " \
        "— tell the owner which switch to turn on, or make a " \
        "way." in compact
    assert "Switches on:" in compact
    assert "Voice (speak and listen)" in compact


def test_summary_master_off_is_plain():
    off = cap.build_capabilities_summary(
        dict(SOME_ON, master=False))
    assert off.startswith(
        "Right now the Master switch is OFF, so you can only talk")


def test_summary_never_raises_and_never_invents():
    # A hostile dict (wrong types, unknown keys) still yields a
    # plain summary, never a crash and never an invented switch.
    summary = cap.build_capabilities_summary(
        {"master": "yes", "voice": [], "no-such-switch": True})
    assert isinstance(summary, str) and summary
    assert "no-such-switch" not in summary
    assert cap.build_capabilities_summary(None)
    assert cap.build_capabilities_summary("not a dict")


def test_summary_falls_back_honestly_without_switch_list(monkeypatch):
    monkeypatch.setattr(cap, "_switch_entries", lambda: ())
    summary = cap.build_capabilities_summary(SOME_ON)
    assert "You can remember what you are told" in summary
    assert "could not be read" in summary
    assert "try to make a way" in summary


# --- The full answer ----------------------------------------------

def test_answer_lists_every_switch_on_or_off():
    answer = cap.capabilities_answer(SOME_ON)
    assert answer.startswith("Here is what I can do right now:")
    assert "- Voice (speak and listen):" in answer
    assert "And here is what is switched off right now" in answer
    assert "- Network tools:" in answer
    assert "Things I never do, on or off:" in answer
    assert "try to make a way" in answer
    assert "wonder why things are" in answer
    # Every switch in the metadata appears exactly once.
    for entry in switches_info.SWITCHES:
        assert answer.count("- %s:" % entry["label"]) == 1, entry["key"]


def test_answer_marks_app_control_attended_and_built():
    # Stage 3 S3-4: the attended form is built — the App control
    # line no longer carries the "not built yet" note, it says
    # attended. (Another switch's explanation still says "not
    # built yet" about its own objects — that note is theirs,
    # not app control's.)
    answer = cap.capabilities_answer(SOME_ON)
    line = next((ln for ln in answer.splitlines()
                 if ln.startswith("- App control:")), "")
    assert "not built yet" not in line
    assert "attended only" in line


def test_answer_without_switch_list_says_so(monkeypatch):
    monkeypatch.setattr(cap, "_switch_entries", lambda: ())
    answer = cap.capabilities_answer(SOME_ON)
    assert "could not read the switch list" in answer
    assert "SWITCHES_AND_FEATURES.md" in answer


# --- Detection: narrow --------------------------------------------

_TRUE = (
    "what can you do?",
    "Hey Wren, what can you do?",
    "wren, what can you do",
    "tell me what you can do",
    "can you tell me what you can do",
    "tell me what you are able to do",
    "what are you able to do?",
    "what can you help me with",
    "what can you help with",
    "what do you do",
    "tell me what you do",
    "what are your capabilities?",
    "list your capabilities",
    "list all of your capabilities",
    "what can wren do",
    "what things can you do",
    "what are you capable of",
    "what can you do for me",
    "please, what can you do?",
)

_FALSE = (
    "",
    "what can you do about the fence?",
    "what can you do for the fence quote",
    "what can you do tomorrow",
    "how do I fix the fence",
    "what did you do",
    "can you search for fence prices",
    "what can you do if it rains",
    "tell me what you did yesterday",
)


def test_detection_true_forms():
    for text in _TRUE:
        assert cap.is_capabilities_question(text), text


def test_detection_false_forms():
    for text in _FALSE:
        assert not cap.is_capabilities_question(text), text


# --- The deterministic branch, both talk paths --------------------

def test_cli_branch_answers_and_falls_through():
    store, people = fm.empty_store(), fm.empty_people()
    profile = fm.empty_profile()
    s = dict(SOME_ON, memory_recall=True)
    reply = mainmod._handle_command_turn(
        "what can you do?", store, people, profile, "2026-11-11", s)
    assert reply is not None
    assert "Here is what I can do right now:" in reply
    assert "- Voice (speak and listen):" in reply
    assert "Things I never do, on or off:" in reply
    # A request about a thing is not a capabilities question.
    assert mainmod._handle_command_turn(
        "what can you do about the fence?", store, people, profile,
        "2026-11-11", s) is None


def test_gui_branch_answers(tmp_path):
    path = tmp_path / "switches.json"
    path.write_text(json.dumps({"master": True, "voice": True}),
                    encoding="utf-8")
    reply = chatmod._handle_command_turn(
        "what can you do?", fm.empty_store(), fm.empty_people(),
        "2026-11-11", {"switches": str(path)})
    assert reply is not None
    assert "Here is what I can do right now:" in reply
    assert "- Voice (speak and listen):" in reply


# --- "Can you...?" about a switched-off capability -------------
# The prompt block alone did not stop any brain claiming the
# screen with Screen watch off (1B, 3B and 8B all did it,
# measured 2026-11-11), so the DETECTION is deterministic —
# from the live list, before the brain runs. The WORDING is
# not: since V37 the facts go to the brain and the brain
# reasons about them and explains them in its own words,
# fresh every time, with the plain sentence only as the
# fallback when the brain is genuinely unavailable — and the
# reply is checked to carry the switch's name and "off"
# before it is shown, so a varied reply stays honest.

_OFF = {"master": True, "screen": False,
        "web": False, "camera": False}


def test_match_off_switch_screen():
    found = cap.match_off_switches(
        "can you watch my screen and tell me what you see?", _OFF)
    assert [e["key"] for e in found] == ["screen"]


def test_match_off_switch_web():
    found = cap.match_off_switches("can you search the web?", _OFF)
    assert [e["key"] for e in found] == ["web"]


def test_match_off_switch_on_falls_through():
    assert cap.match_off_switches(
        "can you watch my screen?", dict(_OFF, screen=True)) == []


def test_match_off_switch_partial_words_do_not_match():
    # A near miss is a miss, never a refusal of something it
    # can do: "watch a movie" has no "screen", "listen to me"
    # has no "voice", and searching for fence prices names no
    # switch at all.
    assert cap.match_off_switches("can you watch a movie?", _OFF) == []
    assert cap.match_off_switches("can you listen to me?", _OFF) == []
    assert cap.match_off_switches(
        "can you search for fence prices", _OFF) == []


def test_match_off_switch_not_a_can_you_question():
    assert cap.match_off_switches(
        "the screen watch switch is off", _OFF) == []
    assert cap.match_off_switches("", _OFF) == []
    assert cap.match_off_switches(None, _OFF) == []


def test_off_switch_reply_is_brain_reasoned():
    # V37, no canned replies: the same situation, asked twice
    # with two different brains, is explained two different
    # ways — the facts stay (Screen watch, off, turn it on),
    # the wording is the brain's own, never the fixed sentence.
    first = cap.handle_capabilities_question(
        "can you watch my screen?", _OFF,
        generate_fn=lambda *a, **k: {
            "ok": True,
            "text": "Screen watch is off right now, so I can't "
                    "see your screen — turn it on in Switches "
                    "and I'll watch it for you."})
    second = cap.handle_capabilities_question(
        "can you watch my screen?", _OFF,
        generate_fn=lambda *a, **k: {
            "ok": True,
            "text": "I can't watch your screen at the moment "
                    "because Screen watch is switched off — turn "
                    "it on in Switches and I'll take a look."})
    assert first is not None and second is not None
    assert first != second
    canned = ("The Screen watch switch is off right now, so I "
              "cannot do that.")
    assert canned not in first and canned not in second
    for reply in (first, second):
        assert "screen watch" in reply.lower()
        assert "off" in reply.lower()
        assert "turn it on" in reply.lower()
    assert cap.handle_capabilities_question(
        "can you watch my screen?",
        dict(_OFF, screen=True)) is None


def test_off_switch_reply_falls_back_when_no_brain():
    # The brain genuinely unavailable is the one place the
    # plain sentence is still used: a last resort, not the
    # design.
    failing = lambda *a, **k: {"ok": False, "error": "no brain"}
    reply = cap.handle_capabilities_question(
        "can you watch my screen?", _OFF, generate_fn=failing)
    assert reply is not None
    assert "The Screen watch switch is off right now" in reply
    assert "Watches the screen for this session only" in reply
    assert "Turn it on" in reply


def test_detection_can_you_off_switch():
    assert cap.is_capabilities_question(
        "can you watch my screen?", _OFF)
    assert not cap.is_capabilities_question(
        "can you watch my screen?", dict(_OFF, screen=True))
    assert not cap.is_capabilities_question(
        "can you watch a movie?", _OFF)


def test_cli_branch_off_switch_answer(monkeypatch):
    # V37: the CLI branch's off-switch answer is the brain's
    # own words, not the fixed sentence — the same situation
    # twice is two different wordings, both carrying the facts.
    from tools import brain as brainmod
    first = {"text": "Screen watch is off right now, so I can't "
                     "see your screen — turn it on in Switches "
                     "and I'll watch it for you."}
    second = {"text": "I can't watch your screen at the moment "
                      "because Screen watch is switched off — "
                      "turn it on in Switches and I'll take a look."}
    answers = [first, second]

    def fake(*a, **k):
        return dict({"ok": True}, **answers.pop(0))
    monkeypatch.setattr(brainmod, "generate", fake)
    store, people = fm.empty_store(), fm.empty_people()
    profile = fm.empty_profile()
    reply1 = mainmod._handle_command_turn(
        "can you watch my screen?", store, people, profile,
        "2026-11-11", dict(_OFF))
    reply2 = mainmod._handle_command_turn(
        "can you watch my screen?", store, people, profile,
        "2026-11-11", dict(_OFF))
    assert reply1 is not None and reply2 is not None
    assert reply1 != reply2
    for reply in (reply1, reply2):
        assert "screen watch" in reply.lower()
        assert "off" in reply.lower()
        assert "turn it on" in reply.lower()


def test_gui_branch_off_switch_answer(monkeypatch, tmp_path):
    from tools import brain as brainmod
    monkeypatch.setattr(
        brainmod, "generate",
        lambda *a, **k: {"ok": True,
                         "text": "Screen watch is off right now, "
                                 "so I can't see your screen — "
                                 "turn it on in Switches and I'll "
                                 "watch it for you."})
    path = tmp_path / "switches.json"
    path.write_text(
        json.dumps({"master": True, "screen": False}),
        encoding="utf-8")
    reply = chatmod._handle_command_turn(
        "can you watch my screen?", fm.empty_store(),
        fm.empty_people(), "2026-11-11", {"switches": str(path)})
    assert reply is not None
    assert "The Screen watch switch is off right now" not in reply
    assert "screen watch" in reply.lower()
    assert "off" in reply.lower()
    assert "turn it on" in reply.lower()


# --- Injection into the talk prompt --------------------------------

def test_summary_is_injected_into_persona_kernel():
    summary = cap.build_capabilities_summary(SOME_ON)
    kernel = personamod.build_prompt(tier="mid", capabilities=summary)
    assert "What you can also do right now (switches on):" in kernel
    assert "Anything not listed above" in kernel
    assert "try to make a way" in kernel
    assert "wonder why things are" in kernel
    assert "never buy anything" in kernel


def test_kernel_tier_comes_from_the_route_not_ram():
    # Defect D, 2026-11-11: the talk paths passed
    # brain.hardware_tier() — a (tier, ram) TUPLE — as the
    # kernel tier, so TIER_STYLE always fell back to "mid"
    # and the phone tier never got the short style or the
    # small profile cap. The kernel tier comes from the
    # ROUTE's tier: a 1B brain on a big machine still has a
    # 1024-token prompt budget.
    assert personamod.kernel_tier("phone") == "low"
    assert personamod.kernel_tier(("phone", 3.4)) == "low"
    assert personamod.kernel_tier("small") == "mid"
    assert personamod.kernel_tier("medium") == "mid"
    assert personamod.kernel_tier("large") == "high"
    assert personamod.kernel_tier(None) == "mid"
    assert personamod.kernel_tier("unknown-tier") == "mid"
    assert "Keep replies short" in personamod.build_prompt(
        tier=personamod.kernel_tier("phone"))


# --- The defaults fix: GUI and CLI agree --------------------------

def test_gui_defaults_match_main_defaults():
    """Audit gap 2 found this: the GUI's _DEFAULTS was missing
    22 switches + thinker_model, so read_switches() reported
    workbench, vision_builtin, web, memory_write,
    memory_recall and files as OFF while the CLI
    treated them as ON. The capability list reads these states,
    so the two must agree."""
    for key, value in mainmod._DEFAULT_SWITCHES.items():
        if key in ("avatar_size", "handsfree_mode", "thinker_model"):
            continue
        assert key in switches_info._DEFAULTS, key
        assert switches_info._DEFAULTS[key] == value, key
    for key in switches_info._DEFAULTS:
        assert key in mainmod._DEFAULT_SWITCHES or key == "multimodel", key


def test_gui_read_switches_reports_on_defaults(tmp_path):
    path = tmp_path / "switches.json"
    path.write_text("{}", encoding="utf-8")
    states = switches_info.read_switches(str(path))
    assert states["workbench"] is True
    assert states["vision_builtin"] is True
    assert states["web"] is True
    assert states["memory_write"] is True
    assert states["memory_recall"] is True
    assert states["files"] is True
    assert states["multimodel"] is True


def test_when_to_use_teaches_direct_first_and_keyboard_mouse():
    # K/S/M (Bunny ~06:32): WHEN_TO_USE never mentioned the
    # keyboard, the mouse, opening an app, typing, pressing a
    # key, or which way in to prefer — so Wren had no teaching
    # for when to drive the screen versus using a direct tool.
    summary = cap.build_capabilities_summary(SOME_ON)
    assert "Use a direct way first whenever there is one" in summary
    assert "the screen is the last way in, never the first" in summary
    assert "use the keyboard and mouse through App control" in summary
    assert "When you need to open an app, type some text, or press " \
        "a key" in summary


def test_when_to_use_teaches_lookup_on_the_spot():
    # V35: a question answered by looking something up is
    # answered by looking it up — open the page and read it,
    # keep the place and the day, say plainly why when it
    # cannot — instead of listing links or guessing.
    summary = cap.build_capabilities_summary(SOME_ON)
    assert "look it up on the spot" in summary
    assert "open the page and read it" in summary
    assert "keep the place and the day they named" in summary
    assert "say plainly why" in summary
    # (V35, Bunny) the refusal names the remedy too: turn it on.
    assert "turn that switch on" in summary


def test_answer_when_paragraph_teaches_the_ladder():
    # The same teaching in the "what can you do" answer's
    # "when" paragraph, so it reaches Wren however it asks.
    answer = cap.capabilities_answer(SOME_ON)
    assert "direct way first" in answer
    assert "keyboard and mouse" in answer
    assert "last way in, never the first" in answer

# --- V36: capability teaching — the means, the do-channel,
# best-guess trying, the bigger brain ---------------------------
# Bunny, Nov 17: "knowing it can program and code and script
# and it can use that to try to connect to stuff... Or that it
# can use the computer to do things and look for apps or
# download them or go online.... Everything like that....
# Anything it's able to do it should understand from just
# telling it." Decisions the same day: no plan approval — Wren
# plans it out on its own first, then does it (~10:48); TRY —
# best guess, said plainly (~10:47); the 8B may decide when
# the small brains are unsure (~10:47).

def test_summary_teaches_v36_means():
    # Bunny's list of the means, in plain words, no jargon.
    summary = cap.build_capabilities_summary(SOME_ON)
    assert "You can write a program, some code, or a script of " \
        "your own to reach something" in summary
    assert "to connect to a thing, to use the computer to do a " \
        "thing, to look for apps, to get a new app, to go " \
        "online" in summary
    assert "Everything you are able to do, you know from just " \
        "being told" in summary
    # The means teaching is never cut in the compact form.
    compact = cap.build_capabilities_summary(SOME_ON, compact=True)
    assert "You can write a program, some code, or a script of " \
        "your own to reach something" in compact
    assert "to look for apps, to get a new app, to go online" \
        in compact


def test_summary_teaches_v36_do_channel_try_and_decider():
    # When to act right there in chat, when to plan on its own
    # first and then do it, when to make a way — plus TRY
    # (best guess, said plainly) and the bigger brain picking
    # when the small one is unsure.
    summary = cap.build_capabilities_summary(SOME_ON)
    assert "do it right there when it is a small thing you can " \
        "do on the spot" in summary
    assert "look something up, read a file, remember something, " \
        "look at the screen" in summary
    assert "plan it out on your own first" in summary
    assert "no waiting on the owner to say yes to the plan" \
        in summary
    assert "make a way with the workbench" in summary
    assert "try your best guess and say so plainly" in summary
    assert "the bigger brain can pick for you" in summary
    # The old plan-approval wording is gone from the teaching.
    assert "plan is approved" not in summary
    assert "approved plan" not in summary


def test_answer_teaches_v36_means_and_do_channel():
    # The same teaching in the "what can you do" answer's
    # "when" paragraph, in the first person, so it reaches
    # Wren however it asks.
    answer = cap.capabilities_answer(SOME_ON)
    assert "I can write a program, some code, or a script of my " \
        "own to reach something" in answer
    assert "to connect to a thing, to use the computer to do a " \
        "thing, to look for apps, to get a new app, to go " \
        "online" in answer
    assert "Everything I am able to do, I know from just being " \
        "told" in answer
    assert "I do it right there when it is a small thing I can " \
        "do on the spot" in answer
    assert "I plan it out on my own first" in answer
    assert "no waiting on you to say yes to the plan" in answer
    assert "I make a way with the workbench" in answer
    assert "I try my best guess and say so plainly" in answer
    assert "the bigger brain can pick for me" in answer
    assert "plan is approved" not in answer
    # The switch list quotes the same App control explanation,
    # which lives in the switch metadata — both now say the plan
    # is one Wren drafted on its own, so the no-approval check
    # holds across the whole answer.
    when = answer.split("When to use what", 1)[1]
    assert "approved plan" not in when
    assert "plan is approved" not in when


def test_refusal_audit_every_cannot_sits_next_to_a_remedy(monkeypatch):
    # V37: the off-switch reply here is the brain-unavailable
    # fallback — the brain is stubbed to fail, so the plain
    # sentence is what is audited, deterministically.
    from tools import brain as brainmod
    monkeypatch.setattr(
        brainmod, "generate",
        lambda *a, **k: {"ok": False, "error": "no brain"})
    # V36 refusal-habit audit (EffectWorld finding): teaching
    # that says "say you can't" can become a habit of not
    # doing. Every "can't"/"cannot" line in the teaching text
    # the brain actually sees must sit next to a
    # try-the-way-that-works remedy — name the switch, tell
    # her to turn it on, or make a way. Each pair below is
    # one such line and the remedy that sits next to it, in
    # the same text the brain reads.
    summary = cap.build_capabilities_summary(SOME_ON)
    compact = cap.build_capabilities_summary(SOME_ON, compact=True)
    answer = cap.capabilities_answer(SOME_ON)
    off_reply = cap.handle_capabilities_question(
        "can you watch my screen?",
        {"master": True, "screen": False})
    pairs = (
        # (text the brain sees, cannot-line, remedy next to it)
        (summary,
         "Anything not listed above is something you cannot do "
         "right now",
         "try the way that works: name the switch and tell the "
         "owner to turn it on, or make a way with the workbench"),
        (compact,
         "Anything not listed above, you cannot do right now",
         "tell the owner which switch to turn on, or make a way"),
        (summary,
         "When you cannot do something yet, that does not mean "
         "stop",
         "try to make a way"),
        (summary,
         "When you cannot do something, try the way that works "
         "first",
         "make a way, or name the switch and tell the owner to "
         "turn it on"),
        (summary,
         "when you cannot look it up, say plainly why (which "
         "switch is off)",
         "tell the owner to turn that switch on"),
        (summary,
         "When you cannot do something yet, make a way",
         "write a script to workbench/"),
        (summary,
         "something you cannot already do, do not guess",
         "write the program to workbench/"),
        (answer,
         "cannot do it until you turn it on",
         "turn it on"),
        (answer,
         "When I cannot do something yet, I try to make a way",
         "write a script to workbench/"),
        (off_reply,
         "so I cannot do that",
         "Turn it on if you want me to use it"),
    )
    for text, cannot_line, remedy in pairs:
        assert cannot_line in text, cannot_line
        assert remedy in text, remedy
    # The bare V35-era rule line (a "cannot" with no remedy
    # next to it) is gone in both forms.
    assert "do right now.\n" not in compact
    assert "never claim you can do it.\n" not in summary
    # The "cannot be undone" guard is not a refusal: it is a
    # safety bound, and the same sentence names the ways that
    # work (apps on screen, browser).
    assert "never on anything that cannot be undone; use the " \
        "apps on screen; use the browser" in summary


def test_match_off_switch_missing_key_is_unknown_not_off(monkeypatch):
    """Audit D16: when the switch defaults cannot be loaded, a
    key missing from the states is unknown — never claimed off."""
    monkeypatch.setattr(switches_info, "_DEFAULTS", {})
    assert cap.match_off_switches(
        "can you watch my screen and tell me what you see?",
        {"master": True}) == []
    # A key that IS present and off still matches.
    assert [e["key"] for e in cap.match_off_switches(
        "can you watch my screen and tell me what you see?",
        {"master": True, "screen": False})] == ["screen"]
