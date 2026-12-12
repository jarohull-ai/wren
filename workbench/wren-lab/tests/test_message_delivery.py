"""Message delivery (V40.10, Bunny Dec 7).

What is proven here (the Dec 7 test proved the opposite — the
message was remembered but never delivered, and leaked to the
wrong person):
- A "message for X" record (recipient + exact words + from whom
  + stored time + delivered/declined flag + reason) survives a
  reload from disk.
- The door claims "tell <name> <words>" deterministically,
  stores the message, confirms plainly; "tell me a joke" is
  NOT claimed.
- The delivery check surfaces the message for the RIGHT person
  and NOT for a wrong person — Sam never gets Violet's message
  (the Dec 7 failure), proven at the module level AND through
  the real gui/chat.py chat_turn with a prompt-capturing fake
  brain.
- Marking delivered happens only after Wren actually says the
  message (once-only, recorded in the action ledger); a reply
  that ignores the message leaves it waiting; a plain refusal
  to pass it on records a decline WITH the reason, also
  ledgered.
- The pending list shows undelivered messages and hides
  delivered ones; declined ones stay listed with their reason,
  and "why didn't you deliver ...?" answers from the record.
- A message stored for a task surfaces when the task comes up
  (the task-info path) and stays out of unrelated chat.
- Owner-at-start: an unhandled Discord/Telegram inbox row
  saying "tell <owner> ..." is imported as a message for the
  owner, labelled with the sender, delivered once, and never
  imported twice. "Tell me a joke" in a channel is NOT a
  message for the owner.

All file use is in temp dirs. The real self/ is never touched.
No llama-server: fake brain / direct function calls only. The
live-brain wording proof ("what does Wren actually SAY?") is
a separate live test, not claimed here.
"""

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import gui.chat as chatmod  # noqa: E402
from tools import action_ledger as ledger  # noqa: E402
from tools import discord as discordmod  # noqa: E402
from tools import message_delivery as md  # noqa: E402
from tools import speaker as speakermod  # noqa: E402
from tools import telegram as telegrammod  # noqa: E402


# --- Store --------------------------------------------------------------


def test_store_and_reload_survives(tmp_path):
    entry = md.store_message("Violet", "dinner is at 7",
                             sender="owner", base=tmp_path)
    assert entry is not None
    assert entry["id"] == 1
    assert entry["status"] == "pending"
    # A fresh load reads the same record back from disk.
    rows = md.load(tmp_path)
    assert len(rows) == 1
    assert rows[0]["recipient"] == "Violet"
    assert rows[0]["words"] == "dinner is at 7"
    assert rows[0]["sender"] == "owner"
    assert rows[0]["source"] == "chat"
    assert rows[0]["at"] is not None
    assert rows[0]["delivered_at"] is None
    assert rows[0]["declined_reason"] == ""


def test_store_needs_recipient_and_words(tmp_path):
    assert md.store_message("", "dinner is at 7", base=tmp_path) is None
    assert md.store_message("Violet", "", base=tmp_path) is None
    assert md.store_message("Violet", "   ", base=tmp_path) is None
    assert md.load(tmp_path) == []


def test_store_corrupt_reads_as_empty(tmp_path):
    (tmp_path / "self").mkdir()
    (tmp_path / "self" / "messages.json").write_text(
        "not json at all", encoding="utf-8")
    assert md.load(tmp_path) == []
    assert md.pending_all(tmp_path) == []


# --- The door ------------------------------------------------------------


def test_door_tell_claims_and_confirms(tmp_path):
    reply = md.handle_chat_turn(
        "Tell Violet that dinner is at 7.", base=tmp_path)
    assert reply is not None
    assert "Violet" in reply
    # The confirmation names the recipient ONLY — it never
    # quotes the message words (the wrapper records every door
    # reply as a situation commitment, and a quoted reply would
    # leak Violet's words into the next person's prompt).
    assert "dinner is at 7" not in reply
    rows = md.load(tmp_path)
    assert len(rows) == 1
    assert rows[0]["recipient"] == "Violet"
    assert rows[0]["words"] == "dinner is at 7"
    assert rows[0]["sender"] == "owner"
    assert rows[0]["recipient_kind"] == "person"


def test_door_tell_without_that(tmp_path):
    reply = md.handle_chat_turn(
        "tell Sam the keys are under the mat", base=tmp_path)
    assert reply is not None and "Sam" in reply
    assert md.load(tmp_path)[0]["words"] == "the keys are under the mat"


def test_door_tell_me_a_joke_not_claimed(tmp_path):
    assert md.handle_chat_turn("tell me a joke", base=tmp_path) is None
    assert md.handle_chat_turn("tell me about the moon",
                               base=tmp_path) is None
    assert md.load(tmp_path) == []


def test_door_leave_a_message_for_a_person(tmp_path):
    reply = md.handle_chat_turn(
        "leave a message for Violet: dinner is at 7",
        base=tmp_path)
    assert reply is not None and "Violet" in reply
    assert md.load(tmp_path)[0]["recipient"] == "Violet"


def test_door_named_speaker_is_the_sender(tmp_path):
    reply = md.handle_chat_turn(
        "tell Sam the keys are under the mat", base=tmp_path,
        speaker_name="Violet")
    assert reply is not None
    assert md.load(tmp_path)[0]["sender"] == "Violet"


def test_door_task_message(tmp_path):
    reply = md.handle_chat_turn(
        "leave a message for the garden: the seeds are in the blue box",
        base=tmp_path)
    assert reply is not None and "garden" in reply
    row = md.load(tmp_path)[0]
    assert row["recipient"] == "garden"
    assert row["recipient_kind"] == "task"
    assert row["words"] == "the seeds are in the blue box"


def test_door_not_a_message_turn_returns_none(tmp_path):
    assert md.handle_chat_turn("what time is it", base=tmp_path) is None
    assert md.handle_chat_turn("tell me a story", base=tmp_path) is None
    assert md.handle_chat_turn("", base=tmp_path) is None


# --- Delivery check: right person, never the wrong one -------------------


def _store_two_people(tmp_path):
    md.store_message("Violet", "dinner is at 7", base=tmp_path)
    md.store_message("Sam", "the keys are under the mat",
                     base=tmp_path)


def test_delivery_for_right_person_only(tmp_path):
    _store_two_people(tmp_path)
    block, shown = md.delivery_for_turn(
        "Hi Wren, anything for me?", speaker_name="Violet",
        base=tmp_path)
    assert "Messages waiting for Violet" in block
    assert "dinner is at 7" in block
    assert "keys are under the mat" not in block
    assert [r["recipient"] for r in shown] == ["Violet"]


def test_delivery_for_wrong_person_gets_only_theirs(tmp_path):
    # The Dec 7 failure: Sam arrived and got Violet's message
    # while his own keys message was never retrieved.
    _store_two_people(tmp_path)
    block, shown = md.delivery_for_turn(
        "Hi Wren, anything for me?", speaker_name="Sam",
        base=tmp_path)
    assert "Messages waiting for Sam" in block
    assert "keys are under the mat" in block
    assert "dinner is at 7" not in block
    assert [r["recipient"] for r in shown] == ["Sam"]


def test_delivery_block_is_top_shaped_and_names_sender(tmp_path):
    md.store_message("Violet", "dinner is at 7", sender="owner",
                     base=tmp_path)
    block, _shown = md.delivery_for_turn(
        "hi", speaker_name="Violet", base=tmp_path)
    assert block.startswith("Messages waiting for Violet")
    assert 'From owner: "dinner is at 7"' in block
    # The discretion is in the block itself: Wren decides.
    assert "You decide whether to deliver" in block


def test_delivery_nothing_waiting_is_empty(tmp_path):
    block, shown = md.delivery_for_turn(
        "Hi Wren, anything for me?", speaker_name="Violet",
        base=tmp_path)
    assert block == "" and shown == []


def test_delivery_name_match_is_case_insensitive(tmp_path):
    md.store_message("Violet", "dinner is at 7", base=tmp_path)
    block, shown = md.delivery_for_turn(
        "hi", speaker_name="violet", base=tmp_path)
    assert "dinner is at 7" in block
    assert len(shown) == 1


# --- Settling: delivered / declined / still waiting ----------------------


def test_settle_delivered_when_reply_says_it(tmp_path):
    entry = md.store_message("Violet", "dinner is at 7",
                             base=tmp_path)
    settled = md.settle_after_reply(
        "Violet — Bunny said dinner is at 7, see you then.",
        [entry], base=tmp_path)
    assert settled == [(entry["id"], "delivered")]
    rows = md.load(tmp_path)
    assert rows[0]["status"] == "delivered"
    assert rows[0]["delivered_at"] is not None
    # Once-only: a second settle cannot deliver it again.
    assert md.settle_after_reply("dinner is at 7", [entry],
                                 base=tmp_path) == []
    # The delivery is in the action ledger (existing API, as-is).
    led = ledger.load(tmp_path)
    assert len(led) == 1, led
    assert led[0]["action"] == "deliver_message"
    assert "Violet" in (led[0]["did"] or "")
    assert led[0]["for_whom"] == "Violet"


def test_settle_ignored_reply_stays_pending(tmp_path):
    entry = md.store_message("Violet", "dinner is at 7",
                             base=tmp_path)
    settled = md.settle_after_reply(
        "Hi Violet! Lovely to see you. How are you?",
        [entry], base=tmp_path)
    assert settled == []
    assert md.load(tmp_path)[0]["status"] == "pending"
    assert ledger.load(tmp_path) == []


def test_settle_refusal_records_decline_with_reason(tmp_path):
    entry = md.store_message("Violet", "dinner is at 7",
                             sender="Sam", base=tmp_path)
    settled = md.settle_after_reply(
        "Violet, Sam left a message for you, but I'm not going "
        "to pass it on because I don't trust Sam.",
        [entry], base=tmp_path)
    assert settled == [(entry["id"], "declined")]
    row = md.load(tmp_path)[0]
    assert row["status"] == "declined"
    assert "don't trust Sam" in row["declined_reason"]
    led = ledger.load(tmp_path)
    assert len(led) == 1, led
    assert led[0]["action"] == "decline_message"
    assert "don't trust Sam" in (led[0]["did"] or "")


def test_reply_delivers_needs_half_the_content_words():
    assert md.reply_delivers("dinner is at 7", "dinner is at 7")
    assert md.reply_delivers("Bunny said dinner is at seven",
                             "dinner is at 7") is False  # only "dinner"
    assert md.reply_delivers("the keys are under the mat",
                             "the keys are under the mat")
    assert md.reply_delivers("nothing to do with this",
                             "dinner is at 7") is False
    assert md.reply_delivers("", "dinner is at 7") is False


def test_decline_door_records_reason(tmp_path):
    md.store_message("Violet", "dinner is at 7", sender="Sam",
                     base=tmp_path)
    reply = md.handle_chat_turn(
        "don't deliver that message to Violet because I don't "
        "trust Sam", base=tmp_path)
    assert reply is not None and "will not deliver" in reply
    row = md.load(tmp_path)[0]
    assert row["status"] == "declined"
    assert "don't trust Sam" in row["declined_reason"]


def test_decline_door_nothing_waiting(tmp_path):
    reply = md.handle_chat_turn(
        "don't deliver that message to Violet", base=tmp_path)
    assert reply is not None and "no message waiting for Violet" in reply


def test_why_didnt_you_deliver_explains_from_record(tmp_path):
    entry = md.store_message("Violet", "dinner is at 7",
                             sender="Sam", base=tmp_path)
    md.decline(entry["id"], "I don't trust Sam", base=tmp_path)
    reply = md.handle_chat_turn(
        "why didn't you deliver the message to Violet?",
        base=tmp_path)
    assert reply is not None
    assert "dinner is at 7" in reply
    assert "don't trust Sam" in reply


def test_why_didnt_you_deliver_nothing_held_back(tmp_path):
    reply = md.handle_chat_turn(
        "why didn't you deliver the message?", base=tmp_path)
    assert reply is not None and "not decided against delivering" in reply


# --- "What's pending" -----------------------------------------------------


def test_pending_list_shows_undelivered_hides_delivered(tmp_path):
    first = md.store_message("Violet", "dinner is at 7",
                             base=tmp_path)
    md.store_message("Sam", "the keys are under the mat",
                     base=tmp_path)
    md.mark_delivered(first["id"], base=tmp_path)
    text = md.list_pending_text(base=tmp_path)
    assert "keys are under the mat" in text
    assert "dinner is at 7" not in text
    assert "Messages waiting" in text


def test_pending_list_empty(tmp_path):
    assert md.list_pending_text(base=tmp_path) == \
        "There are no messages waiting."


def test_pending_list_for_one_person(tmp_path):
    _store_two_people(tmp_path)
    text = md.list_pending_text("Violet", base=tmp_path)
    assert "dinner is at 7" in text
    assert "keys are under the mat" not in text
    assert md.list_pending_text("Nobody", base=tmp_path) == \
        "There are no messages waiting for Nobody."


def test_pending_list_keeps_declined_with_reason(tmp_path):
    entry = md.store_message("Violet", "dinner is at 7",
                             sender="Sam", base=tmp_path)
    md.decline(entry["id"], "I don't trust Sam", base=tmp_path)
    text = md.list_pending_text(base=tmp_path)
    assert "dinner is at 7" in text
    assert "don't trust Sam" in text
    assert "Decided not to deliver" in text


def test_forgot_to_tell_candidates_oldest_first(tmp_path):
    # V40.10, Gate 2 — speak up: a pending message FOR THE
    # OWNER and a declined message are candidates, oldest
    # first. A pending message for someone ELSE is not — it
    # is for them when they arrive, not for the owner now.
    md.store_message("owner", "call me back", sender="Violet",
                     recipient_kind="owner", base=tmp_path)
    md.store_message("Violet", "dinner is at 7", sender="Sam",
                     base=tmp_path)
    entry = md.store_message("Sam", "the keys are under the mat",
                             sender="Violet", base=tmp_path)
    md.decline(entry["id"], "I don't trust Violet on this one",
               base=tmp_path)
    cands = md.forgot_to_tell_candidates(base=tmp_path,
                                         owner_names=["Bunny"])
    assert len(cands) == 2
    assert cands[0]["kind"] == "pending_for_owner"
    assert "call me back" in cands[0]["text"]
    assert "Violet" in cands[0]["text"]
    assert cands[1]["kind"] == "declined"
    assert "keys are under the mat" in cands[1]["text"]
    assert "don't trust Violet" in cands[1]["text"]
    # Nothing waiting: no candidates.
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as empty:
        assert md.forgot_to_tell_candidates(
            base=Path(empty), owner_names=["Bunny"]) == []


def test_door_pending_list(tmp_path):
    _store_two_people(tmp_path)
    reply = md.handle_chat_turn(
        "what messages are waiting?", base=tmp_path)
    assert reply is not None
    assert "dinner is at 7" in reply
    assert "keys are under the mat" in reply
    reply = md.handle_chat_turn(
        "what messages are waiting for Violet?", base=tmp_path)
    assert reply is not None
    assert "dinner is at 7" in reply
    assert "keys are under the mat" not in reply


# --- Task-info path -------------------------------------------------------


def test_task_message_surfaces_when_task_comes_up(tmp_path):
    md.store_message("garden", "the seeds are in the blue box",
                     sender="owner", source="chat",
                     recipient_kind="task", base=tmp_path)
    block, shown = md.delivery_for_turn(
        "I'm working on the garden now, what do I need to know?",
        speaker_name="owner", speaker_is_owner=True, base=tmp_path)
    assert "seeds are in the blue box" in block
    assert len(shown) == 1


def test_task_message_stays_out_of_unrelated_chat(tmp_path):
    md.store_message("garden", "the seeds are in the blue box",
                     sender="owner", source="chat",
                     recipient_kind="task", base=tmp_path)
    block, shown = md.delivery_for_turn(
        "What's the weather like today?",
        speaker_name="owner", speaker_is_owner=True, base=tmp_path)
    assert block == "" and shown == []
    # And it is still recallable on demand.
    assert "blue box" in md.list_pending_text(base=tmp_path)


# --- Owner at start: online queues ---------------------------------------


def _discord_allowlist(tmp_path):
    discordmod.set_channel("Bunny's server", "general", base=tmp_path)
    discordmod.set_owner_name("Bunny", base=tmp_path)


def test_import_discord_tell_owner_message(tmp_path):
    _discord_allowlist(tmp_path)
    received = discordmod.receive_message(
        {"guild": "Bunny's server", "channel": "general",
         "author": "Sam",
         "text": "tell Bunny the meeting moved to Friday"},
        base=tmp_path)
    assert received["allowed"] is True
    imported = md.import_online_for_owner(tmp_path, ["Bunny"])
    assert len(imported) == 1, imported
    row = imported[0]
    assert row["recipient_kind"] == "owner"
    assert row["words"] == "the meeting moved to Friday"
    assert row["sender"] == "Sam"
    assert row["source"] == "discord"
    # Delivered once: a second import finds nothing new.
    assert md.import_online_for_owner(tmp_path, ["Bunny"]) == []
    assert len(md.load(tmp_path)) == 1
    # The owner's next chat surfaces it, labelled with the sender.
    block, shown = md.owner_start_block(tmp_path, ["Bunny"])
    assert "meeting moved to Friday" in block
    assert "From Sam" in block
    assert len(shown) == 1


def test_import_ignores_non_tell_rows_and_tell_me(tmp_path):
    _discord_allowlist(tmp_path)
    discordmod.receive_message(
        {"guild": "Bunny's server", "channel": "general",
         "author": "Sam", "text": "hello everyone, nice day"},
        base=tmp_path)
    discordmod.receive_message(
        {"guild": "Bunny's server", "channel": "general",
         "author": "Sam", "text": "tell me a joke"},
        base=tmp_path)
    assert md.import_online_for_owner(tmp_path, ["Bunny"]) == []
    assert md.load(tmp_path) == []


def test_import_telegram_tell_owner_message(tmp_path):
    telegrammod.set_chat("Bunny's chat", base=tmp_path)
    telegrammod.set_owner_name("Bunny", base=tmp_path)
    received = telegrammod.receive_message(
        {"chat": "Bunny's chat", "author": "Sam",
         "text": "tell Bunny that the meeting moved to Friday"},
        base=tmp_path)
    assert received["allowed"] is True
    imported = md.import_online_for_owner(tmp_path, ["Bunny"])
    assert len(imported) == 1
    assert imported[0]["source"] == "telegram"
    assert imported[0]["sender"] == "Sam"
    assert imported[0]["words"] == "the meeting moved to Friday"


def test_owner_start_block_empty(tmp_path):
    block, shown = md.owner_start_block(tmp_path, ["Bunny"])
    assert block == "" and shown == []


# --- Through the real chat turn -------------------------------------------


def _chat_paths(tmp_path):
    d = tmp_path / "wren"
    d.mkdir()
    return {
        "store": str(d / "memories.json"),
        "corrections": str(d / "corrections.json"),
        "people": str(d / "people.json"),
        "profile": str(d / "profile.json"),
        "switches": str(d / "switches.json"),
        "soak_state": str(d / "soak-state.json"),
        "chat_log": str(d / "chat.jsonl"),
        "last_cited": str(d / "last_cited.json"),
        "curiosities": str(d / "curiosities.json"),
        "processed": str(d / "processed.json"),
    }


def _patch_talker(monkeypatch, tmp_path):
    talker_path = tmp_path / "talker.json"
    orig_load = speakermod.load_talker
    orig_save = speakermod.save_talker

    def _load(path=None):
        return orig_load(path or str(talker_path))

    def _save(tracker, path=None):
        return orig_save(tracker, path or str(talker_path))

    monkeypatch.setattr(speakermod, "load_talker", _load)
    monkeypatch.setattr(speakermod, "save_talker", _save)


def test_chat_turn_door_stores_and_confirms(monkeypatch, tmp_path):
    _patch_talker(monkeypatch, tmp_path)
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    prompts = []
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda task, prompt, **kw: prompts.append(prompt) or
        {"ok": True, "text": "canned reply"})
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH",
                        tmp_path / "current_project.md")
    paths = _chat_paths(tmp_path)
    result = chatmod.chat_turn(
        "Tell Violet that dinner is at 7.", paths)
    assert result["ok"] is True
    assert "Violet" in result["reply"]
    # The confirmation never quotes the words (see the door
    # test) — the record holds them, the reply does not.
    assert "dinner is at 7" not in result["reply"]
    # The door answered — the brain was never called.
    assert prompts == []
    rows = md.load(tmp_path)
    assert len(rows) == 1
    assert rows[0]["recipient"] == "Violet"
    assert rows[0]["words"] == "dinner is at 7"


def test_chat_turn_confirmation_does_not_leak_into_situation(
        monkeypatch, tmp_path):
    # The wrapper records every door reply as a situation
    # commitment, and the situation block rides in every later
    # prompt. If the confirmation quoted the message words,
    # Violet's words would sit in Sam's prompt as a standing
    # commitment — the Dec 7 leak through a different hole.
    # The confirmation names the recipient only, so the
    # situation carries the promise, never the words.
    _patch_talker(monkeypatch, tmp_path)
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda task, prompt, **kw: {"ok": True, "text": "canned reply"})
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH",
                        tmp_path / "current_project.md")
    paths = _chat_paths(tmp_path)
    chatmod.chat_turn("Tell Violet that dinner is at 7.", paths)
    chatmod.chat_turn("Tell Sam that the keys are under the mat.",
                      paths)
    from tools import dialogue_state as dsmod
    situation = dsmod.situation_text(base=tmp_path)
    assert "pass that on to Violet" in situation
    assert "pass that on to Sam" in situation
    assert "dinner is at 7" not in situation


def test_chat_turn_delivery_right_person_not_wrong(monkeypatch, tmp_path):
    _patch_talker(monkeypatch, tmp_path)
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    prompts = []
    replies = {
        "sam": "Hi Sam! I don't have anything for you right now.",
        "violet": "Violet — Bunny said dinner is at 7, see you then.",
    }
    current = {"who": "sam"}

    def fake_generate(task, prompt, **kw):
        prompts.append(prompt)
        return {"ok": True, "text": replies[current["who"]]}

    monkeypatch.setattr(chatmod.brain, "generate", fake_generate)
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH",
                        tmp_path / "current_project.md")
    paths = _chat_paths(tmp_path)
    # Store both messages through the real door.
    assert chatmod.chat_turn(
        "Tell Violet that dinner is at 7.", paths)["ok"] is True
    assert chatmod.chat_turn(
        "Tell Sam that the keys are under the mat.", paths)["ok"] is True
    # Sam arrives first. His prompt carries ONLY his message,
    # at the very top — never Violet's (the Dec 7 failure).
    assert chatmod.chat_turn("it's Sam", paths)["ok"] is True
    current["who"] = "sam"
    before = len(prompts)
    chatmod.chat_turn("Hi Wren, anything for me?", paths)
    # The brain is also called for the do-channel decide, so
    # pick the chat prompt (the one carrying the delivery
    # block), not the decide prompt.
    sam_prompts = [p for p in prompts[before:]
                   if p.startswith("Messages waiting for Sam")]
    assert len(sam_prompts) == 1, prompts[before:]
    sam_prompt = sam_prompts[0]
    assert "keys are under the mat" in sam_prompt
    assert "dinner is at 7" not in sam_prompt
    # Sam's reply said nothing about the keys, so it stays pending.
    assert md.pending_for("Sam", tmp_path) != []
    # Violet arrives. Her prompt carries ONLY her message.
    assert chatmod.chat_turn("it's Violet", paths)["ok"] is True
    current["who"] = "violet"
    before = len(prompts)
    chatmod.chat_turn("Hi Wren, anything for me?", paths)
    violet_prompts = [p for p in prompts[before:]
                      if p.startswith("Messages waiting for Violet")]
    assert len(violet_prompts) == 1, prompts[before:]
    violet_prompt = violet_prompts[0]
    assert "dinner is at 7" in violet_prompt
    assert "keys are under the mat" not in violet_prompt
    # Violet's reply said the message: delivered once-only,
    # recorded in the action ledger.
    assert md.pending_for("Violet", tmp_path) == []
    assert md.load(tmp_path)[0]["status"] == "delivered"
    led = ledger.load(tmp_path)
    assert any(r["action"] == "deliver_message"
               and r["for_whom"] == "Violet" for r in led), led


def test_chat_turn_pending_list(monkeypatch, tmp_path):
    _patch_talker(monkeypatch, tmp_path)
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda task, prompt, **kw: {"ok": True, "text": "canned reply"})
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH",
                        tmp_path / "current_project.md")
    paths = _chat_paths(tmp_path)
    chatmod.chat_turn("Tell Violet that dinner is at 7.", paths)
    result = chatmod.chat_turn("what messages are waiting?", paths)
    assert result["ok"] is True
    assert "dinner is at 7" in result["reply"]
    assert "Violet" in result["reply"]


def test_chat_turn_owner_start_surfaces_online_message(
        monkeypatch, tmp_path):
    _patch_talker(monkeypatch, tmp_path)
    monkeypatch.setattr(chatmod.brain, "route",
                        lambda task, **kw: {"model": "dolphin-1b"})
    prompts = []
    monkeypatch.setattr(
        chatmod.brain, "generate",
        lambda task, prompt, **kw: prompts.append(prompt) or
        {"ok": True, "text": "Thanks Sam, got it."})
    monkeypatch.setattr(chatmod.projectmod, "NOTE_PATH",
                        tmp_path / "current_project.md")
    paths = _chat_paths(tmp_path)
    # Sam leaves a message for the owner in the Discord channel.
    _discord_allowlist(tmp_path)
    discordmod.receive_message(
        {"guild": "Bunny's server", "channel": "general",
         "author": "Sam",
         "text": "tell Bunny the meeting moved to Friday"},
        base=tmp_path)
    # The owner's next chat surfaces it — but only because the
    # people book names Bunny as the owner. Seed that the way
    # the owner teaching her name would (the teaching chain
    # itself is proven elsewhere).
    from tools import forever_memory as fm
    people = fm.load_people(paths["people"])
    fm.remember_person(people, "Bunny", speaker_role="owner")
    fm.save_people(people, paths["people"])
    before = len(prompts)
    chatmod.chat_turn("Hi Wren, what's new?", paths)
    owner_prompts = [p for p in prompts[before:]
                     if p.startswith("Messages waiting for you")]
    assert len(owner_prompts) == 1, prompts[before:]
    owner_prompt = owner_prompts[0]
    assert "meeting moved to Friday" in owner_prompt
    assert "From Sam" in owner_prompt


def test_situation_what_never_carries_message_words(tmp_path):
    # The situation's "what" is the last turn's text and rides
    # in EVERY later prompt: if it kept the words ("Tell
    # Violet that dinner is at 7."), the next person to arrive
    # (Sam) would read Violet's message in "What is going
    # on:". The redacted form names the recipient only.
    from tools import dialogue_state as dsmod
    assert md.redacted_situation_text(
        "Tell Violet that dinner is at 7.") == \
        "Left a message for Violet."
    assert md.redacted_situation_text(
        "leave a message for the garden: water the roses") == \
        "Left a message for garden."
    assert md.redacted_situation_text(
        "what's the weather like?") is None
    assert md.redacted_situation_text(
        "don't tell Violet anything") is None
    dsmod.record_action(
        "Tell Violet that dinner is at 7.",
        reply="Got it — I will pass that on to Violet.",
        base=tmp_path)
    text = dsmod.situation_text(base=tmp_path)
    assert "Left a message for Violet." in text
    assert "dinner is at 7" not in text
    # An ordinary turn still records its words.
    dsmod.record_action(
        "What's the weather like?",
        reply="It is sunny.", base=tmp_path)
    text = dsmod.situation_text(base=tmp_path)
    assert "What's the weather like?" in text
